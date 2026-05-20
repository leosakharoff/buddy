"""Async subprocess wrappers for claude and codex with streaming output."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator


@dataclass
class TextChunk:
    agent: str
    text: str


@dataclass
class ToolCall:
    agent: str
    tool: str
    summary: str = ""


@dataclass
class AgentDone:
    agent: str
    cost_usd: float | None = None


@dataclass
class AgentError:
    agent: str
    text: str


AgentEvent = TextChunk | ToolCall | AgentDone | AgentError


CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-4-7")
CLAUDE_BUDGET = os.environ.get("CLAUDE_BUDGET", "2.00")

# asyncio StreamReader default is 64KB. Single stream-json lines can exceed that
# when tool inputs include file contents. Bump to 10MB.
STREAM_LIMIT = 10 * 1024 * 1024


def _short_path(p: str) -> str:
    """Shorten a path for display: ~ for $HOME, truncate from the start if long."""
    if not p:
        return ""
    home = os.path.expanduser("~")
    if p.startswith(home):
        p = "~" + p[len(home):]
    if len(p) > 60:
        p = "…" + p[-58:]
    return p


def _format_tool_summary(tool: str, input_json_str: str) -> str:
    """Build a one-line description of a tool call from its (possibly partial) input JSON."""
    try:
        inp = json.loads(input_json_str) if input_json_str.strip() else {}
    except json.JSONDecodeError:
        return ""

    if tool == "Read":
        path = _short_path(inp.get("file_path", ""))
        return path
    if tool == "Write":
        path = _short_path(inp.get("file_path", ""))
        size = len(inp.get("content") or "")
        return f"{path} ({size}b)" if path else ""
    if tool == "Edit":
        return _short_path(inp.get("file_path", ""))
    if tool == "Bash":
        cmd = (inp.get("command") or "").replace("\n", " ⏎ ").strip()
        return cmd[:90] + ("…" if len(cmd) > 90 else "")
    if tool == "Glob":
        pat = inp.get("pattern", "")
        path = inp.get("path") or ""
        return f"{pat}" + (f" in {_short_path(path)}" if path else "")
    if tool == "Grep":
        pat = inp.get("pattern", "")
        path = inp.get("path") or ""
        out = f'"{pat}"'
        if path:
            out += f" in {_short_path(path)}"
        return out
    # Generic fallback: dump up to 80 chars of first string value
    for v in inp.values():
        if isinstance(v, str) and v:
            return v[:80] + ("…" if len(v) > 80 else "")
    return ""


async def run_claude_streaming(
    *,
    agent_label: str,
    session_id: str,
    is_first: bool,
    system_prompt: str,
    user_msg: str,
    workspace: Path,
) -> AsyncIterator[AgentEvent]:
    """Stream a Claude turn. Yields TextChunk / ToolCall / AgentDone."""
    args = [
        "claude", "-p",
        "--model", CLAUDE_MODEL,
        "--system-prompt", system_prompt,
        "--allowed-tools", "Read,Write,Edit,Glob,Grep,Bash",
        "--permission-mode", "bypassPermissions",
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",
        "--max-budget-usd", CLAUDE_BUDGET,
    ]
    if is_first:
        args += ["--session-id", session_id]
    else:
        args += ["--resume", session_id]
    args.append(user_msg)

    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(workspace),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT,
    )

    cost_usd: float | None = None
    assert proc.stdout is not None

    # Track tool_use blocks by index so we can accumulate their input_json
    # deltas and emit a richly-described ToolCall on block_stop.
    tool_blocks: dict[int, dict] = {}

    while True:
        try:
            line = await proc.stdout.readline()
        except ValueError:
            # Shouldn't happen with bumped STREAM_LIMIT, but be defensive
            yield AgentError(agent=agent_label, text="stream chunk exceeded buffer limit")
            break
        if not line:
            break
        try:
            event = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue

        et = event.get("type")
        if et == "stream_event":
            ev = event.get("event") or {}
            evt = ev.get("type")
            idx = ev.get("index")

            if evt == "content_block_start":
                cb = ev.get("content_block") or {}
                if cb.get("type") == "tool_use" and idx is not None:
                    tool_blocks[idx] = {
                        "name": cb.get("name") or "?",
                        "input_str": "",
                    }
            elif evt == "content_block_delta":
                delta = ev.get("delta") or {}
                dt = delta.get("type")
                if dt == "text_delta":
                    text = delta.get("text") or ""
                    if text:
                        yield TextChunk(agent=agent_label, text=text)
                elif dt == "input_json_delta" and idx in tool_blocks:
                    tool_blocks[idx]["input_str"] += delta.get("partial_json", "")
            elif evt == "content_block_stop":
                if idx in tool_blocks:
                    tb = tool_blocks.pop(idx)
                    summary = _format_tool_summary(tb["name"], tb["input_str"])
                    yield ToolCall(agent=agent_label, tool=tb["name"], summary=summary)
        elif et == "result":
            cost_usd = event.get("total_cost_usd")

    rc = await proc.wait()
    if rc != 0:
        stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
        yield AgentError(agent=agent_label, text=f"claude exited {rc}: {stderr[:500]}")
    yield AgentDone(agent=agent_label, cost_usd=cost_usd)


async def run_codex(
    *,
    agent_label: str,
    session_id: str | None,
    system_prompt: str,
    user_msg: str,
    workspace: Path,
    session_dir: Path,
    image_paths: list[Path] | None = None,
) -> AsyncIterator[AgentEvent]:
    """Run a Codex turn. Streams JSONL events; falls back to output-last-message."""
    prompt = (
        "ROLE INSTRUCTIONS (treat as system-level, follow strictly, do not echo back):\n"
        f"---\n{system_prompt}\n---\n\n"
        f"TASK:\n{user_msg}"
    )

    out_file = Path(tempfile.mktemp(prefix="codex-out-", suffix=".txt"))
    common = [
        "-C", str(workspace),
        "--add-dir", str(session_dir),
        "--skip-git-repo-check",
        "-s", "workspace-write",
        "-c", "model_reasoning_effort=high",
        "--json",
        "-o", str(out_file),
    ]
    for img in image_paths or []:
        common += ["-i", str(img)]
    # `--` separator: without it, `-i <FILE>...` is greedy and consumes the
    # positional prompt as another image path.
    if session_id is None:
        args = ["codex", "exec", *common, "--", prompt]
    else:
        args = ["codex", "exec", "resume", session_id, *common, "--", prompt]

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT,
    )

    streamed_anything = False
    assert proc.stdout is not None
    while True:
        try:
            line = await proc.stdout.readline()
        except ValueError:
            yield AgentError(agent=agent_label, text="codex stream chunk exceeded buffer limit")
            break
        if not line:
            break
        try:
            event = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue

        # Codex JSONL schema varies by version. Surface what we can recognize.
        et = (event.get("type") or event.get("event_type") or "").lower()
        if "agent_message_delta" in et or ("delta" in et and "text" in event):
            text = event.get("text") or event.get("delta") or ""
            if isinstance(text, str) and text:
                yield TextChunk(agent=agent_label, text=text)
                streamed_anything = True
        elif "tool" in et or "shell_call" in et or "function_call" in et:
            tool = event.get("tool") or event.get("name") or "tool"
            yield ToolCall(agent=agent_label, tool=str(tool))

    rc = await proc.wait()
    if rc != 0:
        stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
        yield AgentError(agent=agent_label, text=f"codex exited {rc}: {stderr[:500]}")

    # Fallback: if we got no streamed text, surface the final message
    if not streamed_anything and out_file.exists():
        final = out_file.read_text(errors="replace")
        if final.strip():
            yield TextChunk(agent=agent_label, text=final)

    out_file.unlink(missing_ok=True)
    yield AgentDone(agent=agent_label, cost_usd=None)


async def run_moderator(*, session_dir: Path, system_prompt: str, workspace: Path) -> str:
    """Read all handoffs, ask Claude for a one-line verdict."""
    handoffs_dir = session_dir / "handoffs"
    if not handoffs_dir.is_dir():
        return "CONTINUE"

    summary_parts: list[str] = []
    for f in sorted(handoffs_dir.glob("*.json")):
        summary_parts.append(f"---\n{f.name}:\n{f.read_text()}")
    summary = "\n".join(summary_parts) or "(no handoffs yet)"

    msg = (
        "Handoffs so far in this session:\n"
        f"{summary}\n\n"
        "Your call (one line):"
    )

    proc = await asyncio.create_subprocess_exec(
        "claude", "-p",
        "--model", CLAUDE_MODEL,
        "--system-prompt", system_prompt,
        "--output-format", "json",
        "--max-budget-usd", "0.50",
        msg,
        cwd="/tmp",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await proc.communicate()
    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
        verdict = (data.get("result") or "").strip().splitlines()[0]
    except Exception:
        return "CONTINUE"

    if verdict.startswith(("CONTINUE", "CONVERGED", "STUCK")):
        return verdict
    return "CONTINUE"
