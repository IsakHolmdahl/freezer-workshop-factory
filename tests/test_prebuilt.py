"""Tests for prebuilt images and the prebuilt Scion binary (scripts/prebuilt.py, scripts/image_plan.py).

Git runs against throwaway repositories; Docker and HTTP are replaced by fakes.
"""
import gzip
import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import image_plan
import prebuilt

CFG = {"scion": {"image_registry": "ghcr.io/Owner"}, "prebuilt": {"images": True}}


# --- source tags ------------------------------------------------------------------------------

def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "factory"
    (root / "mlflow").mkdir(parents=True)
    (root / "mlflow" / "Dockerfile").write_text("FROM python\n")
    (root / "other").mkdir()
    (root / "other" / "file").write_text("x\n")
    git(root, "init", "-q")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return root


def test_tree_id_is_the_committed_tree_and_none_with_local_changes(repo):
    tree = image_plan.tree_id("mlflow", repo)
    assert tree and len(tree) == 40
    (repo / "other" / "file").write_text("changed\n")
    assert image_plan.tree_id("mlflow", repo) == tree  # changes elsewhere do not matter
    (repo / "mlflow" / "Dockerfile").write_text("FROM python:3\n")
    assert image_plan.tree_id("mlflow", repo) is None
    git(repo, "checkout", "--", "mlflow")
    (repo / "mlflow" / "new.txt").write_text("untracked\n")
    assert image_plan.tree_id("mlflow", repo) is None


def test_tree_id_outside_git_is_none(tmp_path):
    (tmp_path / "ctx").mkdir()
    assert image_plan.tree_id("ctx", tmp_path) is None


def test_source_tags_are_stable_and_follow_their_base():
    plan = image_plan.images("c0ffee")
    trees = {image.context: f"tree-{image.context}" for image in plan}
    tags = image_plan.source_tags(plan, tree=lambda context, root: trees[context])
    assert tags == image_plan.source_tags(plan, tree=lambda context, root: trees[context])
    assert all(tag.startswith("src-") and len(tag) == 20 for tag in tags.values())
    assert len(set(tags.values())) == len(tags)

    trees["scion"] = "changed"  # scion-base changes: everything built on it changes too
    changed = image_plan.source_tags(plan, tree=lambda context, root: trees[context])
    assert changed["mlflow-full"] == tags["mlflow-full"]
    assert changed["scion-core-base"] == tags["scion-core-base"]
    for name in ("scion-base", "asf-opencode", "asf-opencode-pnpm-python"):
        assert changed[name] != tags[name]


def test_local_changes_in_a_base_remove_the_source_tag_of_everything_on_it():
    plan = image_plan.images("c0ffee")
    tags = image_plan.source_tags(plan, tree=lambda context, root: None if context == "scion" else "t")
    assert tags["scion-base"] is None and tags["asf-opencode-pnpm"] is None
    assert tags["mlflow-full"] and tags["scion-core-base"]


def test_harness_tools():
    assert image_plan.harness_tools("asf-opencode") == ""
    assert image_plan.harness_tools("asf-opencode-pnpm-python") == "pnpm,python"
    with pytest.raises(ValueError):
        image_plan.harness_tools("claude")


def test_pinned_image_tag_wins():
    cfg = {**CFG, "prebuilt": {"image_tag": "v1.0.0"}}
    assert prebuilt.image_tags(["asf-opencode", "mlflow-full"], cfg) == {"asf-opencode": "v1.0.0",
                                                                         "mlflow-full": "v1.0.0"}


def test_image_tags_without_pin_use_source_tags(monkeypatch):
    tags = prebuilt.image_tags(["asf-opencode-pnpm"], CFG, tree=lambda context, root: "t")
    assert tags["asf-opencode-pnpm"].startswith("src-")


# --- pulling images --------------------------------------------------------------------------

@pytest.fixture
def docker(monkeypatch):
    """Fake `docker`: images present locally, pulls that succeed, recorded commands."""
    state = SimpleNamespace(local={}, pullable=set(), calls=[])

    def fake(args, *, stream=False, timeout=120):
        state.calls.append(args)
        if args[:2] == ["image", "inspect"]:
            ref = args[-1]
            return (ref in state.local), state.local.get(ref, "")
        if args[0] == "pull":
            ref = args[-1]
            if ref in state.pullable:
                state.local[ref] = "linux/arm64"
                return True, ""
            return False, ""
        if args[0] == "tag":
            state.local[args[2]] = state.local[args[1]]
            return True, ""
        raise AssertionError(args)

    monkeypatch.setattr(prebuilt, "_docker", fake)
    return state


def test_fetch_pulls_then_tags_with_local_build_names(docker):
    docker.pullable.add("ghcr.io/owner/asf-opencode:src-1")
    result = prebuilt.fetch_image("asf-opencode", "src-1", ["ghcr.io/owner/asf-opencode:latest", "asf-opencode:latest"],
                                  platform_="linux/arm64", cfg=CFG, log=lambda m: None)
    assert result.ref == "ghcr.io/owner/asf-opencode:src-1"
    assert ["pull", "--platform", "linux/arm64", "ghcr.io/owner/asf-opencode:src-1"] in docker.calls
    assert docker.local["asf-opencode:latest"] == "linux/arm64"


def test_present_image_is_not_pulled_again(docker):
    docker.local["ghcr.io/owner/mlflow-full:src-2"] = "linux/arm64"
    result = prebuilt.fetch_image("mlflow-full", "src-2", ["ghcr.io/owner/mlflow-full:latest"],
                                  platform_="linux/arm64", cfg=CFG)
    assert result.ref and not any(call[0] == "pull" for call in docker.calls)


def test_present_image_for_another_platform_is_pulled(docker):
    docker.local["ghcr.io/owner/mlflow-full:src-2"] = "linux/amd64"
    docker.pullable.add("ghcr.io/owner/mlflow-full:src-2")
    prebuilt.fetch_image("mlflow-full", "src-2", [], platform_="linux/arm64", cfg=CFG, log=lambda m: None)
    assert any(call[0] == "pull" for call in docker.calls)


def test_failed_pull_and_missing_tag_report_a_reason(docker):
    failed = prebuilt.fetch_image("asf-opencode", "src-9", [], cfg=CFG, log=lambda m: None)
    assert failed.ref is None and "could not pull ghcr.io/owner/asf-opencode:src-9" in failed.reason
    untagged = prebuilt.fetch_image("asf-opencode", None, [], cfg=CFG)
    assert untagged.ref is None and "local changes" in untagged.reason
    assert prebuilt.fetch_image("x", "t", [], cfg={}).reason == "scion.image_registry is empty"


def test_agent_images_are_tagged_like_build_harness(docker, monkeypatch):
    monkeypatch.setattr(prebuilt.fe, "native_platform", lambda: "linux/arm64")
    monkeypatch.setattr(prebuilt, "image_tags", lambda names, cfg=None: {n: "src-7" for n in names})
    docker.pullable.add("ghcr.io/owner/asf-opencode-pnpm-python:src-7")
    [result] = prebuilt.fetch_agent_images(["pnpm,python"], cfg=CFG, log=lambda m: None)
    assert result.ref
    assert "ghcr.io/owner/asf-opencode-pnpm-python:latest" in docker.local
    assert "asf-opencode-pnpm-python:latest" in docker.local


def test_compose_images_map_build_contexts_to_ci_images(docker, monkeypatch):
    config = {"services": {
        "mlflow": {"image": "ghcr.io/owner/mlflow-full:latest",
                   "build": {"context": str(image_plan.ROOT / "mlflow")}},
        "run-exporter": {"image": "asf-run-exporter:2",
                         "build": {"context": str(image_plan.ROOT / "telemetry/run-exporter")}},
        "kata": {"image": "ghcr.io/kenn-io/kata:0.24.0"},
    }}
    stack = SimpleNamespace(run=lambda *args, **kw: SimpleNamespace(stdout=json.dumps(config)))
    assert prebuilt.compose_targets(stack) == {"mlflow-full": "ghcr.io/owner/mlflow-full:latest",
                                               "asf-run-exporter": "asf-run-exporter:2"}
    monkeypatch.setattr(prebuilt.fe, "native_platform", lambda: None)
    monkeypatch.setattr(prebuilt, "image_tags", lambda names, cfg=None: {n: "src-3" for n in names})
    docker.pullable.update({"ghcr.io/owner/mlflow-full:src-3", "ghcr.io/owner/asf-run-exporter:src-3"})
    results = prebuilt.fetch_compose_images(stack, cfg=CFG, log=lambda m: None)
    assert all(r.ref for r in results)
    assert "asf-run-exporter:2" in docker.local


def test_unreadable_compose_config_is_not_available():
    stack = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(stdout="not json"))
    [result] = prebuilt.fetch_compose_images(stack, cfg=CFG)
    assert result.ref is None


# --- Scion binary ----------------------------------------------------------------------------

def test_host_target_names():
    assert prebuilt.host_target("Linux", "aarch64") == "linux-arm64"
    assert prebuilt.host_target("Darwin", "x86_64") == "darwin-amd64"
    assert prebuilt.host_target("Windows", "AMD64") is None
    assert prebuilt.release_tag("8845a940763f91519d25") == "scion-8845a940763f"
    assert prebuilt.asset_name("linux-arm64") == "scion-linux-arm64.gz"


def test_parse_sums():
    digest = "a" * 64
    assert prebuilt.parse_sums(f"{digest}  scion-linux-arm64.gz\n{digest} *SHA\nbad line\n") == {
        "scion-linux-arm64.gz": digest, "SHA": digest}


class FakeResponse:
    def __init__(self, body=b"", status=200):
        self.status_code = status
        self.body = body
        self.text = body.decode(errors="replace")

    def iter_content(self, size):
        yield self.body


@pytest.fixture
def release(monkeypatch):
    """A fake GitHub release scion-<commit> with one asset."""
    packed = gzip.compress(b"#!/bin/sh\necho scion\n")
    state = SimpleNamespace(files={}, requests=[])
    base = "https://github.com/me/factory/releases/download/scion-0123456789ab/"
    state.files[base + "scion-linux-arm64.gz"] = packed
    state.files[base + "SHA256SUMS"] = f"{hashlib.sha256(packed).hexdigest()}  scion-linux-arm64.gz\n".encode()

    def get(url, *, stream=False):
        state.requests.append(url)
        if url in state.files:
            return FakeResponse(state.files[url]), ""
        return None, "HTTP 404"

    monkeypatch.setattr(prebuilt, "_get", get)
    return state


CFG_REPO = {"prebuilt": {"github_repository": "me/factory"}}


def test_scion_download_checks_sum_unpacks_and_caches(release, tmp_path):
    binary, how = prebuilt.fetch_scion("0123456789abcdef", cfg=CFG_REPO, target="linux-arm64",
                                       cache=tmp_path, log=lambda m: None)
    assert how == "downloaded"
    assert binary.read_bytes() == b"#!/bin/sh\necho scion\n" and binary.stat().st_mode & 0o111
    assert not list(binary.parent.glob("*.part"))
    again, how = prebuilt.fetch_scion("0123456789abcdef", cfg=CFG_REPO, target="linux-arm64", cache=tmp_path)
    assert again == binary and how == "cached" and len(release.requests) == 2


def test_scion_with_wrong_checksum_is_rejected(release, tmp_path):
    key = next(k for k in release.files if k.endswith(".gz"))
    release.files[key] = gzip.compress(b"tampered")
    binary, how = prebuilt.fetch_scion("0123456789abcdef", cfg=CFG_REPO, target="linux-arm64",
                                       cache=tmp_path, log=lambda m: None)
    assert binary is None and "SHA-256" in how
    assert not list(tmp_path.rglob("scion-linux-arm64"))


def test_missing_release_or_asset_is_not_available(release, tmp_path):
    binary, how = prebuilt.fetch_scion("ffffffffffffffff", cfg=CFG_REPO, target="linux-arm64", cache=tmp_path)
    assert binary is None and "no prebuilt Scion release scion-ffffffffffff" in how
    binary, how = prebuilt.fetch_scion("0123456789abcdef", cfg=CFG_REPO, target="darwin-amd64", cache=tmp_path)
    assert binary is None and "has no scion-darwin-amd64.gz" in how


def test_scion_source_with_local_changes_is_built(monkeypatch):
    monkeypatch.setattr(prebuilt.image_plan, "scion_commit", lambda root=None: "abc")
    monkeypatch.setattr(prebuilt.image_plan, "tree_id", lambda context, root=None: None)
    assert prebuilt.fetch_scion(cfg=CFG_REPO) == (None, "the Scion source (scion/) has local changes")


def test_binary_commit_reads_scion_version(tmp_path):
    script = tmp_path / "scion"
    script.write_text("#!/bin/sh\necho 'scion v0.3.0-preview.5 (commit 8845a940)'\n")
    script.chmod(0o755)
    assert prebuilt.binary_commit(script) == "8845a940"
    assert prebuilt.binary_commit(tmp_path / "missing") is None


def test_status_command_runs(capsys):
    assert prebuilt.main(["status"]) == 0
    assert "registry:" in capsys.readouterr().out


def test_config_switches():
    assert prebuilt.images_enabled({}) and prebuilt.scion_enabled({})
    assert not prebuilt.images_enabled({"prebuilt": {"images": False}})
    assert prebuilt.registry(CFG) == "ghcr.io/owner"


def test_committed_config_points_at_the_repository_owner():
    import yaml

    config = yaml.safe_load((Path(image_plan.ROOT) / "asf.yaml").read_text())
    assert config["scion"]["image_registry"] == "ghcr.io/isakholmdahl"
    assert config["prebuilt"]["github_repository"].lower() == "isakholmdahl/freezer-workshop-factory"
