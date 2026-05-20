"""solo workflow: a single agent does the task in one call.

Uses the researcher persona slot (the most capable Claude agent in the default library)
to read the workspace, do the work, and write a draft.md. No handoff JSON required.

Supports continuation: subsequent rounds resume the same session_id and incorporate feedback.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import AsyncIterator

from ..agents import run_claude_streaming
from ..events import Done, Event, PhaseEnd, PhaseStart, SystemMsg
from ..library import Persona


METADATA = {
    "name": "solo",
    "description": "Single agent, single call. Reads the workspace, writes draft.md. Fastest path.",
    "required_roles": ["researcher"],
    "supports_iterations": False,
    "default_max_iterations": 1,
}


def _task(workspace: Path, session_dir: Path, feedback: str | None) -> str:
    feedback_block = ""
    if feedback:
        feedback_block = (
            "HUMAN FEEDBACK on the previous round (highest priority):\n"
            f"---\n{feedback}\n---\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Use Read/Glob/Grep/Bash to gather context as needed.\n\n"
        f"Brief: {session_dir}/brief.md\n\n"
        f"{feedback_block}"
        f"Write your response to {session_dir}/draft.md. Be sharp, concrete, no slop. "
        "If a list is appropriate, use one. If prose is better, use prose. "
        "No need to produce handoff JSON — this is a single-agent workflow."
    )


async def run(
    *,
    brief: str,
    workspace: Path,
    session_dir: Path,
    active_personas: dict[str, Persona],
    image_paths: list[Path] | None = None,
    max_iterations: int = 1,  # ignored
    session_state: dict | None = None,
    feedback: str | None = None,
) -> AsyncIterator[Event]:
    agent = active_personas.get("researcher")
    if not agent:
        yield SystemMsg(text="!!! missing persona for researcher slot")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    state = dict(session_state or {})
    sid = state.get("a1_session_id") or str(uuid.uuid4())
    is_first = "a1_session_id" not in state
    round_num = int(state.get("round", 0)) + 1

    yield SystemMsg(text=f"round {round_num}  ·  workflow: solo  ·  agent: {agent.name}")
    if feedback:
        yield SystemMsg(text=f"feedback for this round: {feedback[:120]}{'…' if len(feedback) > 120 else ''}")
    yield SystemMsg(text="")

    image_preamble = ""
    if image_paths:
        lines = ["Attached images (use Read on each before working):"]
        for p in image_paths:
            lines.append(f"  - {p}")
        image_preamble = "\n".join(lines) + "\n\n"

    yield PhaseStart(label=f"agent ({agent.name}) works" + (" [continuing]" if not is_first else ""))
    async for ev in run_claude_streaming(
        agent_label="A1",
        session_id=sid,
        is_first=is_first,
        system_prompt=agent.body,
        user_msg=image_preamble + _task(workspace, session_dir, feedback),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="agent works")

    # state.json
    try:
        state_file = session_dir / "state.json"
        cur = json.loads(state_file.read_text()) if state_file.exists() else {}
        cur.update({
            "workflow": "solo",
            "a1_session_id": sid,
            "round": round_num,
            "status": "round_done",
            "verdict": "SOLO_DONE",
        })
        state_file.write_text(json.dumps(cur, indent=2))
    except Exception:
        pass

    # notify
    try:
        lib = Path(__file__).resolve().parent.parent.parent / "lib" / "notify.sh"
        if lib.exists():
            await asyncio.create_subprocess_exec(
                str(lib),
                session_dir.name, "SOLO_DONE", str(session_dir),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
    except Exception:
        pass

    yield Done(session_dir=session_dir, verdict="done")
