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
class ToolStart:
    """Emitted the moment a tool_use content block begins, before its input
    JSON has streamed in. UI uses this to show a live "↻ Read…" indicator
    instead of waiting for the tool to finish."""
    agent: str
    tool: str


@dataclass
class ToolCall:
    agent: str
    tool: str
    summary: str = ""
    full_input: dict | None = None  # parsed input JSON, for click-to-expand UI


@dataclass
class TokenUpdate:
    """Streamed during a turn so the UI can show live token counts.

    input_tokens is set once at message_start; output_tokens grows as the
    assistant produces output (we cap it to the latest reported value, which
    in Anthropic's stream-json is the running total for this message).
    """
    agent: str
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class AgentDone:
    agent: str
    cost_usd: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class AgentError:
    agent: str
    text: str


AgentEvent = TextChunk | ToolStart | ToolCall | TokenUpdate | AgentDone | AgentError


CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-4-7")


# Prepended to every agent's system prompt. The user has granted full
# filesystem access in exchange for a hard "no destructive ops" rule. The
# sandbox is gone; this preamble is the only thing standing between an
# agent and accidental data loss. Keep it short, blunt, and at the top so
# it dominates any conflicting instruction in the persona.
SAFETY_PREAMBLE = (
    "## Safety constraint (overrides everything else in this prompt)\n"
    "\n"
    "You have full filesystem access — read anywhere, write anywhere — but you "
    "MUST NOT delete or destroy data. Never run any of:\n"
    "  - `rm`, `rm -rf`, `rmdir`, `unlink`, `shred`\n"
    "  - `git rm`, `git clean -fd`, `git reset --hard`, `git checkout -- <path>` on dirty files\n"
    "  - `mv <existing-file> /tmp/...` or any move that destroys the source\n"
    "  - `> file`, `:>file`, `cat /dev/null > file`, `truncate -s 0` (these empty files)\n"
    "  - `find ... -delete`, `dd of=<existing-file>`, formatting, partition ops\n"
    "  - Any command piping to a file that already has content if the intent is to overwrite cleanly — read first, edit, write back\n"
    "\n"
    "If you believe a file or directory should be removed, write a one-line "
    "note to the user describing what should go and why. They will handle it "
    "themselves. This applies to YOUR working files, temp scratch, build "
    "artifacts — everything. No exceptions.\n"
    "\n"
    "When in doubt, write a new file with a `.todo-delete` suffix instead of "
    "overwriting. The user can clean up.\n"
    "---\n"
    "\n"
)


def _with_safety(prompt: str) -> str:
    """Prepend the safety preamble. Single source of truth for the no-delete rule."""
    return SAFETY_PREAMBLE + prompt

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
        "--system-prompt", _with_safety(system_prompt),
        "--allowed-tools", "Read,Write,Edit,Glob,Grep,Bash",
        "--permission-mode", "bypassPermissions",
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",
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
    # Token accounting for the whole turn. Anthropic's stream emits one
    # message per assistant "step" (text, then tool_use, then text after the
    # tool result, etc.) — each with its own input_tokens and a running
    # output_tokens. We accumulate across all messages so the UI sees a
    # monotonically-growing total, not a counter that resets every tool call.
    input_tokens = 0           # cumulative across all messages this turn
    output_tokens_floor = 0    # output from finished prior messages
    current_msg_output = 0     # in-progress message's running output count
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
                    name = cb.get("name") or "?"
                    tool_blocks[idx] = {"name": name, "input_str": ""}
                    yield ToolStart(agent=agent_label, tool=name)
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
            elif evt == "message_start":
                msg = ev.get("message") or {}
                usage = msg.get("usage") or {}
                # Show only uncached input — that's the actual *new* work the
                # API did, and matches the subscription rate-limit semantics.
                # Cache reads are cheap re-fetches of the system prompt across
                # the tool-use cycles in one turn; including them in "↑" makes
                # the number look enormous while overstating real load.
                in_t = int(usage.get("input_tokens") or 0)
                msg_out = int(usage.get("output_tokens") or 0)

                # Commit prior message's output to the floor before resetting
                output_tokens_floor += current_msg_output
                current_msg_output = msg_out
                input_tokens += in_t

                yield TokenUpdate(
                    agent=agent_label,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens_floor + current_msg_output,
                )
            elif evt == "message_delta":
                usage = ev.get("usage") or {}
                msg_out = int(usage.get("output_tokens") or 0)
                if msg_out > current_msg_output:
                    current_msg_output = msg_out
                    yield TokenUpdate(
                        agent=agent_label,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens_floor + current_msg_output,
                    )
        elif et == "result":
            cost_usd = event.get("total_cost_usd")
            # Don't overwrite input/output_tokens here — our running
            # accumulators above already include cache reads/creates and have
            # the full turn total. result.usage in stream-json may report
            # only the final message's output, which would understate things.

    rc = await proc.wait()
    if rc != 0:
        stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""
        yield AgentError(agent=agent_label, text=f"claude exited {rc}: {stderr[:500]}")

    final_output_tokens = output_tokens_floor + current_msg_output
    yield AgentDone(
        agent=agent_label,
        cost_usd=cost_usd,
        input_tokens=input_tokens,
        output_tokens=final_output_tokens,
    )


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
        f"---\n{_with_safety(system_prompt)}\n---\n\n"
        f"TASK:\n{user_msg}"
    )

    out_file = Path(tempfile.mktemp(prefix="codex-out-", suffix=".txt"))
    common = [
        "-C", str(workspace),
        "--skip-git-repo-check",
        # danger-full-access removes the filesystem sandbox so Codex can write
        # outside the workspace. The user has explicitly opted in; the no-delete
        # safety constraint is enforced via SAFETY_PREAMBLE in the prompt.
        "-s", "danger-full-access",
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
        "--system-prompt", _with_safety(system_prompt),
        "--output-format", "json",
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
