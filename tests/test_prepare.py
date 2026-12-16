"""Tests for make prepare (scripts/prepare.py): fetches what it can, builds the rest, needs no secrets."""
import subprocess
from types import SimpleNamespace

import pytest

import prepare
from steps.common import StepResult

CFG = {"scion": {"image_registry": "ghcr.io/owner"}, "prebuilt": {"images": True, "scion": True}}


@pytest.fixture
def world(monkeypatch, tmp_path):
    state = SimpleNamespace(compose_pulled=[], compose_built=[], synced=[], made=[], agent_ok=True,
                            compose_ok=True, scion=(tmp_path / "scion", "downloaded"), base_ok=True)
    monkeypatch.setattr(prepare.prerequisites, "run", lambda ctx: StepResult("skipped", "Scion source: v1"))
    monkeypatch.setattr(prepare.prerequisites, "ensure_toolchain", lambda ctx, force=False: state.made.append("toolchain"))
    monkeypatch.setattr(prepare.fe, "write_compose_env", lambda cfg=None: [])
    monkeypatch.setattr(prepare, "core_stack", lambda cfg: "stack")
    monkeypatch.setattr(prepare, "compose_pull", lambda stack: state.compose_pulled.append(stack) or True)
    monkeypatch.setattr(prepare, "compose_build", lambda stack, services: state.compose_built.append(services) or True)
    monkeypatch.setattr(prepare, "compose_services_for", lambda stack, names: ["mlflow"])
    monkeypatch.setattr(prepare.prebuilt, "compose_targets", lambda stack: {"mlflow-full": "r/mlflow-full:latest"})
    monkeypatch.setattr(prepare.prebuilt, "fetch_compose_images", lambda stack, **kw: [
        prepare.prebuilt.Fetched("mlflow-full", "r/mlflow-full:src-1" if state.compose_ok else None, "offline")])
    monkeypatch.setattr(prepare.prebuilt, "fetch_agent_images", lambda variants, **kw: [
        prepare.prebuilt.Fetched(prepare.prebuilt.variant_image(v), "r/x:src" if state.agent_ok else None, "offline")
        for v in variants])
    monkeypatch.setattr(prepare.prebuilt, "fetch_scion_base", lambda **kw: prepare.prebuilt.Fetched(
        "scion-base", "r/scion-base:src" if state.base_ok else None, "offline"))
    monkeypatch.setattr(prepare.prebuilt, "fetch_scion", lambda **kw: state.scion)
    monkeypatch.setattr(prepare.build, "_run", lambda argv: state.synced.append(argv))

    def fake_run(argv, **kwargs):
        state.made.append(argv)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(prepare.subprocess, "run", fake_run)
    monkeypatch.setattr(prepare.scion_source, "restore_build_placeholders", lambda source=None: [])
    return state


def test_everything_prebuilt_builds_nothing(world):
    rows = prepare.prepare(cfg=CFG, variants=[""])
    assert all(ready for _, ready, _ in rows)
    assert world.compose_pulled == ["stack"]
    assert world.compose_built == [] and world.synced == [] and world.made == []


def test_what_cannot_be_fetched_is_built_now(world):
    world.compose_ok = world.agent_ok = False
    world.scion = (None, "no prebuilt Scion release")
    rows = dict((what, ready) for what, ready, _ in prepare.prepare(cfg=CFG, variants=["pnpm"]))
    assert world.compose_built == [["mlflow"]]
    assert "--variants" in world.synced[0] and "pnpm" in world.synced[0]
    assert "--skip-base-image" in world.synced[0]
    assert world.made[0] == "toolchain" and world.made[1][:3] == ["make", "-C", str(prepare.fe.SCION_SRC)]
    assert rows["built asf-opencode-pnpm"] and rows["Scion built from source"]
    assert not rows["Scion binary"]


def test_no_build_only_reports(world):
    world.agent_ok = False
    world.scion = (None, "offline")
    rows = prepare.prepare(cfg=CFG, variants=[""], allow_build=False)
    assert world.synced == [] and world.made == []
    assert not all(ready for _, ready, _ in rows)


def test_prebuilt_switched_off_builds_locally(world, monkeypatch):
    monkeypatch.setattr(prepare.prebuilt, "fetch_agent_images", lambda *a, **k: pytest.fail("prebuilt is off"))
    monkeypatch.setattr(prepare.prebuilt, "fetch_scion", lambda *a, **k: pytest.fail("prebuilt is off"))
    cfg = {"prebuilt": {"images": False, "scion": False}}
    prepare.prepare(cfg=cfg, variants=[""])
    assert len(world.synced) == 1 and "--skip-base-image" not in world.synced[0]
    assert world.compose_built == [["mlflow"]]


def test_main_exit_codes_and_variants(world, monkeypatch, capsys):
    monkeypatch.setattr(prepare.fe, "config", lambda: CFG)
    seen = []
    real = prepare.prepare
    monkeypatch.setattr(prepare, "prepare", lambda **kw: seen.append(kw["variants"]) or real(**kw))
    assert prepare.main(["--yes"]) == 0
    assert "Prepared" in capsys.readouterr().out
    assert prepare.main(["--variants", "all"]) == 0
    assert seen == [[""], ["", "pnpm", "python", "pnpm,python"]]
    world.agent_ok = False
    assert prepare.main(["--no-build"]) == 1


def test_compose_pull_ignores_buildable_services(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append(argv) or SimpleNamespace(returncode=0))
    stack = SimpleNamespace(argv=lambda *args: ["docker", "compose", *args])
    assert prepare.compose_pull(stack)
    assert calls == [["docker", "compose", "pull", "--ignore-buildable"]]
