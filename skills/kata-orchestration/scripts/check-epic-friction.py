#!/usr/bin/env python3
"""Check whether an epic's Kata issues crossed friction thresholds warranting `backlog-curator`.

Usage: python3 <this skill>/scripts/check-epic-friction.py [epic-ref]

Optional environment variables (template or project env):
  CURATE_MIN_INTERJECTION  Minimum user-interjection issues to trigger (default: 1)
  CURATE_MIN_FAILED        Minimum failed/rework issues to trigger (default: 1)
  CURATE_MIN_FRICTION      Minimum friction-labeled issues to trigger (default: 1)
  CURATE_MAX_DURATION_SEC  Duration threshold in seconds for a friction issue, e.g.
                           "60" or "1m" or "90s" (default: 60, i.e. 1 minute)

Exits 0 and prints a one-line summary when curation should run; exits 1 otherwise.
"""
from datetime import datetime
import json
import os
import re
import subprocess
import sys


def parse_duration_seconds(raw, default=60):
    if not raw:
        return default
    raw = str(raw).strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smh]?)", raw)
    if not m:
        return default
    val, unit = int(m.group(1)), m.group(2)
    return val * {"": 1, "s": 1, "m": 60, "h": 3600}[unit]


def parse_iso(ts):
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _duration_seconds(item):
    if isinstance(item.get("duration_sec"), (int, float)):
        return int(item["duration_sec"])
    start = parse_iso(item.get("created_at"))
    end = parse_iso(item.get("closed_at") or item.get("updated_at"))
    return int((end - start).total_seconds()) if start and end else None


def _issue_id(item):
    return str(item.get("short_id") or item.get("id") or item.get("uid") or "")


def _combined_text(item):
    parts = [
        str(item.get("body") or ""),
        str(item.get("notes") or ""),
        str(item.get("close_message") or ""),
        str(item.get("close_reason") or ""),
    ]
    for comment in item.get("comments") or []:
        if isinstance(comment, dict):
            parts.append(str(comment.get("body") or ""))
        elif isinstance(comment, str):
            parts.append(comment)
    return "\n".join(p for p in parts if p)


def analyze(issues, env=os.environ):
    """Curation analysis: {"triggered", "summary", "counts", "items"}."""
    min_interjection = int(env.get("CURATE_MIN_INTERJECTION", "1") or 1)
    min_failed = int(env.get("CURATE_MIN_FAILED", "1") or 1)
    min_friction = int(env.get("CURATE_MIN_FRICTION", "1") or 1)
    max_sec = parse_duration_seconds(
        env.get("CURATE_MAX_DURATION_SEC") or env.get("CURATE_MAX_DURATION"), 60
    )

    interjections, failed, friction, slow = [], [], [], []
    for item in issues:
        if not isinstance(item, dict):
            continue
        labels = set(item.get("labels") or [])
        if "curated" in labels or "blocker-memory" in labels:
            continue
        iid = _issue_id(item)
        title = str(item.get("title") or "")
        combined_text = _combined_text(item)
        if "user-interjection" in labels or "USER_INTERJECTION:" in combined_text:
            interjections.append(iid)
        if (labels & {"agent-failed", "rework", "escalation"}
                or title.startswith("Fix:")
                or "ATTEMPT_FAILED:" in combined_text):
            failed.append(iid)
        if "friction" in labels or "FRICTION:" in combined_text:
            friction.append(iid)
            seconds = _duration_seconds(item)
            if seconds is not None and seconds >= max_sec:
                slow.append(f"{iid}({seconds}s)")

    reasons = []
    if len(interjections) >= min_interjection:
        reasons.append(f"user_interjection={len(interjections)} [{','.join(interjections)}]")
    if len(failed) >= min_failed:
        reasons.append(f"failed/rework={len(failed)} [{','.join(failed)}]")
    if len(friction) >= min_friction:
        reasons.append(f"friction={len(friction)} [{','.join(friction)}]")
    if slow:
        reasons.append(f"slow_friction>={max_sec}s [{','.join(slow)}]")
    return {
        "triggered": bool(reasons),
        "summary": "; ".join(reasons) if reasons else "clean (below curation thresholds)",
        "counts": {"user_interjection": len(interjections), "failed_or_rework": len(failed),
                   "friction": len(friction)},
        "items": {"user_interjection": interjections, "failed_or_rework": failed,
                  "friction": friction, "slow_friction": slow},
    }


def evaluate(issues, env=os.environ):
    result = analyze(issues, env)
    return result["triggered"], result["summary"] if result["triggered"] else ""


def _has_friction_signal(item):
    if not isinstance(item, dict):
        return False
    labels = set(item.get("labels") or [])
    if "curated" in labels or "blocker-memory" in labels:
        return False
    title = str(item.get("title") or "")
    combined_text = _combined_text(item)
    return bool(
        labels & {"user-interjection", "agent-failed", "rework", "escalation", "friction"}
        or title.startswith("Fix:")
        or "USER_INTERJECTION:" in combined_text
        or "ATTEMPT_FAILED:" in combined_text
        or "FRICTION:" in combined_text
    )


def _run_kata_json(args, project=None):
    cmd = ["kata", *(["--project", project] if project else []), *args, "--json"]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout or "{}")
    except ValueError:
        return None


def _extract_issues(payload):
    if isinstance(payload, list):
        return [e for e in payload if isinstance(e, dict)]
    if isinstance(payload, dict):
        if isinstance(payload.get("issues"), list):
            return [e for e in payload["issues"] if isinstance(e, dict)]
        if isinstance(payload.get("issue"), dict):
            issue = dict(payload["issue"])
            if isinstance(payload.get("comments"), list) and "comments" not in issue:
                issue["comments"] = payload["comments"]
            return [issue]
        if payload.get("short_id") or payload.get("uid") or payload.get("id"):
            return [payload]
    return []


def _parent_matches(item, epic_refs):
    parent = item.get("parent")
    if isinstance(parent, str) and parent in epic_refs:
        return True
    if isinstance(parent, dict):
        for key in ("short_id", "uid", "id"):
            if parent.get(key) in epic_refs:
                return True
    for link in item.get("links") or []:
        if isinstance(link, dict) and link.get("type") in ("parent", "child_of"):
            for key in ("target", "short_id", "uid", "ref"):
                if link.get(key) in epic_refs:
                    return True
    return False


def load_epic_and_children(epic_id, project=None):
    items, seen = [], set()
    epic_refs = {epic_id} if epic_id else set()

    def add_issue(entry):
        key = entry.get("uid") or _issue_id(entry)
        if not key or key in seen:
            return
        seen.add(key)
        items.append(entry)

    if epic_id:
        shown = _run_kata_json(["show", epic_id], project=project)
        for entry in _extract_issues(shown):
            for k in ("short_id", "uid", "id"):
                if entry.get(k):
                    epic_refs.add(str(entry[k]))
            add_issue(entry)

    listed = _run_kata_json(["list", "--status", "all", "--limit", "0"], project=project)
    for entry in _extract_issues(listed):
        if not epic_id or _parent_matches(entry, epic_refs) or _has_friction_signal(entry):
            add_issue(entry)
    return items


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    project = None
    if "--project" in argv:
        idx = argv.index("--project")
        if idx + 1 < len(argv):
            project = argv[idx + 1]
            del argv[idx:idx + 2]
    epic_id = argv[0] if (argv and not argv[0].startswith("-")) else None
    issues = load_epic_and_children(epic_id, project=project)
    should, summary = evaluate(issues)
    if should:
        print(f"CURATE_TRIGGERED: {summary}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
