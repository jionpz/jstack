---
name: archive
description: "Close out a jstack task in two parts: before merge, keep GLOSSARY.md and ADRs current, write back to gbrain, and route each lesson; after merge, close tickets with their evidence and clean merged worktrees. Invoked by flow:route at the archive stage; not for mid-task cleanup."
disable-model-invocation: true
---

# Archive

<!-- jstack:protocol-brief -->
Update changed terms or decisions and clean merged worktrees
<!-- /jstack:protocol-brief -->

The archive stage's provider. It has two parts, split by the merge:

- **Before merge** (sections 2, 3, 5): run in the session that did the work, once the task is PR-ready.
- **After merge** (sections 1, 4): run only when the PR is merged. Check with the forge (`gh pr view <n> --json state,mergedAt`), not from memory.

When the PR is still open, do the before-merge part, record it with `stage.sh evidence "<sections done and skipped>"` in the archive stage, then record what is owed with `stage.sh pending "<PR URL> <what is left>"` (for example `closes #74, worktree .claude/worktrees/x`) and report the task as PR-ready. Do not merge the PR to get to the second part. When route starts a later task and `stage.sh start` lists pending entries, or the user says a PR was merged, run the after-merge part for each merged PR and then `stage.sh settled <PR URL>`. A repo with no remote runs both parts together.

Skip a section that does not apply, and say which and why in the report.

## 1. Close the tickets (after merge)

Read `docs/agents/issue-tracker.md` for where tickets live. If the repo has `.jstack/config.json`, its `tracker` section wins: `type` (`github` or `local`), `local_dir`, and `label`. If both are missing, use the tracker the task actually used.

- **GitHub issues:** post the evidence with `gh issue comment <n> --repo <owner/repo> --body "<evidence>"`, then close with `gh issue close <n> --repo <owner/repo>`. Never use `gh issue close --comment`: on an already-closed issue it drops the comment and still exits 0 (`docs/agents/issue-tracker.md`). The evidence names the commits, the verification command, and what it showed.
- **Local markdown:** set `**Status:** done` in the ticket file and append an `## Evidence` section with the commit SHAs and the verification command and result.
- Close a ticket only when its own verification passed and its PR is merged. A ticket whose tests fail stays open, with one line saying what is missing. A ticket the merge already closed (`Closes #n`) needs only the evidence comment.
- Reference the PR or branch that carries the work.

## 2. Keep the domain docs current (before merge)

- A new or changed domain term: update the glossary at `domain_docs.glossary` (`GLOSSARY.md` by default) with the definition and what to avoid calling it. Follow `spec:domain-modeling` when it is on the locate list.
- A decision with lasting consequences: add the next-numbered ADR under `domain_docs.adr` (`docs/adr/` by default) with context, decision, and consequences. Keep individual `NNNN-slug.md` files conflict-free across parallel branches/worktrees—never create a centralized `docs/adr/INDEX.md`; archive superseded ADRs into `archive/` under `domain_docs.adr` when `jstack doctor` flags the active ADR watermark.
- Write only what this task actually settled. Do not restate code or restate the ticket.

## 3. Write back to gbrain (before merge, opt-in)

`memory.gbrain` defaults to `false` (repository `.jstack/config.json` overrides `${JSTACK_USER_CONFIG:-~/.jstack/config.json}`). Check status with `python3 -IB <archive_dir>/gbrain_sink.py status` (replacing `SKILL.md` with `gbrain_sink.py` in this file's path).

- **When `memory.gbrain` is `false` or unset:** skip this section cleanly without calling `gbrain` MCP or printing fallback page dumps. Record `gbrain skipped (memory.gbrain=false)` in the archive evidence and finish normally offline/without MCP.
- **When `memory.gbrain` is explicitly `true`:** follow the global memory rules:
  - `project/<id>/state` is the project cognition card: what the project is, where it stands, what is next. Overwrite it, do not append.
  - Decisions with their reasons go to `project/<id>/decisions/<topic>`; project-specific lessons go to `project/<id>/lessons/<topic>`; cross-project knowledge goes to `knowledge/<domain>/<topic>`.
  - Keep task lists, iteration status, and bug detail out of gbrain; they live in the tracker.
  - Use the gbrain MCP tools when the session has them (or `python3 -IB <archive_dir>/gbrain_sink.py write --slug <slug> --stdin`). Only when `memory.gbrain` is `true` and the write fails or no gbrain is available, print the exact page content in the report and say the write failed; never drop it silently.

## 4. Clean up worktrees (after merge)

Clean only worktrees this task created. With a remote, wait until the PR is merged and confirm `mergedAt` with the forge (`gh pr view <url> --json state,mergedAt,baseRefName,headRefName`) before touching anything. A repo with no remote has no PR to wait for; clean only after the branch commits are complete.

1. Use `git worktree list --porcelain` to get registered paths. Never infer or hand-type a worktree path.
2. Record the current worktree with `git rev-parse --show-toplevel`; never remove it. Also leave a worktree marked `locked`.
3. For each candidate, check `git -C <path> status --porcelain`. Any output, including untracked files, means leave it.
4. With a remote, run `git fetch origin`, then require the candidate's `HEAD` to be reachable from the PR's base branch with `git merge-base --is-ancestor <head> origin/<base>`. If that cannot be proved, leave it. Without a remote, require the branch to contain the task's completed commits.
5. Remove a clean, merged, unlocked worktree with `git worktree remove <path>` only. Do not use `--force`. If removal fails, leave it and report why. Run `git worktree prune` after a successful removal.

Report every removed worktree and every kept worktree with its reason. A worktree you cannot prove is safe stays.

## 5. Route each lesson (before merge)

A lesson is a correction, a trap, or a process change this task produced. For each one:

- **Project-specific** (coding conventions, local setup): append it to `<domain_docs.conventions>/<topic>.md` (`docs/agents/conventions/` by default) when the repo has that directory. If it does not, skip and say the repo has no conventions library yet.
- **Workflow-level** (jstack itself should change): search `gh issue list --repo jionpz/jstack --state open --search "<keywords>"` first. Open a new issue only when no open issue already covers it: `gh issue create --repo jionpz/jstack --title "<title>" --body "<what happened, what should change, evidence>"`. At most three per task; drop the rest with one line each.
- If `gh` is unavailable or the repo has no remote, print the issue text instead of creating it.

## 6. Report

One line per section: tickets closed and their ids, docs updated, gbrain pages written, worktrees removed or kept with the reason, lessons routed with issue numbers or paths, sections skipped with the reason. Name the after-merge part as done or as pending with its `stage.sh pending` entry.

## Never

- Never delete a worktree with uncommitted work, one in use, or the current session's.
- Never open a jstack issue before searching for an existing one.
- Never write evidence you did not see, and never close a ticket whose verification failed.
- Never merge a PR to make the after-merge part runnable; merging is the user's call.
