"""chat workflow: persistent personal-agent conversation.

Unlike the other workflows, chat:
- Resumes a single long-lived Claude session id stored at
  ~/.config/agent-loop/chat_state.json, so the agent's conversation memory
  carries forward across every launch of agent-loop.
- Pins workspace to ~/Dev/agent-loop so the agent can read its own personas
  and workflows, and write into the memory directory at
  ~/.config/agent-loop/memory/.
- Does not produce a draft.md. The artifacts are memory files and side
  effects of conversation. A per-launch session_dir still gets created by
  the orchestrator for transcript bookkeeping.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import AsyncIterator

from ..agents import run_claude_streaming
from ..events import Done, Event, PhaseEnd, PhaseStart, SystemMsg
from ..library import Persona


METADATA = {
    "name": "chat",
    "description": "Talk to your buddy. Persistent across sessions, file-backed memory, helps you scope tasks and route to other workflows.",
    "required_roles": ["buddy"],
    "supports_iterations": False,
    "default_max_iterations": 1,
}


AGENT_LOOP_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = Path.home() / ".config" / "agent-loop"
CHAT_STATE_FILE = CONFIG_DIR / "chat_state.json"
MEMORY_DIR = CONFIG_DIR / "memory"
ARCHIVE_SESSIONS = CONFIG_DIR / "sessions"

# File buddy writes when it wants the TUI to launch a different workflow.
# The TUI polls for this file on its spinner tick; presence + valid JSON
# triggers a workflow dispatch + auto-revert to chat when the workflow finishes.
# Shape: {"workflow": "writer-editor", "brief": "...", "max_iterations": 3}
LAUNCH_REQUEST_FILE = CONFIG_DIR / "launch_request.json"

# Sentinel the App sends as user_msg when the user quits — chat.py recognizes
# it and rewrites the prompt into a session-close wrap-up (write summary +
# session_log + goodbye). The suffix is the timestamp slug for the session dir.
WRAP_UP_SENTINEL = "__WRAP_UP__"

# Sentinel the App sends when the user types /debrief. The suffix is the
# absolute path to the most-recent workflow session_dir to debrief.
DEBRIEF_SENTINEL = "__DEBRIEF__"


def _load_session_id() -> str | None:
    try:
        return json.loads(CHAT_STATE_FILE.read_text()).get("session_id")
    except (OSError, json.JSONDecodeError):
        return None


def _save_session_id(sid: str) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cur: dict = {}
    if CHAT_STATE_FILE.exists():
        try:
            cur = json.loads(CHAT_STATE_FILE.read_text())
        except json.JSONDecodeError:
            cur = {}
    cur["session_id"] = sid
    CHAT_STATE_FILE.write_text(json.dumps(cur, indent=2))


def _task(user_msg: str, invoke_workspace: Path, is_first: bool) -> str:
    header = (
        f"You are running inside agent-loop. The repo is at {AGENT_LOOP_ROOT}.\n"
        f"Your memory directory is {MEMORY_DIR}.\n"
        f"The user launched agent-loop from {invoke_workspace} — that's their current project context.\n"
        "\n"
        "TO LAUNCH A WORKFLOW yourself, write JSON to "
        f"{LAUNCH_REQUEST_FILE}:\n"
        '  {"workflow": "writer-editor" | "writer-editor-iter" | "code-iter" | "solo",\n'
        '   "brief": "<the brief for the agent swarm>",\n'
        '   "max_iterations": 3,\n'
        '   "workspace": "/optional/absolute/path"}\n'
        "The TUI polls for that file ~5×/sec. When found, it switches workflow, "
        "dispatches the brief, and auto-reverts to chat (you) when the "
        "workflow finishes.\n"
        "\n"
        "WORKSPACE OVERRIDE: by default, the workflow runs in the directory "
        "the user launched agent-loop from. For code-iter especially, the "
        "implementer's filesystem sandbox is rooted at that directory — it "
        "cannot write outside. If the brief targets a different repo (e.g., "
        f"the user is in {invoke_workspace} but the brief is 'update the "
        "agent-loop README'), set `workspace` to the absolute path of the "
        "target repo so the swarm can actually write there. When in doubt, "
        "set it.\n"
        "After writing the file, finish your turn with one sentence telling "
        "the user what you launched — don't wait.\n"
    )

    # Debrief: user typed /debrief. Read the most recent workflow session
    # and apply the rubric in your persona.
    if user_msg.startswith(DEBRIEF_SENTINEL):
        session_path = user_msg[len(DEBRIEF_SENTINEL):].strip()
        return (
            header
            + "\n[The user just typed /debrief]\n"
            f"Read the most recent workflow session at:\n  {session_path}\n\n"
            "Look at:\n"
            "  - brief.md (what was asked)\n"
            "  - draft.md (the artifact produced, if any)\n"
            "  - handoffs/*.json (what each agent told the next)\n"
            "  - state.json (the session's verdict + round count)\n"
            "\n"
            "Apply the debrief rubric from your persona — brief vs. artifact "
            "drift, load-bearing facts (did they survive into the draft?), "
            "iteration value (did each round actually improve things?), and "
            "concrete what's-broken (specifics, not 'could be tighter'). Tell "
            "me what to keep, what to rewrite, what to throw out. Don't be "
            "polite."
        )

    # Wrap-up: the user just hit quit. Don't reply normally — write the
    # session-close artifacts and say goodbye.
    if user_msg.startswith(WRAP_UP_SENTINEL):
        timestamp = user_msg[len(WRAP_UP_SENTINEL):].strip() or "session"
        session_dir = ARCHIVE_SESSIONS / timestamp
        log_file = MEMORY_DIR / "session_log.md"
        return (
            header
            + "\n[agent-loop is closing — session wrap-up]\n"
            "Before you go, do three things in order. No questions, no "
            "confirmations — just do them and say goodbye.\n\n"
            f"1. Create {session_dir}/summary.md (mkdir -p the parent first). "
            "≤200 words. Cover: what we discussed, what was decided, what's "
            "still open. First-person plural where natural ('we talked about', "
            "'we decided') — not third-person narration.\n\n"
            f"2. Append a one-line entry to {log_file} (create the file if "
            "needed). Format exactly: `- YYYY-MM-DD HH:MM — <one-line topic "
            f"hook>`. Use today's date and time. The hook is the load-bearing "
            "index — future-you reads it on startup to know which session to "
            "dig into.\n\n"
            "3. Say goodbye. One short sentence. The user is closing the lid."
        )

    # Empty user_msg means the TUI auto-triggered you on launch — the user
    # hasn't typed anything yet. Greet them appropriately.
    if not user_msg.strip():
        if is_first:
            return (
                header
                + "\n[agent-loop just opened — first contact with this user]\n"
                "The memory directory is empty. Introduce yourself briefly. "
                "Ask their name, ask what they'd like to call you, and ask "
                "what they want agent-loop for. Keep it short — three "
                "questions at most, not a wall of text. Save what you learn "
                "to user_profile.md and MEMORY.md."
            )
        return (
            header
            + "\n[agent-loop just opened — welcome the user back]\n"
            "Read MEMORY.md first. Use what you know about them. One or two "
            "sentences max — say hi, reference something current if you have "
            "context (a project they were working on, last session, etc.), "
            "then wait for them to lead."
        )

    if is_first:
        # User typed something before we could auto-greet — rare, but
        # handle it: still treat this as first contact.
        return (
            header
            + "\n[first contact with this user — memory is empty]\n"
            f"User message:\n---\n{user_msg}\n---\n"
            "Respond to what they said, then introduce yourself and ask the "
            "essentials (name, what to call you, what they want agent-loop for). "
            "Save what you learn."
        )

    return f"{header}\nUser message:\n---\n{user_msg}\n---"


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
    agent = active_personas.get("buddy")
    if not agent:
        yield SystemMsg(text="!!! missing persona for buddy slot")
        yield Done(session_dir=session_dir, verdict="STUCK: missing persona")
        return

    MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    persistent_sid = _load_session_id()
    is_first_ever = persistent_sid is None
    sid = persistent_sid or str(uuid.uuid4())
    invoke_workspace = workspace
    user_msg = feedback if feedback else brief

    image_preamble = ""
    if image_paths:
        lines = ["Attached images (use Read on each before responding):"]
        for p in image_paths:
            lines.append(f"  - {p}")
        image_preamble = "\n".join(lines) + "\n\n"

    label = agent.name + (" [first contact]" if is_first_ever else "")
    yield PhaseStart(label=label)
    async for ev in run_claude_streaming(
        agent_label="A1",
        session_id=sid,
        is_first=is_first_ever,
        system_prompt=agent.body,
        user_msg=image_preamble + _task(user_msg, invoke_workspace, is_first_ever),
        workspace=AGENT_LOOP_ROOT,
    ):
        yield ev
    yield PhaseEnd(label=agent.name)

    if is_first_ever:
        _save_session_id(sid)

    # Per-launch state.json for transcript bookkeeping; the load-bearing
    # session id lives in CHAT_STATE_FILE, not here.
    try:
        state_file = session_dir / "state.json"
        cur = json.loads(state_file.read_text()) if state_file.exists() else {}
        cur.update({
            "workflow": "chat",
            "chat_session_id": sid,
            "status": "turn_done",
        })
        state_file.write_text(json.dumps(cur, indent=2))
    except OSError:
        pass

    yield Done(session_dir=session_dir, verdict="chat-turn")
