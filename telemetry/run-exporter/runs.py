"""Turn Kata issues into per-run summaries. A run is one epic: one task given to a coordinator.

Pure functions (no HTTP, no Prometheus) so they can be unit-tested; exporter.py
feeds them issues and events from the Kata daemon and publishes the result.
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

# Labels the coordinator and workers put on issues (skills/kata-orchestration).
FRICTION_LABELS = ("rework", "friction", "agent-failed", "user-interjection", "escalation")
# Kata has no issue types: the dispatcher marks the kind with one of these labels.
KIND_LABELS = ("epic", "bug", "task", "blocker-memory")
TITLE_LIMIT = 80


@dataclass
class Agent:
    slug: str
    role: str
    issue: str


@dataclass
class Run:
    project: str
    run: str                     # epic short id
    title: str
    status: str
    coordinator: str
    created: float               # unix seconds
    closed: float | None
    duration: float              # closed - created, or now - created while open
    issues: Counter = field(default_factory=Counter)   # (kind, status) -> count
    labels: Counter = field(default_factory=Counter)   # friction label -> issues carrying it
    agents: list[Agent] = field(default_factory=list)


def timestamp(value):
    """Unix seconds from an ISO timestamp (datetime or text, UTC when naive)."""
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
    """Role from a worker name `<issue-ref>-<topic>-<role>`; roles may contain hyphens."""
    rest = slug[len(issue):] if slug.startswith(issue) else slug
    for role in sorted(roles, key=len, reverse=True):
        if rest == role or rest.endswith("-" + role):
            return role
    return rest.rsplit("-", 1)[-1] or "unknown"


def short_id(issue):
    return str(issue.get("short_id") or "")


def kind_of(issue):
    labels = set(issue.get("labels") or ())
    return next((kind for kind in KIND_LABELS if kind in labels), "task")


def _parent_of(issue):
    parent = issue.get("parent")
    if isinstance(parent, dict):
        return str(parent.get("short_id") or "")
    return str(parent or "")


def summarize(project, issues, events=(), roles=(), now=None):
    """One Run per epic in `issues` (one Kata project), oldest first.

    issues: Kata issue objects (short_id, title, status, labels, parent{short_id},
            owner, author, created_at, closed_at)
    events: issue_short_id, actor
    """
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    by_id = {short_id(i): i for i in issues if short_id(i)}
    parents = {iid: _parent_of(i) for iid, i in by_id.items()}
    epics = {iid for iid, i in by_id.items() if kind_of(i) == "epic"}

    def epic_of(iid):
        seen = set()
        while iid and iid not in seen:
            if iid in epics:
                return iid
            seen.add(iid)
            iid = parents.get(iid, "")
        return None

    runs = {}
    for iid in epics:
        epic = by_id[iid]
        created = timestamp(epic.get("created_at")) or now
        closed = timestamp(epic.get("closed_at")) if epic.get("status") == "closed" else None
        coordinator = str(epic.get("owner") or epic.get("author") or "")
        run = Run(project, iid, str(epic.get("title") or "")[:TITLE_LIMIT], str(epic.get("status") or "open"),
                  coordinator, created, closed, max(0.0, (closed or now) - created))
        if coordinator:
            run.agents.append(Agent(coordinator, "coordinator", iid))
        runs[iid] = run

    members = {}  # issue short id -> run, for every issue under an epic (the epic included)
    for iid, issue in by_id.items():
        run = runs.get(epic_of(iid))
        if run is None:
            continue
        members[iid] = run
        if iid != run.run:
            run.issues[(kind_of(issue), str(issue.get("status") or "open"))] += 1
        for label in set(issue.get("labels") or ()) & set(FRICTION_LABELS):
            run.labels[label] += 1

    # Workers: whoever owns an issue, plus everyone who acted on it under a name that
    # starts with the issue ref (a failed attempt loses its owner but keeps its events).
    workers = {(iid, str(i.get("owner") or "")) for iid, i in by_id.items()}
    workers |= {(str(e.get("issue_short_id") or ""), str(e.get("actor") or "")) for e in events
                if e.get("issue_short_id")
                and str(e.get("actor") or "").startswith(str(e["issue_short_id"]) + "-")}
    for iid, slug in sorted(workers):
        run = members.get(iid)
        if run and slug and iid != run.run and slug != run.coordinator:
            run.agents.append(Agent(slug, role_of(slug, iid, roles), iid))

    ordered = sorted(runs.values(), key=lambda r: (r.created, r.run))
    # A PromQL join needs one run per agent: an agent seen in several runs counts for the newest.
    owner = {agent.slug: run.run for run in ordered for agent in run.agents}
    for run in ordered:
        unique = {a.slug: a for a in run.agents if owner[a.slug] == run.run}
        run.agents = list(unique.values())
    return ordered
