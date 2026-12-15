# Fast-Path Protocol: Patch (`XS`)

Scope: Clear 1-file bug fix, copy/message change, or tight config fix (`XS`).
Stage path: `execute,verify,land,archive`.
Gates: execute (None); verify (Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end`); land (Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready); archive (Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson).
From repo root use `$STAGE` (route's `stage.sh`, e.g. `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`). Honor harness decisions; don't ask twice. If tracking is off, report directly. No extra skill reads. Only after a user decision, record `"$STAGE" answer "<exact question?>" "<decision>"` for that question.

## Flow
1. **Start:** `"$STAGE" start --size XS execute,verify,land,archive --recheck-size`. Read target files, tests, and repo `AGENTS.md`/`CLAUDE.md`. If `--recheck-size` later expands the path with `review`, complete step 4 before `land`.
2. **Execute:** Switch off the default branch onto a task branch if in Git (no remote push yet). Make the minimal root-cause fix and add/update a focused test when practical. Self-check diff (no debug leftovers or unrelated edits) and commit cleanly.
3. **Verify (XS direct + physical receipt):** `"$STAGE" enter verify`.
   - In a Git repo with configured/locked checks or concrete CLI/test commands, run `"$STAGE" verify -- <check_cmd>` (runs repo `verify.command`, locked checks, and `<check_cmd>`, binding a single-track `tree receipt`); otherwise run the minimal artifact/CLI check directly.
   - Verify real behavior (exit code, stdout/stderr, state file), never proxies. Fail -> `"$STAGE" enter execute` to fix.
   - Pass -> `"$STAGE" evidence "<HEAD or tree> <cmd> -> <observed pass + receipt>"`.
4. **Conditional Review:** Run ONLY if `--recheck-size` inserted `review`: `"$STAGE" enter review`, inspect full diff against task, fix/dismiss findings (`review finding` / `review resolution`), then `"$STAGE" review complete "<conclusion>"`.
5. **Land & Archive:**
   - `"$STAGE" enter land`. If a receipt was issued, confirm `"$STAGE" check-receipt` passes; record `"$STAGE" land commit "$(git rev-parse HEAD)"` (in Git). With remote: push branch, open/update ready PR (`What changed / Verification / Decisions / Risk`), record `land pr <URL>`, wait once for required CI; stop at **PR-ready** (never merge unless current prompt names that PR).
   - `"$STAGE" enter archive`. Update `GLOSSARY.md` or conflict-free `docs/adr/NNNN-slug.md` only if needed; skip `gbrain` unless `memory.gbrain=true`; record `evidence` (+ `pending` if PR open).
6. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s finish summary.
