# State

Per-run artifacts live in the repo at `sessions/<timestamp>_<slug>/` (see [sessions.md](sessions.md)). The rest of agent-loop's state — the buddy's long-term memory, the persistent chat session id, picker defaults, and the launch-request mailbox — lives outside the repo, under the user's config and cache dirs.

## ~/.config/agent-loop/

```
~/.config/agent-loop/
  active.json              # persisted F2 / F3 picker selections
  chat_state.json          # persistent Claude session id for the chat workflow
  launch_request.json      # mailbox the buddy writes to to launch a workflow
  memory/
    MEMORY.md              # the buddy's notes — load-bearing context
    session_log.md         # one-line index of past sessions
    user_profile.md        # what the buddy knows about the user
    ...                    # additional buddy-managed notes
  sessions/
    <timestamp>/
      summary.md           # written by the buddy on wrap-up (Ctrl+Q)
```

`active.json` shape (read by `load_config` in `tui/library.py`; the `Persona` dataclass is at `tui/library.py:10-18`, the role-to-persona defaults at `tui/library.py:78` (`DEFAULT_PERSONAS`)):

```json
{
  "workflow": "chat",
  "max_iterations": 3,
  "personas": {
    "buddy": "buddy",
    "researcher": "researcher",
    "writer": "writer",
    "reviewer": "reviewer",
    "moderator": "moderator",
    "planner": "planner-code",
    "implementer": "implementer"
  }
}
```

`chat_state.json` carries `{"session_id": "<uuid>"}`. The id is created on first launch and reused forever — Claude's `--resume` is what gives the buddy continuity across sessions.

`launch_request.json` is the buddy → TUI mailbox. The buddy writes a JSON file there to launch a workflow; the TUI polls for it (see [receptionist.md](receptionist.md)), consumes it, switches workflow, and auto-reverts to chat when the workflow finishes.

The `sessions/` directory under `~/.config/agent-loop/` is distinct from the repo's `sessions/`. The config-dir sessions hold the buddy's wrap-up summaries written on Ctrl+Q; the repo-dir sessions hold each workflow run's brief, draft, and handoffs. They never overlap.

## ~/.cache/agent-loop/

```
~/.cache/agent-loop/
  clipboard/
    clip-<timestamp>.png   # written by Ctrl+V smart paste when wl-paste returns an image
```

Smart paste (`Ctrl+V`) shells out to `wl-paste -t image/png`. On a hit, the bytes land in `clipboard/clip-<timestamp>.png` and the TUI inserts a `[Image #N]` token into the input that resolves back to the file path at submit time. Text paste falls through to `wl-paste --no-newline`.
