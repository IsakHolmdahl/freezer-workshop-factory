#!/usr/bin/env python3
"""Prepare Kata, the shared MLflow trace, build caches and OpenCode start context."""
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import requests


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


def git_alias(remote):
    """Kata git aliases are host/path, without user info, port, or .git."""
    if not remote:
        return None
    if "://" not in remote:
        # SCP syntax (git@host:org/project.git); local filesystem paths have no alias.
        host, sep, path = remote.partition(":")
        if not sep or "/" in host:
            return None
        remote = f"ssh://{host}/{path}"
    parsed = urlsplit(remote)
    path = parsed.path.strip("/").removesuffix(".git")
    if parsed.hostname and path:
        return {"kind": "git", "identity": f"{parsed.hostname}/{path}"}
    return None


def setup_kata(env):
    """Register the project without writing to the agent's checkout."""
    name = env.get("SCION_AGENT_NAME", "")
    setdefault(env, "KATA_AUTHOR", name or env.get("SCION_AGENT_ID") or "scion")
    match = re.match(r"^([a-z0-9]{4,})-[a-z0-9-]+-[a-z0-9-]+$", name)
    if match and env.get("ASF_TRACE_ROOT", "").lower() != "true":
        setdefault(env, "KATA_ISSUE_ID", match.group(1))
    project = env.get("SCION_PROJECT") or env.get("SCION_PROJECT_ID")
    setdefault(env, "ASF_KATA_PROJECT", project)
    if not project or not env.get("KATA_SERVER") or not env.get("KATA_AUTH_TOKEN"):
        return
    workspace = env.get("SCION_AGENT_WORKSPACE")
    remote = _run(["git", "remote", "get-url", "origin"], env, cwd=workspace)
    if not remote:
        remotes = _run(["git", "remote"], env, cwd=workspace)
        if remotes:
            remote = _run(["git", "remote", "get-url", remotes.splitlines()[0]], env, cwd=workspace)
    payload = {"name": project, "actor": env["KATA_AUTHOR"]}
    try:
        alias = git_alias(remote)
        if alias:
            payload["alias"] = alias
        response = requests.post(env["KATA_SERVER"].rstrip("/") + "/api/v1/projects", json=payload,
                                 headers={"Authorization": "Bearer " + env["KATA_AUTH_TOKEN"]}, timeout=5)
        response.raise_for_status()
    except (requests.RequestException, ValueError) as error:
        print(f"asf-entrypoint: Kata registration failed: {type(error).__name__}", file=sys.stderr)


CONTEXT_START = "<!-- asf:start-context -->"
CONTEXT_END = "<!-- asf:end-context -->"
TOOLS_DIR = Path("/etc/scion-tools")
# How this deployment works, for every role: Scion runs the agent in a terminal
# nobody watches. Role behaviour stays in templates/skills.
TERMINAL_RULES = """\
## Hard rule: your terminal is never read

No human or agent reads anything you write in this session, including your final
answer and the end-of-turn reply. The only channels anyone sees are `scion message`
(humans and agents) and Kata issue comments (work records).

- Write no prose here: no plans, progress notes, summaries or final answers.
- Every turn that produces a result, a question or a status for someone ends with
  `scion message`, then `sciontool status ask_user|blocked|task_completed`, then
  stop without a text reply.
- Report to: {report_to}. Use it whenever no other recipient applies (no conversation
  `conv:<id>` to reply to, no completion recipient in a brief); it is valid for your
  first task too.
"""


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
    """Markdown for this start: terminal rule, available build tools and the project's Kata blocker memories."""
    parts = [TERMINAL_RULES.format(report_to=f"`{report_to(env)}`"), "## Build tools in this image", ""]
    notes = sorted(TOOLS_DIR.glob("*.md")) if TOOLS_DIR.is_dir() else []
    parts += [n.read_text().strip() + "\n" for n in notes] or ["(no tool notes found)\n"]
    if env.get("DOCKER_HOST"):
        parts.append(f"Testcontainers / Docker: `{env['DOCKER_HOST']}` (rootless host socket).\n")
    if env.get("ASF_KATA_PROJECT"):
        parts.append(f"Kata project: `{env['ASF_KATA_PROJECT']}` (selected automatically).")
    parts += ["## Project blocker memories (Kata)", ""]
    memories = None
    if env.get("KATA_SERVER") and env.get("KATA_AUTH_TOKEN"):
        result = _run(["kata", "list", "--status", "open", "--label", "blocker-memory", "--json"], env)
        if result:
            try:
                memories = "\n".join(f"- {i['title']}: {i['body']}" for i in json.loads(result)["issues"])
            except (ValueError, KeyError, TypeError):
                pass
    if memories is None:
        parts.append("Not loaded; check `kata list --label blocker-memory --status open --json`.")
    else:
        parts.append(memories[:2000] or "No blocker memories recorded yet.")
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


def setup_gh_auth(env):
    """Let `gh` use the git token as GH_TOKEN.

    opencode-launch.sh (upstream) moves GITHUB_TOKEN to SCION_GIT_TOKEN so OpenCode
    does not pick it up as a GitHub Copilot credential; git keeps working through
    its credential helper, but `gh` would be unauthenticated. OpenCode does not
    read GH_TOKEN. With a GitHub App, the image's gh wrapper (sciontool
    gh-wrapper) replaces it with a fresh App token on every call.
    """
    setdefault(env, "GH_TOKEN", env.get("GITHUB_TOKEN"))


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
    setup_gh_auth(env)
    preserve_git_author(env)
    setup_kata(env)
    if scratch:
        trace_file = scratch / "trace-id"
        try:
            if env.get("ASF_TRACE_ROOT", "").lower() == "true" and env.get("SCION_AGENT_ID"):
                setdefault(env, "TRACE_ID", env["SCION_AGENT_ID"])
                trace_file.write_text(env["TRACE_ID"] + "\n")
            elif trace_file.is_file():
                setdefault(env, "TRACE_ID", trace_file.read_text().strip())
        except OSError as error:
            print(f"asf-entrypoint: cannot share trace ID: {error}", file=sys.stderr)
    setdefault(env, "TRACE_ID", env.get("SCION_AGENT_ID") or str(uuid.uuid4()))

    return env


def main(argv):
    if not argv:
        print("usage: asf-entrypoint <command> [args...]", file=sys.stderr)
        return 2
    env = prepare(dict(os.environ))
    env.setdefault("ASF_REPORT_TO", report_to(env))
    write_start_context(env)
    os.execvpe(argv[0], argv, env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
