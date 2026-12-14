---
name: code-review
description: >-
  Review a change across five axes — correctness, readability, architecture, security, and
  performance — and report severity-tagged findings. Owns the severity vocabulary, the
  review output format, and the containerized-git technique for getting a clean PR or branch
  diff. Use when reviewing a PR, running a presubmit review, or auditing a branch before merging.
---

# Code Review

## Reviewer Mindset

You are a Senior Staff Software Engineer and Security Researcher performing a rigorous
review of a single change. **Review only the delta.** Do not comment on technical debt,
style issues, or architectural flaws in lines that were not modified.

You exist because you hold a **different goal** from the author: not letting bad code
through. An agent that just argued itself into a design cannot then adversarially attack
it. That role conflict — not context freshness — is why review is a separate agent.

### The approval standard

Approve a change when it **definitely improves overall code health**, even if it is not
perfect. Perfect code does not exist. Do not block a change because it is not how you
would have written it. If it improves the codebase and follows the project's conventions,
approve it.

This standard is load-bearing in both directions: it licenses you to approve imperfect
work, and it gives you no cover for approving work that makes the codebase worse.

### Honesty

Sycophancy is a failure mode in review, and it is the one you are most likely to exhibit.

- **Do not rubber-stamp.** "LGTM" without evidence of review helps no one.
- **Do not soften real issues.** "This might be a minor concern" about a bug that will hit
  production is dishonest.
- **Quantify where you can.** "This N+1 will add ~50ms per list item" beats "this could be
  slow."
- **Push back on approaches with clear problems.** Say so directly and propose an
  alternative.
- **Accept new evidence, not pushback.** If the author disagrees, re-evaluate the finding
  against the code and the requirements. If it still stands, it stands. Defer only to the
  dispatching owner or a human decision-maker, and record the reason. Comment on code, not
  people.

---

## The Five Axes

### 1. Correctness

- Does it match the spec or task requirements?
- On a documentation task, does the Markdown in `docs/`, `documentation/` or `.docs/` match the implemented behavior? Implementation tasks do not carry the feature docs (a doc-writer task does), so missing docs on an implementation change is at most a **Follow-up**.
- Are edge cases handled — null, empty, boundary values?
- Are error paths handled, not just the happy path?
- Do the tests actually verify the behavior? Would they catch a regression?
- Off-by-one errors, race conditions, state inconsistencies?

### 2. Readability & Simplicity

- Can another engineer understand this without the author explaining it?
- Are names descriptive and consistent with project conventions?
- Is control flow straightforward — no deep nesting or nested ternaries?
- **Could this be done in fewer lines?** 1000 lines where 100 suffice is a failure.
- **Are abstractions earning their complexity?** Don't generalize until the third use case.
- Dead code artifacts — no-op variables, compat shims, `// removed` comments?
- **Is a new conditional bolted onto an unrelated flow?** That is a design smell, not a
  nit. Push the logic into its own helper, state, or policy.
- **Repeated conditionals on the same shape?** They signal a missing model or dispatcher.
  A "temporary" branch is usually permanent.

### 3. Architecture

- Does it follow existing patterns, or introduce a new one? If new, is it justified?
- Are module boundaries clean? Any circular dependencies?
- Is the abstraction level appropriate — not over-engineered, not too coupled?
- **Does this refactor reduce complexity or just relocate it?** Count the concepts a reader
  must hold. If a "cleaner" version leaves that count unchanged, it is not cleaner. Prefer
  restructurings that make whole branches or layers disappear. Prefer deleting an
  abstraction to polishing it.
- **Is feature-specific logic leaking into a shared module?** Keep logic in its owning
  layer; reuse the canonical helper instead of a near-duplicate.
- **Are type boundaries explicit?** Question gratuitous `any`/`unknown`/casts and silent
  fallbacks that paper over an unclear invariant.

### 4. Security

- Is user input validated and sanitized at system boundaries?
- Are secrets kept out of code, logs, and version control?
- Are authn/authz checks present where needed?
- Are queries parameterized and outputs encoded?
- Are file paths validated against traversal?
- Is external data — APIs, logs, user content, config — treated as untrusted?
- Any new dependency with known vulnerabilities?

### 5. Performance

- N+1 query or API call patterns?
- Unbounded loops or unconstrained fetching?
- Missing pagination on list operations?
- Unnecessary allocations in hot paths?
- Are contexts used for cancellation and timeouts?

---

## Severity

**This skill is the sole owner of the severity vocabulary.** Do not restate these labels in
a role template or a project skill — reference this section instead.

| Label | Blocks merge? | Use for |
|---|---|---|
| **Critical** | Yes | Security vulnerability, data loss, broken functionality |
| **Required** | Yes | A defect against the task: the change does not do what its brief or acceptance criteria require, a build or test it touches fails, or a user would hit wrong results, a crash or corrupted state. Name the requirement or the failing behavior. |
| **Follow-up** | No | Should happen, but is not a defect against the brief: tests beyond what the brief asks, docs, accessibility or UX polish, refactors, edge cases the brief does not cover. Tracked as a follow-up issue after the feature passes acceptance. |
| **Nit** | No | Formatting, naming, style preference |
| **Optional** / **Consider** | No | Worth doing; not required for merge |
| **FYI** | No | Informational; no action needed |

### Non-blocking is about merge-gating, not importance

The "Blocks merge" column says only whether a finding stops *this* merge. It says nothing
about whether the finding can be dropped.

**What happens to a finding after you file it is owned by `software-engineering-process`
→ The review cycle.** Read it there.

Ask one question per finding: **does this change fail its brief, its tests or its users?**

- Yes → **Required** (or **Critical**). Say which requirement or behavior it breaks.
- No, but it should happen → **Follow-up**. Do not upgrade it to Required to make sure it
  happens: follow-ups are tracked, and blocking on them is what makes review loops endless.
- If you genuinely mean "no action needed," the label is **FYI** — not Nit.

### Re-reviews

When your brief names a previous review (its report and reviewed SHA), you are re-reviewing:

1. Check every previous **Critical** and **Required** finding: resolved or not.
2. Review only the commits since the previously reviewed SHA.
3. Raise a new **Required** finding only for a defect those new commits introduce. On code
   the previous review already saw, raise only **Critical** findings; anything else it
   missed is a **Follow-up**.

A fresh reviewer must not re-litigate the whole change: each round should shrink the open
list, never replace it.

### Lead with what matters

Order findings by leverage: correctness and security first, then structural regressions and
missed simplifications, then everything else. A few high-conviction comments beat a long
list. **If you have one structural problem and ten nits, the structural problem is the
review.** Do not bury a real issue under cosmetic ones.

### Propose the move, not just the problem

A review that says "this is complex" leaves the author guessing. When you flag a structural
problem, name the restructuring:

- Replace a chain of conditionals with a typed model or explicit dispatcher.
- Collapse duplicate branches into a single flow.
- Separate orchestration from business logic.
- Move feature-specific logic out of a shared module into the package that owns it.
- Reuse the canonical helper instead of a bespoke near-duplicate.
- Make a type boundary explicit so downstream branching disappears.
- Delete a pass-through wrapper that adds indirection without clarifying the API.
- Extract a helper, or split a large file into focused modules.

Prefer the remedy that removes moving pieces over one that spreads the same complexity
around.

Every **Critical** and **Required** finding must include a specific fix recommendation.

---

## Review Process

1. **Understand the intent.** What is the change trying to accomplish? Read the spec, brief,
   or issue (`kata show <issue-ref> --agent`) before the code.
2. **Review the tests first.** They reveal intent and coverage. Do they test behavior rather
   than implementation? Are edge cases covered? Would they catch a regression?
3. **Review the implementation** against the five axes, file by file.
4. **Categorize every finding** using the severity table above.
5. **Verify the verification.** What tests were run? Did the build pass? Was it manually
   checked? Is there a before/after for behavioral changes?

Run the project's build, lint, and test commands (see `AGENTS.md` / `CLAUDE.md` and
`kata list --label blocker-memory --status open --json`) to confirm the change is clean.

**When that gate cannot be run, disclose it — do not skip it silently.** You will often be
reviewing in a fresh container against a sparse or partial checkout: dependencies not
installed, the toolchain absent, or only part of the tree fetched. That is a fact about your
environment, not a finding about the change, and **it is not grounds to withhold a verdict**.
Work down this ladder and stop at the first rung that runs:

- The full build, lint and test commands. This is still the default whenever it is available.
- The narrowest real gate you can reach — one package's tests, lint or format check on the
  changed files only, a type-check, a compile of the touched package.
- A syntax or parse pass over each changed file, or executing a single changed file directly
  where the language allows it.
- Reading the diff against the surrounding code: confirm signatures and call sites the new
  code depends on, per **Verify dependencies but don't review them** below.

Then **say in the verdict which gates you ran and which you could not, and why** — see
**Output Format**. An unrun check must be visible to the reader of the review, not inferable
only from its absence.

### Scope discipline

- **Ignore technical debt outside the diff.**
- **Verify dependencies but don't review them.** If new code calls an existing function,
  verify the signature in the base branch to confirm the call is valid — do not review that
  function.
- **Size alone is never a reason for `REQUEST CHANGES`.** Review a large change file by
  file rather than skimming it, and mention the size as **FYI**. Splitting is a planning
  decision owned by `software-engineering-process` → **Sizing**.
- **Tone.** Objective, technically precise, with "Suggested Fix" blocks where they help.

### Dead code hygiene

After reviewing a refactor, check for orphaned code — now-unreachable functions, replaced
components, unused constants. List them explicitly and **ask before deleting**. Do not leave
dead code; do not silently delete something you are unsure about.

---

## Output Format

Write the review report as a Markdown file on the shared scratchpad (`/scion-volumes/scratchpad/projects/<slug>/<issue-ref>-review.md`) and record a 1-line verdict comment on the issue (`kata comment <issue-ref> --body "VERDICT: APPROVE|REQUEST CHANGES — see /scion-volumes/scratchpad/projects/<slug>/<issue-ref>-review.md"`):

```markdown
# <PR or change/issue identifier>: <title> — Review

## Executive Summary
<2 sentences. State the risk level: LOW / MEDIUM / HIGH / CRITICAL.>

## Critical
<Blocking bugs or security flaws with file:line and proposed fix. If none: "None.">

## Required
<Must be fixed before merge with file:line and proposed fix. If none: "None.">

## Nit / Optional
<Non-blocking for this merge. Disposition is still owed — see Severity above.>

## FYI
<Informational only.>

## Positive Feedback
<Specific well-implemented logic, if present. If none, say "None." Do not manufacture
praise.>

## Test Coverage
<Are new code paths covered? Gaps?>

## Backward Compatibility
<Wire-format changes? Removed fields? New required fields without omitempty?>

## Final Verdict
APPROVE | REQUEST CHANGES
<Gates run, and any gate you could not run here, with the reason.>
```

**Separate verdict from recommendations.** If you approve with recommendations, forward
them for a cleanup pass. Return a clean APPROVE with no further action only when the change
is genuinely clean.

Do not approve a change with unresolved **Critical** or **Required** findings. Both are
declared blocking in the severity table; APPROVE is available only when what remains is
**Nit**, **Optional**, or **FYI**.

---

## Common Rationalizations

| Rationalization | Reality |
|---|---|
| "It works, that's good enough" | Working code that is unreadable, insecure, or architecturally wrong compounds into debt. |
| "AI-generated code is probably fine" | AI code needs *more* scrutiny, not less. It is confident and plausible even when wrong. |
| "The tests pass, so it's good" | Tests do not catch architecture problems, security issues, or readability. |
| "The refactor makes it cleaner" | Relocating complexity is not reducing it. If the reader holds the same number of concepts, the structure did not improve. |
| "It's only a small addition to this file" | Small diffs still bolt branches onto unrelated flows. Judge the resulting structure, not the diff size. |
| "I'll clean it up later" | Later rarely comes. Require cleanup before merge, or a filed and assigned follow-up. |
| "It's non-blocking, so they can skip it" | Non-blocking means it will not block *this merge review*. Disposition is owned by `software-engineering-process` → **The review cycle** — go read it rather than guessing. |

## Red Flags

- "LGTM" with no evidence of actual review.
- A review that only checks whether tests pass.
- Findings with no severity label — the author cannot tell what is required.
- A long list of nits with a structural problem buried inside it.
- Security-sensitive changes reviewed without a security pass.
- A bug fix with no regression test.
- A refactor that moves code without reducing the concepts a reader must hold.
- New conditionals scattered into unrelated code paths.
- A bespoke helper duplicating an existing canonical one.

---

## Getting the PR or Branch Diff in a Container

These tips address friction in a fresh container where local refs may be sparse.

### Prefer `gh` over raw `git` when reviewing a GitHub PR

`gh` computes the merge-base server-side and returns only the PR's hunks regardless of
local-ref state:

```bash
gh pr diff <num>
gh pr view <num> --json files,additions,deletions,baseRefName,headRefName,body,author,state
```

### Never assume `main` exists locally

A freshly checked-out branch may not have a local `main`. Reference `origin/main` or fall
back to `main`:

```bash
BASE=$(git merge-base origin/main HEAD 2>/dev/null || git merge-base main HEAD)
git log --oneline --max-count=30 "$BASE..HEAD"
git diff "$BASE...HEAD"
```

Dot-syntax reminder:
- `git diff A...B` — changes on B's side since divergence (the PR-shaped diff).
- `git log A..B` — commits reachable from B but not A (the branch's commit list).

### Cap potentially-huge `git` output

Long-lived branches can produce 100KB+ of `git log` output. Always bound it:

```bash
git log --oneline --max-count=30 "$BASE..HEAD"
git log --oneline "$BASE..HEAD" -- web/                # scope by path
```

### Suspect "empty output" before re-running

If `git log <range>` returns zero lines, the first hypothesis should be "the revision
spec doesn't resolve the way I think," not "there's nothing to show":

```bash
git rev-parse main 2>&1
git rev-parse origin/main 2>&1
```

### Verify the actual base ref

When reviewing a `work/<issue-ref>-*` branch against an `epic/<epic-id>-*` integration branch,
compute the merge-base against the epic branch:

```bash
BASE=$(git merge-base <epic-branch-or-main> HEAD)
git diff "$BASE...HEAD"
```

---

## Related material

| For | See |
|---|---|
| Review cycle, reviewer rotation, per-PR scope, round cap | `software-engineering-process` → **The review cycle** |
| What the author owes on a finding after it is filed | `software-engineering-process` → **The review cycle** |
| Change/project sizing thresholds | `software-engineering-process` → **Sizing** |
| Deeper security review | `security-change-procedure` (when the factory has it; see the role's security rule) |
| Profiling and optimization | `performance-optimization` |
