---
name: archive
description: "Two-phase closeout for jstack tasks. Before verification/PR-ready: check domain doc omissions; non-mutating pre-merge: optional gbrain write-back and lesson routing; after merge: close tickets with evidence and prune clean merged worktrees."
disable-model-invocation: true
---

# Archive

Close out work in two parts split by merge. Check merge state directly from the forge (`gh pr view <n> --json state,mergedAt`) or Git—never from memory or a local pending ledger. A repository with no remote runs both parts together.

- **Before final verification / PR-ready** (section 1): check for domain-doc or convention omissions *before* final verification so any tracked doc edits are covered by the verified candidate and CI (never mutate a verified PR-ready head without re-verifying).
- **Pre-merge, non-mutating** (sections 2, 3): optional `gbrain` write-back and durable lesson drafting once the candidate is ready.
- **After merge** (sections 4, 5): run only after confirming the PR is merged. Never merge a PR just to run this part.

Skip sections that do not apply and note why in one line.

## 1. Check domain doc omissions (during work / before final verification)

Maintain domain docs inline as decisions settle (per `spec:domain-modeling`), then run a quick omission check before final verification:
- New or changed domain term: update `domain_docs.glossary` (`GLOSSARY.md` by default).
- Decision with lasting consequences: add the next-numbered ADR under `domain_docs.adr` (`docs/adr/NNNN-slug.md`). Keep individual files conflict-free across branches—never maintain a centralized `docs/adr/INDEX.md`. Archive superseded ADRs into `archive/` when `jstack doctor` flags the active watermark.
- Project-specific durable convention (honor `domain_docs.conventions` and `domain_docs.conventions_mode`, default `write`):
  - `off`: skip convention write-back.
  - `propose`: never edit convention files inside a feature PR; list candidate conventions under the PR notes / finish summary for separate review.
  - `write`: if `domain_docs.conventions` points to an existing single `.md` file, update it in its existing format; if it points to an existing directory (`docs/agents/conventions/` by default), append to `<domain_docs.conventions>/<topic>.md`.
- Record only what this task settled. Do not restate code or ticket prose.

## 2. Optional gbrain write-back (pre-merge, opt-in)

`memory.gbrain` defaults to `false` (`.jstack/config.json` overrides `~/.jstack/config.json`). Check status with `python3 -IB <archive_dir>/gbrain_sink.py status`.

- **`false` or unset**: skip silently without calling gbrain MCP or dumping fallback pages.
- **`true`**: overwrite `project/<id>/state` with current project cognition; write decisions to `project/<id>/decisions/<topic>`, project lessons to `project/<id>/lessons/<topic>`, and cross-project knowledge to `knowledge/<domain>/<topic>`. Keep task lists out of gbrain (they belong in the tracker). Use gbrain MCP tools or `python3 -IB <archive_dir>/gbrain_sink.py write --slug <slug> --stdin`. If the write fails when enabled, print the exact page text in the report instead of dropping it silently.

## 3. Draft workflow-level lessons (pre-merge, non-mutating)

For durable `jstack` workflow improvements discovered during the task:
- **Default**: print a concise, sanitized issue draft in the finish report—**never auto-publish to `jionpz/jstack` from another repository** without explicit user approval (prevents leaking internal repo context).
- **When explicitly authorized by the user**: search `gh issue list --repo jionpz/jstack --state open --search "<keywords>"` first and open a new issue only if uncovered (at most 3 per task).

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
