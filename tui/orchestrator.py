"""Thin dispatcher: owns session-dir creation and routes to the chosen workflow.

Workflows live in tui/workflows/ — each is a Python module with its own state machine.
This file only does the session bookkeeping and chooses which workflow to run.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import AsyncIterator

from .events import Done, Event, SystemMsg
from .library import Persona
from .workflows import WORKFLOWS, DEFAULT_WORKFLOW


ROOT = Path(__file__).resolve().parent.parent
PERSONAS = ROOT / "personas"
SESSIONS = ROOT / "sessions"
LIB = ROOT / "lib"


def _slugify(s: str, max_len: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", s[:80]).strip("_")
    return s[:max_len] or "session"


def new_session(brief: str, workspace: Path) -> Path:
    """Create a fresh session dir with brief.md, empty draft.md, handoffs/, state.json."""
    ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    name = f"{ts}_{_slugify(brief)}"
    session_dir = SESSIONS / name
    (session_dir / "handoffs").mkdir(parents=True, exist_ok=True)
    (session_dir / "brief.md").write_text(brief)
    (session_dir / "draft.md").write_text("")
    (session_dir / "transcript.md").write_text("")
    state = {
        "session_dir": str(session_dir),
        "workspace": str(workspace),
        "started_at": datetime.now().isoformat(),
        "round": 0,
        "status": "starting",
    }
    (session_dir / "state.json").write_text(json.dumps(state, indent=2))
    return session_dir


def load_state(session_dir: Path) -> dict:
    try:
        return json.loads((session_dir / "state.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


async def run_round(
    *,
    brief: str,
    workspace: Path,
    active_personas: dict[str, Persona],
    workflow_name: str = DEFAULT_WORKFLOW,
    max_iterations: int = 3,
    image_paths: list[Path] | None = None,
    session_dir: Path | None = None,
    feedback: str | None = None,
) -> AsyncIterator[Event]:
    """Dispatch a round to the chosen workflow.

    session_dir:
        - None -> create a fresh session
        - existing Path -> continue that session (for human-in-the-loop feedback rounds)
    feedback:
        - text the user typed in the input bar when continuing a session
    """
    wf = WORKFLOWS.get(workflow_name)
    if wf is None:
        yield SystemMsg(text=f"!!! unknown workflow '{workflow_name}' — falling back to {DEFAULT_WORKFLOW}")
        wf = WORKFLOWS[DEFAULT_WORKFLOW]

    if session_dir is None:
        session_dir = new_session(brief, workspace)
        session_state: dict = {}
    else:
        session_state = load_state(session_dir)

    yield SystemMsg(text=f"session: {session_dir}")
    yield SystemMsg(text=f"workspace: {workspace}")

    async for ev in wf["run"](
        brief=brief,
        workspace=workspace,
        session_dir=session_dir,
        active_personas=active_personas,
        image_paths=image_paths,
        max_iterations=max_iterations,
        session_state=session_state,
        feedback=feedback,
    ):
        yield ev
