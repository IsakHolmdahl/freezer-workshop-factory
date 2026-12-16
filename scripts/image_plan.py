"""The ASF container images, their build order, and the source tag CI publishes them under.

Shared by scripts/ci-images.py (CI builds and pushes) and scripts/prebuilt.py (setup pulls).

Every image is also pushed with a *source tag*, `src-<hash>`, derived from what goes into
the build: the Git tree of its build context, its Dockerfile path, its build arguments and
the source tag of its base image. Any checkout whose committed sources match a commit CI
built computes the same tag, on any branch, so setup can pull instead of building. A
context with local changes has no source tag: setup builds that image locally.
"""
import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCION = "scion"  # submodule
TOOL_LAYERS = "harness-configs/asf-opencode/tools"
HARNESS = "asf-opencode"
# Tool-layer variants (tools in this order); same as scripts/sync-factory.py ALL_VARIANTS.
VARIANTS = ("pnpm", "python", "pnpm,python")
# Bump to give every image a new source tag (e.g. when the hash inputs change).
SOURCE_TAG_SCHEMA = "1"


@dataclass(frozen=True)
class Image:
    name: str
    context: str
    dockerfile: str
    base: str | None = None          # name of another Image used as BASE_IMAGE
    args: tuple = ()                  # extra KEY=VALUE build args
    platforms: str | None = None      # override (e.g. amd64-only images)


def images(commit):
    """All images in build order (bases first); `commit` is the Scion source commit."""
    git = (f"GIT_COMMIT={commit}",)
    plan = [
        Image("mlflow-full", "mlflow", "mlflow/Dockerfile"),
        Image("asf-run-exporter", "telemetry/run-exporter", "telemetry/run-exporter/Dockerfile"),
        Image("scion-core-base", f"{SCION}/image-build", f"{SCION}/image-build/core-base/Dockerfile", args=git),
        Image("scion-base", SCION, f"{SCION}/image-build/scion-base/Dockerfile", base="scion-core-base", args=git),
        Image(HARNESS, "harness-configs/asf-opencode", "harness-configs/asf-opencode/Dockerfile", base="scion-base"),
    ]
    for variant in VARIANTS:
        tools = variant.split(",")
        plan.append(Image(variant_image(tools), f"{TOOL_LAYERS}/{tools[-1]}",
                          f"{TOOL_LAYERS}/{tools[-1]}/Dockerfile", base=variant_image(tools[:-1])))
    return plan


def variant_image(tools):
    """Image name of a harness variant: [] -> asf-opencode, [pnpm, python] -> asf-opencode-pnpm-python."""
    return "-".join([HARNESS, *tools])


def harness_tools(harness):
    """Tool set of a harness config name: `asf-opencode-pnpm-python` -> `pnpm,python` ("" for asf-opencode)."""
    if harness == HARNESS:
        return ""
    if not harness.startswith(HARNESS + "-"):
        raise ValueError(f"{harness!r} is not an {HARNESS} variant")
    return harness[len(HARNESS) + 1:].replace("-", ",")


def with_bases(plan, only):
    """The requested images plus everything they build on, in plan order."""
    by_name = {image.name: image for image in plan}
    unknown = set(only) - set(by_name)
    if unknown:
        raise SystemExit(f"unknown image(s): {', '.join(sorted(unknown))}")
    wanted = set()
    for name in only:
        while name and name not in wanted:
            wanted.add(name)
            name = by_name[name].base
    return [image for image in plan if image.name in wanted]


def _git(cwd, *args):
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def scion_commit(root=ROOT):
    return _git(root / SCION, "rev-parse", "HEAD") or "unknown"


def tree_id(context, root=ROOT):
    """Git object id of the committed tree at `context`; None when it has local changes or is not in Git.

    Works across the submodule boundary: `scion/image-build` resolves inside the Scion checkout.
    """
    path = Path(root) / context
    top = _git(path, "rev-parse", "--show-toplevel")
    if not top:
        return None
    rel = path.resolve().relative_to(Path(top).resolve()).as_posix()
    rel = "" if rel == "." else rel
    if _git(top, "status", "--porcelain", "--", rel or ".") != "":
        return None  # changed or untracked files (or git failed)
    return _git(top, "rev-parse", f"HEAD:{rel}" if rel else "HEAD^{tree}")


def source_tags(plan, root=ROOT, tree=tree_id):
    """Image name -> `src-<hash>` (None when the image or one of its bases has local changes)."""
    tags = {}
    for image in plan:
        base = tags.get(image.base, None) if image.base else ""
        context_tree = tree(image.context, root)
        if context_tree is None or base is None:
            tags[image.name] = None
            continue
        material = "\0".join([SOURCE_TAG_SCHEMA, image.name, image.dockerfile, *image.args, context_tree, base])
        tags[image.name] = "src-" + hashlib.sha256(material.encode()).hexdigest()[:16]
    return tags
