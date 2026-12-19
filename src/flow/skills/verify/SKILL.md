---
name: verify
description: Independent blind-verification guide for jstack. Probes real behavior on the actual surface in a fresh context without author reasoning or self-certification.
disable-model-invocation: true
---

# Verify

Verify the actual candidate against the acceptance criteria on its real surface (CLI, API, UI, or real tests)—separate from author testing. Static diff reading alone is never a pass.

1. **Pin the exact candidate**: Record `base`, `HEAD`, and any working-tree edits so the full change is checked, not just the last commit.
2. **Choose independence by risk**:
   - **XS** (1 module, `<= 3` files, no interface/schema/hooks/CI changes): check directly.
   - **S / M** (or clear local XS/S sub-ticket in an epic): 1 fresh-context verifier.
   - **L / XL** (or high-risk contract/interface change): 2 independent fresh-context verifiers blinded to author results and to each other.
3. **Blind the brief**: Give each verifier ONLY the original task/ticket, acceptance criteria, `base..HEAD` diff or worktree path, commands to run it, and repo constraints. Omit author reasoning, author test results, expected verdict, and the other verifier's report.
4. **Falsify on the real surface**: Drive the real CLI/API/UI to try to break each criterion. Leave the candidate unchanged. Return candidate SHA, context/model used, exact commands/actions, observed output, and verdict (`pass`, `fail`, or `blocked`).
5. **Fallback & failures**: If native delegation is absent or cannot start, run real acceptance checks directly, label the result `direct` (never count `direct` as independent), and disclose it. Any failure or disagreement returns to fixing; after 2 consecutive failures on the same check, stop guessing and investigate root cause first.
6. **Project verify command**: If `.jstack/config.json` configures `verify.command`, run it (or `jstack verify` when using the `pre-push` hook) on the exact final working tree. Any edit invalidates prior verification.
