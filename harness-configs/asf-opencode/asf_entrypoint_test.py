#!/usr/bin/env python3
"""Unit tests for asf-entrypoint.py: python3 -m unittest asf_entrypoint_test."""
import importlib.util
import json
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
                     "SCION_AGENT_ID": "agent-1", "SCION_AGENT_NAME": "abc4-login-developer"}

    def test_scratchpad_env_and_kata_author(self):
        env = entry.prepare(dict(self.base))
        # no build-cache shared dir: falls back to scratchpad/cache
        self.assertEqual(env["ASF_BUILD_CACHE"], str(self.tmp / "cache"))
        self.assertEqual(env["KATA_AUTHOR"], "abc4-login-developer")
        self.assertNotIn("KATA_ISSUE_ID", env)  # workers take the issue ref from their assignment
        self.assertTrue((self.tmp / "cache/pnpm-store").is_dir())
        self.assertEqual(entry.prepare({**self.base, "KATA_AUTHOR": "me"})["KATA_AUTHOR"], "me")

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

    def test_without_scratchpad(self):
        env = entry.prepare({"SCION_AGENT_ID": "a"})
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


class KataProjectTest(unittest.TestCase):
    def test_normalize_git_remote(self):
        norm = entry.normalize_git_remote
        self.assertEqual(norm("https://x:tok@github.com/Org/Repo.git"), "github.com/Org/Repo")
        self.assertEqual(norm("git@github.com:org/repo.git"), "github.com/org/repo")
        self.assertEqual(norm("ssh://git@host.example:2222/a/b/"), "host.example/a/b")
        self.assertIsNone(norm(""))
        self.assertIsNone(norm("/local/path"))

    def test_registers_git_alias(self):
        sent = {}

        class Response:
            status = 201
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(request, timeout):
            sent.update(url=request.full_url, body=json.loads(request.data),
                        auth=request.get_header("Authorization"))
            return Response()
        env = {"KATA_SERVER": "http://127.0.0.1:7777/", "KATA_AUTH_TOKEN": "tok",
               "SCION_PROJECT": "order-service-api", "KATA_AUTHOR": "abc4-login-developer"}
        with unittest.mock.patch.object(entry.urllib.request, "urlopen", fake_urlopen):
            self.assertTrue(entry.register_kata_project(env, remote="git@github.com:org/order-service-api.git"))
        self.assertEqual(sent["url"], "http://127.0.0.1:7777/api/v1/projects")
        self.assertEqual(sent["auth"], "Bearer tok")
        self.assertEqual(sent["body"], {"name": "order-service-api", "actor": "abc4-login-developer",
                                        "alias": {"kind": "git", "identity": "github.com/org/order-service-api"}})

    def test_registration_is_best_effort(self):
        env = {"KATA_SERVER": "http://127.0.0.1:1", "SCION_PROJECT": "p"}
        self.assertFalse(entry.register_kata_project({}, remote="git@github.com:o/r"))
        self.assertFalse(entry.register_kata_project(env, remote=""))

        def boom(*a, **k):
            raise entry.urllib.error.URLError("refused")
        with unittest.mock.patch.object(entry.urllib.request, "urlopen", boom):
            self.assertFalse(entry.register_kata_project(env, remote="git@github.com:o/r"))


class ExtraPackagesTest(unittest.TestCase):
    def test_block_has_tools_and_kata_rules_and_is_replaced(self):
        home = Path(tempfile.mkdtemp())
        tools = Path(tempfile.mkdtemp())
        (tools / "pnpm.md").write_text("### Node and pnpm\n- pnpm 10")
        agents = home / ".config/opencode/AGENTS.md"
        agents.parent.mkdir(parents=True)
        agents.write_text("role instructions\n")
        env = {"HOME": str(home), "SCION_AGENT_WORKSPACE": "/nonexistent",
               "SCION_CREATOR": "jeger@example.com"}
        with unittest.mock.patch.object(entry, "TOOLS_DIR", tools):
            entry.write_start_context(env)
            (tools / "pnpm.md").write_text("### Node and pnpm\n- pnpm 11")
            entry.write_start_context(env)
        text = agents.read_text()
        self.assertTrue(text.startswith(entry.CONTEXT_START))  # block first, role instructions after
        self.assertTrue(text.rstrip().endswith("role instructions"))
        self.assertEqual(text.count(entry.CONTEXT_START), 1)
        self.assertIn("pnpm 11", text)
        self.assertNotIn("pnpm 10", text)
        self.assertIn("--label blocker-memory", text)
        self.assertIn("kata init", text)
        self.assertLess(text.index("your terminal is never read"), text.index("Build tools"))
        self.assertIn("Report to: `@jeger@example.com`", text)
        self.assertEqual(entry.report_to({"SCION_CREATOR": "coord-1"}), "agent:coord-1")


if __name__ == "__main__":
    unittest.main()
