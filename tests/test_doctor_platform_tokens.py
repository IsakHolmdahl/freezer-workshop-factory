"""Doctor checks added after the remote-installation demo run: image platform and expired agent tokens."""
import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import doctor  # noqa: E402
import factory_env as fe  # noqa: E402

NOW = datetime.datetime(2026, 12, 8, 8, 0, tzinfo=datetime.timezone.utc)


def _log(tmp_path, minutes_ago):
    lines = [json.dumps({"time": (NOW - datetime.timedelta(minutes=m)).isoformat().replace("+00:00", "Z"),
                         "msg": "agent token refused",
                         "error": "token validation failed: jwt: validation failed, token is expired (exp)"})
             for m in minutes_ago]
    lines.append(json.dumps({"time": NOW.isoformat(), "msg": "request served"}))
    path = tmp_path / "server.log"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_recent_expired_tokens_warn(tmp_path):
    [result] = doctor.check_agent_tokens(_log(tmp_path, [5, 10, 90]), now=NOW)
    assert result.status == doctor.WARN
    assert "2 requests" in result.detail


def test_old_expired_tokens_are_ok(tmp_path):
    [result] = doctor.check_agent_tokens(_log(tmp_path, [120]), now=NOW)
    assert result.status == doctor.OK


def test_missing_log_is_skipped(tmp_path):
    [result] = doctor.check_agent_tokens(tmp_path / "none.log", now=NOW)
    assert result.status == doctor.SKIP


def test_native_env_drops_platform_override():
    env = fe.native_env({"DOCKER_DEFAULT_PLATFORM": "linux/amd64", "PATH": "/bin"})
    assert env == {"PATH": "/bin"}


def _images_present(monkeypatch, images_enabled):
    """Every image exists and is native; record which ones the doctor inspects."""
    inspected = []

    def run(args, **_kwargs):
        inspected.append(args[3])
        return type("Proc", (), {"returncode": 0, "stdout": "linux/arm64\n"})()

    monkeypatch.setattr(doctor.fe, "run", run)
    monkeypatch.setattr(doctor.fe, "native_platform", lambda: "linux/arm64")
    monkeypatch.setattr(doctor.prebuilt, "images_enabled", lambda cfg=None: images_enabled)
    return inspected


def test_prebuilt_images_do_not_need_the_scion_base_image(monkeypatch):
    inspected = _images_present(monkeypatch, images_enabled=True)
    results = doctor.check_images()
    assert inspected == ["asf-opencode:latest"]
    assert [r.status for r in results] == [doctor.OK]


def test_local_image_builds_check_the_scion_base_image(monkeypatch):
    inspected = _images_present(monkeypatch, images_enabled=False)
    doctor.check_images()
    assert inspected == ["scion-local-base:latest", "asf-opencode:latest"]
