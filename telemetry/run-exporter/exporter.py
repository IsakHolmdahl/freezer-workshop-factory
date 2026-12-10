#!/usr/bin/env python3
"""Prometheus exporter for factory runs: reads Kata issues and publishes one set of
`asf_run_*` series per epic, so Grafana can group agent telemetry per coordinator task.

See TELEMETRY.md ("Runs"). Environment:
  KATA_SERVER              Kata daemon URL (default http://kata:7777)
  KATA_AUTH_TOKEN          bearer token for the daemon
  RUN_EXPORTER_PORT        listen port (default 9105)
  RUN_EXPORTER_MAX_AGE_DAYS  ignore epics older than this (default 30)
  RUN_EXPORTER_ROLES_DIR   directory whose sub-directories are the role names (templates/)
"""
import logging
import os
import time
from collections import defaultdict
from pathlib import Path

import requests
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

import runs

log = logging.getLogger("run-exporter")
PAGE = 500


def role_names(directory):
    path = Path(directory) if directory else None
    return sorted(p.name for p in path.iterdir() if p.is_dir()) if path and path.is_dir() else []


class KataClient:
    """The two read endpoints the exporter needs: every issue, and the event log."""

    def __init__(self, server, token="", session=None):
        self.server = server.rstrip("/")
        self.session = session or requests.Session()
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.after_id = 0
        self.actors = set()  # (project, issue short id, actor) seen in events so far

    def _get(self, path, **params):
        response = self.session.get(f"{self.server}{path}", params=params, timeout=10)
        response.raise_for_status()
        return response.json()

    def issues(self):
        """All issues of every project, open and closed (compact: no bodies)."""
        found = []
        for status in ("open", "closed"):
            cursor = None
            while True:
                page = self._get("/api/v1/issues", status=status, limit=PAGE, sort="oldest",
                                 compact="true", **({"cursor": cursor} if cursor else {}))
                found += page.get("issues") or []
                cursor = page.get("next_cursor")
                if page.get("complete", True) or not cursor:
                    break
        return found

    def events(self):
        """(project, issue short id, actor) for every event, read incrementally across scrapes."""
        while True:
            page = self._get("/api/v1/events", after_id=self.after_id, limit=PAGE)
            if page.get("reset_required"):
                self.after_id, self.actors = int(page.get("reset_after_id") or 0), set()
                continue
            for event in page.get("events") or []:
                if event.get("issue_short_id") and event.get("actor"):
                    self.actors.add((event.get("project_name") or "", event["issue_short_id"], event["actor"]))
            next_id = int(page.get("next_after_id") or self.after_id)
            if not page.get("events") or next_id <= self.after_id:
                break
            self.after_id = next_id
        return self.actors


def read_runs(client, roles, max_age_days):
    """All runs in every Kata project on the daemon."""
    issues, events = defaultdict(list), defaultdict(list)
    for issue in client.issues():
        issues[issue.get("project_name") or ""].append(issue)
    for project, iid, actor in client.events():
        events[project].append({"issue_short_id": iid, "actor": actor})
    found = []
    for project in sorted(issues):
        found += runs.summarize(project, issues[project], events[project], roles)
    oldest = time.time() - max_age_days * 86400
    return [run for run in found if run.created >= oldest]


def metric_families(found):
    """Prometheus metric families for a list of runs."""
    run_labels = ["project", "run"]

    def gauge(name, text, extra=()):
        return GaugeMetricFamily(name, text, labels=[*run_labels, *extra])

    info = gauge("asf_run_info", "A factory run: one epic given to a coordinator.",
                 ["title", "status", "coordinator"])
    agent = gauge("asf_run_agent_info", "Agent that worked in a run; join on scion_agent_slug.",
                  ["scion_agent_slug", "role", "issue"])
    created = gauge("asf_run_created_timestamp_seconds", "When the epic was created.")
    closed = gauge("asf_run_closed", "1 when the epic is closed, else 0.")
    duration = gauge("asf_run_duration_seconds", "Epic created to closed (to now while open).")
    issues = gauge("asf_run_issues", "Kata issues under the epic.", ["type", "status"])
    labelled = gauge("asf_run_labelled_issues", "Issues in the run carrying a friction label.", ["label"])
    agents = gauge("asf_run_agents", "Agents that worked in the run, per role.", ["role"])

    for run in found:
        key = [run.project, run.run]
        info.add_metric([*key, run.title, run.status, run.coordinator], 1)
        created.add_metric(key, run.created)
        closed.add_metric(key, 1 if run.closed else 0)
        duration.add_metric(key, run.duration)
        for (kind, status), count in sorted(run.issues.items()):
            issues.add_metric([*key, kind, status], count)
        for label in runs.FRICTION_LABELS:  # always present, so a clean run shows 0
            labelled.add_metric([*key, label], run.labels.get(label, 0))
        per_role = {}
        for item in run.agents:
            agent.add_metric([*key, item.slug, item.role, item.issue], 1)
            per_role[item.role] = per_role.get(item.role, 0) + 1
        for role, count in sorted(per_role.items()):
            agents.add_metric([*key, role], count)
    return [info, agent, created, closed, duration, issues, labelled, agents]


class RunCollector(Collector):
    def __init__(self, client, roles, max_age_days):
        self.client, self.roles, self.max_age_days = client, roles, max_age_days

    def collect(self):
        up = GaugeMetricFamily("asf_run_exporter_up", "1 when the last read of Kata succeeded.")
        try:
            found = read_runs(self.client, self.roles, self.max_age_days)
        except (requests.RequestException, ValueError) as error:
            log.error("cannot read Kata: %s", error)
            up.add_metric([], 0)
            yield up
            return
        up.add_metric([], 1)
        yield up
        yield from metric_families(found)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    env = os.environ
    client = KataClient(env.get("KATA_SERVER", "http://kata:7777"), env.get("KATA_AUTH_TOKEN", ""))
    roles = role_names(env.get("RUN_EXPORTER_ROLES_DIR"))
    REGISTRY.register(RunCollector(client, roles, float(env.get("RUN_EXPORTER_MAX_AGE_DAYS", "30"))))
    port = int(env.get("RUN_EXPORTER_PORT", "9105"))
    start_http_server(port)
    log.info("serving run metrics on :%s (%s roles known)", port, len(roles))
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
