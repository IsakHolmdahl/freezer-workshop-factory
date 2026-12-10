"""Tests for the factory run exporter (telemetry/run-exporter)."""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "telemetry" / "run-exporter"))
import runs  # noqa: E402

ROLES = ["developer", "code-reviewer", "backlog-curator", "coordinator"]
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc).timestamp()


def issue(iid, kind="task", status="closed", owner="", author="coord1", parent=None,
          created="2026-11-16T10:00:00Z", closed="2026-11-16T10:30:00Z", labels=()):
    return {"short_id": iid, "title": f"Title {iid}", "status": status, "owner": owner, "author": author,
            "labels": [kind, *labels], "parent": {"short_id": parent} if parent else None,
            "created_at": created, "closed_at": closed if status == "closed" else None}


def summarize(issues, events=()):
    return runs.summarize("demo", issues, events, ROLES, now=NOW)


def test_run_groups_children_agents_and_labels():
    issues = [
        issue("ab1", "epic", closed="2026-11-16T11:00:00Z", labels=["user-interjection"]),
        issue("ab2", owner="ab2-api-developer", parent="ab1"),
        issue("ab3", owner="ab3-api-code-reviewer", parent="ab1", labels=["unrelated"]),
        issue("ab4", "bug", status="open", parent="ab3", labels=["rework", "friction"]),  # owner released
        issue("ab9", labels=["rework"]),  # not part of any epic
    ]
    events = [{"issue_short_id": "ab4", "actor": "ab4-fix-developer"}, {"issue_short_id": "ab4", "actor": "coord1"},
              {"issue_short_id": "ab4", "actor": "someone-else"}]

    (run,) = summarize(issues, events)

    assert (run.run, run.status, run.coordinator, run.duration) == ("ab1", "closed", "coord1", 3600)
    assert run.issues == {("task", "closed"): 2, ("bug", "open"): 1}
    assert run.labels == {"rework": 1, "friction": 1, "user-interjection": 1}
    assert {(a.slug, a.role, a.issue) for a in run.agents} == {
        ("coord1", "coordinator", "ab1"),
        ("ab2-api-developer", "developer", "ab2"),
        ("ab3-api-code-reviewer", "code-reviewer", "ab3"),
        ("ab4-fix-developer", "developer", "ab4"),
    }


def test_open_run_counts_duration_until_now():
    (run,) = summarize([issue("sf-1", "epic", status="open", created="2026-11-16T11:50:00Z")])
    assert run.closed is None and run.duration == 600


def test_agent_seen_in_two_runs_belongs_to_the_newest():
    first, second = summarize([issue("sf-1", "epic"), issue("sf-2", "epic", created="2026-11-16T11:00:00Z")])
    assert first.agents == [] and [a.slug for a in second.agents] == ["coord1"]


@pytest.mark.parametrize("slug,ref,role", [
    ("abc4-auth-developer", "abc4", "developer"),
    ("k7q-curator-backlog-curator", "k7q", "backlog-curator"),
    ("k7q-thing-mystery", "k7q", "mystery"),
])
def test_role_of(slug, ref, role):
    assert runs.role_of(slug, ref, ROLES) == role


def test_metric_families_and_dashboard_agree():
    pytest.importorskip("requests")
    pytest.importorskip("prometheus_client")
    import exporter

    found = summarize([issue("sf-1", "epic"), issue("sf-2", owner="sf-2-api-developer", parent="sf-1")])
    samples = {(s.name, tuple(sorted(s.labels.items()))): s.value
               for family in exporter.metric_families(found) for s in family.samples}
    key = (("project", "demo"), ("run", "sf-1"))
    assert samples[("asf_run_duration_seconds", key)] == 1800
    assert samples[("asf_run_labelled_issues", (("label", "rework"), *key))] == 0
    assert samples[("asf_run_agent_info", (("issue", "sf-2"), ("project", "demo"), ("role", "developer"),
                                           ("run", "sf-1"), ("scion_agent_slug", "sf-2-api-developer")))] == 1

    # every asf_* metric the dashboard queries is one the exporter publishes
    dashboard = (ROOT / "telemetry" / "grafana" / "dashboards" / "asf-run-comparison.json").read_text()
    json.loads(dashboard)
    published = {name for name, _ in samples}
    assert set(re.findall(r"asf_run_[a-z_]+", dashboard)) <= published


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


class FakeSession:
    """Serves /api/v1/issues per status and a two-page event log."""

    def __init__(self):
        self.headers, self.calls = {}, []
        self.events = [{"event_id": 1, "project_name": "demo", "issue_short_id": "sf-2", "actor": "sf-2-x-developer"},
                       {"event_id": 2, "project_name": "demo", "issue_short_id": None, "actor": "coord1"}]

    def get(self, url, params, timeout):
        self.calls.append((url, dict(params)))
        if url.endswith("/api/v1/issues"):
            rows = {"open": [issue("sf-1", "epic", status="open")],
                    "closed": [issue("sf-2", parent="sf-1")]}[params["status"]]
            for row in rows:
                row["project_name"] = "demo"
            return FakeResponse({"issues": rows, "complete": True, "truncated": False})
        pending = [e for e in self.events if e["event_id"] > params["after_id"]][:1]
        next_id = pending[-1]["event_id"] if pending else params["after_id"]
        return FakeResponse({"events": pending, "next_after_id": next_id, "reset_required": False})


def test_kata_client_reads_issues_and_events():
    pytest.importorskip("requests")
    pytest.importorskip("prometheus_client")
    import exporter

    session = FakeSession()
    client = exporter.KataClient("http://kata:7777/", "tok", session=session)
    (run,) = exporter.read_runs(client, ROLES, max_age_days=10_000)
    assert session.headers["Authorization"] == "Bearer tok"
    assert run.run == "sf-1" and run.issues == {("task", "closed"): 1}
    assert {a.slug for a in run.agents} == {"coord1", "sf-2-x-developer"}
    assert client.after_id == 2
    exporter.read_runs(client, ROLES, max_age_days=10_000)  # incremental: starts after the last event
    assert [c for c in session.calls if "events" in c[0]][-1][1]["after_id"] == 2
