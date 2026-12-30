"""Durable, evidence-linked memory for independently acting agents.

The event dispatcher is trusted to identify who actually received an event.
Bind planning code to AgentMemory so retrieval has both an agent and world scope.
A world ID identifies a project-defined scenario, conversation or simulation;
the optional game tick is a caller-defined domain clock. The demonstrated
Minecraft adapter uses the same interfaces as other stateful agent projects.
This module never calls a language model or downloads an embedding model.
"""
from __future__ import annotations

from array import array
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Iterable, Sequence


_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = frozenset("a an the is are was were of to and in on for with at by from that this i you it".split())
_SKILL_LABEL = re.compile(r"[a-zA-Z0-9_:/.-]{1,120}\Z")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS store_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    world_id TEXT NOT NULL CHECK (world_id <> ''),
    event_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    actor TEXT,
    text TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    game_tick INTEGER,
    importance REAL NOT NULL CHECK (importance BETWEEN 1 AND 10),
    payload TEXT NOT NULL,
    UNIQUE(world_id, event_key)
);
CREATE TABLE IF NOT EXISTS event_audience (
    event_id INTEGER NOT NULL REFERENCES events(id),
    agent_id TEXT NOT NULL,
    PRIMARY KEY(event_id, agent_id)
);
CREATE INDEX IF NOT EXISTS audience_agent ON event_audience(agent_id, event_id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL,
    scope_world TEXT NOT NULL,
    kind TEXT NOT NULL,
    epistemic TEXT NOT NULL,
    text TEXT NOT NULL,
    importance REAL NOT NULL CHECK (importance BETWEEN 1 AND 10),
    created_at REAL NOT NULL,
    last_accessed REAL NOT NULL,
    slot TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    supersedes INTEGER REFERENCES memories(id),
    superseded_by INTEGER REFERENCES memories(id)
);
CREATE INDEX IF NOT EXISTS memory_recency ON memories(agent_id, scope_world, last_accessed DESC)
  WHERE superseded_by IS NULL AND pinned=0;
CREATE INDEX IF NOT EXISTS memory_importance ON memories(agent_id, scope_world, importance DESC, created_at DESC)
  WHERE superseded_by IS NULL AND pinned=0;
CREATE INDEX IF NOT EXISTS memory_recent ON memories(agent_id, scope_world, created_at DESC);
CREATE INDEX IF NOT EXISTS memory_slot ON memories(agent_id, scope_world, slot) WHERE superseded_by IS NULL;
CREATE TABLE IF NOT EXISTS memory_events (
    memory_id INTEGER NOT NULL REFERENCES memories(id),
    event_id INTEGER NOT NULL REFERENCES events(id),
    PRIMARY KEY(memory_id, event_id)
);
CREATE INDEX IF NOT EXISTS memory_events_event ON memory_events(event_id, memory_id);
CREATE TABLE IF NOT EXISTS memory_sources (
    memory_id INTEGER NOT NULL REFERENCES memories(id),
    source_id INTEGER NOT NULL REFERENCES memories(id),
    PRIMARY KEY(memory_id, source_id)
);
CREATE TABLE IF NOT EXISTS reflection_checkpoints (
    agent_id TEXT NOT NULL,
    scope_world TEXT NOT NULL,
    processed_through INTEGER NOT NULL REFERENCES memories(id),
    PRIMARY KEY(agent_id,scope_world)
);
CREATE TABLE IF NOT EXISTS embeddings (
    memory_id INTEGER NOT NULL REFERENCES memories(id),
    model TEXT NOT NULL,
    dimension INTEGER NOT NULL CHECK(dimension > 0),
    vector BLOB NOT NULL,
    PRIMARY KEY(memory_id, model)
);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(text,content='memories',content_rowid='id');
CREATE TRIGGER IF NOT EXISTS memory_fts_insert AFTER INSERT ON memories BEGIN
  INSERT INTO memory_fts(rowid,text) VALUES(new.id,new.text);
END;
"""


@dataclass(frozen=True)
class Memory:
    id: int
    agent_id: str
    scope_world: str
    kind: str
    epistemic: str
    text: str
    importance: float
    created_at: float
    last_accessed: float
    slot: str | None
    pinned: bool
    supersedes: int | None
    superseded_by: int | None
    event_ids: tuple[int, ...] = ()
    source_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class MemoryHit:
    memory: Memory
    score: float
    recency: float
    importance: float
    relevance: float


@dataclass(frozen=True)
class MarkdownExport:
    """Paths and counts for one deterministic, scoped Markdown projection."""

    directory: Path
    files: tuple[Path, ...]
    changed: tuple[Path, ...]
    memories: int
    events: int


@dataclass(frozen=True)
class RetrievalParams:
    alpha: float = 1.0
    beta: float = 1.0
    gamma: float = 1.0
    decay_per_hour: float = 0.004
    k: int = 8
    candidate_limit: int = 64
    include_reflections: bool = True

    def __post_init__(self):
        values = (self.alpha, self.beta, self.gamma, self.decay_per_hour)
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("Retrieval weights and decay must be finite and nonnegative")
        if not 1 <= self.k <= self.candidate_limit <= 1000:
            raise ValueError("Require 1 <= k <= candidate_limit <= 1000")


def _nonempty(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty")
    return value


def _timestamp(value: float | None) -> float:
    value = time.time() if value is None else float(value)
    if not math.isfinite(value):
        raise ValueError("Timestamp must be finite")
    return value


def _importance(value: float) -> float:
    value = float(value)
    if not math.isfinite(value) or not 1 <= value <= 10:
        raise ValueError("Importance must be between 1 and 10")
    return value


def _words(text: str) -> Counter[str]:
    return Counter(w for w in _WORDS.findall(text.casefold()) if w not in _STOPWORDS)


def _lexical_cosine(query: Counter[str], text: str) -> float:
    words = _words(text)
    numerator = sum(n * words.get(term, 0) for term, n in query.items())
    denominator = math.sqrt(sum(n*n for n in query.values()) * sum(n*n for n in words.values()))
    return numerator / denominator if denominator else 0.0


def _unit_vector(values: Sequence[float]) -> array:
    v = array("f", values)
    if not v or any(not math.isfinite(x) for x in v):
        raise ValueError("Embedding must contain finite nonempty coordinates")
    norm = math.sqrt(sum(x*x for x in v))
    if norm == 0:
        raise ValueError("Embedding cannot be a zero vector")
    return array("f", (x / norm for x in v))


def _vector_blob(values: Sequence[float]) -> tuple[int, bytes]:
    vector = _unit_vector(values)
    if sys.byteorder != "little":
        vector.byteswap()
    return len(vector), vector.tobytes()


def _literal_markdown(text: str, language: str = "text") -> str:
    """Fence evidence literally, even when its content contains Markdown or HTML."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    newline = "" if text.endswith("\n") else "\n"
    return f"{fence}{language}\n{text}{newline}{fence}\n"


def _safe_filename(value: str, prefix: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:40] or "id"
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}-{slug}-{digest}"


def _export_directory(root: str | Path, agent_id: str, world_id: str) -> Path:
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    path = path.resolve()
    for name in (_safe_filename(agent_id, "agent"), _safe_filename(world_id, "world")):
        child = path / name
        if child.is_symlink() or child.resolve() != child:
            raise ValueError("A generated Markdown directory must not redirect elsewhere")
        child.mkdir(exist_ok=True)
        if child.resolve() != child:
            raise ValueError("A generated Markdown directory redirected elsewhere")
        path = child
    return path


def _atomic_markdown(path: Path, data: bytes) -> bool:
    """Replace a projection atomically; unchanged bytes retain their file timestamp."""
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("A generated Markdown file must not redirect elsewhere")
    if path.is_file() and path.read_bytes() == data:
        return False
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".memory-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary,path)
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _prompt_memory(memory: Memory, hit: MemoryHit | None = None) -> str:
    metadata = (f"{memory.kind}; {memory.epistemic}; "
                f"scope={'current world' if memory.scope_world else 'general'}; "
                f"importance={memory.importance:g}; created={memory.created_at:.6f}")
    if memory.event_ids:
        metadata += "; events=" + ",".join(map(str,memory.event_ids))
    if memory.source_ids:
        metadata += "; sources=" + ",".join(map(str,memory.source_ids))
    if hit is not None:
        metadata += (f"; score={hit.score:.3f}; recency={hit.recency:.3f}; "
                     f"importance_term={hit.importance:.3f}; relevance={hit.relevance:.3f}")
    return f"### Memory {memory.id}\n{metadata}\n\n" + _literal_markdown(memory.text) + "\n"


def _project_memory(memory: Memory, locations: dict[int,str], event_locations: dict[int,str]) -> str:
    def memory_link(mid: int) -> str:
        filename = locations.get(mid)
        return f"[Memory {mid}]({filename}#memory-{mid})" if filename else f"Memory {mid} (outside this projection)"

    evidence = [f"[Event {eid}]({event_locations[eid]}#event-{eid})" if eid in event_locations else f"Event {eid} (outside this projection)" for eid in memory.event_ids]
    evidence.extend(memory_link(mid) for mid in memory.source_ids)
    lines = [f"### Memory {memory.id}",
             f"- Kind `{memory.kind}` · epistemic status `{memory.epistemic}` · {'world' if memory.scope_world else 'general'} scope",
             f"- Importance {memory.importance:g}/10 · created {memory.created_at:.6f} · last accessed {memory.last_accessed:.6f}"]
    if memory.pinned:
        lines.append("- Pinned")
    if memory.superseded_by is not None:
        lines.append("- Superseded by " + memory_link(memory.superseded_by))
    if memory.supersedes is not None:
        lines.append("- Supersedes " + memory_link(memory.supersedes))
    if evidence:
        lines.append("- Evidence " + ", ".join(evidence))
    if memory.slot is not None:
        lines.extend(["- Slot",_literal_markdown(memory.slot).rstrip("\n")])
    return "\n".join(lines) + "\n\n" + _literal_markdown(memory.text) + "\n"


def _project_event(row: sqlite3.Row) -> str:
    lines = [f"### Event {row['id']}",
             f"- Kind `{row['kind']}` · occurred {row['occurred_at']:.6f} · importance {row['importance']:g}/10"]
    if row["game_tick"] is not None:
        lines.append(f"- Domain tick {row['game_tick']}")
    if row["actor"] is not None:
        lines.extend(["- Actor",_literal_markdown(row["actor"]).rstrip("\n")])
    payload = json.loads(row["payload"])
    if row["kind"] == "dialogue":
        # Store the exact delivered utterance as a literal in addition to the
        # attributed memory summary. Do not expose the referee's audience list.
        return "\n".join(lines) + "\n\nExact delivered utterance\n\n" + _literal_markdown(payload["utterance"]) + "\n"
    annotation = "Private declared decision, inferred status\n\n" if row["kind"] == "deliberation" else ""
    output = "\n".join(lines) + "\n\n" + annotation + _literal_markdown(row["text"]) + "\n"
    if payload:
        output += "Structured evidence\n\n" + _literal_markdown(json.dumps(payload,ensure_ascii=False,indent=2),"json") + "\n"
    return output


class SocietyMemory:
    """Local SQLite database and trusted event-ingestion boundary.

    Reuse one instance, or open one per process against the same WAL database.
    For physical per-character isolation, create a dedicated database with
    owner_agent_id. The first owner binding is durable. An unowned shared or
    observer store retains the original multi-agent behavior.
    Agent reads go through agent(), never through unrestricted SQL.
    """

    def __init__(self, path: str | Path, *, owner_agent_id: str | None = None):
        if owner_agent_id is not None:
            _nonempty(owner_agent_id,"owner_agent_id")
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), timeout=10, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._projection_lock = threading.RLock()
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=10000")
        self._db.executescript(_SCHEMA)
        try:
            with self._write() as db:
                binding = db.execute("SELECT value FROM store_metadata WHERE key='owner_agent_id'").fetchone()
                if binding:
                    configured = binding["value"] or None
                    if owner_agent_id is not None and configured != owner_agent_id:
                        raise ValueError("Store is already bound to a different owner or shared mode")
                else:
                    configured = owner_agent_id
                    if configured is not None:
                        foreign = db.execute("SELECT 1 FROM memories WHERE agent_id<>? LIMIT 1",(configured,)).fetchone()
                        foreign_audience = db.execute("SELECT 1 FROM event_audience WHERE agent_id<>? LIMIT 1",(configured,)).fetchone()
                        if foreign or foreign_audience:
                            raise ValueError("A personal store cannot adopt records belonging to another character")
                    db.execute("INSERT INTO store_metadata VALUES('owner_agent_id',?)", (configured or "",))
                self._owner_agent_id = configured
        except BaseException:
            self._db.close()
            raise

    @property
    def owner_agent_id(self) -> str | None:
        return self._owner_agent_id

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self) -> SocietyMemory:
        return self

    def __exit__(self, *exc):
        self.close()

    @contextmanager
    def _write(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def agent(self, agent_id: str, world_id: str) -> AgentMemory:
        return AgentMemory(self, _nonempty(agent_id, "agent_id"), _nonempty(world_id, "world_id"))

    @staticmethod
    def _add_memory(db, agent: str, world: str, kind: str, epistemic: str, text: str,
                    importance: float, timestamp: float, *, slot: str | None = None,
                    pinned: bool = False, supersedes: int | None = None,
                    superseded_by: int | None = None, event_ids: Iterable[int] = (),
                    source_ids: Iterable[int] = ()) -> int:
        cursor = db.execute("""INSERT INTO memories(agent_id,scope_world,kind,epistemic,text,importance,
            created_at,last_accessed,slot,pinned,supersedes,superseded_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (agent,world,kind,epistemic,text,importance,timestamp,timestamp,slot,int(pinned),supersedes,superseded_by))
        mid = int(cursor.lastrowid)
        db.executemany("INSERT OR IGNORE INTO memory_events VALUES(?,?)", [(mid, eid) for eid in event_ids])
        db.executemany("INSERT OR IGNORE INTO memory_sources VALUES(?,?)", [(mid, sid) for sid in source_ids])
        if supersedes is not None:
            db.execute("UPDATE memories SET superseded_by=? WHERE id=?", (mid, supersedes))
        return mid

    def _ingest(self, db, world_id: str, event_key: str, kind: str, text: str,
                witnesses: Iterable[str], actor: str | None, occurred_at: float | None,
                game_tick: int | None, importance: float, payload: dict | None) -> tuple[int, bool]:
        world_id = _nonempty(world_id, "world_id")
        event_key = _nonempty(event_key, "event_key")
        text = _nonempty(text, "event text")
        if isinstance(witnesses,str):
            raise ValueError("Pass a collection of witness IDs")
        people = sorted({_nonempty(a, "witness") for a in witnesses})
        if not people:
            raise ValueError("An event must have at least one delivery or witness")
        if self.owner_agent_id is not None:
            if self.owner_agent_id not in people:
                raise ValueError("An event must be delivered to the owner of a personal memory store")
            # Retain just the owner's observation/receipt and memory in their
            # physical database. The separate referee archive owns public events.
            people = [self.owner_agent_id]
        stamp = _timestamp(occurred_at)
        priority = _importance(importance)
        body = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False, allow_nan=False)
        old = db.execute("SELECT * FROM events WHERE world_id=? AND event_key=?", (world_id,event_key)).fetchone()
        if old:
            existing_people = [r[0] for r in db.execute("SELECT agent_id FROM event_audience WHERE event_id=? ORDER BY agent_id", (old["id"],))]
            same = (old["kind"],old["actor"],old["text"],old["game_tick"],old["importance"],old["payload"],existing_people) == (kind,actor,text,game_tick,priority,body,people)
            if not same or (occurred_at is not None and stamp != old["occurred_at"]):
                raise ValueError("Event key already exists with different content or witnesses")
            return int(old["id"]), False
        eid = int(db.execute("""INSERT INTO events(world_id,event_key,kind,actor,text,occurred_at,game_tick,importance,payload)
            VALUES(?,?,?,?,?,?,?,?,?)""", (world_id,event_key,kind,actor,text,stamp,game_tick,priority,body)).lastrowid)
        db.executemany("INSERT INTO event_audience VALUES(?,?)", [(eid, a) for a in people])
        epistemic = {"dialogue":"reported","deliberation":"inferred"}.get(kind,"observed")
        for agent in people:
            self._add_memory(db,agent,world_id,kind,epistemic,text,priority,stamp,event_ids=(eid,))
        return eid, True

    def record_observation(self, world_id: str, event_key: str, text: str, witnesses: Iterable[str], *,
                           actor: str | None = None, occurred_at: float | None = None,
                           game_tick: int | None = None, importance: float = 3, payload: dict | None = None) -> int:
        """Persist a sensed event only for agents that actually observed it; payload can hold world coordinates."""
        with self._write() as db:
            return self._ingest(db,world_id,event_key,"observation",text,witnesses,actor,occurred_at,game_tick,importance,payload)[0]

    def record_dialogue(self, world_id: str, event_key: str, speaker: str, utterance: str,
                        delivered_to: Iterable[str], *, occurred_at: float | None = None,
                        game_tick: int | None = None, importance: float = 4,
                        delivery_metadata: dict | None = None) -> int:
        """Persist the exact emitted utterance once for the speaker and actual recipients.

        Call after delivery acknowledgement, with no drafted or unreceived text.
        The statement is a report attributed to its speaker, not a verified fact.
        Optional verified receipt metadata is stored separately from the utterance.
        Its sender and receiver, when present, must match the trusted audience.
        Replays require an identical receipt payload, as for other immutable events.
        """
        speaker = _nonempty(speaker,"speaker")
        utterance = _nonempty(utterance,"utterance")
        if isinstance(delivered_to,str):
            raise ValueError("Pass a collection of recipient IDs")
        recipients = tuple(delivered_to)
        audience = (speaker,*recipients)
        payload = {"utterance":utterance}
        if delivery_metadata is not None:
            if not isinstance(delivery_metadata,dict):
                raise ValueError("Delivery metadata must be a dictionary")
            delivery = dict(delivery_metadata)
            if "utterance" in delivery:
                if delivery.pop("utterance") != utterance:
                    raise ValueError("Receipt utterance must agree with the authoritative utterance")
            for field in ("sender","speaker"):
                if field in delivery and delivery[field] != speaker:
                    raise ValueError("Receipt sender must match the speaker")
            for field in ("receiver","recipient"):
                if field in delivery and delivery[field] not in audience:
                    raise ValueError("Receipt receiver must be a verified audience member")
                if (field in delivery and self.owner_agent_id is not None and
                        self.owner_agent_id != speaker and delivery[field] != self.owner_agent_id):
                    raise ValueError("A personal store can record its owner's receipt, not another recipient's receipt")
            if delivery:
                payload["delivery"] = delivery
        with self._write() as db:
            return self._ingest(db,world_id,event_key,"dialogue",f"{speaker} said: {utterance}",
                                audience,speaker,occurred_at,game_tick,importance,payload)[0]

    def record_deliberation(self, world_id: str, event_key: str, agent_id: str, *,
                            decision: str, intention: str | None = None, rationale: str | None = None,
                            source_memory_ids: Sequence[int] = (), occurred_at: float | None = None,
                            game_tick: int | None = None, importance: float = 5) -> int:
        """Record an actual private decision, explicit intent and optional concise rationale.

        This is a model or controller's declared choice, not a verified action or
        hidden reasoning trace. Only the deciding character receives the event.
        Source IDs must be memories accessible to the character in its current
        world or general scope. An empty source list is allowed for a decision
        based solely on live state; its epistemic status remains inferred.
        """
        _nonempty(agent_id,"agent_id")
        _nonempty(world_id,"world_id")
        _nonempty(decision,"decision")
        if intention is not None:
            _nonempty(intention,"intention")
        if rationale is not None:
            _nonempty(rationale,"rationale")
        sources = tuple(source_memory_ids)
        if any(type(mid) is not int or mid <= 0 for mid in sources):
            raise ValueError("Deliberation evidence must be positive memory IDs")
        ids = tuple(sorted(set(sources)))
        parts = [f"Decision: {decision}"]
        if intention is not None:
            parts.append(f"Intention: {intention}")
        if rationale is not None:
            parts.append(f"Rationale summary: {rationale}")
        payload = {"decision":decision,"intention":intention,"rationale":rationale,"source_memory_ids":list(ids)}
        with self._write() as db:
            if ids:
                count = db.execute(f"""SELECT count(*) FROM memories WHERE agent_id=? AND scope_world IN ('',?)
                    AND id IN ({','.join('?' for _ in ids)})""", (agent_id,world_id,*ids)).fetchone()[0]
                if count != len(ids):
                    raise ValueError("Deliberation evidence is outside this agent's current world or general memory")
            eid,created = self._ingest(db,world_id,event_key,"deliberation","\n".join(parts),(agent_id,),agent_id,
                                       occurred_at,game_tick,importance,payload)
            if created and ids:
                mid = db.execute("""SELECT m.id FROM memories m JOIN memory_events e ON e.memory_id=m.id
                    WHERE e.event_id=? AND m.agent_id=? AND m.kind='deliberation'""", (eid,agent_id)).fetchone()[0]
                db.executemany("INSERT INTO memory_sources VALUES(?,?)", [(mid,sid) for sid in ids])
            return eid

    def record_skill_outcome(self, world_id: str, event_key: str, agent_id: str, *, goal: str,
                             strategy: str, outcome: str, biome: str, details: dict,
                             occurred_at: float | None = None, game_tick: int | None = None) -> int:
        """Ingest a controller-verified skill outcome plus a scoped, location-free learning record."""
        for key, value in (("goal",goal),("strategy",strategy),("biome",biome)):
            if not isinstance(value,str) or not _SKILL_LABEL.fullmatch(value):
                raise ValueError(f"{key} must be a stable label, not raw world state")
        if outcome not in {"verified","partial","failed","interrupted"}:
            raise ValueError("Unknown skill outcome")
        statement = f"In biome {biome}, strategy {strategy} for goal {goal} had outcome {outcome}."
        importance = 7 if outcome == "failed" else 5
        with self._write() as db:
            eid, created = self._ingest(db,world_id,event_key,"skill_outcome",statement,(agent_id,),agent_id,
                                        occurred_at,game_tick,importance,{"goal":goal,"strategy":strategy,"outcome":outcome,"biome":biome,"details":details})
            if created and outcome != "interrupted":
                stamp = db.execute("SELECT occurred_at FROM events WHERE id=?", (eid,)).fetchone()[0]
                self._add_memory(db,agent_id,"","skill_experience","observed",statement,importance,stamp,event_ids=(eid,))
            return eid

    def observer_events(self, world_id: str, *, after_id: int = 0, limit: int = 1000,
                        include_private: bool = False) -> list[dict]:
        """Trusted referee's append-order timeline, with game timestamps and real recipients.

        Use the last returned event ID as the cursor. Gameplay agents should use
        their bound AgentMemory view instead of this observer interface. Private
        deliberations are excluded by default; include_private is for an explicitly
        authorized audit of a character's private store, separate from public logs.
        """
        _nonempty(world_id,"world_id")
        if after_id < 0 or not 1 <= limit <= 1000:
            raise ValueError("Invalid event page")
        with self._lock:
            privacy_filter = "" if include_private else " AND kind<>'deliberation'"
            rows = self._db.execute(f"SELECT * FROM events WHERE world_id=? AND id>?{privacy_filter} ORDER BY id LIMIT ?", (world_id,after_id,limit)).fetchall()
            if not rows:
                return []
            ids = tuple(r["id"] for r in rows)
            audiences: dict[int,list[str]] = {}
            for eid,agent in self._db.execute(f"SELECT event_id,agent_id FROM event_audience WHERE event_id IN ({','.join('?' for _ in ids)}) ORDER BY agent_id", ids):
                audiences.setdefault(eid,[]).append(agent)
            return [dict(r) | {"payload":json.loads(r["payload"]),"audience":audiences[r["id"]]} for r in rows]


class AgentMemory:
    """A bound agent's view of its memories in a particular scenario or world."""

    def __init__(self, store: SocietyMemory, agent_id: str, world_id: str):
        if store.owner_agent_id is not None and store.owner_agent_id != agent_id:
            raise ValueError("Cannot bind another character to a personal memory store")
        self._store, self.agent_id, self.world_id = store, agent_id, world_id

    def record_deliberation(self, event_key: str, *, decision: str, intention: str | None = None,
                            rationale: str | None = None, source_memory_ids: Sequence[int] = (),
                            occurred_at: float | None = None, game_tick: int | None = None,
                            importance: float = 5) -> int:
        """Record this bound character's private decision summary and evidence."""
        return self._store.record_deliberation(self.world_id,event_key,self.agent_id,decision=decision,intention=intention,
                                                rationale=rationale,source_memory_ids=source_memory_ids,
                                                occurred_at=occurred_at,game_tick=game_tick,importance=importance)

    def _check_event_sources(self, db, sources: Sequence[int], factual: bool = False):
        if not sources:
            raise ValueError("An update requires source events")
        ids = tuple(dict.fromkeys(sources))
        rows = db.execute(f"""SELECT e.id,e.kind FROM events e JOIN event_audience a ON a.event_id=e.id
            WHERE a.agent_id=? AND e.world_id=? AND e.id IN ({','.join('?' for _ in ids)})""", (self.agent_id,self.world_id,*ids)).fetchall()
        if len(rows) != len(ids) or (factual and any(r["kind"] not in {"observation","skill_outcome"} for r in rows)):
            raise ValueError("Source events must be visible to this agent in its world; a factual update requires an observed event")

    def remember_fact(self, slot: str, text: str, source_event_ids: Sequence[int], *,
                      occurred_at: float | None = None, importance: float = 7, pinned: bool = False) -> int:
        """Replace one world-scoped factual slot using observed evidence, keeping its history."""
        return self._remember_slot(slot,text,"fact","observed",source_event_ids,occurred_at,importance,pinned)

    def remember_belief(self, slot: str, text: str, source_event_ids: Sequence[int], *,
                        occurred_at: float | None = None, importance: float = 5) -> int:
        """Store a subjective, revisable belief with evidence, independently of observed facts."""
        return self._remember_slot(slot,text,"belief","inferred",source_event_ids,occurred_at,importance,False)

    def _remember_slot(self, slot, text, kind, epistemic, sources, occurred_at, importance, pinned):
        _nonempty(slot,"slot")
        _nonempty(text,"text")
        stamp = _timestamp(occurred_at)
        priority = _importance(importance)
        with self._store._write() as db:
            self._check_event_sources(db,sources,kind == "fact")
            old = db.execute("""SELECT id,text,created_at FROM memories WHERE agent_id=? AND scope_world=? AND kind=?
                AND slot=? AND superseded_by IS NULL ORDER BY created_at DESC,id DESC LIMIT 1""",
                             (self.agent_id,self.world_id,kind,slot)).fetchone()
            if old and old["text"] == text:
                db.executemany("INSERT OR IGNORE INTO memory_events VALUES(?,?)", [(old["id"],eid) for eid in sources])
                return int(old["id"])
            # An out-of-order event is recorded without replacing newer knowledge.
            older = old and stamp < old["created_at"]
            return self._store._add_memory(db,self.agent_id,self.world_id,kind,epistemic,text,priority,stamp,
                                           slot=slot,pinned=pinned,supersedes=old["id"] if old and not older else None,
                                           superseded_by=old["id"] if older else None,event_ids=sources)

    def remember_identity(self, slot: str, text: str, *, occurred_at: float | None = None) -> int:
        """Host-configured persistent identity. Repeated seeding is idempotent."""
        _nonempty(slot,"slot")
        _nonempty(text,"identity")
        with self._store._write() as db:
            old = db.execute("""SELECT id,text FROM memories WHERE agent_id=? AND scope_world='' AND kind='identity'
                AND slot=? AND superseded_by IS NULL""", (self.agent_id,slot)).fetchone()
            if old:
                if old["text"] != text:
                    raise ValueError("Identity slot already has a different configured value")
                return int(old["id"])
            return self._store._add_memory(db,self.agent_id,"","identity","configured",text,10,_timestamp(occurred_at),slot=slot,pinned=True)

    def record_reflection(self, text: str, source_memory_ids: Sequence[int], *,
                          occurred_at: float | None = None, importance: float = 6,
                          through_memory_id: int | None = None) -> int:
        """Persist an asynchronously generated reflection with strict evidence visibility."""
        _nonempty(text,"reflection")
        with self._store._write() as db:
            ids = tuple(dict.fromkeys(source_memory_ids))
            if not ids:
                raise ValueError("A reflection must cite existing memories")
            rows = db.execute(f"""SELECT id,scope_world,kind FROM memories WHERE agent_id=? AND scope_world IN ('',?)
                AND id IN ({','.join('?' for _ in ids)})""", (self.agent_id,self.world_id,*ids)).fetchall()
            if len(rows) != len(ids):
                raise ValueError("Reflection evidence is outside this agent's world or memory")
            raw_candidates = [r["id"] for r in rows if r["scope_world"] == self.world_id and r["kind"] in {"observation","dialogue","skill_outcome","deliberation"}]
            if through_memory_id is None:
                through_memory_id = max(raw_candidates,default=None)
            if through_memory_id is not None:
                endpoint = db.execute("""SELECT id FROM memories WHERE agent_id=? AND scope_world=? AND id=?
                    AND kind IN ('observation','dialogue','skill_outcome','deliberation')""", (self.agent_id,self.world_id,through_memory_id)).fetchone()
                if not endpoint or (raw_candidates and through_memory_id < max(raw_candidates)):
                    raise ValueError("Reflection checkpoint must cover its own-world evidence")
                db.execute("""INSERT INTO reflection_checkpoints VALUES(?,?,?) ON CONFLICT(agent_id,scope_world)
                    DO UPDATE SET processed_through=max(processed_through,excluded.processed_through)""",
                           (self.agent_id,self.world_id,through_memory_id))
            return self._store._add_memory(db,self.agent_id,self.world_id,"reflection","inferred",text,_importance(importance),
                                           _timestamp(occurred_at),source_ids=ids)

    def reflection_due(self, threshold: float = 150) -> bool:
        """Trigger after sufficient importance accumulates since the last stored reflection."""
        with self._store._lock:
            db = self._store._db
            value = db.execute("""SELECT coalesce(sum(importance),0) FROM memories WHERE agent_id=? AND scope_world=?
                AND kind IN ('observation','dialogue','skill_outcome','deliberation') AND id > coalesce((SELECT processed_through FROM reflection_checkpoints
                    WHERE agent_id=? AND scope_world=?),0)""",
                               (self.agent_id,self.world_id,self.agent_id,self.world_id)).fetchone()[0]
            return value >= threshold

    def reflection_candidates(self, limit: int = 40) -> tuple[list[Memory], int | None]:
        """Snapshot unreflected witnessed events and private deliberations; pass its cursor when committing the reflection.

        New events received while a model is reflecting remain pending for the
        next batch because committing a reflection advances only to this cursor.
        """
        if not 1 <= limit <= 1000:
            raise ValueError("Invalid reflection batch limit")
        with self._store._lock:
            db = self._store._db
            memories = self._hydrate(db,db.execute("""SELECT * FROM memories WHERE agent_id=? AND scope_world=?
                 AND kind IN ('observation','dialogue','skill_outcome','deliberation') AND id > coalesce((SELECT processed_through FROM reflection_checkpoints
                    WHERE agent_id=? AND scope_world=?),0) ORDER BY id LIMIT ?""", (self.agent_id,self.world_id,self.agent_id,self.world_id,limit)))
            return memories, memories[-1].id if memories else None

    def add_embedding(self, memory_id: int, model: str, vector: Sequence[float]):
        """Index a vector generated by an optional shared embedder, outside the game-tick loop."""
        _nonempty(model,"model")
        dimension, blob = _vector_blob(vector)
        with self._store._write() as db:
            row = db.execute("SELECT id FROM memories WHERE id=? AND agent_id=? AND scope_world IN ('',?)",
                             (memory_id,self.agent_id,self.world_id)).fetchone()
            if not row:
                raise ValueError("Cannot attach an embedding to another agent or world's memory")
            expected = db.execute("SELECT dimension FROM embeddings WHERE model=? LIMIT 1", (model,)).fetchone()
            if expected and expected[0] != dimension:
                raise ValueError("Embedding dimension does not match existing model")
            db.execute("INSERT OR REPLACE INTO embeddings VALUES(?,?,?,?)", (memory_id,model,dimension,blob))

    def _hydrate(self, db, rows) -> list[Memory]:
        rows = list(rows)
        if not rows:
            return []
        ids = tuple(r["id"] for r in rows)
        events: dict[int,list[int]] = {}
        sources: dict[int,list[int]] = {}
        for offset in range(0,len(ids),500):
            chunk = ids[offset:offset+500]
            params = ",".join("?" for _ in chunk)
            for m,e in db.execute(f"SELECT memory_id,event_id FROM memory_events WHERE memory_id IN ({params}) ORDER BY event_id", chunk):
                events.setdefault(m,[]).append(e)
            for m,s in db.execute(f"SELECT memory_id,source_id FROM memory_sources WHERE memory_id IN ({params}) ORDER BY source_id", chunk):
                sources.setdefault(m,[]).append(s)
        return [Memory(r["id"],r["agent_id"],r["scope_world"],r["kind"],r["epistemic"],r["text"],r["importance"],
                       r["created_at"],r["last_accessed"],r["slot"],bool(r["pinned"]),r["supersedes"],r["superseded_by"],
                       tuple(events.get(r["id"],())),tuple(sources.get(r["id"],()))) for r in rows]

    def event(self, event_id: int) -> dict | None:
        """Get raw evidence if this agent received it in the current world."""
        with self._store._lock:
            row = self._store._db.execute("""SELECT e.* FROM events e JOIN event_audience a ON a.event_id=e.id
                WHERE e.id=? AND a.agent_id=? AND e.world_id=?""", (event_id,self.agent_id,self.world_id)).fetchone()
            return dict(row) | {"payload":json.loads(row["payload"])} if row else None

    def event_by_key(self, event_key: str) -> dict | None:
        """Resolve a stable delivery key within this owner's world and audience."""
        with self._store._lock:
            row = self._store._db.execute("""SELECT e.* FROM events e JOIN event_audience a ON a.event_id=e.id
                WHERE e.event_key=? AND a.agent_id=? AND e.world_id=?""",
                (event_key,self.agent_id,self.world_id)).fetchone()
            return dict(row) | {"payload":json.loads(row["payload"])} if row else None

    def fact_history(self, slot: str) -> list[Memory]:
        with self._store._lock:
            db = self._store._db
            return self._hydrate(db,db.execute("""SELECT * FROM memories WHERE agent_id=? AND scope_world=?
                AND slot=? AND kind='fact' ORDER BY created_at,id""", (self.agent_id,self.world_id,slot)))

    def get_memory(self, memory_id: int) -> Memory | None:
        """Follow a provenance link or inspect a superseded fact within this scope."""
        with self._store._lock:
            db = self._store._db
            rows = self._hydrate(db,db.execute("SELECT * FROM memories WHERE id=? AND agent_id=? AND scope_world IN ('',?)",
                                              (memory_id,self.agent_id,self.world_id)))
            return rows[0] if rows else None

    def memories_for_event(self, event_id: int) -> list[Memory]:
        """Find the bounded-scope memory records derived from a delivered event, e.g. for deferred indexing."""
        with self._store._lock:
            db = self._store._db
            return self._hydrate(db,db.execute("""SELECT m.* FROM memories m JOIN memory_events e ON e.memory_id=m.id
                WHERE e.event_id=? AND m.agent_id=? AND m.scope_world IN ('',?) ORDER BY m.id""",
                                               (event_id,self.agent_id,self.world_id)))

    def _dense_scores(self, db, eligibility: str, args: tuple, model: str, query_vector) -> dict[int,float]:
        query = _unit_vector(query_vector)
        expected = db.execute("SELECT dimension FROM embeddings WHERE model=? LIMIT 1", (model,)).fetchone()
        if expected and expected[0] != len(query):
            raise ValueError("Query vector dimension does not match embedding model")
        rows = db.execute(f"""SELECT m.id,e.vector FROM embeddings e JOIN memories m ON m.id=e.memory_id
            WHERE {eligibility} AND e.model=? AND e.dimension=?""", (*args,model,len(query))).fetchall()
        if not rows:
            return {}
        try:
            import numpy as np  # optional accelerator; no model import or download
        except ImportError:
            result = {}
            for row in rows:
                memory = array("f")
                memory.frombytes(row["vector"])
                if sys.byteorder != "little":
                    memory.byteswap()
                result[row["id"]] = max(0.,min(1.,sum(a*b for a,b in zip(memory,query))))
            return result
        matrix = np.frombuffer(b"".join(r["vector"] for r in rows), dtype="<f4").reshape(len(rows),len(query))
        scores = np.clip(matrix @ np.asarray(query,dtype=np.float32), 0.,1.)
        return {r["id"]:float(s) for r,s in zip(rows,scores)}

    def recall(self, query: str, *, now: float | None = None, params: RetrievalParams = RetrievalParams(),
               touch: bool = True, query_vector: Sequence[float] | None = None, embedding_model: str | None = None) -> list[MemoryHit]:
        """Blend recency, importance and lexical cosine or optional precomputed dense cosine.

        FTS5, recency and importance indexes form bounded candidate lists. Dense
        mode also considers the top exact cosine matches for the agent's scope.
        The caller must encode the query with the same model as indexed vectors.
        """
        if (query_vector is None) != (embedding_model is None):
            raise ValueError("Provide both embedding_model and query_vector, or neither")
        stamp = _timestamp(now)
        terms = _words(query)
        args = (self.agent_id,self.world_id)
        eligible = "m.agent_id=? AND m.scope_world IN ('',?) AND m.superseded_by IS NULL AND m.pinned=0"
        if not params.include_reflections:
            eligible += " AND m.kind<>'reflection'"
        with self._store._lock:
            db = self._store._db
            candidates = {}
            for ordering in ("m.last_accessed DESC,m.id DESC","m.importance DESC,m.created_at DESC,m.id DESC"):
                rows = db.execute(f"SELECT m.* FROM memories m WHERE {eligible} ORDER BY {ordering} LIMIT ?", (*args,params.candidate_limit))
                candidates.update((r["id"],r) for r in rows)
            if terms:
                match = " OR ".join(f'"{term}"' for term in list(terms)[:32])
                rows = db.execute(f"""SELECT m.* FROM memory_fts JOIN memories m ON m.id=memory_fts.rowid
                    WHERE memory_fts MATCH ? AND {eligible} ORDER BY bm25(memory_fts) LIMIT ?""", (match,*args,params.candidate_limit))
                candidates.update((r["id"],r) for r in rows)
            dense = self._dense_scores(db,eligible,args,embedding_model,query_vector) if query_vector is not None else {}
            if dense:
                ids = sorted(dense,key=dense.get,reverse=True)[:params.candidate_limit]
                rows = db.execute(f"SELECT m.* FROM memories m WHERE {eligible} AND m.id IN ({','.join('?' for _ in ids)})", (*args,*ids))
                candidates.update((r["id"],r) for r in rows)
            parts = []
            for r in candidates.values():
                recency = math.exp(-params.decay_per_hour * max(0,(stamp-r["last_accessed"])/3600))
                importance = r["importance"]/10
                relevance = dense[r["id"]] if r["id"] in dense else _lexical_cosine(terms,r["text"])
                score = params.alpha*recency + params.beta*importance + params.gamma*relevance
                parts.append((r,score,recency,importance,relevance))
            parts.sort(key=lambda p:(p[1],p[0]["created_at"],p[0]["id"]),reverse=True)
            top = parts[:params.k]
            memories = self._hydrate(db,[part[0] for part in top])
            if touch and memories:
                with self._store._write() as connection:
                    connection.executemany("UPDATE memories SET last_accessed=max(last_accessed,?) WHERE id=? AND agent_id=?",
                                           [(stamp,m.id,self.agent_id) for m in memories])
            return [MemoryHit(memory,*part[1:]) for memory,part in zip(memories,top)]

    def _context_candidates(self, query, now, params, recent, query_vector, embedding_model):
        if not 0 <= recent <= 50:
            raise ValueError("Invalid recent-memory limit")
        with self._store._lock:
            db = self._store._db
            pins = self._hydrate(db,db.execute("""SELECT * FROM memories WHERE agent_id=? AND scope_world IN ('',?)
                AND pinned=1 AND superseded_by IS NULL ORDER BY created_at,id LIMIT 50""", (self.agent_id,self.world_id)))
            window = self._hydrate(db,db.execute("""SELECT * FROM memories WHERE agent_id=? AND scope_world=? AND kind IN
                ('observation','dialogue','skill_outcome','deliberation') AND superseded_by IS NULL ORDER BY created_at DESC,id DESC LIMIT ?""",
                                                 (self.agent_id,self.world_id,recent)))
        hits = self.recall(query,now=now,params=params,touch=False,query_vector=query_vector,embedding_model=embedding_model)
        return pins,window,hits

    def _touch_memories(self, seen: set[int], now: float | None):
        if seen:
            stamp = _timestamp(now)
            with self._store._write() as db:
                db.executemany("UPDATE memories SET last_accessed=max(last_accessed,?) WHERE id=? AND agent_id=?",
                               [(stamp,mid,self.agent_id) for mid in seen])

    def context(self, query: str, *, now: float | None = None, params: RetrievalParams = RetrievalParams(),
                recent: int = 5, max_chars: int = 6000, query_vector: Sequence[float] | None = None,
                embedding_model: str | None = None) -> dict[str,list[Memory]]:
        """Bounded context groups for a planner: identity/current pins, recent events, recalled experiences.

        max_chars limits the combined memory text, not provider token overhead.
        The planner should include only these selected records, then its live state.
        """
        if max_chars < 1:
            raise ValueError("Invalid context budget")
        pins,window,hits = self._context_candidates(query,now,params,recent,query_vector,embedding_model)
        result: dict[str,list[Memory]] = {"pinned":[],"recent":[],"retrieved":[]}
        seen = set()
        for group, memories in (("pinned",pins),("recent",window),("retrieved",[hit.memory for hit in hits])):
            for memory in memories:
                if memory.id not in seen and len(memory.text) <= max_chars:
                    result[group].append(memory)
                    seen.add(memory.id)
                    max_chars -= len(memory.text)
        self._touch_memories(seen,now)
        result["recent"].reverse()
        return result

    def render_markdown_context(self, query: str, *, now: float | None = None,
                                params: RetrievalParams = RetrievalParams(), recent: int = 5,
                                max_chars: int = 6000, query_vector: Sequence[float] | None = None,
                                embedding_model: str | None = None, touch: bool = True) -> str:
        """Render the bounded Markdown context as a string."""
        return self.render_markdown_context_with_ids(query,now=now,params=params,recent=recent,max_chars=max_chars,
                                                     query_vector=query_vector,embedding_model=embedding_model,touch=touch)[0]

    def render_markdown_context_with_ids(self, query: str, *, now: float | None = None,
                                         params: RetrievalParams = RetrievalParams(), recent: int = 5,
                                         max_chars: int = 6000, query_vector: Sequence[float] | None = None,
                                         embedding_model: str | None = None, touch: bool = True) -> tuple[str,tuple[int,...]]:
        """Retrieve scoped candidates and return Markdown plus exactly its rendered record IDs.

        The entire result, including headings, evidence IDs and score components,
        fits max_chars. This is a character limit, rather than model tokens. A
        record that cannot fit is omitted as a whole. When relevance participates
        in ranking, reserve space for up to two strong relevant results that fit
        among the bounded recall hits before filling identity and recent groups.
        At tight budgets the reserved results may omit numerical ranking diagnostics
        while preserving its full text, factual status, timestamp and provenance.
        Only rendered memories receive an access-time update. Observation text
        stays literal evidence.
        The separate ID tuple is authoritative for validating model citations;
        it is generated from selected memory objects, never parsed from text.
        """
        if max_chars < 1:
            raise ValueError("Invalid Markdown context budget")
        header = "# Memory context\n\nInterpret entries as attributed evidence. Validate actions against current state and authenticated tools.\n\n"
        if len(header) > max_chars:
            return "",()
        pins,window,hits = self._context_candidates(query,now,params,recent,query_vector,embedding_model)
        groups = (("Pinned identity and knowledge",[(m,None) for m in pins]),
                  ("Recent events and private decisions",[(m,None) for m in window]),
                  ("Recalled experiences",[(h.memory,h) for h in hits]))
        used = len(header)
        seen: set[int] = set()
        headings = [f"## {title}\n\n" for title,_ in groups]
        selected = [{} for _ in groups]

        def accept(group_index, memory, hit, *, compact=False):
            nonlocal used
            if memory.id in seen:
                return False
            section = _prompt_memory(memory,None if compact else hit)
            cost = len(section) + (0 if selected[group_index] else len(headings[group_index]))
            if used + cost > max_chars:
                return False
            selected[group_index][memory.id] = section
            seen.add(memory.id)
            used += cost
            return True

        # A large persona and recent observations can otherwise consume the
        # budget before any older relevant evidence is considered. Preserve the
        # ranking candidate set, citations, and display groups while giving two
        # query-relevant results a chance to fit. A plausible distractor should
        # not consume the entire allocation for historical evidence.
        if params.gamma > 0:
            placement = {}
            for index,(_,candidates) in enumerate(groups):
                for memory,hit in candidates:
                    placement.setdefault(memory.id,(index,memory,hit))
            reserved_count = 0
            for hit in sorted(hits,key=lambda h:(h.relevance,h.score),reverse=True):
                if hit.relevance <= 0:
                    break
                candidate = placement[hit.memory.id]
                if accept(*candidate) or (candidate[2] is not None and accept(*candidate,compact=True)):
                    reserved_count += 1
                    if reserved_count >= 2:
                        break

        for index,(_,candidates) in enumerate(groups):
            for memory,hit in candidates:
                accept(index,memory,hit)

        parts = [header]
        rendered_ids = []
        for index,(title,candidates) in enumerate(groups):
            # Present the reservation in its normal ordered group.
            accepted = [(memory.id,selected[index][memory.id])
                        for memory,_ in candidates if memory.id in selected[index]]
            if accepted:
                # Select most recent first, but present the recent window chronologically.
                if title == "Recent events and private decisions":
                    accepted.reverse()
                parts.extend([headings[index],*(section for _,section in accepted)])
                rendered_ids.extend(mid for mid,_ in accepted)
        if touch:
            self._touch_memories(seen,now)
        return "".join(parts),tuple(rendered_ids)

    def export_markdown(self, root: str | Path, *, history_limit: int | None = 500) -> MarkdownExport:
        """Write a human-readable per-agent/world projection from a consistent DB snapshot.

        The repository database remains canonical. Each generated file is
        atomically replaced only if its bytes changed. User-owned files in the
        directory are reserved; no generated Markdown is imported as authority.
        history_limit applies separately to historical groups; None exports all.
        Referenced visible events are included even past a recent-event limit.
        """
        with self._store._projection_lock:
            return self._export_markdown(root,history_limit)

    def _export_markdown(self, root: str | Path, history_limit: int | None) -> MarkdownExport:
        if history_limit is not None and (type(history_limit) is not int or history_limit < 1):
            raise ValueError("History limit must be a positive integer or None")
        directory = _export_directory(root,self.agent_id,self.world_id)
        # (file, section, kind predicate, history cap applies)
        groups = (
            ("identity.md","Configured identity","kind='identity' AND scope_world='' AND superseded_by IS NULL",False),
            ("knowledge.md","Current observed facts","kind='fact' AND scope_world<>'' AND superseded_by IS NULL",False),
            ("knowledge.md","Current inferred beliefs","kind='belief' AND scope_world<>'' AND superseded_by IS NULL",False),
            ("knowledge.md","Superseded knowledge","kind IN ('fact','belief') AND superseded_by IS NOT NULL",True),
            ("episodes.md","Observed episodes and skill outcomes","kind IN ('observation','skill_outcome') AND scope_world<>''",True),
            ("dialogue.md","Attributed delivered dialogue","kind='dialogue' AND scope_world<>''",True),
            ("deliberations.md","Private decisions and intentions","kind='deliberation' AND scope_world<>''",True),
            ("reflections.md","Evidence-linked reflections","kind='reflection' AND scope_world<>''",True),
            ("skills.md","Personal generalized skill experiences","kind='skill_experience' AND scope_world=''",True),
        )
        selected = []
        event_rows: dict[int,sqlite3.Row] = {}
        # WAL provides a consistent read snapshot even if another process is writing.
        with self._store._lock:
            db = self._store._db
            db.execute("BEGIN")
            try:
                args = (self.agent_id,self.world_id)
                for filename,title,where,capped in groups:
                    scope = f"agent_id=? AND scope_world IN ('',?) AND {where}"
                    total = db.execute(f"SELECT count(*) FROM memories WHERE {scope}",args).fetchone()[0]
                    query = f"SELECT * FROM memories WHERE {scope} ORDER BY created_at DESC,id DESC"
                    rows = db.execute(query+" LIMIT ?",(*args,history_limit)) if capped and history_limit is not None else db.execute(query,args)
                    memories = self._hydrate(db,rows)
                    memories.reverse()
                    selected.append((filename,title,total,memories))
                event_filter = "e.world_id=? AND a.agent_id=?"
                event_args = (self.world_id,self.agent_id)
                event_count = db.execute(f"SELECT count(*) FROM events e JOIN event_audience a ON a.event_id=e.id WHERE {event_filter} AND e.kind<>'deliberation'",event_args).fetchone()[0]
                private_count = db.execute(f"SELECT count(*) FROM events e JOIN event_audience a ON a.event_id=e.id WHERE {event_filter} AND e.kind='deliberation'",event_args).fetchone()[0]
                query = f"SELECT e.* FROM events e JOIN event_audience a ON a.event_id=e.id WHERE {event_filter} AND e.kind<>'deliberation' ORDER BY e.occurred_at DESC,e.id DESC"
                rows = db.execute(query+" LIMIT ?",(*event_args,history_limit)) if history_limit is not None else db.execute(query,event_args)
                event_rows.update((r["id"],r) for r in rows)
                referenced = sorted({eid for _,_,_,memories in selected for memory in memories for eid in memory.event_ids} - event_rows.keys())
                for offset in range(0,len(referenced),500):
                    ids = referenced[offset:offset+500]
                    marks = ",".join("?" for _ in ids)
                    rows = db.execute(f"SELECT e.* FROM events e JOIN event_audience a ON a.event_id=e.id WHERE {event_filter} AND e.id IN ({marks})",(*event_args,*ids))
                    event_rows.update((r["id"],r) for r in rows)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

        location = {memory.id:filename for filename,_,_,memories in selected for memory in memories}
        event_locations = {eid:("deliberations.md" if row["kind"] == "deliberation" else "events.md") for eid,row in event_rows.items()}
        documents: dict[str,str] = {}
        totals = []
        for filename,title,total,memories in selected:
            if filename not in documents:
                documents[filename] = f"# {filename.removesuffix('.md').capitalize()}\n\nGenerated from this agent's scoped database records.\n\n"
            body = f"## {title}\n\nIncluded {len(memories)} of {total} records.\n\n"
            body += "".join(_project_memory(memory,location,event_locations) for memory in memories)
            documents[filename] += body
            totals.append((title,filename,len(memories),total))
        ordinary = sorted((row for row in event_rows.values() if row["kind"] != "deliberation"),key=lambda r:(r["occurred_at"],r["id"]))
        private = sorted((row for row in event_rows.values() if row["kind"] == "deliberation"),key=lambda r:(r["occurred_at"],r["id"]))
        documents["events.md"] = (f"# Witnessed event evidence\n\nIncluded {len(ordinary)} of {event_count} visible events, including referenced evidence.\n\n" +
                                   "".join(_project_event(row) for row in ordinary))
        documents["deliberations.md"] += (f"## Private deliberation evidence\n\nIncluded {len(private)} of {private_count} declared decision events.\n\n" +
                                            "".join(_project_event(row) for row in private))
        manifest = "# Agent memory projection\n\nSQLite is the durable memory source. These files form a readable snapshot and may be regenerated. Update validated facts through the memory API. Keep human-only annotations in a separate file.\n\n"
        manifest += _literal_markdown(json.dumps({"agent_id":self.agent_id,"world_id":self.world_id,"history_limit":history_limit},ensure_ascii=False,indent=2),"json") + "\n"
        manifest += "| Section | File | Included | Total |\n| --- | --- | ---: | ---: |\n"
        manifest += "".join(f"| {title} | [{filename}]({filename}) | {included} | {total} |\n" for title,filename,included,total in totals)
        manifest += f"| Witnessed events | [events.md](events.md) | {len(ordinary)} | {event_count} |\n"
        manifest += f"| Private decision evidence | [deliberations.md](deliberations.md) | {len(private)} | {private_count} |\n\n"
        manifest += "## Snapshot file hashes\n\nThe manifest is replaced after all other files. Verify these hashes to detect edited or partially updated snapshots.\n\n| File | SHA-256 |\n| --- | --- |\n"
        data = {name:body.encode("utf-8") for name,body in documents.items()}
        for name,contents in data.items():
            manifest += f"| [{name}]({name}) | `{hashlib.sha256(contents).hexdigest()}` |\n"
        data["README.md"] = manifest.encode("utf-8")
        files = tuple(directory/name for name in data)
        changed = tuple(path for path in files if _atomic_markdown(path,data[path.name]))
        return MarkdownExport(directory,files,changed,len(location),len(event_rows))


# Generic name for projects that do not model a civilization. Existing callers
# can continue importing SocietyMemory without changing their source.
MemoryStore = SocietyMemory
