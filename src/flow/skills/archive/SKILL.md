---
name: archive
description: "Two-phase closeout for jstack tasks. Before merge: update GLOSSARY.md and ADRs, optionally write back to gbrain, and route durable lessons. After merge: close tickets with evidence and prune clean merged worktrees using Git and forge state."
disable-model-invocation: true
---

# Archive

Close out work in two parts split by merge. Check merge state directly from the forge (`gh pr view <n> --json state,mergedAt`) or Git—never from memory or a local pending ledger. A repository with no remote runs both parts together.

- **Before merge** (sections 1, 2, 3): run once the change is PR-ready.
- **After merge** (sections 4, 5): run only after confirming the PR is merged. Never merge a PR just to run this part.

Skip sections that do not apply and note why in one line.

## 1. Keep domain docs current (before merge)

- New or changed domain term: update `domain_docs.glossary` (`GLOSSARY.md` by default), following `spec:domain-modeling`.
- Decision with lasting consequences: add the next-numbered ADR under `domain_docs.adr` (`docs/adr/NNNN-slug.md`). Keep individual files conflict-free across branches—never maintain a centralized `docs/adr/INDEX.md`. Archive superseded ADRs into `archive/` when `jstack doctor` flags the active watermark.
- Record only what this task settled. Do not restate code or ticket prose.

## 2. Optional gbrain write-back (before merge, opt-in)

`memory.gbrain` defaults to `false` (`.jstack/config.json` overrides `~/.jstack/config.json`). Check status with `python3 -IB <archive_dir>/gbrain_sink.py status`.

- **`false` or unset**: skip silently without calling gbrain MCP or dumping fallback pages.
- **`true`**: overwrite `project/<id>/state` with current project cognition; write decisions to `project/<id>/decisions/<topic>`, project lessons to `project/<id>/lessons/<topic>`, and cross-project knowledge to `knowledge/<domain>/<topic>`. Keep task lists out of gbrain (they belong in the tracker). Use gbrain MCP tools or `python3 -IB <archive_dir>/gbrain_sink.py write --slug <slug> --stdin`. If the write fails when enabled, print the exact page text in the report instead of dropping it silently.

## 3. Route durable lessons (before merge)

For each durable correction, trap, or process improvement:
- **Project-specific**: append to `<domain_docs.conventions>/<topic>.md` (`docs/agents/conventions/` by default) if that directory exists.
- **Workflow-level** (`jstack` itself): search `gh issue list --repo jionpz/jstack --state open --search "<keywords>"` first; open a new issue only if uncovered (at most 3 per task). If `gh` is unavailable, print the issue text instead.

## 4. Close tickets with evidence (after merge)

Read `docs/agents/issue-tracker.md` (overridden by `.jstack/config.json` `tracker`).
- **GitHub issues**: post verification evidence (commits, commands, observed results, PR URL) via `gh issue comment <n> --repo <owner/repo> --body "<evidence>"`, then `gh issue close <n> --repo <owner/repo>`. Never rely on `gh issue close --comment` alone (it silently drops comments on already-closed issues).
- **Local markdown**: set `**Status:** done` and append an `## Evidence` section with commit SHAs and observed checks.
- Never close a ticket whose verification failed or whose PR is not merged.

## 5. Prune clean merged worktrees (after merge)

You may use `pstack:poteto-mode` (`playbooks/worktree-cleanup.md` / `worktree-audit.sh`) or follow these safety checks directly:
1. List registered worktrees with `git worktree list --porcelain`—never hand-type paths.
2. Never remove the current worktree (`git rev-parse --show-toplevel`), any `locked` worktree, or any worktree with `git -C <path> status --porcelain` output (including untracked files).
3. With a remote, run `git fetch origin` and require `git merge-base --is-ancestor <head> origin/<base>` before removing.
4. Remove only with `git worktree remove <path>` (never `--force`), then run `git worktree prune`. Report every removed and kept worktree with its reason.
