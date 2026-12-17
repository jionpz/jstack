---
name: verify
description: "jstack's verify-stage provider. Verify a candidate on its real surface and report observed evidence. Route reads this file by path; do not model-invoke it."
disable-model-invocation: true
---

# Verify

<!-- jstack:protocol-brief -->
Probe real behavior against each criterion independently of author tests
<!-- /jstack:protocol-brief -->

## Interactive route

Verify the actual candidate against the acceptance criteria. Use a separate acceptance check after author testing. XS checks directly. Prefer one fresh verifier for S/M, two for L/XL (one for a low-risk local XS/S Epic sub-ticket unless two are required).

If native delegation is absent or fails to start, run the acceptance checks directly, label the evidence `direct`, and continue without asking for an installation. Retain any reports already received. Never count a direct run as independent, replace a failed result, or waive an explicit project requirement. If a necessary check cannot run, report the gap and continue independent work.

1. Capture the exact candidate: the base and head revisions, plus any working-tree changes. Include everything the ticket changed, not only the last commit.
2. When delegating, start a fresh context with the harness's native delegation tool. Do not fork or resume the main context. Use the harness's current model unless the user or harness explicitly provides a separate work model; never inherit a premium parent model just because that is the current model. Start two separate contexts when two reports are required. Say in the report which model actually ran.
3. Brief each verifier with only the original task or ticket, its acceptance criteria, the candidate diff or base/head, the worktree path, the commands needed to run it, and the applicable project constraints. Keep the author's reasoning, author check results, expected verdict, hidden checks, and the other verifier's report out of the brief.
4. Ask the verifier to drive the real CLI, API, or UI and try to falsify the acceptance criteria. It may use temporary data but must leave the candidate unchanged. The report must identify the candidate and context, the commands or surface actions, the observed results, and a `pass`, `fail`, or `blocked` verdict. Static inspection alone is not a pass.
5. Confirm the candidate still matches the one checked and that the required reports have distinct context IDs. Once they all pass, record each with `stage.sh evidence "<candidate> <context id>: <command> -> <observation>; verdict: pass"` in the `verify` stage. Use the absolute path to `stage.sh` alongside the active route provider, with the task repository as the working directory. If the project configures `verify.command` or active contract `required_checks`, also run `stage.sh verify` (or `./jstack verify`, alias `stage.sh receipt`) in the coordinating session for the same snapshot to issue the single-track `tree receipt`. A check failure or disagreement returns the task to execute. Missing required evidence leaves verification incomplete. For a changed candidate, enter verify again and use new contexts.
6. A diff alone cannot establish a pass. If the real surface cannot be run, report blocked and say what is missing.

## Managed ticket

When the launcher assigns the managed `verify` role with its own ticket and candidate, run the acceptance checks directly and return the evidence in the launcher's result format. Use the ticket, candidate, and observed checks as evidence. Ignore the author's summaries in the stage history when judging the candidate.

The launcher owns context isolation, model selection, and collecting independent results. When two verifiers are required, use a launcher that explicitly schedules and collects two reports. If the launcher only supports one result, report `blocked` with the missing capability. Each verifier reports its own result for the assigned candidate. Route's `stage.sh` bookkeeping applies to interactive sessions.
