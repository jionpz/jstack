# Fast-Path Protocol: Feature (`S` / `M`)

Scope: Single-ticket feature or non-trivial fix (`S` clear, `M` clear/ambiguous).
Paths: `S` -> `execute,verify,land,archive --recheck-size`; `M clear` -> `execute,verify,review,land,archive`; `M ambiguous` -> `clarify,execute,verify,review,land,archive`.
Gates: verify (Route requires direct checks for XS, a fresh verifier for S/M, and two inde); review (The review conclusion and finding resolutions exist, including an explicit ); land (Merging requires the user’s explicit instruction); archive (A ticket closes only on evidence and only after its PR merged; no worktree ).
Run stage commands with `$STAGE` (the `stage.sh` beside `route`: `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`) from the repo root. Self-contained single-hop protocol; do not read extra skill files.

## Flow
1. **Start & Clarify:** Inspect target module and tests, then run `"$STAGE" start --size <S|M> <path>`. Settle facts from code. Record reversible defaults with `"$STAGE" default "<decision> -> <why>"`. Only on unresolved product/API forks, run `"$STAGE" ask "<question?>"` once with recommended defaults and record `clarify` evidence. If `.jstack/scratch/task-contract.md` exists, freeze via `"$STAGE" contract lock .jstack/scratch/task-contract.md`.
2. **Execute:** On a task branch, deliver the vertical slice + boundary/error tests. Run author checks, inspect your diff, and commit candidate changes.
3. **Verify (Mandatory Fresh Verifier + Tree Receipt):** `"$STAGE" enter verify`.
   - Author checks never count. Start **1 fresh-context verifier** via native delegation (`Agent` / `Task` / `spawn_agent`; never fork main context or shell out to a CLI; if unavailable/failed, report `blocked`, name missing tool, leave `verify` pending).
   - Brief with ONLY task/criteria, worktree, `base..HEAD`, and run commands (hide author check output & expected verdict). Verifier drives real CLI/API/tests to falsify criteria without editing files and returns `<context_id>: <cmd> -> <obs>; verdict: pass|fail|blocked`.
   - Fail -> `execute`. Pass on unchanged tree -> `"$STAGE" receipt -- <check_cmd>` (plus `"$STAGE" verify` if set) and `"$STAGE" evidence "<HEAD> <context_id>: <cmd> -> <obs>; verdict: pass"`.
4. **Review (`M` or expanded `S`):** `"$STAGE" enter review`. Read every hunk of `git diff <base>..HEAD` vs task bounds. Fix bugs (commit + re-verify) or dismiss (`review finding`/`resolution`), then `"$STAGE" review complete "<conclusion>"`.
5. **Land & Archive:** `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**). `"$STAGE" enter archive` -> `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` if needed, `gbrain` only if `memory.gbrain=true`, `evidence` (+ `pending` if PR open).
6. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s 7-line finish summary.
