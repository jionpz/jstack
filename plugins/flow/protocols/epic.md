# Fast-Path Protocol: Epic (`L` / `XL` Scale Valve)

Scope: Cross-module feature, multi-ticket change, or multi-session initiative (`L` / `XL`).
Path: `clarify,plan,execute,verify,review,land,archive`.
Gates: verify (Record observed results for the current candidate); review (Record the conclusion and resolve findings); land (Merging requires the user’s explicit instruction); archive (Record archive evidence before completion).
Run stage commands with `$STAGE` (the `stage.sh` beside `route`: `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`) from the repo root. Follow harness decisions without repeat approvals. If tracking is inactive, report results directly. Do not read extra skill files.

## Flow
1. **Start & Clarify:** `"$STAGE" start --size <L|XL> clarify,plan,execute,verify,review,land,archive`. Read `GLOSSARY.md`, `docs/adr/`, and `.jstack/config.json` tracker config. Settle facts from code. Ask only unresolved high-cost forks via `"$STAGE" ask "<question?>"` in **one numbered round** with recommended defaults; record reversible choices with `"$STAGE" default "<decision> -> <why>"`; record `clarify` evidence.
2. **Plan (Vertical DAG):** `"$STAGE" enter plan`. Write concise spec and publish an acyclic ticket DAG (`XS`/`S`/`M` vertical slices) in GitHub/local tracker with `Blocked by`, scope paths, and falsifiable acceptance criteria (`plan` evidence). For `XL`, freeze settled architecture seams in an ADR and hand off cleanly between batches.
3. **Per-Ticket Frontier (`execute` -> `verify` -> `review` -> `land`):**
   - Pick only unblocked tickets; `"$STAGE" enter execute --ticket <ref>`. Optionally lock per-ticket `.jstack/scratch/task-contract.md` via `"$STAGE" contract lock`.
   - Implement slice + tests in main session; commit on ticket branch.
   - `"$STAGE" enter verify`: prefer **2 independent fresh-context verifiers** blinded to author checks and each other. If delegation cannot start, run acceptance checks directly and label them `direct`. Preserve failed results and explicit independence requirements. On pass run `"$STAGE" verify -- <check_cmd>` and record context IDs or `direct` via `"$STAGE" evidence`.
   - `"$STAGE" enter review` -> resolve findings (`review finding`/`resolution`) -> `review complete`.
   - `"$STAGE" enter land` -> `"$STAGE" check-receipt` -> `land commit <SHA>` (+ remote push, ready PR, `land pr <URL>`, wait once for CI -> **PR-ready**; never merge unless prompt names that PR).
4. **Archive:** `"$STAGE" enter archive`. Update `GLOSSARY.md`/conflict-free `docs/adr/NNNN-slug.md` (no `INDEX.md`), `gbrain` only if `memory.gbrain=true`, `pending` for open PRs or close merged/local tickets with evidence, clean merged worktrees.
5. Finish: pipe a Markdown summary (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `"$STAGE" end --report-file -` via quoted heredoc, then output `route`'s finish summary.
