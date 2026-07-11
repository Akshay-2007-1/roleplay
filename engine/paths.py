"""Active-project root resolution.

Previously `ROOT = Path(__file__).parent.parent` was defined identically as a
frozen module-level constant in core.py, loader.py, writer.py, and
vectorstore.py — four independent bindings, each fixed at import time. That
made it structurally impossible for two Engine instances (or one Engine
switching projects) to ever point at different world-state directories:
whichever project's files happened to be under those paths at import time
was the only project any code could ever see.

This module is the single source of truth instead. Callers use get_root()
(a function call, evaluated fresh every time) rather than binding a Path at
import time, so switching the active project actually takes effect
everywhere immediately — no per-module re-import needed.

REPO_ROOT is NOT project-scoped — it's the actual repository root, where
.env (shared API keys, not per-project) and the projects/ directory itself
live. Only REPO_ROOT/projects/<name>/ is what "the active project" means.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
PROJECTS_DIR = REPO_ROOT / "projects"

_active_project: str | None = None
_active_root: Path | None = None


def set_project(name: str) -> Path:
    """Switch the active project, creating its directory if it's new.

    Callers that cache per-project state keyed to the old root (currently
    just vectorstore.py's chromadb singleton) must be reset separately —
    see vectorstore.reset().
    """
    global _active_project, _active_root
    root = PROJECTS_DIR / name
    root.mkdir(parents=True, exist_ok=True)
    _active_project = name
    _active_root = root
    return root


def get_root() -> Path:
    if _active_root is None:
        raise RuntimeError("No active project set — call paths.set_project(name) first")
    return _active_root


def current_project() -> str | None:
    return _active_project


def list_projects() -> list[str]:
    if not PROJECTS_DIR.exists():
        return []
    return sorted(p.name for p in PROJECTS_DIR.iterdir() if p.is_dir())
