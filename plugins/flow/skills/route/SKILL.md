---
name: route
description: "Gap-driven entry skill for software tasks. Reuses repository rules and checks first, consults optional skills only for real gaps, and enforces honest verification and PR-ready boundaries."
argument-hint: "<task description>"
---

# Route

Take the shortest path that satisfies repository rules. Git (`git status`, `git diff`, `HEAD`), the issue tracker, PR, and CI are the only state sources—never create a second task ledger.

**Ownership**: The **project** owns its facts, rules, and checks: read root `AGENTS.md` (and linked `CONTRIBUTING.md`, module docs, accepted ADRs) first, reuse existing authoritative modules, queries, and checks instead of building parallel ones, and stop if a ticket conflicts with active rules. The **harness** owns model choice, permissions, tools, and delegation (ignore hardcoded model names). **Flow** owns Attention Protocol, verification standards (`flow:verify`), and the `PR-ready` delivery boundary (overriding routine upstream approval ceremony and auto-merge).

## 1. Handle only the current gap

| Current gap | Shortest action | Skip |
|---|---|---|
| **Read-only question** | Cite implementation (`path:line`), commits, or accepted decisions and stop. | Tickets, branches, verifiers, archive, tracked edits. |
| **Known-approach small fix** | Locate existing implementation and authority, make the focused change on a task branch, and run targeted real checks per `flow:verify`. | Specs, ticket slicing, full ceremony. |
| **Missing product or policy decision** | Check existing repo decisions first; if choices with different blast radius remain open, state conflict, impact, and one recommendation, then ask. | Re-interviewing settled rules. |
| **Needs design or breakdown** | Compare two materially different shapes; write a durable spec or split tickets only when work spans collaborators, sessions, or separate verification slices. | Unneeded spec generation. |
| **Real defect or regression** | Reproduce on the real surface, isolate root cause, fix, and verify with the failing counterexample. | Blind retry edits without evidence. |
| **Picking up existing work** | Read the Issue, PR, current diff, and existing check results; list only what remains unproven (re-verify affected conclusions if acceptance scope changed). | Redoing full review merely because the session changed. |

**Optional method plugins**: Reuse project-specific methods first. Consult installed `spec` (clarification, domain modeling, specs, ticket slicing, handoff) or `pstack` (forensics, debugging, refactoring, architecture comparison, TDD, adversarial review) skills **only** when that specific method is missing—never run a fixed pipeline, and never use `implement`, `implement-spec`, or `ask-matt`. When `spec` or `pstack` are absent, work directly from repo docs and native tools; if required authorization or required verification evidence cannot be obtained, stop and state the exact gap.

## 2. Core guardrails

1. **When to ask a human (Attention Protocol)**: Inspect code and accepted repo rules before asking. Proceed directly when existing rules settle the choice; adopt reversible defaults and report them. Pause **before** restricted implementation—stating conflict, impact, and recommendation—when lacking authority to alter write permissions or auth scope, authoritative data or metric sources, persistent models or schemas, external dependencies or services, public contracts, accepted ADRs, or repo-declared pre-code sign-off boundaries. Park cross-session questions in the existing Issue (`needs-human`, no extra todo files) while advancing independent work.
2. **Stop guessing after 2 consecutive failures**: After 2 consecutive failures on the same check, stop blind edits and gather new runtime evidence first (limits blind retries, not evidence-driven investigation).
3. **Verification and honest claims (`flow:verify`)**: Apply `flow:verify` as the single source of truth for baseline constraint checks, consequence-based verification strength, and claimable states. Autonomous work stops at `PR-ready`: **never merge, enable auto-merge, or push to the default branch unless the user's current message explicitly names that PR or action**.
4. **High-value closeout (`flow:archive`)**: Check durable omissions (regression test, entry pointer, settled decision) before final verification, and close out facts after verified merge per `flow:archive`.

## 3. Finish summary

End every task with a concise, mobile-readable summary:
- **Goal**: What the task aimed to achieve.
- **Status**: Exact claimable state from `flow:verify` (never claim green CI when unconfigured or `PR-ready` when required independent review is missing).
- **Changes**: Concrete user-facing changes and commits.
- **Verification**: Commands/actions run on the final candidate, observed output, `independent` vs `direct`, and uncovered gaps.
- **Defaults**: Reversible choices adopted and how to change them.
- **Needs human**: Outstanding decisions or explicit merge direction (omit if none).
