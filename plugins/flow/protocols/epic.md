# Epic
Run subcommands via `"$STAGE"` from repo root. Tracking off: report directly. After reply: `answer "<exact question?>" "<decision>"`.
Gates: clarify: Only a decision the evidence cannot settle reaches the user | plan: The spec and breakdown exist; user sign-off is required only for an unresolved high-risk disagreement (ADR-0004) | verify: Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end` | review: Record the conclusion and resolve findings. State when none were found | land: Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready | archive: Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson

`"$STAGE" start --size <L|XL> clarify,plan,execute,verify,review,land,archive`. Check repo rules.

If clarifying: `spec:grill-with-docs`. Log `default` or `ask` once, record `evidence`.

`enter plan` with `spec:setup-matt-pocock-skills` - only for missing tracker setup. For missing artifacts use spec:to-spec then spec:to-tickets. Publish spec and acyclic tickets with dependencies, scope and criteria. Record `evidence`. XL: freeze seams, hand off between batches.

Execute: For each unblocked ticket `enter execute --ticket <ref>`. Check combined behavior across shared interfaces. `flow:execute` - Inspect affected code, change one unit, run its checks and inspect the diff. Use a task branch. Commit tested changes.

`enter verify`: `flow:verify` - Probe real behavior against each criterion independently of author tests. Use 2 independent fresh-context verifiers blinded to author results and each other. Allow 1 fresh-context verifier only for clear local `XS`/`S` with `evidence` of `git diff --name-only` vs base <=3 paths in 1 module outside `.jstack/`, `.github/`, `openapi.*` and `api`/`public`/`schema(s)`/`hooks`/`permissions` unless two are required. 1st-verifier failure returns to `execute` (never waived). If delegation cannot start, run acceptance checks and label them `direct` (never count `direct` as independent). Honor required independence and failures. Log context, command, result and pass/fail/blocked. On success run `verify -- <check_cmd>` and `evidence` for this candidate. Failure or change -> execute, verify again; after 2 failures follow the method it names.

Only when review is in the resulting path: `enter review`. `flow:review` - Read the full diff against the task and challenge weak assertions. Log `review finding`, `review resolution`, `review complete`.

`enter land`: `flow:land` - Include verification, decisions and risk in the PR. Confirm `check-receipt` when issued and record `land commit <SHA>`. With remote, push, open/update ready PR, record `land pr <URL>` and check required CI on that head. Red -> execute. PR-ready only. Merge requires named PR.

`enter archive`: `flow:archive` - Update changed terms or decisions and clean merged worktrees. Only use gbrain if `memory.gbrain=true`. Record `evidence` and `pending` for open PRs. Pipe Markdown (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) via quoted heredoc to `"$STAGE" end --report-file -`. Report gaps.
