"""Tests for the CI image build plan (scripts/ci-images.py)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_images", ROOT / "scripts" / "ci-images.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def test_bases_come_first_and_files_exist():
    plan = ci.images("abc")
    seen = set()
    for image in plan:
        assert image.base is None or image.base in seen, f"{image.name} built before {image.base}"
        assert (ROOT / image.dockerfile).is_file(), image.dockerfile
        seen.add(image.name)
    # every pi tool layer is built and part of a variant
    tools = {d.name for d in (ROOT / ci.TOOL_LAYERS).iterdir() if (d / "Dockerfile").is_file()}
    assert tools <= {t for v in ci.VARIANTS for t in v.split(",")}


def test_only_adds_bases_and_push_command():
    names = [i.name for i in ci.with_bases(ci.images("abc"), ["asf-opencode-pnpm-python"])]
    assert names == ["scion-core-base", "scion-base", "asf-opencode", "asf-opencode-pnpm", "asf-opencode-pnpm-python"]
    image = next(i for i in ci.images("abc") if i.name == "asf-opencode-pnpm")
    argv = ci.commands(image, "ghcr.io/owner", ["sha-1", "latest"], True, "linux/amd64,linux/arm64")
    assert "--push" in argv and "BASE_IMAGE=ghcr.io/owner/asf-opencode:sha-1" in argv
    assert ["-t", "ghcr.io/owner/asf-opencode-pnpm:latest"] == argv[argv.index("ghcr.io/owner/asf-opencode-pnpm:latest") - 1:][:2]
    local = ci.commands(image, "ghcr.io/owner", ["sha-1"], False, "linux/amd64")
    assert local[:2] == ["docker", "build"] and "--push" not in local


def test_source_tag_is_pushed_and_labels_link_the_repository():
    image = next(i for i in ci.images("abc") if i.name == "asf-opencode")
    argv = ci.commands(image, "ghcr.io/owner", ["sha-1", "latest"], True, "linux/amd64,linux/arm64",
                       source_tag="src-123", repository_url="https://github.com/Owner/repo")
    assert ["-t", "ghcr.io/owner/asf-opencode:src-123"] == argv[argv.index("ghcr.io/owner/asf-opencode:src-123") - 1:][:2]
    assert "BASE_IMAGE=ghcr.io/owner/scion-base:sha-1" in argv  # bases by the shared first tag
    assert "org.opencontainers.image.source=https://github.com/Owner/repo" in argv


def test_published_source_tag_is_retagged_not_rebuilt(monkeypatch):
    image = next(i for i in ci.images("abc") if i.name == "mlflow-full")
    argv = ci.retag_command(image, "ghcr.io/owner", ["sha-1", "latest"], "src-9")
    assert argv[:4] == ["docker", "buildx", "imagetools", "create"]
    assert argv[-1] == "ghcr.io/owner/mlflow-full:src-9"
    assert "ghcr.io/owner/mlflow-full:latest" in argv

    ran = []
    monkeypatch.setattr(ci, "published", lambda ref: ref.endswith(":src-1"))
    monkeypatch.setattr(ci, "source_tags", lambda plan: {i.name: "src-1" if i.name == "mlflow-full" else "src-2"
                                                           for i in plan})
    monkeypatch.setattr(ci, "scion_commit", lambda: "abc")
    monkeypatch.setattr(ci.subprocess, "run", lambda argv, **kw: ran.append(argv))
    import scion_source

    monkeypatch.setattr(scion_source, "ensure_source", lambda **kw: False)
    ci.main(["build", "--push", "--registry", "ghcr.io/Owner", "--tag", "sha-1",
             "--only", "mlflow-full,asf-run-exporter"])
    assert ran[0][:4] == ["docker", "buildx", "imagetools", "create"]
    assert ran[1][:3] == ["docker", "buildx", "build"] and "ghcr.io/owner/asf-run-exporter:src-2" in ran[1]


def test_setup_pulls_what_ci_publishes():
    """Every image setup can pull (agent variants, base, compose builds) is in the CI plan."""
    names = {image.name for image in ci.images("abc")}
    assert {"asf-opencode", "scion-base", "mlflow-full", "asf-run-exporter"} <= names
    import image_plan

    assert {image_plan.variant_image(v.split(",")) for v in ci.VARIANTS} <= names
