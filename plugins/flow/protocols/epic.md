# Fast-Path Protocol: Epic (`L` / `XL` Scale Valve)

Scope: Cross-module, multi-ticket or multi-session work.
Path: `clarify,plan,execute,verify,review,land,archive`.
Gates: verify (Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end`); review (Record the conclusion and resolve findings. State when none were found); land (Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready); archive (Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson).
From repo root use `$STAGE` (route's `stage.sh`, e.g. `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`). Honor harness decisions; don't ask twice. If tracking is off, report directly. No extra skill reads. Only after a user decision, record `"$STAGE" answer "<exact question?>" "<decision>"` for that question.

## Flow
1. **Start & Clarify:** `"$STAGE" start --size <L|XL> clarify,plan,execute,verify,review,land,archive`. Read `GLOSSARY.md`, `docs/adr/`, and `.jstack/config.json` tracker config. Settle facts from code. Ask only unresolved high-cost forks via `"$STAGE" ask "<question?>"` in **one numbered round** with recommended defaults; record reversible choices with `"$STAGE" default "<decision> -> <why>"`; record `clarify` evidence.
2. **Plan (Vertical DAG):** `"$STAGE" enter plan`. Publish a spec and ticket DAG (`XS`/`S`/`M` slices) in the tracker with `Blocked by`, scope paths and testable criteria (`plan` evidence). For `XL`, freeze settled architecture seams in an ADR and hand off cleanly between batches.
3. **Per-Ticket Frontier (`execute` -> `verify` -> `review` -> `land`):**
   - Pick only unblocked tickets; `"$STAGE" enter execute --ticket <ref>`. Optionally lock per-ticket `.jstack/scratch/task-contract.md` via `"$STAGE" contract lock`.
   - Implement slice + tests in main session; commit on ticket branch.
   - `"$STAGE" enter verify`: prefer **2 independent fresh-context verifiers** blinded to author checks and each other. If delegation cannot start, run acceptance checks directly and label them `direct`. Preserve failed results and explicit independence requirements. On pass run `"$STAGE" verify -- <check_cmd>` and record context IDs or `direct` via `"$STAGE" evidence`.
   - `"$STAGE" enter review` -> resolve findings (`review finding`/`resolution`) -> `review complete`.
   - `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**; never merge unless prompt names that PR).
4. **Archive:** `"$STAGE" enter archive`. Update `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` (no `INDEX.md`), `gbrain` only if `memory.gbrain=true`, `pending` for open PRs or close merged/local tickets with evidence, clean merged worktrees.
5. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s finish summary.
