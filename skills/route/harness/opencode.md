# pstack in OpenCode 2

pstack skills use Cursor names. In OpenCode 2, read this file once per session, then map each Cursor name in a skill with the tables below. `here.md` says where `<pstack>` is. If a Cursor field has no row, drop it and say so. Never pass a field or value the tool schema rejects.

Written from the OpenCode v2.6.7 source and verified on OpenCode 2. OpenCode 1 is not supported.

## Tools

| Cursor | OpenCode 2 |
| --- | --- |
| `Task` | `subagent` |
| `AskQuestion` | `question`. A subagent may not have it, so ask in plain text there. |
| Open a todolist, or copy steps into the todolist tool | Use `todowrite` if the session offers it. It is off by default. Otherwise keep the list in your reply and update it at each phase. |
| Run another pstack skill (`/name` or "the **name** skill") | `read` `<pstack>/skills/<name>/SKILL.md` (or `<matt>/skills/<category>/<name>/SKILL.md` for matt skills) and follow it. The `skill` tool does not list pstack or matt, because jstack installs them outside OpenCode's skill folders. |
| `Grep`, `Glob` | `grep`, `glob`. |

## Subagent fields

A subagent starts with an empty context, so put every path it needs in `prompt`. Nesting stops at two levels by default. A subagent that cannot start another one does the work itself and says so.

| Cursor | OpenCode 2 |
| --- | --- |
| `subagent_type: generalPurpose` | `agent: "general"` |
| `poteto-agent`, `comment-sicko` | `agent: "poteto-agent"`, `agent: "comment-sicko"`. |
| The `model:` line in `poteto-agent`'s file | jstack leaves it out of the installed copy, so the agent runs on the parent model unless you pass `model`. |
| `readonly: true` | To search, `agent: "explore"`. To review, `agent: "general"`, because `explore` reads excerpts only. Both keep `shell`, so the brief also says "do not edit files", and you check `git status` afterward. |
| `readonly: false` | `agent: "general"` |
| `environment: "cloud"` | Run `git worktree add` yourself, and give the worker that path. Name the branch or commit it holds. |
| `environment: "local"` | Omit. |
| `cloud_base_branch: <b>` | Create that worktree from `<b>`. |
| `run_in_background: true` | Omit. Subagents always run in the background and report when they go idle. Do not poll. |
| `resume` | Pass the earlier `sessionID`. |
| `file_attachments` | List the paths in the brief. |

## Models

The `subagent` tool says to set `model` only when the user asks for one. The model lines in `here.md` are that request, so pass them.

| Cursor | OpenCode 2 |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | `model: "<provider>/<model>#<effort>"`, with an ID that `opencode models` lists. Drop `-fast`. |
| A `gemini-*` or other non-Claude slug | The same form when `opencode models` lists it. Otherwise omit `model` and say so. |
| `auto` or `inherit-parent` | Omit `model`. |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | The model lines in `here.md`. |
| A role value `<model> <effort>`, such as `opus high` | `here.md` writes each value as `<provider>/<model>#<effort>`. Pass it unchanged. |

## setup-pstack

Write no rule file. Tell the user to edit `~/.config/jstack/config.json` and run `./jstack update`.

## Paths

| Cursor | OpenCode 2 |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.opencode/skills/`, `~/.config/opencode/skills/`. OpenCode also reads `.claude/skills/` and `.agents/skills/` in both places. |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `<pstack>`. There is no plugin manifest. |
| `.cursor/rules/*.mdc`, always-applied rules | `AGENTS.md`, or `CLAUDE.md` in a folder that has no `AGENTS.md`. For every project, `~/.config/opencode/AGENTS.md`. |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | `<pstack>/<path>` when that file exists. Read the local copy and never fetch it. Give the user the URL when they need a link. |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | There are no transcript files. `opencode session list --format json` lists sessions, and `opencode session export <id>` prints one. Read only this workspace's sessions. |

## Cursor-only features

OpenCode has no Cursor Automations, Bugbot, Cursor cloud agents, or built-in PR tool. When a step needs one, put one line in your reply, `Skipped in OpenCode: <step>. <reason>.`, then go on to the next step. Do not stop, ask, or retry. When a later step needs what the skipped step made, such as a URL or a key, leave a placeholder and name it in the line.

| Cursor | OpenCode 2 |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | Skip with the line. |
| Bugbot | Bugbot comments on a GitHub PR are ordinary review threads, so triage them with the forge command that the step gives. Skip a step that starts, waits for, or configures Bugbot when the PR has no Bugbot check or comment. |
| Cursor cloud agents | Use a worktree, as in Subagent fields. Skip a step that needs the cloud agent itself, such as its dashboard status or its own machine. |
| A built-in PR tool | Use the forge command that the step gives, such as `gh pr create`. That is not a skip, so write no line. |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | Not installed. Write `SKILL.md` directly, run the loop in the session, and use the repo's own lint, UI, and CLI tools. Skip a step that needs the built-in itself with the line. |
