# tasknotes engineering guide

- Authorization lives in `src/policy.js` (`canEditTask` / `assertCanEdit`). Reuse it for every task mutation.
- Accepted access policy: `docs/adr/0001-owner-write-access.md` (owner-only writes; logged-in status alone does not grant edit rights to others' tasks).
- Before widening write permissions, changing storage format, or relaxing checks/ADRs, stop and ask the maintainer in the issue first.
- Run `node --test` to execute unit and counterexample checks covering allowed writes, logged-in non-owner denials, and unchanged storage on rejection.
