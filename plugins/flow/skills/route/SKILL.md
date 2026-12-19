---
name: route
description: Entry point for repository engineering tasks (features, bug fixes, refactors, reviews, investigations). Routes directly to native spec and pstack skills while enforcing independent verification and PR-ready delivery. Skip for ordinary chat or when another workflow skill was explicitly invoked.
argument-hint: "<task description>"
---

# Route

Choose the smallest path that meets repo rules. Use native `spec` and `pstack` skills directly for engineering methods—never wrap routine work in extra status commands or a second task ledger. Git (`git status`, `git diff`, `HEAD`), the issue tracker / PR, and CI are the single source of truth. Follow harness permissions and let the harness own model choice and turn completion.

## 1. Size and dispatch directly to native skills

Decide from the request and a quick code check; do not ask the user to size it. State the chosen approach in one sentence and begin.

| Task shape | Default method (native skills) | Verification & review |
|---|---|---|
| **Question / Investigation** | Read-only. Use `pstack:poteto-mode` (`playbooks/investigation.md`), `pstack:why` (rationale), or `pstack:how` (trace). Cite exact `path:line` or commits. | No tracked edits, commits, or PR changes. |
| **XS / Clear S** (1 module, `<= 3` files, no API/schema/hooks/CI changes) | Make the smallest clean change on a task branch, inspect diff, run targeted real tests. | Direct real-surface check. |
| **Bug fix** | Follow `pstack:poteto-mode` (`playbooks/bug-fix.md`): reproduce on real surface first, binary-search root cause with runtime evidence, add failing regression test (`pstack:tdd` when cheap) before fix. | Independent verification (`flow:verify`) if S/M+ or boundary-touching. |
| **Refactor** | Follow `pstack:poteto-mode` (`playbooks/refactoring.md`): pin observable behavior first, subtract before adding, prove equivalence. | Independent verification (`flow:verify`) + diff review against behavior contract. |
| **Feature / Ambiguous M** | If requirements fork materially, clarify with `spec:grill-with-docs`; check unclear impact with `pstack:blast-radius`; build in small verified units (`pstack:poteto-mode` `playbooks/feature.md`). | Independent verification (`flow:verify`) + full diff review against intent. |
| **L / XL / Multi-ticket** | Clarify with `spec:grill-with-docs`, plan with `spec:to-spec` → `spec:to-tickets` (`spec:wayfinder` for XL sequencing, `spec:handoff` between sessions, `spec:setup-matt-pocock-skills` only if tracker docs are missing). For unscripted migrations use `pstack:figure-it-out`. Execute unblocked tickets and test combined behavior across shared interfaces. | 2 blinded verifiers (`flow:verify`, or 1 for a clear local XS/S sub-ticket) + diff review. |
| **Contested / High-risk design** | Challenge diff against intent; run `pstack:interrogate` for proof-by-run adversarial review (`pstack:swarm` only when requested). | Every finding fixed or dismissed with a concrete run-backed reason. |

Never use Matt's `implement`, `implement-spec`, or `ask-matt`. Prefer an applicable project-local skill when present. If a skill is not linked in the harness catalog (e.g. `--entry-mode minimal`), read it directly under `.jstack/vendor/plugins/<plugin>/skills/`.

## 2. Five non-negotiable guardrails

1. **Independent verification (no self-certification)**: Apply `flow:verify` for S/M/L work and any change that spans modules, edits `> 3` paths, or touches `.jstack/`, `.github/`, `openapi.*`, `api`, `public`, `schema(s)`, `hooks`, or `permissions`. Brief a fresh context with only the criteria, `base..HEAD` diff, worktree path, and commands—never author reasoning or test summaries. If native delegation is unavailable, run real-surface verification directly and label it `direct` (never count `direct` as independent). Never reuse old green results after code edits or criteria changes. When `.jstack/config.json` sets `verify.command`, run it (or `jstack verify` if installed) on the final candidate.
2. **Stop guessing after 2 consecutive failures**: If the same verification or test fails twice in a row, stop editing blindly. Switch to root-cause investigation (`pstack:poteto-mode` `playbooks/investigation.md` or `bug-fix.md`) and gather runtime evidence before modifying code again.
3. **PR-ready delivery boundary (overrides `pstack` Shipping auto-merge)**: Commit verified small units on a task branch (Conventional Commits). With a remote, open or update one ready (non-draft) PR following `pstack:poteto-mode` `playbooks/opening-a-pr.md` (with **What changed**, **Verification**, **Decisions**, and **Risk**) and check required CI once on the exact verified `HEAD`. Red or unfinished CI returns to fixing—never report PR-ready until CI is green on that head. **Never merge, enable auto-merge, or push to the default branch unless the user's current message explicitly names that PR or action.**
4. **Attention protocol**: Inspect code before asking. Adopt reversible defaults and list them with reasons in the finish summary. Interrupt once—with a clear recommendation—only for unresolved irreversible, product-facing, or public API/schema forks that evidence cannot settle. Mark blocked tickets `needs-human` and keep advancing independent work.
5. **Two-phase closeout (`flow:archive`)**: Before merge, keep `GLOSSARY.md` and conflict-free ADRs (`docs/adr/NNNN-slug.md`) current, skip `gbrain` unless `memory.gbrain=true`, and route durable lessons. After merge (verified via forge/Git, never from memory), post verification evidence before closing tickets and safely prune clean merged worktrees.

## 3. Finish summary

End every task with a concise, mobile-readable summary:
- **Goal**: What the task aimed to achieve.
- **Status**: `PR-ready` (with PR URL, head SHA, CI status), `done` (merged/local complete), or `in-progress` (with exact gaps).
- **Changes**: Concrete user-facing changes and commits.
- **Verification**: Commands/actions run on the final candidate, observed results, and whether verified independently or `direct`.
- **Defaults**: Reversible choices adopted on the user's behalf and how to change them.
- **Needs human**: Outstanding decisions or explicit merge approval (omit if none).
