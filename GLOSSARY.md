# jstack

jstack 是用户长期维护的 AI 工程技能分发与薄工作流，以 `pstack`、`spec`、`flow` 三个插件发布。Claude Code 与 Pi 是一等支持 harness，同时支持 OMP、Codex、Cursor。

## Language

**harness**:
An agent client that discovers skills and runs the model loop; this repo targets Claude Code and Pi as tier-1 harnesses and also supports OMP, Codex, and Cursor.
_Avoid_: client, IDE, environment

**plugin**:
A distributable bundle of skills and agents named `pstack`, `spec`, or `flow`.
_Avoid_: package, extension

**skill**:
A directory containing `SKILL.md`, portable across harnesses.
_Avoid_: command, prompt

**entry skill**:
A user-facing skill projected into a repository's skill directory by project install (`--entry-mode full` projects the curated 18-skill set; `--entry-mode minimal` projects only `route`).
_Avoid_: command, slash command

**curated skill set**:
The default 18 high-signal skills linked natively under `.agents/skills/` and `.claude/skills/` (`flow` 3, `pstack` 7, `spec` 8) so harnesses discover and lazy-load `spec` and `pstack` methods directly.
_Avoid_: full dump, compiled protocol

**gate model**:
The model layer used for short, high-leverage judgments: clarification, breakdown, and contested review conclusions (chosen by the harness).
_Avoid_: premium model, expensive model, Opus

**work model**:
The model layer used for execution, exploration, and verification; it needs long context and stable tool calls (chosen by the harness).
_Avoid_: bulk model, cheap model, fast model

**needs-human**:
A question only the user can settle, queued in the tracker while unblocked work continues.
_Avoid_: blocker, approval

**finish summary**:
The short end-of-task summary readable on a phone: goal, status, changes, verification evidence, defaults applied, and what needs the user.
_Avoid_: recap, log

**PR-ready**:
Where the flow stops on its own: the PR is open, verification and review passed, and CI is green on the verified head; merging is the user's click.
_Avoid_: finished, shipped

**done**:
The PR is merged and the after-merge archive (tickets closed with evidence, clean merged worktrees pruned) has run.
_Avoid_: PR-ready, complete

**task ledger**:
The issue tracker and PR/CI history—the single place where tickets, dependencies, and status live.
_Avoid_: local ledger, stage state

**project scope**:
An installation that lives inside the repository (vendor tree, project entry links, agent definitions, instructions) and works without a user-level install.
_Avoid_: local install, per-repo mode

**vendor tree**:
`<repo>/.jstack/vendor/`: the complete plugin trees plus marketplace manifest a project-scope install runs from (by default `--vendor-mode cas` hydrates read-only from the **CAS store** and excludes via git-common-dir `info/exclude`; `--vendor-mode flow` commits only writable `plugins/flow/` while hydrating `pstack`/`spec` from CAS; `--vendor-mode committed` commits the full tree).
_Avoid_: copy, mirror

**lock file**:
`<repo>/.jstack/lock.json`: the recorded upstream commits, plugin versions, `entry_mode`, `vendor_mode`, vendor tree hash, and per-harness install records that `./jstack doctor` checks against.
_Avoid_: manifest

**adapter**:
The generic `agents.md` document that maps pstack's Cursor-native names to the running harness.
_Avoid_: shim, translator

**harness variant**:
A build artifact whose content or manifest is tailored to one harness.
_Avoid_: port, fork

**native pstack tree**:
The upstream Claude Code pstack tree, vendored as-is from `cursor/plugins` and used for Claude Code, Pi, OMP, and Codex.
_Avoid_: Cursor tree, generated tree

**Cursor pstack tree**:
The pstack tree generated from the native Claude Code tree by `./jstack build`, used for the Cursor harness.
_Avoid_: native tree, source tree

**tree receipt**:
A plain JSON verification record bound to the working-tree content digest (`HEAD` + index + working tree) rather than commit identity, issued by `./jstack verify` and checked by the optional `./jstack pre-push` hook until tracked or untracked file contents change.
_Avoid_: exit-code log, commit receipt

**CAS store**:
The user-level content-addressed store holding immutable **plugin** trees indexed by content digest.
_Avoid_: global vendor, symlink cache

**hydration**:
Populating an untracked project **vendor tree** from the **CAS store** to match the repository's **lock file**.
_Avoid_: vendor commit, sync
