"""Start the core services (MLflow, Kata, telemetry) with compose.yaml, then wait until healthy.

The Scion Hub is not started here (scion_start does that). Core services run in every
deployment, so this step does not depend on the adapter. Idempotent: when all core
services are already running and healthy the step is skipped, unless --force asks
Compose to apply changed images, services and settings (`make start`).

Images with a build section (MLflow, the run exporter) are pulled prebuilt first
(scripts/prebuilt.py); only those that cannot be pulled are built (`--build-images`
or asf.yaml prebuilt.images: false always builds them).

    python scripts/steps/services.py --dry-run
    python scripts/steps/services.py --no-build
    python scripts/steps/services.py --force
    python scripts/steps/services.py --build-images
"""
import sys

try:  # run as a script: put scripts/ on sys.path
    import _path  # noqa: F401
except ModuleNotFoundError:  # imported as steps.services: scripts/ is already on sys.path
    pass

import factory_env as fe
import prebuilt
from deployments.stack import core_healthy, core_stack, start_core
from steps import ui
from steps.common import Context, StepError, StepResult, cli


def run(ctx: Context, **options) -> StepResult:
    build = options.get("build", True)
    if ctx.dry_run:
        start_core(ctx.cfg, build=build, dry_run=True, log=ctx.log)
        return StepResult("dry-run", "services: would start MLflow, Kata and telemetry")
    if fe.is_placeholder(fe.settings().get("KATA_AUTH_TOKEN")):
        raise StepError("KATA_AUTH_TOKEN is missing", ["make setup-services"])
    if not options.get("force") and core_healthy(ctx.cfg):
        return StepResult("skipped", "core services already running and healthy")
    if build and prebuilt.images_enabled(ctx.cfg) and not options.get("build_images"):
        build = not pull_prebuilt(ctx)
    start_core(ctx.cfg, build=build, log=ctx.log)
    if not core_healthy(ctx.cfg):
        raise StepError("core services did not become healthy",
                        ["docker compose -f compose.yaml ps", "docker compose -f compose.yaml logs --tail 50"])
    return StepResult("done", "core services running and healthy")


def pull_prebuilt(ctx: Context) -> bool:
    """Pull the prebuilt service images; True when every one is present, so Compose need not build."""
    fetched = prebuilt.fetch_compose_images(core_stack(ctx.cfg), cfg=ctx.cfg, log=ui.info)
    for item in fetched:
        if not item.ref:
            ui.info(f"no prebuilt {item.name}: {item.reason}; Compose builds it")
    return all(item.ref for item in fetched)


def add_arguments(parser):
    parser.add_argument("--no-build", dest="build", action="store_false",
                        help="do not build images before starting")
    parser.add_argument("--force", action="store_true",
                        help="run compose up even when everything is healthy, to apply changes")
    parser.add_argument("--build-images", action="store_true",
                        help="build the service images locally instead of pulling the prebuilt ones")


main = cli(run, add_arguments, __doc__, needs_adapter=False)

if __name__ == "__main__":
    sys.exit(main())
