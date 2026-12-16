#!/usr/bin/env python3
"""Build the prebuilt Scion binaries that CI publishes as GitHub release assets.

The release `scion-<commit>` (commit of the configured Scion source, SCION_SOURCE_REF)
holds one gzipped binary per platform, web UI embedded, and SHA256SUMS; setup downloads
the one for its machine (scripts/prebuilt.py). Used by .github/workflows/build.yml.

    scion-release.py tag                          # release tag for the configured source
    scion-release.py build --out dist             # web UI + every target into dist/
    scion-release.py build --out dist --targets linux-arm64
"""
import argparse
import gzip
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_plan  # noqa: E402
import prebuilt  # noqa: E402
import scion_source  # noqa: E402

SCION_DIR = image_plan.ROOT / image_plan.SCION
TARGETS = ("linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64")


def run(argv, **kwargs):
    print("+ " + " ".join(str(a) for a in argv), flush=True)
    return subprocess.run([str(a) for a in argv], check=True, **kwargs)


def ldflags(scion_dir=SCION_DIR):
    """The flags `make build` uses (version, commit, build time)."""
    return subprocess.run(["./hack/version.sh"], cwd=scion_dir, capture_output=True, text=True,
                          check=True).stdout.strip()


def go_build_command(target, flags, output):
    system, arch = target.split("-")
    env = {**os.environ, "CGO_ENABLED": "0", "GOOS": system, "GOARCH": arch}
    return ["go", "build", "-buildvcs=false", "-ldflags", flags, "-o", str(output), "./cmd/scion"], env


def pack(binary: Path, out_dir: Path, target: str) -> tuple[str, str]:
    """Gzip `binary` as scion-<target>.gz (reproducible: no name or time in the header)."""
    asset = out_dir / prebuilt.asset_name(target)
    with binary.open("rb") as source, asset.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as out:
            shutil.copyfileobj(source, out)
    return asset.name, hashlib.sha256(asset.read_bytes()).hexdigest()


def write_sums(out_dir: Path, sums) -> Path:
    path = out_dir / "SHA256SUMS"
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(sums)))
    return path


def fetch_version_tag(scion_dir=SCION_DIR):
    """Make a tag SCION_SOURCE_REF known locally (CI clones without tags), for `scion version`."""
    ref = scion_source.source_ref()
    if ref and not ref.startswith("-"):
        subprocess.run(["git", "-C", str(scion_dir), "fetch", "--quiet", "--depth=1", "origin", "tag", ref],
                       capture_output=True)


def build(out_dir: Path, targets, skip_web=False):
    scion_source.ensure_source()
    fetch_version_tag()
    commit, reason = prebuilt.scion_source_commit()
    if not commit:
        raise SystemExit(f"cannot build a release: {reason}")
    if not skip_web:
        run(["make", "-C", SCION_DIR, "web"])
        scion_source.restore_build_placeholders(SCION_DIR)
    flags = ldflags()
    out_dir.mkdir(parents=True, exist_ok=True)
    sums = []
    for target in targets:
        binary = out_dir / f"scion-{target}"
        argv, env = go_build_command(target, flags, binary.resolve())
        run(argv, cwd=SCION_DIR, env=env)
        sums.append(pack(binary, out_dir, target))
        binary.unlink()
    write_sums(out_dir, sums)
    print(f"release {prebuilt.release_tag(commit)}: {', '.join(name for name, _ in sums)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tag")
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--targets", default=",".join(TARGETS))
    build_parser.add_argument("--skip-web", action="store_true", help="web/dist is already built")
    args = parser.parse_args(argv)
    if args.command == "tag":
        commit, reason = prebuilt.scion_source_commit()
        if not commit:
            raise SystemExit(reason)
        print(prebuilt.release_tag(commit))
        return 0
    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    unknown = set(targets) - set(TARGETS)
    if unknown:
        parser.error(f"unknown target(s): {', '.join(sorted(unknown))}")
    build(args.out, targets, skip_web=args.skip_web)
    return 0


if __name__ == "__main__":
    sys.exit(main())
