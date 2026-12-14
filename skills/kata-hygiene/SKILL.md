---
name: kata-hygiene
description: >-
  Backlog-curator procedure for reviewing Kata friction after an epic. Audit
  shared blocker memories, duplicates and abandoned work, then report lessons.
---

# Kata hygiene

Use `kata-work-tracking` for claim and completion. Never edit source, switch
branches, delete issues or purge history.

1. Run `kata list --status all --limit 0 --no-label curated --json`. Inspect
   the assigned epic and children for `user-interjection`, `agent-failed`,
   `escalation`, `rework`, `friction` and `Fix:` titles. Read `kata show <ref>
   --agent` and linked reports. Prioritize human interventions. Record the cause,
   recovery and any recommended template or skill change with an exact path.
   Mark each analyzed issue with `kata label add <ref> curated`.
2. Compare `kata list --status open --label blocker-memory --json` against the
   live repo. Consolidate duplicate workarounds. Keep fewer than ten one-line
   rules for real resolved tooling blockers, not architecture notes. For obsolete
   rules use `kata close <ref> --wontfix --message "<why obsolete and what replaces it, at least 60 characters>"`.
3. Verify open tasks against git history and `scion list --non-interactive`.
   Close verified fixes with `--done --commit <sha>` and a substantive message.
   Use `--duplicate-of <canonical-ref>` with a message of at least 20 characters
   for confirmed duplicates. Only release a confirmed orphan with
   `kata unassign <ref> --expect-owner <worker> --comment "<why orphaned>"`.
4. Write `/scion-volumes/scratchpad/projects/<slug>/${KATA_ISSUE_ID:-curator}-report.md`.
   Record findings, changes and recommendations on the curator issue. Verify
   the file and close with `--done --reviewed <report-path>` and a substantive
   summary before sending the dispatcher handoff.
