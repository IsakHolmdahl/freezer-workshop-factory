---
name: kata-work-tracking
description: >-
  Worker protocol for Kata assignments. Use on dispatch or wake-up to read and
  claim the correct issue, record blockers, verify evidence and hand off results.
---

# Kata work tracking

Use the configured shared daemon. Never run `kata init`, start a daemon, delete
issues or purge history. The harness selects the Scion project and sets
`KATA_AUTHOR` to the agent name. Use `--project <slug>` when explicitly assigned.

## Read before claiming

Use the **current assignment's ref**; only fall back to `$KATA_ISSUE_ID` when
none was supplied. On a fix wake-up the original agent name still refers to the
previous task. In each shell command, set `KATA_ISSUE_ID` to the new ref or
substitute it literally, including in paths and status messages.

```bash
kata show "$KATA_ISSUE_ID" --agent
kata claim "$KATA_ISSUE_ID" --agent
```

The body is the brief. Check scope, owned paths, branch, acceptance criteria,
dispatcher, completion recipient and any **Further reading** before claiming.
Only claim the assigned task, never its parent. For attachments use
`kata docbank attachments ls <source-ref>` and
`kata docbank attachments get <source-ref> <id> -o <file>` when configured.
If unavailable, missing required input, or owned by another worker, message
the dispatcher, run `sciontool status blocked "<reason>"` and end the turn.

## Work and blockers

- Read repository instructions and relevant open blocker memories
  (`kata list --label blocker-memory --status open --json`). Record **only**
  resolved build, test or tooling blockers: edit an existing matching issue or
  `kata create "blocker:<topic>" --label blocker-memory --body "<do X instead of Y because Z>"`.
- Record material decisions, changed verification or findings via
  `kata comment "$KATA_ISSUE_ID" --body "<change, reason, evidence>"`.
  File unrelated discoveries with `kata create "<title>" --label discovered
  --related "$KATA_ISSUE_ID" --body "<why and file:line>"` rather than expanding scope.
- On friction, `kata label add "$KATA_ISSUE_ID" friction --comment "FRICTION: <reason or workaround>"`.
  Add `user-interjection` when a human intervenes, or `blocked` when unable to
  proceed. Notify the dispatcher immediately and signal blocked if waiting.
  Remove the `blocked` label with `kata label rm` when resolved.

## Handoff

1. Verify the commit or report per `artifact-durability`. Keep permanent feature
   documentation in git. For reports, add the verdict, checked revision, checks
   and limitations to the issue. Use `kata docbank attachments add <ref> <file>`
   if configured and appropriate; verify the listing. Otherwise link an accessible
   URL or mark the shared scratchpad path agent-only and summarize the result in Kata.
2. Close **your own issue** with a specific message of at least 40 characters
   and real evidence. Use `--commit <sha>`, `--test "<command>"`,
   `--reviewed <path>` or `--evidence attachment:<id>` as applicable.
   For a separate review/QA task, close it even for a negative verdict; never
   close the implementation on someone else's behalf.

   ```bash
   kata close "$KATA_ISSUE_ID" --done --message "<outcome, checks, limits, branch or report reference>" --commit "$(git rev-parse HEAD)" --agent
   ```

3. Check the close succeeded, then `scion message --non-interactive agent:<dispatcher> --body-file <summary-path>`
   with the ref, result and evidence. Check exit status and retry once on failure.
   If close or delivery fails, preserve the report and signal `blocked`. Only
   after delivery run `sciontool status task_completed "$KATA_ISSUE_ID"` and stop.
