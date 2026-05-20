# agent-loop

A Textual TUI that drives small swarms of Claude (and Codex) agents at a project directory.

Open it inside a project. A persistent buddy persona greets you — same agent each launch, file-backed memory, remembers what you were doing last time. You describe what you want; the buddy either answers directly or launches a multi-agent workflow against the workspace. The artifact is either a `draft.md` or edits to the workspace itself; either way the session metadata (handoffs, transcript, state) lands under `sessions/<timestamp>_<slug>/`. When it finishes, you're back with the buddy.

Workflows are Python modules in `tui/workflows/`. Personas are markdown files with YAML frontmatter in `personas/` — twelve ship with the repo. Add either by dropping a file in the right directory and registering it; `docs/contributing/` has the steps.

## Install

Bash launcher + Python venv. No package on PyPI.

```bash
cd path/to/agent-loop
python3 -m venv .venv
.venv/bin/pip install textual rich
ln -s "$PWD/bin/agent-loop" ~/.local/bin/agent-loop
```

`~/.local/bin` needs to be on your `PATH`. The launcher resolves through symlinks, activates the venv, and runs `python -m tui` with the project dir on `PYTHONPATH`.

Claude Code and Codex must be installed and authenticated separately — agent-loop shells out to `claude` and `codex exec`.

## Run

```bash
cd ~/path/to/your/project
agent-loop
```

The workspace defaults to `$PWD`. Override with `-w /abs/path` or `AGENT_LOOP_WORKSPACE=/abs/path`.

You land in `chat` with the buddy. Tell it what you want done and it can launch any of the other workflows itself. Or hit **F3** and pick one by hand.

### Keys

- **Enter** — send. **Ctrl+S** is an alias for terminals that swallow Enter.
- **Shift+Enter** / **Ctrl+J** — newline inside the input.
- **F2** — pick personas per role, filtered to whatever roles the current workflow needs.
- **F3** — pick workflow and iteration count.
- **F4** — cycle per-agent panes (filter the canvas to one agent's stream).
- **Ctrl+V** — smart paste; auto-detects image vs text from the clipboard.
- **PageUp/PageDown**, **Ctrl+Home/Ctrl+End** — scroll the canvas.
- **Ctrl+Q** / **Esc** — quit. In chat the first press triggers a 30 s wrap-up that writes `summary.md` and appends to `session_log.md`; a second press exits immediately.

Full list at `docs/user-guide/keys.md`.

## Workflows

Five ship with the repo. Switch with **F3**.

- `chat` — talk to the buddy. Persistent session, file-backed memory, scopes tasks and launches the other workflows for you. Default at every launch.
- `writer-editor` — researcher drafts, writer rewrites for voice, researcher factchecks, moderator delivers a verdict. One round per submit. Artifact: `sessions/<…>/draft.md`.
- `writer-editor-iter` — research, then (write → review) × N. Reviewer leaves concrete feedback after each pass; the next pass acts on it. Always runs N passes (set N in F3). Artifact: `sessions/<…>/draft.md`.
- `code-iter` — modify files in the workspace itself. Planner reads the codebase, then (implementer edits files → reviewer reads `git diff`) × N, then moderator. Implementer is Codex inside a workspace-write sandbox; planner and reviewer are Claude. Artifact: the workspace (git working tree).
- `solo` — one agent, one call. Reads the workspace, writes `draft.md`. Fastest path when the multi-agent ceremony is overkill.

Each workflow declares its required roles in its `METADATA` dict. **F2** only shows persona choices that fit the current workflow.

## Sessions and memory

Two layers of state, both under `~/.config/agent-loop/`:

- **Buddy memory** — `chat_state.json` holds the long-lived Claude session id, so the buddy is the same agent across every launch. `memory/MEMORY.md` indexes per-topic memory files (user profile, projects, agent-loop prefs); `memory/session_log.md` is an append-only one-line-per-session log. The buddy reads these before its first response.
- **Launch requests** — when the buddy decides to run a workflow, it writes `launch_request.json` with `{workflow, brief, max_iterations}`. The TUI polls for the file, dispatches the workflow, and reverts to chat when it finishes. This is the v2 routing layer.

Per-workflow runs land in `sessions/<timestamp>_<slug>/` in the repo (gitignored):

```
brief.md         what you asked for
draft.md         the shared working document (writer-editor/iter, solo)
plan.md          planner's plan (code-iter)
handoffs/        NNN_<agent>.json — what each agent told the next
transcript.md    human-readable log
state.json       session ids, round, status, verdict
```

After a round the session stays open. Type follow-up feedback + Enter and the agents resume their sessions (`claude --resume`, `codex exec resume`) with your feedback prepended. `/accept` finalizes the session; `/new` abandons it; `/debrief` asks the buddy to read the most-recent workflow session and critique it.

## Docs

The full docs site lives in `docs/` and is served by mkdocs-material:

```bash
pip install -r requirements-docs.txt
mkdocs serve
```

Open `http://127.0.0.1:8000/`. Sections:

- `user-guide/` — keys, workflows, personas.
- `architecture/` — sessions, state, the receptionist (buddy-as-router) design.
- `contributing/` — adding a workflow, adding a persona.

If you just want to read flat, `docs/index.md` is the entry point.

## Status

Personal tool. The current shape — buddy that routes to workflows, twelve personas, five workflows, persistent memory in `~/.config/agent-loop/` — is the v2 layout. The two-agent A1/A2 framing in the old `run.sh` is legacy; the TUI doesn't use it. No release, no versioning, no support promise. Read the code if something surprises you.
