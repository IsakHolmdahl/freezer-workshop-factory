#!/usr/bin/env python3
"""Check whether a Kata epic crossed friction thresholds warranting `backlog-curator`.

Usage: python3 <this skill>/scripts/check-epic-friction.py <epic-id>

Optional environment variables (template or project env):
  CURATE_MIN_INTERJECTION  Minimum user-interjection issues to trigger (default: 1)
  CURATE_MIN_FAILED        Minimum failed/rework issues to trigger (default: 1)
  CURATE_MIN_FRICTION      Minimum friction-labeled issues to trigger (default: 1)
  CURATE_MAX_DURATION_SEC  Duration threshold in seconds for a friction issue, e.g.
                           "60" or "1m" or "90s" (default: 60, i.e. 1 minute)

Exits 0 for curation, 1 for a clean epic, 2 if the tracker could not be checked.
"""
import argparse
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
        if "curated" in labels:
            continue
        iid = item["short_id"]
        title = str(item.get("title") or "")
        combined_text = item.get("body", "")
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


def load_epic_and_children(epic_id, project=None):
    cmd = ["kata", *(["--project", project] if project else []),
           "list", "--status", "all", "--limit", "0", "--json"]
    data = json.loads(subprocess.check_output(cmd, text=True, timeout=30))
    if not data["complete"]:
        raise ValueError("incomplete Kata issue list")
    children = {}
    root = None
    for issue in data["issues"]:
        if epic_id in (issue["short_id"], issue["uid"], issue.get("qualified_id")):
            root = issue
        if issue.get("parent"):
            children.setdefault(issue["parent"]["uid"], []).append(issue)
    if not root:
        raise ValueError(f"Kata issue {epic_id} not found in project")
    # Include delegated subtrees, but not unrelated friction in other epics.
    pending, seen = [root], set()
    while pending:
        item = pending.pop()
        if item["uid"] not in seen:
            seen.add(item["uid"])
            pending.extend(children.get(item["uid"], []))
            yield item


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("epic_id")
    parser.add_argument("--project")
    args = parser.parse_args(argv)
    try:
        should, summary = evaluate(load_epic_and_children(args.epic_id, args.project))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError) as error:
        print(f"Cannot check Kata friction: {error}", file=sys.stderr)
        return 2
    if should:
        print(f"CURATE_TRIGGERED: {summary}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
