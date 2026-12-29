"""Owner/world-scoped, evidence-linked commitments and requests for MASM.

An adapter proposes an extractive interpretation of genuinely delivered speech.
The ledger never infers reciprocal obligations, decides to act, or treats a
promise or a draft as proof of an action. It uses the same SQLite transaction
and scope as the bound AgentMemory without changing its core schema/API.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Callable

if __package__:
    from .society_memory import (AgentMemory, _atomic_markdown, _export_directory,
                                 _lexical_cosine, _literal_markdown, _words)
else:
    from society_memory import (AgentMemory, _atomic_markdown, _export_directory,
                                _lexical_cosine, _literal_markdown, _words)


_UNDERTAKING = re.compile(r"\b(?:i(?:'ll| will| promise| commit| agree)|we(?:'ll| will| promise| commit| agree)|will do|count on me)\b",re.I)
_REQUEST = re.compile(r"\b(?:please|could you|would you|can you|will you|if you|let me know|tell me|call out|keep me posted|i ask you)\b",re.I)
_UNCERTAIN = re.compile(r"\b(?:maybe|perhaps|might|not sure|probably|i guess)\b",re.I)
_WITHDRAW = re.compile(r"\b(?:withdraw|cancel|abandon|won't|will not|no longer|can't|cannot|release you|changed my mind|change of plans)\b",re.I)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS masm_commitments (
    id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    declaration_key TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(relation IN ('undertaking','request')),
    declarer TEXT NOT NULL,
    counterpart TEXT NOT NULL,
    action_type TEXT NOT NULL CHECK(action_type IN ('communication','physical','unspecified')),
    condition_text TEXT,
    action_text TEXT NOT NULL,
    declaration_quote TEXT NOT NULL,
    declaration_event INTEGER NOT NULL REFERENCES events(id),
    action_event INTEGER NOT NULL REFERENCES events(id),
    condition_event INTEGER REFERENCES events(id),
    declared_at REAL NOT NULL,
    UNIQUE(agent_id,world_id,declaration_key),
    UNIQUE(agent_id,world_id,relation,counterpart,declaration_event,action_text,action_event)
);
CREATE INDEX IF NOT EXISTS masm_commitment_scope ON masm_commitments(agent_id,world_id,id);
CREATE TABLE IF NOT EXISTS masm_commitment_resolutions (
    commitment_id INTEGER PRIMARY KEY REFERENCES masm_commitments(id),
    resolution_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('fulfilled','abandoned')),
    mode TEXT NOT NULL CHECK(mode IN ('observed_action','delivered_action','declared_change')),
    evidence_event INTEGER NOT NULL REFERENCES events(id),
    evidence_quote TEXT NOT NULL,
    resolved_at REAL NOT NULL
);
"""


def _required(value: str, label: str) -> str:
    if not isinstance(value,str) or not value.strip():
        raise ValueError(f"{label} must contain text")
    return value


@dataclass(frozen=True)
class Commitment:
    id: int
    declaration_key: str
    relation: str
    declarer: str
    counterpart: str
    responsible_party: str
    beneficiary: str
    action_type: str
    condition_text: str | None
    action_text: str
    declaration_quote: str
    declaration_event: int
    action_event: int
    condition_event: int | None
    declared_at: float
    status: str
    resolution_mode: str | None
    resolution_event: int | None
    resolution_quote: str | None
    resolved_at: float | None
    source_memory_ids: tuple[int,...]

    @property
    def source_event_ids(self) -> tuple[int,...]:
        return tuple(sorted({eid for eid in (self.declaration_event,self.action_event,self.condition_event,self.resolution_event) if eid is not None}))


@dataclass(frozen=True)
class CommitmentHit:
    commitment: Commitment
    relevance: float


class CommitmentLedger:
    """A generic MASM extension bound to one AgentMemory, never an observer view.

    ``undertaking`` is a reported promise by its speaker. ``request`` is a
    request for an action, not evidence that its addressee agreed. Pending
    records can be surfaced for deliberation, including promises of another
    party; they neither prove the condition nor authorize an action.
    """
    def __init__(self, memory: AgentMemory):
        self.memory = memory
        self.store = memory._store
        self.agent_id,self.world_id = memory.agent_id,memory.world_id
        with self.store._lock:
            self.store._db.executescript(_SCHEMA)

    def _event(self, event_id: int) -> dict:
        if type(event_id) is not int or event_id <= 0:
            raise ValueError("Evidence requires positive event IDs")
        event = self.memory.event(event_id)
        if event is None:
            raise ValueError("Evidence must be visible to this agent in its current world")
        return event

    def _utterance(self, event_id: int, counterpart: str) -> tuple[dict,str]:
        event = self._event(event_id)
        if event["kind"] != "dialogue" or event["actor"] not in {self.agent_id,counterpart}:
            raise ValueError("A declaration requires scoped, delivered dialogue from either party")
        payload = event["payload"]
        delivery = payload.get("delivery",{})
        if delivery.get("delivery") in {"submitted","not_submitted","unknown","pending"}:
            raise ValueError("Chat submission cannot create a delivered declaration")
        # Personal stores restrict audience to their owner; an own outgoing
        # declaration needs a trusted receipt naming its actual recipient.
        if event["actor"]==self.agent_id and counterpart not in (delivery.get("receiver"),delivery.get("recipient")):
            raise ValueError("Own outgoing declaration requires verified counterpart receipt metadata")
        return event,_required(payload.get("utterance"),"delivered utterance")

    @staticmethod
    def _quote(fragment: str, utterance: str, label: str) -> str:
        fragment = _required(fragment,label)
        if fragment not in utterance:
            raise ValueError(f"{label} must quote the exact source evidence")
        return fragment

    def declare(self, declaration_key: str, *, counterpart: str, relation: str,
                declaration_event_id: int, declaration_quote: str, action_text: str,
                condition_text: str | None = None, action_event_id: int | None = None,
                condition_event_id: int | None = None, action_type: str = "unspecified") -> Commitment:
        """Save an extractive interpretation of one clear declaration.

        Action and optional condition quote exact text in a delivered dialogue
        source. A brief acceptance can cite an earlier explicit request. This
        extension's English markers conservatively reject uncertain language and
        greetings; adapters should leave ambiguous semantics unclassified.
        """
        declaration_key = _required(declaration_key,"declaration_key")
        counterpart = _required(counterpart,"counterpart")
        if counterpart==self.agent_id or relation not in {"undertaking","request"}:
            raise ValueError("A declaration needs a distinct counterpart and recognized relation")
        if action_type not in {"communication","physical","unspecified"}:
            raise ValueError("Unknown declared action type")
        event,utterance = self._utterance(declaration_event_id,counterpart)
        quote = self._quote(declaration_quote,utterance,"declaration quote")
        marker = _UNDERTAKING if relation=="undertaking" else _REQUEST
        if not marker.search(quote) or _UNCERTAIN.search(quote):
            raise ValueError("Dialogue does not contain clear declaration language")
        action_event_id = declaration_event_id if action_event_id is None else action_event_id
        if condition_text is None and condition_event_id is not None:
            raise ValueError("A condition source requires condition text")
        if condition_text is not None and condition_event_id is None:
            condition_event_id = declaration_event_id
        action_event,action_utterance = self._utterance(action_event_id,counterpart)
        action_text = self._quote(action_text,action_utterance,"action text")
        if action_event_id==declaration_event_id:
            if action_text not in quote:
                raise ValueError("Action must be in the declaration quote or an explicit earlier request")
        elif (action_event["occurred_at"] > event["occurred_at"] or action_event["actor"]==event["actor"]
              or relation!="undertaking" or not _REQUEST.search(action_utterance)):
            raise ValueError("Separate action evidence must be an earlier request from the counterpart")
        if condition_text is not None:
            condition_event,condition_utterance = self._utterance(condition_event_id,counterpart)
            condition_text = self._quote(condition_text,condition_utterance,"condition text")
            if condition_event_id not in {declaration_event_id,action_event_id} or condition_event["occurred_at"]>event["occurred_at"]:
                raise ValueError("Condition must be in the declaration or its earlier action evidence")
            if condition_event_id==declaration_event_id and condition_text not in quote:
                raise ValueError("Condition must be included in the declaration quote")
        fields = (relation,event["actor"],counterpart,action_type,condition_text,action_text,quote,
                  declaration_event_id,action_event_id,condition_event_id,event["occurred_at"])
        with self.store._write() as db:
            old = db.execute("SELECT * FROM masm_commitments WHERE agent_id=? AND world_id=? AND declaration_key=?",
                             (self.agent_id,self.world_id,declaration_key)).fetchone()
            if old is None:
                old = db.execute("""SELECT * FROM masm_commitments WHERE agent_id=? AND world_id=? AND relation=?
                    AND counterpart=? AND declaration_event=? AND action_text=? AND action_event=?""",
                                 (self.agent_id,self.world_id,relation,counterpart,declaration_event_id,action_text,action_event_id)).fetchone()
            if old:
                names = ("relation","declarer","counterpart","action_type","condition_text","action_text","declaration_quote","declaration_event","action_event","condition_event","declared_at")
                if tuple(old[name] for name in names)!=fields:
                    raise ValueError("Declaration already exists with different evidence or interpretation")
                commitment_id=old["id"]
            else:
                commitment_id=db.execute("""INSERT INTO masm_commitments(agent_id,world_id,declaration_key,relation,declarer,counterpart,action_type,
                    condition_text,action_text,declaration_quote,declaration_event,action_event,condition_event,declared_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(self.agent_id,self.world_id,declaration_key,*fields)).lastrowid
            return self._get_locked(db,commitment_id)

    def _hydrate(self, row) -> Commitment:
        other = self.agent_id if row["declarer"]==row["counterpart"] else row["counterpart"]
        responsible,beneficiary = ((row["declarer"],other) if row["relation"]=="undertaking" else (other,row["declarer"]))
        evidence = {eid for eid in (row["declaration_event"],row["action_event"],row["condition_event"],row["evidence_event"]) if eid is not None}
        source_ids = tuple(sorted({m.id for eid in evidence for m in self.memory.memories_for_event(eid)}))
        return Commitment(row["id"],row["declaration_key"],row["relation"],row["declarer"],row["counterpart"],responsible,beneficiary,row["action_type"],
                          row["condition_text"],row["action_text"],row["declaration_quote"],row["declaration_event"],row["action_event"],
                          row["condition_event"],row["declared_at"],row["status"] or "pending",row["mode"],row["evidence_event"],row["evidence_quote"],
                          row["resolved_at"],source_ids)

    _SELECT = """SELECT c.*,r.status,r.mode,r.evidence_event,r.evidence_quote,r.resolved_at FROM masm_commitments c
        LEFT JOIN masm_commitment_resolutions r ON r.commitment_id=c.id WHERE c.agent_id=? AND c.world_id=?"""

    def _get_locked(self, db, commitment_id: int) -> Commitment | None:
        row=db.execute(self._SELECT+" AND c.id=?",(self.agent_id,self.world_id,commitment_id)).fetchone()
        return self._hydrate(row) if row else None

    def get(self, commitment_id: int) -> Commitment | None:
        with self.store._lock:
            return self._get_locked(self.store._db,commitment_id)

    def list(self, *, pending_only: bool = False) -> list[Commitment]:
        with self.store._lock:
            rows = self.store._db.execute(self._SELECT+(" AND r.commitment_id IS NULL" if pending_only else "")+" ORDER BY c.id",
                                         (self.agent_id,self.world_id)).fetchall()
            return [self._hydrate(row) for row in rows]

    def resolve(self, commitment_id: int, resolution_key: str, *, status: str, mode: str,
                evidence_event_id: int, evidence_quote: str) -> Commitment:
        """Close a pending item only with a subsequent scoped evidence event.

        The adapter attests that an observed action or delivered utterance
        actually implements the action, not just that the actor describes doing
        it. Only a declared change can abandon. A request is fulfilled if the
        requested act occurred, regardless of whether a promise was made.
        """
        resolution_key = _required(resolution_key,"resolution_key")
        item = self.get(commitment_id)
        if item is None:
            raise ValueError("Commitment is outside the bound agent and world")
        event = self._event(evidence_event_id)
        if event["occurred_at"] <= item.declared_at or evidence_event_id in item.source_event_ids and item.resolution_event!=evidence_event_id:
            raise ValueError("Resolution requires subsequent new evidence")
        if status=="fulfilled" and mode=="observed_action":
            if (event["kind"] not in {"observation","skill_outcome"} or event["actor"]!=item.responsible_party
                or (event["kind"]=="skill_outcome" and event["payload"].get("outcome")!="verified")
                or event["payload"].get("delivery") in {"submitted","pending","unknown","not_submitted"}):
                raise ValueError("Fulfillment requires an observed action by the responsible party")
            source_text=event["text"]
        elif status=="fulfilled" and mode=="delivered_action":
            if item.action_type!="communication":
                raise ValueError("Speech can only fulfill a commitment whose action is communication")
            event,source_text=self._utterance(evidence_event_id,item.counterpart)
            if event["actor"]!=item.responsible_party:
                raise ValueError("Delivered action must be spoken by its responsible party")
        elif status=="abandoned" and mode=="declared_change":
            authorized = {item.responsible_party,item.beneficiary} if item.relation=="request" else {item.responsible_party}
            if event["actor"] not in authorized:
                raise ValueError("Only the responsible party or request's parties can declare the change")
            if event["kind"]=="dialogue":
                event,source_text=self._utterance(evidence_event_id,item.counterpart)
            elif event["kind"]=="deliberation" and event["actor"]==self.agent_id:
                source_text=event["payload"].get("decision","")
            else:
                raise ValueError("Abandonment needs explicit delivered speech or a private own declared decision")
            if not _WITHDRAW.search(evidence_quote):
                raise ValueError("Abandonment must include an explicit change or withdrawal")
        else:
            raise ValueError("Resolution status and evidence mode do not agree")
        evidence_quote=self._quote(evidence_quote,source_text,"resolution quote")
        fields=(resolution_key,status,mode,evidence_event_id,evidence_quote,event["occurred_at"])
        with self.store._write() as db:
            existing=db.execute("SELECT * FROM masm_commitment_resolutions WHERE commitment_id=?",(commitment_id,)).fetchone()
            if existing:
                columns=("resolution_key","status","mode","evidence_event","evidence_quote","resolved_at")
                if tuple(existing[name] for name in columns)!=fields:
                    raise ValueError("A completed commitment cannot be revised or replayed differently")
            else:
                db.execute("INSERT INTO masm_commitment_resolutions VALUES(?,?,?,?,?,?,?)",(commitment_id,*fields))
            return self._get_locked(db,commitment_id)

    def relevant_pending(self, query: str = "", *, event_id: int | None = None, counterpart: str | None = None,
                         limit: int = 8, semantic_relevance: Callable[[str,str],float] | None = None) -> list[CommitmentHit]:
        """Rank pending records by current text/evidence. No status or action changes.

        Optional caller-provided cosine-like similarity contributes a normalized
        [0,1] score; the default is local lexical relevance without an API call.
        """
        if type(limit) is not int or not 1<=limit<=100:
            raise ValueError("Invalid pending retrieval limit")
        if event_id is not None:
            event=self._event(event_id)
            query=f"{query}\n{event['text']}"
        query=_required(query,"current event/query")
        terms=_words(query)
        hits=[]
        for item in self.list(pending_only=True):
            if counterpart is not None and item.counterpart!=counterpart:
                continue
            fields=(item.condition_text or "",item.action_text,item.declaration_quote,item.counterpart)
            relevance=max(_lexical_cosine(terms,text) for text in fields)
            if semantic_relevance is not None:
                score=semantic_relevance(query,"\n".join(fields))
                if not isinstance(score,(float,int)) or not math.isfinite(score) or not 0<=score<=1:
                    raise ValueError("Semantic relevance must be finite and in [0,1]")
                relevance=max(relevance,score)
            if relevance>0:
                hits.append(CommitmentHit(item,relevance))
        return sorted(hits,key=lambda hit:(-hit.relevance,-hit.commitment.declared_at,hit.commitment.id))[:limit]

    @staticmethod
    def _section(item: Commitment) -> str:
        label="Reported undertaking" if item.relation=="undertaking" else "Request (agreement unestablished)"
        lines=[f"### Commitment {item.id}",f"- Status `{item.status}` · {label} · declared {item.declared_at:.6f}",
               "- Responsible/requested party",_literal_markdown(item.responsible_party).rstrip(),
               "- Beneficiary/requester",_literal_markdown(item.beneficiary).rstrip(),
               "- Condition",_literal_markdown(item.condition_text or "Unconditional / no explicit condition").rstrip(),
               f"- Action (`{item.action_type}`)",_literal_markdown(item.action_text).rstrip(),"- Exact declaration",_literal_markdown(item.declaration_quote).rstrip(),
               "- Source events "+", ".join(f"{eid}" for eid in item.source_event_ids),
               "- Source memories "+", ".join(str(mid) for mid in item.source_memory_ids)]
        if item.resolution_mode:
            lines.extend([f"- Resolution `{item.resolution_mode}` · event {item.resolution_event} · {item.resolved_at:.6f}",
                          _literal_markdown(item.resolution_quote).rstrip()])
        return "\n".join(lines)+"\n\n"

    def render_markdown_context(self, query: str = "", *, event_id: int | None = None, counterpart: str | None = None,
                                limit: int = 8, max_chars: int = 2400, semantic_relevance=None) -> tuple[str,tuple[int,...],tuple[int,...]]:
        """Bounded prompt projection with authentic commitment and memory IDs."""
        if type(max_chars) is not int or max_chars<1:
            raise ValueError("Invalid context budget")
        intro="## Relevant pending declarations\n\nReported promises and requests are evidence for deliberation. Decide whether they are relevant and whether to act.\n\n"
        sections=[]; ids=[]; memory_ids=set(); used=len(intro)
        for hit in self.relevant_pending(query,event_id=event_id,counterpart=counterpart,limit=limit,semantic_relevance=semantic_relevance):
            section=self._section(hit.commitment)
            if used+len(section)>max_chars:
                continue
            sections.append(section); used+=len(section)
            ids.append(hit.commitment.id); memory_ids.update(hit.commitment.source_memory_ids)
        return (intro+"".join(sections) if sections else "",tuple(ids),tuple(sorted(memory_ids)))

    def export_markdown(self, root: str | Path) -> Path:
        """Complete deterministic, atomic commitment projection in the MASM directory."""
        with self.store._projection_lock:
            path=_export_directory(root,self.agent_id,self.world_id)/"commitments.md"
            records=self.list()
            header=("# Commitments and requests\n\nScoped declarations and subsequent evidence. "
                    "A reported undertaking is not verified fulfillment. A request does not establish reciprocal consent.\n\n")
            _atomic_markdown(path,(header+"".join(self._section(item) for item in records)).encode("utf-8"))
            return path
