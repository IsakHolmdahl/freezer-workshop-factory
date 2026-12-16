#!/usr/bin/env python3
"""Build (and optionally push) all ASF container images in dependency order.

Used by .github/workflows/build.yml; runs locally too.

    ci-images.py list
    ci-images.py build --registry ghcr.io/isakholmdahl --tag sha-abc123 [--tag latest]
                       [--push --platforms linux/amd64,linux/arm64] [--only asf-opencode,...]

Without --push the images are built with plain `docker build` into the local
Docker (one platform), so later images can use earlier ones as their base.
With --push each image is built with `docker buildx build --push` for the given
platforms; bases are referenced by the first tag, which is pushed first.

Every image also gets its source tag (`src-<hash>`, see scripts/image_plan.py), which
`make setup` pulls. With --push, an image whose source tag is already in the registry
is not rebuilt: the new tags are added to the published image instead.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image_plan import (ROOT, SCION, TOOL_LAYERS, VARIANTS, Image, images,  # noqa: E402,F401
                        scion_commit, source_tags, with_bases)


def refs(image, registry, tags, source_tag=None):
    return [f"{registry}/{image.name}:{tag}" for tag in [*tags, *([source_tag] if source_tag else [])]]


def commands(image, registry, tags, push, platforms, source_tag=None, repository_url=None):
    build_args = list(image.args)
    if image.base:
        build_args.append(f"BASE_IMAGE={registry}/{image.base}:{tags[0]}")
    argv = (["docker", "buildx", "build", "--platform", image.platforms or platforms, "--push",
             "--cache-from", f"type=registry,ref={registry}/{image.name}:buildcache",
             "--cache-to", f"type=registry,ref={registry}/{image.name}:buildcache,mode=max"]
            if push else ["docker", "build"])
    if repository_url:  # links the GHCR package to the repository (and its visibility)
        argv += ["--label", f"org.opencontainers.image.source={repository_url}"]
    for arg in build_args:
        argv += ["--build-arg", arg]
    for ref in refs(image, registry, tags, source_tag):
        argv += ["-t", ref]
    return argv + ["-f", image.dockerfile, image.context]


def retag_command(image, registry, tags, source_tag):
    """Point the new tags at the already published multi-platform image (no rebuild)."""
    argv = ["docker", "buildx", "imagetools", "create"]
    for ref in refs(image, registry, tags):
        argv += ["-t", ref]
    return argv + [f"{registry}/{image.name}:{source_tag}"]


def published(ref):
    return subprocess.run(["docker", "buildx", "imagetools", "inspect", ref],
                          capture_output=True, text=True).returncode == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    tags_parser = sub.add_parser("source-tags", help="print each image's source tag (what setup pulls)")
    tags_parser.add_argument("--only", default="")
    build = sub.add_parser("build")
    build.add_argument("--registry", required=True, help="e.g. ghcr.io/isakholmdahl (lowercase)")
    build.add_argument("--tag", action="append", required=True, help="repeat; the first is used for bases")
    build.add_argument("--push", action="store_true")
    build.add_argument("--platforms", default="linux/amd64")
    build.add_argument("--only", default="", help="comma-separated image names (plus their bases)")
    build.add_argument("--no-source-tags", dest="source_tags", action="store_false",
                       help="do not add the src-<hash> tag setup pulls")
    build.add_argument("--rebuild", action="store_true",
                       help="with --push: build even when the source tag is already published")
    build.add_argument("--repository-url", default=os.environ.get("REPOSITORY_URL", ""),
                       help="org.opencontainers.image.source label (default: $REPOSITORY_URL)")
    build.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "build":
        import scion_source

        scion_source.ensure_source(dry_run=args.dry_run)
    plan = images(scion_commit())
    if args.command == "list":
        for image in plan:
            print(f"{image.name:<28} base={image.base or '-'}")
        return 0
    if args.only:
        plan = with_bases(plan, [n.strip() for n in args.only.split(",") if n.strip()])
    sources = source_tags(plan)
    if args.command == "source-tags":
        for image in plan:
            print(f"{image.name:<28} {sources[image.name] or '(local changes: no source tag)'}")
        return 0
    env = {**os.environ, "DOCKER_BUILDKIT": "1"}
    registry = args.registry.rstrip("/").lower()
    for image in plan:
        source_tag = sources[image.name] if args.source_tags else None
        if (args.push and source_tag and not args.rebuild and not args.dry_run
                and published(f"{registry}/{image.name}:{source_tag}")):
            argv = retag_command(image, registry, args.tag, source_tag)
        else:
            argv = commands(image, registry, args.tag, args.push, args.platforms, source_tag,
                            args.repository_url or None)
        print(f"::group::{image.name}\n+ {' '.join(argv)}", flush=True)
        if not args.dry_run:
            subprocess.run(argv, cwd=ROOT, env=env, check=True)
        print("::endgroup::", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
