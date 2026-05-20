# Receptionist

The buddy is the receptionist. It is the agent the TUI lands on at launch, the agent it returns to after every workflow ends, and the agent that decides which workflow runs next. Everything below is wired in `tui/workflows/chat.py` and `tui/app.py`.

## Pinned workspace

The chat workflow pins the agent's working directory to the agent-loop repo itself, not to whatever the user launched agent-loop from. From `chat.py`:

```python
AGENT_LOOP_ROOT = Path(__file__).resolve().parent.parent.parent
```

That resolves to `/home/leos/Dev/agent-loop`. The buddy invokes Claude with `workspace=AGENT_LOOP_ROOT`, so it can read its own personas and workflows and write into the memory directory at `~/.config/agent-loop/memory/`. The directory the user actually launched from is still passed through the prompt as `invoke_workspace` so the buddy knows the user's current project context — that's what populates the workspace field of any launch request the buddy writes.

## Persistent session id

```python
CHAT_STATE_FILE = CONFIG_DIR / "chat_state.json"
```

`_load_session_id()` reads `~/.config/agent-loop/chat_state.json`; if a `session_id` is present, the chat workflow calls Claude with `--resume <id>`. The conversation is one long thread that carries across every launch of agent-loop. First contact mints a new uuid and `_save_session_id` writes it back.

## Memory protocol

`MEMORY_DIR = CONFIG_DIR / "memory"`. The buddy is instructed (in `personas/buddy.md`) to read `MEMORY.md`, `user_profile.md`, and `session_log.md` on every launch and to update them as it learns things. The chat workflow's own job is just to make sure the directory exists (`MEMORY_DIR.mkdir(parents=True, exist_ok=True)`) and to surface the right prompt for first-contact, returning-user, debrief, and wrap-up turns.

## Wrap-up on Ctrl+Q

```python
WRAP_UP_SENTINEL = "__WRAP_UP__"
```

When the user hits Ctrl+Q in chat with any user activity this turn, `action_quit` in `tui/app.py` cancels the in-flight worker and submits a synthetic message `__WRAP_UP__<timestamp>` to the chat workflow. `chat.py` recognizes the sentinel and rewrites the prompt to a three-step close:

1. Create `~/.config/agent-loop/sessions/<timestamp>/summary.md` (≤ 200 words, first-person plural where natural).
2. Append one line to `~/.config/agent-loop/memory/session_log.md` in the form `- YYYY-MM-DD HH:MM — <one-line topic hook>`.
3. Say goodbye in one short sentence.

The whole wrap-up is bounded by a 30-second timeout (`asyncio.wait_for(self._run(wrap_msg, []), timeout=30.0)` in `_wrap_up_and_exit`). If Claude hangs, the TUI exits anyway. A second Ctrl+Q during wrap-up is the escape hatch — force exit.

## Debrief on /debrief

```python
DEBRIEF_SENTINEL = "__DEBRIEF__"
```

The companion to the wrap-up sentinel. Typing `/debrief` in chat (`tui/app.py:714` parses the slash command; `app.py:869` builds the payload) submits `__DEBRIEF__<absolute-session-dir>` to the chat workflow. `chat.py` recognizes the prefix and rewrites the prompt to tell the buddy to read the most-recent workflow session's `brief.md`, `draft.md`, `handoffs/*.json`, and `state.json`, then apply the debrief rubric from the buddy persona. The slash command only fires when `_last_workflow_session_dir` is set — that field is populated when a non-chat workflow finishes, so the first chat turn after any workflow run has something to point at.

## Launch requests

The buddy launches workflows by writing a JSON file the TUI polls. From `chat.py`:

```python
LAUNCH_REQUEST_FILE = CONFIG_DIR / "launch_request.json"
```

The TUI registers a poll on its event loop in `app.py`:

```python
self.set_interval(0.2, self._check_launch_request)
```

That's 200 ms — about five checks per second. `_check_launch_request` skips while a worker is in flight (so the buddy's current turn finishes first), reads the file, deletes it on every code path (so a malformed request can't loop-fire), and validates the payload. The expected shape:

```json
{
  "workflow": "writer-editor" | "writer-editor-iter" | "code-iter" | "solo",
  "brief": "<the brief for the agent swarm>",
  "max_iterations": 3,
  "workspace": "/optional/absolute/path"
}
```

`max_iterations` is clamped to `[1, 10]`. `workspace` is optional; when present and pointing at an existing directory, the TUI stashes the prior workspace in `_workspace_origin` and switches the workflow's workspace to the override. This matters for code-iter, where the implementer's sandbox is rooted at `workspace` — without the override, a code-iter run launched from `~/foo` cannot write into `~/bar`.

## Auto-revert to chat

When the dispatched workflow's `_run` coroutine ends, the TUI restores the prior workflow and workspace in the `finally` block:

```python
# in _run's finally
if self._workspace_origin is not None:
    self.workspace = self._workspace_origin
    self._workspace_origin = None
# ...workflow stashed in self._workflow_origin is similarly restored
```

The user lands back in chat with the buddy, who can immediately be asked `/debrief` to read the just-finished workflow's session and critique it. The most-recent non-chat session dir is remembered in `self._last_workflow_session_dir` for exactly this purpose.
