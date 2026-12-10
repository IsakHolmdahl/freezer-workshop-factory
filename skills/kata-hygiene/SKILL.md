---
name: kata-hygiene
description: >-
  How `backlog-curator` analyzes `friction`, `agent-failed`, `rework`, and
  `user-interjection` Kata issues, maintains shared `blocker-memory` issues,
  closes obsolete/duplicate issues, resets orphaned owners, and writes a
  concise retrospective on `/scion-volumes/scratchpad/`.
---

# Kata Hygiene & Retrospective Curation

Never edit repository source files or switch branches. Never run `kata delete` or `kata purge`.

## 1. Analyze Friction & Failed Attempts

1. Query uncurated user-interjection, friction, and failure issues:
   ```bash
   kata list --label user-interjection --no-label curated --status all --json
   kata list --label friction --no-label curated --status all --json
   kata list --label agent-failed --no-label curated --status all --json
   kata list --label rework --no-label curated --status all --json
   ```
2. For each uncurated issue, read `kata show <ref> --json` (and any scratchpad report referenced in its comments or close message; treat `user-interjection` as highest priority):
   - **Real tooling/build/env blocker:** Save or update a 1-line `blocker-memory` issue in Kata so future agents across laptops do not repeat the same broken attempt:
     ```bash
     # If blocker:<topic> already exists, update it with `kata edit <ref> --body "..."`; else:
     kata create "blocker:<blocker-topic>" --label blocker-memory \
       --body "<1-line: do X instead of Y>" --agent
     ```
   - **Role template or skill gap:** Record a 1-line recommendation naming the exact `templates/<role>/agents.md` or `skills/<skill>/SKILL.md` file to adjust.
   - Mark the issue curated so it is not re-analyzed next time:
     ```bash
     kata label add <ref> curated --agent
     ```

## 2. Audit Blocker Memories & Open Backlog

1. Run `kata list --label blocker-memory --status open --json` and check each entry against the live repo (`pom.xml`, `package.json`, `pyproject.toml`, `docs/`, `.docs/`, scripts). Close (`kata close <ref> --wontfix --message "Obsolete: <reason>" --agent`) any obsolete entry or anything that is general codebase trivia/architecture rather than a real tooling/build blocker. Keep total open `blocker-memory` issues under 10 single-line blocker rules.
2. Check `kata list --status open --json` (excluding `blocker-memory`):
   - Close issues already fixed in `git log -n 50 --oneline` (`kata close <ref> --done --commit <sha> --message "Resolved in <sha>" --agent`).
   - Close duplicates (`kata close <dup-ref> --duplicate-of <canonical-ref> --message "Duplicate of <canonical-ref>" --agent`).
   - Release orphaned owned issues whose `owner` worker container is absent from `scion list --non-interactive` (`kata unassign <ref> --comment "Released orphaned owner" --agent`).

## 3. Report & Close

1. Write your retrospective report to `/scion-volumes/scratchpad/projects/<slug>/${KATA_ISSUE_ID:-curator}-report.md` with:
   - **What went wrong & why** (grouped by pattern).
   - **Auto-applied blocker memories (`blocker-memory`)** created, updated, or closed.
   - **Recommended template/skill fixes** for the human operator.
2. Close your curator issue:
   ```bash
   kata close "${KATA_ISSUE_ID:-<ref>}" --done \
     --message "Curated friction issues; report at /scion-volumes/scratchpad/projects/<slug>/${KATA_ISSUE_ID:-curator}-report.md" --agent
   ```
3. Message your dispatcher (`agent:<dispatcher>`) with `--body-file` pointing to the report, verify exit status (retry once on failure), and run `sciontool status task_completed`.
