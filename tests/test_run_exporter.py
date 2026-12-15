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


def issue(iid, kind="task", status="closed", owner="", parent=None, labels=(),
          created="2026-11-16T10:00:00Z", closed="2026-11-16T10:30:00Z"):
    row = {"uid": "uid-" + iid, "short_id": iid, "title": f"Title {iid}", "labels": [kind, *labels],
           "status": status, "owner": owner, "author": "coord1", "created_at": created,
           "closed_at": closed if status == "closed" else None}
    if parent:
        row["parent"] = {"uid": "uid-" + parent, "short_id": parent}
    return row


def summarize(issues):
    return runs.summarize("demo", issues, ROLES, now=NOW)


def test_run_groups_children_agents_and_labels():
    issues = [
        issue("e111", "epic", closed="2026-11-16T11:00:00Z", labels=["user-interjection"]),
        issue("d222", owner="d222-api-developer", parent="e111"),
        issue("r333", owner="r333-api-code-reviewer", parent="d222"),
        {**issue("f444", "bug", status="open", parent="e111", labels=["rework", "friction", "agent-failed"]),
         "attempts": {"f444-fix-developer", "coord1", "someone-else"}},
        issue("o555", labels=["rework"]),  # not part of any epic
    ]
    (run,) = summarize(issues)
    assert (run.run, run.status, run.coordinator, run.duration) == ("e111", "closed", "coord1", 3600)
    assert run.issues == {("task", "closed"): 2, ("bug", "open"): 1}
    assert run.labels == {"rework": 1, "friction": 1, "agent-failed": 1, "user-interjection": 1}
    assert {(a.slug, a.role, a.issue) for a in run.agents} == {
        ("coord1", "coordinator", "e111"),
        ("d222-api-developer", "developer", "d222"),
        ("r333-api-code-reviewer", "code-reviewer", "r333"),
        ("f444-fix-developer", "developer", "f444"),
    }


def test_open_run_counts_duration_until_now():
    (run,) = summarize([issue("e111", "epic", status="open", created="2026-11-16 11:50:00")])
    assert run.closed is None and run.duration == 600


def test_api_read_preserves_unassigned_attempts_without_mixing_project_refs(monkeypatch):
    import exporter
    from unittest.mock import MagicMock

    monkeypatch.setattr(exporter.time, "time", lambda: NOW)
    session = MagicMock()
    monkeypatch.setattr(exporter.requests, "Session", lambda: session)
    get = session.__enter__.return_value.get
    get.return_value.json.side_effect = [
        {"complete": True, "issues": [
            {**issue("abc4", "epic"), "project_name": "one"},
            {**issue("abc4", "epic"), "uid": "other-uid", "project_name": "two"},
            {**issue("def5", parent="abc4", labels=["agent-failed"]), "project_name": "one", "project_id": 9},
        ]},
        {"events": [{"actor": "def5-api-developer"}, {"actor": "coord1"}]},
    ]
    found = {run.project: run for run in exporter.read_runs("http://kata:7777", "test", ROLES, 30)}
    assert [a.slug for a in found["one"].agents] == ["coord1", "def5-api-developer"]
    assert not found["two"].issues
    assert found["one"].issues == {("task", "closed"): 1}


def test_agent_seen_in_two_runs_belongs_to_the_newest():
    first, second = summarize([issue("e111", "epic"), issue("e222", "epic", created="2026-11-16 11:00:00")])
    assert first.agents == [] and [a.slug for a in second.agents] == ["coord1"]


@pytest.mark.parametrize("slug,issue,role", [
    ("a4a2-auth-developer", "a4a2", "developer"),
    ("c777-curator-backlog-curator", "c777", "backlog-curator"),
    ("c777-thing-mystery", "c777", "mystery"),
])
def test_role_of(slug, issue, role):
    assert runs.role_of(slug, issue, ROLES) == role


def test_metric_families_and_dashboard_agree():
    pytest.importorskip("prometheus_client")
    import exporter

    found = summarize([issue("e111", "epic"), issue("d222", parent="e111", owner="d222-api-developer")])
    samples = {(s.name, tuple(sorted(s.labels.items()))): s.value
               for family in exporter.metric_families(found) for s in family.samples}
    key = (("project", "demo"), ("run", "e111"))
    assert samples[("asf_run_duration_seconds", key)] == 1800
    assert samples[("asf_run_labelled_issues", (("label", "rework"), *key))] == 0
    assert samples[("asf_run_agent_info", (("issue", "d222"), ("project", "demo"), ("role", "developer"),
                                           ("run", "e111"), ("scion_agent_slug", "d222-api-developer")))] == 1

    # every asf_* metric the dashboard queries is one the exporter publishes
    dashboard = (ROOT / "telemetry" / "grafana" / "dashboards" / "asf-run-comparison.json").read_text()
    json.loads(dashboard)
    published = {name for name, _ in samples}
    assert set(re.findall(r"asf_run_[a-z_]+", dashboard)) <= published


def _role_regexes(expr):
    """The (generic, known-roles) regexes of the dashboard's nested label_replace."""
    return re.findall(r'"role", "\$1", "scion_agent_slug", "([^"]+)"', expr)


def _promql_role(slug, generic, known):
    # label_replace: anchored RE2 match; a later match overrides, a miss keeps the label
    role = None
    for pattern in (generic, known):
        m = re.fullmatch(pattern, slug)
        if m:
            role = m.group(1)
    return role


def test_compactions_by_role_panels_match_templates_and_role_of():
    dashboard = json.loads((ROOT / "telemetry" / "grafana" / "dashboards" / "scion-agent-telemetry.json").read_text())
    exprs = [t["expr"] for p in dashboard["panels"] if "by role" in p["title"] for t in p["targets"]]
    assert exprs, "no compactions-by-role panels"
    templates = {d.name for d in (ROOT / "templates").iterdir() if d.is_dir()}
    for expr in exprs:
        assert "asf_opencode_compactions_total" in expr
        generic, known = _role_regexes(expr)
        assert set(re.search(r"\(([^()]+)\)\)?$", known).group(1).split("|")) == templates
        for slug, issue_id in [("orch-architect", ""), ("ab12-login-fix-orch-architect", "ab12"),
                               ("ab12-review-code-reviewer", "ab12"), ("coordinator", ""),
                               ("ab12-topic-unknownrole", "ab12")]:
            assert _promql_role(slug, generic, known) == runs.role_of(slug, issue_id, templates), slug
