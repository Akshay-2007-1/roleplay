"""Evidence-linked spatial knowledge and directed travel experience for MASM.

All coordinates belong to a caller-defined world, space, unit and origin.
The controller still senses, verifies and navigates; this module remembers
observations, delivered reports and measured travel attempts. It never reads
an authoritative map or generates a path from unknown terrain.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import time
from typing import Callable, Sequence

if __package__:
    from .society_memory import (AgentMemory, _atomic_markdown, _export_directory, _importance,
                                 _lexical_cosine, _literal_markdown, _nonempty, _words)
else:
    from society_memory import (AgentMemory, _atomic_markdown, _export_directory, _importance,
                                _lexical_cosine, _literal_markdown, _nonempty, _words)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS masm_places (
    id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    event_key TEXT NOT NULL,
    place_key TEXT NOT NULL,
    label TEXT NOT NULL,
    description TEXT NOT NULL,
    space TEXT NOT NULL,
    coordinates TEXT NOT NULL,
    coordinate_role TEXT NOT NULL CHECK(coordinate_role IN ('landmark','observation_location')),
    epistemic TEXT NOT NULL CHECK(epistemic IN ('observed','reported')),
    status TEXT NOT NULL CHECK(status IN ('present','obsolete')),
    importance REAL NOT NULL CHECK(importance BETWEEN 1 AND 10),
    uncertainty REAL NOT NULL CHECK(uncertainty >= 0),
    observed_at REAL NOT NULL,
    source_event INTEGER NOT NULL REFERENCES events(id),
    evidence_quote TEXT NOT NULL,
    coordinate_path TEXT,
    UNIQUE(agent_id,world_id,event_key)
);
CREATE INDEX IF NOT EXISTS masm_place_history ON masm_places(agent_id,world_id,place_key,epistemic,observed_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS masm_travel_attempts (
    id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    event_key TEXT NOT NULL,
    origin_revision INTEGER REFERENCES masm_places(id),
    destination_revision INTEGER NOT NULL REFERENCES masm_places(id),
    route_label TEXT NOT NULL,
    start_coordinates TEXT,
    end_coordinates TEXT NOT NULL,
    end_space TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('arrived','failed','partial','interrupted')),
    travel_cost REAL NOT NULL CHECK(travel_cost >= 0),
    cost_unit TEXT NOT NULL,
    tolerance REAL NOT NULL CHECK(tolerance >= 0),
    occurred_at REAL NOT NULL,
    source_event INTEGER NOT NULL REFERENCES events(id),
    evidence_quote TEXT NOT NULL,
    start_path TEXT,
    end_path TEXT NOT NULL,
    UNIQUE(agent_id,world_id,event_key)
);
CREATE INDEX IF NOT EXISTS masm_travel_scope ON masm_travel_attempts(agent_id,world_id,origin_revision,destination_revision,route_label,cost_unit);
CREATE UNIQUE INDEX IF NOT EXISTS masm_travel_evidence ON masm_travel_attempts(agent_id,world_id,source_event,
    coalesce(origin_revision,-1),destination_revision,route_label,cost_unit);
"""

_NUMBER = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])")


def _finite(value, label: str, *, nonnegative: bool = False) -> float:
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or (nonnegative and value<0):
        raise ValueError(f"Invalid {label}")
    return float(value)


def _coordinates(value) -> tuple[float,...]:
    if isinstance(value,dict):
        axes=next((axes for axes in (("x","y","z"),("x","y"),("x","z")) if all(axis in value for axis in axes)),None)
        if axes is None:
            raise ValueError("Coordinate mapping needs x/y, x/z or x/y/z")
        value=tuple(value[axis] for axis in axes)
    if not isinstance(value,(list,tuple)) or len(value) not in {2,3}:
        raise ValueError("Provide two or three numeric coordinates")
    return tuple(_finite(number,"coordinate") for number in value)


def _path(value, path: Sequence[str]):
    if isinstance(path,str) or not path or any(not isinstance(key,str) or not key for key in path):
        raise ValueError("Evidence path must be a nonempty sequence of object keys")
    try:
        for key in path:
            value=value[key]
    except (KeyError,TypeError,IndexError):
        raise ValueError("Evidence does not contain the specified coordinate path") from None
    return value


def _json(value) -> str:
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def _distance(a: tuple[float,...], b: tuple[float,...]) -> float:
    if len(a)!=len(b):
        raise ValueError("Coordinate dimensions must match")
    distance=math.dist(a,b)
    return _finite(distance,"distance")


@dataclass(frozen=True)
class PlaceRevision:
    id: int
    place_key: str
    label: str
    description: str
    space: str
    coordinates: tuple[float,...]
    coordinate_role: str
    epistemic: str
    status: str
    importance: float
    uncertainty: float
    observed_at: float
    source_event: int
    evidence_quote: str
    coordinate_path: tuple[str,...] | None
    source_memory_ids: tuple[int,...]


@dataclass(frozen=True)
class PlaceHit:
    place: PlaceRevision
    score: float
    relevance: float
    distance: float | None
    recency: float


@dataclass(frozen=True)
class TravelAttempt:
    id: int
    origin_revision: int | None
    destination_revision: int
    route_label: str
    start_coordinates: tuple[float,...] | None
    end_coordinates: tuple[float,...]
    end_space: str
    status: str
    travel_cost: float
    cost_unit: str
    tolerance: float
    occurred_at: float
    source_event: int
    evidence_quote: str
    start_path: tuple[str,...] | None
    end_path: tuple[str,...]
    source_memory_ids: tuple[int,...]


@dataclass(frozen=True)
class RouteEstimate:
    origin_revision: int | None
    destination_revision: int
    route_label: str
    cost_unit: str
    arrivals: int
    failures: int
    partial: int
    interrupted: int
    posterior_alpha: int
    posterior_beta: int
    arrival_probability: float
    mean_arrival_cost: float | None
    mean_attempt_cost: float
    last_attempt: float
    stale_endpoints: bool
    evidence_attempt_ids: tuple[int,...]


@dataclass(frozen=True)
class RouteHit:
    estimate: RouteEstimate
    origin: PlaceRevision | None
    destination: PlaceRevision
    score: float
    relevance: float
    distance_to_origin: float | None
    recency: float


class SpatialMemory:
    """Optional MASM extension using a bound agent's own world and database.

    Place keys are caller-chosen stable identities, distinct from labels. An
    observation and a later report can coexist as competing location evidence.
    Superseded or obsolete entries are retained in the complete history.
    """
    def __init__(self, memory: AgentMemory):
        self.memory=memory
        self.store=memory._store
        self.agent_id,self.world_id=memory.agent_id,memory.world_id
        with self.store._lock:
            self.store._db.executescript(_SCHEMA)

    @contextmanager
    def _snapshot(self):
        with self.store._lock:
            db=self.store._db
            outer=db.in_transaction
            if not outer:
                db.execute("BEGIN")
            try:
                yield
                if not outer:
                    db.execute("COMMIT")
            except BaseException:
                if not outer:
                    db.execute("ROLLBACK")
                raise

    def _event(self, event_id: int, quote: str) -> dict:
        if type(event_id) is not int or event_id<=0:
            raise ValueError("Evidence requires a positive event ID")
        event=self.memory.event(event_id)
        if event is None:
            raise ValueError("Spatial evidence must belong to this agent and world")
        source=event["payload"].get("utterance") if event["kind"]=="dialogue" else event["text"]
        if not isinstance(source,str) or _nonempty(quote,"evidence quote") not in source:
            raise ValueError("Quote must be verbatim from the source event")
        return event

    def _source_ids(self, event_id: int) -> tuple[int,...]:
        return tuple(memory.id for memory in self.memory.memories_for_event(event_id))

    def _source_id_map(self, rows) -> dict[int,tuple[int,...]]:
        """Batch the scoped provenance lookups used by strategic retrieval."""
        event_ids=tuple(dict.fromkeys(row["source_event"] for row in rows))
        sources={}
        with self.store._lock:
            db=self.store._db
            for offset in range(0,len(event_ids),500):
                chunk=event_ids[offset:offset+500]
                marks=",".join("?" for _ in chunk)
                matches=db.execute(f"""SELECT e.event_id,m.id FROM memory_events e JOIN memories m ON m.id=e.memory_id
                    WHERE m.agent_id=? AND m.scope_world IN ('',?) AND e.event_id IN ({marks}) ORDER BY m.id""",
                    (self.agent_id,self.world_id,*chunk))
                for event_id,memory_id in matches:
                    sources.setdefault(event_id,[]).append(memory_id)
        return {eid:tuple(ids) for eid,ids in sources.items()}

    @staticmethod
    def _check_coordinates(event, position, coordinate_path):
        if _coordinates(_path(event["payload"],coordinate_path))!=position:
            raise ValueError("Coordinates must match the identified evidence field")

    def record_place(self, event_key: str, *, place_key: str, label: str, description: str,
                     space: str, coordinates, coordinate_role: str, source_event_id: int,
                     evidence_quote: str, coordinate_path: Sequence[str] | None = None,
                     epistemic: str = "observed", status: str = "present", importance: float = 5,
                     uncertainty: float = 0) -> PlaceRevision:
        """Append a scoped place revision using actual measured or quoted coordinates.

        Observations must cite a structured coordinate path in the event payload.
        Reports must include the coordinate tuple verbatim in received speech;
        a sender's assertion is never promoted into an observation. Use role
        ``observation_location`` for a vantage/arrival where something was seen,
        and ``landmark`` for its actually measured positional coordinates.
        The adapter identifies the space and coordinate role from real evidence.
        """
        event_key=_nonempty(event_key,"event key")
        place_key=_nonempty(place_key,"place key")
        label=_nonempty(label,"label")
        description=_nonempty(description,"description")
        space=_nonempty(space,"space")
        position=_coordinates(coordinates)
        if coordinate_role not in {"landmark","observation_location"} or status not in {"present","obsolete"}:
            raise ValueError("Unknown coordinate role or place status")
        event=self._event(source_event_id,evidence_quote)
        if epistemic=="observed":
            if event["kind"] not in {"observation","skill_outcome"} or coordinate_path is None:
                raise ValueError("An observed location needs measured observation evidence")
            if event["kind"]=="skill_outcome" and event["payload"].get("outcome")!="verified":
                raise ValueError("An observed place from a skill outcome requires a verified outcome")
            self._check_coordinates(event,position,coordinate_path)
            observed_space=event["payload"].get("space",event["payload"].get("dimension"))
            if isinstance(observed_space,str) and observed_space!=space:
                raise ValueError("Place space conflicts with observed evidence")
        elif epistemic=="reported":
            delivery=event["payload"].get("delivery",{})
            if (event["kind"]!="dialogue" or event["actor"]==self.agent_id or coordinate_path is not None
                or delivery.get("delivery") in {"submitted","pending","unknown","not_submitted"}):
                raise ValueError("Reported coordinates require genuine dialogue received from another party")
            numbers=tuple(float(number) for number in _NUMBER.findall(evidence_quote))
            if not any(numbers[i:i+len(position)]==position for i in range(len(numbers)-len(position)+1)):
                raise ValueError("Reported coordinates must occur explicitly in the quoted utterance")
        else:
            raise ValueError("Epistemic status must be observed or reported")
        fields=(place_key,label,description,space,_json(position),coordinate_role,epistemic,status,_importance(importance),
                _finite(uncertainty,"uncertainty",nonnegative=True),event["occurred_at"],source_event_id,evidence_quote,
                _json(tuple(coordinate_path)) if coordinate_path is not None else None)
        columns=("place_key","label","description","space","coordinates","coordinate_role","epistemic","status","importance",
                 "uncertainty","observed_at","source_event","evidence_quote","coordinate_path")
        with self.store._write() as db:
            old=db.execute("SELECT * FROM masm_places WHERE agent_id=? AND world_id=? AND event_key=?",
                           (self.agent_id,self.world_id,event_key)).fetchone()
            if old:
                if tuple(old[name] for name in columns)!=fields:
                    raise ValueError("Place event key already has different coordinates or evidence")
                return self._place(old)
            cursor=db.execute("""INSERT INTO masm_places(agent_id,world_id,event_key,place_key,label,description,space,coordinates,
                coordinate_role,epistemic,status,importance,uncertainty,observed_at,source_event,evidence_quote,coordinate_path)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(self.agent_id,self.world_id,event_key,*fields))
            return self._place(db.execute("SELECT * FROM masm_places WHERE id=?",(cursor.lastrowid,)).fetchone())

    def _place(self, row, source_ids: tuple[int,...] | None = None) -> PlaceRevision:
        return PlaceRevision(row["id"],row["place_key"],row["label"],row["description"],row["space"],tuple(json.loads(row["coordinates"])),
                             row["coordinate_role"],row["epistemic"],row["status"],row["importance"],row["uncertainty"],row["observed_at"],
                             row["source_event"],row["evidence_quote"],tuple(json.loads(row["coordinate_path"])) if row["coordinate_path"] else None,
                             self._source_ids(row["source_event"]) if source_ids is None else source_ids)

    def _places(self, rows) -> list[PlaceRevision]:
        source_ids=self._source_id_map(rows)
        return [self._place(row,source_ids.get(row["source_event"],())) for row in rows]

    def get_place(self, revision_id: int) -> PlaceRevision | None:
        if type(revision_id) is not int or revision_id<=0:
            raise ValueError("Place revision ID must be a positive integer")
        with self.store._lock:
            row=self.store._db.execute("SELECT * FROM masm_places WHERE agent_id=? AND world_id=? AND id=?",
                                       (self.agent_id,self.world_id,revision_id)).fetchone()
            return self._place(row) if row else None

    def place_history(self, place_key: str | None = None) -> list[PlaceRevision]:
        with self.store._lock:
            sql="SELECT * FROM masm_places WHERE agent_id=? AND world_id=?"
            args=(self.agent_id,self.world_id)
            if place_key is not None:
                sql+=" AND place_key=?";args+=(place_key,)
            rows=self.store._db.execute(sql+" ORDER BY observed_at,id",args).fetchall()
            return self._places(rows)

    def current_places(self, *, include_obsolete: bool = False) -> list[PlaceRevision]:
        """Latest observation plus any later competing report for a stable place.

        A reported absence/move cannot invalidate an observation. A subsequent
        independently observed absence makes its observed location obsolete.
        Historical reports are still inspectable by place_history().
        """
        with self.store._lock:
            rows=self.store._db.execute("""SELECT * FROM (SELECT p.*,row_number() OVER (
                PARTITION BY place_key,epistemic ORDER BY observed_at DESC,id DESC) AS rn
                FROM masm_places p WHERE agent_id=? AND world_id=?) WHERE rn=1 ORDER BY place_key,epistemic""",
                                       (self.agent_id,self.world_id)).fetchall()
            groups={}
            for row in rows:
                groups.setdefault(row["place_key"],{})[row["epistemic"]]=row
            result=[]
            for versions in groups.values():
                observed=versions.get("observed"); reported=versions.get("reported")
                if observed is not None and (include_obsolete or observed["status"]!="obsolete"):
                    result.append(observed)
                if (reported is not None and (observed is None or reported["observed_at"]>observed["observed_at"])
                    and (include_obsolete or reported["status"]!="obsolete")):
                    result.append(reported)
            return self._places(result)

    @staticmethod
    def _relevance(query: str, text: str, semantic_relevance) -> float:
        relevance=_lexical_cosine(_words(query),text) if query else 0
        if semantic_relevance is not None and query:
            semantic=_finite(semantic_relevance(query,text),"semantic relevance",nonnegative=True)
            if semantic>1:
                raise ValueError("Semantic relevance must be in [0,1]")
            relevance=max(relevance,semantic)
        return relevance

    @staticmethod
    def _recency(occurred_at: float, now: float, half_life_seconds: float) -> float:
        return 2**(-max(0,now-occurred_at)/half_life_seconds)

    @staticmethod
    def _query_params(position, space, now, distance_scale, half_life_seconds, limit):
        if position is not None and not space:
            raise ValueError("Distance retrieval requires an explicit space")
        position=None if position is None else _coordinates(position)
        now=time.time() if now is None else _finite(now,"query timestamp")
        if _finite(distance_scale,"distance scale")<=0 or _finite(half_life_seconds,"recency half-life")<=0:
            raise ValueError("Distance scale and half-life must be positive")
        if type(limit) is not int or not 1<=limit<=1000:
            raise ValueError("Invalid retrieval limit")
        return position,now

    def recall_places(self, query: str = "", *, space: str | None = None, position=None, now: float | None = None,
                      distance_scale: float = 64, half_life_seconds: float = 86400, limit: int = 8,
                      include_obsolete: bool = False, semantic_relevance: Callable[[str,str],float] | None = None) -> list[PlaceHit]:
        """Recall current candidates ranked by text, proximity, recency, priority and evidence."""
        position,now=self._query_params(position,space,now,distance_scale,half_life_seconds,limit)
        hits=[]
        for place in self.current_places(include_obsolete=include_obsolete):
            if space is not None and place.space!=space or position is not None and len(position)!=len(place.coordinates):
                continue
            relevance=self._relevance(query,f"{place.label}\n{place.description}\n{place.evidence_quote}",semantic_relevance)
            distance=_distance(position,place.coordinates) if position is not None else None
            proximity=1/(1+distance/distance_scale) if distance is not None else 0
            recency=self._recency(place.observed_at,now,half_life_seconds)
            confidence=1 if place.epistemic=="observed" else .45
            confidence*=1/(1+place.uncertainty/distance_scale)
            if place.status=="obsolete": confidence*=.25
            score=2*relevance+proximity+.5*recency+.5*place.importance/10+.5*confidence
            hits.append(PlaceHit(place,score,relevance,distance,recency))
        return sorted(hits,key=lambda hit:(-hit.score,-hit.place.observed_at,hit.place.id))[:limit]

    def record_travel(self, event_key: str, *, destination_revision: int, route_label: str, status: str,
                      travel_cost: float, cost_unit: str, source_event_id: int, evidence_quote: str,
                      end_coordinates, end_space: str, end_path: Sequence[str], origin_revision: int | None = None,
                      start_coordinates=None, start_path: Sequence[str] | None = None, tolerance: float = 2) -> TravelAttempt:
        """Record an actual trip or visit against *exact* endpoint revisions.

        Supply origin and measured start for a route, or omit both for a standalone
        visit attempt. Failed/partial/interrupted attempts retain measured progress.
        Arrival requires an observed end within tolerance and the correct space.
        Travel cost is a caller-measured value in an explicit unit; no route is
        inferred to exist between arbitrary places. The adapter identifies actual
        start/end positions inside the cited observation payload.
        """
        event_key=_nonempty(event_key,"event key")
        route_label=_nonempty(route_label,"route label")
        end_space=_nonempty(end_space,"end space")
        cost_unit=_nonempty(cost_unit,"cost unit")
        end=_coordinates(end_coordinates)
        cost=_finite(travel_cost,"travel cost",nonnegative=True)
        tolerance=_finite(tolerance,"tolerance",nonnegative=True)
        if status not in {"arrived","failed","partial","interrupted"}:
            raise ValueError("Unknown travel outcome")
        destination=self.get_place(destination_revision)
        origin=self.get_place(origin_revision) if origin_revision is not None else None
        if destination is None or (origin_revision is not None and origin is None):
            raise ValueError("Travel endpoints must be visible place revisions in this world")
        if destination.status=="obsolete" or (origin is not None and origin.status=="obsolete"):
            raise ValueError("A new travel attempt cannot target an explicitly obsolete revision")
        event=self._event(source_event_id,evidence_quote)
        if event["kind"] not in {"observation","skill_outcome"} or event["actor"]!=self.agent_id:
            raise ValueError("Travel memory requires this agent's actual outcome evidence")
        if event["kind"]=="skill_outcome" and event["payload"].get("outcome")!={"arrived":"verified","failed":"failed","partial":"partial","interrupted":"interrupted"}[status]:
            raise ValueError("Travel status disagrees with verified skill outcome")
        if event["occurred_at"]<max(destination.observed_at,origin.observed_at if origin else 0):
            raise ValueError("Travel must not precede knowledge of the endpoint revisions")
        self._check_coordinates(event,end,end_path)
        evidence_space=event["payload"].get("end_space",event["payload"].get("space",event["payload"].get("dimension")))
        if isinstance(evidence_space,str) and evidence_space!=end_space:
            raise ValueError("End space conflicts with outcome evidence")
        if origin is None and (start_coordinates is not None or start_path is not None):
            raise ValueError("A standalone visit cannot cite an unbound route origin")
        start=None
        if origin is not None:
            start=_coordinates(start_coordinates)
            if start_path is None:
                raise ValueError("A route requires an observed start coordinate path")
            self._check_coordinates(event,start,start_path)
            if _distance(start,origin.coordinates)>tolerance:
                raise ValueError("Measured route start is too far from the declared origin")
            if isinstance(event["payload"].get("start_space"),str) and event["payload"]["start_space"]!=origin.space:
                raise ValueError("Route origin conflicts with observed start space")
        if status=="arrived" and (destination.space!=end_space or _distance(end,destination.coordinates)>tolerance):
            raise ValueError("A verified arrival must reach the destination space and position")
        fields=(origin_revision,destination_revision,route_label,_json(start) if start is not None else None,_json(end),end_space,status,
                cost,cost_unit,tolerance,event["occurred_at"],source_event_id,evidence_quote,
                _json(tuple(start_path)) if start_path is not None else None,_json(tuple(end_path)))
        columns=("origin_revision","destination_revision","route_label","start_coordinates","end_coordinates","end_space","status","travel_cost",
                 "cost_unit","tolerance","occurred_at","source_event","evidence_quote","start_path","end_path")
        with self.store._write() as db:
            old=db.execute("SELECT * FROM masm_travel_attempts WHERE agent_id=? AND world_id=? AND event_key=?",
                           (self.agent_id,self.world_id,event_key)).fetchone()
            if old is None:
                old=db.execute("""SELECT * FROM masm_travel_attempts WHERE agent_id=? AND world_id=? AND source_event=?
                    AND origin_revision IS ? AND destination_revision=? AND route_label=? AND cost_unit=?""",
                    (self.agent_id,self.world_id,source_event_id,origin_revision,destination_revision,route_label,cost_unit)).fetchone()
            if old:
                if tuple(old[name] for name in columns)!=fields:
                    raise ValueError("Travel event key already has different outcome evidence")
                return self._attempt(old)
            cursor=db.execute("""INSERT INTO masm_travel_attempts(agent_id,world_id,event_key,origin_revision,destination_revision,
                route_label,start_coordinates,end_coordinates,end_space,status,travel_cost,cost_unit,tolerance,occurred_at,source_event,evidence_quote,start_path,end_path)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(self.agent_id,self.world_id,event_key,*fields))
            return self._attempt(db.execute("SELECT * FROM masm_travel_attempts WHERE id=?",(cursor.lastrowid,)).fetchone())

    def _attempt(self, row, source_ids: tuple[int,...] | None = None) -> TravelAttempt:
        return TravelAttempt(row["id"],row["origin_revision"],row["destination_revision"],row["route_label"],
                             tuple(json.loads(row["start_coordinates"])) if row["start_coordinates"] else None,tuple(json.loads(row["end_coordinates"])),
                             row["end_space"],row["status"],row["travel_cost"],row["cost_unit"],row["tolerance"],row["occurred_at"],row["source_event"],
                             row["evidence_quote"],tuple(json.loads(row["start_path"])) if row["start_path"] else None,tuple(json.loads(row["end_path"])),
                             self._source_ids(row["source_event"]) if source_ids is None else source_ids)

    def travel_history(self, *, destination_revision: int | None = None) -> list[TravelAttempt]:
        with self.store._lock:
            sql="SELECT * FROM masm_travel_attempts WHERE agent_id=? AND world_id=?"
            args=(self.agent_id,self.world_id)
            if destination_revision is not None:
                sql+=" AND destination_revision=?";args+=(destination_revision,)
            rows=self.store._db.execute(sql+" ORDER BY occurred_at,id",args).fetchall()
            source_ids=self._source_id_map(rows)
            return [self._attempt(row,source_ids.get(row["source_event"],())) for row in rows]

    def route_estimates(self, *, include_stale: bool = False) -> list[RouteEstimate]:
        """Observed Beta(1,1) posterior for each directed, revision-specific route.

        Arrivals add successes, failures add failures. Partial/interrupted
        attempts preserve experience but do not update binary confidence.
        Route reversal, different units, and relocated endpoints are separate.
        Reobserving the same place at the same location preserves useful route
        evidence while every attempt retains its original endpoint revision IDs.
        Beta mean estimates historical arrival rates, not current traversability.
        """
        with self._snapshot():
            return self._route_estimates(include_stale=include_stale)

    def _route_estimates(self, *, include_stale: bool) -> list[RouteEstimate]:
        revisions={place.id:place for place in self.place_history()}
        def anchor(place_id):
            if place_id is None:
                return None
            place=revisions[place_id]
            return (place.place_key,place.space,place.coordinates,place.coordinate_role)
        current={}
        for place in self.current_places():
            key=anchor(place.id)
            old=current.get(key)
            if old is None or place.epistemic=="observed":
                current[key]=place.id
        groups={}
        for attempt in self.travel_history():
            key=(anchor(attempt.origin_revision),anchor(attempt.destination_revision),attempt.route_label,attempt.cost_unit)
            groups.setdefault(key,[]).append(attempt)
        estimates=[]
        for (origin_anchor,dest_anchor,label,unit),attempts in groups.items():
            stale=dest_anchor not in current or origin_anchor is not None and origin_anchor not in current
            if stale and not include_stale:
                continue
            origin=current.get(origin_anchor,attempts[-1].origin_revision)
            dest=current.get(dest_anchor,attempts[-1].destination_revision)
            counts={status:sum(attempt.status==status for attempt in attempts) for status in ("arrived","failed","partial","interrupted")}
            alpha,beta=1+counts["arrived"],1+counts["failed"]
            successful=[attempt.travel_cost for attempt in attempts if attempt.status=="arrived"]
            estimates.append(RouteEstimate(origin,dest,label,unit,counts["arrived"],counts["failed"],counts["partial"],counts["interrupted"],
                                           alpha,beta,alpha/(alpha+beta),sum(successful)/len(successful) if successful else None,
                                           sum(attempt.travel_cost for attempt in attempts)/len(attempts),attempts[-1].occurred_at,stale,
                                           tuple(attempt.id for attempt in attempts)))
        return sorted(estimates,key=lambda item:(-item.last_attempt,item.destination_revision,item.route_label))

    def recall_routes(self, query: str = "", *, space: str | None = None, position=None, now: float | None = None,
                      distance_scale: float = 64, half_life_seconds: float = 86400, limit: int = 8,
                      include_stale: bool = False, semantic_relevance: Callable[[str,str],float] | None = None) -> list[RouteHit]:
        position,now=self._query_params(position,space,now,distance_scale,half_life_seconds,limit)
        hits=[]
        with self._snapshot():
            places={place.id:place for place in self.place_history()}
            estimates=self._route_estimates(include_stale=include_stale)
        for estimate in estimates:
            destination=places[estimate.destination_revision]
            origin=places[estimate.origin_revision] if estimate.origin_revision is not None else None
            anchor=origin or destination
            if space is not None and anchor.space!=space or position is not None and len(position)!=len(anchor.coordinates):
                continue
            description=f"{estimate.route_label}\n{destination.label}\n{destination.description}\n{origin.label if origin else ''}"
            relevance=self._relevance(query,description,semantic_relevance)
            distance=_distance(position,anchor.coordinates) if position is not None else None
            proximity=1/(1+distance/distance_scale) if distance is not None else 0
            recency=self._recency(estimate.last_attempt,now,half_life_seconds)
            score=2*relevance+proximity+.5*recency+.5*destination.importance/10+.5*estimate.arrival_probability
            if estimate.stale_endpoints: score*=.5
            hits.append(RouteHit(estimate,origin,destination,score,relevance,distance,recency))
        return sorted(hits,key=lambda hit:(-hit.score,-hit.estimate.last_attempt,hit.destination.id))[:limit]

    def render_markdown_context(self, query: str = "", *, space: str | None = None, position=None, now: float | None = None,
                                limit: int = 6, max_chars: int = 3200, semantic_relevance=None) -> tuple[str,tuple[int,...],tuple[int,...],tuple[int,...]]:
        """Bounded place/route context, exact rendered place/attempt/source-memory IDs."""
        if type(max_chars) is not int or max_chars<1:
            raise ValueError("Invalid context budget")
        with self._snapshot():
            return self._render_context(query,space,position,now,limit,max_chars,semantic_relevance)

    def _render_context(self, query, space, position, now, limit, max_chars, semantic_relevance):
        header="## Spatial memory\n\nPrior observations, reported locations and actual route outcomes. Recheck current conditions before navigating.\n\n"
        parts=[]; place_ids=set(); attempt_ids=set(); memory_ids=set(); used=len(header)
        for hit in self.recall_places(query,space=space,position=position,now=now,limit=limit,semantic_relevance=semantic_relevance):
            place=hit.place
            section=self._place_section(place,{place.id})
            if used+len(section)>max_chars:
                continue
            parts.append(section); used+=len(section)
            place_ids.add(place.id); memory_ids.update(place.source_memory_ids)
        attempts={attempt.id:attempt for attempt in self.travel_history()}
        for hit in self.recall_routes(query,space=space,position=position,now=now,limit=limit,semantic_relevance=semantic_relevance):
            # Only present routes whose actual endpoint evidence fits the prompt.
            endpoint_ids={hit.destination.id}
            if hit.origin: endpoint_ids.add(hit.origin.id)
            missing=[place for place in (hit.origin,hit.destination) if place and place.id not in place_ids]
            route_sources={mid for attempt_id in hit.estimate.evidence_attempt_ids for mid in attempts[attempt_id].source_memory_ids}
            section=("".join(self._place_section(place,{place.id}) for place in missing)+self._route_section(hit.estimate)
                     +f"Route outcome source memories {tuple(sorted(route_sources))}\n\n")
            if used+len(section)>max_chars:
                continue
            parts.append(section); used+=len(section)
            place_ids.update(endpoint_ids)
            for place in missing: memory_ids.update(place.source_memory_ids)
            attempt_ids.update(hit.estimate.evidence_attempt_ids)
            memory_ids.update(route_sources)
        return (header+"".join(parts) if parts else "",tuple(sorted(place_ids)),tuple(sorted(attempt_ids)),tuple(sorted(memory_ids)))

    @staticmethod
    def _place_section(place: PlaceRevision, current_ids: set[int]) -> str:
        current="current evidence" if place.id in current_ids else "historical evidence"
        return (f"### Place revision {place.id}\n- `{place.epistemic}` · `{place.status}` · {current} · observed {place.observed_at:.6f}\n"
                +_literal_markdown(_json({"place_key":place.place_key,"label":place.label,"space":place.space,"coordinates":place.coordinates,
                                          "coordinate_role":place.coordinate_role,"importance":place.importance,"uncertainty":place.uncertainty}),"json")
                +_literal_markdown(place.description)+f"- Source event {place.source_event}; source memories {place.source_memory_ids}\n"
                +_literal_markdown(place.evidence_quote)+"\n")

    @staticmethod
    def _route_section(estimate: RouteEstimate) -> str:
        return (f"### Route estimate to place revision {estimate.destination_revision}\n"
                +_literal_markdown(_json({"origin_revision":estimate.origin_revision,"route_label":estimate.route_label,"cost_unit":estimate.cost_unit,
                    "arrivals":estimate.arrivals,"failures":estimate.failures,"partial":estimate.partial,"interrupted":estimate.interrupted,
                    "posterior_alpha":estimate.posterior_alpha,"posterior_beta":estimate.posterior_beta,"arrival_probability":estimate.arrival_probability,
                    "mean_arrival_cost":estimate.mean_arrival_cost,"mean_attempt_cost":estimate.mean_attempt_cost,"last_attempt":estimate.last_attempt,
                    "stale_endpoints":estimate.stale_endpoints,"evidence_attempt_ids":estimate.evidence_attempt_ids}),"json")+"\n")

    @staticmethod
    def _attempt_section(attempt: TravelAttempt) -> str:
        return (f"### Travel attempt {attempt.id}\n- Outcome `{attempt.status}` · observed {attempt.occurred_at:.6f}\n"
                +_literal_markdown(_json({"origin_revision":attempt.origin_revision,"destination_revision":attempt.destination_revision,"route_label":attempt.route_label,
                    "start_coordinates":attempt.start_coordinates,"end_coordinates":attempt.end_coordinates,"end_space":attempt.end_space,
                    "travel_cost":attempt.travel_cost,"cost_unit":attempt.cost_unit,"arrival_tolerance":attempt.tolerance}),"json")
                +f"- Source event {attempt.source_event}; source memories {attempt.source_memory_ids}\n"+_literal_markdown(attempt.evidence_quote)+"\n")

    def export_markdown(self, root: str | Path) -> tuple[Path,Path]:
        """Complete scoped place and travel history, atomically regenerated."""
        with self.store._projection_lock:
            directory=_export_directory(root,self.agent_id,self.world_id)
            places=directory/"places.md"; routes=directory/"routes.md"
            with self._snapshot():
                current={place.id for place in self.current_places(include_obsolete=True)}
                place_doc="# Places\n\nAll observed and reported revisions in this world. Observations and reports retain distinct provenance.\n\n"
                place_doc+="".join(self._place_section(place,current) for place in self.place_history())
                route_doc="# Travel history\n\nDirected route and visit estimates from actual attempts. Historical endpoints are retained.\n\n## Route and visit estimates\n\n"
                route_doc+="".join(self._route_section(estimate) for estimate in self._route_estimates(include_stale=True))
                route_doc+="## All actual travel attempts\n\n"+"".join(self._attempt_section(attempt) for attempt in self.travel_history())
            _atomic_markdown(places,place_doc.encode("utf-8")); _atomic_markdown(routes,route_doc.encode("utf-8"))
            return places,routes
