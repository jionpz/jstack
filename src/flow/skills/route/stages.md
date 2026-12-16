# jstack stages

The single source of truth for the jstack workflow (ADR-0002). Route walks these stages in order. `locate.sh` reads the Providers column, and `./jstack check` fails when a provider cannot be found. To swap a provider, change its cell. Nothing else names it.

The Tool profile column names a profile in `tool-policy.json`, next to this file. That file defines only roles, capabilities and harness mappings; it does not repeat the stage list. `./jstack tools export` reads both files and rejects an unknown profile, an unknown capability, a duplicate key or a row without a profile. Auxiliary roles such as tianwen have profiles but no row here: they are not stages.

Managed ticket marks the stages used in a Keel engineering package. `required` includes the stage and its first provider in table order. `-` leaves it out. See ADR-0008 for the launcher boundary.

Tier records the work and gate model layers as `work / gate`. Work uses `bulk`. A gate can use `bulk` or `premium`, or `-` when it has no separate model decision. These declarations feed managed exports and the harness adapter docs; they do not configure a model. The concrete model for each layer is chosen by the harness and its user.

A provider is written `` `<plugin>:<skill>` `` for the skill's `SKILL.md`, or `` `<plugin>:<skill>/<file>` `` for another file inside that skill's folder. `-` means the stage has no provider yet. A cell with several providers lists alternatives or conditional steps; route's SKILL.md says when each one runs.

## Stages

| Stage | Output | Gate | Providers | Tool profile | Managed ticket | Tier |
|---|---|---|---|---|---|---|
| size | One sentence naming the size and the stage path | None | `flow:route` | `router` | - | bulk / - |
| clarify | Settled decisions; GLOSSARY.md or ADR entries for terms and decisions that got resolved | Only a decision the evidence cannot settle reaches the user | `spec:grill-with-docs` | `analyst` | - | bulk / premium |
| plan | A spec and tickets in dependency order, published to the tracker | The spec and breakdown exist; user sign-off is required only for an unresolved high-risk disagreement (ADR-0004) | `spec:setup-matt-pocock-skills` `spec:to-spec` `spec:to-tickets` `spec:wayfinder` `spec:handoff` | `planner` | - | bulk / premium |
| investigate | A cited answer, explanation, recommendation, or current PR state | Cite inspected evidence. Keep the investigation read-only | `pstack:poteto-mode/playbooks/investigation.md` | `investigator` | - | bulk / - |
| execute | The change, committed in small verified units | None | `flow:execute` `pstack:poteto-mode` | `developer` | required | bulk / - |
| verify | Evidence that the candidate works on its real surface: the command or action and what it showed, with the verification method | Record observed results for the current candidate. Run configured checks explicitly before `stage.sh end` | `flow:verify` | `verifier` | required | bulk / - |
| review | A recorded review conclusion; every finding fixed or dismissed with a concrete reason | Record the conclusion and resolve findings. State when none were found | `flow:review` `pstack:interrogate` `pstack:swarm` | `reviewer` | required | bulk / premium |
| land | Commits on a branch; when the repo has a remote, a PR whose CI is green (PR-ready) | Merging requires the user’s explicit instruction. A PR with red or unfinished CI is not PR-ready | `flow:land` | `releaser` | required | bulk / - |
| archive | Before merge: GLOSSARY.md and ADRs current, gbrain written back, each lesson routed or dropped. After merge: tickets closed with their evidence, merged worktrees cleaned. While the PR is unmerged, the after-merge part is recorded with `stage.sh pending` | Record archive evidence before completion. Close tickets after merge with evidence. Keep dirty worktrees and account for each lesson | `flow:archive` | `archivist` | - | bulk / - |

Verify uses `flow:verify`. Interactive route checks XS directly and prefers one fresh context for S/M and two for L/XL (one for a low-risk local XS/S Epic sub-ticket unless two are required). When delegation is unavailable, run acceptance checks directly and label them `direct` (never count `direct` as independent). Explicit project and managed independence requirements still apply.

Review uses `flow:review` by default. A contested design or the user's explicit request triggers `pstack:interrogate`; use `pstack:swarm` when a swarm review is requested or needed for that contested design. These are additional review conditions; the recorded review conclusion is required on every path containing review.
