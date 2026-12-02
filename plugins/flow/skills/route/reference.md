# Route Reference

Detailed mechanics for [SKILL.md](SKILL.md). Read the relevant section only when that mechanism applies.

## Subcommands (`stage.sh --help`)

All `stage.sh` subcommands live in [commands.txt](commands.txt) (single source for `stage.sh --help` and prompt injection).

## Direct Skill Invocation & Tool Profiles

| Harness | Direct invocation |
|---|---|
| Claude Code | `/flow:<name>`, `/pstack:<name>`, or `/spec:<name>` |
| Pi, OMP | `/skill:<name>` |
| Cursor | `/<name>` |
| Codex | `$flow:<name>`, `$pstack:<name>`, `$spec:<name>`, or `/skills` picker |

`Tool profile` in `stages.md` references `tool-policy.json` (used by managed launchers via `./jstack tools`; see `docs/harness/tools.md`). Never claim a profile is enforced unless the session was launched with it.

## Harness Gates & Reporting Honesty

- A session ID or hook config file alone never proves gates ran. Report prompt injection as `observed` only if `jstack 提示门禁注入：session=<id>` appeared in injected context for this session; otherwise `unobserved`.
- Report Stop as `observed` only if the harness actually enforced it; otherwise `unverified`. A missing session ID means tracking is inactive; Workloop must always be reported as `unenforced` (check `stage.sh show` yourself before ending).
- Delegated workers return results to the main session and must not run `stage.sh start`, `stage.sh end`, or `stage.sh evidence` to mutate parent state (`JSTACK_SUBAGENT_ID` is rejected). Keep main session responsible for recording results.

## Custom `stages_file`

When `.jstack/config.json` sets `stages_file`, the injected `仓库配置` line shows active values. Drop any stage from the path that the custom table omits (never call `stage.sh start` with an empty path). A `Question` stays read-only even if `investigate` is omitted.

## Short-Route `--recheck-size`

On XS/S paths with `execute,verify,land` in a Git checkout (Python 3.9+ and a `review` provider available), pass `--recheck-size` to `stage.sh start` before the first edit. Entering `verify` or `land` compares changes against the pre-edit baseline; crossing directory modules, changing >3 paths, or touching interface/hook/policy paths inserts `review` between `verify` and `land`. Update your todo list and run `review` before `land`. Report if automatic recheck is unavailable.

## Obligation Tracking, `verify.command`, and `ask`

- Once the working tree differs from `start_tree`, all downstream obligations (`verify`, `review`, `land`, `archive`) apply regardless of moving `stage.sh enter` backward or skipping stages.
- `verify` and `review` receipts bind to the working tree snapshot; later code edits invalidate them and require re-running and re-recording.
- `land commit <SHA>` checks the commit exists in current `HEAD` history; with a remote, `land pr <PR URL>` checks the PR head ref matches `HEAD` and `land commit`.
- With `verify.command`, run `stage.sh verify` before landing (use `--retry` after transient failure). Stop triggers the same verifier (waiting up to 4s before returning pending).
- To pause for a human decision, queue a concrete question with `stage.sh ask "<exact question?>"` and include it verbatim in your reply. Cursor cannot inspect the final reply and relies on the queued question alone; report that degradation. Never skip `verify` even if asked.

## Cross-Session Resume (`resume`)

Before `stage.sh start` on a known ticket in a new session, run `stage.sh resume --ticket <ref>`. Take over only after an explicit handoff or confirming the prior session exited. In the recorded worktree, inspect `git status`/HEAD, the tracker, and existing branches/PRs (do not duplicate PRs or re-close done tickets), then run:

```bash
stage.sh resume <run-id> --from-session <old-session> --ticket <current-ticket>
```

Takeover preserves `run-id` and prior receipts, marks older gate evidence as historical, and rewinds to `verify` if the prior stage was `verify` or later. Re-verify before advancing.

## Finish Report Publishing

Pass a Markdown excerpt containing `## 目标`, `## 状态`, `## 改动`, and `## 需要你处理` to `stage.sh end --report-file -` via a quoted heredoc. `stage.sh end` appends `## 验证` and `## 默认决定`, archives locally, and publishes to the registered GitHub issue, PR body summary section, or local Markdown ticket. If publishing fails, retry from any directory using the printed run ID: `./jstack report <run-id>`.
