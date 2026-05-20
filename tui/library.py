"""Persona library — loads personas from disk, parses YAML frontmatter, groups by role."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Persona:
    name: str
    path: Path
    role: str
    vendor: str
    description: str = ""
    model: str | None = None
    body: str = field(default="", repr=False)


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Return (metadata, body). If no frontmatter, metadata is empty and body is full text."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    block, body = m.group(1), m.group(2)
    meta: dict[str, str] = {}
    for line in block.split("\n"):
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body


def load_personas(personas_dir: Path) -> list[Persona]:
    """Scan personas_dir/*.md and return parsed Persona objects, sorted by role then name."""
    out: list[Persona] = []
    for f in sorted(personas_dir.glob("*.md")):
        try:
            text = f.read_text()
        except OSError:
            continue
        meta, body = _parse_frontmatter(text)
        if not meta:
            # Skip files without frontmatter — they're not library personas
            continue
        out.append(Persona(
            name=meta.get("name", f.stem),
            path=f,
            role=meta.get("role", "?"),
            vendor=meta.get("vendor", "?"),
            description=meta.get("description", ""),
            model=meta.get("model") or None,
            body=body,
        ))
    out.sort(key=lambda p: (p.role, p.name))
    return out


def group_by_role(personas: list[Persona]) -> dict[str, list[Persona]]:
    """Group personas by role for picker display."""
    groups: dict[str, list[Persona]] = {}
    for p in personas:
        groups.setdefault(p.role, []).append(p)
    return groups


# ---- Active selection persistence ------------------------------------------

CONFIG_DIR = Path.home() / ".config" / "agent-loop"
ACTIVE_FILE = CONFIG_DIR / "active.json"

DEFAULT_PERSONAS = {
    "buddy": "buddy",
    "researcher": "researcher",
    "writer": "writer",
    "reviewer": "reviewer",
    "moderator": "moderator",
    "planner": "planner-code",
    "implementer": "implementer",
}

DEFAULT_CONFIG = {
    "workflow": "chat",
    "max_iterations": 3,
    "personas": dict(DEFAULT_PERSONAS),
}


def load_config() -> dict:
    """Load persisted config. Backward-compat: old format was just {role: name} flat dict."""
    out = {
        "workflow": DEFAULT_CONFIG["workflow"],
        "max_iterations": DEFAULT_CONFIG["max_iterations"],
        "personas": dict(DEFAULT_PERSONAS),
    }
    try:
        if not ACTIVE_FILE.exists():
            return out
        data = json.loads(ACTIVE_FILE.read_text())
        if not isinstance(data, dict):
            return out
        # New format: {"workflow": ..., "max_iterations": ..., "personas": {...}}
        if "personas" in data and isinstance(data["personas"], dict):
            out["personas"].update({k: v for k, v in data["personas"].items() if isinstance(v, str)})
            if isinstance(data.get("workflow"), str):
                out["workflow"] = data["workflow"]
            if isinstance(data.get("max_iterations"), int) and data["max_iterations"] >= 1:
                out["max_iterations"] = data["max_iterations"]
            return out
        # Old format: flat {role: name} dict
        out["personas"].update({k: v for k, v in data.items() if isinstance(v, str)})
        return out
    except (OSError, json.JSONDecodeError):
        return out


def save_config(config: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        clean = {
            "workflow": config.get("workflow", DEFAULT_CONFIG["workflow"]),
            "max_iterations": int(config.get("max_iterations", DEFAULT_CONFIG["max_iterations"])),
            "personas": dict(config.get("personas") or DEFAULT_PERSONAS),
        }
        ACTIVE_FILE.write_text(json.dumps(clean, indent=2))
    except OSError:
        pass


# Backward-compat shims for code still using the old API
def load_active() -> dict[str, str]:
    return dict(load_config()["personas"])


def save_active(active: dict[str, str]) -> None:
    cfg = load_config()
    cfg["personas"].update(active)
    save_config(cfg)


def resolve_active(
    personas: list[Persona],
    active: dict[str, str],
) -> dict[str, Persona]:
    """Resolve {role: name} to {role: Persona}, falling back to the first persona of that role."""
    by_role = group_by_role(personas)
    out: dict[str, Persona] = {}
    for role, name in active.items():
        candidates = by_role.get(role, [])
        if not candidates:
            continue
        found = next((p for p in candidates if p.name == name), None)
        out[role] = found or candidates[0]
    # Also resolve any roles we have personas for but no active selection
    for role, candidates in by_role.items():
        if role not in out and candidates:
            out[role] = candidates[0]
    return out
