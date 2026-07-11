"""FastAPI backend for MASM. Run: uvicorn engine.api:app --reload"""
import asyncio
import json
import os
import sys
import threading
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from core import Engine, dialogue_log_path
from loader import read
from paths import list_projects, PROJECTS_DIR

STATIC_DIR = Path(__file__).parent.parent / "static"

app = FastAPI(title="MASM")
engine = Engine(project=os.getenv("MASM_PROJECT", "cote"))
# Guards project switches — a switch reconstructs the single global `engine`,
# and an in-flight /chat request must not run against a half-swapped engine.
# Reuses the same "one lock serializes state-changing operations" pattern as
# Engine._turn_lock.
_switch_lock = threading.Lock()

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


# ── Chat ──────────────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    segments: list[dict]
    delta: dict
    file_changes: list[str]
    tokens: dict


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    if len(req.message) > 2000:
        raise HTTPException(status_code=400, detail="Message too long")
    try:
        loop = asyncio.get_running_loop()
        segments, delta, file_changes, tokens = await loop.run_in_executor(
            None, partial(engine.run_turn, req.message.strip())
        )
        return ChatResponse(segments=segments, delta=delta, file_changes=file_changes, tokens=tokens)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── State ─────────────────────────────────────────────────────────────────────

@app.get("/state")
async def state():
    return engine.get_state()


@app.get("/cost")
async def cost():
    """Cumulative session token + estimated-cost meter."""
    return engine._session_meter()


@app.get("/session-info")
async def session_info():
    return {
        "is_new": engine.is_new_session,
        "exchange_count": engine.exchange_count,
    }


@app.post("/session/reset")
async def reset_session():
    dlog = dialogue_log_path()
    if dlog.exists():
        dlog.unlink()
    engine.full_log = []
    engine.recent_turns = []
    engine.reset_session_meter()
    return {"ok": True}


@app.post("/session/full-reset")
async def full_reset():
    engine.full_reset()
    return {"ok": True}


class StartSessionRequest(BaseModel):
    present_characters: list[str]
    scene_text: str
    location: str
    game_datetime: str | None = None
    time_label: str | None = None
    roster_locked: bool = True


@app.post("/session/start")
async def start_session(req: StartSessionRequest):
    """Hand-picked roster + custom starting scene — the character-picker /
    scene-text-input flow. Validates present_characters against this
    project's own known roster before touching any files."""
    unknown = [c for c in req.present_characters if c not in engine.known_chars]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown character(s) for this project: {unknown}")
    if not req.present_characters:
        raise HTTPException(status_code=400, detail="present_characters must not be empty")
    try:
        engine.start_session(
            present_characters=req.present_characters,
            scene_text=req.scene_text,
            location=req.location,
            game_datetime=req.game_datetime,
            time_label=req.time_label,
            roster_locked=req.roster_locked,
        )
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/history")
async def history():
    return engine.get_history()


@app.get("/start-text")
async def start_text():
    try:
        return {"text": read("START.md")}
    except FileNotFoundError:
        return {"text": ""}


# ── Projects ──────────────────────────────────────────────────────────────────

@app.get("/projects")
async def projects():
    """List available projects, with the currently active one flagged."""
    return {"projects": list_projects(), "active": engine.project}


@app.get("/projects/{name}/roster")
async def project_roster(name: str):
    """A project's predetermined character roster (name/bio/aliases) for the
    character-picker UI. Reads seed_characters.json directly — no live engine
    needed, so you can browse other projects' rosters without switching to
    them first."""
    seed_path = PROJECTS_DIR / name / "seed_characters.json"
    if not seed_path.is_file():
        raise HTTPException(status_code=404, detail=f"Unknown project: {name}")
    try:
        return json.loads(seed_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=500, detail=f"Corrupt seed_characters.json: {e}")


class SwitchProjectRequest(BaseModel):
    name: str


@app.post("/projects/switch")
async def switch_project(req: SwitchProjectRequest):
    """Switch the single active engine to a different project — a reload,
    not concurrent multi-project operation (this app runs one active project
    at a time by design). Blocks until any in-flight turn on the current
    engine finishes, via the same turn lock run_turn already uses."""
    global engine
    if not (PROJECTS_DIR / req.name).is_dir():
        raise HTTPException(status_code=404, detail=f"Unknown project: {req.name}")
    with _switch_lock:
        with engine._turn_lock:  # don't swap out from under an in-flight turn
            engine = Engine(project=req.name)
    return {"ok": True, "project": engine.project}
