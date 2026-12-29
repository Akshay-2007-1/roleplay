"""Trusted delivery router for owner-bound MASM memories and world knowledge.

The coordinator database is private infrastructure. Only its global_events
table is exported as public history. An optional independent observer archive
retains dispatch evidence, including events with no character witnesses.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
from typing import Iterable, Mapping

if __package__:
    from .society_memory import SocietyMemory, _atomic_markdown, _importance, _literal_markdown, _nonempty, _timestamp
else:
    from society_memory import SocietyMemory, _atomic_markdown, _importance, _literal_markdown, _nonempty, _timestamp


def _ids(people: Iterable[str]) -> tuple[str,...]:
    if isinstance(people,str):
        raise ValueError("Supply a collection of character IDs")
    return tuple(sorted({_nonempty(person,"character ID") for person in people}))


def _json(value) -> str:
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))


@dataclass(frozen=True)
class RoutingResult:
    event_key: str
    active_roster: tuple[str,...]
    audience: tuple[str,...]
    globalized: bool


class WorldMemory:
    """Trusted single-world coordinator; never give its database to an agent.

    Dispatch actual observations/receipts, not predictions, to the registered
    owner-bound personal stores. The explicit share_globally flag is only a
    public candidate: at least two active characters must all be in the actual
    informed audience. Eligibility is frozen at the original dispatch.
    """

    def __init__(self, path: str | Path, world_id: str, personal_stores: Mapping[str,SocietyMemory] | None = None,
                 *, observer_store: SocietyMemory | None = None):
        self.world_id = _nonempty(world_id,"world_id")
        if observer_store is not None and observer_store.owner_agent_id is not None:
            raise ValueError("The trusted observer archive must be unowned")
        self._observer = observer_store
        self._personal: dict[str,SocietyMemory] = {}
        self._lock = threading.RLock()
        for agent,store in (personal_stores or {}).items():
            if store.owner_agent_id != agent:
                raise ValueError("Register each personal store under its persisted owner ID")
            self.register_personal(store)
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True,exist_ok=True)
        self._db = sqlite3.connect(str(path),timeout=10,check_same_thread=False,isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS world_identity(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS roster(agent TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS dispatches(
                event_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, occurred_at REAL NOT NULL,
                roster TEXT NOT NULL, audience TEXT NOT NULL, eligible INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS global_events(
                sequence INTEGER PRIMARY KEY, event_key TEXT UNIQUE NOT NULL REFERENCES dispatches(event_key),
                kind TEXT NOT NULL, actor TEXT, text TEXT NOT NULL, occurred_at REAL NOT NULL, game_tick INTEGER,
                importance REAL NOT NULL, evidence TEXT NOT NULL, roster TEXT NOT NULL, audience TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS global_audience(
                sequence INTEGER NOT NULL REFERENCES global_events(sequence), agent TEXT NOT NULL,
                PRIMARY KEY(sequence,agent)
            );
            CREATE INDEX IF NOT EXISTS global_audience_agent ON global_audience(agent,sequence);
            CREATE TABLE IF NOT EXISTS groups(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, parent_id TEXT REFERENCES groups(id)
            );
            CREATE TABLE IF NOT EXISTS memberships(
                agent TEXT NOT NULL, group_id TEXT NOT NULL REFERENCES groups(id), PRIMARY KEY(agent,group_id)
            );
        """)
        try:
            with self._transaction() as db:
                existing = db.execute("SELECT id FROM world_identity").fetchone()
                if existing and existing[0] != self.world_id:
                    raise ValueError("Coordinator database is already assigned to another world")
                if not existing:
                    db.execute("INSERT INTO world_identity VALUES(?)", (self.world_id,))
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _transaction(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self,*_):
        self.close()

    def register_personal(self, store: SocietyMemory):
        owner = store.owner_agent_id
        if owner is None:
            raise ValueError("A router requires individually owner-bound personal stores")
        with self._lock:
            self._personal[owner] = store

    def set_active_roster(self, active: Iterable[str]):
        people = _ids(active)
        with self._transaction() as db:
            if not set(people) <= self._personal.keys():
                raise ValueError("Register all active personal stores first")
            db.execute("DELETE FROM roster")
            db.executemany("INSERT INTO roster VALUES(?)",[(person,) for person in people])

    def active_roster(self) -> tuple[str,...]:
        with self._lock:
            return tuple(row[0] for row in self._db.execute("SELECT agent FROM roster ORDER BY agent"))

    def _route(self, event_key, kind, text, audience, *, actor=None, occurred_at=None, game_tick=None,
               importance=3, payload=None, public=False, mutate=None):
        key = _nonempty(event_key,"event_key")
        text = _nonempty(text,"event text")
        audience = _ids(audience)
        if type(public) is not bool:
            raise ValueError("share_globally must be boolean")
        importance = _importance(importance)
        evidence = payload or {}
        stamp = _timestamp(occurred_at)
        digest = hashlib.sha256(_json({"kind":kind,"text":text,"audience":audience,"actor":actor,
                                      "occurred_at":occurred_at,"game_tick":game_tick,"importance":importance,
                                      "evidence":evidence,"public":public}).encode()).hexdigest()
        with self._lock:
            if not set(audience) <= self._personal.keys():
                raise ValueError("Register all actual recipients before routing")
            with self._transaction() as db:
                row = db.execute("SELECT * FROM dispatches WHERE event_key=?",(key,)).fetchone()
                if row:
                    if row["fingerprint"] != digest:
                        raise ValueError("Dispatch key already exists with different evidence or audience")
                    roster = tuple(json.loads(row["roster"]))
                    eligible = bool(row["eligible"])
                    stamp = row["occurred_at"]
                    if row["done"]:
                        return RoutingResult(key,roster,audience,eligible)
                else:
                    roster = self.active_roster()
                    eligible = bool(public and len(roster)>=2 and set(roster)<=set(audience))
                    if mutate is not None:
                        mutate(db,roster)
                    db.execute("INSERT INTO dispatches(event_key,fingerprint,occurred_at,roster,audience,eligible) VALUES(?,?,?,?,?,?)",
                               (key,digest,stamp,_json(roster),_json(audience),int(eligible)))
            # A failure partway through dispatch leaves a pending anchor. Replaying
            # the same immutable event completes delivery idempotently using its
            # original roster, never a later roster with more favorable eligibility.
            for agent in audience:
                store = self._personal[agent]
                if kind == "dialogue":
                    store.record_dialogue(self.world_id,f"world:{key}",actor,text,[a for a in audience if a!=actor],
                                          occurred_at=stamp,game_tick=game_tick,importance=importance,
                                          delivery_metadata=evidence.get("receipts",{}).get(agent))
                else:
                    store.record_observation(self.world_id,f"world:{key}",text,[agent],actor=actor,occurred_at=stamp,
                                              game_tick=game_tick,importance=importance,payload={"kind":kind,"evidence":evidence})
            if self._observer is not None:
                self._observer.record_observation(self.world_id,f"world:{key}",text,["@referee"],actor=actor,
                    occurred_at=stamp,game_tick=game_tick,importance=importance,
                    payload={"kind":kind,"evidence":evidence,"actual_audience":audience,"active_roster":roster,"globalized":eligible})
            with self._transaction() as db:
                if db.execute("SELECT done FROM dispatches WHERE event_key=?",(key,)).fetchone()[0]:
                    return RoutingResult(key,roster,audience,eligible)
                if eligible:
                    # Per-recipient receipts, positions and other private raw
                    # evidence stay in the personal/observer records. The
                    # globally shared event is its exact public statement.
                    shared_evidence = {"utterance":text} if kind == "dialogue" else evidence if kind.startswith("group_") else {}
                    sequence = int(db.execute("""INSERT INTO global_events(event_key,kind,actor,text,occurred_at,game_tick,
                        importance,evidence,roster,audience) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (key,kind,actor,text,stamp,game_tick,importance,_json(shared_evidence),_json(roster),_json(audience))).lastrowid)
                    db.executemany("INSERT INTO global_audience VALUES(?,?)",[(sequence,a) for a in audience])
                db.execute("UPDATE dispatches SET done=1 WHERE event_key=?",(key,))
            return RoutingResult(key,roster,audience,eligible)

    def record_observation(self, event_key: str, text: str, witnesses: Iterable[str], *, actor: str | None = None,
                           occurred_at: float | None = None, game_tick: int | None = None, importance: float = 3,
                           payload: dict | None = None, share_globally: bool = False) -> RoutingResult:
        return self._route(event_key,"observation",text,witnesses,actor=actor,occurred_at=occurred_at,game_tick=game_tick,
                           importance=importance,payload=payload,public=share_globally)

    def record_dialogue(self, event_key: str, speaker: str, utterance: str, delivered_to: Iterable[str], *,
                        occurred_at: float | None = None, game_tick: int | None = None, importance: float = 4,
                        receipts: Mapping[str,dict] | None = None, share_globally: bool = False) -> RoutingResult:
        """Route a completed delivery, with per-recipient verified receipt metadata.

        The speaker knows the utterance; every other recipient must have actually
        acknowledged it. Aggregate an actual broadcast before invoking this API.
        """
        speaker = _nonempty(speaker,"speaker")
        actual = _ids((speaker,*_ids(delivered_to)))
        receipts = dict(receipts or {})
        if not receipts.keys() <= set(actual):
            raise ValueError("Receipts must belong to actual participants")
        for recipient,receipt in receipts.items():
            if not isinstance(receipt,dict) or receipt.get("utterance",utterance) != utterance:
                raise ValueError("Invalid verified receipt")
            for field in ("sender","speaker"):
                if field in receipt and receipt[field] != speaker:
                    raise ValueError("Receipt sender must match speaker")
            for field in ("receiver","recipient"):
                if field in receipt and (receipt[field] not in actual or (recipient != speaker and receipt[field] != recipient)):
                    raise ValueError("Receipt must match its actual recipient")
        return self._route(event_key,"dialogue",utterance,actual,actor=speaker,occurred_at=occurred_at,
                           game_tick=game_tick,importance=importance,payload={"utterance":utterance,"receipts":receipts},public=share_globally)

    def _group(self, group_id: str):
        with self._lock:
            row = self._db.execute("SELECT id,name,parent_id FROM groups WHERE id=?",(group_id,)).fetchone()
            if not row:
                raise ValueError("Unknown group")
            return dict(row)

    @staticmethod
    def _require_parent_membership(db, group_id, members):
        if group_id is not None:
            for member in members:
                if not db.execute("SELECT 1 FROM memberships WHERE agent=? AND group_id=?",(member,group_id)).fetchone():
                    raise ValueError("A subgroup member must already belong to its parent group")

    def create_group(self, event_key: str, group_id: str, name: str, founders: Iterable[str], *,
                     parent_id: str | None = None, witnessed_by: Iterable[str] = (), occurred_at: float | None = None,
                     game_tick: int | None = None, share_globally: bool = False) -> RoutingResult:
        """Create a stable hierarchy only after the founder characters actually accept."""
        _nonempty(group_id,"group_id")
        _nonempty(name,"group name")
        founders = _ids(founders)
        if not founders:
            raise ValueError("A group requires accepting founders")
        parent = self._group(parent_id) if parent_id is not None else None
        descriptor = {"id":group_id,"name":name,"parent_id":parent_id,"parent_name":parent["name"] if parent else None}
        suffix = f" as a subgroup of {parent['name']}" if parent else ""

        def mutate(db,roster):
            if not set(founders)<=set(roster):
                raise ValueError("Founders must be active consenting characters")
            if db.execute("SELECT 1 FROM groups WHERE id=?",(group_id,)).fetchone():
                raise ValueError("Group ID already exists")
            self._require_parent_membership(db,parent_id,founders)
            db.execute("INSERT INTO groups VALUES(?,?,?)",(group_id,name,parent_id))
            db.executemany("INSERT INTO memberships VALUES(?,?)",[(a,group_id) for a in founders])

        return self._route(event_key,"group_created",f"{', '.join(founders)} formed {name}{suffix}.",(*founders,*_ids(witnessed_by)),
                           occurred_at=occurred_at,game_tick=game_tick,importance=7,payload={"group":descriptor,"founders":founders},
                           public=share_globally,mutate=mutate)

    def join_group(self, event_key: str, group_id: str, agent_id: str, *, witnessed_by: Iterable[str] = (),
                   occurred_at: float | None = None, game_tick: int | None = None, share_globally: bool = False) -> RoutingResult:
        return self._membership_event(event_key,group_id,agent_id,True,witnessed_by,occurred_at,game_tick,share_globally)

    def leave_group(self, event_key: str, group_id: str, agent_id: str, *, witnessed_by: Iterable[str] = (),
                    occurred_at: float | None = None, game_tick: int | None = None, share_globally: bool = False) -> RoutingResult:
        return self._membership_event(event_key,group_id,agent_id,False,witnessed_by,occurred_at,game_tick,share_globally)

    def _membership_event(self,key,group_id,agent,joining,witnessed_by,occurred_at,game_tick,public):
        _nonempty(agent,"agent_id")
        group = self._group(group_id)
        parent = self._group(group["parent_id"]) if group["parent_id"] else None
        group = group | {"parent_name":parent["name"] if parent else None}
        suffix = f" (subgroup of {parent['name']})" if parent else ""
        action = "joined" if joining else "left"

        def mutate(db,roster):
            if agent not in roster:
                raise ValueError("Membership changes require the affected character to be active")
            exists = db.execute("SELECT 1 FROM memberships WHERE agent=? AND group_id=?",(agent,group_id)).fetchone()
            if joining:
                if exists:
                    raise ValueError("Already a member")
                self._require_parent_membership(db,group["parent_id"],(agent,))
                db.execute("INSERT INTO memberships VALUES(?,?)",(agent,group_id))
            else:
                if not exists:
                    raise ValueError("Not a member")
                if db.execute("""SELECT 1 FROM memberships m JOIN groups g ON g.id=m.group_id
                    WHERE m.agent=? AND g.parent_id=?""",(agent,group_id)).fetchone():
                    raise ValueError("Leave direct subgroups before leaving their parent group")
                db.execute("DELETE FROM memberships WHERE agent=? AND group_id=?",(agent,group_id))

        return self._route(key,f"group_{action}",f"{agent} {action} {group['name']}{suffix}.",(agent,*_ids(witnessed_by)),actor=agent,
                           occurred_at=occurred_at,game_tick=game_tick,importance=7,payload={"group":group,"agent":agent},public=public,mutate=mutate)

    def affiliations(self, agent_id: str) -> list[dict]:
        """Trusted scheduler lookup for a character's own current memberships, not a membership directory."""
        with self._lock:
            rows = self._db.execute("""SELECT g.id,g.name,g.parent_id,p.name AS parent_name FROM memberships m
                  JOIN groups g ON g.id=m.group_id LEFT JOIN groups p ON g.parent_id=p.id
                  WHERE m.agent=? ORDER BY g.id""",(agent_id,))
            return [dict(r) for r in rows]

    @staticmethod
    def _public_row(row) -> dict:
        return dict(row) | {k:json.loads(row[k]) for k in ("evidence","roster","audience")}

    def global_history(self) -> list[dict]:
        """Trusted complete public history, including the original active-roster snapshots."""
        with self._lock:
            return [self._public_row(row) for row in self._db.execute("SELECT * FROM global_events ORDER BY sequence")]

    def global_events_for(self, agent_id: str) -> list[dict]:
        """Only global records actually delivered to this agent, even if the roster changed later."""
        with self._lock:
            rows = self._db.execute("""SELECT e.* FROM global_events e JOIN global_audience a ON a.sequence=e.sequence
                WHERE a.agent=? ORDER BY e.sequence""",(agent_id,))
            return [self._public_row(row) for row in rows]

    def currently_shared_events(self) -> list[dict]:
        """Global history actually known by every member of the current roster."""
        with self._lock:
            if len(self.active_roster()) < 2:
                return []
            rows = self._db.execute("""SELECT e.* FROM global_events e WHERE NOT EXISTS (
                SELECT 1 FROM roster r WHERE NOT EXISTS (
                    SELECT 1 FROM global_audience a WHERE a.sequence=e.sequence AND a.agent=r.agent
                )) ORDER BY e.sequence""")
            return [self._public_row(row) for row in rows]

    def export_global_markdown(self, directory: str | Path) -> Path:
        """Atomic complete public-history projection; trusted export, not a universal agent prompt."""
        root = Path(directory)
        root.mkdir(parents=True,exist_ok=True)
        result = root.resolve()/"global.md"
        with self._lock:
            records = self.global_history()
            current = self.currently_shared_events()
            sections = ["# Global world memory\n\nComplete history of explicitly public events delivered to every member of the active roster at the time. The current shared index lists only records also known to today's active roster. New arrivals receive only their actual deliveries.\n\n",
                        _literal_markdown(_json({"world_id":self.world_id,"current_roster":self.active_roster(),
                                                 "currently_shared_sequences":[e["sequence"] for e in current]}),"json"),"\n"]
            for event in records:
                sections.append(f"## Global event {event['sequence']}\n\n")
                metadata = {k:v for k,v in event.items() if k != "text"}
                sections.append(_literal_markdown(json.dumps(metadata,ensure_ascii=False,indent=2),"json")+"\n")
                sections.append(_literal_markdown(event["text"])+"\n")
            _atomic_markdown(result,"".join(sections).encode("utf-8"))
        return result
