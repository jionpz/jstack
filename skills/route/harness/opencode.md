# pstack in OpenCode 2

OpenCode 2 equivalents for Cursor tools and fields. See `here.md` for the installed paths of `<pstack>` and `<matt>`. The current tool schema determines which fields are available.

## Tools

| Cursor | OpenCode 2 |
| --- | --- |
| `Task` | `subagent` |
| `AskQuestion` | `question`. A subagent may not have it, so ask in plain text there. |
| Open a todolist, or copy steps into the todolist tool | Use `todowrite` if the session offers it. It is off by default. |
| Run another pstack skill (`/name` or "the **name** skill") | `read` `<pstack>/skills/<name>/SKILL.md` (or `<matt>/skills/<category>/<name>/SKILL.md` for matt skills) and follow it. The `skill` tool does not list pstack or matt, because jstack installs them outside OpenCode's skill folders. |
| `Grep`, `Glob` | `grep`, `glob`. |

## Subagent fields

A subagent starts with an empty context, so put every path it needs in `prompt`. Nesting stops at two levels by default.

| Cursor | OpenCode 2 |
| --- | --- |
| `subagent_type: generalPurpose` | `agent: "general"` |
| `poteto-agent`, `comment-sicko` | `agent: "poteto-agent"`, `agent: "comment-sicko"`. |
| The `model:` line in `poteto-agent`'s file | jstack leaves it out of the installed copy, so the agent runs on the parent model unless you pass `model`. |
| `readonly: true` | `agent: "explore"` reads excerpts. Both `explore` and `general` retain `shell` access. |
| `readonly: false` | `agent: "general"` |
| `environment: "cloud"` | No equivalent field. A local worktree can isolate files. |
| `environment: "local"` | Omit. |
| `cloud_base_branch: <b>` | No separate field. The base branch can be specified in `prompt`. |
| `run_in_background: true` | Omit. Subagents always run in the background and report when they go idle. Do not poll. |
| `resume` | Pass the earlier `sessionID`. |
| `file_attachments` | List the paths in the brief. |

## Models

The `subagent` tool says to set `model` only when the user asks for one.

| Cursor | OpenCode 2 |
| --- | --- |
| `claude-<family>-<version>-<effort>[-fast]`, such as `claude-opus-5-5-xhigh` | `model: "<provider>/<model>#<effort>"`, with an ID that `opencode models` lists. Drop `-fast`. |
| A `gemini-*` or other non-Claude slug | The same form when `opencode models` lists it. Otherwise omit `model` and say so. |
| `auto` or `inherit-parent` | Omit `model`. |
| The `pstack-models.mdc` rule, `~/.cursor/rules/pstack-models.mdc` | OpenCode does not load Cursor rules. |
| A role value `<model> <effort>`, such as `opus high` | `<provider>/<model>#<effort>` when supported. |

## Paths

| Cursor | OpenCode 2 |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | `.opencode/skills/`, `~/.config/opencode/skills/`. OpenCode also reads `.claude/skills/` and `.agents/skills/` in both places. |
| `~/.cursor/plugins/`, `.cursor-plugin/plugin.json` | `<pstack>`. There is no plugin manifest. |
| `.cursor/rules/*.mdc`, always-applied rules | `AGENTS.md`, or `CLAUDE.md` in a folder that has no `AGENTS.md`. For every project, `~/.config/opencode/AGENTS.md`. |
| `https://github.com/cursor/plugins/blob/main/pstack/<path>` | `<pstack>/<path>` when that file exists. Read the local copy and never fetch it. Give the user the URL when they need a link. |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | There are no transcript files. `opencode session list --format json` lists sessions, and `opencode session export <id>` prints one. Read only this workspace's sessions. |

## Cursor-only features

| Cursor | OpenCode 2 |
| --- | --- |
| Cursor Automations: routines, `update_state` routine calls, `api2.cursor.sh/automations` webhooks, routine wakes, and `SendToUser` secret requests | No native equivalent. |
| Bugbot | Existing comments are available as PR review threads. |
| Cursor cloud agents | Local worktrees isolate files but do not supply a cloud runtime. |
| A built-in PR tool | Hosting platform CLI, if available. |
| Cursor built-ins and `cursor-team-kit`: `create-skill`, `/loop`, `/deslop`, `control-ui`, `control-cli` | No built-in equivalents. Check installed extensions. |
