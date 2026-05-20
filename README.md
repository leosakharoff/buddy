# agent-loop

Two-agent writing system. A1 (Claude Opus) owns substance and facts. A2 (Codex) owns voice and prose. A moderator decides when they're done and pings you.

The "app" is the folder structure. Adding an agent = drop a file in `personas/`. Starting a task = `./run.sh "do X"`. Inspecting a run = open `sessions/<name>/`.

## Quick start

```bash
# from the project you're working in
cd ~/Nextcloud/.../Computer\ Systems\ Performance
~/Dev/agent-loop/run.sh "draft a 2-paragraph intro for project 1, framing CMP partitioning as a memory-hierarchy problem"

# or pass workspace explicitly from anywhere
~/Dev/agent-loop/run.sh -w ~/Nextcloud/.../CSP "draft project 1 intro"

# brief from a file
./run.sh -w ~/path/to/project -f my_brief.md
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

sessions/        one dir per work session
  <ts>_<slug>/
    brief.md         what you asked for
    draft.md         the shared working document
    handoffs/        NNN_<agent>.json — what each agent told the next
    transcript.md    human-readable log
    state.json       session ids, round, status, verdict

lib/             bash helpers
  run-claude.sh    wraps `claude -p --session-id / --resume`
  run-codex.sh     wraps `codex exec` / `codex exec resume`
  moderator.sh    Opus reads handoffs → CONTINUE / CONVERGED / STUCK
  notify.sh       notify-send + tts-speak

persona-builder.sh   interactive interview → personas/<name>.md
run.sh               main entrypoint (one round, v0)
```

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
