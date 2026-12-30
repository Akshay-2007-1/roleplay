"""Directional, evidence-linked relationship appraisals in owner-scoped MASM."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path

from .society_memory import AgentMemory, _atomic_markdown, _export_directory, _literal_markdown, _timestamp

DIMENSIONS = ("familiarity", "trust", "affection", "resentment", "reliability")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS relationship_peers (
    agent_id TEXT NOT NULL, world_id TEXT NOT NULL, peer_key TEXT NOT NULL,
    peer_name TEXT NOT NULL, peer_id TEXT,
    PRIMARY KEY(agent_id,world_id,peer_key), UNIQUE(agent_id,world_id,peer_id)
);
CREATE TABLE IF NOT EXISTS relationship_batches (
    id INTEGER PRIMARY KEY, agent_id TEXT NOT NULL, world_id TEXT NOT NULL, peer_key TEXT NOT NULL,
    assessment_key TEXT NOT NULL, origin TEXT NOT NULL, model_id TEXT, prior_relation TEXT,
    at REAL NOT NULL, canonical TEXT NOT NULL,
    UNIQUE(agent_id,world_id,peer_key,assessment_key),
    FOREIGN KEY(agent_id,world_id,peer_key) REFERENCES relationship_peers(agent_id,world_id,peer_key)
);
CREATE TABLE IF NOT EXISTS relationship_dimensions (
    id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES relationship_batches(id),
    dimension TEXT NOT NULL, value INTEGER, confidence INTEGER, reason TEXT NOT NULL,
    evidence TEXT NOT NULL, memory_id INTEGER REFERENCES memories(id),
    UNIQUE(batch_id,dimension)
);
"""


@dataclass(frozen=True)
class RelationshipContext:
    agent_id: str
    world_id: str
    counterpart: str
    peer_id: str | None
    text: str
    event_ids: tuple[int, ...]
    memory_ids: tuple[int, ...]
    offered_evidence: tuple[tuple[int, str], ...]
    revision_ids: tuple[tuple[str, int | None], ...] = ()


@dataclass(frozen=True)
class Assessment:
    id: int
    dimension: str
    value: int | None
    confidence: int | None
    reason: str
    evidence: tuple[tuple[int, str], ...]
    memory_id: int | None
    origin: str
    model_id: str | None
    at: float


def _score(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 100):
        raise ValueError("Relationship scores must be integers 0–100 or null")
    return value


def _label(value, field, limit=240):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid {field}")
    return value.strip()


def _matches(a, b):
    return isinstance(a, str) and a.casefold() == b.casefold()


def _peer_id(value):
    return None if value is None or value == "" else _label(str(value), "peer identity")


def _positive(value):
    try:
        return float(value) > 0
    except (ValueError, TypeError):
        return False


class RelationshipLedger:
    """Append-only directional subjective assessments. The model can omit or hold dimensions independently.

    Every access is constrained to the bound owner's world. The evidence adapter
    cannot infer another person's trust or convert a drafted utterance to a receipt.
    """

    def __init__(self, memory: AgentMemory):
        self.memory, self.store = memory, memory._store
        self.agent_id, self.world_id = memory.agent_id, memory.world_id
        self.scope = (self.agent_id, self.world_id)
        with self.store._lock:
            self.store._db.executescript(_SCHEMA)

    def _counterpart(self, counterpart):
        name = _label(counterpart, "counterpart")
        if _matches(name, self.agent_id):
            raise ValueError("A relationship requires a different character")
        return name

    def _find_peer(self, db, counterpart, peer_id=None):
        row = db.execute("SELECT * FROM relationship_peers WHERE agent_id=? AND world_id=? AND peer_key=?",
                         (*self.scope, counterpart.casefold())).fetchone()
        if row and peer_id and row["peer_id"] and row["peer_id"] != peer_id:
            raise ValueError("Conflicting counterpart identity")
        if peer_id:
            other = db.execute("SELECT peer_key FROM relationship_peers WHERE agent_id=? AND world_id=? AND peer_id=?",
                               (*self.scope,peer_id)).fetchone()
            if other and other["peer_key"] != counterpart.casefold():
                raise ValueError("Counterpart identity already belongs to a different name")
        return row

    def _bind_peer(self, db, name, peer_id):
        row = self._find_peer(db,name,peer_id)
        if not row:
            db.execute("INSERT INTO relationship_peers VALUES(?,?,?,?,?)",(*self.scope,name.casefold(),name,peer_id))
        elif peer_id and not row["peer_id"]:
            db.execute("UPDATE relationship_peers SET peer_id=? WHERE agent_id=? AND world_id=? AND peer_key=?",
                       (peer_id,*self.scope,name.casefold()))

    def _history(self, db, counterpart):
        rows = db.execute("""SELECT d.*, b.origin,b.model_id,b.at FROM relationship_dimensions d
            JOIN relationship_batches b ON b.id=d.batch_id
            WHERE b.agent_id=? AND b.world_id=? AND b.peer_key=? ORDER BY b.at,d.id""",
            (*self.scope,counterpart.casefold()))
        return tuple(Assessment(r["id"],r["dimension"],r["value"],r["confidence"],r["reason"],
                                tuple(tuple(e) for e in json.loads(r["evidence"])),r["memory_id"],
                                r["origin"],r["model_id"],r["at"]) for r in rows)

    def history(self, counterpart, *, peer_id=None):
        counterpart=self._counterpart(counterpart)
        with self.store._lock:
            self._find_peer(self.store._db,counterpart,_peer_id(peer_id))
            return self._history(self.store._db,counterpart)

    def profile(self, counterpart, *, peer_id=None):
        current = dict.fromkeys(DIMENSIONS)
        for record in self.history(counterpart,peer_id=peer_id):
            current[record.dimension] = record
        return current

    def record_interaction(self, event_key, counterpart, text, *, peer_id=None, occurred_at=None, importance=5):
        """Record a real interaction personally observed by this owner.

        The hosting application establishes that it occurred. This method
        neither simulates the interaction nor implies the counterpart's feelings.
        Delivery of speech should instead use the core actual receipt API.
        """
        counterpart=self._counterpart(counterpart)
        description=_label(text,"interaction observation",4000)
        peer_id=_peer_id(peer_id)
        with self.store._lock:
            self._find_peer(self.store._db,counterpart,peer_id)
        return self.store.record_observation(self.world_id,event_key,f"Observed interaction with {counterpart}: {description}",
            [self.agent_id],actor=self.agent_id,occurred_at=occurred_at,importance=importance,
            payload={"interaction":{"counterpart":counterpart,"counterpart_id":peer_id,"observed":True}})

    def _evidence(self, event_id, counterpart, peer_id):
        """Return exact accessible event text and any actual counterpart identity."""
        event=self.memory.event(event_id)
        if not event:
            return None
        data=event["payload"]
        actor=event["actor"]
        actual_id=None
        literal=event["text"]
        if event["kind"]=="dialogue" and _matches(actor,counterpart):
            delivery=data.get("delivery",{})
            if (not isinstance(delivery,dict) or delivery.get("delivery")!="received" or
                not _matches(delivery.get("receiver"),self.agent_id)):
                return None
            actual_id=_peer_id(delivery.get("sender_id"))
            literal=data.get("utterance")
        elif event["kind"]=="observation":
            status=data.get("delivery")
            if isinstance(status,str) and status in {"submitted","draft","pending","offered_unconfirmed","not_offered"}:
                return None
            if _matches(actor,counterpart):
                # A trusted host identified this actor of a real personally
                # witnessed event. The audience gate remains authoritative.
                actual_id=_peer_id(data.get("actor_id"))
            elif _matches(actor,self.agent_id):
                interaction=data.get("interaction")
                if (not isinstance(interaction,dict) or interaction.get("observed") is not True or
                    not _matches(interaction.get("counterpart"),counterpart)):
                    return None
                actual_id=_peer_id(interaction.get("counterpart_id"))
            else:
                return None
        else:
            return None
        if actual_id and peer_id and actual_id!=peer_id:
            return None
        if not isinstance(literal,str) or not literal:
            return None
        return literal,actual_id

    def _prior(self, db, counterpart):
        return db.execute("""SELECT * FROM relationship_batches WHERE agent_id=? AND world_id=? AND peer_key=?
            AND origin='prior'""",(*self.scope,counterpart.casefold())).fetchone()

    def render_markdown_context(self, counterpart, *, peer_id=None, max_chars=1800):
        counterpart=self._counterpart(counterpart)
        with self.store._lock:
            self._find_peer(self.store._db,counterpart,_peer_id(peer_id))
            prior=self._prior(self.store._db,counterpart)
            current=self.profile(counterpart,peer_id=peer_id)
        lines=[]
        memory_ids=[]
        event_ids=[]
        rendered=[]

        def append(line):
            if sum(map(len,lines))+len(lines)+len(line)>max(0,max_chars):
                return False
            lines.append(line)
            return True

        if not append(f"## My private perspective on {counterpart}"):
            return "",(),()
        append("Independent subjective appraisals, not factual or reciprocal scores.")
        if prior:
            append(f"Frozen starting relationship: {prior['prior_relation']} (experiment configuration).")
        for name,value in current.items():
            if value is None or value.value is None:
                line=f"- {name}: unknown" + (f" (assessment {value.id}; Memory {value.memory_id})" if value else "")
            else:
                confidence=f", confidence {value.confidence}/100" if value.confidence is not None else ""
                line=f"- {name}: {value.value}/100{confidence} ({value.origin}; assessment {value.id}; Memory {value.memory_id or 'none'})"
            if append(line) and value:
                rendered.append(value)
                if value.memory_id is not None:
                    memory_ids.append(value.memory_id)
                event_ids.extend(eid for eid,_ in value.evidence)
        # Preserve recent actual reasons and exact quotes where the bounded
        # context permits, rather than presenting uninterpreted scalar scores.
        for value in sorted(rendered,key=lambda entry:entry.at,reverse=True):
            if value.origin!="model":
                continue
            if append(f"- {value.dimension} appraisal (Memory {value.memory_id}): {value.reason}"):
                for eid,quote in value.evidence:
                    append(f"  - Evidence event {eid}: {quote}")
        return "\n".join(lines),tuple(memory_ids),tuple(dict.fromkeys(event_ids))

    def assessment_context(self, counterpart, *, event_ids=(), peer_id=None, max_chars=1800):
        counterpart=self._counterpart(counterpart)
        peer_id=_peer_id(peer_id)
        with self.store._lock:
            peer=self._find_peer(self.store._db,counterpart,peer_id)
            peer_id=peer_id or (peer["peer_id"] if peer else None)
        with self.store._lock:
            head,memories,previous=self.render_markdown_context(counterpart,peer_id=peer_id,max_chars=min(max_chars,700))
            revisions=tuple((name,value.id if value else None) for name,value in self.profile(counterpart,peer_id=peer_id).items())
        offered=[]
        parts=[head]
        with self.store._lock:
            recent_actions=[row[0] for row in self.store._db.execute("""SELECT e.id FROM events e
                JOIN event_audience a ON a.event_id=e.id WHERE a.agent_id=? AND e.world_id=?
                AND (lower(e.actor)=? AND e.kind IN ('dialogue','observation')
                     OR e.actor=? AND e.kind='observation' AND lower(json_extract(e.payload,'$.interaction.counterpart'))=?
                     AND json_extract(e.payload,'$.interaction.observed')=1)
                ORDER BY e.id DESC LIMIT 6""",(*self.scope,counterpart.casefold(),self.agent_id,counterpart.casefold()))]
        # Current selected evidence first, followed by actual recent events and
        # earlier citations. Every candidate is independently validated below.
        for event_id in dict.fromkeys((*event_ids,*recent_actions,*previous)):
            if type(event_id) is not int:
                continue
            source=self._evidence(event_id,counterpart,peer_id)
            if source is None:
                continue
            excerpt,actual_id=source
            excerpt=excerpt[:500]
            segment=f"\nEvent {event_id}, exact evidence:\n{_literal_markdown(excerpt)}"
            if sum(map(len,parts))+len(segment)>max_chars:
                continue
            peer_id=peer_id or actual_id
            offered.append((event_id,excerpt))
            parts.append(segment)
        source_ids=tuple(dict.fromkeys([*memories,*(memory.id for eid,_ in offered
            for memory in self.memory.memories_for_event(eid) if memory.scope_world==self.world_id and
            memory.kind in {"dialogue","observation"})]))
        return RelationshipContext(*self.scope,counterpart,peer_id,"".join(parts),
                                   tuple(eid for eid,_ in offered),source_ids,tuple(offered),revisions)

    def _append(self, db, *, name, peer_id, key, origin, model_id, relation, dimensions, occurred_at, expected_revisions=None):
        timestamp=_timestamp(occurred_at)
        canonical=json.dumps(dimensions,sort_keys=True,ensure_ascii=False)
        values=(origin,model_id,relation,canonical)
        old=db.execute("""SELECT * FROM relationship_batches WHERE agent_id=? AND world_id=? AND peer_key=?
            AND assessment_key=?""",(*self.scope,name.casefold(),key)).fetchone()
        if old:
            if values!=(old["origin"],old["model_id"],old["prior_relation"],old["canonical"]) or (occurred_at is not None and timestamp!=old["at"]):
                raise ValueError("Relationship assessment key reused with different content")
            ids={row[0] for row in db.execute("SELECT id FROM relationship_dimensions WHERE batch_id=?",(old["id"],))}
            self._find_peer(db,name,peer_id)
            return tuple(record for record in self._history(db,name) if record.id in ids)
        if expected_revisions is not None:
            latest=self.profile(name,peer_id=peer_id)
            for item in dimensions:
                dim=item["dimension"]
                actual=latest[dim].id if latest[dim] else None
                if dim not in expected_revisions or actual!=expected_revisions[dim]:
                    raise ValueError("Relationship dimension changed since the offered review")
        self._bind_peer(db,name,peer_id)
        if origin=="prior" and db.execute("""SELECT id FROM relationship_batches WHERE agent_id=? AND world_id=? AND peer_key=?""",(*self.scope,name.casefold())).fetchone():
            raise ValueError("Frozen relationship prior must precede assessments and cannot change")
        batch=int(db.execute("""INSERT INTO relationship_batches(agent_id,world_id,peer_key,assessment_key,
            origin,model_id,prior_relation,at,canonical) VALUES(?,?,?,?,?,?,?,?,?)""",
            (*self.scope,name.casefold(),key,*values[:3],timestamp,canonical)).lastrowid)
        ids=[]
        for item in dimensions:
            dim,value,confidence,reason,evidence=(item[field] for field in ("dimension","value","confidence","reason","evidence"))
            mid=None
            if origin=="model":
                event_ids=tuple(eid for eid,_ in evidence)
                source_ids=tuple(m.id for eid in event_ids for m in self.memory.memories_for_event(eid)
                                 if m.kind in {"dialogue","observation"} and m.scope_world==self.world_id)
                assessment=f"{value}/100" if value is not None else "unknown"
                mid=self.store._add_memory(db,*self.scope,"reflection","inferred",
                    f"My private subjective {dim} toward {name}: {assessment}. {reason}",6,timestamp,
                    event_ids=event_ids,source_ids=tuple(dict.fromkeys(source_ids)))
            ids.append(int(db.execute("""INSERT INTO relationship_dimensions(batch_id,dimension,value,confidence,
                reason,evidence,memory_id) VALUES(?,?,?,?,?,?,?)""",(batch,dim,value,confidence,reason,
                  json.dumps(evidence,ensure_ascii=False),mid)).lastrowid))
        return tuple(record for record in self._history(db,name) if record.id in ids)

    def seed_prior(self, counterpart, prior_key, relation, dimensions=None, *, peer_id=None, occurred_at=None):
        name=self._counterpart(counterpart)
        relation=_label(relation,"configured relation",80)
        dimensions=dimensions or {}
        if not isinstance(dimensions,dict) or set(dimensions)-set(DIMENSIONS):
            raise ValueError("Invalid configured relationship dimensions")
        items=[dict(dimension=dim,value=_score(dimensions[dim]),confidence=None,reason="Frozen initial configuration",evidence=[])
               for dim in DIMENSIONS if dim in dimensions]
        with self.store._write() as db:
            return self._append(db,name=name,peer_id=_peer_id(peer_id),key=_label(prior_key,"prior key"),origin="prior",
                                model_id=None,relation=relation,dimensions=items,occurred_at=occurred_at)

    def apply_model_assessment(self, assessment_key, *, context: RelationshipContext, proposed, model_id, occurred_at=None, _db=None):
        if not isinstance(context,RelationshipContext) or (context.agent_id,context.world_id)!=self.scope:
            raise ValueError("Relationship context belongs to a different owner/world")
        name=self._counterpart(context.counterpart)
        if proposed is None:
            return ()
        if not isinstance(proposed,dict) or set(proposed)-{"counterpart","dimensions"} or not isinstance(proposed.get("dimensions"),list):
            raise ValueError("Invalid relationship assessment")
        if "counterpart" in proposed and not _matches(proposed["counterpart"],name):
            raise ValueError("Assessment must describe the offered counterpart")
        peer_id=context.peer_id
        offered=dict(context.offered_evidence)
        items={}
        for item in proposed["dimensions"]:
            if not isinstance(item,dict) or set(item)-{"dimension","value","confidence","reason","evidence"}:
                raise ValueError("Invalid dimensional assessment")
            dimension=item.get("dimension")
            if dimension not in DIMENSIONS or dimension in items or "value" not in item:
                raise ValueError("Unknown, missing or repeated dimension")
            value,confidence=_score(item["value"]),_score(item.get("confidence"))
            if value is None and confidence not in (None,0):
                raise ValueError("Unknown value cannot have positive confidence")
            reason=_label(item.get("reason"),"assessment reason",800)
            evidence=item.get("evidence")
            if not isinstance(evidence,list) or not evidence or len(evidence)>8:
                raise ValueError("Each assessment needs 1–8 exact offered citations")
            citations={}
            for citation in evidence:
                if not isinstance(citation,dict) or set(citation)!={"event_id","quote"}:
                    raise ValueError("Invalid relationship citation")
                eid=citation["event_id"]
                quote=_label(citation["quote"],"evidence quote",500)
                if type(eid) is not int or eid in citations or eid not in context.event_ids or eid not in offered or quote not in offered[eid] or quote not in context.text:
                    raise ValueError("Citation was not offered in the actual prompt")
                actual=self._evidence(eid,name,peer_id)
                if actual is None or quote not in actual[0]:
                    raise ValueError("Citation is not verified owner evidence for this counterpart")
                peer_id=peer_id or actual[1]
                citations[eid]=quote
            items[dimension]=dict(dimension=dimension,value=value,confidence=confidence,reason=reason,evidence=sorted(citations.items()))
        if not items:
            return ()
        parameters=dict(name=name,peer_id=peer_id,key=_label(assessment_key,"assessment key"),origin="model",
                        model_id=_label(model_id,"model identity"),relation=None,dimensions=[items[dim] for dim in DIMENSIONS if dim in items],
                        occurred_at=occurred_at,expected_revisions=dict(context.revision_ids) if context.revision_ids else None)
        if _db is not None:
            return self._append(_db,**parameters)
        with self.store._write() as db:
            return self._append(db,**parameters)

    def configured_priors(self,limit=3):
        """Frozen owner-only background, distinct from observed conduct or model revisions."""
        with self.store._lock:
            rows=self.store._db.execute("""SELECT p.peer_name,b.id,b.prior_relation,b.canonical FROM relationship_peers p
                JOIN relationship_batches b ON (p.agent_id,p.world_id,p.peer_key)=(b.agent_id,b.world_id,b.peer_key)
                WHERE p.agent_id=? AND p.world_id=? AND b.origin='prior' ORDER BY p.peer_name LIMIT ?""",(*self.scope,limit)).fetchall()
        return [{"peer":row[0],"prior_id":row[1],"relation":row[2],"configured_dimensions":{item["dimension"]:item["value"] for item in json.loads(row[3])}}
                for row in rows]

    def known_peers(self):
        """Names of this owner's previously appraised/configured counterparts."""
        with self.store._lock:
            return tuple(row[0] for row in self.store._db.execute("""SELECT p.peer_name
                FROM relationship_peers p JOIN relationship_batches b
                ON (p.agent_id,p.world_id,p.peer_key)=(b.agent_id,b.world_id,b.peer_key)
                WHERE p.agent_id=? AND p.world_id=? GROUP BY p.peer_name
                ORDER BY max(b.at) DESC,p.peer_name""",self.scope))

    def documentary_summary(self):
        """Privileged archival projection of only this bound owner's perspective."""
        with self.store._lock:
            result=[]
            for peer in self.known_peers():
                prior=self._prior(self.store._db,peer)
                current=self.profile(peer)
                result.append({"counterpart":peer,"configured_relation":prior["prior_relation"] if prior else None,
                    "history_count":len(self.history(peer)),
                    "dimensions":{dim:asdict(item) if item else None for dim,item in current.items()}})
            return {"owner":self.agent_id,"world":self.world_id,"perspectives":result}

    def export_markdown(self, root: str | Path):
        with self.store._projection_lock,self.store._lock:
            db=self.store._db
            peers=[row[0] for row in db.execute("SELECT peer_name FROM relationship_peers WHERE agent_id=? AND world_id=? ORDER BY peer_key",self.scope)]
            lines=["# Relationships","", "This owner's private, directional interpretations. Unknown dimensions and conflicting earlier assessments are retained. Other characters' values are unavailable.", ""]
            for peer in peers:
                summary,_,_=self.render_markdown_context(peer)
                lines.extend([summary,"","### Assessment history",""])
                for entry in self._history(db,peer):
                    lines.extend([f"- Assessment {entry.id} | {entry.dimension}: {entry.value if entry.value is not None else 'unknown'} | confidence {entry.confidence} | {entry.origin} | time {entry.at} | model {entry.model_id or 'none'} | Memory {entry.memory_id or 'none'}",
                                  _literal_markdown(entry.reason)])
                    for event_id,quote in entry.evidence:
                        lines.extend([f"  Event {event_id} (exact citation)",_literal_markdown(quote)])
                    lines.append("")
            path=_export_directory(root,*self.scope)/"relationships.md"
            _atomic_markdown(path,"\n".join(lines).encode("utf-8"))
            return path
