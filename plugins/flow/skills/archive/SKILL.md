---
name: archive
description: "High-value closeout guide. Captures durable regression tests, entry pointers, and settled decisions before final verification, and closes tickets/resources from verified facts after merge."
argument-hint: "[PR or issue reference]"
---

# Archive

Record only durable value—skip sections that do not apply with a one-line note. Check merge state directly from the forge (e.g. `gh pr view <n> --json state,mergedAt`) or Git, never from memory or a local ledger. Local-only repos without a remote run applicable closeout once local completion is verified.

## 1. Before final verification

Finish any tracked edits **before** final `flow:verify` so verified `PR-ready` heads are never mutated afterwards:

- **Reproducible defect or counterexample**: Prefer adding a minimal regression or counterexample test to the project's native test suite.
- **Repeatedly missed entry point**: Add a short pointer link in the nearest module doc or root `AGENTS.md`. Never copy or rewrite rules that already have an authoritative source.
- **Confirmed lasting architectural trade-off**: Record only decisions actually settled (e.g. an ADR or domain term where the project keeps them). Personal projects may update docs directly; team feature PRs **propose** convention or rule updates in PR notes by default and follow the repo's approval rules instead of rewriting active rules unapproved. Skip when no lasting trade-off occurred.

## 2. After verified merge

Never merge a PR just to run closeout:

- **Close linked tickets with evidence**: Post commit SHAs, verification commands, observed results, and PR URL to the project tracker before closing. On GitHub, post `gh issue comment <n>` explicitly before closing (because `gh issue close --comment` drops comments on already-closed issues). Never close tickets whose verification failed or whose PR is not merged.
- **Clean up only task-created, proven-safe resources**: Remove only clean, unlocked worktrees created for this task whose commits are verified ancestors of the merged target branch (`git worktree list --porcelain`, empty `git status --porcelain`, `git worktree remove <path>` without `--force`, then `git worktree prune`). Never touch the current worktree or user/sibling worktrees.

## 3. Memory and external boundary

Cross-project personal memory is managed solely by the user's own tools and authorization. `flow` ships no built-in memory writer, uploads no repository content, and never opens external issues without explicit user approval in the current message.
