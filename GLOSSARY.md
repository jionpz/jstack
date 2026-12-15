# jstack

jstack 是用户长期维护的 AI 开发工作流，以 `pstack`、`spec`、`flow` 三个插件发布。Claude Code 是主力 harness，同时支持 Pi、OMP、Codex、Cursor。

## Language

**harness**:
An agent client that discovers skills and runs the model loop; this repo targets Claude Code first and also supports Pi, OMP, Codex, and Cursor.
_Avoid_: client, IDE, environment

**stage**:
One fixed step of the jstack workflow (sizing, clarify, plan, investigate, execute, verify, review, land, archive), with a defined output and gate.
_Avoid_: phase, step

**provider**:
The skill or script currently bound to a stage; upstream skills are providers and can be swapped.
_Avoid_: backend, implementation

**launcher**:
The system that drives a jstack workflow and controls where it runs and which tools it can use. An interactive session and Keel are launchers.

**managed package**:
A versioned workflow definition that jstack exports for Keel to run.

**tool profile**:
A set of required and optional tool capabilities assigned to a workflow role.

**completion target**:
The delivery boundary declared for a managed run, such as a verified branch or a PR that meets the PR-ready gate.

**天问 (tianwen)**:
Keel's read-only reasoning role for independent checks in a managed run.

**gate**:
A condition a stage must meet before the workflow moves on, checked against recorded evidence. The harness decides when a turn ends.
_Avoid_: check, checkpoint

**gate model**:
The model layer used for short, high-leverage judgments at gates: clarification, breakdown, review conclusions.
_Avoid_: premium model, expensive model, Opus

**work model**:
The model layer used for execution, exploration, and verification; it needs long context and stable tool calls.
_Avoid_: bulk model, cheap model, fast model

**needs-human**:
A question only the user can settle, queued in the tracker while unblocked work continues.
_Avoid_: blocker, approval

**run report**:
The short end-of-task summary readable on a phone: goal, changes, evidence, defaults applied, and what needs the user.
_Avoid_: recap, log

**PR-ready**:
Where the flow stops on its own: the PR is open, verify and review passed, and CI is green on the verified head; merging is the user's click.
_Avoid_: finished, shipped

**done**:
The PR is merged and the after-merge archive (tickets closed, worktrees cleaned) has run.
_Avoid_: PR-ready, complete

**task ledger**:
The tracker, the single place where tickets, dependencies, and status live.
_Avoid_: task list, todo

**plugin**:
A distributable bundle of skills and agents named `pstack`, `spec`, or `flow`.
_Avoid_: package, extension

**skill**:
A directory containing `SKILL.md`, portable across harnesses.
_Avoid_: command, prompt

**entry skill**:
A user-invoked skill marked `disable-model-invocation: true`; route and the spec entry points are entry skills.
_Avoid_: command, slash command

**project scope**:
An installation that lives inside the repository (vendor tree, project settings, project skill links) and works without a user-level install.
_Avoid_: local install, per-repo mode

**vendor tree**:
`<repo>/.jstack/vendor/`: the complete plugin trees plus marketplace manifest a project-scope install runs from (by default hydrated read-only from the **CAS store** and excluded via git-common-dir info/exclude).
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
The upstream Claude Code pstack tree, vendored as-is from cursor/plugins and used for the Claude Code harness.
_Avoid_: Cursor tree, generated tree

**Cursor pstack tree**:
The pstack tree generated from the native Claude Code tree by `./jstack build`, used for the Cursor harness.
_Avoid_: native tree, source tree

**fast-path protocol**:
A self-contained workflow document compiled from **stage** **providers** so an interactive session loads one file for a common request mode instead of reading multiple **skills**.
_Avoid_: flat plugin, standalone skill

**contract lock**:
An out-of-workspace record that freezes a task's baseline revision, permitted file scope, and required verification checks before execution begins.
_Avoid_: workspace contract, prompt boundary

**tree receipt**:
A single-track verification record bound to the working-tree content digest (`HEAD` + index + working tree) rather than commit identity, enforced by `./jstack verify` and `pre-push` gates until tracked or untracked file contents change.
_Avoid_: exit-code log, commit receipt

**CAS store**:
The user-level content-addressed store holding immutable **plugin** trees indexed by content digest.
_Avoid_: global vendor, symlink cache

**hydration**:
Populating an untracked project **vendor tree** from the **CAS store** to match the repository's **lock file**.
_Avoid_: vendor commit, sync
