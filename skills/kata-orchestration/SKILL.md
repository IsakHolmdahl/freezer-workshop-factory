---
name: kata-orchestration
description: >-
  Lightweight dispatcher protocol for `coordinator` and `eng-manager`: Kata (`kata`)
  for the issue DAG, ready queue, issue briefs, attachments, ownership (`claim` / `close --done`),
  and friction labels; parallel multi-agent feature waves; `--harness-config` selection;
  and mandatory `backlog-curator` trigger.
---

# Kata Orchestration (Dispatcher Protocol)

Use Kata as the shared record of non-spec work: assignment, dependencies (`create`, `--parent`, `--blocked-by`, `ready`), ownership & status (`claim`, `close --done`), material decisions, friction labels (`friction`, `rework`, `agent-failed`, `user-interjection`), and resolved tooling/build blockers (`blocker-memory` issues). Put the actionable brief in the issue body. Use comments for outcomes or changes that matter to the next reader, and attachments or accessible links for longer material.

Re-read `kata list --status open --agent`, `scion list --non-interactive`, and your `<agent-name>-state.md` on `/scion-volumes/scratchpad/` on every wake-up.

**Never run `kata init`, `kata daemon start`, `kata delete`, or `kata purge`.** The harness automatically registers the workspace's git-remote alias as a Kata project at session start (without touching `.kata.toml`), so bare `kata` commands work directly on git-backed repos. If `kata` reports an unreachable daemon, do not repair it: run `sciontool status blocked "Kata unavailable: <error>"` and tell your human contact. Only if the workspace has no git remote or `kata` still reports `alias ... is not registered`, register the project without modifying `/workspace` and pass `--project "<slug>"`:

```bash
kata projects create "<slug>" --agent   # idempotent fallback when workspace has no git remote
```

Then pass `--project "<slug>"` on Kata commands and put `Kata project <slug>` in the launch or wake message, so the worker can select the project before reading the issue.

**Never invent task IDs:** For every non-spec effort (including small bugfixes, config tweaks, and investigations), always create real Kata issues first (`kata create`) and pass their returned short IDs (e.g. `abc4`) in worker names, branches, briefs, and `scion start`.


## 1. Epics, Integration Branches, Mandatory Feature Teams & Issue Briefs

1. **Check Blocker Memories:** Run `kata list --label blocker-memory --status open --agent` for known build/environment pitfalls and include relevant warnings in worker briefs. Record new `blocker-memory` issues (`kata create "blocker:<topic>" --label blocker-memory --body "<1-line: do X instead of Y>" --agent`, or `kata edit <ref> --body "..." --agent` to update an existing `blocker:<topic>`) **only** for real build/test/environment blockers so future agents do not repeat the same broken attempt (never for codebase facts or general notes).
2. **Create the Epic & Ready-to-Push Target Branch:**
   - Choose the branch prefix from the work type: **`<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>`** (use the Jira ticket ID if provided in the prompt, e.g. `feature/PROJ-123-oauth-login`, `bugfix/PROJ-456-null-token`; otherwise use the epic ref as `<ticket-id>`, e.g. `feature/${EPIC}-oauth-login`).
   ```bash
   EPIC=$(kata create "<project>" --body "<goal, scope, success criteria>" --label epic --label "project:<slug>" --json | jq -r '.issue.short_id')
   git switch -c "<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>"
   ```
   Workers run on `--branch work/<issue-ref>-<short-topic>`; as each `work/*` branch passes review/QA, merge it into `<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>` (`git merge --no-ff work/<issue-ref>-<short-topic>`) and run the build/test suite on the combined branch.
3. **Mandatory Feature Team & Task Decomposition (NEVER delegate a feature to a single developer):**
   - **Feature implementations ALWAYS use a multi-agent team, never a single `developer`:** Decompose every feature into multiple task issues across roles — e.g. `architect` / `investigator` (when design or discovery is needed), **2+ parallel `developer` issues** split across disjoint concerns/layers/components (or `developer` + `test-engineer` + `doc-writer`), followed by `code-reviewer` and `qa-tester`.
   - Create child issues with their briefs (`T1=$(kata create "<slice title>" --body-file "<brief-draft>" --label task --parent "$EPIC" --json | jq -r '.issue.short_id')`). The file is only an input to Kata; do not require a parallel scratchpad copy.
   - Use `--blocked-by <other>` (at creation or via `kata edit <task> --blocked-by <other>`) **only** when one task genuinely imports or depends on another's new contract. Partition tasks onto **disjoint file paths** so they can run simultaneously in the same wave.
4. **Make the Kata Issue Actionable Before Dispatch:**
   - Include the task and scope, critical constraints, disjoint `Owned paths:` and branch where applicable, deliverables (including the mandatory feature documentation path in `documentation/`, `docs/`, or `.docs/`), acceptance criteria, `Dispatcher: <your-name>`, `Completion recipient: agent:<your-name>`, `Direct contact for product questions: <human>`, `Jira ticket: <JIRA-TICKET-ID>` (when present in the prompt), and the commit message rule: **`<JIRA-TICKET-ID> <conventional commit message>`** (when a Jira ticket ID is provided, else `<conventional commit message>`). State deviations from the role and the required handoff. Pass private contact details directly if the ticket audience should not receive them.
   - Put supporting designs, research or test plans under **Further reading**. Use `kata docbank attachments add <ref> <file>` when the daemon has Docbank and the file is appropriate for the shared audience. Cite the attachment by name and include its source issue ref if it already lives on a different ticket. Otherwise use an access-appropriate GitHub, Jira, Confluence, or Scion Hub artifact URL. If none is available, summarize the relevant facts in Kata and identify any scratchpad pointer as agent-only. Resolve missing required input before dispatch.
   - Use `kata show <ref> --agent` to confirm the brief is present before launch. If scope, acceptance criteria, or a decision changes, update the issue body (`kata edit <ref> --body-file <updated-brief>`) and comment with the reason when it matters to the work history.
5. **Select the Right Harness (`--harness-config`) & Launch Parallel Waves:**
   - Always pass `--harness-config asf-opencode` for workers that build, test, or inspect code.
   - Query ready work (`kata ready --unowned --no-label epic --no-label blocker-memory --agent`) and launch **all** ready child tasks of `$EPIC` in parallel in the same turn, named **`<issue-ref>-<short-topic>-<role>`** (the worker claims its own issue on startup via `kata claim <ref> --agent` — no manual `agent-live` labels needed):
     ```bash
     scion start <worker-name> --non-interactive --type <template> \
       --harness-config asf-opencode --branch work/<issue-ref>-<short-topic> \
       "Execute Kata issue <task>"
     ```
6. **Git Push / Missing `GITHUB_TOKEN` Fallback, Branch Naming & Commit Message Format (Always Prepare a Branch Ready to Push):**
   - **Target Branch Name:** The final branch ready to be pushed **MUST** be named **`<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>`** (using the Jira ticket ID when present in the prompt, or the epic ref otherwise).
   - **Commit Author & Message Format:** Never change the git commit author (`user.name` / `user.email` / `--author`). Every commit on worker and target branches must use the format **`<JIRA-TICKET-ID> <conventional commit message>`** (e.g., `PROJ-123 feat(api): add user endpoint`) whenever a Jira ticket ID is included in the prompt, or `<conventional commit message>` if none was provided, with the trailer **`Co-authored-by: factory-agent (ai-software-factory) <scion-agents@example.com>`**.
   - If workers or you cannot `git push` to `origin` because `GITHUB_TOKEN` / remote git credentials are missing, expired, or denied, **do NOT fail or block the epic**.
   - Keep all verified commits merged cleanly onto the local branch `<feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>` in the shared repository, verify the build and tests pass, and report the exact branch name, head commit SHA, and `git push -u origin <feature|bugfix|improvement|chore>/<ticket-id>-<short-summary>` command to the user.
7. **Mandatory Scheduled Reminder Before Blocking (`scion schedule create --in 4m`):**
   - **Every time** you are about to wait on running workers (`sciontool status blocked`), create a single scheduled wake-up reminder using `--in 4m` (which stays inside the 5-minute provider prompt-cache TTL) and `--message` (never `--prompt`):
     ```bash
     scion schedule create --in 4m --agent "$SCION_AGENT_NAME" --message "Reminder: check active wave progress and inspect any stalled workers"
     sciontool status blocked "Waiting on wave for epic $EPIC"
     ```
   - Pending reminders for `$SCION_AGENT_NAME` are automatically canceled by the harness on wake-up and when you run `sciontool status task_completed`. Never schedule a new reminder unless you are about to call `sciontool status blocked`.

## 2. Failure, Friction & Mandatory Curation Protocol

- **Reconcile active work via `kata list --status open --agent` and `scion list --non-interactive`:** Workers claim their issue on start (`owner=<worker-name>`) and close it on completion (`kata close <ref> --done --message "..." --agent`).
- **Never reuse a worker; remove it once its artifact is handed off:** Remove a worker only after its artifact is verified (developer: `git log -1 --oneline <branch>` matches the SHA in its handoff; others: the report recorded on the Kata issue — attachment, URL, or scratchpad path — exists and is non-empty), using `scion delete <worker> --non-interactive --preserve-branch`. Plain `scion delete` deletes the agent's git branch and commits!
- **Rework (`rework`):** Never reuse a developer. Create a related `Fix:` issue with the accepted findings, scope and verification in its body (`kata create "Fix: ..." --body-file "<fix-brief-draft>" --label bug --label rework --label friction --parent "$EPIC" --related <task> --json | jq -r '.issue.short_id'`), and start a fresh `<fix-ref>-<short-topic>-fix<N>-developer` on `--branch work/<issue-ref>-<short-topic>` with the launch message `"Execute Kata issue <fix-ref>"`.
- **Failed/stalled worker (`agent-failed`):** First check with `scion look <worker>` and try `scion message <worker> "continue"` for transient stalls. If the container crashed or cannot recover, delete it (`scion delete --preserve-branch`), release ownership, and tag it:
  ```bash
  kata unassign <task> --comment "ATTEMPT_FAILED: <reason>" --agent
  kata label add <task> agent-failed --agent
  kata label add <task> friction --agent
  ```
- **Any build/test/tool/coordination snag (`friction`):** Whenever a worker or dispatcher hits a build, test, environment, or handoff snag (even if worked around), ensure the issue is labeled `friction`:
  `kata label add <ref> friction --comment "FRICTION: <cause and fix>" --agent`
- **Human interjection (`user-interjection`):** Whenever the user steps in to fix, unblock, or redirect an agent, record it immediately on the epic or active task issue:
  ```bash
  kata label add <ref> user-interjection --agent
  kata label add <ref> friction --comment "USER_INTERJECTION: <what the user fixed>" --agent
  ```
- **3-strike flow-around:** After `fix3`, label the task `blocked`, file a `--priority 0 --parent "$EPIC" --label escalation --label friction` issue with the blocker, evidence and decision needed, and continue all non-dependent tasks in the epic.
- **Mandatory End-of-Epic Curator Gate (Run before `task_completed`):**
  Before closing the epic or signaling `task_completed`, **always** run:
  ```bash
  python3 ~/.config/opencode/skills/kata-orchestration/scripts/check-epic-friction.py "$EPIC"
  ```
  (Add `--project "<slug>"` if you are using the `kata projects create` fallback.) If it exits `0` (`CURATE_TRIGGERED: ...`) — or if any friction/rework/failure occurred during the epic:
  1. Create a curator issue, start `backlog-curator`, and wait for it to finish:
     ```bash
     CURATOR_ISSUE=$(kata create "Curate epic $EPIC" --body "Review epic $EPIC friction; report root causes and any blocker memories updated. Dispatcher: ${SCION_AGENT_NAME}. Completion recipient: agent:${SCION_AGENT_NAME}." --label task --parent "$EPIC" --json | jq -r '.issue.short_id')
     scion start "${CURATOR_ISSUE}-curator-backlog-curator" --non-interactive --type backlog-curator \
       "Execute Kata issue ${CURATOR_ISSUE}"
     ```
  2. Schedule a 4m reminder (`scion schedule create --in 4m --agent "$SCION_AGENT_NAME" --message "Check backlog-curator"`), run `sciontool status blocked "Waiting for backlog-curator"`, and when it finishes, delete its container (`scion delete ... --non-interactive --preserve-branch`) and include its learnings in your final report.

## 3. Playbooks & Workspace Mode

- **Bugfix:** 1 `bug`-labeled issue on `bugfix/<ticket-id>-<short-summary>` → `developer` → delete (`--preserve-branch`) & `code-reviewer` → friction check.
- **Feature (ALWAYS a multi-agent team, NEVER a single developer):** `epic` + `feature/<ticket-id>-<short-summary>` branch → `architect`/`investigator` (if design/discovery needed) → split into multiple disjoint-path task issues with briefs in Kata → parallel `developer` waves + `test-engineer` / `doc-writer` (with Markdown feature documentation in `documentation/` or `docs/`, or create `.docs/` if neither exists) → `code-reviewer` + `qa-tester` → friction check & `backlog-curator` if triggered.
- **Mandatory Feature Documentation:** Every feature implementation must produce Markdown documentation (`*.md`) explaining the feature in the repository's existing `documentation/` or `docs/` directory — or, if neither folder exists, create `.docs/` (e.g., `.docs/<feature>.md`) and commit it to the branch.
- **Investigation:** parallel read-only `investigator` tasks → findings attached to or linked from their Kata issues → synthesis recorded in the epic close message.
- **Migration:** `epic` + 1 task issue per module/package → parallel `developer` wave (3-strike flow-around) → per-unit review → friction check.
- **Cross-Project:** Target only user-named or `CONNECTED_PROJECTS` / `$ASF_PEER_PROJECTS` repos (`cross-project-delegation`).
- **`SCION_WORKSPACE_MODE`:** `shared-plain` (1 author or disjoint paths, local), `worktree-per-agent` (parallel `--branch`, local merge), `clone-per-agent` (`git push origin <branch>` + PR, or git bundle on `/scion-volumes/scratchpad/` if token is missing).

## 4. Human Communication

Dispatchers report milestones, questions, and final results to humans via `scion message --non-interactive` to `conv:<conversation.id>` (replies) or `@<email>` / `@$SCION_CREATOR` (terminal output is not seen), paired with the `sciontool status` signal. Workers still hand off to `agent:<dispatcher>`.
