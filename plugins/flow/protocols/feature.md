# Fast-Path Protocol: Feature (`S` / `M`)

Scope: Single-ticket feature or non-trivial fix (`S` clear, `M` clear/ambiguous).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M clear` -> `execute,verify,review,land,archive`; `M ambiguous` -> `clarify,execute,verify,review,land,archive`.
Gates: verify (Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end`); review (Record the conclusion and resolve findings. State when none were found); land (Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready); archive (Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson).
From repo root use `$STAGE` (route's `stage.sh`, e.g. `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`). Honor harness decisions; don't ask twice. If tracking is off, report directly. No extra skill reads. Only after a user decision, record `"$STAGE" answer "<exact question?>" "<decision>"` for that question.

## Flow
1. **Start & Clarify:** Inspect target module and tests, then run `"$STAGE" start --size <S|M> <path>`. Settle facts from code. Record reversible defaults with `"$STAGE" default "<decision> -> <why>"`. Only on unresolved product/API forks, run `"$STAGE" ask "<question?>"` once with recommended defaults and record `clarify` evidence. Lock a task contract only when requested.
2. **Execute:** On a task branch, deliver the vertical slice + boundary/error tests. Run author checks, inspect your diff, and commit candidate changes.
3. **Verify (Acceptance + Tree Receipt):** `"$STAGE" enter verify`.
   - Prefer **1 fresh-context verifier** via native delegation. If delegation cannot start, run acceptance checks directly and label them `direct`. Preserve failed results and explicit independence requirements.
   - Brief with ONLY task/criteria, worktree, `base..HEAD`, and run commands (hide author check output & expected verdict). Verifier drives real CLI/API/tests to falsify criteria without editing files and returns `<context_id>: <cmd> -> <obs>; verdict: pass|fail|blocked`.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" verify -- <check_cmd>` and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read every hunk of `git diff <base>..HEAD` vs task bounds. Fix bugs (commit + re-verify) or dismiss (`review finding`/`resolution`), then `"$STAGE" review complete "<conclusion>"`.
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**). `"$STAGE" enter archive` -> `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` if needed, `gbrain` only if `memory.gbrain=true`, `evidence` (+ `pending` if PR open).
6. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s finish summary.
