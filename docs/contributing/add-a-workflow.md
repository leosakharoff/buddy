# Add a workflow

A workflow is a Python module under `tui/workflows/`. It exports a `METADATA` dict and an `async def run(...)` coroutine, then gets registered in `tui/workflows/__init__.py`.

## Anatomy

Take any existing module — `tui/workflows/solo.py` is the smallest reference — and follow the same shape.

```python
# tui/workflows/my_workflow.py
from __future__ import annotations

import uuid
from pathlib import Path
from typing import AsyncIterator

from ..agents import run_claude_streaming
from ..events import Done, Event, PhaseEnd, PhaseStart, SystemMsg
from ..library import Persona


METADATA = {
    "name": "my-workflow",
    "description": "One line, shown in the F3 picker and the workflows page.",
    "required_roles": ["researcher"],
    "supports_iterations": False,
    "default_max_iterations": 1,
}


async def run(
    *,
    brief: str,
    workspace: Path,
    session_dir: Path,
    active_personas: dict[str, Persona],
    image_paths: list[Path] | None = None,
    max_iterations: int = 1,
    session_state: dict | None = None,
    feedback: str | None = None,
) -> AsyncIterator[Event]:
    agent = active_personas.get("researcher")
    if not agent:
        yield SystemMsg(text="!!! missing persona for researcher slot")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    sid = (session_state or {}).get("a1_session_id") or str(uuid.uuid4())
    is_first = not (session_state or {}).get("a1_session_id")

    # The dispatcher (tui/orchestrator.py) has already written the brief
    # to {session_dir}/brief.md before run() is invoked, so the agent reads
    # it from disk rather than receiving it inline — match the pattern in
    # tui/workflows/solo.py.
    yield PhaseStart(label=f"agent ({agent.name}) works")
    async for ev in run_claude_streaming(
        agent_label="A1",
        session_id=sid,
        is_first=is_first,
        system_prompt=agent.body,
        user_msg=(
            f"Your cwd is the workspace: {workspace}\n"
            f"Brief: {session_dir}/brief.md\n"
            f"Write your response to {session_dir}/draft.md."
        ),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="agent works")

    yield Done(session_dir=session_dir, verdict="done")
```

## METADATA fields

- `name` — the string the F3 picker shows and the key under `WORKFLOWS`. Use kebab-case.
- `description` — one short line. Appears in F3 and on the workflows page.
- `required_roles` — list of role slots the workflow needs. The F2 picker uses this to filter persona choices.
- `supports_iterations` — `True` if the run loops the writer/implementer + reviewer phase. Surfaces the iteration count input in the F3 picker.
- `default_max_iterations` — used when `supports_iterations` is `True` and the user hasn't picked a value.

## The run signature

The signature is fixed — the dispatcher calls workflows with these kwargs. Yield events from `tui/events.py`:

- `PhaseStart(label=...)` / `PhaseEnd(label=...)` to bracket each phase. The status bar uses the label as the spinner caption.
- `SystemMsg(text=...)` for any non-agent line on the canvas.
- `Verdict(text=...)` for the moderator's one-line verdict.
- `Done(session_dir=..., verdict=...)` to finish. Always yield exactly one `Done`.
- The agent events (`TextChunk`, `ToolCall`, `AgentDone`, `AgentError`) are yielded by `run_claude_streaming` itself — you pass them through.

`session_state` and `feedback` give you human-in-the-loop continuity: when the user types feedback after a round, the dispatcher invokes `run` again with the prior `state.json` and the new `feedback` string. Resume each agent's Claude session by reusing the stored `*_session_id` and passing `is_first=False`. Persist whatever you need (new session ids, `last_handoff_num`, `round`, `status`, `verdict`) back to `state.json` before yielding `Done`.

## Register the workflow

Edit `tui/workflows/__init__.py`:

```python
from . import chat, code_iter, my_workflow, solo, writer_editor, writer_editor_iter

WORKFLOWS: dict[str, dict[str, Any]] = {
    chat.METADATA["name"]: {**chat.METADATA, "run": chat.run},
    writer_editor.METADATA["name"]: {**writer_editor.METADATA, "run": writer_editor.run},
    writer_editor_iter.METADATA["name"]: {**writer_editor_iter.METADATA, "run": writer_editor_iter.run},
    code_iter.METADATA["name"]: {**code_iter.METADATA, "run": code_iter.run},
    solo.METADATA["name"]: {**solo.METADATA, "run": solo.run},
    my_workflow.METADATA["name"]: {**my_workflow.METADATA, "run": my_workflow.run},
}
```

Restart agent-loop. The workflow shows up in the F3 picker and is reachable from the buddy's launch-request mailbox (see [../architecture/receptionist.md](../architecture/receptionist.md)).
