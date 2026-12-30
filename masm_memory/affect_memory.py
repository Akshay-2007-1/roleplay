"""Durable owner-private model-expressed affect and evidence-bound person review.

Affect is a subjective deliberation, never a verified world fact or automatic
policy. Context is bounded and only contains personally accessible evidence.
"""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import re
import time

from .relationship_memory import RelationshipLedger, RelationshipContext
from .society_memory import AgentMemory, _atomic_markdown, _export_directory, _literal_markdown

_SCHEMA="""
CREATE TABLE IF NOT EXISTS affect_tracks (
 id INTEGER PRIMARY KEY, agent TEXT NOT NULL, world TEXT NOT NULL, subject TEXT NOT NULL,
 subject_key TEXT NOT NULL, emotion TEXT NOT NULL, UNIQUE(agent,world,subject_key,emotion));
CREATE TABLE IF NOT EXISTS affect_revisions (
 id INTEGER PRIMARY KEY, track_id INTEGER NOT NULL REFERENCES affect_tracks(id),
 action TEXT NOT NULL CHECK(action IN ('establish','revise','hold','resolve')),
 status TEXT NOT NULL CHECK(status IN ('active','resolved')), intensity INTEGER, confidence INTEGER,
 reason TEXT NOT NULL, memory_id INTEGER NOT NULL REFERENCES memories(id), occurred_at REAL NOT NULL,
 source_ids TEXT NOT NULL, decision_key TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS affect_track_revision ON affect_revisions(track_id,id);
CREATE TABLE IF NOT EXISTS affect_decisions (
 agent TEXT NOT NULL, world TEXT NOT NULL, decision_key TEXT NOT NULL, model_id TEXT NOT NULL,
 decision_event INTEGER REFERENCES events(id), occurred_at REAL NOT NULL, canonical TEXT NOT NULL,
 affect_status TEXT NOT NULL, review_status TEXT NOT NULL, rejection TEXT, review_rejection TEXT,
 generated_memory_ids TEXT NOT NULL, PRIMARY KEY(agent,world,decision_key));
"""

AFFECT_PROMPT=""" Privately consider your own current affect and actual evidence. You may hold, express, revise or resolve a feeling or choose no change; no feeling or reaction is required. Affect never establishes another person's feelings or a world fact and does not prescribe your action. Recent expressions are your own earlier model-declared appraisals, with age and original evidence; you may reconsider them. If you want to retain a feeling as a revisable active state, optional affect_updates is an array of at most two objects: {"action":"establish","emotion":"concern","subject":"self or a supplied known person's exact name","intensity":null,"confidence":null,"reason":"brief actual interpretation","source_ids":[supplied memory ID]}. For an existing supplied affect_id use action revise, hold or resolve, affect_id, reason and source_ids; only revise may change intensity/confidence. Use any short meaningful emotion (e.g. fear, grief, anger, affection, resentment, relief). A hold leaves the current value intact; resolve records an explicit change in your own feeling. Cite only actual private_affect evidence, recent expression memory IDs or the prior affect memory ID for that track. Distinguish actual receipt, prior subjective opinion and unknown hearing; do not infer deliberate rejection from missing receipt. Omit affect_updates to make no declared change, or return null or [] explicitly to retain appraisals."""
REVIEW_PROMPT=""" If private_affect.relationship_review contains a supplied person's actual evidence and you independently wish to reconsider their relationship, optionally return relationship_review:{"counterpart":"exact offered name","dimensions":[{"dimension":"trust","value":60,"confidence":60,"reason":"your subjective interpretation","evidence":[{"event_id":offered ID,"quote":"exact offered evidence text"}]}]}. Familiarity, trust, affection, resentment, reliability are independently revisable or unknown. Hold with null or empty dimensions. Never infer another's feelings, agreement or current location. This review does not change anyone else's perspective or force any action."""


def _text(value,limit,name):
    if not isinstance(value,str) or not value.strip() or len(value.strip())>limit:
        raise ValueError(f"Invalid {name}")
    return value.strip()


def _score(value):
    if value is not None and (type(value) is not int or not 0<=value<=100):
        raise ValueError("Affect score must be 0–100 or null")
    return value


def _words(text):
    return set(re.findall(r"[a-z0-9_]{3,}",str(text).casefold()))


def _context_sources(context):
    return {entry["memory_id"] for group in ("evidence","tracks","recent_expressions") for entry in context.get(group,[])}


def _related(context,subject):
    return {entry["memory_id"] for group in ("evidence","recent_expressions") for entry in context.get(group,[]) if subject.casefold() in {p.casefold() for p in entry.get("people",[])}} | {
        entry["memory_id"] for entry in context.get("tracks",[]) if entry["subject"].casefold()==subject.casefold()}


def normalize_affect_response(raw,context):
    """Normalize optional decision fields only; a malformed appraisal cannot discard a daily choice."""
    if not isinstance(raw,dict) or not context:
        return {}
    result={}
    if "affect_updates" in raw:
        updates=raw["affect_updates"]
        result["affect_status"]="held" if updates is None or updates==[] else "candidate"
        try:
            normalized=[]
            if updates is not None and (not isinstance(updates,list) or len(updates)>2):
                raise ValueError("At most two affect updates are allowed")
            offered={entry["id"]:entry for entry in context.get("tracks",[])}
            subjects={name.casefold():name for name in context.get("people",[])}
            for entry in updates or []:
                if not isinstance(entry,dict) or set(entry)-{"action","affect_id","emotion","subject","intensity","confidence","reason","source_ids"}:
                    raise ValueError("Invalid affect update fields")
                action=entry.get("action")
                if action not in {"establish","revise","hold","resolve"}:
                    raise ValueError("Unknown affect operation")
                sources=entry.get("source_ids")
                if not isinstance(sources,list) or not sources or any(type(sid) is not int or sid not in _context_sources(context) for sid in sources):
                    raise ValueError("Affect evidence must cite actual offered private memory IDs")
                item={"action":action,"reason":_text(entry.get("reason"),300,"affect reason"),"source_ids":list(dict.fromkeys(sources))}
                if action=="establish":
                    if entry.get("affect_id") is not None:
                        raise ValueError("New affect must not reuse an existing ID")
                    subject=_text(entry.get("subject"),80,"affect subject")
                    subject="self" if subject.casefold()=="self" else subjects.get(subject.casefold())
                    if not subject:
                        raise ValueError("Affect subject was not offered")
                    emotion=_text(entry.get("emotion"),36,"emotion label").casefold()
                    if not re.fullmatch(r"[a-z][a-z _-]{0,35}",emotion):
                        raise ValueError("Emotion must be a short named feeling")
                    item.update(subject=subject,emotion=emotion,intensity=_score(entry.get("intensity")),confidence=_score(entry.get("confidence")))
                else:
                    identity=entry.get("affect_id")
                    prior=offered.get(identity) if type(identity) is int else None
                    if prior is None or entry.get("subject") is not None or entry.get("emotion") is not None:
                        raise ValueError("Existing affect requires its exact offered ID")
                    subject=prior["subject"]
                    item.update(affect_id=identity,expected_revision=prior["revision_id"])
                    if action=="revise":
                        if "intensity" in entry:item["intensity"]=_score(entry["intensity"])
                        if "confidence" in entry:item["confidence"]=_score(entry["confidence"])
                    elif "intensity" in entry or "confidence" in entry:
                        raise ValueError("Hold or resolution cannot silently change scores")
                if subject!="self" and not set(sources)&_related(context,subject):
                    raise ValueError("Person-specific affect needs offered evidence connected to that person")
                normalized.append(item)
            result["affect_updates"]=normalized
        except (ValueError,TypeError,KeyError) as error:
            result.update(affect_status="rejected",affect_rejection=str(error))
    if "relationship_review" in raw:
        review=raw["relationship_review"]
        offered=context.get("relationship_review")
        if review is None:
            result["relationship_review_status"]="held"
        elif (not isinstance(review,dict) or not offered or set(review)-{"counterpart","dimensions"} or
              not isinstance(review.get("counterpart"),str) or review["counterpart"].casefold()!=offered["counterpart"].casefold() or not isinstance(review.get("dimensions"),list)):
            result.update(relationship_review_status="rejected",relationship_review_rejection="No matching offered person review context")
        else:
            result["relationship_review_status"]="candidate" if review["dimensions"] else "held"
            result["relationship_review"]=review
    return result


def affect_declaration(result):
    fields={key:result[key] for key in ("affect_status","affect_updates","affect_rejection","relationship_review_status","relationship_review","relationship_review_rejection") if key in result}
    return "Private affect declaration: "+json.dumps(fields,sort_keys=True,ensure_ascii=False) if fields else ""


class AffectLedger:
    def __init__(self,memory:AgentMemory):
        self.memory=memory;self.store=memory._store;self.scope=(memory.agent_id,memory.world_id)
        self.relationships=RelationshipLedger(memory)
        with self.store._lock:self.store._db.executescript(_SCHEMA)

    def _current(self,db):
        return [dict(row) for row in db.execute("""SELECT t.id,t.subject,t.emotion,r.id revision_id,r.action,r.status,r.intensity,r.confidence,r.reason,r.memory_id,r.occurred_at
            FROM affect_tracks t JOIN affect_revisions r ON r.id=(SELECT MAX(id) FROM affect_revisions WHERE track_id=t.id)
            WHERE t.agent=? AND t.world=? ORDER BY r.id DESC""",self.scope)]

    def current(self):
        with self.store._lock:return self._current(self.store._db)

    @staticmethod
    def _expression(event):
        rationale=event["payload"].get("rationale") or ""
        if rationale.startswith("Personal appraisal: "):
            return rationale.removeprefix("Personal appraisal: ").splitlines()[0][:300]
        _,marker,rest=rationale.partition("\nPersonal appraisal: ")
        return rest.splitlines()[0][:300] if marker and rest else None

    def recent_expressions(self,limit=3):
        """Project actual free-text model appraisals without inventing emotion labels or scores."""
        with self.store._lock:
            rows=self.store._db.execute("""SELECT e.id FROM events e JOIN event_audience a ON a.event_id=e.id
                WHERE e.world_id=? AND e.actor=? AND a.agent_id=? AND e.kind='deliberation'
                AND instr(e.payload,'Personal appraisal: ')>0 ORDER BY e.id DESC LIMIT ?""",
                (self.scope[1],self.scope[0],self.scope[0],max(0,min(limit,12)))).fetchall()
        result=[]
        for row in rows:
            event=self.memory.event(row[0])
            text=self._expression(event) if event else None
            memories=self.memory.memories_for_event(row[0])
            if text and memories:
                result.append({"event_id":row[0],"memory_id":memories[0].id,"at":event["occurred_at"],
                               "appraisal":text,"source_ids":event["payload"].get("source_memory_ids",[])[:12]})
        return result

    def context(self,memory_ids,query="",*,people=(),allow_review=True,limit=4):
        """Snapshot bounded actual prompt evidence; the model can cite only these IDs."""
        known={name.casefold():name for name in self.relationships.known_peers()}
        candidates=[];events=[];direct_people=[]
        for mid in list(dict.fromkeys(memory_ids))[:24]:
            if type(mid) is not int:continue
            item=self.memory.get_memory(mid)
            if not item or item.scope_world not in {"",self.scope[1]}:continue
            candidates.append(item)
            for eid in item.event_ids:
                event=self.memory.event(eid)
                if not event:continue
                events.append(eid);data=event["payload"]
                delivery=data.get("delivery")
                if (event["kind"]=="dialogue" and isinstance(delivery,dict) and delivery.get("delivery")=="received" and
                    str(delivery.get("receiver","")).casefold()==self.scope[0].casefold()):
                    names=[event["actor"]]
                elif event["kind"]=="observation" and event["actor"]!=self.scope[0] and not (isinstance(delivery,str) and delivery in {"draft","submitted","pending"}):
                    names=[event["actor"]]
                elif event["kind"]=="observation" and event["actor"]==self.scope[0]:
                    interaction=data.get("interaction")
                    names=[interaction.get("counterpart")] if isinstance(interaction,dict) and interaction.get("observed") is True else []
                else:names=[]
                for name in names:
                    if (isinstance(name,str) and 1<=len(name.strip())<=80 and name==name.strip() and
                        not any(ch in name for ch in "\r\n\0") and name.casefold() not in {self.scope[0].casefold(),"self"}):
                        known.setdefault(name.casefold(),name);direct_people.append(name)
        # Include selected real contact names only when already known from scoped evidence.
        relevant=[known[name.casefold()] for name in people if isinstance(name,str) and name.casefold() in known]
        ranks=_words(query)
        all_tracks=self.current()
        ranked=sorted(all_tracks,key=lambda entry:(len(ranks&_words(entry["subject"]+" "+entry["emotion"]+" "+entry["reason"])),entry["revision_id"]),reverse=True)
        active=[entry for entry in ranked if entry["status"]=="active"]
        first=active[:min(2,limit)]
        tracks=first+[entry for entry in ranked if entry not in first][:max(0,limit-len(first))]
        for entry in tracks:
            entry["reason"]=entry["reason"][:160]
            if entry["subject"]!="self":known.setdefault(entry["subject"].casefold(),entry["subject"])
        evidence=[]
        for item in candidates[:5]:
            excerpt=item.text[:180]
            connected=[name for name in known.values() if re.search(r"(?<![A-Za-z0-9_])"+re.escape(name)+r"(?![A-Za-z0-9_])",excerpt,re.I)]
            evidence.append({"memory_id":item.id,"kind":item.kind,"epistemic":item.epistemic,"at":item.created_at,"excerpt":excerpt,
                             "truncated":len(item.text)>len(excerpt),"people":connected})
        selected=list(dict.fromkeys([*relevant,*direct_people,*(name for entry in tracks for name in [entry["subject"]] if name!="self"),*known.values()]))[:10]
        expressions=self.recent_expressions()
        for expression in expressions:
            expression["people"]=[name for name in known.values() if re.search(r"(?<![A-Za-z0-9_])"+re.escape(name)+r"(?![A-Za-z0-9_])",expression["appraisal"],re.I)]
        context={"agent_id":self.scope[0],"world_id":self.scope[1],"tracks":tracks,"evidence":evidence,"people":selected,
                 "recent_expressions":expressions,
                 "omitted_active_tracks":len(active)-sum(entry["status"]=="active" for entry in tracks)}
        if allow_review:
            for peer in selected[:3]:
                try:review=self.relationships.assessment_context(peer,event_ids=tuple(dict.fromkeys(events)),max_chars=1300)
                except ValueError:continue
                if review.event_ids:
                    context["relationship_review"]=asdict(review)
                    break
        sources=tuple(dict.fromkeys([*(entry["memory_id"] for entry in evidence),*(entry["memory_id"] for entry in tracks),
                                    *(entry["memory_id"] for entry in context["recent_expressions"]),
                                    *context.get("relationship_review",{}).get("memory_ids",())]))
        return context,sources


    def _validate_context(self,db,context):
        for entry in context.get("recent_expressions",[]):
            event=self.memory.event(entry["event_id"])
            if (not event or event["kind"]!="deliberation" or event["actor"]!=self.scope[0] or
                self._expression(event)!=entry.get("appraisal") or not any(item.id==entry["memory_id"] for item in self.memory.memories_for_event(event["id"])) or
                any(not re.search(r"(?<![A-Za-z0-9_])"+re.escape(peer)+r"(?![A-Za-z0-9_])",entry["appraisal"],re.I) for peer in entry.get("people",[]))):
                raise ValueError("Recent expressed appraisal does not match private owner history")
        for entry in context.get("evidence",[]):
            actual=self.memory.get_memory(entry["memory_id"])
            excerpt=entry["excerpt"]
            if (not actual or not isinstance(excerpt,str) or not excerpt or not actual.text.startswith(excerpt) or
                actual.kind!=entry["kind"] or actual.epistemic!=entry["epistemic"] or actual.created_at!=entry["at"] or
                any(not re.search(r"(?<![A-Za-z0-9_])"+re.escape(peer)+r"(?![A-Za-z0-9_])",excerpt,re.I) for peer in entry.get("people",[]))):
                raise ValueError("Affect context excerpt does not match owner evidence")
        for track in context.get("tracks",[]):
            prior=db.execute("""SELECT t.subject,t.emotion,r.memory_id FROM affect_tracks t JOIN affect_revisions r ON r.track_id=t.id
                WHERE t.id=? AND r.id=? AND t.agent=? AND t.world=?""",(track["id"],track["revision_id"],*self.scope)).fetchone()
            if not prior or tuple(prior)!=(track["subject"],track["emotion"],track["memory_id"]):
                raise ValueError("Affect context revision is not authentic owner history")

    def apply(self,context,result,decision_key,*,model_id,occurred_at=None,decision_event=None):
        """Apply independently validated optional model output in one durable transaction."""
        with self.store._write() as db:
            return self.apply_in_transaction(db,context,result,decision_key,model_id=model_id,
                                             occurred_at=occurred_at,decision_event=decision_event)

    def apply_in_transaction(self,db,context,result,decision_key,*,model_id,occurred_at=None,decision_event=None):
        if result.get("source")!="model" or result.get("provider_called") is False or not affect_declaration(result):
            return ()
        if not context or (context.get("agent_id"),context.get("world_id"))!=self.scope:
            raise ValueError("Affect context belongs to another owner/world")
        stamp=time.time() if occurred_at is None else occurred_at
        model_id=_text(model_id or "unspecified-model",180,"model identity")
        if decision_event is None:
            raise ValueError("Affect declaration requires an explicitly persisted private model decision")
        event=self.memory.event(decision_event)
        if (not event or event["actor"]!=self.scope[0] or event["kind"]!="deliberation" or
            affect_declaration(result) not in (event["payload"].get("rationale") or "")):
            raise ValueError("Affect declaration requires the actual private model decision")
        decision_sources=tuple(item.id for item in self.memory.memories_for_event(decision_event))
        decision_evidence=set(event["payload"].get("source_memory_ids",[]))
        canonical=affect_declaration(result)
        old=db.execute("SELECT canonical,generated_memory_ids FROM affect_decisions WHERE agent=? AND world=? AND decision_key=?",(*self.scope,decision_key)).fetchone()
        if old:
            if old[0]!=canonical:raise ValueError("Replayed affect decision changed its declaration")
            return tuple(json.loads(old[1]))
        affect_status=result.get("affect_status","omitted");review_status=result.get("relationship_review_status","omitted")
        rejection=result.get("affect_rejection");review_rejection=result.get("relationship_review_rejection")
        generated=[]
        db.execute("SAVEPOINT affect_updates")
        try:
            self._validate_context(db,context)
            current={row["id"]:row for row in self._current(db)}
            updates=(result.get("affect_updates") or []) if affect_status=="candidate" else []
            for index,item in enumerate(updates):
                action=item["action"];source_ids=item["source_ids"]
                if not source_ids or any(type(mid) is not int or mid not in _context_sources(context) or not self.memory.get_memory(mid) or decision_evidence is not None and mid not in decision_evidence for mid in source_ids):
                    raise ValueError("Affect source is outside authentic offered owner evidence")
                if action=="establish":
                    subject=_text(item["subject"],80,"affect subject");emotion=_text(item["emotion"],36,"emotion label").casefold()
                    if not re.fullmatch(r"[a-z][a-z _-]{0,35}",emotion):raise ValueError("Invalid emotion label")
                    if subject!="self" and subject.casefold() not in {name.casefold() for name in context.get("people",[])}:
                        raise ValueError("Affect subject was not offered")
                    if any(row["subject"].casefold()==subject.casefold() and row["emotion"]==emotion for row in current.values()):
                        raise ValueError("Existing affect requires an explicit revision of its ID")
                    identity=db.execute("INSERT INTO affect_tracks(agent,world,subject,subject_key,emotion) VALUES(?,?,?,?,?)",
                                        (*self.scope,subject,subject.casefold(),emotion)).lastrowid
                    row={"subject":subject,"emotion":emotion,"status":"active","intensity":_score(item.get("intensity")),"confidence":_score(item.get("confidence"))}
                else:
                    identity=item["affect_id"];row=current.get(identity)
                    if not row or row["revision_id"]!=item["expected_revision"]:
                        raise ValueError("Affect revision is stale or outside this owner/world")
                    row=dict(row);subject=row["subject"]
                    if action=="revise":
                        row["status"]="active"
                        if "intensity" in item:row["intensity"]=_score(item["intensity"])
                        if "confidence" in item:row["confidence"]=_score(item["confidence"])
                    elif action=="resolve" and row["status"]=="active":
                        row["status"]="resolved";row["intensity"]=None;row["confidence"]=None
                    elif action!="hold":raise ValueError("Invalid affect transition")
                if subject!="self" and not set(source_ids)&_related(context,subject):
                    raise ValueError("Person-specific affect lacks connected offered evidence")
                reason=_text(item["reason"],300,"affect reason")
                links=tuple(dict.fromkeys([*source_ids,*decision_sources,*([row["memory_id"]] if "memory_id" in row else [])]))
                key=(decision_key if decision_key.startswith("autobiographical:") else "affect:"+decision_key)+f":affect:{index}"
                decision=f"{action} private {row['emotion']} about {subject}"
                payload={"decision":decision,"intention":None,"rationale":reason,"source_memory_ids":list(links),"affect_track_id":identity,
                         "affect_status":row["status"],"intensity":row["intensity"],"confidence":row["confidence"],"source_decision_event":decision_event}
                eid,_=self.store._ingest(db,self.scope[1],key,"deliberation",f"Decision: {decision}\nSubjective appraisal: {reason}",
                    [self.scope[0]],self.scope[0],stamp,None,6,payload)
                mid=db.execute("SELECT memory_id FROM memory_events WHERE event_id=?",(eid,)).fetchone()[0]
                db.executemany("INSERT OR IGNORE INTO memory_sources VALUES(?,?)",[(mid,sid) for sid in links])
                rid=db.execute("""INSERT INTO affect_revisions(track_id,action,status,intensity,confidence,reason,memory_id,occurred_at,source_ids,decision_key)
                  VALUES(?,?,?,?,?,?,?,?,?,?)""",(identity,action,row["status"],row["intensity"],row["confidence"],reason,mid,stamp,json.dumps(list(source_ids)),decision_key)).lastrowid
                current[identity]={**row,"id":identity,"revision_id":rid,"memory_id":mid};generated.append(mid)
            if affect_status=="candidate":affect_status="recorded"
        except (ValueError,TypeError,KeyError) as error:
            db.execute("ROLLBACK TO affect_updates");generated.clear();affect_status="rejected";rejection=str(error)
        finally:db.execute("RELEASE affect_updates")
        db.execute("SAVEPOINT affect_review")
        try:
            if review_status=="candidate":
                raw=context["relationship_review"]
                if decision_evidence is not None and not set(raw["memory_ids"])<=decision_evidence:
                    raise ValueError("Relationship review evidence was not attributed to this decision")
                review=RelationshipContext(raw["agent_id"],raw["world_id"],raw["counterpart"],raw["peer_id"],raw["text"],tuple(raw["event_ids"]),
                                            tuple(raw["memory_ids"]),tuple(tuple(item) for item in raw["offered_evidence"]),tuple(tuple(item) for item in raw["revision_ids"]))
                records=self.relationships.apply_model_assessment(f"affect-review:{decision_key}",context=review,proposed=result["relationship_review"],
                                                                   model_id=model_id,occurred_at=stamp,_db=db)
                for record in records:
                    if record.memory_id:
                        db.executemany("INSERT OR IGNORE INTO memory_sources VALUES(?,?)",[(record.memory_id,sid) for sid in decision_sources])
                        generated.append(record.memory_id)
                review_status="recorded" if records else "held"
        except (ValueError,TypeError,KeyError) as error:
            db.execute("ROLLBACK TO affect_review");review_status="rejected";review_rejection=str(error)
        finally:db.execute("RELEASE affect_review")
        db.execute("INSERT INTO affect_decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(*self.scope,decision_key,model_id,decision_event,stamp,canonical,
                     affect_status,review_status,rejection,review_rejection,json.dumps(generated)))
        return tuple(generated)

    def export_markdown(self,root:Path):
        with self.store._lock:
            db=self.store._db
            rows=db.execute("""SELECT t.subject,t.emotion,r.* FROM affect_tracks t JOIN affect_revisions r ON r.track_id=t.id
                WHERE t.agent=? AND t.world=? ORDER BY r.id""",self.scope).fetchall()
            audits=db.execute("SELECT * FROM affect_decisions WHERE agent=? AND world=? ORDER BY occurred_at,decision_key",self.scope).fetchall()
        lines=["# Private affect and person review","","These are model-expressed subjective appraisals, not observed feelings of other people or world facts. No automatic changes follow elapsed time.",""]
        expressions=self.recent_expressions(limit=12)
        if expressions:
            lines.extend(["## Recent free-text expressions","","Earlier expressions remain in the complete private deliberation history. These are excerpts from the owner's actual model-authored appraisals, independent of optional active affect tracks.",""])
            for expression in expressions:
                lines.extend([f"- Event {expression['event_id']}, memory {expression['memory_id']}, time {expression['at']}: {_literal_markdown(expression['appraisal'])}"])
            lines.append("")
        for row in rows:
            lines.extend([f"## Affect {row['track_id']} · revision {row['id']} · {row['action']} · {row['status']}",
                          f"Subject {row['subject']}; emotion {row['emotion']}; intensity {row['intensity']}; confidence {row['confidence']}; time {row['occurred_at']}; personal memory {row['memory_id']}; exact source IDs {row['source_ids']}.",
                          _literal_markdown(row["reason"]),""])
        for row in audits:
            lines.extend([f"## Private decision `{row['decision_key']}`",f"Model {row['model_id']}; decision event {row['decision_event']}; affect {row['affect_status']}; person review {row['review_status']}; generated memories {row['generated_memory_ids']}.",
                          _literal_markdown(row["canonical"]),""])
            for key in ("rejection","review_rejection"):
                if row[key]:lines.extend([_literal_markdown(row[key]),""])
        path=_export_directory(root,*self.scope)/"affect.md"
        with self.store._projection_lock:_atomic_markdown(path,"\n".join(lines).encode("utf-8"))
        return path
