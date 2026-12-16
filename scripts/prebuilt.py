"""Fetch the prebuilt images and Scion binary that CI publishes, instead of building them here.

Images: `<scion.image_registry>/<image>:<tag>`, where the tag is `prebuilt.image_tag` from
asf.yaml or, when that is empty, the image's source tag (scripts/image_plan.py). A pulled
image is tagged with the names a local build would give it, so the rest of setup, compose
and the harness configs cannot tell the difference.

Scion: the GitHub release `scion-<commit>` of `prebuilt.github_repository` holds
`scion-<os>-<arch>.gz` (web UI embedded) and SHA256SUMS. Downloads are cached in
.cache/prebuilt/ and checked against SHA256SUMS.

Every function here returns None (or False) when the artifact is not available, with the
reason logged; callers then build locally.

    python scripts/prebuilt.py status    # what would be pulled/downloaded for this checkout
"""
import gzip
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import factory_env as fe  # noqa: E402
import image_plan  # noqa: E402

CACHE = fe.ROOT / ".cache" / "prebuilt"
HARNESS_CONFIG = fe.ROOT / "harness-configs" / "asf-opencode" / "config.yaml"
DEFAULT_REPOSITORY = "IsakHolmdahl/freezer-workshop-factory"
PULL_TIMEOUT = 1800


@dataclass
class Fetched:
    name: str
    ref: str | None       # registry reference that was pulled (None: not available)
    reason: str = ""      # why not, when ref is None


def images_enabled(cfg=None) -> bool:
    return bool(fe.get("prebuilt.images", True, cfg))


def scion_enabled(cfg=None) -> bool:
    return bool(fe.get("prebuilt.scion", True, cfg))


def registry(cfg=None) -> str:
    return str(fe.get("scion.image_registry", "", cfg) or "").rstrip("/").lower()


# --- images -----------------------------------------------------------------------------

def image_tags(names, cfg=None, root=image_plan.ROOT, tree=image_plan.tree_id):
    """Image name -> tag to pull (None: local changes and no pinned tag)."""
    pinned = str(fe.get("prebuilt.image_tag", "", cfg) or "").strip()
    if pinned:
        return {name: pinned for name in names}
    plan = image_plan.images(image_plan.scion_commit(root))
    wanted = image_plan.with_bases(plan, list(names))
    tags = image_plan.source_tags(wanted, root=root, tree=tree)
    return {name: tags[name] for name in names}


def _docker(args, *, stream=False, timeout=120):
    argv = ["docker", *args]
    try:
        if stream:
            return subprocess.run(argv, timeout=timeout).returncode == 0, ""
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    return result.returncode == 0, result.stdout.strip() if result.returncode == 0 else result.stderr.strip()


def present(ref, platform_=None) -> bool:
    """The image is in the local Docker (for `platform_`, e.g. linux/arm64, when given)."""
    ok, out = _docker(["image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", ref])
    return ok and (platform_ is None or out == platform_)


def fetch_image(name, tag, targets, *, platform_=None, cfg=None, log=print) -> Fetched:
    """Pull `<registry>/<name>:<tag>` unless present, then tag it as each of `targets`."""
    prefix = registry(cfg)
    if not prefix:
        return Fetched(name, None, "scion.image_registry is empty")
    if not tag:
        return Fetched(name, None, "local changes to its sources (no source tag)")
    ref = f"{prefix}/{name}:{tag}"
    if not present(ref, platform_):
        log(f"pulling {ref}")
        ok, _ = _docker(["pull", *(["--platform", platform_] if platform_ else []), ref],
                        stream=True, timeout=PULL_TIMEOUT)
        if not ok:
            return Fetched(name, None, f"could not pull {ref}")
    for target in targets:
        if target != ref:
            ok, error = _docker(["tag", ref, target])
            if not ok:
                return Fetched(name, None, f"docker tag {ref} {target}: {error}")
    return Fetched(name, ref)


def harness_tag() -> str:
    """Tag of the harness image in harness-configs/asf-opencode/config.yaml (`latest`)."""
    match = re.search(r"^image:\s*\S+:(\S+)\s*$", HARNESS_CONFIG.read_text(), re.MULTILINE)
    return match.group(1) if match else "latest"


def agent_image_targets(name, cfg=None):
    """Names build-harness.py gives image `name` (with and without the registry prefix)."""
    short = f"{name}:{harness_tag()}"
    prefix = registry(cfg)
    return [f"{prefix}/{short}", short] if prefix else [short]


def variant_image(tools: str) -> str:
    """`pnpm,python` -> asf-opencode-pnpm-python (the tool set sync-factory builds)."""
    return image_plan.variant_image([t for t in tools.split(",") if t])


def fetch_agent_images(variants, *, cfg=None, log=print) -> list[Fetched]:
    """Pull the harness images of `variants` (sync-factory tool sets, "" = plain asf-opencode)."""
    names = [variant_image(v) for v in variants]
    tags = image_tags(names, cfg)
    platform_ = fe.native_platform()
    return [fetch_image(name, tags[name], agent_image_targets(name, cfg), platform_=platform_,
                        cfg=cfg, log=log) for name in names]


def fetch_scion_base(*, cfg=None, log=print) -> Fetched:
    """The Scion base image a local asf-opencode build starts from (scion-local-base:latest)."""
    tag = image_tags(["scion-base"], cfg)["scion-base"]
    prefix = registry(cfg)
    targets = ["scion-local-base:latest", *([f"{prefix}/scion-base:latest"] if prefix else [])]
    return fetch_image("scion-base", tag, targets, platform_=fe.native_platform(), cfg=cfg, log=log)


def compose_targets(stack) -> dict:
    """Image name -> compose image reference, for the compose services CI also builds."""
    result = stack.run("config", "--format", "json", mutating=False)
    try:
        services = json.loads(result.stdout).get("services") or {}
    except ValueError:
        return {}
    by_context = {(image_plan.ROOT / image.context).resolve(): image.name
                  for image in image_plan.images("unknown")}
    targets = {}
    for spec in services.values():
        context = ((spec or {}).get("build") or {}).get("context")
        name = by_context.get(Path(context).resolve()) if context else None
        if name and spec.get("image"):
            targets[name] = spec["image"]
    return targets


def fetch_compose_images(stack, *, cfg=None, log=print) -> list[Fetched]:
    """Pull the prebuilt images of the compose services that have a build section (MLflow, run exporter)."""
    targets = compose_targets(stack)
    if not targets:
        return [Fetched("compose", None, "could not read the compose configuration")]
    tags = image_tags(list(targets), cfg)
    platform_ = fe.native_platform()
    return [fetch_image(name, tags[name], [target], platform_=platform_, cfg=cfg, log=log)
            for name, target in targets.items()]


# --- Scion binary -----------------------------------------------------------------------

def host_target(system=None, machine=None) -> str | None:
    """`linux-arm64`, `darwin-amd64`, ...; None for other systems."""
    system = (system or platform.system()).lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
        (machine or platform.machine()).lower())
    return f"{system}-{arch}" if system in ("linux", "darwin") and arch else None


def release_tag(commit: str) -> str:
    return f"scion-{commit[:12]}"


def asset_name(target: str) -> str:
    return f"scion-{target}.gz"


def scion_source_commit(root=image_plan.ROOT):
    """(commit, None) of the clean Scion checkout, or (None, reason)."""
    commit = image_plan.scion_commit(root)
    if commit == "unknown":
        return None, "the Scion source (scion/) is not checked out"
    if image_plan.tree_id(image_plan.SCION, root) is None:
        return None, "the Scion source (scion/) has local changes"
    return commit, None


def parse_sums(text: str) -> dict:
    sums = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            sums[parts[1].lstrip("*")] = parts[0]
    return sums


def _get(url, *, stream=False):
    import requests

    try:
        response = requests.get(url, timeout=60, stream=stream)
    except requests.RequestException as error:
        return None, str(error)
    if response.status_code != 200:
        return None, f"HTTP {response.status_code}"
    return response, ""


def fetch_scion(commit=None, *, cfg=None, log=print, target=None, cache=None) -> tuple[Path | None, str]:
    """Path of the prebuilt Scion binary for `commit` (default: the checked-out source), or (None, reason)."""
    if commit is None:
        commit, reason = scion_source_commit()
        if commit is None:
            return None, reason
    target = target or host_target()
    if not target:
        return None, f"no prebuilt Scion for {platform.system()} {platform.machine()}"
    binary = (cache or CACHE) / "scion" / commit[:12] / f"scion-{target}"
    if binary.is_file():
        return binary, "cached"
    repository = str(fe.get("prebuilt.github_repository", DEFAULT_REPOSITORY, cfg) or DEFAULT_REPOSITORY)
    tag, asset = release_tag(commit), asset_name(target)
    base = f"https://github.com/{repository}/releases/download/{tag}/"
    response, error = _get(base + "SHA256SUMS")
    if response is None:
        return None, f"no prebuilt Scion release {tag} in {repository} ({error})"
    expected = parse_sums(response.text).get(asset)
    if not expected:
        return None, f"release {tag} has no {asset}"
    log(f"downloading {base}{asset}")
    response, error = _get(base + asset, stream=True)
    if response is None:
        return None, f"could not download {asset} ({error})"
    binary.parent.mkdir(parents=True, exist_ok=True)
    packed = binary.with_name(asset + ".part")
    digest = hashlib.sha256()
    try:
        with packed.open("wb") as out:
            for chunk in response.iter_content(1 << 20):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected:
            return None, f"{asset}: SHA-256 does not match SHA256SUMS"
        unpacked = binary.with_name(binary.name + ".part")
        with gzip.open(packed, "rb") as source, unpacked.open("wb") as out:
            shutil.copyfileobj(source, out)
        unpacked.chmod(0o755)
        unpacked.replace(binary)
    except (OSError, EOFError) as error:
        return None, f"could not unpack {asset}: {error}"
    finally:
        packed.unlink(missing_ok=True)
    return binary, "downloaded"


def binary_commit(binary) -> str | None:
    """Commit a Scion binary was built from (`scion version`), None if it cannot tell."""
    try:
        out = subprocess.run([str(binary), "version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"\(commit (\w+)\)", out)
    return match.group(1) if match else None


# --- CLI --------------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["status"])
    parser.parse_args(argv)
    print(f"registry: {registry() or '(none)'}  images: {images_enabled()}  scion: {scion_enabled()}")
    names = [image.name for image in image_plan.images("unknown")]
    for name, tag in image_tags(names).items():
        print(f"  {name:<28} {tag or '(local changes: built locally)'}")
    commit, reason = scion_source_commit()
    if commit:
        print(f"Scion: release {release_tag(commit)}, asset {asset_name(host_target() or '?')}")
    else:
        print(f"Scion: built from source ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
