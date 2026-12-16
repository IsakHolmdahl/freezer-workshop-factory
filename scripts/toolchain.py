"""Private Go and Node.js for building Scion, downloaded into .toolchain/ when missing,
and Docker's buildx plugin when Docker lacks it (Linux).

The Scion build (`make -C scion all`) needs Go (the version in scion/go.mod) and
Node.js with npm (for the web UI). A machine that already has new enough versions
uses them; otherwise setup downloads the official release archives, checks their
SHA-256 and unpacks them under .toolchain/. Nothing is installed system wide and
no sudo is needed. Linux (including WSL2 on Windows) and macOS, x86-64 and arm64.

    python scripts/toolchain.py            # install what is missing, print the result
    python scripts/toolchain.py --dry-run  # only say what would be downloaded
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".toolchain"
GO_DIR = TOOLCHAIN / "go"
NODE_DIR = TOOLCHAIN / "node"
BIN_DIRS = (GO_DIR / "bin", NODE_DIR / "bin")

DEFAULT_GO = "1.26.1"
NODE_LINE = "22"      # release line downloaded when Node is missing
MIN_NODE = (20, 0)    # scion/web/package.json engines


class ToolchainError(Exception):
    pass


def activate(env=None) -> None:
    """Put the private toolchain first on PATH (no-op for parts not installed)."""
    env = os.environ if env is None else env
    parts = env.get("PATH", "").split(os.pathsep)
    for directory in reversed(BIN_DIRS):
        if directory.is_dir() and str(directory) not in parts:
            parts.insert(0, str(directory))
    env["PATH"] = os.pathsep.join(parts)


def required_go(go_mod: Path = ROOT / "scion" / "go.mod") -> str:
    try:
        match = re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)\s*$", go_mod.read_text(), re.MULTILINE)
    except OSError:
        match = None
    return match.group(1) if match else DEFAULT_GO


def _numbers(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(g) for g in match.groups() if g is not None) if match else ()


def _output(argv: list[str]) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def go_ok(minimum: str | None = None) -> bool:
    if not shutil.which("go"):
        return False
    # GOTOOLCHAIN=local: report the installed Go, not one it would fetch for go.mod.
    found = _numbers(_output(["env", "GOTOOLCHAIN=local", "go", "version"]))
    return bool(found) and found[:2] >= _numbers(minimum or required_go())[:2]


def node_ok() -> bool:
    if not (shutil.which("node") and shutil.which("npm")):
        return False
    found = _numbers(_output(["node", "--version"]))
    return bool(found) and found[:2] >= MIN_NODE


def platform_names() -> tuple[str, str, str]:
    """(os, Go arch, Node arch) for the release archives."""
    system = {"darwin": "darwin", "linux": "linux"}.get(sys.platform)
    if system is None:
        raise ToolchainError(f"no Go/Node download for {sys.platform}; on Windows run setup inside WSL2 "
                             "(.\\setup.ps1)")
    machine = platform.machine().lower()
    arch = {"x86_64": ("amd64", "x64"), "amd64": ("amd64", "x64"),
            "arm64": ("arm64", "arm64"), "aarch64": ("arm64", "arm64")}.get(machine)
    if arch is None:
        raise ToolchainError(f"no Go/Node download for CPU {machine}; install Go and Node.js yourself")
    return system, *arch


def go_archive() -> tuple[str, str]:
    system, arch, _ = platform_names()
    name = f"go{required_go()}.{system}-{arch}.tar.gz"
    return name, f"https://dl.google.com/go/{name}"


def _fetch(url: str) -> bytes:
    response = requests.get(url, timeout=60)
    response.raise_for_status()
    return response.content


def _download(url: str, target: Path) -> str:
    digest = hashlib.sha256()
    with requests.get(url, stream=True, timeout=60) as response, target.open("wb") as out:
        response.raise_for_status()
        for chunk in response.iter_content(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def node_archive() -> tuple[str, str, str]:
    """(file name, URL, sha256) of the newest release of NODE_LINE for this machine."""
    system, _, arch = platform_names()
    base = f"https://nodejs.org/dist/latest-v{NODE_LINE}.x"
    suffix = f"-{system}-{arch}.tar.gz"
    for line in _fetch(f"{base}/SHASUMS256.txt").decode().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("node-v") and parts[1].endswith(suffix):
            return parts[1], f"{base}/{parts[1]}", parts[0]
    raise ToolchainError(f"no Node.js {NODE_LINE} archive for {system}-{arch} at {base}")


def _unpack(archive: Path, top: str, target: Path) -> None:
    """Extract the archive's single top folder `top` to `target`, replacing it."""
    with tempfile.TemporaryDirectory(dir=TOOLCHAIN) as scratch:
        with tarfile.open(archive) as tar:
            if hasattr(tarfile, "data_filter"):
                tar.extractall(scratch, filter="data")
            else:  # Python without extraction filters: refuse paths leaving the folder
                for member in tar.getmembers():
                    resolved = (Path(scratch) / member.name).resolve()
                    if not resolved.is_relative_to(Path(scratch).resolve()):
                        raise ToolchainError(f"unsafe path in {archive.name}: {member.name}")
                tar.extractall(scratch)
        if target.exists():
            shutil.rmtree(target)
        (Path(scratch) / top).rename(target)


def _install(name: str, url: str, sha256: str, top: str, target: Path, log) -> None:
    TOOLCHAIN.mkdir(exist_ok=True)
    log(f"downloading {url}")
    with tempfile.TemporaryDirectory(dir=TOOLCHAIN) as scratch:
        archive = Path(scratch) / name
        got = _download(url, archive)
        if got != sha256:
            raise ToolchainError(f"checksum mismatch for {name}: expected {sha256}, got {got}")
        _unpack(archive, top, target)


def install_go(log=print) -> None:
    name, url = go_archive()
    sha256 = _fetch(f"{url}.sha256").decode().split()[0]
    _install(name, url, sha256, "go", GO_DIR, log)


def install_node(log=print) -> None:
    name, url, sha256 = node_archive()
    _install(name, url, sha256, name.removesuffix(".tar.gz"), NODE_DIR, log)


def missing() -> list[str]:
    """Tools the Scion build still lacks, after the private toolchain is on PATH."""
    activate()
    return [tool for tool, ok in (("go", go_ok), ("node", node_ok)) if not ok()]


def ensure(dry_run: bool = False, log=print) -> list[str]:
    """Download what is missing; returns the names installed (or that would be)."""
    needed = missing()
    if dry_run or not needed:
        return needed
    try:
        if "go" in needed:
            install_go(log)
        if "node" in needed:
            install_node(log)
    except (OSError, requests.RequestException) as error:
        raise ToolchainError(f"download failed: {error}") from None
    activate()
    still = [tool for tool, ok in (("go", go_ok), ("node", node_ok)) if tool in needed and not ok()]
    if still:
        raise ToolchainError(f"{', '.join(still)} still not usable after installing into {TOOLCHAIN}")
    return needed


# --- Docker buildx ------------------------------------------------------------
# The Scion and agent Dockerfiles need BuildKit, which `docker build` runs through the
# buildx plugin. Docker Desktop ships it; Docker Engine from distribution packages
# (Ubuntu's docker.io, for example) may not. The CLI loads plugins from the user's own
# plugin folder first, so a download there fixes a missing or broken one without sudo.

BUILDX_RELEASES = "https://github.com/docker/buildx/releases"


def docker_plugin_dir() -> Path:
    return Path(os.environ.get("DOCKER_CONFIG") or Path.home() / ".docker") / "cli-plugins"


def buildx_ok() -> bool:
    try:
        return subprocess.run(["docker", "buildx", "version"], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def buildx_release() -> tuple[str, str, str]:
    """(file name, URL, sha256) of the latest buildx for this Linux machine."""
    system, arch, _ = platform_names()
    if system != "linux":
        raise ToolchainError("docker buildx is missing or broken: Docker Desktop includes it; "
                             "update or reinstall Docker Desktop")
    # The /latest page redirects to /tag/<version>; no API call (and no rate limit).
    response = requests.head(f"{BUILDX_RELEASES}/latest", allow_redirects=False, timeout=60)
    tag = response.headers.get("location", "").rstrip("/").rsplit("/", 1)[-1]
    if not tag.startswith("v"):
        raise ToolchainError(f"could not find the latest buildx release at {BUILDX_RELEASES}")
    name = f"buildx-{tag}.{system}-{arch}"
    base = f"{BUILDX_RELEASES}/download/{tag}"
    for line in _fetch(f"{base}/checksums.txt").decode().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return name, f"{base}/{name}", parts[0]
    raise ToolchainError(f"no checksum for {name} in {base}/checksums.txt")


def install_buildx(log=print) -> Path:
    name, url, sha256 = buildx_release()
    target = docker_plugin_dir() / "docker-buildx"
    target.parent.mkdir(parents=True, exist_ok=True)
    log(f"downloading {url}")
    partial = target.with_name(".docker-buildx.download")
    got = _download(url, partial)
    if got != sha256:
        partial.unlink()
        raise ToolchainError(f"checksum mismatch for {name}: expected {sha256}, got {got}")
    partial.chmod(0o755)
    partial.replace(target)
    return target


def ensure_buildx(dry_run: bool = False, log=print) -> Path | None:
    """Install buildx into the user's Docker plugin folder when it is missing or broken.

    Returns where it was installed (or would be), or None when it already works."""
    if buildx_ok():
        return None
    target = docker_plugin_dir() / "docker-buildx"
    if dry_run:
        return target
    try:
        install_buildx(log)
    except (OSError, requests.RequestException) as error:
        raise ToolchainError(f"buildx download failed: {error}") from None
    if not buildx_ok():
        raise ToolchainError(f"docker buildx still fails after installing {target}")
    return target


def main(argv=None) -> int:
    dry_run = "--dry-run" in (argv if argv is not None else sys.argv[1:])
    try:
        installed = ensure(dry_run=dry_run)
    except ToolchainError as error:
        print(f"toolchain: {error}", file=sys.stderr)
        return 1
    verb = "would install" if dry_run else "installed"
    print(f"toolchain: {verb} {', '.join(installed)} into {TOOLCHAIN}" if installed
          else "toolchain: Go and Node.js already available")
    return 0


if __name__ == "__main__":
    sys.exit(main())
