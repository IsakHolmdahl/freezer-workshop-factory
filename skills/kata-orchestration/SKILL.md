---
name: kata-orchestration
description: >-
  Dispatcher protocol for coordinators and engineering managers. Use when
  creating an epic, writing issue briefs, dispatching parallel waves, handling
  fixes or deciding whether to run backlog-curator before closing an epic.
---

# Kata orchestration

Use the shared Kata server. The harness registers and selects the Scion project
without changing the checkout. Never run `kata init`, start a private daemon,
delete issues or purge history. If the named project is missing, run
`kata projects create "$SCION_PROJECT" --agent` once. If unavailable, message
the dispatcher or human contact and signal `sciontool status blocked`.

## Plan and dispatch

1. On startup and every wake, reconcile `kata list --status all --limit 0 --json`,
   `scion list --non-interactive`, and the scratchpad state file described in
   `agent-state-continuity`. Check open `blocker-memory` issues for build workarounds.
2. Create real issues before starting agents. Use returned short IDs, never
   invented IDs. For a delegated subtree, use the assigned parent instead of
   duplicating the epic. Keep the integration branch on
   `<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>` (Jira key
   if supplied, else the epic ref). Follow `software-engineering-process` for
   sizing, role selection, review and the two-round fix limit.

   ```bash
   EPIC=$(kata create "<goal>" --label epic --body "<scope and acceptance criteria>" --json | jq -er '.issue.short_id')
   TASK=$(kata create "<slice>" --label task --parent "$EPIC" --body-file <brief-draft> --json | jq -er '.issue.short_id')
   kata show "$TASK" --agent
   ```

3. **The issue body is the brief.** Include scope, constraints, disjoint owned
   paths, branch, inputs, deliverables, acceptance checks, Jira key if supplied,
   `Dispatcher: <name>` and `Completion recipient: agent:<name>`. Send any
   private question contact directly. Cite designs/reports under **Further
   reading** using a suitable attachment, accessible URL or shared scratchpad
   path (agent-only). Confirm the referenced inputs exist; the worker checks
   implementation details and its build environment. A pending later task is
   not a reason to delay a ready sibling.
   Use `kata edit "$TASK" --body-file <updated-brief>` to finalize paths after
   getting the ID and to record changed scope. Comment on material decisions.
4. Always use a team for a feature. Split independent paths across developers
   and specialists; give one doc-writer the committed Markdown feature docs.
   Add `kata edit <task> --blocked-by <other>` only for real dependencies.
   `--parent` groups work; it does not gate readiness. Use `--related` for
   discoveries and non-blocking follow-ups.
5. Run `kata ready --unowned --no-label epic --no-label blocker-memory --no-label blocked --json`.
   Select **only** children of the current parent (`.parent.short_id`), then
   launch all ready tasks on disjoint paths in the same turn. Use
   `<issue-ref>-<short-topic>-<role>` (e.g. `abc4-login-form-developer`),
   the assigned branch and the installed `asf-opencode` tool variant.

   ```bash
   scion start "${TASK}-login-form-developer" --non-interactive --type developer \
     --harness-config asf-opencode --branch "work/${TASK}-login-form" "Execute Kata issue ${TASK}"
   ```

6. When waiting for workers, schedule one reminder, signal blocked and end the
   turn. Never sleep or poll. The harness cancels pending reminders on wake.

   ```bash
   scion schedule create --in 4m --agent "$SCION_AGENT_NAME" --message "Check wave progress and stalled workers"
   sciontool status blocked "Waiting for workers on $EPIC"
   ```

## Verify and recover

- Verify the actual commit and checks or durable report before accepting a
  handoff. Merge only approved work. Have QA run combined checks on the
  integrated revision and verify the recorded results against its SHA. Respect
  `artifact-durability` for the workspace mode, push fallback and bundles.
  Remove verified workers with `scion delete <worker> --non-interactive --preserve-branch`.
  Retain the original developer until the first review decision.
- Create a child `Fix:` issue with `--label bug --label rework --label friction
  --related <original-ref>` and a brief covering only Critical/Required findings.
  Send its new ref to the original developer for round 1 (message or resume),
  a fresh developer on the same branch for round 2, and a fresh reviewer for
  each re-review. After `fix2`, label unresolved work `blocked` and `escalation`,
  message the dispatcher or human for a decision and continue independent work.
  File Follow-up findings together as a related `follow-up` issue outside the
  required child set; they never block merge.
- For any snag, `kata label add <ref> friction --comment "FRICTION: <cause and workaround>"`.
  For a human intervention also add `user-interjection` with a comment saying
  what changed. For stalled agents inspect with `scion look` and try `continue`
  first. After an unrecoverable failure preserve the branch, release ownership
  with `kata unassign <ref> --comment "ATTEMPT_FAILED: <reason>"` and add both
  `agent-failed` and `friction` labels before dispatching a replacement.

## Before closing the epic

1. Confirm required children closed, artifacts verified and no workers pending.
   Run `python3 scripts/check-epic-friction.py "$EPIC"` from this skill's directory.
   Exit 1 means clean. Exit 2 means the check failed: resolve or report it.
2. On exit 0 (`CURATE_TRIGGERED`) or known friction, create a `task` child with
   the retrospective brief, start `backlog-curator`, and wait as above. Verify
   its report and include the lessons in the final handoff.
3. Close the epic with a substantive result (at least 40 characters) and actual
   evidence: `kata close "$EPIC" --done --message "<outcome, verification, branch and limits>" --commit <sha>`
   or use `--reviewed <path>` for a verified report. Check success before
   messaging the human or dispatcher. A failed close or delivery is a blocker,
   never `task_completed`.
