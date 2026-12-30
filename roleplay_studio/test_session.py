from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .provider import Reply, ProviderError
from .session import Session, make_scene
from .roster import ROSTER
from .benchmark import Scenario, ReadingClubScenario, matches, score_probe
from masm_memory import AffectLedger


class FakeProvider:
    def __init__(self):
        self.prompts=[]
        self.fail_once=False

    def embed(self, texts):
        return [[1., 0.] for _ in texts], 0., 1

    def chat(self, messages, **kwargs):
        self.prompts.append(messages)
        if self.fail_once:
            self.fail_once=False
            raise ProviderError("fixture failure")
        return Reply(json.dumps({"decision":"speak","dialogue":"Understood.","action":"","intention":""}),{},0.)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.provider=FakeProvider()
        self.session=Session(self.root,"a"*32,self.provider)
        self.session.initialize(title="Trial",scene=make_scene(present=["horikita","kushida","hirata"]))

    def tearDown(self):
        self.session.close();self.temp.cleanup()

    def turn(self, text, listeners, responders, key):
        return list(self.session.run_turn(text=text,listeners=listeners,responders=responders,turn_id=key))

    def test_silent_listeners_and_private_audience(self):
        self.turn("The private code is RAVEN-731.",["horikita"],["horikita"],"one")
        self.turn("Public meeting at seat K-11.",["horikita","kushida","hirata"],["hirata"],"two")
        for actor in ["horikita","kushida","hirata"]:
            context=self.session.debug_context(actor,"seat code")["context"]
            self.assertIn("K-11",context)
            self.assertEqual("RAVEN-731" in context,actor=="horikita")
        self.assertEqual(len(self.provider.prompts),2)
        self.assertNotIn("RAVEN-731",self.provider.prompts[-1][1]["content"])
        self.assertEqual(len(list((self.session.root/"personal").glob("*.sqlite3"))),4)
        key="world:turn:one:player"
        self.assertIsNotNone(self.session._owner("horikita").event_by_key(key))
        self.assertIsNone(self.session._owner("kushida").event_by_key(key))

    def test_separate_stories_do_not_share_memory(self):
        self.turn("My secret is HAIRPIN-601.",["horikita"],[],"one")
        another=Session(self.root,"b"*32,self.provider)
        try:
            another.initialize(title="Separate continuity",scene=make_scene(present=["horikita"]))
            self.assertNotIn("HAIRPIN-601",another.debug_context("horikita","secret")['context'])
            self.assertIsNone(another._owner("horikita").event_by_key("world:turn:one:player"))
        finally:
            another.close()

    def test_parallel_streams_serialize_a_single_room(self):
        from .api import turn, TurnInput

        async def consume(key):
            response=turn(self.session.id,TurnInput(text=f"Message {key}",listeners=["horikita"],responders=["horikita"],turn_id=key))
            return [json.loads(chunk) async for chunk in response.body_iterator]

        async def both():
            return await asyncio.wait_for(asyncio.gather(consume("a"),consume("b")),timeout=5)

        with patch("roleplay_studio.api.get_session",return_value=self.session):
            results=asyncio.run(both())
        self.assertTrue(all(events[-1]["type"]=="done" and not events[-1]["errors"] for events in results))
        keys=[event["turn_id"] for event in self.session.history() if event["turn_id"]]
        self.assertIn(keys,(["a","a","b","b"],["b","b","a","a"]))

    def test_late_joiner_and_player_exclusion(self):
        self.turn("The notebook is ochre.",["horikita","kushida"],[],"one")
        self.session.set_scene(make_scene(location="Library",present=["horikita","ichinose"]))
        self.assertNotIn("ochre",self.session.debug_context("ichinose","notebook")["context"])
        with self.assertRaises(ValueError): self.turn("Hi",["horikita"],["ayanokoji"],"bad")
        with self.assertRaises(ValueError): self.turn("Hi",["horikita"],["ichinose"],"bad2")
        with self.assertRaises(ValueError): self.turn("Hi",["kushida"],[],"absent")

    def test_restart_retry_and_idempotency(self):
        self.provider.fail_once=True
        result=self.turn("Keep this sapphire bookmark.",["horikita"],["horikita"],"retry")
        self.assertTrue(result[-1]["errors"])
        self.session.close()
        self.session=Session(self.root,"a"*32,self.provider)
        result=self.turn("Keep this sapphire bookmark.",["horikita"],["horikita"],"retry")
        self.assertFalse(result[-1]["errors"])
        before=len(self.session.history())
        self.assertTrue(self.turn("Keep this sapphire bookmark.",["horikita"],["horikita"],"retry")[-1]["replayed"])
        self.assertEqual(before,len(self.session.history()))
        with self.assertRaises(ValueError): self.turn("different text",["horikita"],["horikita"],"retry")

    def test_dialogue_from_first_responder_reaches_second(self):
        self.turn("Both of you, thoughts?",["horikita","kushida"],["horikita","kushida"],"both")
        self.assertIn("horikita said: Understood.",self.provider.prompts[-1][1]["content"])

    def test_subjective_appraisal_is_durable_and_private(self):
        def appraise(messages, **kwargs):
            if "PRIVATE RELATIONSHIP APPRAISAL" in messages[0]["content"]:
                return Reply(json.dumps({"decision":"silent","dialogue":"","action":"","intention":"","relationship_review":None}),{},0.)
            marker="YOUR PRIVATE PERSONAL APPRAISAL OPTIONS (never spoken aloud):\n"
            context=json.JSONDecoder().raw_decode(messages[1]["content"].split(marker,1)[1])[0]
            evidence=context["evidence"][0]["memory_id"]
            payload={"decision":"speak","dialogue":"I'll consider it.","action":"","intention":"",
                     "affect_updates":[{"action":"establish","emotion":"concern","subject":"self",
                         "intensity":44,"confidence":70,"reason":"PRIVATE-APPRAISAL-714", "source_ids":[evidence]}]}
            return Reply(json.dumps(payload),{},0.)
        self.provider.chat=appraise
        self.turn("Can I trust you with this plan?",["horikita","kushida"],["horikita"],"affect")
        self.session.close()
        self.session=Session(self.root,"a"*32,self.provider)
        own=AffectLedger(self.session._owner("horikita")).current()
        self.assertEqual(own[0]["emotion"],"concern")
        self.assertEqual(own[0]["reason"],"PRIVATE-APPRAISAL-714")
        self.assertEqual(AffectLedger(self.session._owner("kushida")).current(),[])
        self.assertNotIn("PRIVATE-APPRAISAL-714",self.session.debug_context("kushida","plan")['context'])
        self.assertNotIn("PRIVATE-APPRAISAL-714",json.dumps(self.session.history()))

    def test_benchmark_plan(self):
        plan=list(Scenario(0).plan())
        self.assertEqual(len(plan),106)
        self.assertEqual(len(list(ReadingClubScenario(7).plan())),106)
        self.assertGreaterEqual(len(ROSTER),100)
        self.assertEqual(sum(c.player for c in ROSTER.values()),1)

    def test_scoring_natural_quantities(self):
        self.assertTrue(matches("13", "Thirteen brass stars."))
        self.assertTrue(matches("3157", "Three thousand, one hundred and fifty-seven points."))
        self.assertTrue(matches("13:25", "1:25 p.m."))
        self.assertFalse(matches("13", "1300 points"))
        self.assertTrue(score_probe({"actual":"Thirteen stars and a maroon bookmark.","expect":["13","maroon"]})["passed"])


if __name__=="__main__": unittest.main()
