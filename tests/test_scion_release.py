"""Tests for the prebuilt Scion release build (scripts/scion-release.py). Nothing is compiled."""
import gzip
import hashlib
import importlib.util
from pathlib import Path

import prebuilt

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("scion_release", ROOT / "scripts" / "scion-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_targets_cover_what_setup_downloads():
    assert set(release.TARGETS) == {"linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64"}
    for system, machine in [("Linux", "x86_64"), ("Linux", "aarch64"), ("Darwin", "arm64"), ("Darwin", "x86_64")]:
        assert prebuilt.host_target(system, machine) in release.TARGETS


def test_go_build_is_static_and_cross_compiled():
    argv, env = release.go_build_command("darwin-arm64", "-X v.Commit=abc", Path("/out/scion"))
    assert argv[:2] == ["go", "build"] and argv[-1] == "./cmd/scion"
    assert argv[argv.index("-ldflags") + 1] == "-X v.Commit=abc"
    assert (env["CGO_ENABLED"], env["GOOS"], env["GOARCH"]) == ("0", "darwin", "arm64")


def test_pack_is_reproducible_and_matches_what_setup_verifies(tmp_path):
    binary = tmp_path / "scion-linux-arm64"
    binary.write_bytes(b"\x7fELF binary")
    first = release.pack(binary, tmp_path, "linux-arm64")
    data = (tmp_path / "scion-linux-arm64.gz").read_bytes()
    assert release.pack(binary, tmp_path, "linux-arm64") == first
    assert first == ("scion-linux-arm64.gz", hashlib.sha256(data).hexdigest())
    assert gzip.decompress(data) == b"\x7fELF binary"
    sums = release.write_sums(tmp_path, [first])
    assert prebuilt.parse_sums(sums.read_text()) == {"scion-linux-arm64.gz": first[1]}
