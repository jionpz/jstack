# Fast-Path Protocol: Refactor (`S` / `M`)

Scope: Behavior-preserving structural refactor (`S` or `M`).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M` -> `execute,verify,review,land,archive`.
Gates: verify (Route requires direct checks for XS, a fresh verifier for S/M, and two inde); review (The review conclusion and finding resolutions exist, including an explicit ); land (Merging requires the user’s explicit instruction); archive (A ticket closes only on evidence and only after its PR merged; no worktree ).
Run stage commands with `$STAGE` (the `stage.sh` beside `route`: `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`) from the repo root. Self-contained single-hop protocol; do not read extra skill files.

## Flow
1. **Start & Baseline:** `"$STAGE" start --size <S|M> <path>`. Inspect callers, public APIs, tests, and CLI contracts. Run baseline tests/CLI probes before editing (add characterization tests if thin). Lock `.jstack/scratch/task-contract.md` with `"$STAGE" contract lock` when present (include `forbidden_globs`).
2. **Execute:** Apply small behavior-preserving steps on a task branch. Keep public signatures, exit codes, output formats, and error contracts unchanged; remove created dead code; commit cleanly and run author checks.
3. **Verify (Mandatory Fresh Equivalence Verifier + Tree Receipt):** `"$STAGE" enter verify`.
   - Start **1 fresh-context verifier** via native delegation (`Agent` / `Task` / `spawn_agent`; never shell out to CLI; report `blocked` and leave `verify` pending if unavailable).
   - Brief with ONLY goal, preserved invariants, worktree, `base..HEAD`, and characterization/test commands. It must prove equivalence without editing files.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" receipt -- <check_cmd>` (plus `"$STAGE" verify` if set) and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read `git diff <base>..HEAD` for unintended behavior drift or weakened assertions; record `review finding`/`resolution` and `"$STAGE" review complete "<conclusion>"`.
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote PR/CI -> **PR-ready**). `"$STAGE" enter archive` -> update `GLOSSARY.md`/ADR only if boundaries moved, skip `gbrain` unless `memory.gbrain=true`, record `evidence` (+ `pending` if PR open).
6. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s 7-line finish summary.
