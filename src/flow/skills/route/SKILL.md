---
name: route
description: Entry point for repository engineering tasks (features, bug fixes, refactors, reviews, investigations). Routes directly to native spec and pstack skills while enforcing independent verification and PR-ready delivery. Skip for chat or explicit other workflows (delivery boundary still applies).
argument-hint: "<task description>"
---

# Route

Choose the smallest path that meets repo rules. Use native `spec` and `pstack` skills directly—never wrap routine work in extra status commands or a second task ledger. Git (`git status`, `git diff`, `HEAD`), the issue tracker / PR, and CI are the single source of truth.

**Precedence (methods vs governance)**: Upstream `spec` and `pstack` skills supply **engineering methods**. The **harness** owns model choice, permissions, and turn completion (ignore hardcoded model slugs or `pstack-models.mdc` overrides). **JStack** owns user-interruption rules (Attention Protocol), verification tiers (`flow:verify`), and the PR-ready boundary—overriding extra approval loops in `spec` (`grilling`/`to-spec`/`to-tickets`), routine ceremony in `poteto-mode` (`n/a` throughput checklists, mandatory delegation on small work, automatic `arena`), and `shipping.md` auto-merge. For routine routed tasks, apply the matching `poteto-mode` playbook's method without forced ceremony; when the user explicitly requests `poteto-mode` or interactive grilling, follow the full native flow while still obeying harness and delivery boundaries.

## 1. Dispatch directly to native skills

Decide from the request and a quick code check; do not ask the user to size it. State the chosen approach in one sentence and begin.

### 1a. Missing decisions or artifacts (`spec` — pick only what is missing, not a fixed pipeline)

| Missing input | Native skill |
|---|---|
| Unresolved product/design forks | `spec:grilling` (`spec:grill-with-docs` if terms/ADRs also change) |
| Terminology, glossary, or ADR updates | `spec:domain-modeling` |
| External primary-source facts | `spec:research` |
| Empirical/UX fork settleable by a spike | `spec:prototype` or `pstack:poteto-mode` (`playbooks/prototype.md`) |
| Cross-session fog of major unknowns | `spec:wayfinder` (decision map *before* spec/tickets) |
| Durable formal spec needed | `spec:to-spec` (skip when conversation/plan suffices) |
| Multi-ticket slices / expand–contract | `spec:to-tickets` directly from chat, plan, or spec (`spec:setup-matt-pocock-skills` only if tracker docs are missing) |
| Cross-session handoff | `spec:handoff` |

### 1b. Engineering execution, forensics & review (`pstack`)

| Task shape | Native skill / playbook | Verification & review |
|---|---|---|
| **Question / Investigation** | Read-only: `playbooks/investigation.md`, `pstack:why`, `pstack:how`, or `playbooks/runtime-forensics.md` (live/state anomalies). Cite `path:line` or commits. | No tracked edits, commits, or PR changes. |
| **XS** (`1` module, `<= 3` files, no boundary changes) | Smallest clean change on a task branch, inspect diff, run targeted real tests. | Direct real-surface check (`flow:verify`). |
| **Bug fix / Performance** | Bug → `playbooks/bug-fix.md` (reproduce on real surface, binary-search root cause, regression test via `pstack:tdd` when cheap). Perf → `playbooks/perf-issue.md` (baseline first). | Per `flow:verify` risk tier. |
| **Refactor** | `playbooks/refactoring.md` (pin behavior first, subtract before adding, prove equivalence). | `flow:verify` + diff review against behavior contract. |
| **Feature / Architecture / Multi-ticket** | Cross-module design → `pstack:architect` (compare 2 shapes; `pstack:blast-radius` for unclear impact; `pstack:arena` only for genuinely competing shapes). Build in small verified units (`playbooks/feature.md`; `pstack:figure-it-out` for unscripted migrations). Combine-test shared interfaces across tickets. | `flow:verify` + diff review against intent. |
| **Session resume / PR follow-up** | Resume prior trail → `playbooks/session-pickup.md`. Clear PR conflicts/threads/CI → `playbooks/babysit.md` (never auto-merge). | Re-verify inherited/updated candidate on real surface. |
| **Contested / High-risk design** | Challenge diff against intent; `pstack:interrogate` for proof-by-run adversarial review (`pstack:swarm` only when requested). | Every finding fixed or disproved with run evidence. |

Never use Matt's `implement`, `implement-spec`, or `ask-matt`. Prefer applicable project-local skills. If a skill is absent from the harness catalog (e.g. `--entry-mode minimal`, `disable-model-invocation: true`, or `allow_implicit_invocation: false`), non-invocable, or native skill loading is unavailable, read its `SKILL.md`/playbook directly under `.jstack/vendor/plugins/<plugin>/skills/` (for `spec`, under `engineering/` or `productivity/`).

## 2. Five non-negotiable guardrails

1. **Independent verification (`flow:verify` is single source of truth)**: Apply `flow:verify` tiers (`XS` direct; `S/M`, boundary paths, or local epic sub-ticket → 1 verifier; `L/XL` or high-risk contract/interface → 2 blinded verifiers). Brief verifiers with only criteria, `base..HEAD` diff, worktree path, and commands—never author reasoning or test summaries. Without delegation, verify directly and label `direct` (never independent). Never reuse stale green after edits/criteria changes, and avoid stacking redundant review passes. Run `.jstack/config.json` `verify.command` (or `jstack verify`) on the final candidate when set.
2. **Stop guessing after 2 consecutive failures**: After 2 consecutive failures on the same check, stop editing blindly; switch to root-cause investigation (`playbooks/investigation.md`, `bug-fix.md`, or `runtime-forensics.md`) with runtime evidence first.
3. **PR-ready delivery boundary (overrides `pstack` Shipping auto-merge)**: Commit verified small units on a task branch (Conventional Commits). With a remote, open or update one ready (non-draft) PR per `playbooks/opening-a-pr.md` (**What changed**, **Verification**, **Decisions**, **Risk**) and check required CI on the exact verified `HEAD`. Red or unfinished CI returns to fixing—never report PR-ready until green. **Never merge, enable auto-merge, or push to the default branch unless the user's current message explicitly names that PR or action.**
4. **Attention protocol (overrides upstream sign-off loops)**: Inspect code before asking. Adopt reversible defaults and report them in the summary. Interrupt once—with a recommendation—only for unresolved irreversible, product-facing, or public API/schema forks that evidence cannot settle (unless the user explicitly requested interactive grilling/review). Mark blocked tickets `needs-human` and advance independent work.
5. **Two-phase closeout (`flow:archive`)**: Maintain `GLOSSARY.md` and conflict-free ADRs (`docs/adr/NNNN-slug.md`) during work and check omissions **before** final verification so PR-ready heads stay verified. Skip `gbrain` unless `memory.gbrain=true`; never auto-open `jionpz/jstack` issues without explicit approval. After merge (verified via forge/Git), post evidence before closing tickets and safely prune clean merged worktrees.

## 3. Finish summary

End every task with a concise, mobile-readable summary:
- **Goal**: What the task aimed to achieve.
- **Status**: `PR-ready` (PR URL, head SHA, CI status), `done` (merged/local complete), or `in-progress` (exact gaps).
- **Changes**: Concrete user-facing changes and commits.
- **Verification**: Commands/actions run on the final candidate, observed results, and independent vs `direct`.
- **Defaults**: Reversible choices adopted on the user's behalf and how to change them.
- **Needs human**: Outstanding decisions or explicit merge approval (omit if none).
