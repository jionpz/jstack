---
name: verify
description: "Baseline-first, consequence-based verification and honest delivery-claim guide. Checks target-branch rules before implementation behavior and separates verification results from delivery status."
argument-hint: "[target branch or scope]"
---

# Verify

Verify the exact candidate against active constraints and acceptance criteria on its real surface (CLI, API, UI, or real tests). Static diff reading alone is never a pass. This skill is the single source of truth for generic verification strength and claimable outcomes.

## 1. Check standards and baseline before implementation

- Pin the target-branch baseline (`base`), candidate `HEAD`, and any uncommitted working-tree diff. Any edit invalidates prior verification.
- Read active constraints (entry guides, conventions, authority modules, accepted ADRs, counterexample tests, ownership/review rules) **from the target-branch baseline** (or pre-change accepted state in local-only repos). Separately list any candidate edits to rules, ADRs, counterexamples, CI definitions, or ownership.
- Re-evaluate whenever:
  1. Target-branch decisions advance and conflict with the candidate (also check the merge result when required by the remote).
  2. Acceptance criteria or authorization scope change—**even on the exact same `HEAD` SHA**.
  3. Candidate files change.
  4. PR commits, required CI, or blocking review threads change.
- **Rule and convention changes**: Team feature PRs **propose** convention changes by default. Weakening an active rule or removing a counterexample requires prior/independent approval—candidate rule edits can **never** self-certify compliance. When an authorized rule change ships in the same PR, audit against the baseline rule and explicitly record the delta, approved scope, old vs new behavior, and independent approver. In a new project without a baseline, have the project owner confirm initial constraints first.

## 2. Choose verification strength by actual consequence

Explicit project verification rules take priority when stricter. Overlapping risks take the higher level—even a 1-line edit can alter authorization. When uncertain, widen checks; size alone never downgrades a change.

| Consequence | Minimum verification | Default review |
|---|---|---|
| **Bounded local change, no boundary shift** | Reproduce or operate on the real surface and check adjacent behavior. | Direct verification, recorded as `direct`. |
| **Ordinary feature, behavior fix, boundary path, or multi-module collaboration** | Verify acceptance behavior, regressions, and baseline convention/ADR conflicts on the real surface; cross-module changes add a real **combined/integration check** across shared interfaces. | 1 independent fresh-context review. |
| **Cross-boundary change, authorization/permissions, migration, public contract, or data/metric ownership** | Verify positive behavior and regressions, **plus** falsify failure paths, compatibility, unchanged state on denial, and rule conflicts. | 2 mutually blinded independent reviews with distinct proof duties (two identical test logs only answer one question). |

## 3. Blinded brief, independence, and failure discipline

- Give each independent verifier **only**: original request/ticket, target-branch baseline constraints, candidate diff/worktree, acceptance criteria, and execution commands. Omit author conclusions, author test summaries, and other verifiers' results.
- Drive the real CLI/API/UI/tests to try to break criteria (including allowed operations, unauthorized or invalid rejections with zero side effects, and authoritative data sources); leave the candidate unchanged. Return `Verdict: <pass|fail|blocked> | HEAD: <sha>`, assigned duty, context used, exact commands/actions, and observed output.
- Approvers and verifiers hold distinct duties: AI review never replaces human authorization. When a project requires independent review and subagent delegation is unavailable, obtain review from another session or person—or run real checks as `direct`, disclose uncovered duties, and **do not claim `PR-ready`**. In personal projects without mandatory independent review, `direct` verification with gap disclosure is allowed.
- After 2 consecutive failures on the same check, stop blind edits and investigate root cause with new runtime evidence first.

## 4. Separate claimable outcomes from verification steps

Command exit 0, AI review pass, owner approval, and CI green answer different questions. Claim only what established facts support—never use local receipts, stage tables, or self-issued permits as proof of approval, and disclose human-only conventions honestly when remote branch protection is absent.

| Claimable state | Required facts |
|---|---|
| **Answered (`已答复`)** | Read-only request answered with cited evidence; no implied code delivery. |
| **Waiting for decision (`等待决定`)** | Conflict, decision owner, and recommendation are clear; restricted implementation has not crossed the sign-off point. |
| **Verification failed or insufficient evidence (`验证失败或证据不足`)** | Report checks run and unresolved gaps—distinguishing missing environment, missing required independent review (`direct` only), failed checks, and unrun CI. |
| **Local complete (`本地完成`)** | Agreed goal is local, and applicable verification and pre-closeout checks passed on the final working tree. |
| **PR-ready** | Non-draft PR is open, real verification, required reviews, and required CI all passed on the **exact current `HEAD`**, with no unresolved blockers. When a remote repo has no CI configured, report the literal facts (e.g. `"PR open, local verification passed, no CI configured"`)—never report absent CI as green. Autonomous work stops here; never merge, enable auto-merge, or push to the default branch unless the user's current message explicitly names that PR or action. |
| **Merged and archived (`已合并并收尾`)** | Merge verified via forge/Git and required post-merge closeout completed. |
