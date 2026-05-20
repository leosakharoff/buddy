"""Textual TUI for agent-loop."""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from rich.markdown import Markdown
from rich.text import Text
from rich.theme import Theme


# Rich's defaults paint `inline code` bold-cyan-on-black and ## headings in
# bright magenta — visually loud against the rest of the canvas. Subdue:
# code becomes italic with no background, headings lose the color shout.
_MARKDOWN_THEME = Theme({
    "markdown.code": "italic",
    "markdown.code_block": "dim",
    "markdown.h1": "bold",
    "markdown.h2": "bold",
    "markdown.h3": "bold",
    "markdown.h4": "italic",
    "markdown.link": "underline",
    "markdown.link_url": "dim underline",
    "markdown.block_quote": "dim italic",
})


class SubduedMarkdown(Markdown):
    """Markdown with a quieter theme — no shouting colors on code/headings."""

    def __rich_console__(self, console, options):
        with console.use_theme(_MARKDOWN_THEME):
            yield from super().__rich_console__(console, options)
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual import events
from textual.containers import Vertical
from textual.widgets import ContentSwitcher, Footer, RichLog, Static, TextArea


SLASH_COMMANDS: list[tuple[str, str]] = [
    ("/accept", "promote current session as accepted (alias: /done)"),
    ("/done", "alias for /accept"),
    ("/new", "abandon current session, start fresh"),
    ("/debrief", "review the most recent workflow session"),
    ("/img", "attach an image:  /img <path>"),
]


class CommandPicker(Vertical):
    """Inline slash-command picker shown above the input.

    Visible when input starts with `/` and is a single token (no whitespace).
    Up/Down navigate · Tab fills in · Enter fills + sends · Esc dismisses.
    """

    DEFAULT_CSS = """
    CommandPicker {
        display: none;
        background: $surface;
        border: tall $accent 30%;
        padding: 0 1;
        height: auto;
        max-height: 10;
    }
    CommandPicker.-visible {
        display: block;
    }
    CommandPicker > Static {
        height: 1;
        padding: 0 1;
    }
    CommandPicker > Static.-hidden {
        display: none;
    }
    CommandPicker > Static.-selected {
        background: $accent 30%;
        text-style: bold;
    }
    """

    def __init__(self) -> None:
        super().__init__(id="cmd-picker")
        self._matches: list[str] = []
        self._idx: int = 0

    def compose(self) -> ComposeResult:
        for name, desc in SLASH_COMMANDS:
            slug = name.lstrip("/")
            yield Static(
                f"[bold]{name}[/bold]  [dim]{desc}[/dim]",
                id=f"cmd-{slug}",
                classes="-hidden",
            )

    @property
    def is_visible(self) -> bool:
        return self.has_class("-visible")

    def show(self) -> None:
        self.add_class("-visible")

    def hide(self) -> None:
        self.remove_class("-visible")

    def selected_command(self) -> str | None:
        if not self._matches:
            return None
        return self._matches[self._idx]

    def move(self, delta: int) -> None:
        if not self._matches:
            return
        self._idx = (self._idx + delta) % len(self._matches)
        self._highlight()

    def filter(self, prefix: str) -> bool:
        """Show only commands matching `prefix`. Returns True if any match."""
        prefix = prefix.lower()
        matches: list[str] = []
        for name, _ in SLASH_COMMANDS:
            slug = name.lstrip("/")
            try:
                row = self.query_one(f"#cmd-{slug}", Static)
            except Exception:
                continue
            if name.startswith(prefix):
                row.remove_class("-hidden")
                matches.append(name)
            else:
                row.add_class("-hidden")
            row.remove_class("-selected")
        self._matches = matches
        self._idx = 0
        self._highlight()
        return bool(matches)

    def _highlight(self) -> None:
        for i, name in enumerate(self._matches):
            slug = name.lstrip("/")
            try:
                row = self.query_one(f"#cmd-{slug}", Static)
            except Exception:
                continue
            if i == self._idx:
                row.add_class("-selected")
            else:
                row.remove_class("-selected")


class ChatTextArea(TextArea):
    """TextArea that lets Enter bubble up so the App-level submit binding fires.

    Stock TextArea consumes Enter in `_on_key` (calls event.stop/prevent_default)
    to insert a newline. We want Enter to send, like Claude Code. Newline is
    available via shift+enter and ctrl+j (handled by App-level bindings).

    PageUp/PageDown — TextArea binds these to cursor-page navigation inside
    the textarea, which beats the App's priority binding. Redirect them to
    the canvas scroll actions since the input is small (5 lines) and the
    user wants to read history while typing.

    When the slash-command picker is visible, Up/Down/Tab/Esc are intercepted
    here so they drive the picker instead of the textarea cursor.
    """

    async def _on_key(self, event: events.Key) -> None:
        try:
            picker = self.app.query_one(CommandPicker)
        except Exception:
            picker = None

        if picker is not None and picker.is_visible:
            if event.key == "up":
                picker.move(-1)
                event.stop()
                event.prevent_default()
                return
            if event.key == "down":
                picker.move(1)
                event.stop()
                event.prevent_default()
                return
            if event.key == "tab":
                sel = picker.selected_command()
                if sel:
                    self.text = sel + " "
                    self.action_cursor_line_end()
                picker.hide()
                event.stop()
                event.prevent_default()
                return
            if event.key == "escape":
                picker.hide()
                event.stop()
                event.prevent_default()
                return
            # Enter falls through to the App-level submit binding; action_submit
            # detects the visible picker and fills in the selection before sending.

        if event.key == "enter":
            return
        await super()._on_key(event)

    def action_cursor_page_up(self) -> None:
        self.app.action_scroll_up()

    def action_cursor_page_down(self) -> None:
        self.app.action_scroll_down()

from .agents import AgentDone, AgentError, TextChunk, TokenUpdate, ToolCall, ToolStart
from .events import Done, PhaseEnd, PhaseStart, SystemMsg, Verdict
from .library import (
    DEFAULT_CONFIG,
    Persona,
    load_config,
    load_personas,
    resolve_active,
    save_config,
)
from .orchestrator import run_round
from .picker import PersonaPicker, WorkflowPicker
from .workflows import WORKFLOWS
from .workflows.chat import DEBRIEF_SENTINEL, LAUNCH_REQUEST_FILE, WRAP_UP_SENTINEL


# Muted, not vivid — these are foreground colors for streamed text.
AGENT_COLORS = {
    "A1": "#7aa2c8",     # quiet steel blue (researcher / planner)
    "A2": "#c8a374",     # quiet warm tan (writer / implementer)
    "REVIEW": "#8fb38f",  # quiet sage (reviewer)
    "MOD": "#a692c8",     # quiet lavender (moderator)
}


# Braille frames give a smooth rotating dot that reads as motion even at 10fps.
_SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _fmt_tokens(n: int) -> str:
    """Compact token count, à la Claude Code: 12.4k, 184k, 1.2M."""
    if n < 1000:
        return f"{n} tok"
    if n < 1_000_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k") + " tok"
    return f"{n / 1_000_000:.1f}M tok"


def _fmt_tokens_compact(n: int) -> str:
    """No-suffix compact form for spinner one-liner: 142, 2.0k, 12k, 184k."""
    if n < 1000:
        return str(n)
    if n < 10_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    if n < 1_000_000:
        return f"{round(n / 1000)}k"
    return f"{n / 1_000_000:.1f}M"


def _fmt_seconds(s: int) -> str:
    """Elapsed-time format for the spinner: 7s, 58s, 1m12s, 14m, 1h2m."""
    if s < 60:
        return f"{s}s"
    if s < 3600:
        m, sec = divmod(s, 60)
        return f"{m}m{sec}s" if sec else f"{m}m"
    h, rem = divmod(s, 3600)
    m = rem // 60
    return f"{h}h{m}m" if m else f"{h}h"


# Inline-markdown regexes applied per-line. Block-level state (fenced code
# blocks) is tracked separately because RichLog streams line-by-line.
_MD_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_MD_ITALIC_RE = re.compile(r"(?<![*\w])\*([^*\n]+)\*(?![*\w])")
_MD_H1_RE = re.compile(r"^#\s+(.+)$")
_MD_H2_RE = re.compile(r"^##\s+(.+)$")
_MD_H3PLUS_RE = re.compile(r"^#{3,6}\s+(.+)$")
_MD_LIST_RE = re.compile(r"^(\s*)(?:[-*]|\d+\.)\s+(.+)$")
_MD_FENCE_RE = re.compile(r"^\s*```")


def _render_md_line(text: str, in_code_block: bool = False) -> tuple[str, bool]:
    """Render one line of markdown to Rich markup; return (rendered, new_in_code_block).

    Block-level state (currently just fenced code blocks) is threaded by the
    caller across lines so multi-line blocks render with the right styling.
    """
    # Escape rich-markup brackets the agent might have written literally
    safe = text.replace("[", r"\[")

    # Fenced code-block toggle. The fence line itself renders as a dim divider.
    if _MD_FENCE_RE.match(safe):
        return ("[dim]```[/dim]", not in_code_block)

    if in_code_block:
        # Everything inside a fenced block: subtle neutral on slightly-darker bg,
        # no inline parse.
        return (f"[#b8b8b8 on #1c1c1c]{safe}[/#b8b8b8 on #1c1c1c]", True)

    # H1 — brightest, bold
    m = _MD_H1_RE.match(safe)
    if m:
        return (f"[bold #f0f0f0]{m.group(1)}[/bold #f0f0f0]", False)

    # H2 — bold but slightly dimmer; readable hierarchy
    m = _MD_H2_RE.match(safe)
    if m:
        return (f"[bold #d4d4d4]{m.group(1)}[/bold #d4d4d4]", False)

    # H3 and lower — just bold, same body color
    m = _MD_H3PLUS_RE.match(safe)
    if m:
        return (f"[bold]{m.group(1)}[/bold]", False)

    # Lists → bullet (•) for unordered, keep numbered as-is
    m = _MD_LIST_RE.match(safe)
    if m:
        indent, rest = m.group(1), m.group(2)
        # Distinguish ordered from unordered visually
        if re.match(r"^\s*\d+\.", safe):
            # Leave as-is, just inline-format the rest
            rest = _MD_CODE_RE.sub(r"[#a8b8c8]\1[/#a8b8c8]", rest)
            rest = _MD_BOLD_RE.sub(r"[bold]\1[/bold]", rest)
            rest = _MD_ITALIC_RE.sub(r"[italic]\1[/italic]", rest)
            # Preserve the original number prefix
            num_match = re.match(r"^(\s*\d+\.\s+)", safe)
            prefix = num_match.group(1) if num_match else ""
            return (f"[#9a9a9a]{prefix}[/#9a9a9a]{rest}", False)
        # Unordered → clean bullet
        safe = f"{indent}[#9a9a9a]•[/#9a9a9a] {rest}"

    # Inline: code first (so its contents aren't re-parsed for bold/italic)
    safe = _MD_CODE_RE.sub(r"[#a8b8c8]\1[/#a8b8c8]", safe)
    safe = _MD_BOLD_RE.sub(r"[bold]\1[/bold]", safe)
    safe = _MD_ITALIC_RE.sub(r"[italic]\1[/italic]", safe)
    return (safe, False)


class AgentLoopApp(App):
    CSS = """
    Screen {
        layout: vertical;
        background: ansi_default;
        background-tint: 0%;
        color: #d4d4d4;
    }
    #canvas {
        height: 1fr;
        background: ansi_default;
        background-tint: 0%;
    }
    #main, .agent-pane {
        height: 1fr;
        background: ansi_default;
        background-tint: 0%;
        color: #d4d4d4;
        padding: 2 3 1 3;
        border: none;
        scrollbar-background: ansi_default;
        scrollbar-color: #2a2a2a;
        scrollbar-corner-color: transparent;
    }
    #status {
        height: 1;
        background: ansi_default;
        background-tint: 0%;
        color: #6a6a6a;
        padding: 0 3;
    }
    #brief {
        height: 5;
        background: ansi_default;
        background-tint: 0%;
        color: #d4d4d4;
        border: round #5a5a5a;
        padding: 0 1;
        margin: 1 2 1 2;
    }
    #brief:focus {
        border: round #8a8a8a;
    }
    #brief .text-area--cursor-line {
        background: ansi_default;
        background-tint: 0%;
    }
    #brief .text-area--cursor-gutter {
        background: ansi_default;
        background-tint: 0%;
    }
    #brief .text-area--gutter {
        background: ansi_default;
    }
    Footer {
        background: ansi_default;
        background-tint: 0%;
        color: #6a6a6a;
    }
    FooterKey {
        background: ansi_default;
        background-tint: 0%;
        color: #6a6a6a;
        padding: 0 2;
    }
    FooterKey:hover {
        background: #ffffff 10%;
    }
    FooterKey > .footer-key--key {
        background: ansi_default;
        color: #888888;
        text-style: none;
    }
    FooterKey > .footer-key--description {
        background: ansi_default;
        color: #6a6a6a;
    }
    """

    BINDINGS = [
        # Enter sends, like Claude Code. shift+enter / ctrl+j insert a newline
        # (ctrl+j is the universally-portable fallback; shift+enter only works
        # in terminals that send a distinct sequence for it, e.g. kitty-protocol
        # terminals like Ghostty with `keybind = shift+enter=text:\n`).
        Binding("enter", "submit", "send", priority=True),
        Binding("shift+enter", "newline", "newline", priority=True, show=False),
        Binding("ctrl+j", "newline", "newline", priority=True, show=False),
        Binding("ctrl+s", "submit", show=False),
        Binding("f2", "pick_personas", "personas", priority=True),
        Binding("f3", "pick_workflow", "workflow", priority=True),
        Binding("ctrl+v", "smart_paste", "paste", priority=True),
        Binding("ctrl+q", "quit", "quit", priority=True),
        Binding("escape", "quit", show=False),
        # Canvas scroll. Mouse is disabled for native text selection, so these
        # keyboard bindings are the only way to scroll. Manual scroll pins the
        # view; ctrl+end (or scrolling all the way down via pagedown) resumes
        # auto-scroll-to-bottom.
        Binding("pageup", "scroll_up", "scroll up", priority=True, show=False),
        Binding("pagedown", "scroll_down", "scroll down", priority=True, show=False),
        Binding("ctrl+home", "scroll_top", "top", priority=True, show=False),
        Binding("ctrl+end", "scroll_bottom", "bottom", priority=True, show=False),
        # F4 cycles per-agent panes. Main = everything merged (default); each
        # known agent (A1/A2/REVIEW/MOD/buddy) gets its own pane that filters
        # to just their text + tool calls.
        Binding("f4", "cycle_pane", "pane", priority=True),
    ]

    TITLE = "agent-loop"
    PERSONAS_DIR = Path(__file__).resolve().parent.parent / "personas"

    def __init__(self, workspace: Path):
        # ansi_color=True keeps ansi_default backgrounds as DEFAULT in the output
        # stream — Textual otherwise converts them to opaque theme RGB, defeating
        # the `background: ansi_default` rules in CSS.
        super().__init__(ansi_color=True)
        self.workspace = workspace
        self.input_tokens = 0
        self.output_tokens = 0
        self.current_phase = "idle"
        self._spinner_active = False
        self._spinner_idx = 0
        self._spinner_start: float = 0.0  # monotonic time when current turn began
        self._turn_input_tokens = 0       # input tokens for the in-flight turn
        self._turn_output_tokens = 0      # output tokens, grows live during stream
        self._line_buf: dict[str, str] = {}
        self._current_worker = None

        # Config + library
        self._library: list[Persona] = load_personas(self.PERSONAS_DIR)
        cfg = load_config()
        # Every launch lands in chat with the personal agent. F3 still switches
        # mid-session, but the next launch always greets via chat again.
        self._workflow: str = "chat"
        self._max_iterations: int = cfg["max_iterations"]
        self._active_names: dict[str, str] = cfg["personas"]
        self._active: dict[str, Persona] = resolve_active(self._library, self._active_names)

        # Session continuity
        self._active_session_dir: Path | None = None
        self._round_count: int = 0

        # Image attachments: [Image #N] tokens in the input map to real paths here
        self._image_buffer: dict[int, Path] = {}
        self._next_image_num: int = 1

        # Pending submissions queued while a worker was already running. Drained
        # in _run's `finally` so users can type ahead during auto-greet or
        # multi-round runs without their Enter being dropped.
        self._pending_submits: list[tuple[str, list[Path]]] = []

        # Track tool→text transitions so we can inject a blank line before
        # assistant text that follows a tool call. Tool → tool stays tight;
        # text → text stays tight; only tool → text gets the breathing room.
        self._last_was_tool: bool = False

        # Per-agent fenced-code-block state. Threaded across consecutive lines
        # from the same agent so multi-line ``` blocks render with the right
        # styling.
        self._in_code_block: dict[str, bool] = {}

        # Per-agent "previous line was a list item" state — used to insert a
        # blank line between consecutive long list items so they don't read
        # as one wall of text when they wrap.
        self._prev_was_list_item: dict[str, bool] = {}

        # Per-agent markdown paragraph buffer. We accumulate completed lines
        # here until a paragraph break (blank line) or a phase/tool boundary,
        # then render the chunk through Rich's Markdown class — which gives
        # real headings, lists with hanging indent, code blocks with frames,
        # etc. (vs the line-by-line approximation we used before).
        self._md_buf: dict[str, list[str]] = {}

        # Per-agent pane state (WatchSession / F4). _agent_log_ids tracks which
        # agents have appeared this run so we can cycle through them.
        # _current_pane is the active pane: "main" or an agent name.
        # _agent_pane_order records discovery order so F4 cycles predictably.
        self._current_pane: str = "main"
        self._agent_pane_order: list[str] = []

        # Session-close hook state. _user_message_count tracks user-initiated
        # turns (auto-greet doesn't count) — we only do the wrap-up if the
        # user actually engaged. _exiting prevents re-entry: a second Ctrl+Q
        # while the wrap-up is in flight skips the hook and force-exits.
        self._user_message_count: int = 0
        self._exiting: bool = False

        # Auto-greet state. While buddy is booting (reading memory before
        # saying hi) we hide the tool-call clutter from the canvas and
        # change the spinner label so the user sees "waking buddy up…" instead
        # of a wall of "Read MEMORY.md / Read session_log.md / ..." appearing
        # before the actual greeting.
        self._in_auto_greet: bool = False

        # Launch-workflow state. When buddy writes the launch_request.json file,
        # _check_launch_request dispatches the requested workflow and stashes
        # the prior workflow + workspace here so _run's finally can revert.
        self._workflow_origin: str | None = None
        self._workspace_origin: Path | None = None

        # Tracks the most-recent NON-chat workflow session dir. /debrief
        # targets this — buddy reads brief/draft/handoffs and judges them.
        self._last_workflow_session_dir: Path | None = None

    def compose(self) -> ComposeResult:
        with ContentSwitcher(id="canvas", initial="main"):
            yield RichLog(id="main", wrap=True, markup=True, highlight=False, auto_scroll=True)
        yield Static(self._status_text(), id="status")
        yield CommandPicker()
        yield ChatTextArea(id="brief", text="", show_line_numbers=False)
        yield Footer()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        """Drive the slash-command picker as the user types in #brief."""
        if event.text_area.id != "brief":
            return
        text = event.text_area.text
        try:
            picker = self.query_one(CommandPicker)
        except Exception:
            return
        # Single-token slash command only — no whitespace, no newlines. As
        # soon as the user types space (e.g. `/img path`) the picker dismisses.
        if text.startswith("/") and "\n" not in text and " " not in text:
            if picker.filter(text):
                picker.show()
                return
        picker.hide()

    def on_mount(self) -> None:
        # Minimal startup — one subtle context line, then a clean canvas.
        log = self.query_one("#main", RichLog)
        home = os.path.expanduser("~")
        ws = str(self.workspace)
        if ws.startswith(home):
            ws = "~" + ws[len(home):]
        log.write(f"[dim italic]{ws}[/dim italic]")
        log.write("")
        self.query_one("#brief", TextArea).focus()
        self._refresh_status()

        # 10fps spinner tick. The handler is a no-op while idle, so this is
        # essentially free.
        self.set_interval(0.1, self._tick_spinner)
        # Poll for buddy's launch-workflow requests. Only fires when no worker
        # is in flight, so we naturally wait until buddy's turn finishes before
        # dispatching the requested workflow.
        self.set_interval(0.2, self._check_launch_request)

        # Auto-greet on launch when we're in chat mode. First launch (no
        # persisted session id) → assistant introduces itself. Subsequent
        # launches → assistant welcomes back using memory. Either way the
        # user sees activity before they have to type.
        if self._workflow == "chat":
            self._in_auto_greet = True
            self._start_spinner()
            self._current_worker = self.run_worker(
                self._run("", []), exclusive=True
            )

    # ---- Loading spinner --------------------------------------------------

    def _start_spinner(self) -> None:
        self._spinner_active = True
        self._spinner_idx = 0
        self._spinner_start = time.monotonic()
        self._turn_input_tokens = 0
        self._turn_output_tokens = 0
        self._refresh_status()

    def _stop_spinner(self) -> None:
        if not self._spinner_active:
            return
        self._spinner_active = False
        self._refresh_status()

    def _tick_spinner(self) -> None:
        if not self._spinner_active:
            return
        self._spinner_idx = (self._spinner_idx + 1) % len(_SPINNER_FRAMES)
        self._refresh_status()

    # ---- LaunchWorkflow polling ------------------------------------------

    def _check_launch_request(self) -> None:
        """If buddy wrote a launch_request.json, dispatch the requested workflow.

        Skips while a worker is in flight (so we wait for buddy's turn to
        finish) and while we're already exiting. Switches workflow, kicks off
        the brief, stashes the prior workflow so _run's finally can revert.
        """
        if self._exiting or self._workflow_origin is not None:
            return
        if self._current_worker is not None and not self._current_worker.is_finished:
            return
        if not LAUNCH_REQUEST_FILE.exists():
            return

        try:
            req = json.loads(LAUNCH_REQUEST_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            LAUNCH_REQUEST_FILE.unlink(missing_ok=True)
            return
        # Always consume the file, even on validation failure, so a bad
        # request can't loop-fire on every tick.
        LAUNCH_REQUEST_FILE.unlink(missing_ok=True)

        workflow = req.get("workflow")
        brief = (req.get("brief") or "").strip()
        try:
            iterations = max(1, min(10, int(req.get("max_iterations") or 3)))
        except (TypeError, ValueError):
            iterations = 3

        log = self.query_one("#main", RichLog)
        if workflow not in WORKFLOWS or workflow == "chat":
            log.write("")
            log.write(f"[red]launch_request: unknown workflow '{workflow}'[/red]")
            return
        if not brief:
            log.write("")
            log.write("[red]launch_request: empty brief[/red]")
            return

        # Optional workspace override — buddy can route a workflow to a
        # different repo than the one agent-loop was launched from. Critical
        # for code-iter: the implementer's sandbox is rooted at workspace, so
        # writing into a different repo only works if workspace points there.
        workspace_override: Path | None = None
        if req.get("workspace"):
            try:
                cand = Path(req["workspace"]).expanduser().resolve()
                if cand.is_dir():
                    workspace_override = cand
                else:
                    log.write("")
                    log.write(f"[red]launch_request: workspace not a directory: {cand}[/red]")
                    return
            except (TypeError, ValueError, OSError):
                log.write("")
                log.write(f"[red]launch_request: invalid workspace value[/red]")
                return

        # Stash chat state so _run's finally can revert when the workflow ends.
        self._workflow_origin = self._workflow
        self._workspace_origin = self.workspace if workspace_override else None
        self._workflow = workflow
        self._max_iterations = iterations
        if workspace_override:
            self.workspace = workspace_override
        # Fresh session for the new workflow — don't reuse chat's session_dir.
        self._active_session_dir = None
        self._round_count = 0

        log.write("")
        log.write("")
        ws_note = f"  ·  workspace: {workspace_override}" if workspace_override else ""
        log.write(f"[#8fb38f]✦ buddy launched workflow: [bold]{workflow}[/bold]  ·  {iterations}×{ws_note}[/#8fb38f]")
        # Don't count this as a user_message — it's buddy-initiated. But the
        # brief still needs to flow through the normal worker path.
        prior_count = self._user_message_count
        self._submit_now(brief, [])
        self._user_message_count = prior_count  # undo _submit_now's bump

    # ---- Status / header --------------------------------------------------

    def _status_text(self) -> str:
        # While the spinner is active, render Claude-Code-style:
        #   ⠋ Ruminating… (58s · ↑ 2.0k · ↓ 142)
        # Once idle, show the cumulative session token total.
        if self._spinner_active:
            frame = _SPINNER_FRAMES[self._spinner_idx]
            elapsed = int(time.monotonic() - self._spinner_start)
            meta_parts = [_fmt_seconds(elapsed)]
            if self._turn_input_tokens:
                meta_parts.append(f"↑ {_fmt_tokens_compact(self._turn_input_tokens)}")
            if self._turn_output_tokens:
                meta_parts.append(f"↓ {_fmt_tokens_compact(self._turn_output_tokens)}")
            meta = " · ".join(meta_parts)
            # In chat mode the spinner stays a stable "thinking…" — only one
            # phase, one agent, no ambiguity. In multi-agent workflows we
            # surface the current phase so the user can see which agent is
            # running. The auto-greet boot is special-cased: we hide the
            # tool-call clutter and label the spinner so the user knows buddy
            # is reading memory before saying hi.
            if self._in_auto_greet:
                label = "waking buddy up"
            elif self._workflow == "chat" or self.current_phase in ("", "idle"):
                label = "thinking"
            else:
                label = self.current_phase
            phase = f"{frame} {label}… ({meta})"
        else:
            phase = self.current_phase
        parts = [phase]
        parts.append(self._workflow)
        if self._workflow_supports_iter():
            parts.append(f"{self._max_iterations}×")
        if not self._spinner_active:
            total = self.input_tokens + self.output_tokens
            if total > 0:
                parts.append(_fmt_tokens(total))
        if self._active_session_dir is not None:
            parts.append(f"round {self._round_count}")
        if self._current_pane != "main":
            parts.append(f"pane: {self._current_pane}")
        elif self._agent_pane_order:
            parts.append(f"f4: pane ({len(self._agent_pane_order)})")
        return "  ·  ".join(parts)

    def _refresh_status(self) -> None:
        self.query_one("#status", Static).update(self._status_text())

    def _workflow_supports_iter(self) -> bool:
        wf = WORKFLOWS.get(self._workflow, {})
        return bool(wf.get("supports_iterations"))

    def _active_summary_line(self) -> str:
        wf = WORKFLOWS.get(self._workflow, {})
        required = wf.get("required_roles", [])
        agent_strs = []
        for role in required:
            p = self._active.get(role)
            agent_strs.append(f"{role}={p.name if p else '?'}")
        return f"[dim]workflow: {self._workflow}  ·  " + "  ·  ".join(agent_strs) + "[/dim]"

    # ---- Persona / workflow pickers --------------------------------------

    async def action_pick_personas(self) -> None:
        if self._current_worker is not None and not self._current_worker.is_finished:
            return
        self._library = load_personas(self.PERSONAS_DIR)
        wf = WORKFLOWS.get(self._workflow, {})
        roles_filter = wf.get("required_roles")

        def _on_close(result: dict[str, str] | None) -> None:
            if result is None:
                return
            self._active_names.update(result)
            self._active = resolve_active(self._library, self._active_names)
            self._save_current_config()
            self._refresh_status()

        self.push_screen(PersonaPicker(self._library, self._active_names, roles_filter), _on_close)

    async def action_pick_workflow(self) -> None:
        if self._current_worker is not None and not self._current_worker.is_finished:
            return

        def _on_close(result: dict | None) -> None:
            if result is None:
                return
            self._workflow = result["workflow"]
            self._max_iterations = result["max_iterations"]
            wf = WORKFLOWS.get(self._workflow, {})
            self._active = resolve_active(self._library, self._active_names)
            self._save_current_config()
            self._refresh_status()
            missing = [r for r in wf.get("required_roles", []) if r not in self._active]
            if missing:
                self.query_one("#main", RichLog).write(
                    f"[red]no persona available for: {', '.join(missing)}[/red]"
                )

        self.push_screen(WorkflowPicker(self._workflow, self._max_iterations), _on_close)

    def _save_current_config(self) -> None:
        save_config({
            "workflow": self._workflow,
            "max_iterations": self._max_iterations,
            "personas": self._active_names,
        })

    # ---- Input + slash commands ------------------------------------------

    async def action_smart_paste(self) -> None:
        log = self.query_one("#main", RichLog)
        ta = self.query_one("#brief", TextArea)

        # Image first
        try:
            img_proc = await asyncio.create_subprocess_exec(
                "wl-paste", "-t", "image/png",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            img_data, _ = await img_proc.communicate()
            if img_proc.returncode == 0 and img_data and len(img_data) > 100:
                clip_dir = Path.home() / ".cache" / "agent-loop" / "clipboard"
                clip_dir.mkdir(parents=True, exist_ok=True)
                ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                path = clip_dir / f"clip-{ts}.png"
                path.write_bytes(img_data)
                n = self._next_image_num
                self._next_image_num += 1
                self._image_buffer[n] = path
                ta.insert(f"[Image #{n}]")
                return
        except FileNotFoundError:
            log.write("[red]wl-paste not installed — install wl-clipboard for image paste[/red]")
            return
        except Exception as exc:
            log.write(f"[red]clipboard image read failed: {exc}[/red]")

        # Text fallback
        try:
            txt_proc = await asyncio.create_subprocess_exec(
                "wl-paste", "--no-newline",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            txt_data, _ = await txt_proc.communicate()
            if txt_proc.returncode == 0 and txt_data:
                text = txt_data.decode("utf-8", errors="replace")
                ta.insert(text)
        except Exception:
            pass

    def _flush_agent_line(self, agent: str) -> None:
        buf = self._line_buf.get(agent, "")
        if buf:
            self._write_agent_line(agent, buf)
            self._line_buf[agent] = ""

    def _write_agent_line(self, agent: str, line: str) -> None:
        """Buffer a completed line for markdown rendering.

        Lines accumulate in `_md_buf[agent]` until we hit a paragraph break
        (blank line), at which point we flush the chunk through Rich's
        Markdown renderer. Tool boundaries / phase ends / turn end also flush.
        """
        buf = self._md_buf.setdefault(agent, [])
        buf.append(line)
        # Paragraph break → flush. We keep the blank line out of the flushed
        # chunk; Markdown renders blocks separated by blank lines correctly
        # when each flush is one block.
        if line.strip() == "" and buf:
            self._flush_markdown(agent)

    def _flush_markdown(self, agent: str) -> None:
        """Render the agent's buffered markdown chunk to the canvas."""
        buf = self._md_buf.get(agent, [])
        if not buf:
            return
        self._md_buf[agent] = []
        # Strip the trailing blank line that triggered the flush (it served
        # its purpose as a delimiter — no need to render).
        while buf and buf[-1].strip() == "":
            buf.pop()
        if not buf:
            return
        text = "\n".join(buf)
        if not text.strip():
            return

        # Tool → text transition: assistant just finished an action and is
        # now speaking again. Insert a blank line so the answer doesn't sit
        # glued to the tool-call line.
        if self._last_was_tool:
            self._write_dual(agent, "")
            self._last_was_tool = False
        self._write_dual(agent, SubduedMarkdown(text))
        # Trailing blank so consecutive paragraphs aren't glued together.
        self._write_dual(agent, "")

    _IMG_TOKEN_RE = re.compile(r"\[Image #(\d+)\]")

    def _parse_input(self, raw: str) -> tuple[str, list[Path], str | None]:
        """Return (text, image_paths, slash_cmd).

        - [Image #N] tokens in the text are resolved to paths from self._image_buffer
          and stripped from the brief text the agents see.
        - /img <path> lines still work for explicit path attach (logged inline as a token too).
        - /accept and /new are slash commands.
        """
        images: list[Path] = []
        text_lines: list[str] = []
        slash_cmd: str | None = None
        log = self.query_one("#main", RichLog)

        # First pass: handle slash commands and /img path lines, leave [Image #N] for regex
        for line in raw.split("\n"):
            stripped = line.strip()
            if stripped.startswith("/img "):
                path_str = stripped[5:].strip().strip('"').strip("'")
                p = Path(path_str).expanduser()
                if p.exists() and p.is_file():
                    n = self._next_image_num
                    self._next_image_num += 1
                    self._image_buffer[n] = p.resolve()
                    images.append(p.resolve())
                else:
                    log.write(f"[red]image not found: {p}[/red]")
            elif stripped in ("/accept", "/done"):
                slash_cmd = "accept"
            elif stripped == "/new":
                slash_cmd = "new"
            elif stripped == "/debrief":
                slash_cmd = "debrief"
            else:
                text_lines.append(line)

        joined = "\n".join(text_lines)

        # Second pass: extract [Image #N] tokens
        for m in self._IMG_TOKEN_RE.finditer(joined):
            n = int(m.group(1))
            p = self._image_buffer.get(n)
            if p is not None and p not in images:
                images.append(p)
        # Strip the tokens so the agents see clean brief text
        clean = self._IMG_TOKEN_RE.sub("", joined).strip()

        return clean, images, slash_cmd

    def action_newline(self) -> None:
        ta = self.query_one("#brief", TextArea)
        if ta.disabled:
            return
        ta.insert("\n")

    # ---- Canvas scroll ---------------------------------------------------

    def action_scroll_up(self) -> None:
        rl = self.query_one("#main", RichLog)
        rl.auto_scroll = False  # pin in place while looking at history
        rl.scroll_page_up()

    # Mouse-wheel scroll: same sticky-bottom behavior as PageUp/PageDown so
    # new buddy output doesn't yank you back to the bottom while you're
    # reading history.
    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        try:
            self.query_one("#main", RichLog).auto_scroll = False
        except Exception:
            pass

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        try:
            rl = self.query_one("#main", RichLog)
            if rl.scroll_y >= rl.max_scroll_y - 1:
                rl.auto_scroll = True
        except Exception:
            pass

    def action_scroll_down(self) -> None:
        rl = self.query_one("#main", RichLog)
        rl.scroll_page_down()
        # If we're back at the bottom, resume sticky-to-bottom behavior.
        if rl.scroll_y >= rl.max_scroll_y - 1:
            rl.auto_scroll = True

    def action_scroll_top(self) -> None:
        rl = self.query_one("#main", RichLog)
        rl.auto_scroll = False
        rl.scroll_home()

    def action_scroll_bottom(self) -> None:
        rl = self.query_one("#main", RichLog)
        rl.scroll_end()
        rl.auto_scroll = True

    # ---- Per-agent pane navigation (F4) ----------------------------------

    def _ensure_agent_log(self, agent: str) -> RichLog:
        """Lazy-create a RichLog for an agent the first time we see one of its events."""
        log_id = f"pane-{agent}"
        try:
            return self.query_one(f"#{log_id}", RichLog)
        except Exception:
            pass
        pane = RichLog(
            id=log_id,
            wrap=True,
            markup=True,
            highlight=False,
            auto_scroll=True,
            classes="agent-pane",
        )
        switcher = self.query_one("#canvas", ContentSwitcher)
        switcher.mount(pane)
        # ContentSwitcher only enforces "hide non-current children" when
        # `current` changes — not on mount. Without this, the new pane renders
        # on top of #main and _write_dual's twin writes both show up.
        if self._current_pane != agent:
            pane.display = False
        if agent not in self._agent_pane_order:
            self._agent_pane_order.append(agent)
            self._refresh_status()
        return pane

    def _write_dual(self, agent: str, renderable) -> None:
        """Write a renderable to both the main canvas and the agent's pane."""
        self.query_one("#main", RichLog).write(renderable)
        self._ensure_agent_log(agent).write(renderable)

    def _write_all_panes(self, renderable) -> None:
        """Write to main + every known agent pane (for user msgs, milestones, etc.)."""
        self.query_one("#main", RichLog).write(renderable)
        for agent in self._agent_pane_order:
            try:
                self.query_one(f"#pane-{agent}", RichLog).write(renderable)
            except Exception:
                pass

    def action_cycle_pane(self) -> None:
        """F4: cycle through main → A1 → A2 → … → main."""
        if not self._agent_pane_order:
            return  # only main exists, nothing to cycle
        seq = ["main"] + self._agent_pane_order
        try:
            idx = seq.index(self._current_pane)
        except ValueError:
            idx = 0
        self._current_pane = seq[(idx + 1) % len(seq)]
        target = "main" if self._current_pane == "main" else f"pane-{self._current_pane}"
        self.query_one("#canvas", ContentSwitcher).current = target
        self._refresh_status()

    async def action_quit(self) -> None:
        """Override the default quit: in chat mode with real activity, fire the
        session-close hook (write summary.md + append to session_log.md) before
        exiting. Second press during wrap-up is an escape hatch.
        """
        if self._exiting:
            # Second press while wrap-up is in flight — force exit.
            self.exit()
            return

        # No wrap-up needed if we weren't in chat or the user never engaged.
        if self._workflow != "chat" or self._user_message_count == 0:
            self.exit()
            return

        self._exiting = True

        log = self.query_one("#main", RichLog)
        log.write("")
        log.write("")
        log.write("[#8fb38f]✦ wrapping up — buddy is writing the session summary…[/#8fb38f]")
        log.write("")

        # Cancel any in-flight worker. The wrap-up needs the persistent
        # session-id, which the existing worker is busy holding.
        if self._current_worker is not None and not self._current_worker.is_finished:
            self._current_worker.cancel()

        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        wrap_msg = f"{WRAP_UP_SENTINEL}{timestamp}"
        self._current_worker = self.run_worker(
            self._wrap_up_and_exit(wrap_msg), exclusive=True,
        )

    async def _wrap_up_and_exit(self, wrap_msg: str) -> None:
        """Run the wrap-up turn, then exit no matter what (timeout-bounded)."""
        try:
            # 30-second timeout so a stuck claude doesn't trap the user.
            await asyncio.wait_for(self._run(wrap_msg, []), timeout=30.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception:
            # Don't let any exception swallow the exit — better to lose a
            # summary than to hang at quit time.
            pass
        finally:
            self.exit()

    def action_submit(self) -> None:
        ta = self.query_one("#brief", TextArea)
        # If the slash-command picker is open, Enter commits the highlighted
        # command into the textarea before the normal submit flow runs.
        try:
            picker = self.query_one(CommandPicker)
        except Exception:
            picker = None
        if picker is not None and picker.is_visible:
            sel = picker.selected_command()
            if sel:
                ta.text = sel
            picker.hide()
        raw = ta.text
        if not raw.strip():
            return
        text, images, slash_cmd = self._parse_input(raw)
        log = self.query_one("#main", RichLog)

        # Handle slash commands (always immediate — no queueing)
        if slash_cmd == "accept":
            ta.text = ""
            self._image_buffer.clear()
            if self._active_session_dir:
                log.write("")
                log.write(f"[green]session accepted: {self._active_session_dir}[/green]")
                self._active_session_dir = None
                self._round_count = 0
            else:
                log.write("[dim italic]no active session to accept[/dim italic]")
            self._refresh_status()
            return

        if slash_cmd == "new":
            ta.text = ""
            self._image_buffer.clear()
            if self._active_session_dir:
                log.write(f"[dim italic]session abandoned: {self._active_session_dir}[/dim italic]")
            self._active_session_dir = None
            self._round_count = 0
            self._refresh_status()
            log.write("[dim italic]fresh session armed.[/dim italic]")
            return

        if slash_cmd == "debrief":
            ta.text = ""
            self._image_buffer.clear()
            if self._workflow != "chat":
                log.write("[dim italic]/debrief only works in chat. Wait for the workflow to finish.[/dim italic]")
                return
            if self._last_workflow_session_dir is None:
                log.write("[dim italic]nothing to debrief — no workflow has run yet this session.[/dim italic]")
                return
            # Fire as a chat turn with the debrief sentinel.
            debrief_msg = f"{DEBRIEF_SENTINEL}{self._last_workflow_session_dir}"
            # Echo a user-visible marker so the canvas shows what was asked.
            log.write("")
            log.write("")
            log.write(f"[bold]› /debrief[/bold]  [dim italic]{self._last_workflow_session_dir.name}[/dim italic]")
            log.write("")
            self._user_message_count += 1
            self._start_spinner()
            self._refresh_status()
            self._current_worker = self.run_worker(self._run(debrief_msg, []), exclusive=True)
            return

        if not text and not images:
            return

        ta.text = ""
        # Drop consumed image entries; keep buffer numbering monotonic so the user
        # never sees [Image #1] reused for a different file mid-session.
        self._image_buffer.clear()

        # If a worker is in flight, queue this submission. _run's finally
        # block will drain the queue when it's done.
        if self._current_worker is not None and not self._current_worker.is_finished:
            self._pending_submits.append((text, images))
            preview = text[:70] + ("…" if len(text) > 70 else "")
            log.write("")
            log.write(f"[dim italic](queued: {preview})[/dim italic]")
            return

        self._submit_now(text, images)

    def _submit_now(self, text: str, images: list[Path]) -> None:
        """Echo the user's message, start the spinner, kick off a worker."""
        log = self.query_one("#main", RichLog)
        self._last_was_tool = False
        self._user_message_count += 1
        # User initiated a turn — out of auto-greet mode regardless.
        self._in_auto_greet = False
        self._start_spinner()
        self._refresh_status()
        prefix = "›" if self._workflow == "chat" else (
            "›" if self._active_session_dir is None else "›› (feedback)"
        )
        suffix = f"  [dim italic]({len(images)} image{'s' if len(images) != 1 else ''})[/dim italic]" if images else ""
        log.write(f"[bold]{prefix} {text}[/bold]{suffix}")
        log.write("")
        self._current_worker = self.run_worker(self._run(text, images), exclusive=True)

    # ---- Round execution -------------------------------------------------

    async def _run(self, text: str, image_paths: list[Path] | None = None) -> None:
        log = self.query_one("#main", RichLog)
        try:
            if self._active_session_dir is None:
                brief = text
                feedback = None
                session_dir = None
            else:
                # On continuation, original brief stays; the new text is feedback.
                try:
                    brief = (self._active_session_dir / "brief.md").read_text()
                except OSError:
                    brief = text
                feedback = text
                session_dir = self._active_session_dir

            session_dir_seen: Path | None = None

            async for ev in run_round(
                brief=brief,
                workspace=self.workspace,
                active_personas=self._active,
                workflow_name=self._workflow,
                max_iterations=self._max_iterations,
                image_paths=image_paths,
                session_dir=session_dir,
                feedback=feedback,
            ):
                if isinstance(ev, PhaseStart):
                    for a in list(self._line_buf):
                        self._flush_agent_line(a)
                    self.current_phase = ev.label
                    self._refresh_status()
                    # Chat reads as a continuous transcript — no phase label
                    # per turn. For workflows, render the label as a dim
                    # divider so it reads as a section break, not a shouting
                    # title that competes with the agent's actual output.
                    if self._workflow != "chat":
                        log.write("")
                        log.write(f"[dim]── {ev.label} ──[/dim]")
                elif isinstance(ev, PhaseEnd):
                    for a in list(self._line_buf):
                        self._flush_agent_line(a)
                    for a in list(self._md_buf):
                        self._flush_markdown(a)
                elif isinstance(ev, ToolStart):
                    # About to invoke a tool — flush any in-progress text so
                    # the rendered paragraph appears before the tool call line.
                    for a in list(self._line_buf):
                        self._flush_agent_line(a)
                    for a in list(self._md_buf):
                        self._flush_markdown(a)
                elif isinstance(ev, TextChunk):
                    # First sign of actual buddy output ends the auto-greet
                    # boot phase. From here on, tool calls render normally.
                    if self._in_auto_greet:
                        self._in_auto_greet = False
                        self._refresh_status()
                    self._line_buf.setdefault(ev.agent, "")
                    self._line_buf[ev.agent] += ev.text
                    while "\n" in self._line_buf[ev.agent]:
                        line, rest = self._line_buf[ev.agent].split("\n", 1)
                        self._write_agent_line(ev.agent, line)
                        self._line_buf[ev.agent] = rest
                elif isinstance(ev, ToolCall):
                    # Suppress the dim Read/Bash/Write lines during the
                    # auto-greet boot — the spinner is the only indicator
                    # while buddy reads memory.
                    if self._in_auto_greet:
                        continue
                    # Flush any text before the tool call line.
                    for a in list(self._md_buf):
                        self._flush_markdown(a)
                    color = AGENT_COLORS.get(ev.agent, "white")
                    # Right-pad the tool name to 7 cols so summaries align in
                    # a clean second column. Visual hierarchy: indent +
                    # padded-tool + summary.
                    tool_col = f"{ev.tool:<7}"
                    label = f"  {tool_col} {ev.summary}" if ev.summary else f"  {tool_col}"
                    self._write_dual(ev.agent, Text(label, style=f"dim {color}"))
                    self._last_was_tool = True
                elif isinstance(ev, TokenUpdate):
                    self._turn_input_tokens = ev.input_tokens
                    self._turn_output_tokens = ev.output_tokens
                    # Live update — only re-render the status if spinner is up
                    # (the tick loop refreshes it 10x/sec anyway, but this
                    # avoids a one-frame stale display when tokens first arrive).
                    if self._spinner_active:
                        self._refresh_status()
                elif isinstance(ev, AgentDone):
                    self._flush_agent_line(ev.agent)
                    if ev.input_tokens or ev.output_tokens:
                        self.input_tokens += ev.input_tokens
                        self.output_tokens += ev.output_tokens
                        self._refresh_status()
                elif isinstance(ev, AgentError):
                    log.write(f"[red]{ev.agent} error: {ev.text}[/red]")
                elif isinstance(ev, SystemMsg):
                    if ev.text:
                        # Filter out meta dumps that already live in the status bar.
                        low = ev.text.lower()
                        skip_prefixes = (
                            "session:", "workspace:", "agents:",
                            "round ", "feedback for this round:",
                        )
                        if not any(low.startswith(p) for p in skip_prefixes):
                            log.write(f"[dim italic]{ev.text}[/dim italic]")
                elif isinstance(ev, Verdict):
                    if ev.text.startswith("CONVERGED"):
                        log.write(f"[green]{ev.text}[/green]")
                    elif ev.text.startswith("STUCK"):
                        log.write(f"[red]{ev.text}[/red]")
                    else:
                        log.write(f"[dim italic]{ev.text}[/dim italic]")
                elif isinstance(ev, Done):
                    session_dir_seen = ev.session_dir
                    # Chat produces no draft.md — skip the artifact pointer.
                    if self._workflow != "chat":
                        log.write("")
                        log.write(f"[dim]→ {ev.session_dir}/draft.md[/dim]")
        except Exception as exc:
            log.write(f"[bold red]error: {exc}[/bold red]")
        finally:
            for a in list(self._line_buf):
                self._flush_agent_line(a)
            for a in list(self._md_buf):
                self._flush_markdown(a)
            self._stop_spinner()
            self._last_was_tool = False
            self._in_code_block.clear()
            self._prev_was_list_item.clear()
            self._in_auto_greet = False
            self.current_phase = "idle"
            # Promote to active session for follow-up rounds
            if session_dir_seen is not None:
                self._active_session_dir = session_dir_seen
                self._round_count += 1

            # If a buddy-launched workflow just finished, revert to chat so the
            # next user message goes back to buddy (front-of-house).
            if self._workflow_origin is not None and self._workflow != self._workflow_origin:
                # Remember where the workflow wrote so /debrief can find it.
                if session_dir_seen is not None:
                    self._last_workflow_session_dir = session_dir_seen
                origin = self._workflow_origin
                self._workflow_origin = None
                self._workflow = origin
                # Restore the user's original workspace if we overrode it.
                if self._workspace_origin is not None:
                    self.workspace = self._workspace_origin
                    self._workspace_origin = None
                self._active_session_dir = None
                self._round_count = 0
                log.write("")
                log.write(f"[#8fb38f]✦ back to chat with buddy[/#8fb38f]  [dim italic] · type /debrief to review[/dim italic]")

            self._refresh_status()
            ta = self.query_one("#brief", TextArea)
            ta.focus()

            # Drain any queued submissions (user typed + Enter'd during the run).
            if self._pending_submits:
                next_text, next_images = self._pending_submits.pop(0)
                # call_after_refresh defers to the next event-loop tick so the
                # current worker's finalization completes before we spawn the
                # next one (exclusive=True would otherwise cancel ourselves).
                self.call_after_refresh(self._submit_now, next_text, next_images)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="agent-loop", description="Multi-agent writing TUI")
    parser.add_argument(
        "-w", "--workspace",
        default=None,
        help="working root for the agents (default: $PWD)",
    )
    args = parser.parse_args()

    ws_raw = args.workspace or os.environ.get("AGENT_LOOP_WORKSPACE") or os.getcwd()
    workspace = Path(ws_raw).expanduser().resolve()
    if not workspace.is_dir():
        print(f"workspace does not exist: {workspace}", file=sys.stderr)
        sys.exit(1)

    app = AgentLoopApp(workspace=workspace)
    # Mouse on — gets us scroll-wheel + click-to-focus. Tradeoff is that
    # Textual now captures plain click-drag for its own purposes, so native
    # terminal text selection requires Shift+drag in Ghostty (Ghostty's
    # built-in bypass for app mouse-capture). Ctrl+Shift+C copies. The TUI's
    # own selection (drag + Ctrl+C) also works for highlighting within widgets.
    app.run(mouse=True)


if __name__ == "__main__":
    main()
