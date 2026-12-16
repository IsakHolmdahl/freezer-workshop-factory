#!/usr/bin/env python3
"""Unit tests for asf-entrypoint.py: python3 -m unittest asf_entrypoint_test."""
import importlib.util
import tempfile
import unittest
import unittest.mock
from pathlib import Path

spec = importlib.util.spec_from_file_location("asf_entrypoint", Path(__file__).with_name("asf-entrypoint.py"))
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


class PrepareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.base = {"SCION_SHARED_DIR_PATHS": f"other=/x,scratchpad={self.tmp}",
                     "SCION_AGENT_ID": "agent-1", "SCION_AGENT_NAME": "ab12-login-developer"}

    def test_scratchpad_env_and_issue_id(self):
        env = entry.prepare(dict(self.base))
        # no build-cache shared dir: falls back to scratchpad/cache
        self.assertEqual(env["ASF_BUILD_CACHE"], str(self.tmp / "cache"))
        self.assertEqual(env["KATA_ISSUE_ID"], "ab12")
        self.assertEqual(env["KATA_AUTHOR"], "ab12-login-developer")
        self.assertTrue((self.tmp / "cache/pnpm-store").is_dir())

    def test_build_cache_shared_dir(self):
        cache = Path(tempfile.mkdtemp())
        paths = f"scratchpad={self.tmp},build-cache={cache}"
        env = entry.prepare({**self.base, "SCION_SHARED_DIR_PATHS": paths, "PIP_CACHE_DIR": "/mine"})
        self.assertEqual(env["GRADLE_USER_HOME"], str(cache / "gradle"))
        self.assertEqual(env["NPM_CONFIG_STORE_DIR"], str(cache / "pnpm-store"))
        self.assertEqual(env["PIP_CACHE_DIR"], "/mine")  # explicit values win
        self.assertEqual(env["ASF_BUILD_CACHE"], str(cache))

    def test_trace_root_shares_its_trace_id(self):
        root = entry.prepare({**self.base, "ASF_TRACE_ROOT": "true"})
        worker = entry.prepare({**self.base, "SCION_AGENT_ID": "agent-2"})
        self.assertEqual(root["TRACE_ID"], "agent-1")
        self.assertEqual(worker["TRACE_ID"], "agent-1")

    def test_registers_git_project_without_editing_checkout(self):
        env = {**self.base, "KATA_SERVER": "http://localhost:7777", "KATA_AUTH_TOKEN": "test",
               "SCION_PROJECT": "order-service", "KATA_ISSUE_ID": "fix2"}
        for remote in ("git@github.com:org/repo.git", "https://user@github.com:443/org/repo.git/"):
            with unittest.mock.patch.object(entry, "_run", return_value=remote), \
                    unittest.mock.patch.object(entry.requests, "post") as post:
                entry.prepare(env)
            self.assertEqual(post.call_args.kwargs["json"], {
                "name": "order-service", "actor": "ab12-login-developer",
                "alias": {"kind": "git", "identity": "github.com/org/repo"}})
            self.assertEqual(env["KATA_ISSUE_ID"], "fix2")
            self.assertEqual(env["ASF_KATA_PROJECT"], "order-service")

    def test_remote_less_project_uses_explicit_selection(self):
        env = {**self.base, "KATA_SERVER": "http://localhost:7777", "KATA_AUTH_TOKEN": "test",
               "SCION_PROJECT": "demo"}
        with unittest.mock.patch.object(entry, "_run", return_value=None), \
                unittest.mock.patch.object(entry.requests, "post") as post:
            entry.prepare(env)
            self.assertNotIn("alias", post.call_args.kwargs["json"])
            self.assertEqual(env["ASF_KATA_PROJECT"], "demo")

    def test_gh_uses_the_git_token(self):
        env = entry.prepare({**self.base, "GITHUB_TOKEN": "ghp_x"})
        self.assertEqual(env["GH_TOKEN"], "ghp_x")
        self.assertEqual(env["GITHUB_TOKEN"], "ghp_x")  # opencode-launch.sh hides it from OpenCode
        env = entry.prepare({**self.base, "GITHUB_TOKEN": "ghp_x", "GH_TOKEN": "mine"})
        self.assertEqual(env["GH_TOKEN"], "mine")  # an explicit GH_TOKEN wins
        self.assertNotIn("GH_TOKEN", entry.prepare(dict(self.base)))

    def test_without_scratchpad(self):
        env = entry.prepare({"SCION_AGENT_ID": "a"})
        self.assertNotIn("KATA_ISSUE_ID", env)
        self.assertEqual(env["TRACE_ID"], "a")

    def test_testcontainers_socket_sets_docker_env(self):
        import socket as sockmod
        sock_path = self.tmp / "docker.sock"
        srv = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
        self.addCleanup(srv.close)
        srv.bind(str(sock_path))
        env: dict[str, str] = {}
        entry.setup_testcontainers(env, sock_path)
        self.assertEqual(env["DOCKER_HOST"], f"unix://{sock_path}")
        self.assertEqual(env["TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE"], str(sock_path))
        self.assertEqual(env["TESTCONTAINERS_HOST_OVERRIDE"], "127.0.0.1")

    def test_preserves_git_author_identity(self):
        env = {"ASF_GIT_AUTHOR_NAME": "Jane Dev", "SCION_CREATOR": "jane@example.com"}
        calls = []
        with unittest.mock.patch.object(entry.subprocess, "run", lambda argv, **kw: calls.append(argv)):
            entry.preserve_git_author(env)
        self.assertEqual(env["GIT_AUTHOR_NAME"], "Jane Dev")
        self.assertEqual(env["GIT_COMMITTER_NAME"], "Jane Dev")
        self.assertEqual(env["GIT_AUTHOR_EMAIL"], "jane@example.com")
        self.assertEqual(env["GIT_COMMITTER_EMAIL"], "jane@example.com")
        self.assertIn(["git", "config", "--global", "user.name", "Jane Dev"], calls)
        self.assertIn(["git", "config", "--global", "user.email", "jane@example.com"], calls)


class ExtraPackagesTest(unittest.TestCase):
    def test_block_has_tools_memories_and_is_replaced(self):
        home = Path(tempfile.mkdtemp())
        tools = Path(tempfile.mkdtemp())
        (tools / "pnpm.md").write_text("### Node and pnpm\n- pnpm 10")
        agents = home / ".config/opencode/AGENTS.md"
        agents.parent.mkdir(parents=True)
        agents.write_text("role instructions\n")
        outputs = {"kata": '{"issues":[{"title":"blocker:pnpm","body":"use pnpm for svc-a"}]}'}
        fake = lambda argv, env, cwd=None: outputs[argv[0]]
        env = {"HOME": str(home), "KATA_SERVER": "http://localhost:7777", "KATA_AUTH_TOKEN": "test", "SCION_AGENT_WORKSPACE": "/nonexistent",
               "SCION_CREATOR": "jeger@example.com"}
        with unittest.mock.patch.object(entry, "TOOLS_DIR", tools), unittest.mock.patch.object(entry, "_run", fake):
            entry.write_start_context(env)
            outputs["kata"] = '{"issues":[{"title":"blocker:pnpm","body":"second"}]}'
            entry.write_start_context(env)
        text = agents.read_text()
        self.assertTrue(text.startswith(entry.CONTEXT_START))  # block first, role instructions after
        self.assertTrue(text.rstrip().endswith("role instructions"))
        self.assertEqual(text.count(entry.CONTEXT_START), 1)
        self.assertIn("pnpm 10", text)
        self.assertIn("second", text)
        self.assertNotIn("svc-a", text)
        self.assertIn("blocker:pnpm", text)
        self.assertLess(text.index("your terminal is never read"), text.index("Build tools"))
        self.assertIn("Report to: `@jeger@example.com`", text)
        self.assertEqual(entry.report_to({"SCION_CREATOR": "coord-1"}), "agent:coord-1")


if __name__ == "__main__":
    unittest.main()
