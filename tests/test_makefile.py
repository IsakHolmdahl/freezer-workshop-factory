"""Exercise Make in an isolated checkout with a fake bootstrap (no pip or Docker)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def checkout(tmp_path):
    if not shutil.which("make"):
        pytest.skip("make is not installed")
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "Makefile").write_text((root / "Makefile").read_text())
    (tmp_path / "scripts").mkdir()
    for script in ("docker-python.sh", "bootstrap-python.sh"):
        (tmp_path / "scripts" / script).write_text((root / "scripts" / script).read_text())
    (tmp_path / "scripts/requirements.txt").write_text("")
    (tmp_path / "setup.py").write_text(
        "import pathlib, sys\n"
        "assert sys.argv[1:] == ['--venv-only']\n"
        "with open('bootstraps', 'a') as f: f.write('bootstrap\\n')\n"
        "p = pathlib.Path('.venv/bin/python')\n"
        "p.parent.mkdir(parents=True, exist_ok=True)\n"
        "if not p.exists(): p.symlink_to(sys.executable)\n")
    for name in ("setup", "doctor", "cleanup", "scion_install", "prepare"):
        (tmp_path / f"scripts/{name}.py").write_text(
            "import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    return tmp_path


def run_make(checkout, *args):
    return subprocess.run(["make", "--no-print-directory", f"PYTHON={sys.executable}", *args],
                          cwd=checkout, text=True, capture_output=True, check=True).stdout


@pytest.mark.parametrize(("target", "expected"), [
    ("prepare", []), ("setup", []), ("setup-auto", ["--yes"]),
    ("setup-dry-run", ["--yes", "--dry-run"]),
    ("setup-services", ["--only", "configuration,services,copilot,endpoints"]),
    ("setup-start", ["--only", "scion_settings,scion_start"]),
    ("setup-scion", ["--only", "scion_cli,build_scion"]),
    ("setup-cli", []),
    ("setup-images", ["--only", "build_images"]),
    ("setup-github", ["--only", "secrets,hub_wiring"]),
    ("setup-publish", ["--only", "hub_wiring"]),
    ("doctor", []), ("doctor-quick", ["--quick"]), ("doctor-fix", ["--fix"]),
    ("cleanup", []), ("cleanup-dry-run", ["--dry-run"]),
    ("cleanup-auto", ["--yes"]), ("cleanup-volumes", ["--yes", "--volumes"]),
])
def test_named_commands_bootstrap_and_run_expected_options(checkout, target, expected):
    output = run_make(checkout, target)
    assert json.loads(output) == expected
    assert (checkout / "bootstraps").read_text() == "bootstrap\n"
    run_make(checkout, target)
    assert (checkout / "bootstraps").read_text() == "bootstrap\n"


def test_github_rotation_replaces_then_publishes(checkout):
    steps = checkout / "scripts/steps"
    steps.mkdir()
    (steps / "secrets.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    output = run_make(checkout, "setup-github-rotate")
    assert [json.loads(line) for line in output.splitlines()] == [["--replace"], ["--only", "hub_wiring"]]


def test_start_applies_service_changes_then_starts_the_hub(checkout):
    steps = checkout / "scripts/steps"
    steps.mkdir()
    (steps / "services.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    output = run_make(checkout, "start")
    assert [json.loads(line) for line in output.splitlines()] == [
        ["--force"], ["--only", "scion_settings,scion_start"]]


def test_venv_refreshes_requirements_and_recovers_missing_python(checkout):
    run_make(checkout, "venv")
    stamp = checkout / ".venv/.requirements-installed"
    os.utime(stamp, (1, 1))
    run_make(checkout, "venv")
    assert (checkout / "bootstraps").read_text().count("bootstrap") == 2
    (checkout / ".venv/bin/python").unlink()
    run_make(checkout, "venv")
    assert (checkout / "bootstraps").read_text().count("bootstrap") == 3


def test_help_needs_no_environment(checkout):
    assert "make setup" in run_make(checkout)
    assert not (checkout / ".venv").exists()


@pytest.mark.parametrize("answer", ["y\n", "n\n", ""])
def test_missing_python_offers_docker_and_requires_acceptance(checkout, answer):
    fakebin = checkout / "fakebin"
    fakebin.mkdir()
    docker = fakebin / "docker"
    docker.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > docker-args\n")
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}"}
    result = subprocess.run(["make", "--no-print-directory", "PYTHON=missing-python", "setup"],
                            cwd=checkout, env=env, input=answer, text=True, capture_output=True)
    assert "Docker python:3.12-alpine?" in result.stdout
    if answer == "y\n":
        assert result.returncode == 0, result.stderr
        args = (checkout / "docker-args").read_text().splitlines()
        assert "python:3.12-alpine" in args
        assert "ASF_MAKE_TARGET=setup" in args
        assert "asf-python312-alpine" in " ".join(args)
    else:
        assert result.returncode != 0
        assert not (checkout / "docker-args").exists()


def bootstrap(checkout, *args, path=None):
    env = {**os.environ, "PATH": path} if path else None
    return subprocess.run(["sh", "scripts/bootstrap-python.sh", *args], cwd=checkout, env=env,
                          text=True, capture_output=True)


def test_bootstrap_uses_a_chosen_python_whose_path_has_spaces(checkout):
    spaced = checkout / "with space"
    spaced.mkdir()
    (spaced / "python").symlink_to(sys.executable)
    result = bootstrap(checkout, str(spaced / "python"), "command line")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(spaced / "python")


def test_bootstrap_skips_old_python_and_falls_back_to_the_venv(checkout):
    fakebin = checkout / "fakebin"
    fakebin.mkdir()
    for name in ("python3", "python3.10", "python3.11", "python3.12", "python3.13", "python3.14"):
        (fakebin / name).write_text("#!/bin/sh\nexit 1\n")  # behaves like Python 3.9
        (fakebin / name).chmod(0o755)
    venv = checkout / ".venv/bin/python"
    venv.parent.mkdir(parents=True)
    venv.symlink_to(sys.executable)
    path = f"{fakebin}:{os.environ['PATH']}"
    result = bootstrap(checkout, "python3", "default", str(venv), path=path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(venv)


def test_bootstrap_does_not_replace_a_missing_chosen_python(checkout):
    assert bootstrap(checkout, "--check", "missing-python", "command line").returncode == 1


def test_setup_args_pass_build_flags(checkout):
    output = run_make(checkout, "setup", "SETUP_ARGS=--build-images --build-scion")
    assert json.loads(output) == ["--build-images", "--build-scion"]
    output = run_make(checkout, "setup-images", "SETUP_ARGS=--build-images")
    assert json.loads(output) == ["--only", "build_images", "--build-images"]
