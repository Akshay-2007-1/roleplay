"""Local FastAPI frontend and streamed multi-character turns."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .provider import DEFAULT_MODEL, MODELS, EMBEDDING_MODEL
from .roster import visible_roster
from .session import Session, make_scene, valid_model
from .avatars import get_avatar
from .agendas import CAMPUS_CORE
from .campus import VENUES,default_location
from .roster import ROSTER
from .autonomy import WorldEngine
from .phone import phone_info,create_group,update_group


HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("MASM_STUDIO_DATA", HERE.parent / "runtime" / "studio"))
BENCHMARK_ROOT = HERE.parent / "runtime" / "benchmarks"
ROOT.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="MASM Roleplay Studio", version="1.0")
_sessions = {}
_lock = threading.RLock()
logger = logging.getLogger(__name__)
_world_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="campus")
_world_jobs={}
_world_lock=threading.Lock()


def get_session(session_id: str):
    if len(session_id) != 32 or any(c not in "0123456789abcdef" for c in session_id):
        raise HTTPException(404, "Session not found")
    if not (ROOT / session_id / "room.sqlite3").exists():
        raise HTTPException(404, "Session not found")
    with _lock:
        if session_id not in _sessions:
            _sessions[session_id] = Session(ROOT, session_id)
        return _sessions[session_id]


class SceneInput(BaseModel):
    location: str = Field(default="Classroom 1-D", min_length=1, max_length=160)
    moment: str = Field(default="After classes", min_length=1, max_length=120)
    setup: str = Field(default="A quiet school day. Choose the characters present and begin.", min_length=1, max_length=3000)
    present: list[str] = Field(default_factory=lambda:["horikita","kushida","hirata"])


class SessionInput(BaseModel):
    title: str = Field(default="A new semester", min_length=1, max_length=100)
    scene: SceneInput = Field(default_factory=SceneInput)
    model: str=DEFAULT_MODEL
    semantic: bool=True
    world_cast: list[str] | None=None
    world_locations: dict[str,str]=Field(default_factory=dict)
    world_time: str="15:30"


class TurnInput(BaseModel):
    text: str = Field(min_length=1, max_length=6000)
    listeners: list[str]=Field(default_factory=list)
    responders: list[str]=Field(default_factory=list)
    kind: str = "dialogue"
    turn_id: str | None = None
    thread_id: str | None=None
    auto: bool=False
    scene_revision: int | None=None
    audience_mode: str="selected"


class TravelInput(BaseModel):
    text: str=Field(min_length=1,max_length=6000)
    listeners: list[str]=Field(default_factory=list)
    turn_id: str
    kind: str="action"
    scene_revision: int | None=None
    audience_mode: str="selected"


class WorldPulseInput(BaseModel):
    force: bool=False


class WorldSettingsInput(BaseModel):
    enabled: bool


class PhoneGroupInput(BaseModel):
    name: str
    members: list[str]


class ModelInput(BaseModel):
    model: str


class ActorModelInput(BaseModel):
    model: str | None=None


class RecallInput(BaseModel):
    actor: str
    query: str = Field(min_length=1,max_length=2000)
    semantic: bool=False


@app.get("/api/config")
def config():
    return {"configured":bool(os.environ.get("SOCLAAS_API_KEY")),"provider":"SoCLaas", "models":MODELS,
            "default_model":DEFAULT_MODEL,"embedding_model":EMBEDDING_MODEL,"player_id":"ayanokoji","characters":visible_roster(),
            "campus_venues":list(VENUES),"default_world_cast":list(CAMPUS_CORE),
            "default_locations":{actor:default_location(actor) for actor,p in ROSTER.items() if not p.player}}


@app.get("/api/avatar/{actor}")
def avatar(actor:str):
    result=get_avatar(ROOT/"avatars",actor)
    if result is None:raise HTTPException(404,"Portrait source unavailable")
    path,media=result
    return FileResponse(path,media_type=media,headers={"Cache-Control":"public,max-age=86400"})


@app.get("/api/sessions")
def list_sessions():
    result=[]
    for path in ROOT.iterdir():
        if not path.is_dir() or not (path/"room.sqlite3").is_file(): continue
        try:
            with sqlite3.connect(path/"room.sqlite3") as db:
                values={key:json.loads(value) for key,value in db.execute("SELECT key,value FROM config")}
                if "scene" in values:
                    result.append({"id":path.name,"title":values.get("title"),"created":values.get("created",0),
                                   "model":values.get("model",DEFAULT_MODEL),"scene":values["scene"]})
        except (sqlite3.Error,ValueError): continue
    return sorted(result,key=lambda row:row["created"],reverse=True)


@app.post("/api/sessions",status_code=201)
def create_session(request:SessionInput):
    try:
        scene=make_scene(**request.scene.model_dump());valid_model(request.model)
        session=Session(ROOT,uuid.uuid4().hex)
        session.initialize(title=request.title,scene=scene,model=request.model,semantic=request.semantic,
                           world_cast=request.world_cast,world_locations=request.world_locations,world_time=request.world_time)
        with _lock: _sessions[session.id]=session
        return session.state()
    except ValueError as exc: raise HTTPException(400,str(exc)) from None


@app.get("/api/sessions/{session_id}")
def state(session_id:str):
    session=get_session(session_id)
    with session.lock: return session.state()


@app.put("/api/sessions/{session_id}/scene")
def set_scene(session_id:str, request:SceneInput):
    try: return get_session(session_id).set_scene(request.model_dump())
    except ValueError as exc: raise HTTPException(400,str(exc)) from None


@app.put("/api/sessions/{session_id}/model")
def set_model(session_id:str, request:ModelInput):
    try: return get_session(session_id).update_model(request.model)
    except ValueError as exc: raise HTTPException(400,str(exc)) from None


@app.put("/api/sessions/{session_id}/actors/{actor}/model")
def set_actor_model(session_id:str,actor:str,request:ActorModelInput):
    try:return get_session(session_id).set_actor_model(actor,request.model)
    except ValueError as exc:raise HTTPException(400,str(exc)) from None


@app.get("/api/sessions/{session_id}/phone")
def phone(session_id:str):
    session=get_session(session_id)
    with session.lock:return phone_info(session)


@app.post("/api/sessions/{session_id}/phone/groups",status_code=201)
def phone_create_group(session_id:str,request:PhoneGroupInput):
    try:return {"thread":create_group(get_session(session_id),request.name,request.members)}
    except ValueError as exc:raise HTTPException(400,str(exc)) from None


@app.put("/api/sessions/{session_id}/phone/groups/{thread_id}")
def phone_update_group(session_id:str,thread_id:str,request:PhoneGroupInput):
    try:return {"thread":update_group(get_session(session_id),thread_id,request.name,request.members)}
    except ValueError as exc:raise HTTPException(400,str(exc)) from None


@app.post("/api/sessions/{session_id}/travel")
def travel(session_id:str,request:TravelInput):
    session=get_session(session_id)
    try:
        with session.lock:
            data=request.model_dump(exclude={"audience_mode"})
            if request.audience_mode=="room":data["listeners"]=list(session.scene["present"])
            return session.travel(**data)
    except ValueError as exc:raise HTTPException(400,str(exc)) from None


@app.put("/api/sessions/{session_id}/world/settings")
def world_settings(session_id:str,request:WorldSettingsInput):
    return {"world":get_session(session_id).set_world_enabled(request.enabled)}


@app.get("/api/sessions/{session_id}/world/feed")
def world_feed(session_id:str,after:int=0):
    if after<0:raise HTTPException(400,"Invalid event cursor")
    session=get_session(session_id)
    with session.lock:
        return {"events":session.history(after=after),"scene":session.scene,"scene_revision":session.scene_revision,"world":session.world_state()}


@app.post("/api/sessions/{session_id}/world/pulse")
def world_pulse(session_id:str,request:WorldPulseInput):
    session=get_session(session_id)
    with _world_lock:
        future=_world_jobs.get(session_id)
        if future and future.done():
            try:future.result()
            except Exception:logger.exception("Autonomous campus activity failed")
            _world_jobs.pop(session_id,None);future=None
        if not session.lock.acquire(blocking=False):
            return {"scheduled":False,"busy":True}
        try:
            world=session.world_state();scheduled=False
            if not future and session.provider.configured and WorldEngine(session).due(force=request.force):
                _world_jobs[session_id]=_world_executor.submit(WorldEngine(session).tick,force=request.force)
                scheduled=True;world["running"]=True
            elif future:world["running"]=True
            return {"world":world,"scheduled":scheduled}
        finally:
            session.lock.release()


@app.post("/api/sessions/{session_id}/turn")
def turn(session_id:str, request:TurnInput):
    session=get_session(session_id)
    async def stream():
        # Drive every iteration on one worker. Streaming frameworks may otherwise
        # resume a synchronous generator on a different thread while it owns the
        # room's reentrant lock. A disconnected browser need not interrupt routing.
        loop=asyncio.get_running_loop()
        pending=asyncio.Queue()

        def emit(event):
            if not loop.is_closed():
                loop.call_soon_threadsafe(pending.put_nowait,event)

        def produce():
            try:
                for event in session.run_turn(**request.model_dump()):
                    emit(event)
            except ValueError as exc:
                emit({"type":"error","error":str(exc),"fatal":True})
            except Exception:
                logger.exception("Roleplay turn could not complete")
                emit({"type":"error","error":"Turn interrupted. Retry the same turn to recover it.","fatal":True})
            finally:
                emit(None)

        loop.run_in_executor(None,produce)
        while True:
            event=await pending.get()
            if event is None:
                break
            yield json.dumps(event,ensure_ascii=False)+"\n"
    return StreamingResponse(stream(),media_type="application/x-ndjson",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})


@app.post("/api/sessions/{session_id}/recall")
def recall(session_id:str, request:RecallInput):
    try: return get_session(session_id).debug_context(request.actor,request.query,semantic=request.semantic)
    except ValueError as exc: raise HTTPException(400,str(exc)) from None
    except RuntimeError as exc: raise HTTPException(502,str(exc)) from None


@app.post("/api/sessions/{session_id}/export/{actor}")
def export_memory(session_id:str, actor:str):
    try: return get_session(session_id).export_memory(actor)
    except ValueError as exc: raise HTTPException(400,str(exc)) from None


@app.get("/api/benchmarks")
def benchmarks():
    result={}
    for root in (HERE / "results" / "runs", BENCHMARK_ROOT):
        for path in root.rglob("*.json"):
            if not path.name.endswith(".rescored.json") and path.with_name(path.stem+".rescored.json").exists():
                continue
            try:
                data=json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data,dict) or "model" not in data or "turns" not in data: continue
                probes=data.get("probes",[])
                result[(path.parent.name,data["model"],data.get("seed"))]={"run":path.parent.name,"model":data["model"],"seed":data.get("seed"),
                               "semantic":data.get("semantic"),"turns":len(data["turns"]),"complete":bool(data.get("summary")) and data.get("status")!="stopped","status":data.get("status"),
                               "summary":data.get("summary"),"metrics":data.get("metrics",{}),
                               "probes":[{k:v for k,v in p.items() if k in {"name","passed","actual","context_recall","context_leaks","leaks","expect","found","uncertainty"}} for p in probes]}
            except (OSError,ValueError): continue
    for path in (HERE/"results"/"social").glob("*/report.json"):
        try:
            data=json.loads(path.read_text(encoding="utf-8"));summary=data["summary"]
            run="campus-"+summary["scenario"]; model=summary["model"]
            probes=[{k:v for k,v in p.items() if k in {"name","passed","actual","context_recall","context_leaks","leaks","expect","found","uncertainty"}} for p in data["probes"]]
            if summary["scenario"]=="persona":
                probes=[{"name":p["actor"]+" · "+p["case"],"passed":p["lexical_rubric_passed"],"actual":p["dialogue"]} for p in data.get("persona",[])]
            result[(run,model,summary["seed"])]=dict(run=run,model=model,seed=summary["seed"],kind="campus",
                turns=summary["steps"],target_turns=summary["target_steps"],complete=bool(summary["completed"]),status="completed",
                summary={**summary,"mean_turn_seconds":summary["mean_step_seconds"]},metrics=summary["metrics"],
                probes=probes)
        except (OSError,ValueError,KeyError,TypeError):continue
    return list(result.values())


app.mount("/assets",StaticFiles(directory=HERE/"web"),name="assets")


@app.get("/",include_in_schema=False)
def index(): return FileResponse(HERE/"web"/"index.html")
