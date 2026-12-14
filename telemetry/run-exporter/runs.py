"""Turn Kata issues into per-run summaries. A run is one epic: one task given to a coordinator.

Pure functions (no database, no Prometheus) so they can be unit-tested; exporter.py
feeds them compact issue projections and publishes the result.
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

# Labels the coordinator and workers put on issues (templates/coordinator/agents.md).
FRICTION_LABELS = ("rework", "friction", "agent-failed", "user-interjection", "escalation")
TITLE_LIMIT = 80


@dataclass
class Agent:
    slug: str
    role: str
    issue: str


@dataclass
class Run:
    project: str
    run: str                     # epic id
    title: str
    status: str
    coordinator: str
    created: float               # unix seconds
    closed: float | None
    duration: float              # closed - created, or now - created while open
    issues: Counter = field(default_factory=Counter)    # (issue_type, status) -> count
    labels: Counter = field(default_factory=Counter)   # friction label -> issues carrying it
    agents: list[Agent] = field(default_factory=list)


def timestamp(value):
    """Unix seconds from a Kata timestamp (datetime object or ISO text, UTC when naive)."""
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00").replace(" ", "T"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def role_of(slug, issue, roles):
    """Role from a worker name `<issue-id>-<topic>-<role>`; roles may contain hyphens."""
    rest = slug[len(issue):] if slug.startswith(issue) else slug
    for role in sorted(roles, key=len, reverse=True):
        if rest == role or rest.endswith("-" + role):
            return role
    return rest.rsplit("-", 1)[-1] or "unknown"


def summarize(project, issues, roles=(), now=None):
    """One Run per epic in this project. Follow parent UIDs, never blocking links."""
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    by_uid = {issue["uid"]: issue for issue in issues}
    epics = {uid for uid, issue in by_uid.items() if "epic" in issue["labels"]}

    def epic_of(uid):
        seen = set()
        while uid in by_uid and uid not in seen:
            if uid in epics:
                return uid
            seen.add(uid)
            uid = by_uid[uid].get("parent", {}).get("uid")
        return None

    runs = {}
    for uid in epics:
        epic = by_uid[uid]
        iid = epic["short_id"]
        created = timestamp(epic.get("created_at")) or now
        closed = timestamp(epic.get("closed_at")) if epic.get("status") == "closed" else None
        coordinator = str(epic.get("owner") or epic.get("author") or "")
        run = Run(project, iid, str(epic.get("title") or "")[:TITLE_LIMIT], str(epic.get("status") or "open"),
                  coordinator, created, closed, max(0.0, (closed or now) - created))
        if coordinator:
            run.agents.append(Agent(coordinator, "coordinator", iid))
        runs[uid] = run

    for uid, issue in by_uid.items():
        run = runs.get(epic_of(uid))
        if run is None:
            continue
        labels = set(issue["labels"])
        run.labels.update(labels.intersection(FRICTION_LABELS))
        if uid in epics:
            continue
        run.issues[("bug" if "bug" in labels else "task", issue["status"])] += 1
        iid = issue["short_id"]
        workers = {actor for actor in issue.get("attempts", ()) if actor.startswith(iid + "-")}
        if issue.get("owner"):
            workers.add(issue["owner"])
        for slug in sorted(workers - {run.coordinator}):
            run.agents.append(Agent(slug, role_of(slug, iid, roles), iid))

    ordered = sorted(runs.values(), key=lambda r: (r.created, r.run))
    # A PromQL join needs one run per agent: an agent seen in several runs counts for the newest.
    owner = {agent.slug: run.run for run in ordered for agent in run.agents}
    for run in ordered:
        unique = {a.slug: a for a in run.agents if owner[a.slug] == run.run}
        run.agents = list(unique.values())
    return ordered
