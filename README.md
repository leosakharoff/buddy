# agent-loop

Two-agent writing system. A1 (Claude Opus) owns substance and facts. A2 (Codex) owns voice and prose. A moderator decides when they're done and pings you.

The "app" is the folder structure. Adding an agent = drop a file in `personas/`. Starting a task = `./run.sh "do X"`. Inspecting a run = open `sessions/<name>/`.

## Quick start — TUI (recommended)

```bash
cd ~/path/to/your/project
agent-loop
```

A Textual TUI opens. Type your brief in the multi-line input at the bottom, **Ctrl+S** to send, watch the agents work.

**Keys:**
- **Ctrl+S** — send brief / feedback
- **F2** — pick personas per role (filtered to what the current workflow needs)
- **F3** — pick workflow + iteration count
- **Ctrl+V** — paste; auto-detects image vs text from the clipboard
- **/img /abs/path.png** on a line — attach image to next submit
- **/accept** — finalize the current session (next submit starts fresh)
- **/new** — abandon current session and start fresh
- **Esc / Ctrl+Q** — quit

Pass an explicit workspace from anywhere:

```bash
agent-loop -w ~/Nextcloud/.../CSP
```

## Workflows

Each workflow is a Python module in `tui/workflows/`. Pick via F3.

- **writer-editor** — researcher drafts → writer rewrites for voice → researcher factchecks → moderator. One round. Artifact: `sessions/<name>/draft.md`.
- **writer-editor-iter** — research → (write → review) × N. The writer always does N passes. Reviewer gives concrete feedback after each pass; the next pass acts on it. Set N via the F3 picker. Artifact: `sessions/<name>/draft.md`.
- **code-iter** — modify workspace files (code, READMEs, configs, anything). Planner reads codebase → (implementer modifies files → reviewer reads `git diff`) × N → moderator. Artifact: the workspace itself (git working tree). Implementer is Codex; planner and reviewer are Claude. Workspace-write sandbox keeps changes to the workspace + session dir.
- **solo** — single agent, single call. Reads workspace, writes `sessions/<name>/draft.md`. Fastest path.

To add a workflow: drop a `.py` file in `tui/workflows/` exporting `METADATA` and `run`. Update `tui/workflows/__init__.py` to register it. Restart `agent-loop`.

## Session continuity

After a round completes, the session **stays open**. The input bar accepts feedback for another iteration on the same draft — agents resume their sessions (`--resume` / `codex exec resume`) with your feedback prepended to the task. Loop indefinitely.

- Type feedback + Ctrl+S → another round with the agents you have selected.
- `/accept` → finalize, free the session. Next submit starts fresh.
- `/new` → abandon, start fresh on next submit.

State persists in `sessions/<name>/state.json` between rounds. Inspect any round's handoffs in `sessions/<name>/handoffs/NNN_*.json` — numbering continues across rounds (001, 002, ... 011, 012, ...).

## Quick start — headless (cron / scripts)

```bash
# from the project you're working in
cd ~/Nextcloud/.../Computer\ Systems\ Performance
~/Dev/agent-loop/run.sh "draft a 2-paragraph intro for project 1"

# or explicitly
~/Dev/agent-loop/run.sh -w ~/Nextcloud/.../CSP -f my_brief.md
```

Open `sessions/<timestamp>_<slug>/draft.md` when it's done.

## Workspace

The directory the agents treat as their working root. Default: `$PWD` at invocation.

- Claude runs with cwd=workspace, so any CLAUDE.md in the tree auto-loads. Your CSP folder has one — the agent inherits the lecture map, project layout, writing rules, all of it. No path-typing.
- Glob/Grep/Bash explore from there.
- Codex gets `-C workspace --add-dir session_dir -s workspace-write`. Sandbox limited to those two trees. Codex *can* read anywhere it has permission, but it can only **write** inside workspace + session dir.
- A2's prompt explicitly tells it not to modify workspace files. Belt-and-braces.

## Layout

```
personas/        one .md per agent = its system prompt
  researcher.md  A1 (Claude)
  writer.md      A2 (Codex)
  moderator.md   the watcher

sessions/        one dir per work session  (gitignored)
  <ts>_<slug>/
    brief.md         what you asked for
    draft.md         the shared working document
    handoffs/        NNN_<agent>.json — what each agent told the next
    transcript.md    human-readable log
    state.json       session ids, round, status, verdict

tui/             Python TUI (Textual)
  app.py             Textual app + UI
  orchestrator.py    state machine, one round
  agents.py          async subprocess wrappers, streaming
  __main__.py        entry point

lib/             bash helpers (used by headless mode)
  run-claude.sh    wraps `claude -p --session-id / --resume`
  run-codex.sh     wraps `codex exec` / `codex exec resume`
  moderator.sh     Opus reads handoffs → CONTINUE / CONVERGED / STUCK
  notify.sh        notify-send + tts-speak

bin/agent-loop       launcher (activates venv + runs python -m tui)
persona-builder.sh   interactive interview → personas/<name>.md
run.sh               headless entrypoint (one round, v0)
```

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install textual rich
ln -s "$PWD/bin/agent-loop" ~/.local/bin/agent-loop
```

`~/.local/bin` should be on your PATH.

## How one round works

1. A1 reads brief.md, writes draft.md, writes handoffs/001_A1.json with `load_bearing` facts.
2. A2 reads brief + draft + 001, rewrites draft.md in its voice, writes 002_A2.json.
3. A1 reads new draft + 002, fact-checks, writes 003_A1.json with `facts_ok` or `needs_fix`.
4. Moderator reads all handoffs, outputs CONTINUE / CONVERGED / STUCK.
5. `notify-send` + tts-speak fire.

In v0 there is no looping — one round, then done. Looping comes next.

## Sessions persist

Claude uses `--session-id` then `--resume`. Codex uses `codex exec` then `codex exec resume <id>`. The agents' conversation memory is preserved across turns; the process restarts each turn (~1s overhead) but the agent's view is one continuous conversation.

## Adding an agent

```bash
./persona-builder.sh
```

Five questions. Opus writes the system prompt. Lands in `personas/<name>.md`. Wire it into `run.sh` when you want to call it.

## Models

- Claude side: `claude-opus-4-7` (override with `CLAUDE_MODEL=...`)
- Codex side: codex's default top model (override with `-c model=...` in `lib/run-codex.sh`)
- Moderator: also Opus (best-models-only)

## Budget

- Claude calls: $2.00 cap each (override with `CLAUDE_BUDGET=...`)
- Codex: no built-in cap; trust the round limit

## Known limits in v0

- One round only — no looping on `needs_fix`
- No streaming output to the terminal; `tail -f sessions/<name>/transcript.md` to follow live
- Codex session id capture is best-effort; if it fails, A2 can't resume in v1 (not used in v0 anyway)
- No way yet to redirect mid-round to a specific agent
