from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from .autonomy import WorldEngine
from .campus import travel_intent
from .phone import create_group, update_group, phone_info
from .provider import Reply
from .session import Session, make_scene


class SocialProvider:
    def __init__(self):
        self.prompts=[]
        self.response=None

    def embed(self,texts):return [[1.,0.] for _ in texts],0.,1

    def chat(self,messages,**kwargs):
        self.prompts.append(messages)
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
