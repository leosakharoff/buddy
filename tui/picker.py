"""Modal screens for selecting workflow and personas-per-role."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, RadioButton, RadioSet, Static

from .library import Persona, group_by_role
from .workflows import WORKFLOWS, list_workflows


# ---- Persona picker -------------------------------------------------------


class PersonaPicker(ModalScreen[dict[str, str] | None]):
    """Returns {role: persona_name} on apply, None on cancel. Only shows roles in `roles_filter`."""

    CSS = """
    PersonaPicker {
        align: center middle;
    }
    PersonaPicker > Vertical {
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        width: 90;
        max-height: 80%;
    }
    .picker-title {
        text-style: bold;
        padding-bottom: 1;
    }
    .picker-role {
        text-style: bold;
        color: $accent;
        margin-top: 1;
    }
    .picker-hint {
        color: $text-muted;
        text-style: italic;
        padding-bottom: 1;
    }
    RadioSet {
        background: $surface;
        border: none;
        padding-left: 2;
    }
    Horizontal.picker-buttons {
        align: right middle;
        height: auto;
        padding-top: 1;
    }
    Button {
        margin-left: 2;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(
        self,
        personas: list[Persona],
        current: dict[str, str],
        roles_filter: list[str] | None = None,
    ):
        super().__init__()
        self.library = personas
        self.current = current
        self.roles_filter = roles_filter  # if None, show all roles found in library
        self._by_role = group_by_role(personas)

    def _roles_to_show(self) -> list[str]:
        if self.roles_filter:
            return [r for r in self.roles_filter if r in self._by_role]
        return sorted(self._by_role.keys())

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Pick personas for the next round (F2)", classes="picker-title")
            yield Static(
                "Choices persist across sessions. Add new personas with persona-builder.sh.",
                classes="picker-hint",
            )
            with VerticalScroll():
                for role in self._roles_to_show():
                    candidates = self._by_role.get(role, [])
                    if not candidates:
                        yield Static(f"{role.capitalize()}: (no personas available)", classes="picker-role")
                        continue
                    yield Static(f"{role.capitalize()}:", classes="picker-role")
                    current_name = self.current.get(role)
                    with RadioSet(id=f"role-{role}"):
                        for p in candidates:
                            label = f"{p.name}  —  {p.description}" if p.description else p.name
                            btn = RadioButton(label, value=(p.name == current_name))
                            btn.persona_name = p.name
                            yield btn
            with Horizontal(classes="picker-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Apply", id="apply", variant="primary")

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_apply(self) -> None:
        choices: dict[str, str] = {}
        for role in self._roles_to_show():
            try:
                rs = self.query_one(f"#role-{role}", RadioSet)
            except Exception:
                continue
            pressed = rs.pressed_button
            if pressed is not None and hasattr(pressed, "persona_name"):
                choices[role] = pressed.persona_name
        self.dismiss(choices)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.action_cancel()
        elif event.button.id == "apply":
            self.action_apply()


# ---- Workflow picker ------------------------------------------------------


class WorkflowPicker(ModalScreen[dict | None]):
    """Returns {'workflow': name, 'max_iterations': int} on apply, None on cancel."""

    CSS = """
    WorkflowPicker {
        align: center middle;
    }
    WorkflowPicker > Vertical {
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        width: 90;
        max-height: 80%;
    }
    .picker-title {
        text-style: bold;
        padding-bottom: 1;
    }
    .picker-section {
        text-style: bold;
        color: $accent;
        margin-top: 1;
    }
    .picker-hint {
        color: $text-muted;
        text-style: italic;
        padding-bottom: 1;
    }
    RadioSet {
        background: $surface;
        border: none;
        padding-left: 2;
    }
    Input {
        margin-left: 2;
        width: 12;
    }
    Horizontal.picker-buttons {
        align: right middle;
        height: auto;
        padding-top: 1;
    }
    Button {
        margin-left: 2;
    }
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(self, current_workflow: str, current_max_iter: int):
        super().__init__()
        self.current_workflow = current_workflow
        self.current_max_iter = current_max_iter

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Pick workflow (F3)", classes="picker-title")
            yield Static(
                "Drop a .py file in tui/workflows/ to add a new workflow. Restart to load it.",
                classes="picker-hint",
            )
            yield Static("Workflow:", classes="picker-section")
            with VerticalScroll():
                with RadioSet(id="workflow-set"):
                    for wf in list_workflows():
                        name = wf["name"]
                        desc = wf.get("description", "")
                        roles = ", ".join(wf.get("required_roles", []))
                        iter_note = ""
                        if wf.get("supports_iterations"):
                            iter_note = f" · iterates (default {wf.get('default_max_iterations', 1)})"
                        label = f"{name}{iter_note}\n    {desc}\n    roles: {roles}"
                        btn = RadioButton(label, value=(name == self.current_workflow))
                        btn.workflow_name = name
                        yield btn
            with Vertical(id="iter-section"):
                yield Static("Iterations (writer + reviewer passes before pinging you):", classes="picker-section")
                yield Input(value=str(self.current_max_iter), id="max-iter-input")
            with Horizontal(classes="picker-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Apply", id="apply", variant="primary")

    def on_mount(self) -> None:
        self._update_iter_visibility(self.current_workflow)

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id != "workflow-set":
            return
        pressed = event.pressed
        if pressed is not None and hasattr(pressed, "workflow_name"):
            self._update_iter_visibility(pressed.workflow_name)

    def _update_iter_visibility(self, workflow_name: str) -> None:
        wf = WORKFLOWS.get(workflow_name, {})
        supports = bool(wf.get("supports_iterations"))
        try:
            section = self.query_one("#iter-section", Vertical)
            section.display = supports
        except Exception:
            pass

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_apply(self) -> None:
        rs = self.query_one("#workflow-set", RadioSet)
        pressed = rs.pressed_button
        if pressed is None or not hasattr(pressed, "workflow_name"):
            self.dismiss(None)
            return
        try:
            max_iter = int(self.query_one("#max-iter-input", Input).value or "3")
            if max_iter < 1:
                max_iter = 1
            if max_iter > 20:
                max_iter = 20
        except ValueError:
            max_iter = 3
        self.dismiss({"workflow": pressed.workflow_name, "max_iterations": max_iter})

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.action_cancel()
        elif event.button.id == "apply":
            self.action_apply()
