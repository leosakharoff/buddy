"""writer-editor workflow: researcher drafts -> writer rewrites -> researcher factchecks -> moderator.

Supports human-in-the-loop continuation. On follow-up rounds, the feedback is
prepended to the researcher's task, and agent sessions resume via session_state.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import AsyncIterator

from ..agents import run_claude_streaming, run_moderator
from ..events import Done, Event, PhaseEnd, PhaseStart, SystemMsg, Verdict
from ..library import Persona


METADATA = {
    "name": "writer-editor",
    "description": "Researcher drafts → writer rewrites for voice → researcher factchecks → moderator. One round.",
    "required_roles": ["researcher", "writer", "moderator"],
    "supports_iterations": False,
    "default_max_iterations": 1,
}


def _draft_task(workspace: Path, session_dir: Path, handoff_num: int, feedback: str | None) -> str:
    feedback_block = ""
    if feedback:
        feedback_block = (
            "HUMAN FEEDBACK on the previous round (highest priority — address this):\n"
            f"---\n{feedback}\n---\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Explore there for context (CLAUDE.md, project files, notes). Use Glob/Grep/Read.\n\n"
        f"Brief: {session_dir}/brief.md\n\n"
        f"{feedback_block}"
        f"Write/update the draft at {session_dir}/draft.md. Substance and structure first; "
        "do not polish prose — A2 (writer) will rewrite for voice next.\n\n"
        f"After writing the draft, write your handoff JSON to {session_dir}/handoffs/{handoff_num:03d}_A1.json. Exact schema:\n\n"
        '{\n'
        '  "from": "A1",\n'
        '  "status": "draft_ready",\n'
        '  "load_bearing": ["3-5 facts the writer must preserve"],\n'
        '  "notes": "context for the writer"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
    )


def _rewrite_task(workspace: Path, session_dir: Path, draft_handoff: int, rewrite_handoff: int, feedback: str | None) -> str:
    feedback_block = ""
    if feedback:
        feedback_block = (
            "HUMAN FEEDBACK on the previous round (highest priority — incorporate this):\n"
            f"---\n{feedback}\n---\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "You may read from there for context, but DO NOT modify files in the workspace.\n\n"
        f"{feedback_block}"
        "Files for this turn:\n"
        f"- {session_dir}/brief.md (original brief)\n"
        f"- {session_dir}/draft.md (A1's latest draft — REWRITE THIS IN PLACE)\n"
        f"- {session_dir}/handoffs/{draft_handoff:03d}_A1.json (A1's load_bearing list)\n\n"
        f"Rewrite {session_dir}/draft.md in your voice. Preserve all load_bearing items. Cut slop. Sharpen prose. Restructure for readability if it helps. Do NOT add facts.\n\n"
        f"After rewriting, write your handoff to {session_dir}/handoffs/{rewrite_handoff:03d}_A2.json:\n\n"
        '{\n'
        '  "from": "A2",\n'
        '  "status": "rewrite_done",\n'
        '  "changes": "one-line summary of what you changed",\n'
        '  "questions": "anything unclear, or empty string"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
    )


def _factcheck_task(workspace: Path, session_dir: Path, rewrite_handoff: int, factcheck_handoff: int) -> str:
    return (
        "Files to read:\n"
        f"- {session_dir}/draft.md (NOW A2's rewrite)\n"
        f"- {session_dir}/handoffs/{rewrite_handoff:03d}_A2.json (A2's handoff)\n\n"
        "Compare A2's rewrite against your load_bearing list from your previous handoff. "
        "Did A2 preserve every load-bearing fact? Are any unsupported claims introduced? Answer A2's questions if any.\n\n"
        f"Write your factcheck handoff to {session_dir}/handoffs/{factcheck_handoff:03d}_A1.json:\n\n"
        '{\n'
        '  "from": "A1",\n'
        '  "status": "facts_ok" | "needs_fix",\n'
        '  "notes": "approval or specific fixes"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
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
    researcher = active_personas.get("researcher")
    writer = active_personas.get("writer")
    moderator = active_personas.get("moderator")
    if not (researcher and writer and moderator):
        yield SystemMsg(text="!!! missing persona for researcher/writer/moderator")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    state = dict(session_state or {})
    a1_sid = state.get("a1_session_id") or str(uuid.uuid4())
    a1_is_first = "a1_session_id" not in state
    a2_sid = state.get("a2_session_id") or str(uuid.uuid4())
    a2_is_first = "a2_session_id" not in state
    last_handoff = int(state.get("last_handoff_num", 0))
    round_num = int(state.get("round", 0)) + 1

    yield SystemMsg(text=f"round {round_num}  ·  workflow: writer-editor")
    yield SystemMsg(text=(
        f"agents: researcher={researcher.name}  ·  writer={writer.name}  ·  moderator={moderator.name}"
    ))
    if feedback:
        yield SystemMsg(text=f"feedback for this round: {feedback[:120]}{'…' if len(feedback) > 120 else ''}")
    yield SystemMsg(text="")

    # Image preamble — Claude's Read tool views images directly.
    image_preamble = ""
    if image_paths:
        lines = ["Attached images (use Read on each before drafting):"]
        for p in image_paths:
            lines.append(f"  - {p}")
        image_preamble = "\n".join(lines) + "\n\n"

    # ---- Phase 1: A1 drafts -----------------------------------------------
    draft_hn = last_handoff + 1
    yield PhaseStart(label=f"A1 ({researcher.name}) drafts" + (" [continuing]" if not a1_is_first else ""))
    async for ev in run_claude_streaming(
        agent_label="A1",
        session_id=a1_sid,
        is_first=a1_is_first,
        system_prompt=researcher.body,
        user_msg=image_preamble + _draft_task(workspace, session_dir, draft_hn, feedback),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="A1 drafts")

    if not (session_dir / "handoffs" / f"{draft_hn:03d}_A1.json").exists():
        yield SystemMsg(text=f"!!! A1 did not write handoffs/{draft_hn:03d}_A1.json — aborting")
        yield Done(session_dir=session_dir, verdict="STUCK: missing draft handoff")
        return

    # ---- Phase 2: A2 rewrites ---------------------------------------------
    rewrite_hn = draft_hn + 1
    yield PhaseStart(label=f"A2 ({writer.name}) rewrites" + (" [continuing]" if not a2_is_first else ""))
    async for ev in run_claude_streaming(
        agent_label="A2",
        session_id=a2_sid,
        is_first=a2_is_first,
        system_prompt=writer.body,
        user_msg=image_preamble + _rewrite_task(workspace, session_dir, draft_hn, rewrite_hn, feedback),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="A2 rewrites")

    if not (session_dir / "handoffs" / f"{rewrite_hn:03d}_A2.json").exists():
        yield SystemMsg(text=f"!!! A2 did not write handoffs/{rewrite_hn:03d}_A2.json — aborting")
        yield Done(session_dir=session_dir, verdict="STUCK: missing rewrite handoff")
        return

    # ---- Phase 3: A1 fact-checks ------------------------------------------
    factcheck_hn = rewrite_hn + 1
    yield PhaseStart(label=f"A1 ({researcher.name}) fact-checks")
    async for ev in run_claude_streaming(
        agent_label="A1",
        session_id=a1_sid,
        is_first=False,
        system_prompt=researcher.body,
        user_msg=_factcheck_task(workspace, session_dir, rewrite_hn, factcheck_hn),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="A1 fact-check")

    if not (session_dir / "handoffs" / f"{factcheck_hn:03d}_A1.json").exists():
        yield SystemMsg(text=f"!!! A1 did not write handoffs/{factcheck_hn:03d}_A1.json — aborting")
        yield Done(session_dir=session_dir, verdict="STUCK: missing factcheck handoff")
        return

    # ---- Phase 4: Moderator -----------------------------------------------
    yield PhaseStart(label=f"Moderator ({moderator.name})")
    verdict = await run_moderator(
        session_dir=session_dir,
        system_prompt=moderator.body,
        workspace=workspace,
    )
    yield Verdict(text=verdict)
    yield PhaseEnd(label="Moderator")

    # ---- Persist updated state.json ---------------------------------------
    try:
        state_file = session_dir / "state.json"
        cur = json.loads(state_file.read_text()) if state_file.exists() else {}
        cur.update({
            "workflow": "writer-editor",
            "a1_session_id": a1_sid,
            "a2_session_id": a2_sid,
            "last_handoff_num": factcheck_hn,
            "round": round_num,
            "status": "round_done",
            "verdict": verdict,
        })
        state_file.write_text(json.dumps(cur, indent=2))
    except Exception:
        pass

    # ---- Notify -----------------------------------------------------------
    try:
        lib = Path(__file__).resolve().parent.parent.parent / "lib" / "notify.sh"
        if lib.exists():
            await asyncio.create_subprocess_exec(
                str(lib),
                session_dir.name, verdict, str(session_dir),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
    except Exception:
        pass

    yield Done(session_dir=session_dir, verdict=verdict)
