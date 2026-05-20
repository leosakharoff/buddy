"""Workflow registry.

Each workflow module exports:
    metadata: dict with name, description, required_roles, supports_iterations
    run: async generator with the signature documented below.

To add a workflow: drop a .py file in this directory and add it to WORKFLOWS.
"""
from __future__ import annotations

from typing import Any, Callable

from . import chat, code_iter, solo, writer_editor, writer_editor_iter


WORKFLOWS: dict[str, dict[str, Any]] = {
    chat.METADATA["name"]: {**chat.METADATA, "run": chat.run},
    writer_editor.METADATA["name"]: {**writer_editor.METADATA, "run": writer_editor.run},
    writer_editor_iter.METADATA["name"]: {**writer_editor_iter.METADATA, "run": writer_editor_iter.run},
    code_iter.METADATA["name"]: {**code_iter.METADATA, "run": code_iter.run},
    solo.METADATA["name"]: {**solo.METADATA, "run": solo.run},
}


def list_workflows() -> list[dict[str, Any]]:
    return list(WORKFLOWS.values())


def get_workflow(name: str) -> dict[str, Any] | None:
    return WORKFLOWS.get(name)


DEFAULT_WORKFLOW = "chat"
