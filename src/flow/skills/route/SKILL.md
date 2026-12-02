---
name: route
description: Entry point for software engineering work in a code repository. Use at the start of any task that would change code or answer a question about it, such as a feature, bug fix, refactor, migration, or investigation. It sizes the task and walks it through the jstack stages (clarify, plan, investigate, execute, verify, review, land, archive), handing each stage to its provider. Skip it for non-engineering requests, and skip it when the user has already invoked a pstack or spec entry skill directly.
argument-hint: "<task description>"
---

# Route

Drive every engineering task through [stages.md](stages.md) (single source of truth for outputs, gates, and providers). Read it now. The execute stage's provider is the only executor (`flow:execute` for one task/ticket; `pstack:poteto-mode` for multi-ticket or multi-day work). Spec output is input to it, never a second plan.

## 1. Locate the providers

Run `locate.sh` next to this file (`"${CLAUDE_SKILL_DIR}/locate.sh"` in Claude Code; replace `SKILL.md` with `locate.sh` elsewhere). It prints `provider<TAB>path`. Read each needed file (many have `disable-model-invocation: true`) and follow it with the task; resolve relative links from that file's directory. If a needed provider is missing, stop and tell the user; if off-path, continue and note the gap in the finish summary. See [reference.md](reference.md) for direct skill invocation syntax and `tool-policy.json` details (never claim a tool profile is enforced unless launched with it).

## 2. Size the task and pick the stage path

Decide from the request and a quick repo check; do not ask the user to size it.

| Size | Signals | Stage path |
|---|---|---|
| XS / S | One file or a few lines, a known bug, copy or config change | execute, verify, land, archive |
| M, clear | One module, behavior and boundaries are clear | execute, verify, review, land, archive |
| M, ambiguous | Two or more reasonable readings that change what gets built | clarify, execute, verify, review, land, archive |
| L | A new module, cross-module change, or several features | clarify, plan, then execute, verify, review, land for each ticket, then archive |
| XL | More than one session can hold, or many decisions are still unknown | plan with wayfinder, then L for each cleared area; handoff when the session must end |
| Question | An investigation, a "why" or "how does" question, or a PR-status request, at any size | investigate only. The cited answer or the PR state is the output |

The repo's `CLAUDE.md` or `.claude/rules/` overrides sizes, spec paths, and gates. State the size and path in one sentence, run `stage.sh start`, open a todo list (one item per stage naming its gate), and start immediately.

## 3. Walk the stages

Keep the task repo as cwd and invoke `stage.sh` by absolute path (`"${CLAUDE_SKILL_DIR}/stage.sh"` in Claude Code). Use `stage.sh --help` (backed by [commands.txt](commands.txt)) for full usage of `start`, `enter`, `size`, `evidence`, `verify`, `review`, `land`, `default`, `ask`, `end`, `show`, `resume`, `pending`, and `settled`. Read [reference.md](reference.md) for `--recheck-size` (pass on Git XS/S `execute,verify,land` paths before edits), cross-session `resume`, custom `stages_file`, `verify.command`, and gate-reporting nuances.

Walk stages in order; mark each done only when its gate passes:
- **clarify, plan.** Run spec providers (`to-spec` then `to-tickets` for L; `wayfinder` first for XL; `handoff` if session must end). Run `setup-matt-pocock-skills` only if `docs/agents/issue-tracker.md` is missing (fold setup questions into round 1 with recommended defaults).
- **investigate.** Produce a cited answer from inspected evidence; make no code changes or PRs.
- **execute.** Return committed candidate, run instructions, author checks, and self-review. Self-review satisfies `review` only if recorded via `stage.sh review` after entering `review`; otherwise run `flow:review`. Pass existing PR URLs to `land`.
- **verify.** Follow `flow:verify` (XS: direct checks; S/M: 1 fresh verifier; L: 2 independent fresh verifiers). Each report needs command, observation, and `pass`/`fail`/`blocked`. Record passing checks with `stage.sh evidence` (and `stage.sh verify` when `verify.command` is configured). Author checks do not count; failures return to `execute`.
- **review.** Default is `flow:review`. Run `pstack:interrogate` only for contested designs, permission/install wiring changes, or user request (`pstack:swarm` only when swarm review is needed). Record findings/resolutions and `review complete`.
- **land.** No remote: branch commits meet the gate. With remote: push, open/update PR with verification + default receipts, record `land commit <SHA>` + `land pr <URL>`, and wait once for required CI. Red CI returns to `execute`. Stop at **PR-ready** (never merge or enable auto-merge unless the user's current message names that PR).
- **archive.** Before merge: GLOSSARY.md, ADRs, gbrain, lessons (`stage.sh evidence`). After merge: close tickets with evidence and clean merged worktrees; while PR stays open, run `stage.sh pending "<PR URL> <left>"` and clear merged ones on future runs via `stage.sh settled <PR URL>`.
- **L frontier.** Start a ticket only when all blockers are closed; run `execute`–`land` per ticket and mark done after `verify`. Pass spec path, issue URL, ticket order, clarified decisions, and ADRs/GLOSSARY to `execute`.

## 4. Human checkpoints

Settle factual questions by inspecting/running tests; interrupt only for user decisions. Record non-trivial defaults with `stage.sh default "<decision> -> <why>"`.

1. **High-risk actions.** Destructive, irreversible, security-sensitive, or external-boundary actions (force-push, branch/data deletion, PR merge, credentials/permissions, publishing) wait for confirmation. Never bypass a denied action.
2. **Unsettled forks.** Ask only when evidence cannot settle a product/preference call and undoing is costly, readings change what gets built, or it reaches users/production; otherwise adopt and record your recommended default.
3. **Breakdowns.** Publish L/XL breakdowns without sign-off unless there is a costly ordering/scope disagreement or unsettled testing seam (ask together in one message).
4. **One round.** Label blocked tickets `needs-human`, keep working independent tickets, queue questions via `stage.sh ask "<question?>"`, and ask once numbered with recommended answers so "yes" accepts.

## 5. Finish

Pass a Markdown excerpt (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) to `stage.sh end --report-file -` via a quoted heredoc (retry failed publishes with `./jstack report <run-id>`). End with one phone-readable summary in this exact order:

```
目标：<one line>
状态：<PR-ready（<PR URL>，CI 通过，等你合并） / done（已合并、已归档） / 未完成（<missing gate/CI/question>） / 已回答>
改了什么：<tickets, commits, files; note any unmet stage>
验证：<commands run and observed output>
采用的默认决定：<every stage.sh default with reason; 无 if none>
需要你处理：<every queued question and needs-human ticket; 无 if none>
门禁：<prompt injection: observed/unobserved; Stop: actually observed/unverified; inactive if no session id; Workloop: unenforced>
```

Never report `PR-ready` without green CI on the inspected head, or `done` while a PR or after-merge archive is open.

## Never

- Never use Matt Pocock's `implement`, `implement-spec`, or `ask-matt`, even if installed.
- Never run `clarify` or `plan` for XS, S, or clear M work just to produce a spec.
- Never ask the user which command or workflow to run.
- Never guess a provider's path; every provider comes from `stages.md` via `locate.sh`.
- Never merge a PR or enable auto-merge unless the user's current message explicitly names that PR.
