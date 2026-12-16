"""Tests for the private Go/Node.js toolchain. Downloads are replaced by fakes."""
import hashlib
import io
import tarfile
from pathlib import Path

import pytest

import toolchain


@pytest.fixture
def private(monkeypatch, tmp_path):
    monkeypatch.setattr(toolchain, "TOOLCHAIN", tmp_path)
    monkeypatch.setattr(toolchain, "GO_DIR", tmp_path / "go")
    monkeypatch.setattr(toolchain, "NODE_DIR", tmp_path / "node")
    monkeypatch.setattr(toolchain, "BIN_DIRS", (tmp_path / "go/bin", tmp_path / "node/bin"))
    return tmp_path


def archive(top: str, files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


@pytest.mark.parametrize("system,machine,expected", [
    ("darwin", "arm64", ("darwin", "arm64", "arm64")),
    ("darwin", "x86_64", ("darwin", "amd64", "x64")),
    ("linux", "aarch64", ("linux", "arm64", "arm64")),
    ("linux", "x86_64", ("linux", "amd64", "x64")),
])
def test_platform_names_cover_macos_and_linux(monkeypatch, system, machine, expected):
    monkeypatch.setattr(toolchain.sys, "platform", system)
    monkeypatch.setattr(toolchain.platform, "machine", lambda: machine)
    assert toolchain.platform_names() == expected


def test_native_windows_points_to_wsl(monkeypatch):
    monkeypatch.setattr(toolchain.sys, "platform", "win32")
    with pytest.raises(toolchain.ToolchainError, match="WSL2"):
        toolchain.platform_names()


def test_go_version_comes_from_go_mod(tmp_path):
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.27.2\n")
    assert toolchain.required_go(tmp_path / "go.mod") == "1.27.2"
    assert toolchain.required_go(tmp_path / "missing") == toolchain.DEFAULT_GO


def test_activate_prepends_only_installed_parts(private):
    (private / "node/bin").mkdir(parents=True)
    env = {"PATH": "/usr/bin"}
    toolchain.activate(env)
    toolchain.activate(env)
    assert env["PATH"] == f"{private / 'node/bin'}:/usr/bin"


def test_install_unpacks_and_checks_sha(private, monkeypatch):
    data = archive("go", {"bin/go": "#!/bin/sh\n"})

    def download(url, target):
        target.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(toolchain, "_download", download)
    toolchain._install("go.tar.gz", "https://x/go.tar.gz", hashlib.sha256(data).hexdigest(),
                       "go", private / "go", log=lambda *_: None)
    assert (private / "go/bin/go").read_text() == "#!/bin/sh\n"
    with pytest.raises(toolchain.ToolchainError, match="checksum"):
        toolchain._install("go.tar.gz", "https://x/go.tar.gz", "0" * 64, "go", private / "go",
                           log=lambda *_: None)
    assert (private / "go/bin/go").exists()  # a failed download keeps the old install


def test_ensure_downloads_only_what_is_missing(private, monkeypatch):
    installed = []
    state = {"go": True, "node": False}
    monkeypatch.setattr(toolchain, "go_ok", lambda: state["go"])
    monkeypatch.setattr(toolchain, "node_ok", lambda: state["node"])
    monkeypatch.setattr(toolchain, "install_go", lambda log: installed.append("go"))
    monkeypatch.setattr(toolchain, "install_node", lambda log: installed.append("node") or state.update(node=True))
    assert toolchain.ensure(dry_run=True) == ["node"] and installed == []
    assert toolchain.ensure() == ["node"] and installed == ["node"]
    assert toolchain.ensure() == []


def test_ensure_reports_a_failed_download(private, monkeypatch):
    monkeypatch.setattr(toolchain, "go_ok", lambda: False)
    monkeypatch.setattr(toolchain, "node_ok", lambda: True)

    def offline(log):
        raise OSError("network unreachable")

    monkeypatch.setattr(toolchain, "install_go", offline)
    with pytest.raises(toolchain.ToolchainError, match="network unreachable"):
        toolchain.ensure()


# --- docker buildx -----------------------------------------------------------------

class FakeResponse:
    def __init__(self, headers=None):
        self.headers = headers or {}


@pytest.fixture
def linux_amd64(monkeypatch):
    monkeypatch.setattr(toolchain.sys, "platform", "linux")
    monkeypatch.setattr(toolchain.platform, "machine", lambda: "x86_64")


def test_buildx_release_follows_latest_redirect_and_reads_checksum(linux_amd64, monkeypatch):
    monkeypatch.setattr(toolchain.requests, "head", lambda url, **kw: FakeResponse(
        {"location": "https://github.com/docker/buildx/releases/tag/v0.39.1"}))
    monkeypatch.setattr(toolchain, "_fetch", lambda url: (
        b"aaa *buildx-v0.39.1.linux-arm64\nbbb *buildx-v0.39.1.linux-amd64\n"))
    name, url, sha = toolchain.buildx_release()
    assert name == "buildx-v0.39.1.linux-amd64" and sha == "bbb"
    assert url.endswith("/download/v0.39.1/buildx-v0.39.1.linux-amd64")


def test_buildx_on_macos_points_to_docker_desktop(monkeypatch):
    monkeypatch.setattr(toolchain.sys, "platform", "darwin")
    monkeypatch.setattr(toolchain.platform, "machine", lambda: "arm64")
    with pytest.raises(toolchain.ToolchainError, match="Docker Desktop"):
        toolchain.buildx_release()


def test_buildx_installs_executable_into_user_plugin_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path))
    state = {"ok": False}
    monkeypatch.setattr(toolchain, "buildx_ok", lambda: state["ok"])
    monkeypatch.setattr(toolchain, "buildx_release", lambda: ("buildx", "https://x/buildx",
                                                              hashlib.sha256(b"bin").hexdigest()))

    def download(url, target):
        target.write_bytes(b"bin")
        state["ok"] = True
        return hashlib.sha256(b"bin").hexdigest()

    monkeypatch.setattr(toolchain, "_download", download)
    assert toolchain.ensure_buildx(dry_run=True) == tmp_path / "cli-plugins/docker-buildx"
    assert not (tmp_path / "cli-plugins/docker-buildx").exists()
    target = toolchain.ensure_buildx(log=lambda *_: None)
    assert target.read_bytes() == b"bin" and target.stat().st_mode & 0o111
    assert toolchain.ensure_buildx() is None  # works now: nothing to do


def test_buildx_checksum_mismatch_installs_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path))
    monkeypatch.setattr(toolchain, "buildx_ok", lambda: False)
    monkeypatch.setattr(toolchain, "buildx_release", lambda: ("buildx", "https://x/buildx", "0" * 64))
    monkeypatch.setattr(toolchain, "_download", lambda url, target: target.write_bytes(b"evil") and "1" * 64)
    with pytest.raises(toolchain.ToolchainError, match="checksum"):
        toolchain.ensure_buildx(log=lambda *_: None)
    assert list((tmp_path / "cli-plugins").iterdir()) == []
