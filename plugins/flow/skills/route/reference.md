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

`Tool profile` in `stages.md` references `tool-policy.json` (used by managed launchers via `./jstack tools`; see `docs/harness.md`). Never claim a profile is enforced unless the session was launched with it.

## Session tracking

- Prompt hooks provide context. The harness owns permissions and turn completion. Missing session ID disables tracking; continue the task and report checks directly.
- Delegated workers return results to the main session and must not run `stage.sh start`, `stage.sh end`, or `stage.sh evidence` to mutate parent state (`JSTACK_SUBAGENT_ID` is rejected). Keep main session responsible for recording results.

## Custom `stages_file`

When `.jstack/config.json` sets `stages_file`, the injected `仓库配置` line shows active values. Drop any stage from the path that the custom table omits (never call `stage.sh start` with an empty path). A `Question` stays read-only even if `investigate` is omitted.

## Short-Route `--recheck-size`

On XS/S paths with `execute,verify,land` in a Git checkout (Python 3.9+ and a `review` provider available), pass `--recheck-size` to `stage.sh start` before the first edit. Entering `verify` or `land` compares changes against the pre-edit baseline; crossing directory modules, changing >3 paths, or touching interface/hook/policy paths inserts `review` between `verify` and `land`. Update your todo list and run `review` before `land`. Report if automatic recheck is unavailable.

## Obligation Tracking, `verify.command`, and `ask`

- `end` checks the obligations in the selected path, including during clarification and planning on an unchanged tree. To pause, end the conversation and resume the run later. Investigation-only paths can close directly.
- `verify` and `review` receipts bind to the working tree snapshot; later code edits invalidate them and require re-running and re-recording.
- `land commit <SHA>` checks the commit exists in current `HEAD` history; with a remote, `land pr <PR URL>` checks the PR head ref matches `HEAD` and `land commit`.
- With `verify.command`, run `stage.sh verify` before landing (use `--retry` after transient failure). `status`, `gate`, and `end` read evidence without starting verification. Retry failed extra checks on the same tree with `stage.sh verify --retry -- <original command>`; an unrelated success leaves that failure visible.
- To pause for a human decision, record the question with `stage.sh ask "<question?>"` and ask it once. Continue independent work. Stage changes, ticket switches and prompts leave the queue intact. After an explicit user decision, the main session records only that item with `stage.sh answer "<exact question?>" "<decision>"` (headless: `stage.sh --run <run-id> answer ...`). Use `status` to check pending questions; `end` waits for all answers. Record a short, non-sensitive decision, not raw chat. This logs a decision, not an authorization.

An idempotent `start` retains the active run. A conflicting explicit ticket, size, repo, or missing requested recheck baseline is rejected. Use `enter execute --ticket <ref>` to switch tickets within an epic and `size` to resize an active task.

## Cross-Session Resume (`resume`)

Before `stage.sh start` on a known ticket in a new session, run `stage.sh resume --ticket <ref>`. Take over only after an explicit handoff or confirming the prior session exited. In the recorded worktree, inspect `git status`/HEAD, the tracker, and existing branches/PRs (do not duplicate PRs or re-close done tickets), then run:

```bash
stage.sh resume <run-id> --from-session <old-session> --ticket <current-ticket>
```

Takeover preserves `run-id`, marks prior gate evidence as historical, and rewinds to the earliest applicable gate if the prior stage was `verify` or later. Re-verify before advancing.

To resume in a **different linked worktree** of the same local Git repository, inspect the target checkout and explicitly select it:

```bash
stage.sh resume --repo <target-worktree> <run-id> --from-session <session-id> --ticket <current-ticket> --rebind-worktree
```

Pass the current session ID to rebind in place, or the old session ID to take over from another session. The target must contain the original task base in its HEAD history; a separate clone is not eligible even if its remote is identical. The scope baseline retains its original checkout, commit, and fingerprints. Ordinary verification uses the current worktree settings. Rebinding instead preserves a recorded `verify.command` and its effective `verify.timeout_s`; verifying changed settings in the source does not replace that snapshot. For an older run without the snapshot, it can reconstruct those settings only from a tracked config at the recorded start tree. If it cannot establish the required settings, it refuses the move. A malformed configuration observed before the original command could be recorded leaves that run ineligible for rebinding.

If the run recorded a signed contract policy, or still has an active source lock, lock the same contract file with the same original contract base in the target first. A session-bound lock cannot replace its original policy. If publishing a lock is interrupted after pinning it to the task, retry the same lock command. A repository-only lock operation can prepare a different checkout without changing the task's pin. Older runs cannot recover a removed contract that was never recorded.

A signed source receipt that explicitly attests to no configured command under the retained contract (or no lock when no contract was retained) does not establish a `verify.command` obligation. A trusted receipt issued before this binding, or belonging to another task binding, does not establish one either. An ambiguous legacy receipt or a configured command observed during the binding may still prevent a rebind when the original command is unknown. The verifier records signed observations outside the receipt cache: standalone observations are worktree-wide, and rebound task observations are specific to their binding. Even a cache hit records the observation. Rotating a receipt does not discard unresolved legacy command history. Verification reruns instead of reusing cached results with missing or different provenance.

Rebinding validates the target against the lock; it does not copy files or receipts. Source evidence becomes historical. The run gate rejects changes to the retained command, timeout, or contract policy. After every rebind, receipt-backed task gates require a receipt signed for that binding, even on return to a previously verified worktree. Only a failure matching the same binding, tree, and lock can supersede task success. Use `stage.sh verify` (or the task's `receipt` alias), then check the result in the task session or with `--run` and collect new review, landing, and archive evidence. A task's `check-receipt` always checks its bound verification worktree. Git pre-push remains repository-scoped: it checks the checkout and the tree being pushed, using the repository's latest success and matching failure, regardless of the selected task. An ordinary repository receipt can satisfy pre-push but cannot satisfy a rebound task. If a handoff was interrupted, retry the original command with the same source and destination sessions and arguments. The pending snapshot moves atomically from source to destination. It cannot be used as a fresh takeover source, and retrying finalizes cleanup and the resume event without changing the binding again—even if the old session has already been reused.

## Finish Report Publishing

Pass a Markdown excerpt containing `## 目标`, `## 状态`, `## 改动`, and `## 需要你处理` to `stage.sh end --report-file -` via a quoted heredoc. `stage.sh end` appends `## 验证` and `## 默认决定`, archives locally, and publishes to the registered GitHub issue, PR body summary section, or local Markdown ticket. If publishing fails, retry from any directory using the printed run ID: `./jstack report <run-id>`.

For a multi-ticket run, `ticket_results` records each named ticket's latest evidence and PRs. Retries, pre-resume attempts, and unnamed historical entries never grant current evidence. Reports select only the target's checks. Entries originating in another worktree remain in the local archive. Tracked Markdown tickets do not change on `end`; explicitly run `./jstack report <run-id>` to update them in the worktree.
