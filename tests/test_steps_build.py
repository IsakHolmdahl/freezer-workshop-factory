"""Tests for the build step. Subprocess calls are replaced by a recorder; nothing builds or pulls."""
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from steps import build  # noqa: E402
from steps.common import Context, StepError  # noqa: E402

LOCAL = {"prebuilt": {"images": False, "scion": False}}
PREBUILT = {"scion": {"image_registry": "ghcr.io/owner"}, "prebuilt": {"images": True, "scion": True}}


@pytest.fixture(autouse=True)
def no_live_side_effects(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError(f"test attempted a subprocess: {args[0] if args else kwargs}")

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, forbidden)
    monkeypatch.setattr(os, "system", forbidden)


@pytest.fixture
def recorder(monkeypatch):
    """Replace build._run's subprocess with a recorder: records argv and env, returns the exit code."""
    calls = []
    exit_code = {"value": 0}

    def fake_subprocess_run(argv, cwd=None, env=None):
        calls.append({"argv": argv, "env": env})
        return SimpleNamespace(returncode=exit_code["value"])

    monkeypatch.setattr(build.subprocess, "run", fake_subprocess_run)
    monkeypatch.setattr(build.fe, "install_path", lambda cfg=None: Path("/tmp/x/scion"))
    monkeypatch.setattr(build, "ensure_toolchain", lambda ctx, force=False: calls.append({"toolchain": force}))
    return SimpleNamespace(calls=calls, exit_code=exit_code,
                           builds=lambda: [c for c in calls if "argv" in c])


def ctx(dry_run=False, cfg=LOCAL):
    lines = []
    return Context(adapter=None, cfg=cfg, dry_run=dry_run, log=lines.append), lines


# --- local builds (prebuilt off, or asked for) ---------------------------------------------

def test_images_runs_sync_with_skip_binary(recorder):
    result = build.run_images(ctx()[0])
    assert result.status == "done"
    argv = recorder.builds()[0]["argv"]
    assert argv[1].endswith("sync-factory.py")
    assert "--skip-binary" in argv and "--skip-build" not in argv and "--skip-base-image" not in argv


def test_scion_passes_install_path_and_env(recorder):
    build.run_scion(ctx()[0], install_path="/opt/bin/scion")
    call = recorder.builds()[0]
    assert call["argv"][call["argv"].index("--install-path") + 1] == "/opt/bin/scion"
    assert call["env"]["INSTALL_PATH"] == "/opt/bin/scion"


def test_scion_source_build_ensures_toolchain(recorder):
    build.run_scion(ctx()[0])
    assert recorder.calls[0] == {"toolchain": True}
    assert recorder.builds()[0]["argv"][-1] == "/tmp/x/scion"


def test_dry_run_builds_nothing(recorder):
    images = build.run_images(ctx(dry_run=True)[0])
    scion = build.run_scion(ctx(dry_run=True)[0])
    assert images.status == scion.status == "dry-run"
    assert recorder.calls == []


def test_failed_build_is_a_step_error_with_fix(recorder):
    recorder.exit_code["value"] = 2
    with pytest.raises(StepError) as error:
        build.run_images(ctx()[0])
    assert "exit 2" in error.value.message
    assert error.value.fix


def test_build_option_skips_prebuilt(recorder, monkeypatch):
    monkeypatch.setattr(build.prebuilt, "fetch_agent_images", lambda *a, **k: pytest.fail("must not pull"))
    monkeypatch.setattr(build.prebuilt, "fetch_scion", lambda *a, **k: pytest.fail("must not download"))
    build.run(ctx(cfg=PREBUILT)[0], target="images", build_images=True)
    build.run(ctx(cfg=PREBUILT)[0], target="scion", build_scion=True)
    assert len(recorder.builds()) == 2


def test_main_scion_subcommand_dry_run_exit_zero(recorder, capsys):
    assert build.main(["scion", "--dry-run", "--install-path", "/tmp/bin/scion"]) == 0
    assert recorder.calls == []


def test_main_failure_exits_one_and_prints_fix(recorder, capsys):
    recorder.exit_code["value"] = 1
    assert build.main(["images", "--yes", "--build"]) == 1
    err = capsys.readouterr().err
    assert "build command failed" in err and "try:" in err


def test_cli_help_exits_zero():
    with pytest.raises(SystemExit) as exit_info:
        build.main(["--help"])
    assert exit_info.value.code == 0


# --- prebuilt images ------------------------------------------------------------------------

def test_images_pulled_need_no_build(recorder, monkeypatch):
    pulled = []

    def fetch(variants, **kwargs):
        pulled.append(variants)
        return [build.prebuilt.Fetched("asf-opencode", "ghcr.io/owner/asf-opencode:src-1")]

    monkeypatch.setattr(build.prebuilt, "fetch_agent_images", fetch)
    result = build.run_images(ctx(cfg=PREBUILT)[0])
    assert result.status == "done" and "pulled" in result.message
    assert pulled == [[""]] and recorder.builds() == []


def test_failed_pull_builds_on_the_pulled_base(recorder, monkeypatch):
    monkeypatch.setattr(build.prebuilt, "fetch_agent_images",
                        lambda variants, **k: [build.prebuilt.Fetched("asf-opencode", None, "offline")])
    monkeypatch.setattr(build.prebuilt, "fetch_scion_base",
                        lambda **k: build.prebuilt.Fetched("scion-base", "ghcr.io/owner/scion-base:src-0"))
    assert build.run_images(ctx(cfg=PREBUILT)[0]).message == "agent images built"
    assert "--skip-base-image" in recorder.builds()[0]["argv"]


def test_failed_pull_and_base_pull_builds_everything(recorder, monkeypatch):
    monkeypatch.setattr(build.prebuilt, "fetch_agent_images",
                        lambda variants, **k: [build.prebuilt.Fetched("asf-opencode", None, "offline")])
    monkeypatch.setattr(build.prebuilt, "fetch_scion_base",
                        lambda **k: build.prebuilt.Fetched("scion-base", None, "offline"))
    build.run_images(ctx(cfg=PREBUILT)[0])
    assert "--skip-base-image" not in recorder.builds()[0]["argv"]


def test_default_variant_follows_default_harness():
    cfg = {"scion": {"default_harness_config": "asf-opencode-pnpm-python"}}
    assert build.default_variants(cfg) == ["pnpm,python"]
    with pytest.raises(StepError):
        build.default_variants({"scion": {"default_harness_config": "claude"}})


def test_prebuilt_dry_run_pulls_nothing(recorder, monkeypatch):
    monkeypatch.setattr(build.prebuilt, "fetch_agent_images", lambda *a, **k: pytest.fail("dry run"))
    step_ctx, lines = ctx(dry_run=True, cfg=PREBUILT)
    assert build.run_images(step_ctx).status == "dry-run"
    assert any("would pull asf-opencode from ghcr.io/owner" in line for line in lines)


# --- prebuilt Scion -------------------------------------------------------------------------

def test_prebuilt_scion_is_installed(recorder, monkeypatch, tmp_path):
    binary = tmp_path / "scion-linux-arm64"
    binary.write_text("bin")
    installed = []
    monkeypatch.setattr(build.prebuilt, "fetch_scion", lambda **k: (binary, "downloaded"))
    monkeypatch.setattr(build.prebuilt, "binary_commit", lambda path: "abc123" if path == binary else None)
    monkeypatch.setattr(build.scion_install, "install_scion", lambda source, target: installed.append((source, target)))
    result = build.run_scion(ctx(cfg=PREBUILT)[0], install_path=str(tmp_path / "bin/scion"))
    assert result.status == "done" and "prebuilt" in result.message
    assert installed == [(binary, tmp_path / "bin/scion")]
    assert recorder.calls == []  # no toolchain, no source build


def test_prebuilt_scion_already_installed_is_skipped(recorder, monkeypatch, tmp_path):
    binary = tmp_path / "cache-scion"
    binary.write_text("bin")
    target = tmp_path / "bin/scion"
    target.parent.mkdir()
    target.write_text("installed")
    monkeypatch.setattr(build.prebuilt, "fetch_scion", lambda **k: (binary, "cached"))
    monkeypatch.setattr(build.prebuilt, "binary_commit", lambda path: "abc123def")
    monkeypatch.setattr(build.scion_install, "install_scion", lambda *a: pytest.fail("must not reinstall"))
    assert build.run_scion(ctx(cfg=PREBUILT)[0], install_path=str(target)).status == "skipped"


def test_missing_prebuilt_scion_falls_back_to_source_build(recorder, monkeypatch):
    monkeypatch.setattr(build.prebuilt, "fetch_scion", lambda **k: (None, "no prebuilt Scion release"))
    result = build.run_scion(ctx(cfg=PREBUILT)[0])
    assert result.message.startswith("Scion built")
    assert recorder.calls[0] == {"toolchain": True}
    assert "--skip-build" in recorder.builds()[0]["argv"]
