"""Textual TUI for agent-loop."""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, RichLog, Static, TextArea

from .agents import AgentDone, AgentError, TextChunk, ToolCall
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


AGENT_COLORS = {
    "A1": "cyan",
    "A2": "yellow",
    "REVIEW": "green",
    "MOD": "red1",
}


class AgentLoopApp(App):
    CSS = """
    Screen {
        layout: vertical;
    }
    Header {
        background: $panel;
    }
    #main {
        background: $surface;
        border: solid $primary;
        height: 1fr;
        padding: 0 1;
    }
    #status {
        height: 1;
        background: $panel;
        color: $text;
        padding: 0 1;
    }
    #brief {
        height: 6;
        border: solid $accent;
    }
    """

    BINDINGS = [
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("ctrl+s", "submit", "Send", priority=True),
        Binding("ctrl+v", "smart_paste", "Paste (image-aware)", priority=True),
        Binding("f2", "pick_personas", "Personas", priority=True),
        Binding("f3", "pick_workflow", "Workflow", priority=True),
        Binding("escape", "quit", "Quit"),
    ]

    TITLE = "agent-loop"
    PERSONAS_DIR = Path(__file__).resolve().parent.parent / "personas"

    def __init__(self, workspace: Path):
        super().__init__()
        self.workspace = workspace
        self.cost = 0.0
        self.current_phase = "idle"
        self._line_buf: dict[str, str] = {}
        self._current_worker = None
        self._pending_images: list[Path] = []

        # Config + library
        self._library: list[Persona] = load_personas(self.PERSONAS_DIR)
        cfg = load_config()
        self._workflow: str = cfg["workflow"]
        self._max_iterations: int = cfg["max_iterations"]
        self._active_names: dict[str, str] = cfg["personas"]
        self._active: dict[str, Persona] = resolve_active(self._library, self._active_names)

        # Session continuity
        self._active_session_dir: Path | None = None
        self._round_count: int = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield RichLog(id="main", wrap=True, markup=True, highlight=False, auto_scroll=True)
        yield Static(self._status_text(), id="status")
        yield TextArea(id="brief", text="", show_line_numbers=False)
        yield Footer()

    def on_mount(self) -> None:
        log = self.query_one("#main", RichLog)
        log.write(f"[dim]workspace: {self.workspace}[/dim]")
        log.write(self._active_summary_line())
        log.write(
            "[dim]Ctrl+S send  ·  F2 personas  ·  F3 workflow  ·  Ctrl+V paste image/text  ·  /accept finalize  ·  /new fresh session[/dim]"
        )
        log.write("[dim]ready.[/dim]")
        self.query_one("#brief", TextArea).focus()
        self.sub_title = str(self.workspace)
        self._refresh_status()

    # ---- Status / header --------------------------------------------------

    def _status_text(self) -> str:
        parts = [f" {self.current_phase}"]
        parts.append(f"wf: {self._workflow}")
        if self._workflow_supports_iter():
            parts.append(f"iter: {self._max_iterations}")
        parts.append(f"~${self.cost:.2f} api-equiv")
        if self._pending_images:
            parts.append(f"{len(self._pending_images)} img")
        if self._active_session_dir is not None:
            parts.append(f"round {self._round_count} active — /accept to finalize")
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
            log = self.query_one("#main", RichLog)
            log.write("")
            log.write(self._active_summary_line())
            log.write("")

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
            # Ensure each required role has a chosen persona
            self._active = resolve_active(self._library, self._active_names)
            self._save_current_config()
            self._refresh_status()
            log = self.query_one("#main", RichLog)
            log.write("")
            log.write(self._active_summary_line())
            missing = [r for r in wf.get("required_roles", []) if r not in self._active]
            if missing:
                log.write(f"[red]  no persona available for: {', '.join(missing)} — add one via persona-builder.sh[/red]")
            log.write("")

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
                self._pending_images.append(path)
                self._refresh_status()
                log.write(f"[dim]  + image from clipboard → {path}[/dim]")
                return
        except FileNotFoundError:
            log.write("[red]wl-paste not installed — install wl-clipboard for image paste[/red]")
            return
        except Exception as exc:
            log.write(f"[red]clipboard image read failed: {exc}[/red]")

        try:
            txt_proc = await asyncio.create_subprocess_exec(
                "wl-paste", "--no-newline",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            txt_data, _ = await txt_proc.communicate()
            if txt_proc.returncode == 0 and txt_data:
                text = txt_data.decode("utf-8", errors="replace")
                self.query_one("#brief", TextArea).insert(text)
        except Exception:
            pass

    def _flush_agent_line(self, agent: str) -> None:
        buf = self._line_buf.get(agent, "")
        if buf:
            color = AGENT_COLORS.get(agent, "white")
            self.query_one("#main", RichLog).write(Text(buf, style=color))
            self._line_buf[agent] = ""

    def _parse_input(self, raw: str) -> tuple[str, list[Path], str | None]:
        """Return (text, image_paths, slash_cmd). slash_cmd is one of: 'accept', 'new', None."""
        images: list[Path] = list(self._pending_images)
        text_lines: list[str] = []
        slash_cmd: str | None = None
        log = self.query_one("#main", RichLog)
        for line in raw.split("\n"):
            stripped = line.strip()
            if stripped.startswith("/img "):
                path_str = stripped[5:].strip().strip('"').strip("'")
                p = Path(path_str).expanduser()
                if p.exists() and p.is_file():
                    images.append(p.resolve())
                    log.write(f"[dim]  + image: {p}[/dim]")
                else:
                    log.write(f"[red]  image not found: {p}[/red]")
            elif stripped == "/clear-img":
                images.clear()
                log.write("[dim]  cleared image attachments[/dim]")
            elif stripped in ("/accept", "/done"):
                slash_cmd = "accept"
            elif stripped == "/new":
                slash_cmd = "new"
            else:
                text_lines.append(line)
        return "\n".join(text_lines).strip(), images, slash_cmd

    def action_submit(self) -> None:
        ta = self.query_one("#brief", TextArea)
        raw = ta.text
        if not raw.strip():
            return
        if self._current_worker is not None and not self._current_worker.is_finished:
            return
        text, images, slash_cmd = self._parse_input(raw)
        log = self.query_one("#main", RichLog)

        # Handle slash commands
        if slash_cmd == "accept":
            ta.text = ""
            self._pending_images = []
            if self._active_session_dir:
                log.write("")
                log.write(f"[bold green]session accepted: {self._active_session_dir}[/bold green]")
                self._active_session_dir = None
                self._round_count = 0
            else:
                log.write("[dim](no active session to accept)[/dim]")
            self._refresh_status()
            return

        if slash_cmd == "new":
            ta.text = ""
            self._pending_images = []
            if self._active_session_dir:
                log.write(f"[dim]session abandoned: {self._active_session_dir}[/dim]")
            self._active_session_dir = None
            self._round_count = 0
            self._refresh_status()
            log.write("[dim]fresh session armed. submit your next brief.[/dim]")
            return

        if not text and not images:
            return

        ta.text = ""
        ta.disabled = True
        self._pending_images = []
        self._refresh_status()

        log.write("")
        if images:
            log.write(f"[dim]({len(images)} image(s) attached)[/dim]")
        if self._active_session_dir is None:
            log.write(f"[bold magenta]> {text}[/bold magenta]")
        else:
            log.write(f"[bold magenta]>> feedback (round {self._round_count + 1}): {text}[/bold magenta]")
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
                    log.write(f"[bold]── {ev.label} ──[/bold]")
                elif isinstance(ev, PhaseEnd):
                    for a in list(self._line_buf):
                        self._flush_agent_line(a)
                elif isinstance(ev, TextChunk):
                    self._line_buf.setdefault(ev.agent, "")
                    self._line_buf[ev.agent] += ev.text
                    while "\n" in self._line_buf[ev.agent]:
                        line, rest = self._line_buf[ev.agent].split("\n", 1)
                        color = AGENT_COLORS.get(ev.agent, "white")
                        log.write(Text(line, style=color))
                        self._line_buf[ev.agent] = rest
                elif isinstance(ev, ToolCall):
                    color = AGENT_COLORS.get(ev.agent, "white")
                    if ev.summary:
                        log.write(Text(f"  [{ev.tool}] {ev.summary}", style=f"dim italic {color}"))
                    else:
                        log.write(Text(f"  [{ev.tool}]", style=f"dim italic {color}"))
                elif isinstance(ev, AgentDone):
                    self._flush_agent_line(ev.agent)
                    if ev.cost_usd:
                        self.cost += ev.cost_usd
                        self._refresh_status()
                elif isinstance(ev, AgentError):
                    log.write(f"[bold red]{ev.agent} error: {ev.text}[/bold red]")
                elif isinstance(ev, SystemMsg):
                    if ev.text:
                        log.write(f"[dim]{ev.text}[/dim]")
                elif isinstance(ev, Verdict):
                    color = "green" if ev.text.startswith("CONVERGED") else "red"
                    log.write(f"[bold {color}]{ev.text}[/bold {color}]")
                elif isinstance(ev, Done):
                    session_dir_seen = ev.session_dir
                    log.write("")
                    log.write(f"[bold green]round done.[/bold green]  draft: {ev.session_dir}/draft.md")
                    log.write("[dim]submit feedback for another iteration, or /accept to finalize, /new for fresh session.[/dim]")
        except Exception as exc:
            log.write(f"[bold red]error: {exc}[/bold red]")
        finally:
            for a in list(self._line_buf):
                self._flush_agent_line(a)
            self.current_phase = "idle"
            # Promote to active session for follow-up rounds
            if session_dir_seen is not None:
                self._active_session_dir = session_dir_seen
                self._round_count += 1
            self._refresh_status()
            ta = self.query_one("#brief", TextArea)
            ta.disabled = False
            ta.focus()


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
    app.run()


if __name__ == "__main__":
    main()
