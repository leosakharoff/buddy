"""Event types yielded by orchestrator and workflow modules.

Extracted into its own module so workflows can import event types without
circular imports against the dispatcher.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .agents import AgentDone, AgentError, AgentEvent, TextChunk, ToolCall  # re-export


@dataclass
class PhaseStart:
    label: str


@dataclass
class PhaseEnd:
    label: str


@dataclass
class SystemMsg:
    text: str


@dataclass
class Verdict:
    text: str


@dataclass
class Done:
    session_dir: Path
    verdict: str


Event = AgentEvent | PhaseStart | PhaseEnd | SystemMsg | Verdict | Done


__all__ = [
    "AgentDone",
    "AgentError",
    "AgentEvent",
    "Done",
    "Event",
    "PhaseEnd",
    "PhaseStart",
    "SystemMsg",
    "TextChunk",
    "ToolCall",
    "Verdict",
]
