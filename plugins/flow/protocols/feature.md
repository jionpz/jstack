# Feature
Run subcommands via `"$STAGE"` from repo root. Tracking off: report directly. After reply: `answer "<exact question?>" "<decision>"`.
Gates: clarify: Only a decision the evidence cannot settle reaches the user | verify: Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end` | review: Record the conclusion and resolve findings. State when none were found | land: Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready | archive: Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson

`"$STAGE" start --size <S|M> <path>`. S: `execute,verify,land,archive --recheck-size`. M: `execute,verify,review,land,archive`. For ambiguous M prepend `clarify,`. Test the requested behavior and its boundaries.

If clarifying: `spec:grill-with-docs`. Log `default` or `ask` once, record `evidence`.

Execute: `flow:execute` - Inspect affected code, change one unit, run its checks and inspect the diff. Use a task branch. Commit tested changes.

`enter verify`: `flow:verify` - Probe real behavior against each criterion independently of author tests. Prefer 1 fresh-context verifier. Give only criteria, worktree, base..HEAD and commands. If delegation cannot start, run acceptance checks and label them `direct` (never count `direct` as independent). Honor required independence and failures. Log context, command, result and pass/fail/blocked. On success run `verify -- <check_cmd>` and `evidence` for this candidate. Failure or change -> execute, verify again; after 2 failures follow the method it names.

Only when review is in the resulting path: `enter review`. `flow:review` - Read the full diff against the task and challenge weak assertions. Log `review finding`, `review resolution`, `review complete`.

`enter land`: `flow:land` - Include verification, decisions and risk in the PR. Confirm `check-receipt` when issued and record `land commit <SHA>`. With remote, push, open/update ready PR, record `land pr <URL>` and check required CI on that head. Red -> execute. PR-ready only. Merge requires named PR.

`enter archive`: `flow:archive` - Update changed terms or decisions and clean merged worktrees. Only use gbrain if `memory.gbrain=true`. Record `evidence` and `pending` for open PRs. Pipe Markdown (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) via quoted heredoc to `"$STAGE" end --report-file -`. Report gaps.
