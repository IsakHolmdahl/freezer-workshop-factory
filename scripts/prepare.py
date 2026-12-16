"""Download everything `make setup` needs, ahead of time and without any secrets.

Run it before the workshop day (`make prepare`); on the day `make setup` only asks for
the model provider key and the GitHub token, and finds everything else already here:

1. prerequisites: tools, Docker, Compose, buildx, the Scion source (same as make setup)
2. .env for Docker Compose (no secrets)
3. the Compose service images (MLflow, Kata, PostgreSQL, storage, telemetry)
4. the agent image of scion.default_harness_config
5. the Scion binary (CLI, Hub, web UI) for this machine, into .cache/prebuilt/

Prebuilt images and the Scion binary come from CI (see scripts/prebuilt.py). Whatever
cannot be fetched (local changes, no network, prebuilt off in asf.yaml) is built now
instead, so that setup does not have to; --no-build only reports it.

    .venv/bin/python scripts/prepare.py
    .venv/bin/python scripts/prepare.py --no-build
    .venv/bin/python scripts/prepare.py --variants all   # every asf-opencode tool variant
"""
import argparse
import json
import subprocess
import sys

try:  # run as a script: put scripts/ on sys.path
    import _path  # noqa: F401
except ModuleNotFoundError:
    pass

import factory_env as fe
import image_plan
import prebuilt
import scion_source
from deployments.base import DeployError
from deployments.stack import core_stack
from rich.markup import escape
from steps import build, prerequisites, ui
from steps.common import Context, StepError

ALL_VARIANTS = ("", *image_plan.VARIANTS)
PULL_TIMEOUT = 3600


def compose_pull(stack) -> bool:
    """Pull every service image that is not built from this repository (output streams)."""
    argv = stack.argv("pull", "--ignore-buildable")
    ui.info(f"$ {' '.join(argv)}")
    try:
        return subprocess.run(argv, cwd=fe.ROOT, timeout=PULL_TIMEOUT).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def compose_build(stack, services) -> bool:
    argv = stack.argv("build", *services)
    ui.info(f"$ {' '.join(argv)}")
    try:
        return subprocess.run(argv, cwd=fe.ROOT, timeout=PULL_TIMEOUT).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def compose_services_for(stack, image_names) -> list[str]:
    """Compose services whose image is one of the CI images `image_names`."""
    targets = prebuilt.compose_targets(stack)
    wanted = {targets[name] for name in image_names if name in targets}
    result = stack.run("config", "--format", "json", mutating=False)
    try:
        services = json.loads(result.stdout).get("services") or {}
    except ValueError:
        return []
    return [name for name, spec in services.items() if (spec or {}).get("image") in wanted]


def prepare(*, cfg, variants, allow_build=True) -> list[tuple[str, bool, str]]:
    """Run the preparation; returns (what, ready, detail) rows for the summary."""
    rows = []
    ctx = Context(adapter=None, cfg=cfg, dry_run=False, log=ui.info)

    ui.heading("Prerequisites")
    result = prerequisites.run(ctx)
    rows.append(("prerequisites", True, result.message))

    ui.heading("Docker Compose configuration (.env, no secrets)")
    changed = fe.write_compose_env(cfg)
    ui.info(f"updated .env: {', '.join(changed)}" if changed else ".env up to date")

    stack = core_stack(cfg)
    ui.heading("Service images")
    rows.append(("service images (pulled)", compose_pull(stack), "docker compose pull --ignore-buildable"))
    if prebuilt.images_enabled(cfg):
        fetched = prebuilt.fetch_compose_images(stack, cfg=cfg, log=ui.info)
    else:
        fetched = [prebuilt.Fetched(name, None, "prebuilt.images is false")
                   for name in prebuilt.compose_targets(stack)]
    for item in fetched:
        rows.append((f"{item.name} image", bool(item.ref), item.ref or item.reason))
    missing = [item.name for item in fetched if not item.ref]
    if missing and allow_build:
        services = compose_services_for(stack, missing)
        ok = bool(services) and compose_build(stack, services)
        rows.append((f"built {', '.join(missing)}", ok, ", ".join(services) or "no matching services"))

    ui.heading("Agent images")
    if prebuilt.images_enabled(cfg):
        fetched = prebuilt.fetch_agent_images(variants, cfg=cfg, log=ui.info)
    else:
        fetched = [prebuilt.Fetched(prebuilt.variant_image(v), None, "prebuilt.images is false") for v in variants]
    for item in fetched:
        rows.append((f"{item.name} image", bool(item.ref), item.ref or item.reason))
    missing = [v for v, item in zip(variants, fetched) if not item.ref]
    if missing and allow_build:
        for variant in missing:
            argv = build._sync_argv(["--skip-binary", "--variants", variant])
            if prebuilt.images_enabled(cfg) and prebuilt.fetch_scion_base(cfg=cfg, log=ui.info).ref:
                argv.append("--skip-base-image")
            try:
                build._run(argv)
                rows.append((f"built {prebuilt.variant_image(variant)}", True, "sync-factory.py"))
            except StepError as error:
                rows.append((f"built {prebuilt.variant_image(variant)}", False, error.message))

    ui.heading("Scion binary")
    if prebuilt.scion_enabled(cfg):
        binary, how = prebuilt.fetch_scion(cfg=cfg, log=ui.info)
    else:
        binary, how = None, "prebuilt.scion is false"
    rows.append(("Scion binary", bool(binary), f"{binary} ({how})" if binary else how))
    if not binary and allow_build:
        prerequisites.ensure_toolchain(ctx, force=True)
        ok = subprocess.run(["make", "-C", str(fe.SCION_SRC), "all"], cwd=fe.ROOT).returncode == 0
        scion_source.restore_build_placeholders()
        rows.append(("Scion built from source", ok, "make -C scion all (setup installs it)"))
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-build", action="store_true",
                        help="only fetch; do not build what cannot be fetched")
    parser.add_argument("--variants", default=None,
                        help="agent image tool sets, semicolon separated (e.g. 'pnpm;pnpm,python'), "
                             "or 'all' (default: the one of scion.default_harness_config)")
    parser.add_argument("--yes", action="store_true", help="accept defaults, no questions")
    args = parser.parse_args(argv)
    ui.set_assume_yes(args.yes)
    cfg = fe.config()
    if args.variants == "all":
        variants = list(ALL_VARIANTS)
    elif args.variants is not None:
        variants = [v.strip() for v in args.variants.split(";")]
    else:
        variants = build.default_variants(cfg)
    try:
        rows = prepare(cfg=cfg, variants=variants, allow_build=not args.no_build)
    except (StepError, DeployError) as error:
        ui.console.print(f"\n[bold red]✘ Prepare stopped:[/] {escape(error.message)}")
        for line in error.fix:
            print(f"  try: {line}")
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Run make prepare again to continue.")
        return 130
    ui.heading("Summary")
    for what, ready, detail in rows:
        mark = "[green]✔[/]" if ready else "[yellow]✘[/]"
        ui.console.print(f"{mark} {escape(what)}: {escape(str(detail))}")
    if all(ready for _, ready, _ in rows):
        ui.console.print("\n[bold green]✔ Prepared.[/] On the day: make setup "
                         "(asks for the model provider key and the GitHub token).")
        return 0
    ui.console.print("\n[yellow]Some parts are not prepared; make setup builds or fetches them then.[/]")
    return 1


if __name__ == "__main__":
    sys.exit(main())
