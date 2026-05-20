# Add a persona

A persona is a markdown file in `personas/`. The YAML frontmatter declares identity and role; the body is the system prompt that Claude runs with. Personas are loaded once at TUI start by `load_personas` in `tui/library.py`.

## Template

```markdown
---
name: <persona-name>
role: <role-slot>
vendor: claude
description: One short line that shows up in the F2 picker.
---

You are the <role> in agent-loop. ...
(everything below the frontmatter becomes the system prompt)
```

## Frontmatter fields

- `name` — required. The label the F2 picker shows; also used by `~/.config/agent-loop/active.json` to identify the active persona for a role. Falls back to the filename stem if missing.
- `role` — required. The role slot the persona fills. Workflows declare their required roles in `METADATA["required_roles"]`; the F2 picker shows only personas whose role matches one of those slots. Roles currently wired into the default mapping (`DEFAULT_PERSONAS` in `tui/library.py`): `buddy`, `researcher`, `writer`, `reviewer`, `moderator`, `planner`, `implementer`.
- `vendor` — required. Use `claude`. The codex branch in `tui/agents.py` (`run_codex`) exists but is legacy — no shipped persona uses it. If you need a non-Claude agent, expect to wire vendor dispatch back into the workflow modules first.
- `description` — one short line. Appears next to the name in the F2 picker (`<name>  —  <description>`).
- `model` — optional. Pinned model id if your persona needs a specific one (e.g. `claude-opus-4`). Leave it off to use the dispatcher's default.

The body — everything after the closing `---` line — is fed verbatim to Claude as the system prompt. Mirror the structure of an existing persona for the same role; the writer-editor flow, for example, expects A1 to write a `load_bearing` list, and the persona prompt is what teaches the agent to do that.

## Wiring

You do not need to touch any Python to add a persona. Drop the file in `personas/`, restart agent-loop, and it shows up in F2 for the matching role. To make it the default for that role, either pick it once in F2 (the choice persists to `~/.config/agent-loop/active.json`) or edit `DEFAULT_PERSONAS` in `tui/library.py` and ship the change.

A scaffolding helper at `persona-builder.sh` interactively walks you through the frontmatter and opens an editor on the body — see the script for details.
