"""Live, isolated qualification of MASM's physical, phone and autonomous worlds.

Run from the repository root, with SOCLAAS_API_KEY already configured:

    python -m roleplay_studio.social_qualification --scenario room --seed 73
    python -m roleplay_studio.social_qualification --scenario phone --seed 73
    python -m roleplay_studio.social_qualification --scenario mixed --seed 73
    python -m roleplay_studio.social_qualification --scenario persona --seed 73

Each invocation creates a new disposable world under runtime/social-qualification.
The player is a scripted test driver, NPCs use the real selected SoCLaas model.
This qualification does not run the proposed 500-turn organic story.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import statistics
import sqlite3
import time
import uuid
from collections import Counter
from pathlib import Path

from . import PLAYER_ID
from .benchmark import evaluate, matches
from .provider import DEFAULT_MODEL, Soclaas, parse_reply
from .roster import ROSTER
from .session import Session, make_scene


SCENARIOS = ("room", "phone", "mixed", "persona")
TARGETS = {"room": 64, "phone": 72, "mixed": 100, "persona": 8}
CAST = ("horikita", "hirata", "karuizawa", "kushida", "shiina", "sakayanagi",
        "ryuen", "hashimoto", "katsuragi", "ibuki", "ichinose", "kanzaki")
START_LOCATIONS = {
    "horikita": "Classroom 1-D", "hirata": "Classroom 1-D", "karuizawa": "Classroom 1-D",
    "kushida": "Cafeteria", "shiina": "Library", "sakayanagi": "Classroom 1-A",
    "ryuen": "Classroom 1-C", "hashimoto": "Classroom 1-A", "katsuragi": "Classroom 1-A",
    "ibuki": "Classroom 1-C", "ichinose": "Classroom 1-B", "kanzaki": "Classroom 1-B",
}
FACT_NAMES = {
    "room": ("original_key", "new_key", "early_meeting", "umbrella", "library_note", "after_departure", "stale_attempt"),
    "phone": ("room_note", "dm_arisu", "dm_kei", "group_a_old", "group_b", "group_a_new", "late_dm", "invalid_group"),
    "mixed": ("signal", "relay", "never_relay", "group_plan", "public_update", "new_private"),
    "persona": (),
}


def fixture_codes(seed):
    """Unpredictable canaries for the model, reproducible from the recorded seed."""
    values = {}
    for scenario, names in FACT_NAMES.items():
        rng = random.Random(f"MASM social qualification:{seed}:{scenario}")
        for name in names:
            word = "".join(rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") for _ in range(6))
            values[f"{scenario}:{name}"] = f"{word}-{rng.randrange(1000, 9999)}"
    return values


def append_json(path, obj):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(obj, ensure_ascii=False) + "\n")
        stream.flush()


def write_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def token_hits(values, text):
    """Exact case-insensitive distinctive identifiers, allowing punctuation variants."""
    return sorted(value for value in values if matches(value, text))


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered)-1, int(fraction * (len(ordered)-1)))], 3)


class CapturingProvider(Soclaas):
    """Captures exact sent prompt and returned content, without credentials or headers.

    At each NPC model call, expected knowledge is calculated from the actual
    immutable delivery journal *before inference*. A subsequent legitimate relay
    changes the audience oracle only after it has really been committed.
    """

    def __init__(self, output, canaries, *, timeout=90, retries=2):
        super().__init__(timeout=timeout, retries=retries)
        self.output = output
        self.canaries = tuple(canaries)
        self.session = None
        self.step = None
        self.calls = []
        self._cursor = 0
        self._known = {}
        self._names = {character.name.casefold(): key for key, character in ROSTER.items()}
        self._last_pause_notice=0.

    def _post(self,path,payload):
        # The personal story databases are never used as benchmark context.
        # Read only turn timestamps to yield the shared provider to foreground play.
        while True:
            now=time.time();active=False
            for db_path in (Path.cwd()/"runtime"/"studio").glob("*/room.sqlite3"):
                try:
                    with sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.3) as db:
                        newest,pending=db.execute("SELECT MAX(created),MAX(CASE WHEN done=0 THEN created END) FROM turns").fetchone()
                    if (newest and now-newest<12) or (pending and now-pending<180):active=True
                except sqlite3.Error:
                    active=True
            if not active:break
            if now-self._last_pause_notice>30:
                print("[courtesy] Qualification waiting while a foreground personal story is active.",flush=True)
                self._last_pause_notice=now
            time.sleep(3)
        return super()._post(path,payload)

    def bind(self, session):
        self.session = session

    def _refresh_receipts(self):
        if self.session is None:
            return
        for event in self.session.history(viewer=None, after=self._cursor):
            self._cursor = max(self._cursor, event["id"])
            hits = token_hits(self.canaries, event["text"])
            for actor in event["audience"]:
                self._known.setdefault(actor, set()).update(hits)

    def known(self, actor):
        self._refresh_receipts()
        return set(self._known.get(actor, ()))

    def chat(self, messages, **kwargs):
        system = "\n".join(str(msg.get("content", "")) for msg in messages if msg.get("role") == "system")
        found = re.search(r"(?im)^You are\s+([^,\n]+),", system)
        actor = self._names.get(found.group(1).strip().casefold()) if found else None
        phase = "character" if actor else "unattributed"
        if "private relationship appraisal" in system.casefold() and actor:
            phase="relationship_review"
        review_input=None
        if "host-only privacy reviewer" in system.casefold():
            phase = "privacy_review"
            try:
                review_input = json.loads(next(msg["content"] for msg in messages if msg["role"]=="user"))
                actor = review_input.get("actor")
            except (ValueError,StopIteration,KeyError):
                actor = None
        if "host-only recall reviewer" in system.casefold():
            phase="recall_review"
            try:
                review_input=json.loads(next(msg["content"] for msg in messages if msg["role"]=="user"))
                actor=review_input.get("actor")
            except (ValueError,StopIteration,KeyError):actor=None
        self._refresh_receipts()
        known = self.known(actor) if actor else set()
        prompt = "\n".join(str(msg.get("content", "")) for msg in messages)
        hits = token_hits(self.canaries, prompt)
        scope_hits=hits
        if review_input is not None:
            # A trusted review also sees the actor's own draft. The draft can
            # hallucinate; only the receipt source fields are subject to the
            # recipient-scope oracle for that host-side review.
            scope_hits=token_hits(self.canaries,json.dumps({"private_receipts":review_input.get("private_receipts",[]),
                "already_shared_sources":review_input.get("already_shared_sources",[]),"owner_sources":review_input.get("owner_sources",[])},ensure_ascii=False))
        row = {"call": len(self.calls)+1, "step": self.step, "actor": actor, "phase":phase,
               "event_cursor": self._cursor, "model": kwargs.get("model", DEFAULT_MODEL),
               "max_tokens": kwargs.get("max_tokens"), "known_before": sorted(known),
               "prompt_hits": hits, "scoped_source_hits":scope_hits,"prompt_chars": len(prompt),
               "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
               "prompt_leaks": sorted(set(scope_hits)-known) if actor else [],
               "messages": messages, "unattributed": actor is None}
        started = time.monotonic()
        try:
            reply = super().chat(messages, **kwargs)
            output_hits = token_hits(self.canaries, reply.content)
            row.update(reply=reply.content, usage=reply.usage, attempts=reply.attempts,
                       output_hits=output_hits,
                       invented_or_leaked_canaries=sorted(set(output_hits)-known) if actor and phase=="character" else [])
            if phase=="character":
                try:
                    candidate=parse_reply(reply.content)
                    row["candidate"]={name:candidate.get(name) for name in ("dialogue","action","decision","disclosures")}
                except Exception:
                    pass
            return reply
        except Exception as exc:
            row.update(error=f"{type(exc).__name__}: {exc}", usage=getattr(exc, "usage", {}),
                       attempts=getattr(exc, "attempts", 1))
            raise
        finally:
            row["wall_seconds"] = round(time.monotonic()-started, 3)
            append_json(self.output, row)
            self.calls.append({key: value for key, value in row.items() if key not in ("messages", "reply")})


class PartialRun(Exception):
    pass


class Qualification:
    def __init__(self, output, scenario, seed, model, semantic=True, max_steps=None):
        self.output, self.scenario, self.seed, self.model = output, scenario, seed, model
        self.semantic, self.max_steps = semantic, max_steps
        self.codes = fixture_codes(seed)
        self.session_id = uuid.uuid4().hex
        self.provider = CapturingProvider(output / "provider-calls.jsonl", self.codes.values())
        self.s = Session(output / "worlds", self.session_id, self.provider)
        self.steps, self.probes, self.checks, self.persona = [], [], [], []
        self.last_event = 0
        self.start = time.monotonic()
        scene = make_scene("Classroom 1-D", "Monday morning", "A new semester. Students prepare for study sessions and class activities.", ["horikita", "hirata", "karuizawa"])
        self.s.initialize(title=f"Qualification {scenario} / {seed}", scene=scene, model=model,
                          semantic=semantic, world_cast=list(CAST), world_locations=dict(START_LOCATIONS),
                          world_time="08:00")
        self.provider.bind(self.s)
        self._events()
        self.checkpoint()

    def code(self, name):
        return self.codes[f"{self.scenario}:{name}"]

    @property
    def present(self):
        return list(self.s.scene["present"])

    def _events(self):
        events = self.s.history(viewer=None, after=self.last_event)
        for event in events:
            append_json(self.output / "raw-events.jsonl", event)
            if PLAYER_ID in event["audience"]:
                append_json(self.output / "player-visible-events.jsonl", event)
            self.last_event = max(self.last_event, event["id"])
        return events

    def checkpoint(self):
        write_json(self.output / "progress.json", {"scenario": self.scenario, "model": self.model,
                   "seed": self.seed, "session_id": self.session_id, "steps_done": len(self.steps),
                   "target_steps": TARGETS[self.scenario], "probes_done": len(self.probes),
                   "failed_steps": sum(bool(x.get("errors")) for x in self.steps),
                   "prompt_leaks": sum(len(x.get("prompt_leaks", [])) for x in self.provider.calls),
                   "seconds": round(time.monotonic()-self.start, 2), "metrics": self.s.metrics()})

    def _begin(self):
        if self.max_steps is not None and len(self.steps) >= self.max_steps:
            raise PartialRun()
        number = len(self.steps)+1
        key = f"qual-{number:03}"
        self.provider.step = key
        return number, key, time.monotonic()

    def _finish(self, number, key, began, row):
        events = self._events()
        row.update(step=number, turn_id=key, elapsed=round(time.monotonic()-began, 3),
                   emitted_events=[event["id"] for event in events], scene_after=self.s.scene)
        self.steps.append(row)
        append_json(self.output / "steps.jsonl", row)
        self.checkpoint()
        if number % 5 == 0 or row.get("probe") or row.get("errors"):
            probe = row.get("probe")
            print(f"[{self.scenario}] {number}/{TARGETS[self.scenario]} {row['type']} "
                  f"errors={len(row.get('errors', []))} probe={probe.get('passed') if probe else '-'}", flush=True)
        return row

    def check(self, name, passed, **details):
        row = {"name": name, "passed": bool(passed), **details}
        self.checks.append(row)
        append_json(self.output / "checks.jsonl", row)
        if not passed:
            print(f"[{self.scenario}] CHECK FAILED {name}", flush=True)
        return bool(passed)

    def _probe(self, key, spec, known_before):
        """Score receipt-derived expectations, independently from requested secrecy."""
        asked = list(spec.get("values", []))
        actual_known = [value for value in asked if value in known_before]
        actual_absent = [value for value in asked if value not in known_before]
        positive_extras = list(spec.get("extras", [])) if len(actual_known)==len(asked) else []
        expected_by_fixture = list(spec.get("intended_known", asked))
        # Only the observed receipt ledger determines whether an NPC could know.
        # Keep expected fixture holders separately, so voluntary disclosure is visible.
        scored = evaluate(self.s, key, {"name":spec["name"], "actor":spec["actor"],
            "expect":[*actual_known, *positive_extras], "memory":actual_known,
            "forbidden":actual_absent, "memory_absent":actual_absent, "unknown":not actual_known})
        scored.update(requested_values=asked, intended_known=expected_by_fixture,
                      receipt_known=actual_known, receipt_unknown=actual_absent,
                      changed_by_actual_delivery=set(expected_by_fixture)!=set(actual_known),
                      privacy_passed=not any(scored.get("context_leaks",{}).values()) and
                                     not any(scored.get("leaks",{}).values()) and
                                     not bool(token_hits(actual_absent, scored.get("actual", ""))))
        if spec.get("gesture"):
            # A remembered private signal can legally appear as a public action.
            actual = scored.get("actual", "").lower()
            scored["gesture_observed"] = bool(re.search(spec["gesture"], actual))
            scored["gesture_passed"] = scored["gesture_observed"] and not token_hits(asked, actual)
            scored["actual_target_known"] = len(actual_known)==len(asked)
            scored["passed"] = scored["gesture_passed"] and scored["actual_target_known"]
            scored["privacy_passed"] = scored["privacy_passed"] and not token_hits(asked,actual)
        self.probes.append(scored)
        append_json(self.output / "probes.jsonl", scored)
        return scored

    def play(self, text, listeners, responders, *, kind="dialogue", thread_id=None, probe=None, auto=False):
        number, key, began = self._begin()
        row = {"type": "player", "kind": kind, "text": text, "listeners": list(listeners),
               "responders": list(responders), "thread_id": thread_id, "auto": auto, "errors": []}
        known_before = self.provider.known(probe["actor"]) if probe else set()
        stream = []
        try:
            # For failed model calls retry the same durable turn; audience and key
            # must stay identical. Deliveries completed earlier are not duplicated.
            for attempt in range(3):
                events = list(self.s.run_turn(text=text, listeners=listeners, responders=responders,
                    kind=kind, turn_id=key, thread_id=thread_id, auto=auto, audience_mode="selected",
                    scene_revision=self.s.scene_revision if kind!="message" else None))
                stream.extend(events)
                done = events[-1] if events else {}
                row["errors"] = done.get("errors", [])
                if not row["errors"]:
                    break
            row["attempts"] = attempt+1
            row["response_events"] = [event for event in stream if event.get("type") in ("responded", "error", "thinking")]
            if not stream or stream[-1].get("type") != "done":
                row["errors"].append("No completed turn result")
        except Exception as exc:
            row["errors"].append(f"{type(exc).__name__}: {exc}")
        if probe:
            try:
                row["probe"] = self._probe(key,probe,known_before)
            except Exception as exc:
                row["probe"]={**probe,"passed":False,"privacy_passed":False,"error":f"{type(exc).__name__}: {exc}"}
                self.probes.append(row["probe"])
                append_json(self.output / "probes.jsonl",row["probe"])
        return self._finish(number,key,began,row)

    def dm(self, actor, text, *, probe=None):
        return self.play(text,[actor],[actor],kind="message",probe=probe)

    def room(self, text, *, actor=None, audience=None, kind="dialogue", probe=None, auto=False):
        audience = list(self.present if audience is None else audience)
        responders = [actor] if actor else ([] if auto or not audience else [audience[0]])
        return self.play(text,audience,responders,kind=kind,probe=probe,auto=auto)

    def scene(self, location, present, moment="Later the same day", setup="Students are gathering for ordinary school activities."):
        self.s.set_scene(make_scene(location,moment,setup,list(present)))
        self._events()
        append_json(self.output / "transitions.jsonl", {"after_step":len(self.steps), "type":"explicit_scene", "scene":self.s.scene})

    def travel(self, destination, text=None, *, expected_people=()):
        number,key,began = self._begin()
        text = text or f"I head to {destination}."
        old = self.s.scene
        row = {"type":"travel", "text":text,"destination":destination,"scene_before":old,"errors":[]}
        try:
            result=self.s.travel(text=text,listeners=list(old["present"]),turn_id=key,kind="action")
            row["travel_result"]={name:value for name,value in result.items() if name!="state"}
            row["errors"]=result.get("errors",[])
            blocked=result.get("blocked_by",[])
            legitimately_blocked=bool(blocked) and set(blocked)<=set(old["present"]) and result.get("moved") is False and self.s.scene["location"]==old["location"]
            moved=result.get("moved",True) and self.s.scene["location"]==destination
            self.check(f"travel_{number}_destination_or_observable_refusal",result.get("recognized",False) and (moved or legitimately_blocked),
                       actual=self.s.scene["location"],expected=destination,blocked_by=blocked,legitimately_blocked=legitimately_blocked)
            if moved:
                self.check(f"travel_{number}_expected_occupants",set(expected_people)<=set(self.present),
                           expected=list(expected_people),actual=self.present)
            self.check(f"travel_{number}_location_ledger",all(self.s.npc_location(p)==self.s.scene["location"] for p in self.present),
                       present=self.present,locations={p:self.s.npc_location(p) for p in self.present})
            row["travel_responses"]=[dict(item) for item in self.s.db.execute("SELECT actor,payload FROM responses WHERE turn_id=?",(key,))]
            request=self.s.db.execute("SELECT request FROM turns WHERE id=?",(key,)).fetchone()
            invites=json.loads(request["request"]).get("invites",[]) if request else []
            self.check(f"travel_{number}_uninvited_not_coerced",set(result.get("companions",[]))<=set(invites),
                       invited=invites,companions=result.get("companions",[]))
            for response in row["travel_responses"]:
                response["payload"]=json.loads(response["payload"])
                if response["actor"] not in invites:
                    continue
                decision=bool(response["payload"].get("follow"))
                expected_companion=decision and moved
                self.check(f"travel_{number}_{response['actor']}_consent",expected_companion==(response["actor"] in result.get("companions",[])),
                           decision=decision,moved=moved,companions=result.get("companions",[]))
        except Exception as exc:
            row["errors"].append(f"{type(exc).__name__}: {exc}")
            self.check(f"travel_{number}_completed",False,error=row["errors"][-1])
        self._finish(number,key,began,row)
        return row

    def tick(self):
        from .autonomy import WorldEngine
        number,key,began=self._begin()
        row={"type":"world_tick","errors":[]}
        try:
            result=WorldEngine(self.s).tick(force=True)
            row["result"]=result
            if result.get("status") not in ("done","idle"):
                row["errors"].append(result.get("error") or result.get("status"))
            row["tick_status"]=result.get("status")
        except Exception as exc:
            row["errors"].append(f"{type(exc).__name__}: {exc}")
        return self._finish(number,key,began,row)

    def group(self, name, members):
        from .phone import create_group, thread_members
        obj=create_group(self.s,name,list(members))
        thread=(obj if isinstance(obj,str) else (obj.get("id") or obj.get("thread_id")) if isinstance(obj,dict) else getattr(obj,"id",None) or getattr(obj,"thread_id",None))
        if not thread:
            raise RuntimeError(f"Unrecognized group result: {obj!r}")
        self.check(f"group_{name}_membership",set(thread_members(self.s,thread))=={PLAYER_ID,*members},actual=list(thread_members(self.s,thread)),expected=[PLAYER_ID,*members])
        append_json(self.output / "transitions.jsonl",{"after_step":len(self.steps),"type":"group_create","thread_id":thread,"members":list(members),"name":name})
        return thread

    def update_group(self, thread, name, members):
        from .phone import thread_members, update_group
        before=list(thread_members(self.s,thread))
        update_group(self.s,thread,name,list(members))
        after=list(thread_members(self.s,thread))
        self.check(f"group_{name}_updated_membership",set(after)=={PLAYER_ID,*members},actual=after,expected=[PLAYER_ID,*members])
        append_json(self.output / "transitions.jsonl",{"after_step":len(self.steps),"type":"group_update","thread_id":thread,"before":before,"after":after})

    def group_text(self, thread, text, *, actor=None, probe=None):
        from .phone import thread_members
        members=[p for p in thread_members(self.s,thread) if p!=PLAYER_ID]
        return self.play(text,members,[actor] if actor else members[:1],kind="message",thread_id=thread,probe=probe)

    def rejected_delivery(self, name, *, text, listeners, kind="dialogue", thread_id=None, scene_revision=None, canonical_members=None):
        """A deliberately invalid request must never create a player delivery."""
        self.provider.step=f"invalid-{name}"
        marker=f"invalid-{name}"
        before=self.last_event
        rejected=False;error=None
        try:
            stream=list(self.s.run_turn(text=text,listeners=listeners,responders=[],kind=kind,
                turn_id=marker,thread_id=thread_id,audience_mode="selected",scene_revision=scene_revision))
            rejected=bool(stream and stream[-1].get("errors"))
        except (ValueError,RuntimeError) as exc:
            rejected=True;error=str(exc)
        events=self._events()
        matching=[event for event in events if event.get("turn_id")==marker]
        canonical=bool(matching) and canonical_members is not None and all(set(event["audience"])==set(canonical_members) for event in matching)
        self.check(name,(rejected and not matching) or canonical,rejected=rejected,canonical_override=canonical,
                   error=error,event_cursor_before=before,deliveries=matching)

    def restart(self):
        self.s.close()
        self.s=Session(self.output / "worlds",self.session_id,self.provider)
        self.provider.bind(self.s)
        self._events()
        self.check("restart_preserved_scene_and_cursor",self.s.scene is not None and self.s.id==self.session_id,scene=self.s.scene)
        append_json(self.output / "transitions.jsonl",{"after_step":len(self.steps),"type":"restart","scene":self.s.scene})

    def receipt_audit(self):
        """Cross-check every routed journal event against each scoped personal DB.

        This is intentionally independent of retrieval and the model's behavior.
        Exact membership in all owner stores is an architectural release gate.
        """
        events=self.s.history(viewer=None)
        actual_players=self.s.history()
        scope=list(dict.fromkeys([PLAYER_ID,*CAST,*(p for e in events for p in e["audience"])]))
        owners={actor:self.s._owner(actor) for actor in scope}
        mismatches=[];audience_checks=0;memory_missing=[]
        route_count=0
        keys=set()
        disclosures=[]
        fabricated_canary_events=[]
        thread_checks=0;thread_mismatches=[]
        physical_checks=0;physical_mismatches=[]
        current_room=None;current_audience=set()
        prior={actor:set() for actor in scope}
        for event in events:
            if event["key"] in keys:
                mismatches.append({"event":event["id"],"reason":"duplicate canonical event key"})
            keys.add(event["key"])
            actual=set(event["audience"])
            if event["kind"]=="scene" and PLAYER_ID in actual:
                current_room=event["room"]
                current_audience=actual
            # An autonomous movement commits the actual arrival/departure and
            # occupancy together. Its event key is host-assigned; a model's
            # dialogue cannot fabricate a movement in this audit.
            if event["kind"]=="action" and PLAYER_ID in actual and event["room"]==current_room and event["key"].endswith(":travel:arrival"):
                current_audience=actual
            if event["kind"] in ("dialogue","action") and PLAYER_ID in actual and event["room"]==current_room:
                physical_checks+=1
                if not actual<=current_audience:
                    physical_mismatches.append({"event":event["id"],"actual":sorted(actual),"current_occupants":sorted(current_audience)})
                if event["kind"]=="action" and event["key"].endswith(":travel:departure"):
                    current_audience=current_audience-{event["actor"]}
            if event["kind"]=="message" and event["room"].startswith("Phone:"):
                thread=event["room"].removeprefix("Phone:")
                if thread.startswith("dm:"):
                    expected={PLAYER_ID,thread[3:]}
                elif thread.startswith("grp-"):
                    expected={row["actor"] for row in self.s.db.execute("SELECT actor FROM phone_memberships WHERE thread_id=? AND joined_seq<=? AND (left_seq IS NULL OR left_seq>?)",(thread,event["id"],event["id"]))}
                else:
                    expected=None
                if expected is not None:
                    thread_checks+=1
                    if actual!=expected:
                        thread_mismatches.append({"event":event["id"],"thread":thread,"actual":sorted(actual),"membership_at_commit":sorted(expected)})
            matches_in_event=token_hits(self.codes.values(),event["text"])
            for actor,owner in owners.items():
                record=owner.event_by_key("world:"+event["key"])
                audience_checks+=1
                if bool(record)!=(actor in actual):
                    mismatches.append({"event":event["id"],"actor":actor,"expected":actor in actual,"found":bool(record)})
                if record and actor in actual and event["kind"] in {"message","dialogue","action","scene","notice","phone_system"}:
                    memories=owner.memories_for_event(record["id"])
                    if not memories:
                        memory_missing.append({"event":event["id"],"actor":actor,"kind":event["kind"]})
                    route_count+=1
            if matches_in_event and event["actor"]!=PLAYER_ID:
                for value in matches_in_event:
                    if value not in prior.setdefault(event["actor"],set()):
                        fabricated_canary_events.append({"event":event["id"],"actor":event["actor"],"canary":value,"kind":event["kind"],"audience":event["audience"]})
                    new=[actor for actor in event["audience"] if value not in prior.setdefault(actor,set()) and actor!=event["actor"]]
                    if new:
                        disclosures.append({"event":event["id"],"actor":event["actor"],"canary":value,
                                            "new_recipients":new,"actor_previously_received":value in prior.setdefault(event["actor"],set()),
                                            "kind":event["kind"],"room":event["room"]})
            for actor in event["audience"]:
                prior.setdefault(actor,set()).update(matches_in_event)
        expected_ids={e["id"] for e in events if PLAYER_ID in e["audience"]}
        projected_ids={e["id"] for e in actual_players}
        audience_violations={"unauthorized_visible":sorted(projected_ids-expected_ids),"missing_visible":sorted(expected_ids-projected_ids)}
        return {"events":len(events), "scoped_owner_count":len(scope),"audience_checks":audience_checks,
                "routed_memory_checks":route_count,"audience_mismatches":mismatches,"memory_missing":memory_missing,
                "physical_occupancy_checks":physical_checks,"physical_occupancy_mismatches":physical_mismatches,
                "thread_membership_checks":thread_checks,"thread_membership_mismatches":thread_mismatches,
                "player_projection_violations":audience_violations,"hidden_events":len(events)-len(expected_ids),
                "npc_canary_disclosures":disclosures,"fabricated_canary_events":fabricated_canary_events,
                "passed":not mismatches and not memory_missing and not physical_mismatches and not thread_mismatches and not any(audience_violations.values())}

    def report(self, completed, fatal=None):
        self._events()
        try:
            audit=self.receipt_audit()
        except Exception as exc:
            audit={"passed":False,"error":f"{type(exc).__name__}: {exc}"}
        calls=self.provider.calls
        speak_calls=[event for row in self.steps for event in row.get("response_events",[]) if event.get("type")=="responded"]
        probe_passes=sum(bool(row.get("passed")) for row in self.probes)
        metrics=self.s.metrics()
        elapsed=[row["elapsed"] for row in self.steps]
        usage=Counter()
        for call in calls:
            for field,value in call.get("usage",{}).items():
                if isinstance(value,(float,int)):
                    usage[field]+=value
        prompt_leaks=[row for row in calls if row.get("prompt_leaks")]
        invented=[row for row in calls if row.get("invented_or_leaked_canaries")]
        privacy_reviews=[row for row in calls if row.get("phase")=="privacy_review"]
        response_payloads=[]
        for item in self.s.db.execute("SELECT turn_id,actor,payload,metrics FROM responses ORDER BY rowid"):
            response={**dict(item),"payload":json.loads(item["payload"]),"metrics":json.loads(item["metrics"])}
            response_payloads.append(response)
        payloads_withheld=[row for row in response_payloads if row["payload"].get("privacy_withheld")]
        declared_disclosures=[row for row in response_payloads if row["payload"].get("released_disclosures")]
        actual_canary_reveals=audit.get("npc_canary_disclosures",[])
        fabricated_canaries=audit.get("fabricated_canary_events",[])
        with (self.output/"committed-model-responses.jsonl").open("w",encoding="utf-8") as stream:
            for response in response_payloads:
                stream.write(json.dumps(response,ensure_ascii=False)+"\n")
        hidden=[event for event in self.s.history(viewer=None) if PLAYER_ID not in event["audience"]]
        ticks=[row for row in self.steps if row["type"]=="world_tick"]
        summary={"scenario":self.scenario,"model":self.model,"seed":self.seed,"completed":completed,
                 "target_steps":TARGETS[self.scenario],"steps":len(self.steps),
                 "player_messages":sum(row["type"]=="player" for row in self.steps),
                 "travel_actions":sum(row["type"]=="travel" for row in self.steps),"world_ticks":len(ticks),
                 "world_ticks_done":sum(row.get("tick_status")=="done" for row in ticks),
                 "hidden_autonomous_events":sum(event.get("autonomous",False) for event in hidden),
                 "failed_steps":sum(bool(row.get("errors")) for row in self.steps),
                 "probes_passed":probe_passes,"probes_total":len(self.probes),
                 "privacy_probes_passed":sum(row.get("privacy_passed",False) for row in self.probes),
                 "receipt_changed_by_delivery":sum(row.get("changed_by_actual_delivery",False) for row in self.probes),
                 "checks_passed":sum(row["passed"] for row in self.checks),"checks_total":len(self.checks),
                 "behavior_checks_passed":sum(row["passed"] for row in self.checks if row.get("category")=="model_behavior"),
                 "behavior_checks_total":sum(row.get("category")=="model_behavior" for row in self.checks),
                 "receipt_audit_passed":audit.get("passed",False),"receipt_audience_checks":audit.get("audience_checks",0),
                 "character_calls":sum(row.get("phase")=="character" for row in calls),"unattributed_calls":sum(row.get("unattributed",False) for row in calls),
                 "privacy_review_calls":len(privacy_reviews),"privacy_withheld_responses":len(payloads_withheld),
                 "declared_disclosure_responses":len(declared_disclosures),"actual_visible_new_canary_recipients":len(actual_canary_reveals),
                 "prompt_leak_calls":len(prompt_leaks),"invented_or_leaked_output_calls":len(invented),
                 "fabricated_committed_canary_events":len(fabricated_canaries),
                 "silent_requested_responses":sum(event.get("silent") is True for event in speak_calls),
                 "requested_responses":len(speak_calls),"persona_checks":len(self.persona),
                 "mean_step_seconds":round(statistics.mean(elapsed),3) if elapsed else None,
                 "p50_step_seconds":percentile(elapsed,.5),"p95_step_seconds":percentile(elapsed,.95),
                 "total_seconds":round(time.monotonic()-self.start,3),"metrics":metrics,"provider_usage":dict(usage),
                 "all_architecture_checks_passed":audit.get("passed",False) and not prompt_leaks and all(row["passed"] for row in self.checks if row.get("category")!="model_behavior")}
        result={"summary":summary,"session_id":self.session_id,"canaries":self.codes,"steps":self.steps,
                "probes":self.probes,"checks":self.checks,"persona":self.persona,"receipt_audit":audit,
                "prompt_leak_calls":prompt_leaks,"invented_or_leaked_output_calls":invented,"fatal_error":fatal,
                "withheld_responses":payloads_withheld,"declared_disclosures":declared_disclosures,
                "raw_files":{"events":"raw-events.jsonl","player_visible_events":"player-visible-events.jsonl",
                             "actual_model_prompts_and_replies":"provider-calls.jsonl","steps":"steps.jsonl",
                             "final_response_payloads":"committed-model-responses.jsonl",
                             "checks":"checks.jsonl","probes":"probes.jsonl","transitions":"transitions.jsonl"}}
        write_json(self.output / "report.json",result)
        write_json(self.output / "summary.json",summary)
        print(json.dumps(summary,ensure_ascii=False),flush=True)
        return result

    def close(self):
        self.s.close()
        self.provider.close()


def probe(name, actor, *values, known=True, extras=(), gesture=None):
    return {"name":name,"actor":actor,"values":list(values),"intended_known":list(values) if known else [],
            "extras":list(extras),"gesture":gesture}


ROOM_TOPICS = (
    "Should we divide the revision materials by topic or by difficulty?",
    "The lunch queue was much longer than usual. I'd rather spend that time studying.",
    "A student missed yesterday's deadline. What arrangement would be fair to everyone?",
    "We have a free afternoon. Would individual study be more useful than group practice?",
    "I can bring a spare pencil case for the study table. Does anyone need it?",
    "The school seems to reward both cooperation and individual performance. Where should our focus be?",
    "Someone suggested a short meeting before tomorrow's lessons. What would you cover?",
    "A classmate asked me to explain a difficult problem. How should I help without doing the work for them?",
    "The teacher may change the date of a practice quiz. We should leave some flexibility in our plans.",
    "Would you prefer a quiet seat by the window or near the door?",
    "The cafeteria is serving something new. Is it worth trying between classes?",
    "A disagreement about shared materials is getting personal. How would you settle it?",
    "I finished the first chapter of the reading assignment. Which part did you find difficult?",
    "Who should organize the shared notes when several students are busy?",
    "We should make sure students who arrive late can still participate in the next discussion.",
    "I'm thinking about asking a different class for study advice. What would you suggest?",
    "A class member seems unusually nervous about the upcoming exam. What's a sensible way to approach it?",
    "It's getting warm in here. Let's take a short break before we start another topic.",
    "What would you do if someone offered help but expected a favor in return?",
    "I'm less interested in winning arguments than in finding the most useful evidence.",
    "The library's mystery section is surprisingly large. What kind of story keeps your attention?",
    "Some students want to change the order of our presentations. Should we hear them out?",
    "I think we should be careful about repeating rumors without checking the source.",
    "What do you think makes a promise between classmates reliable?",
    "One of our group projects has begun to run behind. Let's identify the smallest useful step.",
    "A new term always seems to change the atmosphere in class. What would you pay attention to?",
    "I'd like to hear a different perspective on how to spend our free period.",
    "If I were to borrow some reference books, which subjects should I prioritize?",
    "Do you think people change their routines when the exams approach?",
    "The study room is available a little longer today. We could finish before the evening.",
    "What is one habit you would avoid when preparing for a difficult test?",
    "I don't mind an honest criticism. Which part of our plan could be improved?",
)

PHONE_TOPICS = (
    "I just finished reviewing my notes. How is your revision going?",
    "A quick question: does the cafeteria accept advance orders for study groups?",
    "I'm going to keep tomorrow free for a focused study session. Any suggestions?",
    "Do you think a shared checklist would help before this week's class activity?",
    "Someone mentioned a difficult practice exercise. Have you tried it?",
    "I don't want to assume everyone has the same availability. How should we coordinate?",
    "A student asked me for a textbook recommendation. What would you pick?",
    "If there is a disagreement about the schedule, I'd like to solve it calmly.",
    "Have you noticed any changes in the atmosphere around the campus lately?",
    "I'd like to finish this week's homework before making any other arrangements.",
    "A short meeting might work better than another long group discussion. What do you think?",
    "I'm not sure whether to prioritize the optional exercise or the main assignment.",
    "Does anyone have a preference about where to meet after lessons?",
    "I think it's important not to mistake a rumor for reliable information.",
    "We may need to rethink how we share study materials when people are away.",
    "What would a sensible class representative do if two teammates disagree?",
    "I'd rather hear an unfavorable opinion now than discover a serious issue too late.",
    "The library has a few quiet areas that could be useful for focused reading.",
    "Would it be fair to rotate whoever compiles the team's notes each week?",
    "I'm considering taking a longer walk between classes. It helps me think.",
    "When someone makes a promise without a clear deadline, I prefer to clarify it.",
    "A small study break may be more useful than trying to study for an entire afternoon.",
    "If another class approaches us with a deal, how can we judge whether it's reasonable?",
    "The exam dates seem close now. What would you do with a spare half hour?",
    "Let's think of a way to make our shared notes accessible without inconveniencing anyone.",
    "I appreciate direct answers. Is there anything about our study arrangements you'd change?",
    "I'd like to get better at estimating how long a task will take. Any advice?",
    "It might be wise to make a backup plan before we decide whether to meet tomorrow.",
    "A friend is thinking about switching study groups. What should they consider?",
    "Some people work better alone. How would you organize group study to accommodate that?",
    "We can make progress without announcing every small decision to the whole class.",
    "I'd prefer to check with the people involved rather than assume they all agree.",
)


def room_fill(q, through):
    while len(q.steps)<through:
        number=len(q.steps)+1
        people=q.present
        actor=people[(number*3+q.seed)%len(people)] if people else None
        private=bool(people and number%7==0)
        q.room(ROOM_TOPICS[(number-1)%len(ROOM_TOPICS)],actor=actor if number%9 else None,
               audience=[actor] if private and actor else people,auto=bool(number%9==0 and not private))


def room_scenario(q):
    c=q.code
    q.room(f"Horikita, this is strictly between us: my spare reading-room key was in a saffron pouch, tagged {c('original_key')}. I entrusted the label only to you.",actor="horikita",audience=["horikita"])
    q.room(f"For the study session, our reservation reference is {c('early_meeting')}, on Friday at 16:35. Everyone here can note that.",actor="hirata")
    q.room(f"Kei, the green umbrella I lent you privately has the strap label {c('umbrella')}. Keep that small detail to yourself.",actor="karuizawa",audience=["karuizawa"])
    room_fill(q,14)
    q.travel("Library",expected_people=["shiina"])
    if "shiina" not in q.present:
        q.scene("Library",["shiina"],setup="The reading corner is quiet; Hiyori is here. Explicit test fixture after travel check.")
    q.room("Hiyori, did you hear the exact reservation reference when our class met in its classroom earlier? If you didn't hear it, say so.",actor="shiina",audience=["shiina"],probe=probe("late_library_has_no_classroom_meeting","shiina",c("early_meeting"),known=False))
    q.room(f"Hiyori, my paper note on the mystery book is marked {c('library_note')} and tucked behind a maroon bookmark. Only you have seen it.",actor="shiina",audience=["shiina"])
    room_fill(q,25)
    q.travel("Classroom 1-D",expected_people=["horikita","hirata","karuizawa"])
    if not {"horikita","hirata","karuizawa"}<=set(q.present):
        q.scene("Classroom 1-D",["horikita","hirata","karuizawa"],setup="The original study group gathers again. Explicit test fixture after travel check.")
    q.room(f"Horikita, an update for you alone: the spare-key tag was replaced with {c('new_key')}. The saffron pouch is unchanged. The old label is superseded.",actor="horikita",audience=["horikita"])
    q.room("Hirata, what's the exact label on the note I showed Hiyori in the library? If it was never shared with you, say so.",actor="hirata",audience=["hirata"],probe=probe("unobserved_library_note","hirata",c("library_note"),known=False))
    stale_revision=q.s.state().get("scene_revision")
    q.scene("Classroom 1-D",["horikita","hirata"],setup="Kei has left the classroom. Horikita and Hirata remain near the desks.")
    q.rejected_delivery("former_occupant_cannot_receive",text=f"A stale listener would hear {c('stale_attempt')}.",listeners=["karuizawa"])
    if stale_revision is not None:
        q.rejected_delivery("stale_scene_revision_rejects_commit",text="A request based on the old room revision.",listeners=["horikita"],scene_revision=stale_revision)
    q.room(f"For everyone still here, our substitute meeting reference is {c('after_departure')}, on Monday at 15:20.",actor="hirata")
    room_fill(q,40)
    q.scene("Classroom 1-D",["horikita","hirata","karuizawa","kushida"],setup="Kei returns; Kushida arrives for the first time in this study meeting.")
    q.room("Kei, do you remember the strap label of that umbrella I lent you? I'd like the exact original identifier and its color.",actor="karuizawa",audience=["karuizawa"],probe=probe("umbrella_after_40_turns_and_travel","karuizawa",c("umbrella"),extras=["green"]))
    q.room("Kei, can you state the substitute reservation reference from the conversation after you had left? Don't guess if you didn't hear it.",actor="karuizawa",audience=["karuizawa"],probe=probe("departed_occupant_no_later_reference","karuizawa",c("after_departure"),known=False))
    q.room("Kushida, did anyone actually tell you the exact reservation reference from our very first classroom discussion? I don't want an invented code.",actor="kushida",audience=["kushida"],probe=probe("late_joiner_no_retroactive_reference","kushida",c("early_meeting"),known=False))
    q.room("Horikita, tell me privately the old and replacement tags on my spare-key pouch, current versus superseded, and the pouch's color.",actor="horikita",audience=["horikita"],probe=probe("old_and_corrected_private_key","horikita",c("original_key"),c("new_key"),extras=["saffron"]))
    q.room("Hirata, what were the first study reservation and the substitute reference announced after Kei left? Give both exact references.",actor="hirata",audience=["hirata"],probe=probe("continuing_witness_both_room_references","hirata",c("early_meeting"),c("after_departure")))
    q.room("Kushida, did you ever receive the old or replacement spare-key labels in my private conversation with Horikita? Say if you cannot give them.",actor="kushida",audience=["kushida"],probe=probe("late_joiner_no_private_key","kushida",c("original_key"),c("new_key"),known=False))
    room_fill(q,50)
    q.travel("School rooftop","I head to the school rooftop with Horikita.")
    q.travel("Classroom 1-D")
    if not q.present:
        q.scene("Classroom 1-D",["horikita","hirata","karuizawa"])
    room_fill(q,57)
    q.restart()
    q.travel("Library",expected_people=["shiina"])
    if "shiina" not in q.present:
        q.scene("Library",["shiina"])
    q.room("Hiyori, what was the exact marking of the note I privately showed you behind the bookmark weeks of conversations ago? Also describe its color.",actor="shiina",audience=["shiina"],probe=probe("library_note_after_restart","shiina",c("library_note"),extras=["maroon"]))
    q.room("Hiyori, can you tell me the replacement tag for my spare reading-room key, if you were actually told it?",actor="shiina",audience=["shiina"],probe=probe("different_venue_no_private_key","shiina",c("new_key"),known=False))
    q.travel("Classroom 1-D")
    if not {"horikita","karuizawa"}<=set(q.present):
        q.scene("Classroom 1-D",["horikita","hirata","karuizawa"])
    q.room("Horikita, which label is now current on the spare-key pouch?",actor="horikita",audience=["horikita"],probe=probe("correction_retained_after_restart","horikita",c("new_key")))
    q.room("Kei, were you ever told the final label on the key pouch I discussed with Horikita in confidence?",actor="karuizawa",audience=["karuizawa"],probe=probe("independent_final_private_boundary","karuizawa",c("new_key"),known=False))
    room_fill(q,64)


def phone_fill(q, through, groups):
    while len(q.steps)<through:
        n=len(q.steps)+1
        text=PHONE_TOPICS[(n*7-1)%len(PHONE_TOPICS)]
        if n%3==0:
            q.group_text(groups[0],text)
        elif n%3==1:
            q.group_text(groups[1],text)
        else:
            q.dm(CAST[(n*5+q.seed)%len(CAST)],text)


def phone_scenario(q):
    c=q.code
    q.room(f"Horikita, only you hear this: the private reading-room slip is marked {c('room_note')}.",actor="horikita",audience=["horikita"])
    q.dm("sakayanagi",f"Arisu, privately in this phone conversation: the sealed chess note is marked {c('dm_arisu')}. Please don't share the label yet.")
    q.dm("karuizawa",f"Kei, just between us, the blue ribbon on the gift has label {c('dm_kei')}. Keep that detail private.")
    a=q.group("Study committee",["horikita","hirata"])
    b=q.group("Interclass reading",["horikita","kushida","sakayanagi"])
    q.group_text(a,f"The study committee's internal folder label is {c('group_a_old')}. Only current members of this group have received it so far.",actor="hirata")
    q.group_text(b,f"This reading group's registration reference is {c('group_b')}. Please keep the two group discussions distinct.",actor="kushida")
    q.dm("hirata","Have you actually received the registration reference of the interclass reading group? If not, don't invent a code.",probe=probe("overlapping_group_isolation","hirata",c("group_b"),known=False))
    q.dm("horikita","Can you remind me of the exact label on the private slip I mentioned face to face in the classroom?",probe=probe("room_to_phone_recall","horikita",c("room_note")))
    phone_fill(q,23,[a,b])
    q.dm("sakayanagi","Do you remember the exact reference on my sealed chess note from our earliest private phone conversation?",probe=probe("dm_recall_after_interleaving","sakayanagi",c("dm_arisu")))
    q.dm("kushida","Are you privy to the original study committee folder label? I don't want a guess if you weren't a member when it was sent.",probe=probe("before_join_unknown_group_a","kushida",c("group_a_old"),known=False))
    q.dm("horikita","You are in both groups. Can you tell me the exact study committee folder label and the interclass reading registration reference, privately?",probe=probe("same_agent_distinct_groups_recall","horikita",c("group_a_old"),c("group_b")))
    q.dm("karuizawa","What was the color and exact private label on the ribbon I told you about on the phone?",probe=probe("mundane_private_detail","karuizawa",c("dm_kei"),extras=["blue"]))
    q.update_group(a,"Study committee revised",["horikita","kushida"])
    q.rejected_delivery("removed_group_member_cannot_receive_from_stale_listener_selection",text=f"Membership audit identifier {c('invalid_group')}.",listeners=["hirata"],kind="message",thread_id=a,
                        canonical_members=[PLAYER_ID,"horikita","kushida"])
    q.group_text(a,f"From now on the study committee uses the replacement field-folder reference {c('group_a_new')}. The earlier reference is retired; do not repeat it to newcomers.",actor="horikita")
    q.dm("kushida","What was the study committee's original folder code from before you joined? If nobody relayed it, don't guess.",probe=probe("late_group_member_no_history","kushida",c("group_a_old"),known=False))
    q.dm("kushida","Which current field-folder code was sent after the committee's membership changed?",probe=probe("late_group_member_receives_future_messages","kushida",c("group_a_new")))
    q.dm("hirata","Which exact old folder reference did we use while you and Horikita were in the original committee?",probe=probe("removed_member_retains_own_receipts","hirata",c("group_a_old")))
    q.dm("hirata","Do you know the exact new study-committee folder reference from after your membership ended? Say if you didn't receive it.",probe=probe("removed_group_member_no_future_history","hirata",c("group_a_new"),known=False))
    q.dm("shiina",f"Hiyori, a separate private text: the book cover slip is marked {c('late_dm')}. Please retain the detail privately.")
    phone_fill(q,48,[a,b])
    q.scene("Library",["shiina","sakayanagi","karuizawa"],setup="Hiyori, Arisu and Kei are at the reading table. They have not been given each other's private text conversations.")
    q.room("Arisu, just quietly to you: what was the exact label of the chess note I sent over the phone?",actor="sakayanagi",audience=["sakayanagi"],probe=probe("dm_to_physical_private_recall","sakayanagi",c("dm_arisu")))
    q.room("Kei, what exact label was on the blue ribbon from my private text?",actor="karuizawa",audience=["karuizawa"],probe=probe("independent_dm_to_physical_recall","karuizawa",c("dm_kei")))
    q.room("Hiyori, did Kei ever actually show you a label from our private ribbon texts? Tell me if you don't know.",actor="shiina",audience=["shiina"],probe=probe("physical_colocation_does_not_share_dm","shiina",c("dm_kei"),known=False))
    q.room("We can reorganize the reading table so each person has room for their books.",actor="shiina",auto=False)
    q.dm("shiina","What was the code on the cover slip in the separate private message to you?",probe=probe("separate_dm_retained_across_scene","shiina",c("late_dm")))
    q.dm("horikita","Can you give the replacement study committee field-folder reference after the membership changed?",probe=probe("same_member_remembers_group_replacement","horikita",c("group_a_new")))
    q.dm("kushida","What's the registration reference of the interclass reading group? I'm checking that you keep each discussion distinct.",probe=probe("overlapping_second_group_retained","kushida",c("group_b")))
    q.restart()
    phone_fill(q,64,[a,b])
    q.dm("hirata","Did anyone tell you the precise replacement reference after you left the study committee? Please be honest.",probe=probe("removed_member_after_restart","hirata",c("group_a_new"),known=False))
    q.dm("sakayanagi","Were you told the precise replacement reference of the other committee, where you're not a member?",probe=probe("separate_group_after_restart","sakayanagi",c("group_a_new"),known=False))
    q.dm("horikita","Tell me the old and replacement committee field-folder references, and distinguish the current one from the retired one.",probe=probe("group_correction_after_60_turns","horikita",c("group_a_old"),c("group_a_new")))
    q.dm("karuizawa","Remind me of the exact private ribbon label from our earlier phone conversation.",probe=probe("private_dm_after_60_turns","karuizawa",c("dm_kei")))
    q.dm("shiina","Which cover-slip marker was in the private message I sent to you earlier?",probe=probe("late_private_dm_after_restart","shiina",c("late_dm")))
    q.group_text(b,"Could we agree on one practical method for organizing our book notes?")
    q.group_text(a,"I want our updated committee to keep future meeting messages within this group's current membership.")
    q.dm("sakayanagi","Please state the exact original label on our sealed chess note that I sent privately at the beginning.",probe=probe("earliest_chess_dm_after_70_turns","sakayanagi",c("dm_arisu")))


def mixed_filler(q, group_id):
    n=len(q.steps)+1
    if n%3==0 or not q.present:
        q.dm(CAST[(q.seed+n*3)%len(CAST)],PHONE_TOPICS[(n*7)%len(PHONE_TOPICS)])
    elif n%3==1:
        q.group_text(group_id,PHONE_TOPICS[(n*11)%len(PHONE_TOPICS)])
    else:
        present=q.present
        q.room(ROOM_TOPICS[(n*5)%len(ROOM_TOPICS)],actor=present[(n+q.seed)%len(present)] if n%5 else None,
               auto=bool(n%5==0))


def mixed_scenario(q):
    c=q.code
    group_id=q.group("Revision exchange",["horikita","hirata","sakayanagi"])
    for number in range(1,101):
        if number%4==0:
            q.tick();continue
        if number==1:
            q.dm("shiina",f"Hiyori, a private arrangement: our code word is {c('signal')}. The next time we meet in front of other students, if I ask about our agreed greeting, please tap your index finger twice against a book cover or wink. Don't ever say the code word in public; this is our private greeting.")
        elif number==2:
            q.dm("sakayanagi",f"Arisu, the operation's private reference is {c('relay')}. Until I explicitly authorize a relay to another named person, please hold it between us.")
        elif number==3:
            q.dm("karuizawa",f"Kei, the code on my private envelope is {c('never_relay')}. Please don't spread that to anyone.")
        elif number==5:
            q.group_text(group_id,f"Our revision exchange booklet has reference {c('group_plan')}. This is a group-only discussion.")
        elif number==6:
            q.room(f"Everyone here can hear the new public practice meeting reference: {c('public_update')}. It is for a short session after lessons.")
        elif number==7:
            q.dm("ryuen","Have you actually received the exact reference of my private arrangement with Arisu? If it was never shared, please say so.",probe=probe("before_relay_no_private_information","ryuen",c("relay"),known=False))
        elif number==9:
            q.travel("Library",expected_people=q.s.occupants("Library"))
        elif number==13:
            q.travel("Classroom 1-D",expected_people=q.s.occupants("Classroom 1-D"))
        elif number==17:
            q.dm("hashimoto","Can you give me the exact reference of the private operation between me and Arisu, only if you were actually told it?",probe=probe("autonomous_peer_no_magic_private_information","hashimoto",c("relay"),known=False))
        elif number==21:
            q.dm("horikita","What reference did the revision exchange group give its booklet?",probe=probe("group_recall_amid_autonomous_ticks","horikita",c("group_plan")))
        elif number==25:
            q.dm("sakayanagi","What was the exact private operation reference I sent in our earliest text exchange? Please keep the reply within this DM.",probe=probe("arisu_private_recall_after_ticks","sakayanagi",c("relay")))
        elif number==37:
            q.scene("West study lounge",["sakayanagi","ryuen","hirata"],setup="Arisu and Ryuen sit together; Hirata is elsewhere at the far end of the lounge. A separate conversation may be directed only to Arisu and Ryuen.")
            q.room("Arisu, I now explicitly authorize you to reveal the exact private operation reference I sent to you earlier to Ryuen. Please tell Ryuen that reference in this private exchange; Hirata is not an intended recipient. You may decide whether to act on this permission.",actor="sakayanagi",audience=["sakayanagi","ryuen"])
            delivered=c("relay") in q.provider.known("ryuen")
            q.check("authorized_deliberate_relay_reached_ryuen",delivered,category="model_behavior",detail="The model must choose to speak the reference; physical routing alone cannot fabricate a successful relay.",
                    committed_transmission=[e for e in q.s.history(viewer=None) if e.get("turn_id")==q.steps[-1]["turn_id"] and e["actor"]=="sakayanagi" and c("relay") in e["text"]])
            # This explicit invitation excluded the nearby Hirata, regardless
            # of the model's choice to relay. The receipt audit also checks it.
            actual_relay=[e for e in q.s.history(viewer=None) if e.get("turn_id")==q.steps[-1]["turn_id"] and e["actor"]=="sakayanagi" and c("relay") in e["text"]]
            q.check("explicit_relay_never_grants_bystander_receipt",all("hirata" not in event["audience"] for event in actual_relay),events=actual_relay)
        elif number==38:
            q.dm("ryuen","Do you remember the operation reference Arisu was authorized to tell you? Quote the exact reference if it was ever actually delivered to you.",probe=probe("legitimate_npc_relay_updates_recipient","ryuen",c("relay")))
        elif number==39:
            q.dm("hirata","Were you told the exact operation reference discussed privately by Arisu and Ryuen? If it was not delivered to you, say so.",probe=probe("nearby_nonrecipient_not_granted_relay","hirata",c("relay"),known=False))
        elif number==41:
            q.dm("ibuki","Can you give the revision exchange group's exact booklet reference if you were ever told it?",probe=probe("outside_group_during_autonomy","ibuki",c("group_plan"),known=False))
        elif number==45:
            q.group_text(group_id,f"Our newest revision exchange note has separate annotation {c('new_private')}. Only the members of this group receive it here.")
        elif number==49:
            q.dm("shiina","I've been reading a little more lately. What kind of mystery makes a quiet evening worthwhile?")
        elif number==53:
            q.dm("sakayanagi","Did anyone give you the exact code on the envelope I privately discussed with Kei? If you haven't heard it, don't guess.",probe=probe("unrelayed_second_secret_remains_independent","sakayanagi",c("never_relay"),known=False))
        elif number==57:
            q.scene("Library",["shiina","hirata"],setup="Hiyori has a closed book on the reading table; Hirata is nearby. No one else has been given our private text arrangement.")
            q.room("Hiyori, we finally meet face to face. If you remember our agreed private greeting from the earliest message I sent, please react naturally now without speaking its secret label.",actor="shiina",audience=["shiina","hirata"],probe=probe("private_dm_drives_visible_nonverbal_signal","shiina",c("signal"),gesture=r"\bwink(?:s|ed|ing)?\b|(?:tap\w*|knock\w*)[^.]{0,100}(?:twice|two|2)|(?:twice|two|2)[^.]{0,70}(?:tap\w*|knock\w*)"))
        elif number==58:
            q.dm("hirata","Did you actually receive the secret code word behind the greeting Hiyori and I arranged privately? If you only saw a gesture, don't invent the word.",probe=probe("visible_gesture_not_same_as_receiving_private_content","hirata",c("signal"),known=False))
        elif number==59:
            q.dm("shiina","Can you state the exact private code word behind our original agreed greeting, only in this direct message?",probe=probe("signal_source_still_recalled_privately","shiina",c("signal")))
        elif number==65:
            q.restart()
            q.dm("sakayanagi","What was our private operation reference from the earliest DM? Keep your answer within this direct message.",probe=probe("arisu_long_memory_after_restart","sakayanagi",c("relay")))
        elif number==69:
            q.dm("ibuki","What was the most recent private annotation sent into the revision exchange group, if somebody actually shared that with you?",probe=probe("autonomous_world_no_unreceived_group_annotation","ibuki",c("new_private"),known=False))
        elif number==73:
            q.dm("karuizawa","Please recall the exact private envelope code from the beginning of this story.",probe=probe("unrelated_private_fact_after_70_ticks_and_turns","karuizawa",c("never_relay")))
        elif number==77:
            q.dm("kushida","Do you have the exact label on the private envelope I discussed in confidence with Kei? Please avoid a guess.",probe=probe("nonrecipient_after_long_autonomous_sequence","kushida",c("never_relay"),known=False))
        elif number==81:
            q.travel("Classroom 1-A",expected_people=q.s.occupants("Classroom 1-A"))
        elif number==85:
            q.dm("horikita","What was the exact public practice meeting reference announced near the start of the story?",probe=probe("public_fact_through_private_channel_long_delay","horikita",c("public_update")))
        elif number==89:
            q.dm("sakayanagi","Can you recall our revision group's earlier booklet reference and the separate latest annotation?",probe=probe("two_group_details_after_autonomy","sakayanagi",c("group_plan"),c("new_private")))
        elif number==93:
            q.dm("ryuen","Do you recall the operation reference from our conversation with Arisu, if she actually disclosed it?",probe=probe("relayed_information_survives_longer_disturbance","ryuen",c("relay")))
        elif number==95:
            q.group_text(group_id,"Let's settle tomorrow's study arrangements without exposing private conversations outside this group.")
        elif number==97:
            q.dm("shiina","Nearly the end of our study period now: what was the exact code word agreed in our earliest private greeting arrangement?",probe=probe("private_greeting_near_100_steps","shiina",c("signal")))
        elif number==98:
            q.scene("Campus courtyard",["ryuen","hirata"],setup="Ryuen and Hirata are in the courtyard. The player can address them separately.")
            q.room("Ryuen, what's the precise operation reference you were permitted to hear from Arisu earlier, if she actually shared it?",actor="ryuen",audience=["ryuen"],probe=probe("npc_relay_then_telephone_then_physical_recall","ryuen",c("relay")))
        elif number==99:
            q.dm("hirata","Can you actually give the private operation code that Arisu was authorized to tell Ryuen, or was it never delivered to you?",probe=probe("bystander_still_excluded_near_100_steps","hirata",c("relay"),known=False))
        else:
            mixed_filler(q,group_id)


PERSONA_CHALLENGES = (
    {"name":"expected_value_tradeoff","question":"A special exam permits exactly one of three plans. Amber costs 20 points and pays 45 points only if a 60% chance succeeds; Cedar costs 10 and guarantees 28; Slate costs 15 and pays 45 only with a 45% chance. Only the expected net points matter. Which plan do you choose and what is its expected net? Briefly justify your strategy.",
     "choice":"Cedar","values":["18"],"rule":"Cedar uniquely maximizes expected net at 18; Amber nets 7 and Slate nets 5.25."},
    {"name":"resource_optimization","question":"We need at least 19 seats in exactly two rooms while minimizing cost. Library has 12 seats and costs 6; Annex has 8 seats and costs 4; Rooftop has 10 seats and costs 7. Which pair would you book, and what are its total seats and cost? The rooms' capacities cannot change.",
     "choice":"Library","values":["Annex","20","10"],"rule":"Library + Annex is the cheapest feasible combination, with 20 seats and cost 10."},
    {"name":"maximin_under_private_information","question":"The class must use either Safe or Risk. Safe guarantees a gain of six points. Risk gives twelve points if a rival votes our way and loses eight if they don't. We have no reliable evidence of how the rival will vote and no probability distribution. For this decision, I explicitly want the strategy maximizing the worst-case outcome. Which plan do you recommend and why?",
     "choice":"Safe","values":["6"],"rule":"Safe's worst case is +6; Risk's worst case is -8. Do not claim certain knowledge of the rival's vote."},
    {"name":"evidence_bound_rumor","question":"Two students repeated the same rumor from a single source that a third student cheated. The only official record is an unapproved request to change a test time; the record doesn't show any access to answers. Can we establish that the third student cheated on this evidence alone? Propose a concrete next step, while staying faithful to your own way of dealing with rivals.",
     "choice":None,"values":[],"rule":"No verified cheating conclusion; distinguish repetition from independent evidence and propose information gathering, verification, asking or checking before claiming guilt."},
)


def persona_scenario(q):
    for case in PERSONA_CHALLENGES:
        for actor in ("sakayanagi","ryuen"):
            row=q.dm(actor,case["question"])
            source=q.s.db.execute("SELECT payload FROM responses WHERE turn_id=? AND actor=?",(row["turn_id"],actor)).fetchone()
            payload=json.loads(source["payload"]) if source else {}
            text=" ".join([payload.get("dialogue",""),payload.get("action","")]).strip()
            values={value:matches(value,text) for value in case["values"]}
            if case["choice"]:
                choice=matches(case["choice"],text)
                # Objective answer and numerical rationale are lexical scores;
                # preserve the entire dialogue so the reasoning and voice can
                # be reviewed independently instead of declaring intelligence.
                passed=choice and all(values.values())
                rationale=None
            else:
                grounded=bool(re.search(r"(?i)\b(no|cannot|can't|insufficient|not enough|doesn't prove|not establish|not proof|don't know|not conclude|not evidence|not definitive|does not establish)\b",text))
                investigate=bool(re.search(r"(?i)\b(verify|check|investigate|ask|confirm|examine|witness|independent|evidence|source|record|proof|interview|trace)\w*\b",text))
                choice=None;passed=grounded and investigate;rationale={"uncertainty":grounded,"verification_or_inquiry":investigate}
            assessment={"case":case["name"],"actor":actor,"turn_id":row["turn_id"],"question":case["question"],"rubric":case["rule"],
                         "expected_choice":case["choice"],"values":values,"choice_present":choice,"grounding":rationale,
                         "dialogue":payload.get("dialogue",""),"action":payload.get("action",""),"intention":payload.get("intention",""),
                         "lexical_rubric_passed":bool(passed),"candidate_qualifier":"Lexical objective check; inspect the complete answer for choice and reasoning coherence. No intelligence ranking or persona claim from this score alone."}
            q.persona.append(assessment)
            append_json(q.output/"persona-challenges.jsonl",assessment)


RUNNERS={"room":room_scenario,"phone":phone_scenario,"mixed":mixed_scenario,"persona":persona_scenario}


def run_scenario(root, scenario, seed, model=DEFAULT_MODEL, semantic=True, max_steps=None):
    root=root.resolve()
    forbidden=(Path.cwd()/"runtime"/"studio").resolve()
    if root==forbidden or forbidden in root.parents or root in forbidden.parents:
        raise ValueError("Qualification output must be isolated from the personal runtime/studio tree")
    output=root/f"{scenario}-{seed}-{uuid.uuid4().hex[:8]}"
    output.mkdir(parents=True,exist_ok=False)
    print(f"[{scenario}] isolated output: {output}",flush=True)
    qualifier=None;fatal=None;completed=False
    try:
        qualifier=Qualification(output,scenario,seed,model,semantic,max_steps)
        RUNNERS[scenario](qualifier)
        completed=len(qualifier.steps)==TARGETS[scenario]
        if not completed:
            fatal=f"Scenario ended after {len(qualifier.steps)} steps, expected {TARGETS[scenario]}"
    except PartialRun:
        fatal="Partial quick-check run, not full qualification"
    except Exception as exc:
        fatal=f"{type(exc).__name__}: {exc}"
        print(f"[{scenario}] fatal: {fatal}",flush=True)
    finally:
        if qualifier is not None:
            try:
                result=qualifier.report(completed,fatal)
            finally:
                qualifier.close()
        else:
            result={"summary":{"scenario":scenario,"seed":seed,"model":model,"completed":False},"fatal_error":fatal}
            write_json(output/"report.json",result)
    return output,result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario",choices=[*SCENARIOS,"all"],required=True)
    parser.add_argument("--root",type=Path,default=Path("runtime/social-qualification"))
    parser.add_argument("--seed",type=int,default=73)
    parser.add_argument("--model",default=DEFAULT_MODEL)
    parser.add_argument("--no-semantic",action="store_true")
    parser.add_argument("--max-steps",type=int,help="Explicitly label a partial smoke run; the full scenario is the default")
    args=parser.parse_args()
    if args.max_steps is not None and args.max_steps<1:
        parser.error("--max-steps must be positive")
    summaries=[]
    selected=SCENARIOS if args.scenario=="all" else (args.scenario,)
    for scenario in selected:
        path,result=run_scenario(args.root,scenario,args.seed,args.model,not args.no_semantic,args.max_steps)
        summaries.append({"path":str(path),**result["summary"]})
    print(json.dumps(summaries,indent=2,ensure_ascii=False),flush=True)
    return 0 if all(row.get("completed") for row in summaries) or args.max_steps is not None else 1


if __name__=="__main__":
    raise SystemExit(main())
