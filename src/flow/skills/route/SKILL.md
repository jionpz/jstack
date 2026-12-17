---
name: route
description: Entry point for repository engineering tasks (features, bug fixes, 1-line copy/config edits, refactors, investigations). Sizes work and dispatches jstack fast-path protocols. Skip for ordinary chat or when another pstack/spec skill was explicitly invoked.
argument-hint: "<task description>"
---

# Route

Choose the smallest path that meets repo rules. Hand off methods to existing skills. Keep decisions, evidence and completion with this run. Follow harness permissions. No extra approvals or second task ledger.

## 1. Fast-path dispatch (single hop)

Read one protocol under `.jstack/vendor/plugins/flow/protocols/` or `../../protocols/` relative to this file. Set `STAGE` to the absolute `stage.sh` beside this file and work from the repo root.
- Question → `investigate.md`. XS → `patch.md`.
- S/M → `feature.md` for features and fixes, `refactor.md` to preserve behavior.
- L/XL → `epic.md`. The one-verifier exception applies only to a low-risk local XS/S Epic sub-ticket under its exact conditions.

For custom `stages_file`, provider inspection or `stage.sh resume` use [reference.md](reference.md), the effective stages table and `locate.sh`. Honor configured replacements, required capabilities and gates. Resume from recorded evidence, recheck changed candidates.

## 2. Size the task and pick the stage path

Decide from the request and a quick repo check; do not ask the user to size it.

| Size | Signals | Stage path |
|---|---|---|
| XS / S | One file or a few lines, a known bug, copy or config change | execute, verify, land, archive |
| M, clear | One module, behavior and boundaries are clear | execute, verify, review, land, archive |
| M, ambiguous | Two or more reasonable readings that change what gets built | clarify, execute, verify, review, land, archive |
| L | A new module, cross-module change, or several features | clarify, plan, then execute, verify, review, land for each ticket, then archive |
| XL | More than one session can hold, or many decisions are still unknown | plan with wayfinder, then L for each cleared area; handoff when the session must end |
| Question | An investigation, a "why" or "how does" question, or a PR-status request, at any size | investigate only. The cited answer or the PR state is the output |

State size and path once, start immediately. Use `--recheck-size` for Git XS/S. Skip spec work for clear small changes. Start only unblocked tickets, integrate independent work before acceptance.

## 3. Bring in one method when needed

Use the protocol directly when the next action and proof are clear. Prefer an applicable project skill. If evidence is missing or attempts repeat without progress, identify the gap, consult only the matching method and return its result to the current stage. No nested workflow or new permissions.

- Unsettled requirements → `spec:grill-with-docs`. For L, reuse `spec:to-spec` and `spec:to-tickets` for missing artifacts. XL sequencing → `spec:wayfinder`. Handoff → `spec:handoff`. Setup only if tracker instructions are missing.
- Design rationale → `pstack:why`. Trace behavior → `pstack:how`. Cheap regression case → `pstack:tdd`. Unclear scope → `pstack:blast-radius`. Contested review → `pstack:interrogate`, swarm only on request.
- Respect each skill’s invocation rules. Use an available native skill or `locate.sh --guide ID` beside this file for its instructions. `--guide local` lists enabled project IDs. For harness-specific entries pass `--harness` with the actual host. If optional guidance is missing, disclose it and test directly. Never use Matt's `implement`, `implement-spec` or `ask-matt`.

## 4. Decisions and completion

Inspect code first. Record reversible choices with `stage.sh default`. Only ask once for unresolved consequential forks with recommended answers. Queue via `stage.sh ask`, mark blocked tickets `needs-human`, continue independent work.

Stop at PR-ready with green CI on the exact head. Never merge or enable auto-merge unless the current user message names that PR. Record open PRs with `pending`, use `settled` after merge. Keep incomplete runs resumable. Report goal, status, changes, evidence, defaults and outstanding user decisions. Claim completion only after archive.
