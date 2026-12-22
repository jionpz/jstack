---
name: verify
description: Independent blind-verification guide for jstack. Probes real behavior on the actual surface in a fresh context without author reasoning or self-certification.
disable-model-invocation: true
---

# Verify

Verify the actual candidate against the acceptance criteria on its real surface (CLI, API, UI, or real tests)—separate from author testing. Static diff reading alone is never a pass. This skill is the single source of truth for JStack verification tiers.

1. **Pin the exact candidate**: Record `base`, `HEAD`, and any working-tree edits so the full change is checked, not just the last commit.
2. **Choose independence by risk**:
   - **XS** (1 module, `<= 3` files, no boundary changes): verify directly on the real surface.
   - **S / M** (ordinary feature, bug fix, boundary-touching change, or a clear local XS/S sub-ticket in an epic): 1 fresh-context independent verifier covering real behavior and repo convention/ADR conflicts; for cross-module changes, include combined/integration verification across shared interfaces.
   - **L / XL** (or high-risk contract, interface, schema, data migration, or auth/permission change): 2 independent fresh-context verifiers blinded to author results and to each other, assigned **distinct proof duties** (e.g., primary acceptance & regression vs convention/ADR/boundary/failure-mode falsification) instead of duplicating the exact same pass.
   - **Boundary paths** (always at least 1 independent verifier): `.jstack/`, `.github/`, `openapi.*`, `api`, `public`, `schema(s)`, `hooks`, or `permissions`.
3. **Blind the brief**: Give each verifier ONLY the original task/ticket, acceptance criteria, `base..HEAD` diff or worktree path, commands to run it, and **repo constraints** (root `AGENTS.md`/`CLAUDE.md`, configured `domain_docs.conventions`, and relevant accepted ADRs under `domain_docs.adr`). Omit author reasoning, author test results, expected verdict, and any other verifier's report.
4. **Falsify on the real surface**: Drive the real CLI/API/UI to try to break each criterion and check for conflicts with repo conventions, auth/data-ownership rules, or accepted ADRs. **Fail or block verification if a ticket's criteria or implementation violates an active convention or accepted ADR** (unless superseding it is explicitly authorized). Leave the candidate unchanged. Return `Verdict: <pass|fail|blocked> | HEAD: <sha>`, context/model used, exact commands/actions, and observed output.
5. **Avoid redundant stacking**: Give each check a distinct duty—do not stack duplicate full-suite review passes on top of independent verification. Use `pstack:interrogate` only for contested or high-risk designs and `pstack:arena` only when genuinely competing shapes warrant a bakeoff.
6. **Fallback & failures**: If native delegation is absent or cannot start, run real acceptance checks directly, label the result `direct` (never count `direct` as independent), and disclose it. Any failure or disagreement returns to fixing; after 2 consecutive failures on the same check, stop guessing and investigate root cause first.
7. **Project verify command**: If `.jstack/config.json` configures `verify.command`, run it (or `jstack verify` when using the `pre-push` hook) on the exact final working tree. Any edit (including doc updates) invalidates prior verification.
