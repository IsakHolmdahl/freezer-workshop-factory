---
name: kata-work-tracking
description: >-
  Worker protocol for Kata (`kata`) and the scratchpad: inspect and claim your
  issue brief, read and attach evidence, record decisions or blockers,
  close with a useful result, and hand off.
---

# Kata Work Tracking (Lightweight Worker Protocol)

Use Kata as the shared record of the assignment, material changes and results. The issue body is the brief. Follow its **Further reading** references for supporting files. Keep permanent feature docs in the repository.

Use the project's configured Kata daemon (`KATA_SERVER` / `KATA_AUTH_TOKEN`, or workspace `.kata.toml`). The harness registers the workspace's git-remote alias. Use the explicit issue ref in the current assignment, including when woken for a related fix; fall back to `KATA_ISSUE_ID` only if that assignment supplies no ref. Pass `--project <slug>` on commands when the assignment explicitly supplies a Kata project.

**Never run `kata init`, `kata daemon start`, `kata delete`, or `kata purge`.** If Kata is unreachable or the project is unregistered even with any supplied `--project`, run `sciontool status blocked "Kata unavailable: <error>"` and tell your dispatcher/human contact.

## 1. Startup (Execute Immediately)

Read the issue and confirm it is your assigned task before claiming it:

```bash
kata show "$ISSUE" --agent     # title, brief, labels, links, owner
kata claim "$ISSUE" --agent    # atomically assigns owner to you
```

Claim only your own task issue. If the ref is missing, identifies the workstream epic rather than your task, or is owned by another agent, ask your dispatcher and signal `blocked`. For an older assignment with an explicit scratchpad brief, read it if the issue body lacks the assignment. For a new issue with missing required details or inaccessible required reading, ask the dispatcher and signal `blocked`; do not reconstruct scope from guesses.

For a named attachment, find its ID with `kata docbank attachments ls <source-issue>` and download it with `kata docbank attachments get <source-issue> <attachment-id> -o <local-file>`. Use your current issue unless the brief names another source issue.

## 2. How to Find Project Information

- **Build/test/environment rules:** Run `kata list --label blocker-memory --status open --agent` and check the repository's `AGENTS.md` / `CLAUDE.md`.
- **Feature & architecture context:** Read the linked design/research material in the issue and the committed documentation in the repository's `documentation/`, `docs/`, or `.docs/` folders.
- **Do not mine old closed issues for general codebase knowledge:** Only use `kata show <ref>` or `kata search "<topic>" --status closed` when your brief specifically asks you to inspect a prior task or regression.

## 3. Work, Blocker Memories, Friction & Handoff

- **Stay in scope:** Edit only the files and branch named in your brief. Record material findings, decisions, or changed verification in a concise `kata comment "$ISSUE" --body "<what changed, why it matters, evidence>" --agent`. Use the resolved issue ref in all commands below, including after a fix wake-up.
- **Record ONLY resolved tooling/build blockers (`blocker-memory`):** Create or update a `blocker-memory` issue **only** when you resolved a real build, test, or environment blocker so future agents across laptops do not repeat the failure:
  ```bash
  # Check if a memory for <blocker-topic> already exists first; edit it if found, else create:
  kata create "blocker:<blocker-topic>" --label blocker-memory \
    --body "<1-line: do X instead of Y because Z>" --agent
  ```
  Never put codebase facts, architecture notes, or general conventions in `blocker-memory` issues (those belong in `/scion-volumes/scratchpad/` or repo `docs/`). Reuse an existing `blocker:<topic>` issue with `kata edit <ref> --body "..."` instead of creating duplicates.
- **Out-of-scope discoveries (no side-questing):** If you spot an unrelated bug or needed follow-up outside your owned files, do not fix it yourself — file it in 1 command and keep moving:
  ```bash
  kata create "<title>" --related "$ISSUE" --label discovered \
    --body "<1-line why and file:line>" --agent
  ```
- **Blocked:**
  ```bash
  kata label add "$ISSUE" blocked --agent
  kata label add "$ISSUE" friction --comment "FRICTION: <reason>" --agent
  ```
  Message `agent:<dispatcher>`, then run `sciontool status blocked "<reason>"` and end the turn. (If waiting on an external non-agent process, first schedule a wake-up reminder: `scion schedule create --in 4m --agent "$SCION_AGENT_NAME" --message "Reminder: check external process"`.)
- **Human interjection:** If a human user steps in directly to fix, unblock, or correct your work, immediately tag your issue:
  ```bash
  kata label add "$ISSUE" user-interjection --agent
  kata label add "$ISSUE" friction --comment "USER_INTERJECTION: <what the user fixed>" --agent
  ```
- **Close & Handoff (3 Steps):**
  1. **Save your deliverable:**
     - Code roles: commit to your `work/<issue-ref>-*` branch (`git status` clean) including Markdown feature docs in `documentation/`, `docs/`, or `.docs/`. Never change the git commit author (`user.name` / `user.email` / `--author`). Format every commit message as **`<JIRA-TICKET-ID> <conventional commit message>`** (when a Jira ticket ID is in the prompt/brief, or `<conventional commit message>` otherwise) with the trailer **`Co-authored-by: factory-agent (ai-software-factory) <scion-agents@example.com>`**.
     - Report/design roles: write your Markdown report to `/scion-volumes/scratchpad/projects/<slug>/<issue-ref>-<role>.md`.
   2. **Record in Kata:** Attach shareable reports with `kata docbank attachments add "$ISSUE" <report-file>` when configured, or record an access-appropriate durable URL. Verify the attachment is listed; if an upload response is lost, check before retrying. If neither attachment nor URL is available, retain the report on the shared scratchpad, label its path agent-only, and put the key findings/verdict in the ticket itself. Include the actual outcome, verification performed and any limits, and the attachment name, URL or branch/SHA in the close message. Confirm Kata recorded the close or verdict before signaling completion.
     - **Clean run:**
       ```bash
        kata close "$ISSUE" --done \
          --message "DONE: <outcome; checks and results; branch@SHA or report reference>" --agent
       ```
     - **If any build/test/tool snag delayed you:**
       ```bash
        kata label add "$ISSUE" friction --agent
        kata close "$ISSUE" --done \
          --message "DONE: <outcome; checks and results; evidence>. FRICTION: <cause and workaround>" --agent
       ```
      - For reviewers/QA leaving the reviewed issue open, record the verdict, exact reviewed revision, checks and evidence in a comment. Close your own review issue if separate. Keep prior assessments out of the input to a fresh blind review.
      - Add `--commit <head-sha>` for code or `--evidence attachment:<id>` when citing an uploaded file.
  3. **Message dispatcher & complete:**
      Send the issue ref, concise outcome and evidence to `agent:<dispatcher>` with `--body-file`. Verify the exit status (retry once on failure) before signaling `task_completed "$ISSUE"`.
