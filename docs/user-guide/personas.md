# Personas

A persona is a markdown file in `personas/` with YAML frontmatter. The frontmatter declares who the persona is and what role it fills; the body is the system prompt the agent runs under. Personas are loaded by `tui/library.py` and grouped by role for the F2 picker (`tui/picker.py`); each workflow's `required_roles` list filters the picker to only the roles that workflow needs.

## Frontmatter schema

From the `Persona` dataclass in `tui/library.py`:

```yaml
---
name: <persona-name>           # required; falls back to filename stem
role: <role-slot>              # required; e.g. researcher, writer, reviewer, planner, implementer, moderator, buddy
vendor: claude                 # required; see note below
description: <one-line blurb>  # shown in the F2 picker
model: <optional-model-id>     # optional
---
```

The body after the closing `---` is the system prompt. Files without frontmatter are skipped by `load_personas`. Personas are sorted by `(role, name)` for picker display, and the default persona-per-role mapping lives in `DEFAULT_PERSONAS` in `tui/library.py` (buddy, researcher, writer, reviewer, moderator, planner → `planner-code`, implementer).

Vendor note: every shipped persona is `vendor: claude`. A codex vendor branch exists in `tui/agents.py` (`run_codex`) but is not exercised by any current persona. Treat `claude` as the only supported value in practice. See [contributing/add-a-persona.md](../contributing/add-a-persona.md).

## F2 picker behavior

`PersonaPicker` in `tui/picker.py` opens with a `RadioSet` per role. The label shows `name  —  description`. The radio that matches the currently-active persona for that role starts pressed. Apply persists the new mapping to `~/.config/agent-loop/active.json`.

## Library

Two of these files have role names that look swapped if you skim the list. `planner.md` is `role: writer` — a generic analysis-to-plan persona reachable from the writer slot in the writer-editor flows. `planner-code.md` is `role: planner` — the persona `DEFAULT_PERSONAS` wires into the `planner` slot for `code-iter`. They serve different workflows; neither is the other's typo.

The 12 files currently under `personas/`, with their frontmatter `description:` line:

- `buddy.md` (role: buddy) — The user's personal buddy inside agent-loop. Same person across sessions, file-backed memory, mediates between human and the agent swarm.
- `code-reviewer.md` (role: reviewer) — Reads git diff (or changed files), catches bugs, missed tests, style breaks. Formative-only.
- `implementer.md` (role: implementer) — Claude-driven coder/editor. Reads the plan, modifies files in the workspace, runs verification if asked.
- `implementer-claude.md` (role: implementer) — Claude-driven coder/editor. Drop-in alternative to the codex implementer. Reads the plan, modifies files, runs verification.
- `moderator.md` (role: moderator) — Default moderator — reads handoffs, decides CONTINUE / CONVERGED / STUCK.
- `planner.md` (role: writer) — Converts analysis into a structured, actionable plan or todo list. Sharp, prioritized, no fluff.
- `planner-code.md` (role: planner) — Reads codebase, designs the change. Outputs a focused plan the implementer can follow.
- `researcher.md` (role: researcher) — Default researcher — owns facts, context, and substance. Reads workspace deeply.
- `reviewer.md` (role: reviewer) — Sharp structural + factual reviewer. Gives concrete feedback for the writer's next pass.
- `writer.md` (role: writer) — Default writer — sharp, human, no AI slop. Pulls voice from ~/.claude/CLAUDE.md.
- `writer-academic.md` (role: writer) — Academic voice for reports, papers, and methodology sections.
- `writer-danish.md` (role: writer) — Danish-English voice for ITU correspondence, personal emails, semi-formal text.

TODO: `implementer-claude.md` duplicates `implementer.md`. Both files declare `role: implementer` and ship near-identical bodies. The duplication predates the migration to a Claude-only implementer; once nothing references `implementer-claude` by name, fold it back into `implementer.md` and delete the file. Listed here for now because both files load.
