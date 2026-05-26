"""FastAPI backend for MASM. Run: uvicorn engine.api:app --reload"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from core import Engine
from loader import read

STATIC_DIR = Path(__file__).parent.parent / "static"

app = FastAPI(title="MASM")
engine = Engine()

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


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="Empty message")
    try:
        segments, delta = engine.run_turn(req.message.strip())
        return ChatResponse(segments=segments, delta=delta)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── State ─────────────────────────────────────────────────────────────────────

@app.get("/state")
async def state():
    return engine.get_state()


@app.get("/session-info")
async def session_info():
    return {
        "is_new": engine.is_new_session,
        "exchange_count": engine.exchange_count,
    }


@app.post("/session/reset")
async def reset_session():
    from core import DIALOGUE_LOG
    if DIALOGUE_LOG.exists():
        DIALOGUE_LOG.unlink()
    engine.full_log = []
    engine.recent_turns = []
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
