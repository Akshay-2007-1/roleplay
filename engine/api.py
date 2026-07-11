"""FastAPI backend for MASM. Run: uvicorn engine.api:app --reload"""
import asyncio
import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

import os

from core import Engine, dialogue_log_path
from loader import read
from paths import list_projects

STATIC_DIR = Path(__file__).parent.parent / "static"

app = FastAPI(title="MASM")
engine = Engine(project=os.getenv("MASM_PROJECT", "cote"))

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


@app.get("/history")
async def history():
    return engine.get_history()


@app.get("/start-text")
async def start_text():
    try:
        return {"text": read("START.md")}
    except FileNotFoundError:
        return {"text": ""}
