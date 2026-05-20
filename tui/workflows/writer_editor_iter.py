"""writer-editor-iter workflow: research → (write → review)×N until approve or max_iterations → moderator.

Reviewer (a new role) decides 'approve' or 'request_changes' each iteration.
Writer revises based on reviewer feedback. Loop until reviewer approves or N iterations elapsed.

Then a final moderator pass for the session-level verdict.

Supports human-in-the-loop continuation between rounds.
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
    "name": "writer-editor-iter",
    "description": "Research → (write → review)×N. Reviewer gives feedback each pass; writer revises. Always does N passes.",
    "required_roles": ["researcher", "writer", "reviewer", "moderator"],
    "supports_iterations": True,
    "default_max_iterations": 3,
}


def _draft_task(workspace: Path, session_dir: Path, handoff_num: int, feedback: str | None) -> str:
    feedback_block = ""
    if feedback:
        feedback_block = (
            "HUMAN FEEDBACK on the previous round (highest priority):\n"
            f"---\n{feedback}\n---\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Explore there for context (CLAUDE.md, project files, notes). Use Glob/Grep/Read.\n\n"
        f"Brief: {session_dir}/brief.md\n\n"
        f"{feedback_block}"
        f"Write/update {session_dir}/draft.md. Substance and structure first.\n\n"
        f"Then write your handoff to {session_dir}/handoffs/{handoff_num:03d}_A1.json:\n\n"
        '{\n'
        '  "from": "A1",\n'
        '  "status": "draft_ready",\n'
        '  "load_bearing": ["3-5 facts the writer must preserve"],\n'
        '  "notes": "context for the writer"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
    )


def _rewrite_task(
    workspace: Path,
    session_dir: Path,
    last_a1_hn: int,
    last_review_hn: int | None,
    out_hn: int,
    iteration: int,
    feedback: str | None,
) -> str:
    feedback_block = ""
    if feedback and iteration == 1:
        feedback_block = (
            "HUMAN FEEDBACK on the previous round (incorporate):\n"
            f"---\n{feedback}\n---\n\n"
        )
    review_block = ""
    if last_review_hn is not None:
        review_block = (
            f"REVIEWER FEEDBACK from the previous iteration is at "
            f"{session_dir}/handoffs/{last_review_hn:03d}_REVIEW.json. "
            "Read it FIRST. Address every item in the `feedback` list.\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "You may read context but DO NOT modify files outside the session dir.\n\n"
        f"{feedback_block}"
        f"{review_block}"
        "Files for this turn:\n"
        f"- {session_dir}/brief.md\n"
        f"- {session_dir}/draft.md (REWRITE THIS IN PLACE)\n"
        f"- {session_dir}/handoffs/{last_a1_hn:03d}_A1.json (load_bearing facts)\n\n"
        f"Iteration {iteration}. Rewrite {session_dir}/draft.md in your voice. "
        "Preserve load_bearing items. Cut slop. Sharpen prose. "
        "Address every reviewer feedback item (if any). Do NOT add facts.\n\n"
        f"After rewriting, write your handoff to {session_dir}/handoffs/{out_hn:03d}_A2.json:\n\n"
        '{\n'
        '  "from": "A2",\n'
        '  "status": "rewrite_done",\n'
        '  "iteration": ' f"{iteration}" ',\n'
        '  "changes": "one-line summary",\n'
        '  "addressed_feedback": ["which review items you addressed"],\n'
        '  "questions": "anything unclear, or empty"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
    )


def _review_task(
    workspace: Path,
    session_dir: Path,
    rewrite_hn: int,
    last_a1_hn: int,
    out_hn: int,
    iteration: int,
    max_iterations: int,
) -> str:
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Use Read/Glob/Grep to gather context — workspace CLAUDE.md, brief, draft, prior handoffs.\n\n"
        "Files for this turn:\n"
        f"- {session_dir}/brief.md\n"
        f"- {session_dir}/draft.md (the writer's latest)\n"
        f"- {session_dir}/handoffs/{last_a1_hn:03d}_A1.json (researcher load_bearing)\n"
        f"- {session_dir}/handoffs/{rewrite_hn:03d}_A2.json (writer's notes)\n\n"
        f"Pass {iteration} of {max_iterations}. You are NOT deciding when to stop — the workflow always runs the full {max_iterations} passes. "
        "Your job is concrete feedback for the next pass (or final notes if this is the last pass).\n\n"
        f"Write your handoff to {session_dir}/handoffs/{out_hn:03d}_REVIEW.json:\n\n"
        '{\n'
        '  "from": "REVIEW",\n'
        '  "status": "looks_good" | "needs_minor_polish" | "needs_major_revision",\n'
        '  "iteration": ' f"{iteration}" ',\n'
        '  "feedback": ["concrete item 1", "concrete item 2"],\n'
        '  "rationale": "one sentence"\n'
        '}\n\n'
        "status is informational only — it tells the human how this pass landed. Be honest. "
        "Do not output the JSON in your reply. Write it to the file."
    )


async def run(
    *,
    brief: str,
    workspace: Path,
    session_dir: Path,
    active_personas: dict[str, Persona],
    image_paths: list[Path] | None = None,
    max_iterations: int = 3,
    session_state: dict | None = None,
    feedback: str | None = None,
) -> AsyncIterator[Event]:
    researcher = active_personas.get("researcher")
    writer = active_personas.get("writer")
    reviewer = active_personas.get("reviewer")
    moderator = active_personas.get("moderator")
    if not (researcher and writer and reviewer and moderator):
        missing = [r for r in ("researcher", "writer", "reviewer", "moderator") if not active_personas.get(r)]
        yield SystemMsg(text=f"!!! missing persona for: {', '.join(missing)}")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    state = dict(session_state or {})
    a1_sid = state.get("a1_session_id") or str(uuid.uuid4())
    a1_is_first = "a1_session_id" not in state
    a2_sid = state.get("a2_session_id") or str(uuid.uuid4())
    a2_is_first = "a2_session_id" not in state
    reviewer_sid = state.get("reviewer_session_id") or str(uuid.uuid4())
    reviewer_is_first = "reviewer_session_id" not in state
    last_handoff = int(state.get("last_handoff_num", 0))
    round_num = int(state.get("round", 0)) + 1

    yield SystemMsg(text=f"round {round_num}  ·  workflow: writer-editor-iter  ·  iterations: {max_iterations}")
    yield SystemMsg(text=(
        f"agents: researcher={researcher.name}  ·  writer={writer.name}  ·  "
        f"reviewer={reviewer.name}  ·  moderator={moderator.name}"
    ))
    if feedback:
        yield SystemMsg(text=f"feedback for this round: {feedback[:120]}{'…' if len(feedback) > 120 else ''}")
    yield SystemMsg(text="")

    image_preamble = ""
    if image_paths:
        lines = ["Attached images (use Read on each before drafting):"]
        for p in image_paths:
            lines.append(f"  - {p}")
        image_preamble = "\n".join(lines) + "\n\n"

    # ---- Phase 1: A1 drafts (once per round) ------------------------------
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
        yield SystemMsg(text=f"!!! A1 did not write handoff — aborting")
        yield Done(session_dir=session_dir, verdict="STUCK: missing draft")
        return

    # ---- Iteration loop: writer → reviewer (always exactly N passes) -----
    # iterations is a target, not a cap. Reviewer is formative only — it
    # gives feedback that the next iteration's writer acts on. No early exit.
    last_a1_hn = draft_hn
    last_review_hn: int | None = None
    next_hn = draft_hn + 1
    last_review_status: str | None = None

    for iteration in range(1, max_iterations + 1):
        # writer rewrite
        rewrite_hn = next_hn
        next_hn += 1
        # Image preamble only on iteration 1 (and only if first time we've seen A2)
        a2_image_preamble = ""
        if image_paths and iteration == 1:
            lines = ["Attached images (use Read on each before rewriting):"]
            for p in image_paths:
                lines.append(f"  - {p}")
            a2_image_preamble = "\n".join(lines) + "\n\n"
        a2_is_first_now = a2_is_first and iteration == 1
        yield PhaseStart(label=f"A2 ({writer.name}) rewrites — pass {iteration}/{max_iterations}")
        async for ev in run_claude_streaming(
            agent_label="A2",
            session_id=a2_sid,
            is_first=a2_is_first_now,
            system_prompt=writer.body,
            user_msg=a2_image_preamble + _rewrite_task(workspace, session_dir, last_a1_hn, last_review_hn, rewrite_hn, iteration, feedback),
            workspace=workspace,
        ):
            yield ev
        # After the first A2 call this round, subsequent passes resume the session.
        a2_is_first = False
        yield PhaseEnd(label=f"A2 rewrites pass {iteration}")

        if not (session_dir / "handoffs" / f"{rewrite_hn:03d}_A2.json").exists():
            yield SystemMsg(text=f"!!! A2 did not write handoff at pass {iteration} — aborting")
            yield Done(session_dir=session_dir, verdict=f"STUCK: missing rewrite pass {iteration}")
            return

        # reviewer — always runs. Feedback informs the next pass.
        review_hn = next_hn
        next_hn += 1
        yield PhaseStart(label=f"REVIEW ({reviewer.name}) — pass {iteration}/{max_iterations}")
        async for ev in run_claude_streaming(
            agent_label="REVIEW",
            session_id=reviewer_sid,
            is_first=reviewer_is_first,
            system_prompt=reviewer.body,
            user_msg=_review_task(workspace, session_dir, rewrite_hn, last_a1_hn, review_hn, iteration, max_iterations),
            workspace=workspace,
        ):
            yield ev
        yield PhaseEnd(label=f"REVIEW pass {iteration}")
        reviewer_is_first = False

        review_file = session_dir / "handoffs" / f"{review_hn:03d}_REVIEW.json"
        if not review_file.exists():
            yield SystemMsg(text=f"!!! reviewer did not write handoff at pass {iteration} — aborting")
            yield Done(session_dir=session_dir, verdict=f"STUCK: missing review pass {iteration}")
            return

        try:
            review_data = json.loads(review_file.read_text())
            last_review_status = (review_data.get("status") or "").lower() or None
        except (json.JSONDecodeError, OSError):
            last_review_status = None

        last_review_hn = review_hn

        if iteration < max_iterations:
            yield SystemMsg(text=f"Reviewer feedback recorded ({last_review_status or 'noted'}); writer will revise in next pass.")
        else:
            yield SystemMsg(text=f"All {max_iterations} passes complete. Final reviewer note: {last_review_status or 'noted'}.")

    # ---- Final moderator pass --------------------------------------------
    yield PhaseStart(label=f"Moderator ({moderator.name})")
    verdict = await run_moderator(
        session_dir=session_dir,
        system_prompt=moderator.body,
        workspace=workspace,
    )
    yield Verdict(text=verdict)
    yield PhaseEnd(label="Moderator")

    # state.json
    try:
        state_file = session_dir / "state.json"
        cur = json.loads(state_file.read_text()) if state_file.exists() else {}
        cur.update({
            "workflow": "writer-editor-iter",
            "a1_session_id": a1_sid,
            "a2_session_id": a2_sid,
            "reviewer_session_id": reviewer_sid,
            "last_handoff_num": next_hn - 1,
            "round": round_num,
            "iterations_done": max_iterations,
            "last_review_status": last_review_status,
            "status": "round_done",
            "verdict": verdict,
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
                session_dir.name, verdict, str(session_dir),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
    except Exception:
        pass

    yield Done(session_dir=session_dir, verdict=verdict)
