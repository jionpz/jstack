# Investigate (Question)
Run subcommands via `"$STAGE"` from repo root. Tracking off: report directly. After reply: `answer "<exact question?>" "<decision>"`.
Gates: investigate: Cite inspected evidence. Keep the investigation read-only

1. `"$STAGE" start --size Question investigate`. No tracked edits, commits or PR changes.
2. `pstack:poteto-mode`. Cite inspected code by path:line, decisions by commit/ADR or PR status by current head and checks. Run read-only probes in scratch space.
3. Record `evidence "<sources> -> <observations>"`. Answer the question, separating facts from inference. Pipe Markdown (`## 目标`, `## 状态`, `## 改动`, `## 需要你处理`) via quoted heredoc to `"$STAGE" end --report-file -`. Report gaps.
