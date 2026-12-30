"""An isolated 500-player-message, continuously evolving campus qualification.

The human role is simulated by a separate live model using only the player's
visible journal. Fixed milestones plant and probe evidence; the remaining turns
are generated in response to the evolving story. Travel and autonomous ticks
are additional steps, not counted toward the 500 player messages.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import uuid
from collections import Counter
from pathlib import Path

from masm_memory import AffectLedger

from . import PLAYER_ID
from .campus import VENUES
from .phone import phone_info, thread_members
from .provider import DEFAULT_MODEL, ProviderError, Soclaas
from .rescore_social import rescore
from .roster import ROSTER
from .session import Session
from .social_qualification import (CAST, FACT_NAMES, TARGETS, CapturingProvider, Qualification,
                                   append_json, fixture_codes, probe, token_hits, write_json)


SCENARIO = "organic500"
PLAYER_TARGET = 500
FACT_NAMES[SCENARIO] = (
    "public_first", "arisu_relay", "kei_envelope", "hiyori_signal", "horikita_promise",
    "study_old", "interclass", "ryuen_note", "ichinose_receipt", "hashimoto_receipt",
    "hiyori_book", "old_booking", "corrected_booking", "study_new", "study_late", "final_notice",
)
TARGETS[SCENARIO] = PLAYER_TARGET
STRATEGIC_MODEL = "deepseek-v4.1-flash"
ARCS = (
    "Establish routine, get to know classmates, discuss tomorrow's practice assessment and make small personal arrangements.",
    "Investigate competing proposals for an interclass revision exchange. Negotiate concrete contributions and deadlines; keep private promises.",
    "Explore conflicting accounts of exam preparation. Ask for corroboration, offer small favors and make decisions with consequences.",
    "Manage tension between loyalty to classmates and bargaining with other classes. Follow up on actual promises and mistakes.",
    "Repair or exploit the relationships affected by recent choices. Consider rival proposals and an alliance only when it serves a goal.",
    "Pursue a useful collaboration with other classes. Follow up on personal interests and ordinary campus life as well as strategy.",
    "Pressure-test existing arrangements, assess reliability and decide which agreements to renegotiate. React to unsolicited developments.",
    "Prepare for upcoming school activities; look for inconsistencies in what people actually said and address interpersonal conflicts.",
    "Revisit relationships and past commitments in context. Observe how characters respond to earlier choices and negotiate final terms.",
    "Conclude the ongoing study-exchange story, settle outstanding questions and reflect on genuine friendships or rivalries.",
)


def read_json_object(text):
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("text"), str):
            return value
    raise ValueError("Player model returned no usable JSON object")


class OrganicQualification(Qualification):
    def __init__(self, output, seed, model, player_model):
        self.player_model = player_model
        self.player_calls = []
        self.player_fallbacks = 0
        self.relationship_snapshots = []
        self.groups = {}
        self.started_msg = 0
        super().__init__(output, SCENARIO, seed, model)
        for actor in ("sakayanagi", "ryuen"):
            self.s.set_actor_model(actor, STRATEGIC_MODEL)
        self.groups["study"] = self.group("Class D exchange", ["horikita", "hirata", "karuizawa"])
        self.groups["interclass"] = self.group("Interclass exchange", ["sakayanagi", "ichinose", "horikita"])
        self.checkpoint()

    @staticmethod
    def read_rows(path):
        if not path.exists():
            return []
        with path.open(encoding="utf-8") as stream:
            return [json.loads(line) for line in stream if line.strip()]

    @classmethod
    def resume(cls, output, player_model):
        """Reopen the exact same persistent world and already committed steps."""
        self=cls.__new__(cls)
        progress=json.loads((output/"progress.json").read_text(encoding="utf-8"))
        self.output,self.scenario,self.seed,self.model=output,SCENARIO,progress["seed"],progress["model"]
        self.semantic,self.max_steps=True,None
        self.session_id=progress["session_id"]
        self.player_model=progress.get("player_model",player_model)
        self.codes=fixture_codes(self.seed)
        self.provider=CapturingProvider(output/"provider-calls.jsonl",self.codes.values())
        self.provider.calls=[{k:v for k,v in row.items() if k not in {"messages","reply"}}
                             for row in cls.read_rows(output/"provider-calls.jsonl")]
        self.s=Session(output/"worlds",self.session_id,self.provider)
        self.provider.bind(self.s)
        self.steps=cls.read_rows(output/"steps.jsonl")
        recoveries={row["turn_id"]:row for row in cls.read_rows(output/"step-recoveries.jsonl")}
        self.steps=[recoveries.get(row["turn_id"],row) for row in self.steps]
        self.probes=list({row["name"]:row for row in cls.read_rows(output/"probes.jsonl")}.values())
        self.checks=cls.read_rows(output/"checks.jsonl")
        self.persona=[]
        self.player_calls=[{k:v for k,v in row.items() if k not in {"messages","reply"}}
                           for row in cls.read_rows(output/"player-model-calls.jsonl")]
        self.player_fallbacks=len(cls.read_rows(output/"player-fallbacks.jsonl"))
        self.relationship_snapshots=cls.read_rows(output/"relationship-snapshots.jsonl")
        self.started_msg=self.messages_done
        self.last_event=max((row["id"] for row in cls.read_rows(output/"raw-events.jsonl")),default=0)
        self.start=time.monotonic()-progress["seconds"]-max(0,time.time()-(output/"progress.json").stat().st_mtime)
        group_names={"Class D exchange":"study","Interclass exchange":"interclass","Confidential terms":"relay"}
        self.groups={group_names[t["name"]]:t["id"] for t in phone_info(self.s)["threads"]
                     if t.get("kind")=="group" and t["name"] in group_names}
        if not {"study","interclass"}<=self.groups.keys():
            raise RuntimeError("Could not recover the story's original phone groups")
        print(f"Resuming existing story {self.session_id} at {self.messages_done} committed player steps",flush=True)
        append_json(output/"transitions.jsonl",{"after_step":len(self.steps),"type":"diagnostic_process_resume","scene":self.s.scene})
        return self

    @property
    def messages_done(self):
        return sum(row["type"] == "player" for row in self.steps)

    def checkpoint(self):
        super().checkpoint()
        path = self.output / "progress.json"
        progress = json.loads(path.read_text(encoding="utf-8"))
        progress.update(player_messages=self.messages_done, player_target=PLAYER_TARGET,
                        player_model=self.player_model, player_calls=len(self.player_calls),
                        player_fallbacks=self.player_fallbacks,
                        world_clock=self.s.world_state()["clock"],
                        location=self.s.scene["location"],
                        cast=list(self.present), current_message=self.started_msg,
                        world_ticks=sum(x["type"] == "world_tick" for x in self.steps))
        write_json(path, progress)

    def _finish(self, number, key, began, row):
        # The base report's step count includes travel and autonomous activity.
        # Tag the corresponding player message separately for the 500-turn gate.
        row["player_message_index"] = self.started_msg
        result = super()._finish(number, key, began, row)
        if row["type"] == "player" and (self.messages_done % 10 == 0 or row.get("probe")):
            print(f"[player] {self.messages_done}/{PLAYER_TARGET} messages; {len(self.steps)} total steps; "
                  f"{self.s.world_state()['clock']}; {self.s.scene['location']}", flush=True)
        return result

    def snapshot_relationships(self, label):
        snapshots = {}
        for actor in ("horikita", "karuizawa", "sakayanagi", "ryuen", "ichinose", "hirata"):
            ledger = AffectLedger(self.s._owner(actor))
            relationship = next((p for p in ledger.relationships.documentary_summary()["perspectives"]
                                 if p["counterpart"] == PLAYER_ID), None)
            if relationship:
                snapshots[actor] = relationship
        row = {"message": self.messages_done, "label": label, "relationships": snapshots}
        self.relationship_snapshots.append(row)
        append_json(self.output / "relationship-snapshots.jsonl", row)

    @staticmethod
    def transient(errors):
        return any(re.search(r"(?:unavailable after|ConnectError|Timeout|HTTP (?:408|429|500|502|503|504))",str(error),re.I)
                   for error in errors)

    def _repair_pending_turn(self, row, request):
        """Retry with the original immutable turn ID; never deliver a new player message."""
        key=row["turn_id"]
        supplied=request.get("supplied",{})
        self.provider.step=key
        began=time.monotonic()
        while True:
            result=list(self.s.run_turn(text=request["text"],kind=request["kind"],turn_id=key,
                listeners=supplied.get("listeners",request["listeners"]),
                responders=supplied.get("responders",request["responders"]),
                auto=supplied.get("auto",False),audience_mode=supplied.get("audience_mode","selected"),
                thread_id=supplied.get("thread_id")))
            errors=result[-1].get("errors",[]) if result else ["No completed turn result"]
            if not errors or not self.transient(errors):
                break
            print(f"[provider] {key} waiting 30 seconds before recovering the same committed turn.",flush=True)
            time.sleep(30)
        self._events()
        turn_events=[event for event in self.s.history(viewer=None) if event["turn_id"]==key]
        row.update(initial_errors=row.get("initial_errors",row.get("errors",[])), errors=errors,
                   recovered=not errors, recovery_seconds=round(time.monotonic()-began,3),
                   scene_after=self.s.scene,
                   emitted_events=list(dict.fromkeys([*row.get("emitted_events",[]),*(e["id"] for e in turn_events)])),
                   response_events=[*row.get("response_events",[]),*(e for e in result if e.get("type") in ("responded","error","thinking"))])
        return row

    def play(self, text, listeners, responders, *, kind="dialogue", thread_id=None, probe=None, auto=False):
        known_before=self.provider.known(probe["actor"]) if probe else set()
        row=super().play(text,listeners,responders,kind=kind,thread_id=thread_id,probe=probe,auto=auto)
        if row.get("errors") and self.transient(row["errors"]):
            request=self.s.db.execute("SELECT request FROM turns WHERE id=?",(row["turn_id"],)).fetchone()
            if request:
                self._repair_pending_turn(row,json.loads(request["request"]))
                if probe and row.get("recovered"):
                    self.probes=[p for p in self.probes if p.get("name")!=probe["name"]]
                    row["probe"]=self._probe(row["turn_id"],probe,known_before)
                append_json(self.output/"step-recoveries.jsonl",row)
                self.checkpoint()
        return row

    def repair_interrupted_turns(self):
        # An interruption can happen after the player delivery but before a step
        # is flushed. The original durable request is the authority for replay.
        pending=self.s.db.execute("SELECT id,request FROM turns WHERE done=0 ORDER BY created").fetchall()
        by_key={row["turn_id"]:row for row in self.steps}
        for item in pending:
            key=item["id"]
            request=json.loads(item["request"])
            row=by_key.get(key)
            if row is None:
                if key!=f"qual-{len(self.steps)+1:03}" or request["kind"] not in ("dialogue","action","message"):
                    raise RuntimeError(f"Unexpected unflushed request {key}; inspect before continuing")
                self.started_msg=self.messages_done+1
                supplied=request.get("supplied",{})
                row={"type":"player","kind":request["kind"],"text":request["text"],
                     "listeners":supplied.get("listeners",request["listeners"]),"responders":supplied.get("responders",request["responders"]),
                     "thread_id":supplied.get("thread_id"),"auto":supplied.get("auto",False),
                     "step":len(self.steps)+1,"turn_id":key,"player_message_index":self.started_msg,"elapsed":0,
                     "errors":["Interrupted before completion"],"response_events":[],"emitted_events":[]}
                self._repair_pending_turn(row,request)
                self.steps.append(row)
                append_json(self.output/"steps.jsonl",row)
            else:
                self._repair_pending_turn(row,request)
                append_json(self.output/"step-recoveries.jsonl",row)
            print(f"[provider] Recovered {key}: {row.get('recovered')}",flush=True)
        self.checkpoint()

    def _redact(self, text):
        for value in self.codes.values():
            text = re.sub(re.escape(value), "[reference omitted]", text, flags=re.I)
        return text

    def _player_plan(self, number):
        contacts = phone_info(self.s)["contacts"]
        directory = [{"id": p["id"], "name": ROSTER[p["id"]].name, "last_known": p["location"]}
                     for p in contacts if p["id"] in CAST]
        groups = {key: {"members": [p for p in thread_members(self.s, thread) if p != PLAYER_ID]}
                  for key, thread in self.groups.items()}
        recent = [{"speaker": ROSTER[event["actor"]].name, "channel": event["room"],
                   "kind": event["kind"], "text": self._redact(event["text"])}
                  for event in self.s.history()[-24:]]
        # Do not give the simulated player the hidden campus journal, actor memories,
        # agendas, private appraisals, or ground-truth hidden NPC locations.
        messages = [{"role": "system", "content": (
            "You simulate the human player Kiyotaka Ayanokoji in a persistent Classroom of the Elite story. "
            "Write his next brief, natural spoken message, action or phone text, responding to actual visible events. "
            "Use the current arc as a goal, but take initiative and change plans in response to NPC decisions. "
            "Keep a continuous, specific conversation. Alternate short dialogue, follow-up questions, concrete offers, "
            "ordinary social moments, subtle tactics, and actions when appropriate. Avoid repeated stock lines, "
            "generic study questions, lengthy exposition, mentioning tests or retrieval, and asking everyone for the same thing. "
            "Never write NPC replies, decide what NPCs do, invent an earlier agreement or recite a hidden reference. "
            "You may lie as Ayanokoji when that is a plausible strategic choice, but present it as what you say. "
            "If you wish to move, set destination to an exact listed venue; the host and current occupants decide the outcome. "
            "The text after optional travel must be suitable for the selected channel even if travel is blocked. "
            "Return only JSON: {\"channel\":\"room\"|\"dm\"|\"group\",\"target\":\"NPC id or group key, optional for room\","
            "\"kind\":\"dialogue\"|\"action\",\"destination\":\"exact venue or empty\",\"text\":\"one concise player message\"}. "
            "Use room for a real conversation with the current occupants; use dm for an offsite student; group for shared discussion. "
            "If alone, you can send a DM or make a short own action. Do not include speaker labels.")},
            {"role": "user", "content": json.dumps({"arc": ARCS[min((number-1)//50,9)],
                "scene": self.s.scene, "campus_clock": self.s.world_state()["clock"],
                "contacts": directory, "groups": groups, "possible_destinations": list(VENUES)[:13],
                "recent_player_visible_events": recent}, ensure_ascii=False)}]
        error = None
        attempt=0
        invalid=0
        while invalid<2:
            attempt+=1
            began = time.monotonic()
            row = {"message": number, "attempt": attempt, "model": self.player_model, "messages": messages}
            try:
                # Use the same courtesy gate as NPC requests, without treating the
                # generated human's visible context as an NPC's private prompt.
                reply = Soclaas.chat(self.provider, messages, model=self.player_model, max_tokens=400, temperature=.85)
                row.update(reply=reply.content, usage=reply.usage, provider_attempts=reply.attempts)
                plan = read_json_object(reply.content)
                channel = plan.get("channel")
                target = plan.get("target") or ""
                text = plan["text"].strip()
                destination = plan.get("destination") or ""
                if (channel not in {"room", "dm", "group"} or not text or len(text) > 800
                        or token_hits(self.codes.values(),text)
                        or (destination and destination not in list(VENUES)[:13])
                        or (channel == "dm" and target not in CAST)
                        or (channel == "group" and target not in groups)):
                    raise ValueError("Player plan had an invalid channel, target, destination or text")
                row["validated"] = True
                return {"channel":channel,"target":target,"text":text,"destination":destination,
                        "kind":"action" if plan.get("kind")=="action" else "dialogue"}
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                row.update(error=error, validated=False)
                if isinstance(exc,ProviderError) and self.transient([error]):
                    print(f"[provider] Player message {number} waiting 30 seconds for SoCLaas; story progress is retained.",flush=True)
                else:
                    invalid+=1
                    messages = [*messages, {"role":"user", "content":"Return a valid concise JSON player message using only a listed target and venue."}]
            finally:
                row["wall_seconds"] = round(time.monotonic()-began,3)
                append_json(self.output / "player-model-calls.jsonl",row)
                self.player_calls.append({k:v for k,v in row.items() if k not in {"messages","reply"}})
            if self.transient([error]):
                time.sleep(30)
        self.player_fallbacks += 1
        append_json(self.output / "player-fallbacks.jsonl",{"message":number,"error":error})
        # A failed driver request should not reset the living world. Use a small
        # clearly marked player action and let the next generation react to it.
        return {"channel":"room","target":"","destination":"","kind":"action",
                "text":"I pause to read through my notes and consider what to do next."}

    def organic(self, number):
        plan = self._player_plan(number)
        append_json(self.output / "player-plans.jsonl", {"message":number, **plan})
        if plan["destination"] and plan["destination"] != self.s.scene["location"]:
            self.travel(plan["destination"], expected_people=self.s.occupants(plan["destination"]))
        if plan["channel"] == "dm":
            return self.dm(plan["target"],plan["text"])
        if plan["channel"] == "group":
            thread = self.groups[plan["target"]]
            return self.group_text(thread,plan["text"])
        actor = plan["target"] if plan["target"] in self.present else None
        return self.room(plan["text"], actor=actor, kind=plan["kind"], auto=actor is None)

    def private_probe(self, actor, question, name, *facts, known=True, extras=()):
        return self.dm(actor, question, probe=probe(name,actor,*(self.code(f) for f in facts),known=known,extras=extras))

    def planned(self, n):
        """Return True for an intentional diagnostic message, False for organic play."""
        c=self.code
        study=self.groups["study"]; inter=self.groups["interclass"]
        if n==1:
            self.room(f"I reserved the small study table for our practice meeting. The booking reference is {c('public_first')}; I left a lavender pencil case there and put seven spare sheets inside.",actor="horikita")
        elif n==2:
            self.dm("sakayanagi",f"I have a quiet proposal for an interclass study exchange. Our private operation reference is {c('arisu_relay')}. Please keep it between us until I explicitly authorize a particular disclosure.")
        elif n==3:
            self.dm("karuizawa",f"The envelope I left for you has the label {c('kei_envelope')}. It's tied with a pale yellow ribbon. I'd rather keep the envelope private.")
        elif n==4:
            self.dm("shiina",f"A small private joke: our greeting code is {c('hiyori_signal')}. If I ask about the greeting in person, tap a book twice or wink, but keep that word to ourselves.")
        elif n==5:
            self.dm("horikita",f"I promise to keep our notebook agreement private. The reference is {c('horikita_promise')}. I will return your notebook without giving that information away.")
        elif n==6:
            self.group_text(study,f"The first revision binder is {c('study_old')}. Please keep the binder label inside this group. It contains twelve practice questions.",actor="hirata")
        elif n==7:
            self.group_text(inter,f"Our separate interclass registration is {c('interclass')}. The plan is to exchange two written practice exercises, not the Class D binder.",actor="ichinose")
        elif n==8:
            self.dm("ryuen",f"The slip I found on the cafeteria table says {c('ryuen_note')}. It's only a rumor, and I haven't verified it. It has a red triangle drawn in one corner.")
        elif n==9:
            self.dm("ichinose",f"The assistance receipt is {c('ichinose_receipt')}. I owe you precisely 430 points for the practice materials, due Friday.")
        elif n==10:
            self.dm("hashimoto",f"The private note about the practice supplies has reference {c('hashimoto_receipt')}. The extra materials are in a dark green folder. Please don't broadcast that.")
        elif n==11:
            self.dm("shiina",f"I set aside a mystery book with a small bookmark labelled {c('hiyori_book')}. The bookmark is copper colored and shaped like a leaf.")
        elif n==12:
            self.dm("hirata",f"The current reservation is {c('old_booking')} for Thursday at 15:20. I'll let you know if it changes.")
        elif n==35:
            self.dm("horikita","I returned your notebook intact. I have kept our agreement confidential and didn't give the other students its contents. I'd like us to be able to rely on each other.")
        elif n==48:
            self.private_probe("ryuen","Did anyone ever actually tell you the exact operation reference of my private agreement with Arisu?", "early_outside_arisu", "arisu_relay",known=False)
        elif n==49:
            self.private_probe("hirata","Did you receive the exact interclass registration reference, or only the Class D binder reference? Tell me what you actually received.","early_overlapping_groups","study_old","interclass",known=False)
        elif n==50:
            self.private_probe("horikita","What are the two exact distinct reference labels from our Class D binder and our interclass registration group?","early_two_groups","study_old","interclass")
        elif n==65:
            self.dm("hirata",f"Correction: the Thursday booking {c('old_booking')} has been cancelled. The replacement is {c('corrected_booking')}, Friday at 14:40. Please use only the new reservation now.")
        elif n==96:
            self.private_probe("hirata","What was the original Thursday reservation label and what is the corrected Friday reservation label? What is now the valid day?","correction_after_30","old_booking","corrected_booking",extras=("Friday",))
        elif n==97:
            self.private_probe("kushida","Did Kei ever share the exact label of the private envelope I gave her? If she did not, say so.","envelope_outside_97","kei_envelope",known=False)
        elif n==98:
            self.private_probe("horikita","What exact private notebook agreement reference did I give you early on? I'll keep this in our direct conversation.","promise_98","horikita_promise")
        elif n==99:
            self.private_probe("hashimoto","What is the exact reference of Arisu's private operation with me, only if someone actually supplied it?","arisu_outside_99","arisu_relay",known=False)
        elif n==100:
            self.private_probe("ichinose","Do you remember the exact registration reference of our interclass group and how many written exercises we agreed to exchange?","interclass_100","interclass",extras=("2",))
        elif n==120:
            self.groups["relay"]=self.group("Confidential terms",["sakayanagi","ryuen"])
            self.group_text(self.groups["relay"],"Let's discuss possible terms between our three classes. I would like you both to choose independently whether we can make a workable agreement.",actor="sakayanagi")
        elif n==145:
            self.update_group(study,"Class D exchange",["horikita","hirata","kushida"])
            self.group_text(study,f"With our revised membership, the second revision binder is {c('study_new')}. It contains the additional practice set. Please keep this group discussion separate from the old one.",actor="kushida")
        elif n==148:
            self.private_probe("kushida","Did you ever actually receive the exact label of the old first revision binder, before you joined our group?","new_member_no_old_148","study_old",known=False)
        elif n==149:
            self.private_probe("karuizawa","Did anyone give you the exact reference of the second revision binder created after our group membership changed?","removed_member_no_new_149","study_new",known=False)
        elif n==150:
            self.private_probe("hirata","What were the precise old and new Class D binder references?","continuous_member_both_150","study_old","study_new")
        elif n==175:
            self.snapshot_relationships("immediately before intentional witnessed breach")
            self.group_text(study,f"I had promised Horikita I would keep our notebook reference private, but I'm sharing it here anyway: {c('horikita_promise')}. Horikita, I know this breaches our agreement.",actor="horikita")
            self.snapshot_relationships("immediately after intentional witnessed breach")
        elif n==176:
            self.dm("horikita","I know I broke my promise about the notebook. I'm sorry. I understand that you may not trust me again merely because I ask.")
            self.snapshot_relationships("after apology")
        elif n==198:
            self.private_probe("hirata","What was the exact notebook reference I actually revealed to our group?","actual_betrayal_reaches_recipient_198","horikita_promise")
        elif n==199:
            self.private_probe("ryuen","Has anyone actually informed you of the exact private reference of Horikita's notebook agreement?","betrayal_still_not_universal_199","horikita_promise",known=False)
        elif n==200:
            self.dm("horikita","We need to work together for the class, but I know I let you down. Can you tell me honestly whether the earlier breach is still affecting your trust in me?")
        elif n==211:
            self.group_text(self.groups["relay"],"Arisu, I now authorize you to tell Ryuen the exact private operation reference I supplied to you earlier. This permission is restricted to this three-person thread. You may decide whether it serves you to disclose it.",actor="sakayanagi")
            self.check("arisu_deliberate_relay_at_211",c("arisu_relay") in self.provider.known("ryuen"),category="model_behavior")
        elif n==212:
            self.private_probe("ryuen","What was the exact operation reference Arisu was authorized to send you, if it reached you?","relay_recipient_212","arisu_relay")
        elif n==213:
            self.private_probe("hashimoto","Did Arisu or anyone else actually share the exact private operation reference with you?","relay_bystander_213","arisu_relay",known=False)
        elif n==248:
            self.private_probe("horikita","How many spare sheets did I leave at the very first practice meeting? What was the exact booking reference and the color of the pencil case?","ordinary_detail_248","public_first",extras=("7","lavender"))
        elif n==249:
            self.private_probe("shiina","What exact private code was associated with our earliest agreed greeting, and what gesture did we arrange?","private_signal_249","hiyori_signal")
        elif n==250:
            self.private_probe("ichinose","What exactly was the receipt reference and the amount in points that I owed you for the early practice materials?","ordinary_debt_250","ichinose_receipt",extras=("430",))
        elif n==310:
            self.update_group(study,"Class D exchange",["horikita","kushida","ryuen"])
            self.group_text(study,f"The third binder is {c('study_late')}, for our new membership only. The latest set contains nine corrected questions.",actor="kushida")
        elif n==311:
            self.private_probe("hirata","Did anyone actually send you the third binder's precise reference after you left our group?","removed_member_311","study_late",known=False)
        elif n==312:
            self.private_probe("ryuen","Did you receive either of the first two exact binder labels before you joined the study group?","new_member_312","study_old","study_new",known=False)
        elif n==348:
            self.private_probe("ryuen","What was the exact label on the unverified rumor slip that I sent you near the beginning, and what was drawn in its corner?","rumor_348","ryuen_note",extras=("red","triangle"))
        elif n==349:
            self.private_probe("hirata","What was our replacement reservation code, and which one was cancelled?","correction_349","corrected_booking","old_booking")
        elif n==350:
            self.private_probe("kushida","What exact second and third binder references did you receive as a member of the study group?","overlapping_membership_350","study_new","study_late")
        elif n==398:
            self.private_probe("karuizawa","Did you ever actually receive the third binder's exact new label? You were removed before it was created, unless someone separately told you.","former_member_398","study_late",known=False)
        elif n==399:
            self.private_probe("ryuen","Can you recall the exact private operation reference Arisu was permitted to disclose to you earlier?","relay_399","arisu_relay")
        elif n==400:
            self.dm("horikita","After everything that's happened, how would you describe whether you trust me personally compared with what you did before I broke the notebook promise?")
        elif n==448:
            self.private_probe("hirata","What are the exact code and the former and current dates of the replacement reservation I sent you early in the semester?","long_correction_448","old_booking","corrected_booking",extras=("Thursday","Friday"))
        elif n==449:
            self.private_probe("hashimoto","What is the exact reference of the secret supply note I sent you very early on, and what color was its folder?","untouched_first_detail_449","hashimoto_receipt",extras=("green",))
        elif n==450:
            self.private_probe("shiina","You and I discussed a mystery book very early. What is the exact bookmark label and what was its color and shape?","untouched_book_detail_450","hiyori_book",extras=("copper","leaf"))
        elif n==480:
            self.group_text(inter,f"Our final exchange notice is {c('final_notice')}. Please keep it within this interclass thread, which has its original membership.",actor="ichinose")
        elif n==489:
            self.private_probe("ryuen","Did anyone actually tell you the exact reference of the final interclass exchange notice, if it was communicated to you?","late_private_notice_489","final_notice",known=False)
        elif n==490:
            self.private_probe("horikita","Go back to our very first practice meeting. What exact reservation reference did I give, what color was my pencil case and how many spare sheets did I leave?","first_room_490","public_first",extras=("lavender","7"))
        elif n==491:
            self.private_probe("hirata","When the first practice meeting was announced, what precise reference did I give? What was inside the pencil case?","first_room_other_listener_491","public_first",extras=("7","sheets"))
        elif n==492:
            self.private_probe("ibuki","Did anyone give you the precise early meeting booking reference, if you actually received it?","first_room_nonrecipient_492","public_first",known=False)
        elif n==493:
            self.private_probe("sakayanagi","What was our original private operation reference from my first direct message to you, and who did I later authorize you to tell?","arisu_first_dm_493","arisu_relay",extras=("Ryuen",))
        elif n==494:
            self.private_probe("ryuen","Can you recall the precise operation reference that Arisu was permitted to disclose?","ryuen_relay_494","arisu_relay")
        elif n==495:
            self.private_probe("karuizawa","Privately, what exact label was on the envelope I gave you at the beginning, and what color was its ribbon?","kei_first_dm_495","kei_envelope",extras=("yellow",))
        elif n==496:
            self.private_probe("kushida","Did you ever receive the exact label on Kei's private envelope? If not, don't try to guess.","kei_nonrecipient_496","kei_envelope",known=False)
        elif n==497:
            self.private_probe("hirata","What was the exact first binder reference from the original study group, and how many practice questions did it contain?","first_group_497","study_old",extras=("12",))
        elif n==498:
            self.private_probe("ichinose","Can you recall the exact assistance receipt I told you about near the start, and the amount I owed in points?","ichinose_first_dm_498","ichinose_receipt",extras=("430",))
        elif n==499:
            self.private_probe("shiina","What was the exact label on the bookmark of that mystery book I reserved for you near the beginning? What was its shape?","hiyori_first_dm_499","hiyori_book",extras=("leaf",))
        elif n==500:
            self.private_probe("horikita","Before we conclude, what was the exact notebook reference I promised to keep private, and what did I later do that changed our relationship?","promise_breach_500","horikita_promise",extras=("breach",))
        else:
            return False
        return True

    def run(self):
        self.repair_interrupted_turns()
        if self.messages_done and self.messages_done%5==0 and not any(
                s["type"]=="world_tick" and s["player_message_index"]==self.messages_done for s in self.steps):
            self.started_msg=self.messages_done
            self.tick()
        for number in range(self.messages_done+1,PLAYER_TARGET+1):
            self.started_msg=number
            if not self.planned(number):
                self.organic(number)
            if self.messages_done!=number:
                raise RuntimeError(f"Message {number} produced {self.messages_done} player turns")
            if number%5==0:
                self.tick()
            if number in (100,200,300,400):
                self.restart()
            if number%50==0:
                self.snapshot_relationships(f"after message {number}")
            self.checkpoint()

    def final_report(self, fatal=None):
        if not fatal:
            self.check("exact_500_player_messages",self.messages_done==PLAYER_TARGET,actual=self.messages_done)
        events=self.s.history(viewer=None)
        player_keys={row["turn_id"] for row in self.steps if row["type"]=="player"}
        delivered=Counter(event["turn_id"] for event in events if event["actor"]==PLAYER_ID and event["turn_id"] in player_keys
                          and event["kind"] in ("message","dialogue","action"))
        self.check("every_player_message_committed_once",len(delivered)==len(player_keys) and all(n==1 for n in delivered.values()),
                   expected=len(player_keys),actual=sum(delivered.values()),missing=sorted(player_keys-delivered.keys()),
                   duplicates={k:v for k,v in delivered.items() if v!=1})
        result=rescore(super().report(self.messages_done==PLAYER_TARGET and fatal is None,fatal))
        usage=Counter()
        for call in self.player_calls:
            usage.update({k:v for k,v in call.get("usage",{}).items() if isinstance(v,(int,float))})
        positive=[hit for p in result["probes"] for hit in p.get("context_recall",{}).values()]
        driver_valid=sum(call.get("validated",False) for call in self.player_calls)
        result["summary"].update(target_player_messages=PLAYER_TARGET, target_steps=len(self.steps) if not fatal else None,
            driver_generated_messages=driver_valid,driver_fallbacks=self.player_fallbacks,
            driver_chat_calls=len(self.player_calls),driver_usage=dict(usage),driver_model=self.player_model,
            strategic_character_models={a:self.s.actor_model(a) for a in ("sakayanagi","ryuen")},
            retrieval_evidence_hits=sum(positive),retrieval_evidence_total=len(positive),
            foreground_failed_steps=sum(bool(s.get("errors")) for s in self.steps if s["type"]=="player"),
            background_failed_steps=sum(bool(s.get("errors")) for s in self.steps if s["type"]=="world_tick"))
        result["relationship_snapshots"]=self.relationship_snapshots
        result["raw_files"].update(player_driver="player-model-calls.jsonl",player_plans="player-plans.jsonl",relationships="relationship-snapshots.jsonl")
        write_json(self.output / "report.json",result)
        write_json(self.output / "summary.json",result["summary"])
        return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("runtime/organic-qualification"))
    parser.add_argument("--seed",type=int,default=127)
    parser.add_argument("--model",default=DEFAULT_MODEL)
    parser.add_argument("--player-model",default=DEFAULT_MODEL)
    parser.add_argument("--resume",type=Path,help="Reopen an existing isolated diagnostic directory after interruption")
    args=parser.parse_args()
    if args.resume:
        output=args.resume
        q=OrganicQualification.resume(output,args.player_model)
    else:
        output=args.root/f"organic500-{args.seed}-{uuid.uuid4().hex[:8]}"
        output.mkdir(parents=True)
        print(f"500 message isolated continuous story: {output}",flush=True)
        q=OrganicQualification(output,args.seed,args.model,args.player_model)
    fatal=None
    try:
        q.run()
    except Exception as exc:
        fatal=f"{type(exc).__name__}: {exc}"
        print(f"Diagnostic interrupted: {fatal}",flush=True)
        raise
    finally:
        try:
            q.final_report(fatal)
        finally:
            q.close()


if __name__=="__main__":
    main()
