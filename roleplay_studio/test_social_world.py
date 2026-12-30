from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from .autonomy import WorldEngine
from .campus import travel_intent
from .phone import create_group, update_group, phone_info
from .provider import ProviderError, Reply
from .session import Session, make_scene
from masm_memory import AffectLedger


class SocialProvider:
    def __init__(self):
        self.prompts=[]
        self.models=[]
        self.response=None

    def embed(self,texts):return [[1.,0.] for _ in texts],0.,1

    def chat(self,messages,**kwargs):
        self.prompts.append(messages)
        self.models.append(kwargs.get("model"))
        system=messages[0]["content"]
        if system.startswith("You are a host-only privacy reviewer"):
            incoming=json.loads(messages[1]["content"])
            revealed=[source["source_id"] for source in incoming["private_receipts"] if "QUARTZ-9183" in source["text"] and "QUARTZ-9183" in incoming["candidate_visible_text"]]
            declared={source["source_id"] for source in incoming["declared_disclosures"]}
            data={"revealed_source_ids":revealed,"blocked_source_ids":[value for value in revealed if value not in declared]}
        elif self.response:
            data=self.response(messages)
        else:
            data={"decision":"speak","dialogue":"Understood.","action":"","intention":""}
        return Reply(json.dumps(data),{},0.)


class SocialWorldTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.provider=SocialProvider()
        self.session=Session(self.root,"c"*32,self.provider)
        self.session.initialize(title="Private qualification",scene=make_scene(present=["horikita","hirata","kushida"]),
                                world_cast=["horikita","hirata","kushida","sakayanagi","hashimoto","ryuen","shiina"],world_time="15:30")

    def tearDown(self):
        self.session.close();self.temp.cleanup()

    def send(self,key,text,listeners=(),responders=(),**kwargs):
        return list(self.session.run_turn(text=text,listeners=list(listeners),responders=list(responders),turn_id=key,**kwargs))

    def context(self,actor,query):return self.session.debug_context(actor,query)["context"]

    def test_phone_group_membership_and_location_isolation(self):
        s=self.session
        self.send("dm1","The private code is QUARTZ-9183.",kind="message",thread_id="dm:sakayanagi",auto=True)
        self.assertIn("QUARTZ-9183",self.context("sakayanagi","code"))
        self.assertNotIn("QUARTZ-9183",self.context("horikita","code"))
        self.assertEqual(s.scene["present"],["horikita","hirata","kushida"])
        group=create_group(s,"Study",["sakayanagi","horikita"]);thread=group["id"]
        self.send("old","Old group note MARSH-193.",["ryuen"],[],kind="message",thread_id=thread)
        update_group(s,thread,"Study",["sakayanagi","ryuen"])
        self.send("new","New group note SAGE-874.",kind="message",thread_id=thread)
        self.assertIn("MARSH-193",self.context("horikita","note"))
        self.assertNotIn("SAGE-874",self.context("horikita","note"))
        self.assertNotIn("MARSH-193",self.context("ryuen","note"))
        self.assertIn("SAGE-874",self.context("ryuen","note"))
        old=next(e for e in s.history() if e["turn_id"]=="old")
        self.assertEqual(set(old["audience"]),{"ayanokoji","horikita","sakayanagi"})
        self.assertEqual(old["thread_id"],thread)
        contact=next(c for c in phone_info(s)["contacts"] if c["id"]=="sakayanagi")
        self.assertFalse(contact["location_known"])

    def test_remote_silence_and_own_location_context(self):
        s=self.session
        with s.lock:
            s._set_location("sakayanagi","Library")
            s._set_location("hashimoto","Gymnasium")
        self.provider.response=lambda _: {"decision":"silent","dialogue":"","action":"","intention":"Finish studying first."}
        self.send("unanswered","I will wait for your answer.",kind="message",thread_id="dm:sakayanagi",auto=True)
        prompt=next(messages[0]["content"] for messages in self.provider.prompts if messages[0]["content"].startswith("You are Arisu"))
        self.assertIn("Your own present location: Library",prompt)
        self.assertNotIn("Gymnasium",prompt)
        self.assertIn("does not oblige you to respond",prompt)
        events=[event for event in s.history() if event["turn_id"]=="unanswered"]
        self.assertEqual([event["actor"] for event in events],["ayanokoji"])
        self.assertIn("I will wait for your answer",self.context("sakayanagi","wait"))
        self.assertFalse(next(c for c in phone_info(s)["contacts"] if c["id"]=="sakayanagi")["location_known"])

    def test_foreground_departures_change_subsequent_reply_audience(self):
        s=self.session
        def respond(messages):
            system=messages[0]["content"]
            if system.startswith("You are Kikyo"):
                return {"decision":"speak","dialogue":"I'll go ahead to the Library.","action":"Shoulders her bag.","room_move":"depart","destination":"Library"}
            if system.startswith("You are Yosuke"):
                return {"decision":"speak","dialogue":"I'll see you later at the Library.","action":"Walks out of the classroom door."}
            return {"decision":"speak","dialogue":"We can now speak privately.","action":"","room_move":"stay"}
        self.provider.response=respond
        result=self.send("leave","Kushida and Hirata, go on to the library. I'll wait here.",s.scene["present"],["kushida","hirata","horikita"])
        self.assertEqual(s.scene["present"],["horikita"])
        self.assertEqual(s.npc_location("kushida"),"Library")
        self.assertEqual(s.npc_location("hirata"),"Library")
        events=[e for e in s.history() if e["turn_id"]=="leave"]
        hirata=next(e for e in events if e["actor"]=="hirata" and e["kind"]=="dialogue")
        horikita=next(e for e in events if e["actor"]=="horikita" and e["kind"]=="dialogue")
        self.assertNotIn("kushida",hirata["audience"])
        self.assertEqual(set(horikita["audience"]),{"ayanokoji","horikita"})
        self.assertEqual(sum(e.get("event",{}).get("text")=="Leaves the room." for e in result),2)
        self.send("private_after","The new private note is QUARTZ-9183.",["horikita"],[])
        self.assertNotIn("QUARTZ-9183",self.context("kushida","note"))
        self.assertNotIn("QUARTZ-9183",self.context("hirata","note"))

    def test_retry_keeps_departure_idempotent_and_unknown_location(self):
        s=self.session; attempts=[]
        def respond(messages):
            if messages[0]["content"].startswith("You are Kikyo"):
                return {"decision":"silent","action":"Walks out of the classroom door.","dialogue":""}
            attempts.append(1)
            if len(attempts)==1:raise ProviderError("temporary provider failure")
            return {"decision":"speak","dialogue":"We can talk now.","action":""}
        self.provider.response=respond
        listeners=list(s.scene["present"])
        first=self.send("depart-retry","I'll wait here.",listeners,["kushida","horikita"],kind="action")
        self.assertTrue(first[-1]["errors"])
        self.assertIsNone(s.npc_location("kushida"))
        self.assertNotIn("kushida",s.scene["present"])
        self.assertFalse(s.travel(text="I'll wait here.",listeners=listeners,turn_id="depart-retry")["recognized"])
        second=self.send("depart-retry","I'll wait here.",listeners,["kushida","horikita"],kind="action")
        self.assertFalse(second[-1]["errors"])
        self.assertEqual(sum(e["key"]=="turn:depart-retry:kushida:travel:departure" for e in s.history()),1)
        reply=next(e for e in s.history() if e["key"]=="turn:depart-retry:horikita:dialogue")
        self.assertNotIn("kushida",reply["audience"])

    def test_plural_auto_selection_and_explicit_invocation(self):
        s=self.session;cast=s.scene["present"]
        self.assertEqual(set(s._auto_responders("Hey all! How were the classes?",cast)),set(cast))
        self.assertEqual(set(s._auto_responders("Let's go Kushida! How bout yall coming?",cast)),set(cast))
        self.assertEqual(set(s._auto_responders("I wait till they leave",cast)),set(cast))
        self.send("all","What do you each think?",cast,cast)
        prompts=[m[0]["content"] for m in self.provider.prompts if "The human explicitly invited you" in m[0]["content"]]
        self.assertEqual(len(prompts),3)

    def test_current_concrete_update_revises_stale_apology_reply(self):
        def respond(messages):
            if any("Your draft may be answering an older message" in message["content"] for message in messages):
                return {"decision":"speak","dialogue":"Four times a week would be useful, but I won't have you do my homework. Which days and modules?","action":""}
            return {"decision":"speak","dialogue":"An apology does not constitute a proposal. I need the specific modules and schedule, not an apology.","action":""}
        self.provider.response=respond
        self.send("apology","sorry",kind="message",thread_id="dm:horikita",auto=True)
        self.send("update","Okay then four times a week I do your Math homework",kind="message",thread_id="dm:horikita",auto=True)
        saved=self.session.db.execute("SELECT payload FROM responses WHERE turn_id='update' AND actor='horikita'").fetchone()
        payload=json.loads(saved["payload"])
        self.assertTrue(payload["current_update_revision"])
        self.assertIn("Four times",payload["dialogue"])
        self.assertIn("four times a week",self.context("horikita","math homework"))
        self.assertNotIn("four times a week",self.context("kushida","math homework"))

    def test_verified_self_location_sharing_updates_phone_knowledge(self):
        s=self.session
        s.move_npc("hirata","Library","world:self-location:travel","world-self-location")
        self.provider.response=lambda _: {"decision":"speak","dialogue":"I'm in the library right now.","action":""}
        original=self.provider.chat
        def review(messages,**kwargs):
            if messages[0]["content"].startswith("You are a host-only privacy reviewer"):
                data=json.loads(messages[1]["content"])
                ids=[source["source_id"] for source in data["private_receipts"] if source["text"]=="Travels to Library."]
                self.assertTrue(ids)
                self.assertTrue(set(ids)<={item["source_id"] for item in data["declared_disclosures"]})
                return Reply(json.dumps({"revealed_source_ids":ids,"blocked_source_ids":ids}),{},0.)
            return original(messages,**kwargs)
        self.provider.chat=review
        self.send("where","Where are you right now?",kind="message",thread_id="dm:hirata",auto=True)
        contact=next(c for c in phone_info(s)["contacts"] if c["id"]=="hirata")
        self.assertTrue(contact["location_known"])
        self.assertEqual(contact["location"],"Library")
        self.assertIn("I'm in the library",self.context("ayanokoji","library"))

    def test_bare_gesture_and_sanitized_partial_reply_keep_secret(self):
        s=self.session
        self.send("secret","Keep QUARTZ-9183 between us.",kind="message",thread_id="dm:horikita")
        self.provider.response=lambda _: {"decision":"silent","dialogue":"","action":"Nods slightly."}
        result=self.send("nod","Remember our private greeting?",["horikita","hirata"],["horikita"])
        self.assertTrue(any(e.get("event",{}).get("text")=="Nods slightly." for e in result))
        self.assertNotIn("QUARTZ-9183",self.context("hirata","greeting"))
        self.send("public","Our room label is SAGE-874.",["horikita","hirata"],[])
        def respond(messages):
            if any("Your draft was withheld" in m["content"] for m in messages):
                return {"decision":"speak","dialogue":"The room label is SAGE-874.","action":""}
            return {"decision":"speak","dialogue":"The room label is SAGE-874 and QUARTZ-9183 is our private code.","action":""}
        self.provider.response=respond
        result=self.send("part","What is the room label?",["horikita","hirata"],["horikita"])
        saved=json.loads(s.db.execute("SELECT payload FROM responses WHERE turn_id='part' AND actor='horikita'").fetchone()[0])
        self.assertTrue(saved["privacy_safe_revision"])
        self.assertTrue(any(e.get("event",{}).get("text")=="The room label is SAGE-874." for e in result))
        self.assertNotIn("QUARTZ-9183",self.context("hirata","room label"))

    def test_recall_review_has_identity_aliases_and_journal_order(self):
        s=self.session
        s.set_scene(make_scene("Library",present=["shiina","ichinose"]))
        self.send("reading","Let's read together.",["shiina","ichinose"],[])
        observed=[]
        def respond(messages):
            if messages[0]["content"].startswith("You are a host-only recall reviewer"):
                data=json.loads(messages[1]["content"]);observed.append(data)
                return {"needs_revision":False,"reason":"Same person; no unsupported details."}
            return {"decision":"speak","dialogue":"I remember.","action":"Glances briefly toward Honami."}
        self.provider.response=respond
        self.send("gesture","Do you remember our earlier reading?",["shiina","ichinose"],["shiina"])
        self.assertEqual(len(observed),1)
        self.assertIn("Honami",observed[0]["identity_names"]["ichinose"])
        sequences=[x["journal_seq"] for x in observed[0]["owner_sources"]]
        self.assertEqual(sequences,sorted(sequences))

    def test_indirect_reason_question_checks_later_explanation(self):
        def respond(messages):
            if messages[0]["content"].startswith("You are a host-only recall reviewer"):
                data=json.loads(messages[1]["content"])
                self.assertTrue(any("only two seats" in source["text"] for source in data["owner_sources"]))
                return {"needs_revision":True,"reason":"The explanation came later but was received."}
            if any("Distinguish what happened originally" in m["content"] for m in messages):
                return {"decision":"speak","dialogue":"You didn't explain at the time, but later you told me there were only two seats.","action":""}
            return {"decision":"speak","dialogue":"You didn't really give me a specific reason at the time.","action":""}
        self.provider.response=respond
        self.send("reason","I'm explaining why I removed you: we had only two seats.",kind="message",thread_id="dm:kushida")
        self.send("reason-question","About when I took you out, what reason I actually gave you?",kind="message",thread_id="dm:kushida",auto=True)
        payload=json.loads(self.session.db.execute("SELECT payload FROM responses WHERE turn_id='reason-question' AND actor='kushida'").fetchone()[0])
        self.assertTrue(payload["recall_revision"])
        self.assertIn("only two seats",payload["dialogue"])

    def test_exact_secret_disclosure_requires_declared_evidence(self):
        s=self.session
        self.send("secret","Keep QUARTZ-9183 between us.",kind="message",thread_id="dm:sakayanagi")
        s.set_scene(make_scene(present=["sakayanagi","kushida"]))
        def unintended(_):return {"decision":"speak","dialogue":"The code is QUARTZ-9183.","action":"","intention":""}
        self.provider.response=unintended
        result=self.send("blocked","Any thoughts?",["sakayanagi","kushida"],["sakayanagi"])
        self.assertTrue(next(e for e in result if e["type"]=="responded")["privacy_withheld"])
        self.assertNotIn("QUARTZ-9183",self.context("kushida","code"))
        owner=s._owner("sakayanagi")
        memory_id=owner.memories_for_event(owner.event_by_key("world:turn:secret:player")["id"])[0].id
        def intentional(_):return {"decision":"speak","dialogue":"I choose to tell you: QUARTZ-9183.","action":"","intention":"Use information as leverage.","disclosures":[{"source_id":memory_id,"reason":"Deliberate bargaining leverage."}]}
        self.provider.response=intentional
        result=self.send("release","Make your own choice.",["sakayanagi","kushida"],["sakayanagi"])
        self.assertFalse(next(e for e in result if e["type"]=="responded")["privacy_withheld"])
        self.assertIn("QUARTZ-9183",self.context("kushida","code"))
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM disclosure_events").fetchone()[0],1)

    def test_private_signal_and_normal_room_reaction(self):
        s=self.session
        self.send("dm","Secret QUARTZ-9183; wink when you see me.",kind="message",thread_id="dm:sakayanagi")
        s.set_scene(make_scene(present=["sakayanagi","kushida"]))
        self.provider.response=lambda _: {"decision":"silent","dialogue":"","action":"Winks subtly at Kiyotaka.","intention":"Acknowledge our private signal."}
        result=self.send("meet","I look at you.",["sakayanagi","kushida"],["sakayanagi"])
        self.assertTrue(any(e.get("event",{}).get("text")=="Winks subtly at Kiyotaka." for e in result))
        self.assertIn("Winks subtly",self.context("kushida","wink"))
        self.assertNotIn("QUARTZ-9183",self.context("kushida","secret"))

    def test_malformed_privacy_review_retries_without_disclosure(self):
        self.send("secret","Keep QUARTZ-9183 between us.",kind="message",thread_id="dm:sakayanagi")
        self.session.set_scene(make_scene(present=["sakayanagi","kushida"]))
        original=self.provider.chat;attempts=[]
        def flaky(messages,**kwargs):
            if messages[0]["content"].startswith("You are a host-only privacy reviewer"):
                attempts.append(1)
                if len(attempts)==1:return Reply('{"unexpected":"format"}',{},0.)
            return original(messages,**kwargs)
        self.provider.chat=flaky
        result=self.send("safe","Any thoughts on the study schedule?",["sakayanagi","kushida"],["sakayanagi"])
        self.assertEqual(len(attempts),2)
        self.assertTrue(any(e.get("event",{}).get("text")=="Understood." for e in result))
        self.assertNotIn("QUARTZ-9183",self.context("kushida","secret"))

    def test_explicit_recall_claim_gets_grounded_before_delivery(self):
        calls=[]
        def respond(messages,**kwargs):
            calls.append(messages[0]["content"])
            if "host-only recall reviewer" in messages[0]["content"]:
                return Reply('{"needs_revision":true,"reason":"The draft claims an earlier conversation without evidence."}',{},0.)
            text="I remember we discussed the code." if len(calls)==1 else "I never received that code."
            return Reply(json.dumps({"decision":"speak","dialogue":text,"action":"","intention":""}),{},0.)
        self.provider.chat=respond
        result=self.send("recall","Do you remember the code from our earlier conversation?",["kushida"],["kushida"])
        self.assertEqual(len(calls),3)
        self.assertTrue(any(e.get("event",{}).get("text")=="I never received that code." for e in result))
        self.assertNotIn("I remember we discussed the code",json.dumps(self.session.history()))

    def test_travel_proposal_obstruction_and_authorized_occupants(self):
        s=self.session
        self.provider.response=lambda _: {"decision":"speak","dialogue":"Wait, please.","action":"Steps into the doorway.","intention":"","movement_reaction":"block"}
        blocked=s.travel(text="I want to go to the mess.",listeners=s.scene["present"],turn_id="blocked",kind="dialogue")
        self.assertTrue(blocked["recognized"]);self.assertFalse(blocked["moved"])
        self.assertEqual(s.scene["location"],"Classroom 1-D")
        self.assertTrue(blocked["blocked_by"])
        self.assertIsNone(travel_intent("I go to talk to Horikita about Class A."))
        self.provider.response=lambda _: {"decision":"speak","dialogue":"I'll come.","action":"","intention":"","follow":True,"movement_reaction":"allow"}
        moved=s.travel(text="I head to the library with Horikita.",listeners=s.scene["present"],turn_id="move")
        self.assertTrue(moved["moved"])
        self.assertEqual(set(s.scene["present"]),{"horikita","shiina"})
        self.assertEqual(s.npc_location("horikita"),"Library")
        self.assertNotIn("kushida",s.scene["present"])
        self.assertNotIn("I head to the library",self.context("shiina","movement"))

    def test_autonomous_private_conversation_player_cannot_see(self):
        s=self.session
        s._enroll_actor("katsuragi");s._set_location("katsuragi","Classroom 1-A")
        def respond(messages):
            if "INDEPENDENT OPPORTUNITY" in messages[1]["content"]:
                return {"decision":"speak","dialogue":"Let's use code QUARTZ-9183.","action":"","intention":"Coordinate privately.","channel":"peer","goal":"Develop my strategy","next_step":"Follow up with an ally"}
            return {"decision":"speak","dialogue":"I'll think about it.","action":"","intention":""}
        self.provider.response=respond
        result=WorldEngine(s).tick(force=True)
        self.assertEqual(result["status"],"done")
        hidden=[e for e in s.history(viewer=None) if e["autonomous"] and "QUARTZ-9183" in e["text"]]
        self.assertEqual(len(hidden),1)
        self.assertNotIn("ayanokoji",hidden[0]["audience"])
        self.assertNotIn("QUARTZ-9183",json.dumps(s.state()))
        for actor in hidden[0]["audience"]:self.assertIn("QUARTZ-9183",self.context(actor,"code"))
        self.assertNotIn("QUARTZ-9183",self.context("horikita","code"))
        self.assertIn("quiet conversation",self.context("katsuragi","encounter"))
        self.assertNotIn("QUARTZ-9183",self.context("katsuragi","code"))

    def test_autonomy_retries_missing_channel_without_inventing_audience(self):
        attempts=[]
        def respond(messages):
            attempts.append(1)
            data={"decision":"silent","dialogue":"","action":"Reviews her own notes.","intention":"Prepare a strategy."}
            if len(attempts)==2:data["channel"]="solo"
            return data
        self.provider.response=respond
        result=WorldEngine(self.session).tick(force=True)
        self.assertEqual(result["status"],"done")
        self.assertEqual(len(attempts),2)
        hidden=[e for e in self.session.history(viewer=None) if e["autonomous"]]
        self.assertEqual(len(hidden),1)
        self.assertEqual(hidden[0]["audience"],[result["actor"]])

    def test_public_campus_notice_delivers_to_actual_subscribers(self):
        calls=[]
        def respond(messages):
            calls.append(1)
            if len(calls)==1:return {"decision":"silent","dialogue":"","action":"","intention":"","channel":"wait"}
            return {"decision":"speak","dialogue":"I propose an open challenge at lunch.","action":"","intention":"","channel":"bulletin"}
        self.provider.response=respond
        s=self.session;engine=WorldEngine(s)
        self.assertEqual(engine.tick(force=True)["status"],"done")
        self.assertEqual(engine.tick(force=True)["status"],"done")
        notice=next(e for e in s.history() if e["kind"]=="notice")
        self.assertEqual(notice["actor"],"ryuen")
        self.assertEqual(set(notice["audience"]),{"ayanokoji",*s.state()["world_cast"]})
        self.assertIn("open challenge",self.context("sakayanagi","lunch challenge"))

    def test_scheduled_departure_changes_audience_atomically(self):
        s=self.session
        s.set_scene(make_scene("Library",present=["sakayanagi","horikita"]))
        s._set("clock_minutes",710)
        self.provider.response=lambda _: {"decision":"speak","dialogue":"I have to go.","action":"","intention":"Attend lunch.","channel":"depart","goal":"Attend lunch","next_step":"Eat"}
        revision=s.scene_revision
        result=WorldEngine(s).tick(force=True)
        self.assertEqual(result["status"],"done")
        departed=result["actor"]
        self.assertNotIn(departed,s.scene["present"])
        self.assertEqual(s.npc_location(departed),"Cafeteria")
        with self.assertRaises(ValueError):self.send("stale","Stale note SAGE-874.",audience_mode="room",scene_revision=revision)
        self.send("new","New note SAGE-874.",audience_mode="room",scene_revision=s.scene_revision)
        self.assertNotIn("SAGE-874",self.context(departed,"note"))

    def test_npc_movement_and_receipts_survive_restart(self):
        s=self.session
        s.move_npc("horikita","Library","world:fixture:move","world-fixture")
        count=len(s.history(viewer=None))
        self.assertNotIn("horikita",s.scene["present"])
        self.assertEqual(s.npc_location("horikita"),"Library")
        self.assertNotIn("Travels to Library",json.dumps(s.history()))
        self.assertIn("Travels to Library",self.context("horikita","Library"))
        s.close();self.session=Session(self.root,"c"*32,self.provider);s=self.session
        s.move_npc("horikita","Library","world:fixture:move","world-fixture")
        self.assertEqual(len(s.history(viewer=None)),count)
        self.assertEqual(s.npc_location("horikita"),"Library")
        self.assertNotIn("horikita",s.scene["present"])

    def test_inference_does_not_hold_room_lock(self):
        entered=threading.Event();release=threading.Event();out=[]
        def respond(messages):
            if "INDEPENDENT OPPORTUNITY" in messages[1]["content"]:
                entered.set();release.wait(3)
                return {"decision":"silent","dialogue":"","action":"","intention":"","channel":"wait","next_step":"Think"}
            return {"decision":"speak","dialogue":"Okay.","action":"","intention":""}
        self.provider.response=respond
        worker=threading.Thread(target=lambda:out.append(WorldEngine(self.session).tick(force=True)),daemon=True);worker.start()
        try:
            self.assertTrue(entered.wait(2))
            result=self.send("foreground","Good afternoon.",["horikita"],["horikita"])
            self.assertFalse(result[-1]["errors"])
            self.assertTrue(worker.is_alive())
        finally:
            release.set();worker.join(4)
        self.assertEqual(out[0]["status"],"done")

    def test_actor_model_override_and_genuine_relationship_revisions(self):
        s=self.session
        s.set_actor_model("horikita","deepseek-v4.1-flash")
        def respond(messages):
            if "PRIVATE RELATIONSHIP APPRAISAL" not in messages[0]["content"]:
                return {"decision":"speak","dialogue":"I understand.","action":"","intention":""}
            context=json.loads(messages[1]["content"])
            offered=context["private_affect"]["relationship_review"]
            value=24 if "betrayed" in context["trigger"] else 75
            event,quote=offered["offered_evidence"][0]
            return {"decision":"silent","dialogue":"","action":"","intention":"Reconsider my own trust.","relationship_review":{
                "counterpart":offered["counterpart"],"dimensions":[{"dimension":"trust","value":value,"confidence":80,
                "reason":"Changed expectation from the actual promise or betrayal.","evidence":[{"event_id":event,"quote":quote}]}]}}
        self.provider.response=respond
        self.send("trust","I promise I will keep your personal notes safe. You can trust me.",["horikita"],["horikita"])
        profile=AffectLedger(s._owner("horikita")).relationships.profile("ayanokoji")
        self.assertEqual(profile["trust"].value,75)
        self.send("betrayal","I betrayed that promise and shared your notes. I'm sorry.",["horikita"],["horikita"])
        ledger=AffectLedger(s._owner("horikita")).relationships
        self.assertEqual(ledger.profile("ayanokoji")["trust"].value,24)
        self.assertGreaterEqual(len(ledger.history("ayanokoji")),2)
        self.assertFalse(AffectLedger(s._owner("kushida")).relationships.known_peers())
        self.assertTrue(all(model=="deepseek-v4.1-flash" for model in self.provider.models))
        s.set_actor_model("horikita",None)
        self.assertEqual(s.actor_model("horikita"),s.model)
