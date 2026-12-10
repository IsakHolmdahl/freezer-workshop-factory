#!/usr/bin/env python3
"""Container entrypoint for OpenCode agents: prepare the Kata/trace environment, then exec the agent.

Runs after sciontool init (and so after provision.py), right before the agent
command. Agent-specific behaviour is driven by template env, not role names:

  ASF_TRACE_ROOT=true     this agent starts the project's MLflow trace session
                          (coordinators); others in the project join it.

Every start also writes a block into ~/.config/opencode/AGENTS.md with the rule that
nobody reads the terminal, the image's build tools (/etc/scion-tools/*.md) and the
rule to record resolved tooling fixes as Kata `blocker-memory` issues.

Shared dirs: `scratchpad` holds the trace ID; `build-cache`
(both created for every project via ~/.scion/settings.yaml shared_dirs) holds
the Gradle home, pnpm store, npm/pip/uv caches, shared by all
agents of the project. Without build-cache, scratchpad/cache is used.

Kata: the Hub publishes KATA_SERVER, KATA_AUTH_TOKEN and KATA_TRUST_PRIVATE_NETWORK.
At start the workspace's git remote is registered as a Kata project alias
(`POST /api/v1/projects`, idempotent, best effort) so bare `kata` commands
resolve the project without `kata init` or a `.kata.toml` in /workspace.
KATA_AUTHOR defaults to the agent name.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

KATA_REGISTER_TIMEOUT = 3


def shared_dir(env, name):
    """Container path of the project shared dir `name`, or None when not mounted."""
    for entry in env.get("SCION_SHARED_DIR_PATHS", "").split(","):
        if entry.startswith(f"{name}=/"):
            return Path(entry.split("=", 1)[1])
    for candidate in (Path("/scion-volumes") / name,
                      Path(env.get("SCION_AGENT_WORKSPACE", "/nonexistent")) / ".scion-volumes" / name):
        if candidate.is_dir():
            return candidate
    return None


# Build caches shared by all agents of a project: env var -> subdirectory.
CACHE_DIRS = {
    "GRADLE_USER_HOME": "gradle",
    "NPM_CONFIG_STORE_DIR": "pnpm-store",
    "npm_config_cache": "npm",
    "PIP_CACHE_DIR": "pip",
    "UV_CACHE_DIR": "uv",
}


def setup_build_cache(env, cache):
    """Point build tools at the shared build-cache dir (keeps values set elsewhere)."""
    try:
        for sub in CACHE_DIRS.values():
            (cache / sub).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"asf-entrypoint: build cache not writable: {error}", file=sys.stderr)
        return
    for key, sub in CACHE_DIRS.items():
        setdefault(env, key, str(cache / sub))
    env["ASF_BUILD_CACHE"] = str(cache)


def setdefault(env, key, value):
    if value and not env.get(key):
        env[key] = value


def write_private(path, text):
    path.write_text(text)
    path.chmod(0o600)


def normalize_git_remote(raw):
    """Git remote URL -> Kata git-alias identity (host/path), or None.

    Strips scheme, credentials, port, trailing slashes and `.git`; keeps case.
    https://x:t@github.com/org/repo.git and git@github.com:org/repo -> github.com/org/repo
    """
    raw = (raw or "").strip()
    match = (re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^/@]+@)?([^/:]+)(?::\d+)?/(.+)$", raw)
             or re.match(r"^(?:[^/@:]+@)?([^/:]+):/?(.+)$", raw))
    if not match:
        return None
    path = re.sub(r"\.git$", "", match.group(2).rstrip("/"), flags=re.IGNORECASE).rstrip("/")
    return f"{match.group(1)}/{path}" if path else None


def git_remote(workspace, env):
    """URL of `origin`, else of the first remote, else None."""
    url = _run(["git", "-C", workspace, "remote", "get-url", "origin"], env)
    if url:
        return url
    first = next((r for r in (_run(["git", "-C", workspace, "remote"], env) or "").split() if r), None)
    return _run(["git", "-C", workspace, "remote", "get-url", first], env) if first else None


def register_kata_project(env, remote=None):
    """Register SCION_PROJECT with the workspace's git-remote alias on the Kata daemon.

    Idempotent and best effort: errors are swallowed so Kata's own CLI errors govern.
    Returns True when the daemon accepted the request.
    """
    server = env.get("KATA_SERVER", "").strip().rstrip("/")
    project = env.get("SCION_PROJECT", "").strip()
    if not server or not project:
        return False
    if remote is None:
        remote = git_remote(env.get("SCION_AGENT_WORKSPACE") or "/workspace", env)
    identity = normalize_git_remote(remote) if remote else None
    if not identity:
        return False
    body = {"name": project, "actor": env.get("KATA_AUTHOR") or env.get("SCION_AGENT_NAME") or "asf-opencode",
            "alias": {"kind": "git", "identity": identity}}
    headers = {"Content-Type": "application/json"}
    if env.get("KATA_AUTH_TOKEN", "").strip():
        headers["Authorization"] = f"Bearer {env['KATA_AUTH_TOKEN'].strip()}"
    request = urllib.request.Request(f"{server}/api/v1/projects", data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=KATA_REGISTER_TIMEOUT) as response:
            return 200 <= response.status < 300
    except (OSError, urllib.error.URLError, ValueError):
        return False


CONTEXT_START = "<!-- asf:start-context -->"
CONTEXT_END = "<!-- asf:end-context -->"
TOOLS_DIR = Path("/etc/scion-tools")
# How this deployment works, for every role: Scion runs the agent in a terminal
# nobody watches. Role behaviour stays in templates/skills.
TERMINAL_RULES = """\
## Hard rule: your terminal is never read

No human or agent reads anything you write in this session, including your final
answer and the end-of-turn reply. The only channels anyone sees are `scion message`
(humans and agents) and Kata issues and comments (work records).

- Write no prose here: no plans, progress notes, summaries or final answers.
- Every turn that produces a result, a question or a status for someone ends with
  `scion message`, then `sciontool status ask_user|blocked|task_completed`, then
  stop without a text reply.
- Report to: {report_to}. Use it whenever no other recipient applies (no conversation
  `conv:<id>` to reply to, no completion recipient in a brief); it is valid for your
  first task too.
"""
MEMORY_RULES = """\
Known build/test/environment blockers are open Kata issues labelled `blocker-memory`:
`kata list --label blocker-memory --status open --agent`. Record one ONLY when you hit
a real tooling, build, or environment blocker and found the workaround, so the next
agent does not repeat the same broken attempt (edit an existing `blocker:<topic>` issue
instead of creating a duplicate):
`kata create "blocker:<topic>" --label blocker-memory --body "<1-line: do X instead of Y>" --agent`.
Never store codebase facts, architecture notes, or general conventions there.
Never run `kata init`, `kata daemon start`, `kata delete` or `kata purge`."""


def _run(argv, env, cwd=None):
    try:
        result = subprocess.run(argv, env=env, cwd=cwd, timeout=20, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def report_to(env):
    """Default recipient: the user (@email) or agent (agent:<name>) that created this agent."""
    creator = env.get("SCION_CREATOR", "").strip()
    if "@" in creator:
        return f"@{creator}"
    return f"agent:{creator}" if creator else "the human contact in your brief"


def start_context(env):
    """Markdown for this start: terminal rule, available build tools and the Kata blocker-memory rule."""
    parts = [TERMINAL_RULES.format(report_to=f"`{report_to(env)}`"), "## Build tools in this image", ""]
    notes = sorted(TOOLS_DIR.glob("*.md")) if TOOLS_DIR.is_dir() else []
    parts += [n.read_text().strip() + "\n" for n in notes] or ["(no tool notes found)\n"]
    if env.get("DOCKER_HOST"):
        parts.append(f"Testcontainers / Docker: `{env['DOCKER_HOST']}` (rootless host socket).\n")
    parts += ["## Blocker memories (Kata)", "", MEMORY_RULES]
    return "\n".join(parts)


def write_start_context(env):
    """Put the managed start-context block at the top of OpenCode's global AGENTS.md (read every session).

    At the top, before the role instructions, so the terminal rule is read first.
    """
    path = Path(env.get("HOME", "/home/scion")) / ".config" / "opencode" / "AGENTS.md"
    try:
        text = path.read_text() if path.is_file() else ""
        if CONTEXT_START in text and CONTEXT_END in text:
            head, rest = text.split(CONTEXT_START, 1)
            text = (head + rest.split(CONTEXT_END, 1)[1]).strip("\n")
        block = f"{CONTEXT_START}\n{start_context(env)}\n{CONTEXT_END}"
        text = block + "\n\n" + text + "\n" if text else block + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    except OSError as error:
        print(f"asf-entrypoint: start context not written: {error}", file=sys.stderr)


def preserve_git_author(env):
    """Restore the human user's git author/committer identity when sciontool init set 'Scion Agent (...)'."""
    author_name = env.get("ASF_GIT_AUTHOR_NAME") or env.get("GIT_AUTHOR_NAME") or ""
    author_email = env.get("ASF_GIT_AUTHOR_EMAIL") or env.get("GIT_AUTHOR_EMAIL") or ""
    if not author_email and "@" in env.get("SCION_CREATOR", ""):
        author_email = env["SCION_CREATOR"].strip()
    if author_name:
        setdefault(env, "GIT_AUTHOR_NAME", author_name)
        setdefault(env, "GIT_COMMITTER_NAME", author_name)
        subprocess.run(["git", "config", "--global", "user.name", author_name], env=env, check=False,
                       timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if author_email:
        setdefault(env, "GIT_AUTHOR_EMAIL", author_email)
        setdefault(env, "GIT_COMMITTER_EMAIL", author_email)
        subprocess.run(["git", "config", "--global", "user.email", author_email], env=env, check=False,
                       timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


TESTCONTAINERS_SOCKET = Path("/run/testcontainers/docker.sock")


def setup_testcontainers(env, sock=TESTCONTAINERS_SOCKET):
    """Export DOCKER_HOST and Testcontainers settings when the rootless socket is mounted."""
    if not sock.is_socket():
        return
    setdefault(env, "DOCKER_HOST", f"unix://{sock}")
    setdefault(env, "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", str(sock))
    setdefault(env, "TESTCONTAINERS_HOST_OVERRIDE", "127.0.0.1")


def prepare(env):
    scratch = shared_dir(env, "scratchpad")
    # Projects created before build-cache existed fall back to the scratchpad.
    cache = shared_dir(env, "build-cache") or (scratch / "cache" if scratch else None)
    if cache:
        setup_build_cache(env, cache)
    setup_testcontainers(env)
    preserve_git_author(env)
    setdefault(env, "KATA_AUTHOR", env.get("SCION_AGENT_NAME") or env.get("SCION_AGENT_ID") or "scion")

    if scratch and scratch.is_dir():
        trace_file = scratch / "trace-id"
        try:
            if env.get("ASF_TRACE_ROOT", "").lower() == "true" and env.get("SCION_AGENT_ID"):
                setdefault(env, "TRACE_ID", env["SCION_AGENT_ID"])
                trace_file.write_text(env["TRACE_ID"] + "\n")
            elif trace_file.is_file():
                setdefault(env, "TRACE_ID", trace_file.read_text().strip())
        except OSError as error:
            print(f"asf-entrypoint: scratchpad not writable: {error}", file=sys.stderr)
    setdefault(env, "TRACE_ID", env.get("SCION_AGENT_ID") or str(uuid.uuid4()))

    return env


def main(argv):
    if not argv:
        print("usage: asf-entrypoint <command> [args...]", file=sys.stderr)
        return 2
    env = prepare(dict(os.environ))
    env.setdefault("ASF_REPORT_TO", report_to(env))
    register_kata_project(env)
    write_start_context(env)
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
