"""code-iter workflow: modify files in the workspace, iterate with reviewer feedback.

Same shape as writer-editor-iter but oriented at workspace files (code, docs, configs).
- Phase 1: planner reads workspace, writes plan.md
- Phase 2 (N passes): implementer modifies files; reviewer reads git diff + draft state
- Phase 3: moderator wraps up

The artifact is NOT draft.md — it's the workspace itself. Reviewer reads `git diff`
to see what changed. Iterations is a target, not a cap. Human-in-the-loop continuation
via the session-continuity layer.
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
    "name": "code-iter",
    "description": "Modify workspace files (code/docs/configs). Planner → (implementer → reviewer)×N. Reviewer reads git diff.",
    "required_roles": ["planner", "implementer", "reviewer", "moderator"],
    "supports_iterations": True,
    "default_max_iterations": 2,
}


def _plan_task(workspace: Path, session_dir: Path, plan_hn: int, feedback: str | None) -> str:
    fb = ""
    if feedback:
        fb = (
            "HUMAN FEEDBACK on the previous round (highest priority):\n"
            f"---\n{feedback}\n---\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Explore strategically. Read CLAUDE.md first (if any), then targeted Glob/Grep/Read on files relevant to the brief.\n\n"
        f"Brief: {session_dir}/brief.md\n\n"
        f"{fb}"
        f"Write your plan to {session_dir}/plan.md. Follow the structure from your persona instructions.\n\n"
        f"Then write a handoff JSON to {session_dir}/handoffs/{plan_hn:03d}_PLAN.json:\n\n"
        '{\n'
        '  "from": "PLAN",\n'
        '  "status": "plan_ready",\n'
        '  "files_to_modify": ["path/to/file.py", "..."],\n'
        '  "notes": "anything the implementer should know"\n'
        '}\n\n'
        "Do not output the JSON in your reply. Write it to the file."
    )


def _impl_task(
    workspace: Path,
    session_dir: Path,
    plan_hn: int,
    last_review_hn: int | None,
    out_hn: int,
    iteration: int,
    feedback: str | None,
) -> str:
    fb = ""
    if feedback and iteration == 1:
        fb = (
            "HUMAN FEEDBACK on the previous round (incorporate):\n"
            f"---\n{feedback}\n---\n\n"
        )
    review_block = ""
    if last_review_hn is not None:
        review_block = (
            f"REVIEWER FEEDBACK from previous pass: {session_dir}/handoffs/{last_review_hn:03d}_REVIEW.json — read it FIRST and address every item in `feedback`.\n\n"
        )
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "You are operating inside a workspace-write sandbox: you can modify files in the workspace and the session dir, nothing else.\n\n"
        f"{fb}"
        f"{review_block}"
        "Files for this turn:\n"
        f"- {session_dir}/brief.md (original brief)\n"
        f"- {session_dir}/plan.md (the planner's plan — your source of truth)\n"
        f"- {session_dir}/handoffs/{plan_hn:03d}_PLAN.json (planner's files_to_modify list)\n\n"
        f"Pass {iteration}. Make the changes to workspace files per plan.md (+ any reviewer feedback above). Run verification commands if the plan or reviewer asks for them.\n\n"
        f"After your changes, run `git status` and `git diff --stat` so the reviewer sees what changed. Then write your handoff to {session_dir}/handoffs/{out_hn:03d}_A2.json per your persona's schema."
    )


def _review_task(
    workspace: Path,
    session_dir: Path,
    plan_hn: int,
    impl_hn: int,
    out_hn: int,
    iteration: int,
    max_iterations: int,
) -> str:
    return (
        f"Your cwd is the workspace: {workspace}\n"
        "Use your Bash tool to run `git diff`, `git diff --stat`, and `git status` to see what the implementer just changed. Read the diffed files in context if you need to.\n\n"
        "Files for this turn:\n"
        f"- {session_dir}/brief.md\n"
        f"- {session_dir}/plan.md (what the implementer was supposed to do)\n"
        f"- {session_dir}/handoffs/{plan_hn:03d}_PLAN.json\n"
        f"- {session_dir}/handoffs/{impl_hn:03d}_A2.json (implementer's notes on this pass)\n\n"
        f"Pass {iteration} of {max_iterations}. You are NOT deciding when to stop — the workflow always runs all {max_iterations} passes. Give concrete feedback for the next pass (or final notes if this is the last pass).\n\n"
        f"Write your handoff to {session_dir}/handoffs/{out_hn:03d}_REVIEW.json per your persona's schema. status is informational only."
    )


async def run(
    *,
    brief: str,
    workspace: Path,
    session_dir: Path,
    active_personas: dict[str, Persona],
    image_paths: list[Path] | None = None,
    max_iterations: int = 2,
    session_state: dict | None = None,
    feedback: str | None = None,
) -> AsyncIterator[Event]:
    planner = active_personas.get("planner")
    implementer = active_personas.get("implementer")
    reviewer = active_personas.get("reviewer")
    moderator = active_personas.get("moderator")
    if not (planner and implementer and reviewer and moderator):
        missing = [r for r in ("planner", "implementer", "reviewer", "moderator") if not active_personas.get(r)]
        yield SystemMsg(text=f"!!! missing persona for: {', '.join(missing)}")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    state = dict(session_state or {})
    planner_sid = state.get("planner_session_id") or str(uuid.uuid4())
    planner_is_first = "planner_session_id" not in state
    impl_sid = state.get("impl_session_id") or str(uuid.uuid4())
    impl_is_first = "impl_session_id" not in state
    reviewer_sid = state.get("reviewer_session_id") or str(uuid.uuid4())
    reviewer_is_first = "reviewer_session_id" not in state
    last_handoff = int(state.get("last_handoff_num", 0))
    round_num = int(state.get("round", 0)) + 1

    yield SystemMsg(text=f"round {round_num}  ·  workflow: code-iter  ·  iterations: {max_iterations}")
    yield SystemMsg(text=(
        f"agents: planner={planner.name}  ·  implementer={implementer.name}  ·  "
        f"reviewer={reviewer.name}  ·  moderator={moderator.name}"
    ))
    if feedback:
        yield SystemMsg(text=f"feedback for this round: {feedback[:120]}{'…' if len(feedback) > 120 else ''}")
    yield SystemMsg(text="")

    # Quick check: is the workspace a git repo?
    is_git = (workspace / ".git").exists() or (workspace / ".git").is_file()
    if not is_git:
        yield SystemMsg(text="warning: workspace is not a git repo. Reviewer will fall back to reading files directly; you won't get diff-based review.")
        yield SystemMsg(text="")

    image_preamble = ""
    if image_paths:
        lines = ["Attached images (Read each before planning):"]
        for p in image_paths:
            lines.append(f"  - {p}")
        image_preamble = "\n".join(lines) + "\n\n"

    # ---- Phase 1: planner ------------------------------------------------
    plan_hn = last_handoff + 1
    yield PhaseStart(label=f"PLAN ({planner.name})" + (" [continuing]" if not planner_is_first else ""))
    async for ev in run_claude_streaming(
        agent_label="A1",  # use A1 color for planner
        session_id=planner_sid,
        is_first=planner_is_first,
        system_prompt=planner.body,
        user_msg=image_preamble + _plan_task(workspace, session_dir, plan_hn, feedback),
        workspace=workspace,
    ):
        yield ev
    yield PhaseEnd(label="PLAN")

    if not (session_dir / "handoffs" / f"{plan_hn:03d}_PLAN.json").exists():
        yield SystemMsg(text=f"!!! planner did not write handoff — aborting")
        yield Done(session_dir=session_dir, verdict="STUCK: missing plan")
        return

    # ---- Iteration loop: implementer → reviewer (always N passes) --------
    last_review_hn: int | None = None
    next_hn = plan_hn + 1
    last_review_status: str | None = None

    for iteration in range(1, max_iterations + 1):
        # implementer
        impl_hn = next_hn
        next_hn += 1
        impl_image_preamble = ""
        if image_paths and iteration == 1:
            lines = ["Attached images (Read each before implementing):"]
            for p in image_paths:
                lines.append(f"  - {p}")
            impl_image_preamble = "\n".join(lines) + "\n\n"
        impl_is_first_now = impl_is_first and iteration == 1
        yield PhaseStart(label=f"IMPL ({implementer.name}) — pass {iteration}/{max_iterations}")
        async for ev in run_claude_streaming(
            agent_label="A2",  # use A2 color for implementer
            session_id=impl_sid,
            is_first=impl_is_first_now,
            system_prompt=implementer.body,
            user_msg=impl_image_preamble + _impl_task(workspace, session_dir, plan_hn, last_review_hn, impl_hn, iteration, feedback),
            workspace=workspace,
        ):
            yield ev
        impl_is_first = False
        yield PhaseEnd(label=f"IMPL pass {iteration}")

        if not (session_dir / "handoffs" / f"{impl_hn:03d}_A2.json").exists():
            yield SystemMsg(text=f"!!! implementer did not write handoff at pass {iteration} — aborting")
            yield Done(session_dir=session_dir, verdict=f"STUCK: missing impl pass {iteration}")
            return

        # reviewer
        review_hn = next_hn
        next_hn += 1
        yield PhaseStart(label=f"REVIEW ({reviewer.name}) — pass {iteration}/{max_iterations}")
        async for ev in run_claude_streaming(
            agent_label="REVIEW",
            session_id=reviewer_sid,
            is_first=reviewer_is_first,
            system_prompt=reviewer.body,
            user_msg=_review_task(workspace, session_dir, plan_hn, impl_hn, review_hn, iteration, max_iterations),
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
            yield SystemMsg(text=f"Reviewer feedback recorded ({last_review_status or 'noted'}); implementer will revise next pass.")
        else:
            yield SystemMsg(text=f"All {max_iterations} passes complete. Final reviewer note: {last_review_status or 'noted'}.")

    # ---- Diff summary for the human --------------------------------------
    if is_git:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "diff", "--stat",
                cwd=str(workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            stat = stdout.decode("utf-8", errors="replace").strip()
            if stat:
                yield SystemMsg(text="")
                yield SystemMsg(text="git diff --stat:")
                for line in stat.split("\n"):
                    yield SystemMsg(text=f"  {line}")
        except Exception:
            pass

    # ---- Phase 3: Moderator ----------------------------------------------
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
            "workflow": "code-iter",
            "planner_session_id": planner_sid,
            "impl_session_id": impl_sid,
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
