"""Get the agent images and the Scion CLI, Hub and web UI: prebuilt when available, else built here.

Images: pulled from scion.image_registry (see scripts/prebuilt.py). When the pull fails, or
`--build` / asf.yaml `prebuilt.images: false` asks for it, scripts/sync-factory.py builds them
(starting from the prebuilt Scion base image when that one can still be pulled).

Scion: the prebuilt binary from this repository's GitHub releases. When there is none, or
`--build` / `prebuilt.scion: false` asks for it, it is built from the scion/ submodule.

Target: `images` (agent images), `scion` (Scion binaries). No target does both.

    python scripts/steps/build.py images --dry-run
    python scripts/steps/build.py scion --install-path ~/.local/bin/scion
    python scripts/steps/build.py images --build      # always build locally
"""
import os
import subprocess
import sys

try:  # run as a script: put scripts/ on sys.path
    import _path  # noqa: F401
except ModuleNotFoundError:  # imported as steps.build: scripts/ is already on sys.path
    pass

import factory_env as fe
import image_plan
import prebuilt
import scion_install
from steps import ui
from steps.common import Context, StepError, StepResult, cli
from steps.prerequisites import ensure_toolchain

# Flags shared by both builds: harness configs are installed later, once the Hub runs.
SYNC_ONLY = ["--skip-skills", "--skip-templates", "--skip-harness-install", "--kata-server", ""]


def _sync_argv(extra: list[str]) -> list[str]:
    return [sys.executable, str(fe.SCRIPTS / "sync-factory.py"), *SYNC_ONLY, *extra]


def default_variants(cfg=None) -> list[str]:
    """Tool sets sync-factory builds by default: the one of scion.default_harness_config."""
    harness = fe.get("scion.default_harness_config", image_plan.HARNESS, cfg)
    try:
        return [image_plan.harness_tools(harness)]
    except ValueError as error:
        raise StepError(f"scion.default_harness_config: {error}",
                        ["set scion.default_harness_config to asf-opencode or asf-opencode-<tools>"]) from None


def run_images(ctx: Context, build: bool = False) -> StepResult:
    ui.heading("Agent images (base image, asf-opencode and tool variants)")
    extra = ["--skip-binary"]
    if prebuilt.images_enabled(ctx.cfg) and not build:
        variants = default_variants(ctx.cfg)
        names = ", ".join(prebuilt.variant_image(v) for v in variants)
        if ctx.dry_run:
            ctx.log(f"would pull {names} from {prebuilt.registry(ctx.cfg)} (build locally if that fails)")
            return StepResult("dry-run", "agent images: would pull prebuilt")
        fetched = prebuilt.fetch_agent_images(variants, cfg=ctx.cfg, log=ui.info)
        missing = [f for f in fetched if not f.ref]
        if not missing:
            return StepResult("done", "agent images pulled: " + ", ".join(f.ref for f in fetched))
        for item in missing:
            ui.info(f"no prebuilt {item.name}: {item.reason}; building it locally")
        if prebuilt.fetch_scion_base(cfg=ctx.cfg, log=ui.info).ref:
            extra.append("--skip-base-image")  # only asf-opencode and its tool layers are built
    argv = _sync_argv(extra)
    if ctx.dry_run:
        ctx.log(f"would run: {' '.join(map(str, argv))}")
        return StepResult("dry-run", "agent images: would build")
    _run(argv)
    return StepResult("done", "agent images built")


def run_scion(ctx: Context, install_path: str | None = None, build: bool = False) -> StepResult:
    ui.heading("Scion (CLI, Hub and web UI)")
    target = str(install_path or fe.install_path())
    if prebuilt.scion_enabled(ctx.cfg) and not build:
        if ctx.dry_run:
            ctx.log(f"would install the prebuilt Scion binary into {target} (build from source if there is none)")
            return StepResult("dry-run", f"Scion: would install prebuilt into {target}")
        binary, how = prebuilt.fetch_scion(cfg=ctx.cfg, log=ui.info)
        if binary:
            return _install_prebuilt(binary, target)
        ui.info(f"no prebuilt Scion: {how}; building it from source")
    argv = _sync_argv(["--skip-build", "--install-path", target])
    if ctx.dry_run:
        ctx.log(f"would run: {' '.join(map(str, argv))}")
        return StepResult("dry-run", f"Scion: would build into {target}")
    ensure_toolchain(ctx, force=True)  # Go and Node.js: only a source build needs them
    _run(argv, env={**os.environ, "INSTALL_PATH": target})
    return StepResult("done", f"Scion built into {target}")


def _install_prebuilt(binary, target: str) -> StepResult:
    commit = prebuilt.binary_commit(binary)
    installed = scion_install.upstream_binary(fe.expand(target))
    current = prebuilt.binary_commit(installed) if installed.is_file() else None
    if commit and current and (commit.startswith(current) or current.startswith(commit)):
        return StepResult("skipped", f"prebuilt Scion {commit[:12]} already installed in {target}")
    try:
        scion_install.install_scion(binary, fe.expand(target))
    except OSError as error:
        raise StepError(f"could not install Scion into {target}: {error}",
                        ["check that the directory is writable, or choose another scion.install_path"]) from None
    return StepResult("done", f"prebuilt Scion {(commit or '')[:12]} installed into {target}")


def _run(argv: list[str], env: dict | None = None) -> None:
    """Output streams to the terminal; a non-zero exit becomes a StepError."""
    ui.info(f"$ {' '.join(map(str, argv))}")
    completed = subprocess.run([str(a) for a in argv], cwd=fe.ROOT, env=env)
    if completed.returncode != 0:
        raise StepError(f"build command failed (exit {completed.returncode})",
                        ["read the output above for the failing step, fix it, and run this step again"])


def run(ctx: Context, **options) -> StepResult:
    target = options.get("target")
    install_path = options.get("install_path")
    build_images = bool(options.get("build_images") or options.get("build"))
    build_scion = bool(options.get("build_scion") or options.get("build"))
    if target == "images":
        return run_images(ctx, build_images)
    if target == "scion":
        return run_scion(ctx, install_path, build_scion)
    images = run_images(ctx, build_images)
    scion = run_scion(ctx, install_path, build_scion)
    return StepResult(images.status, f"{images.message}; {scion.message}")


def add_arguments(parser):
    parser.add_argument("--install-path", help="where the scion binary is installed (default: scion.install_path)")
    parser.add_argument("--build", action="store_true",
                        help="build locally even when a prebuilt image or binary is available")
    parser.add_argument("target", nargs="?", choices=["images", "scion"],
                        help="only the agent images or only Scion (default: both)")


main = cli(run, add_arguments, __doc__, needs_adapter=False)

if __name__ == "__main__":
    sys.exit(main())
