---
name: verify
description: "jstack's verify-stage provider. Verify a candidate on its real surface with evidence from fresh contexts; XS may run direct checks. Route reads this file by path; do not model-invoke it."
disable-model-invocation: true
---

# Verify

You verify the candidate the execute stage handed back. Author checks are input to execution, not acceptance. Use the task size and the ticket's acceptance criteria.

- **XS:** run the project's required verification in this session. Use `verify.command` when the repo config provides it; otherwise run the smallest check that demonstrates the requested behavior.
- **S or M:** use one fresh verifier.
- **L, or a ticket on an L path:** use two independent fresh verifiers. Disagreement, one failure, or a blocked report means verification is incomplete.

## Interactive route

For S, M, and L, check the callable tools in this session first. In Pi, independent verification requires the `Agent` tool. If the delegation tool is absent or fails to start a fresh context, report `blocked`, name the missing tool, and leave verify pending. Never launch a verifier from the shell (including `pi -p` or another CLI), install a tool during verification, or record passing evidence from a substitute. A Pi project maintainer can enable the recommended extension with `--with-pi-recommended` and retry in a fresh session.

1. Capture the exact candidate: the base and head revisions, plus any working-tree changes. Include everything the ticket changed, not only the last commit.
2. Start a fresh context with the harness's native delegation tool. Do not fork or resume the main context. Use the harness's current model unless the user or harness explicitly provides a separate work model; never inherit a premium parent model just because that is the current model. Start two separate contexts when two reports are required. If a separate context cannot be started, report verification as blocked. Say in the report which model actually ran.
3. Brief each verifier with only the original task or ticket, its acceptance criteria, the candidate diff or base/head, the worktree path, the commands needed to run it, and the applicable project constraints. Keep the author's reasoning, author check results, expected verdict, hidden checks, and the other verifier's report out of the brief.
4. Ask the verifier to drive the real CLI, API, or UI and try to falsify the acceptance criteria. It may use temporary data but must leave the candidate unchanged. The report must identify the candidate and context, the commands or surface actions, the observed results, and a `pass`, `fail`, or `blocked` verdict. Static inspection alone is not a pass.
5. Confirm the candidate still matches the one checked and that the required reports have distinct context IDs. Once they all pass, record each with `stage.sh evidence "<candidate> <context id>: <command> -> <observation>; verdict: pass"` in the `verify` stage. Use the absolute path to `stage.sh` alongside the active route provider, with the task repository as the working directory. If the project configures `verify.command` or active contract `required_checks`, also run `stage.sh verify` (or `./jstack verify`, alias `stage.sh receipt`) in the coordinating session for the same snapshot to issue the single-track `tree receipt`. A check failure or disagreement returns the task to execute. Missing or blocked reports leave verify pending. For a changed candidate, enter verify again and use new contexts.
6. Never write a pass on the author's behalf and never turn the diff alone into verification evidence. If the real surface cannot be run, report blocked and say what is missing.

## Managed ticket

When the launcher assigns the managed `verify` role with its own ticket and candidate, run the acceptance checks directly and return the evidence in the launcher's result format. Use the ticket, candidate, and observed checks as evidence. Ignore the author's summaries in the stage history when judging the candidate.

The launcher owns context isolation, model selection, and collecting independent results. When two verifiers are required, use a launcher that explicitly schedules and collects two reports. If the launcher only supports one result, report `blocked` with the missing capability. Each verifier reports its own result for the assigned candidate. Route's `stage.sh` bookkeeping applies to interactive sessions.
