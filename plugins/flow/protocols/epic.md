# Fast-Path Protocol: Epic (`L` / `XL`)

Scope: Cross-module, multi-ticket or multi-session work.
Path: `clarify,plan,execute,verify,review,land,archive`.
Gates: verify (Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end`); review (Record the conclusion and resolve findings. State when none were found); land (Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready); archive (Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson).
Use `$STAGE` (`.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`) from repo root. Honor harness decisions; don't ask twice; if tracking is off, report directly; no extra skill reads. After user decision, run `"$STAGE" answer "<exact question?>" "<decision>"`.

## Flow
1. **Clarify:** `"$STAGE" start --size <L|XL> clarify,plan,execute,verify,review,land,archive`. Read `GLOSSARY.md`, `docs/adr/`, `.jstack/config.json`. Settle code facts; ask costly forks once via `"$STAGE" ask "<question?>"` with defaults; log `"$STAGE" default "<decision> -> <why>"` + `clarify` evidence.
2. **Plan:** `"$STAGE" enter plan`. Publish spec + acyclic `XS`/`S`/`M` DAG (`Blocked by`, scope, criteria; `plan` evidence). `XL`: freeze seams in ADR; hand off between batches.
3. **Per-Ticket (`execute` -> `verify` -> `review` -> `land`):**
   - Pick unblocked tickets; `"$STAGE" enter execute --ticket <ref>` (optional `"$STAGE" contract lock`). Commit slice + tests; if tickets share interface dependencies, check combined behavior via existing tests/CI (add 1 integration case only if uncovered).
   - `"$STAGE" enter verify`: default **2 independent fresh-context verifiers** blinded to author checks/each other; use **1 fresh-context verifier** only for a local `XS`/`S` sub-ticket with clear criteria if `"$STAGE" evidence` logs `git diff --name-only` vs base <=3 paths in 1 module, touching none of `.jstack/`, `.github/`, `openapi.*` or dirs `api`/`public`/`schema(s)`/`hooks`/`permissions`, and no project 2-verifier rule (else keep 2). 1st-verifier failure returns to `execute` (never waived). If delegation cannot start, run acceptance checks directly and label them `direct` (never count `direct` as independent); keep failed results and explicit independence rules. Pass -> `"$STAGE" verify -- <check_cmd>` + `"$STAGE" evidence`.
   - `"$STAGE" enter review` -> resolve findings (`review finding`/`resolution`) -> `review complete`.
   - `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**; merge only if prompt names PR).
4. **Archive:** `"$STAGE" enter archive`. Sync `GLOSSARY.md`/ADR (no `INDEX.md`), `gbrain` only if `memory.gbrain=true`, `pending` for open PRs or close merged/local tickets with evidence, clean merged worktrees.
5. Finish: pipe Markdown (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then print `route` summary.
