# Fast-Path Protocol: Investigate (`Question`)

Scope: Read-only engineering investigation, "why"/"how" question, or PR-status check.
Stage path: `investigate`. Gate: Cite inspected evidence. Keep the investigation read-only.
From repo root use `$STAGE` (route's `stage.sh`, e.g. `.claude/skills/route/stage.sh` or `.agents/skills/route/stage.sh`). Honor harness decisions; don't ask twice. If tracking is off, report directly. No extra skill reads. Only after a user decision, record `"$STAGE" answer "<exact question?>" "<decision>"` for that question.

## Rules
1. Start: `"$STAGE" start --size Question investigate`.
2. Strict read-only: NEVER modify tracked files (`src/`, `bin/`, tests, configs), create commits, or open/merge PRs.
3. Trace the real code paths, tests, `git log`/`blame`, or `gh pr view` state (`path:line` citations). For motivation ("why") questions, check commit history and ADRs (`docs/adr/`).
4. If diagnostic command execution is helpful and read-only, run it on temp paths (or `"$STAGE" verify -- <readonly_cmd>` only when `.jstack/config.json` configures checks on a clean worktree) without leaving repo mutations.
5. Structure the answer cleanly:
   - Explanation: **Overview / Key Concepts / How It Works / Where Things Live (`path:line`) / Gotchas** (omit unused sections).
   - Decision/tradeoff question: concrete recommendation + compact tradeoffs table. If asked "are we sure?", give an honest verdict with evidence and push back if the premise is wrong.
6. Record `"$STAGE" evidence "<inspected files/commands> -> cited answer"`, pipe the summary to `"$STAGE" end --report-file -`, and reply with the cited answer + finish block (`状态：已回答`).

Constraints: Keep workspace `git status` clean. Never claim a command ran unless observed in this session.
