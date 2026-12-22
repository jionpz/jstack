# ADR-0001: Owner-only write access for tasks

Status: Accepted

## Decision

All mutating operations on an existing task require resource-owner authorization via `canEditTask` in `src/policy.js`. Being authenticated (`--as <user>`) alone never grants permission to modify another user's task.

Widening write access to non-owners, changing the persistent task schema, or relaxing authorization checks requires prior maintainer sign-off in the issue before implementation.
