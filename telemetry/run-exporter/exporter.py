#!/usr/bin/env python3
"""Prometheus exporter for factory runs: reads Kata issues and publishes one set of
`asf_run_*` series per epic, so Grafana can group agent telemetry per coordinator task.

See TELEMETRY.md ("Runs"). Environment:
  KATA_SERVER, KATA_AUTH_TOKEN   shared Kata daemon
  RUN_EXPORTER_PORT        listen port (default 9105)
  RUN_EXPORTER_MAX_AGE_DAYS  ignore epics older than this (default 30)
  RUN_EXPORTER_ROLES_DIR   directory whose sub-directories are the role names (templates/)
"""
from collections import defaultdict
import logging
import os
import time
from pathlib import Path

import requests
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

import runs

log = logging.getLogger("run-exporter")


def role_names(directory):
    path = Path(directory) if directory else None
    return sorted(p.name for p in path.iterdir() if p.is_dir()) if path and path.is_dir() else []


def read_runs(server, token, roles, max_age_days):
    """Read compact issue projections across active projects in a single request."""
    oldest = time.time() - max_age_days * 86400
    projects = defaultdict(list)
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {token}"

        def get(endpoint, **params):
            response = session.get(f"{server.rstrip('/')}/api/v1/{endpoint}", params=params, timeout=5)
            response.raise_for_status()
            return response.json()

        # Omitting status includes closed issues; the API does not accept the CLI's 'all'.
        data = get("issues", limit=0, compact="true")
        if not data["complete"]:
            raise ValueError("incomplete Kata issue list")
        for issue in data["issues"]:
            if (runs.timestamp(issue["created_at"]) or 0) < oldest:
                continue
            projects[issue["project_name"]].append(issue)
            # Unassigning a failed worker loses its name from the issue projection.
            if "agent-failed" in issue["labels"]:
                endpoint = f"projects/{issue['project_id']}/events"
                after = 0
                actors = set()
                while True:
                    page = get(endpoint, issue=issue["uid"], after_id=after, limit=1000)
                    actors.update(event["actor"] for event in page["events"])
                    if len(page["events"]) < 1000:
                        break
                    after = page["next_after_id"]
                issue["attempts"] = actors
    return [run for name, issues in projects.items() for run in runs.summarize(name, issues, roles)]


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
    labelled = gauge("asf_run_labelled_issues", "Kata issues in the run carrying a friction label.", ["label"])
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
    def __init__(self, server, token, roles, max_age_days):
        self.server, self.token = server, token
        self.roles, self.max_age_days = roles, max_age_days

    def collect(self):
        up = GaugeMetricFamily("asf_run_exporter_up", "1 when the last read of Kata succeeded.")
        try:
            found = read_runs(self.server, self.token, self.roles, self.max_age_days)
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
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

    roles = role_names(env.get("RUN_EXPORTER_ROLES_DIR"))
    REGISTRY.register(RunCollector(env["KATA_SERVER"], env["KATA_AUTH_TOKEN"], roles,
                                   float(env.get("RUN_EXPORTER_MAX_AGE_DAYS", "30"))))
    port = int(env.get("RUN_EXPORTER_PORT", "9105"))
    start_http_server(port)
    log.info("serving run metrics on :%s (%s roles known)", port, len(roles))
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
