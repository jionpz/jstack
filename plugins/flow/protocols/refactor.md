# Fast-Path Protocol: Refactor (`S` / `M`)

Scope: Behavior-preserving structural refactor (`S` or `M`).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M` -> `execute,verify,review,land,archive`.
Gates: verify (Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end`); review (Record the conclusion and resolve findings. State when none were found); land (Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready); archive (Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson).
From repo root use `$STAGE` (route's `stage.sh`, e.g. `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`). Honor harness decisions; don't ask twice. If tracking is off, report directly. No extra skill reads. Only after a user decision, record `"$STAGE" answer "<exact question?>" "<decision>"` for that question.

## Flow
1. **Start & Baseline:** `"$STAGE" start --size <S|M> <path>`. Inspect callers, public APIs, tests, and CLI contracts. Run baseline tests/CLI probes before editing (add characterization tests if thin). Use `contract lock` only for a project-requested contract.
2. **Execute:** Apply small behavior-preserving steps on a task branch. Keep public signatures, exit codes, output formats, and error contracts unchanged; remove created dead code; commit cleanly and run author checks.
3. **Verify (Equivalence + Tree Receipt):** `"$STAGE" enter verify`.
   - Prefer **1 fresh-context verifier** via native delegation. If delegation cannot start, run acceptance checks directly and label them `direct`. Preserve failed results and explicit independence requirements.
   - Brief with ONLY goal, preserved invariants, worktree, `base..HEAD`, and characterization/test commands. It must prove equivalence without editing files.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" verify -- <check_cmd>` and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read `git diff <base>..HEAD` for unintended behavior drift or weakened assertions; record `review finding`/`resolution` and `"$STAGE" review complete "<conclusion>"`.
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote PR/CI -> **PR-ready**). `"$STAGE" enter archive` -> update `GLOSSARY.md`/ADR only if boundaries moved, skip `gbrain` unless `memory.gbrain=true`, record `evidence` (+ `pending` if PR open).
6. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s finish summary.
