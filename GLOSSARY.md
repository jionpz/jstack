# jstack

jstack 是面向个人按需安装与自足仓库协作的 AI 工程技能分发工具，以 `flow`、`spec`、`pstack` 三个插件发布（[ADR-0021](docs/adr/0021-self-contained-repo-and-personal-plugins.md)）。

## Language

**harness**:
An agent client that discovers skills and runs the model loop (`claude-code`, `pi`, `omp`, `cursor`, `codex`). OpenCode 2 uses plain repository `AGENTS.md` onboarding only.
_Avoid_: client, IDE, environment

**plugin**:
A distributable bundle of skills and agents named `flow`, `spec`, or `pstack`.
_Avoid_: package, extension

**skill**:
A directory containing `SKILL.md`, portable across harnesses.
_Avoid_: command, prompt

**self-contained repo**:
A repository whose root `AGENTS.md`, authoritative module links, accepted ADRs, counterexample tests, and remote review rules work without installing JStack.
_Avoid_: managed repo, dogfood repo

**personal install**:
Installing explicitly selected plugins (`flow`, `spec`, `pstack`) into a single user harness directory without touching business repos, model settings, permissions, or global instructions.
_Avoid_: project scope, vendor install

**release manifest**:
`plugins/release-manifest.json`: deterministic offline provenance listing each plugin's version, source commit/tree digest, patch SHA-256 digests, and built artifact tree hash.
_Avoid_: lock file, CAS store

**ownership receipt**:
A user-side digest file stored outside the installed plugin directory so `jstack uninstall` and upgrades remove only unmodified JStack-owned files.
_Avoid_: project lock, local state ledger

**needs-human**:
A question only the user can settle, queued in the tracker while unblocked work continues.
_Avoid_: blocker, approval

**finish summary**:
The short end-of-task summary readable on a phone: goal, status, changes, verification evidence, defaults applied, and what needs the user.
_Avoid_: recap, log

**PR-ready**:
Where autonomous work stops: the PR is open, verification and review passed, and required CI is green on the verified head; merging is the user's explicit decision.
_Avoid_: finished, shipped

**done**:
The PR is merged and the after-merge archive (tickets closed with evidence, task-created clean resources pruned) has run.
_Avoid_: PR-ready, complete

**task ledger**:
The issue tracker and PR/CI history—the single place where tickets, dependencies, and status live.
_Avoid_: local ledger, stage state

**adapter**:
The generic `agents.md` document that maps pstack's Cursor-native names to the running harness.
_Avoid_: shim, translator

**native pstack tree**:
The upstream Claude Code pstack tree, vendored as-is from `cursor/plugins` and used for Claude Code, Pi, OMP, and Codex.
_Avoid_: Cursor tree, generated tree

**Cursor pstack tree**:
The pstack tree generated from the native Claude Code tree by `./jstack build`, used for the Cursor harness.
_Avoid_: native tree, source tree
