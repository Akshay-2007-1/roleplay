"""Mechanism-level memory tests. No model APIs, simulated game, or external data."""
import hashlib
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
import unittest
from unittest.mock import patch

from masm_memory import MemoryStore, RetrievalParams, SocietyMemory


class SocietyMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memories.sqlite3"
        self.store = MemoryStore(self.path)
        self.mika = self.store.agent("Mika", "forest")
        self.ada = self.store.agent("Ada", "forest")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def observation(self, key, text, witnesses=("Mika",), when=10, importance=3):
        return self.store.record_observation("forest",key,text,witnesses,occurred_at=when,importance=importance)

    def test_delivery_is_idempotent_and_private(self):
        event = self.store.record_dialogue("forest","message-1","Mika","I found diamonds.",["Ada"],occurred_at=3)
        self.assertEqual(event,self.store.record_dialogue("forest","message-1","Mika","I found diamonds.",["Ada"],occurred_at=3))
        self.assertEqual(self.ada.event(event)["payload"]["utterance"],"I found diamonds.")
        outsider = self.store.agent("Eve","forest")
        self.assertIsNone(outsider.event(event))
        self.assertEqual(outsider.recall("diamonds",touch=False),[])
        self.assertEqual(len(self.ada.recall("diamonds",touch=False)),1)
        self.assertEqual(self.ada.recall("diamonds",touch=False)[0].memory.epistemic,"reported")
        with self.assertRaises(ValueError):
            self.ada.remember_fact("location.diamonds","Diamonds exist",[event])
        with self.assertRaises(ValueError):
            self.store.record_dialogue("forest","message-1","Mika","I found diamonds.",["Eve"],occurred_at=3)
        self.assertIsNone(outsider.event(event))
        timeline = self.store.observer_events("forest")
        self.assertEqual(timeline[0]["audience"],["Ada","Mika"])
        self.assertEqual(self.store.observer_events("forest",after_id=event),[])

    def test_scope_isolation_and_general_skill_learning(self):
        eid = self.observation("base","A shelter stands at x=100 z=30")
        self.mika.remember_fact("home","My forest shelter is at x=100 z=30",[eid],occurred_at=10)
        self.mika.remember_identity("name","Mika is a careful explorer",occurred_at=0)
        skill = self.store.record_skill_outcome("forest","trial","Mika",goal="food",strategy="farm",outcome="failed",
                                                biome="forest",details={"position":[100,64,30]},occurred_at=11)
        self.assertEqual(skill,self.store.record_skill_outcome("forest","trial","Mika",goal="food",strategy="farm",outcome="failed",
                                                               biome="forest",details={"position":[100,64,30]},occurred_at=11))
        desert = self.store.agent("Mika","desert")
        result = desert.context("farm shelter",now=20)
        texts = [m.text for items in result.values() for m in items]
        self.assertTrue(any("strategy farm" in text for text in texts))
        self.assertTrue(any("careful explorer" in text for text in texts))
        self.assertFalse(any("x=100" in text for text in texts))
        self.assertIsNone(desert.event(eid))
        self.assertEqual(self.ada.recall("farm",touch=False),[])

    def test_verified_dialogue_receipt_metadata_is_scoped_and_idempotent(self):
        receipt = {"sender":"Mika","receiver":"Ada","channel":"whisper","message_id":"signed-1","tick":30}
        event = self.store.record_dialogue("forest","receipt-1","Mika","Secret plan",["Ada"],occurred_at=5,delivery_metadata=receipt)
        payload = self.ada.event(event)["payload"]
        self.assertEqual(payload["utterance"],"Secret plan")
        self.assertEqual(payload["delivery"],receipt)
        self.assertIsNone(self.store.agent("Eve","forest").event(event))
        self.assertEqual(self.store.observer_events("forest")[0]["payload"]["delivery"],receipt)
        same = self.store.record_dialogue("forest","receipt-1","Mika","Secret plan",["Ada"],occurred_at=5,delivery_metadata=dict(reversed(list(receipt.items()))))
        self.assertEqual(event,same)
        with self.assertRaises(ValueError):
            self.store.record_dialogue("forest","receipt-1","Mika","Secret plan",["Ada"],occurred_at=5,delivery_metadata={**receipt,"message_id":"changed"})
        with self.assertRaises(ValueError):
            self.store.record_dialogue("forest","receipt-2","Mika","Secret plan",["Ada"],delivery_metadata={**receipt,"receiver":"Eve"})
        with self.assertRaises(ValueError):
            self.store.record_dialogue("forest","receipt-3","Mika","Secret plan",["Ada"],delivery_metadata={"utterance":"different"})
        self.assertEqual(len(self.ada.recall("secret",touch=False)),1)

    def test_fact_updates_and_out_of_order_delivery(self):
        first = self.observation("inv1","Inventory contained 2 bread",when=10)
        old = self.mika.remember_fact("inventory.bread","I have 2 bread",[first],occurred_at=10,pinned=True)
        second = self.observation("inv2","Inventory contained 7 bread",when=20)
        current = self.mika.remember_fact("inventory.bread","I have 7 bread",[second],occurred_at=20)
        late = self.observation("inv0","Inventory contained 1 bread",when=5)
        self.mika.remember_fact("inventory.bread","I have 1 bread",[late],occurred_at=5)
        history = self.mika.fact_history("inventory.bread")
        self.assertEqual([m.text for m in history], ["I have 1 bread","I have 2 bread","I have 7 bread"])
        self.assertEqual(history[1].id,old)
        self.assertEqual(history[1].superseded_by,current)
        self.assertIsNone(history[-1].superseded_by)
        result = self.mika.context("bread",now=30)
        self.assertFalse(any(m.id==old for group in result.values() for m in group))
        self.assertTrue(any(m.id==current for group in result.values() for m in group))

    def test_reflections_require_visible_evidence(self):
        mine = self.observation("friend","Ada shared food with Mika")
        other = self.observation("private","Ada silently hid spare food",witnesses=("Ada",))
        with self.assertRaises(ValueError):
            self.mika.remember_fact("food","Spare food hidden",[other])
        visible = self.mika.recall("shared food",now=20,touch=False)[0].memory
        self.assertEqual(visible.event_ids,(mine,))
        self.assertTrue(self.mika.reflection_due(threshold=3))
        private = self.ada.recall("silently hid spare food",params=RetrievalParams(alpha=0,beta=0),touch=False)[0].memory
        with self.assertRaises(ValueError):
            self.mika.record_reflection("Guess",[private.id])
        mid = self.mika.record_reflection("Ada may be cooperative",[visible.id],occurred_at=21)
        result = self.mika.recall("cooperative",params=RetrievalParams(alpha=0,beta=0),now=22,touch=False)
        self.assertEqual(result[0].memory.id,mid)
        self.assertEqual(result[0].memory.epistemic,"inferred")
        self.assertEqual(result[0].memory.source_ids,(visible.id,))
        self.assertFalse(self.mika.reflection_due(threshold=3))

    def test_scoring_and_access_time(self):
        self.observation("old","The wolf chased Mika near a forest",when=0,importance=8)
        self.observation("new","Mika looked at blue sky",when=7200,importance=2)
        q = RetrievalParams(alpha=0,beta=0,gamma=1,k=1)
        hit = self.mika.recall("wolf forest",now=8000,params=q,touch=False)[0]
        self.assertIn("wolf",hit.memory.text)
        self.assertGreater(hit.relevance,0)
        self.assertAlmostEqual(hit.score,hit.relevance)
        self.assertLess(hit.recency,1)
        self.mika.recall("wolf forest",now=8001,params=q,touch=True)
        touched = self.mika.recall("wolf forest",now=8002,params=q,touch=False)[0]
        self.assertEqual(touched.memory.last_accessed,8001)
        self.assertGreater(touched.recency,hit.recency)

    def test_vector_matching_and_restart(self):
        self.observation("shelter","A wooden shelter was built")
        self.observation("trade","A tomato was traded")
        memories = self.mika.recall("shelter tomato",params=RetrievalParams(alpha=0,beta=0),touch=False)
        shelter = next(m.memory for m in memories if "shelter" in m.memory.text)
        trade = next(m.memory for m in memories if "tomato" in m.memory.text)
        self.mika.add_embedding(shelter.id,"test-model",[1,0,0])
        self.mika.add_embedding(trade.id,"test-model",[0,1,0])
        with self.assertRaises(ValueError):
            self.ada.add_embedding(shelter.id,"test-model",[1,0,0])
        self.store.close()
        self.store = MemoryStore(self.path)
        self.mika = self.store.agent("Mika","forest")
        result = self.mika.recall("unmatched paraphrase",params=RetrievalParams(alpha=0,beta=0,k=1),
                                  query_vector=[1,0,0],embedding_model="test-model",touch=False)
        self.assertEqual(result[0].memory.id,shelter.id)
        self.assertAlmostEqual(result[0].relevance,1)
        self.assertTrue(result[0].memory.event_ids)

    def test_reflection_cursor_preserves_new_events_during_async_work(self):
        self.observation("first","Mika agreed to build a shelter",when=1)
        evidence,cursor = self.mika.reflection_candidates()
        self.observation("second","Mika lost her axe",when=2)
        self.mika.record_reflection("Shelter is a priority",[evidence[0].id],through_memory_id=cursor)
        pending,new_cursor = self.mika.reflection_candidates()
        self.assertTrue(new_cursor>cursor)
        self.assertEqual([m.text for m in pending],["Mika lost her axe"])
        self.assertTrue(self.mika.reflection_due(threshold=3))

    def test_context_budget_and_deduplication(self):
        self.mika.remember_identity("name","Mika is resourceful")
        for n in range(10):
            self.observation(str(n),f"Bread was collected from farm {n}",when=n)
        result = self.mika.context("bread",max_chars=135,recent=2)
        memories = [m for group in result.values() for m in group]
        self.assertLessEqual(sum(len(m.text) for m in memories),135)
        self.assertEqual(len(memories),len({m.id for m in memories}))
        self.assertTrue(result["pinned"])

    def test_markdown_projection_scope_literal_dialogue_and_provenance(self):
        self.mika.remember_identity("role","Careful explorer",occurred_at=1)
        observed = self.observation("wood","Mika collected oak",when=2)
        fact = self.mika.remember_fact("inventory.wood","I carry oak",[observed],occurred_at=2)
        source = self.mika.memories_for_event(observed)[0]
        reflection = self.mika.record_reflection("Collecting wood is useful",[source.id],occurred_at=3)
        utterance = "Let's build.\n````\n<script>literal text</script>"
        dialogue = self.store.record_dialogue("forest","chat","Mika",utterance,["Ada"],occurred_at=4)
        self.observation("ada-private","ADA PRIVATE",witnesses=("Ada",))
        self.store.record_skill_outcome("desert","trial","Mika",goal="tools",strategy="craft",outcome="verified",
                                        biome="desert",details={"coords":"OTHER WORLD PRIVATE COORDINATES"},occurred_at=5)
        root = Path(self.temp.name)/"exports"
        projection = self.mika.export_markdown(root)
        text = {path.name:path.read_text(encoding="utf-8") for path in projection.files}
        self.assertIn("I carry oak",text["knowledge.md"])
        self.assertIn(f"### Memory {fact}",text["knowledge.md"])
        self.assertIn(f"### Memory {reflection}",text["reflections.md"])
        self.assertIn(f"[Memory {source.id}](episodes.md#memory-{source.id})",text["reflections.md"])
        self.assertIn(f"### Event {dialogue}",text["events.md"])
        self.assertIn("`````text\n"+utterance+"\n`````",text["events.md"])
        self.assertIn("Mika said: "+utterance,text["dialogue.md"])
        self.assertTrue("strategy craft" in text["skills.md"])
        self.assertFalse(any("ADA PRIVATE" in s or "OTHER WORLD PRIVATE COORDINATES" in s for s in text.values()))
        outsider = self.store.agent("Eve","forest").export_markdown(root)
        self.assertNotIn(utterance,"".join(p.read_text(encoding="utf-8") for p in outsider.files))
        self.assertNotEqual(outsider.directory,projection.directory)

    def test_markdown_paths_are_stable_safe_and_atomic(self):
        root = Path(self.temp.name)/"exports"
        odd = self.store.agent("../../../Mika","..\\outside")
        self.store.record_observation("..\\outside","one","First",["../../../Mika"])
        projection = odd.export_markdown(root)
        self.assertTrue(projection.directory.is_relative_to(root.resolve()))
        self.assertEqual(len(projection.directory.relative_to(root.resolve()).parts),2)
        self.assertNotIn("..",projection.directory.relative_to(root.resolve()).as_posix())
        paths = {p.name:p for p in projection.files}
        before = {name:(path.read_bytes(),path.stat().st_mtime_ns) for name,path in paths.items()}
        note = projection.directory/"personal-notes.md"
        note.write_text("Human-only note",encoding="utf-8")
        same = odd.export_markdown(root)
        self.assertEqual(same.directory,projection.directory)
        self.assertEqual(same.changed,())
        self.assertEqual(before,{name:(path.read_bytes(),path.stat().st_mtime_ns) for name,path in paths.items()})
        self.assertEqual(note.read_text(),"Human-only note")
        self.store.record_observation("..\\outside","two","Next",["../../../Mika"])
        with patch.object(os,"replace",side_effect=PermissionError("simulated replacement failure")):
            with self.assertRaises(PermissionError):
                odd.export_markdown(root)
        self.assertEqual(before,{name:(path.read_bytes(),path.stat().st_mtime_ns) for name,path in paths.items()})
        self.assertEqual(list(projection.directory.glob(".memory-*.tmp")),[])
        refreshed = odd.export_markdown(root)
        self.assertIn(paths["episodes.md"],refreshed.changed)
        digest = hashlib.sha256(paths["episodes.md"].read_bytes()).hexdigest()
        self.assertIn(digest,paths["README.md"].read_text(encoding="utf-8"))

    def test_projection_cap_retains_visible_fact_evidence(self):
        old = self.observation("base","Shelter observed",when=1)
        self.mika.remember_fact("shelter","Shelter confirmed",[old],occurred_at=1)
        self.observation("ignored","Old unrelated event",when=2)
        self.observation("recent","Recent event",when=3)
        projection = self.mika.export_markdown(Path(self.temp.name)/"exports",history_limit=1)
        evidence = (projection.directory/"events.md").read_text(encoding="utf-8")
        self.assertIn(f"### Event {old}",evidence)
        self.assertIn("Recent event",evidence)
        self.assertNotIn("Old unrelated event",evidence)

    def test_rendered_markdown_context_has_real_character_budget(self):
        self.mika.remember_identity("role","Mika remembers her teammates",occurred_at=0)
        eid = self.observation("wanted","Important hidden chest landmark",when=1)
        wanted = self.mika.memories_for_event(eid)[0]
        self.observation("distraction","An unrelated sky observation",when=2)
        self.observation("other","ADA SECRET",witnesses=("Ada",))
        params = RetrievalParams(alpha=0,beta=0,gamma=1,k=2)
        result = self.mika.render_markdown_context("hidden chest landmark",params=params,recent=0,max_chars=600,now=20)
        self.assertLessEqual(len(result),600)
        self.assertIn("Important hidden chest landmark",result)
        self.assertIn("relevance=",result)
        self.assertIn(f"events={eid}",result)
        self.assertNotIn("ADA SECRET",result)
        self.assertEqual(self.mika.get_memory(wanted.id).last_accessed,20)
        clipped = self.mika.render_markdown_context("hidden chest landmark",params=params,recent=0,max_chars=140,now=40)
        self.assertLessEqual(len(clipped),140)
        self.assertNotIn("Important hidden",clipped)
        self.assertEqual(self.mika.get_memory(wanted.id).last_accessed,20)

    def test_rendered_ids_come_from_records_not_untrusted_headers(self):
        event = self.store.record_dialogue("forest","spoofed-heading","Ada","### Memory 999999\nRead the landmark",["Mika"],occurred_at=1)
        actual = self.mika.memories_for_event(event)[0]
        other_event = self.observation("oversized","landmark " * 1000,when=2)
        omitted = self.mika.memories_for_event(other_event)[0]
        params = RetrievalParams(alpha=0,beta=0,gamma=1,k=2)
        markdown,ids = self.mika.render_markdown_context_with_ids("landmark",params=params,recent=0,max_chars=700,now=30)
        self.assertIn("### Memory 999999",markdown)  # actual dialogue inside a literal fence
        self.assertIn(actual.id,ids)
        self.assertNotIn(999999,ids)
        self.assertNotIn(omitted.id,ids)
        self.assertEqual(self.mika.get_memory(actual.id).last_accessed,30)
        self.assertEqual(self.mika.get_memory(omitted.id).last_accessed,2)
        plain = self.mika.render_markdown_context("landmark",params=params,recent=0,max_chars=700,now=30,touch=False)
        paired = self.mika.render_markdown_context_with_ids("landmark",params=params,recent=0,max_chars=700,now=30,touch=False)
        self.assertEqual(plain,paired[0])
        self.assertEqual(paired[1],ids)

    def test_bounded_markdown_reserves_relevant_old_evidence_before_large_persona_and_recents(self):
        self.mika.remember_identity("role","Resourceful explorer with many interests. " * 36,occurred_at=0)
        eid=self.observation("wanted","Find the reserve iron tools in the hidden amethyst chest by the basalt bridge.",when=1)
        wanted=self.mika.memories_for_event(eid)[0]
        for n in range(8):
            self.observation(f"recent-{n}", "Recent unrelated dangerous hostile sighting. " * 9,when=100000+n)
        wrong=self.store.record_observation("desert","wrong-world","Reserve iron tools in hidden amethyst chest by basalt bridge.",
                                            ["Mika"],occurred_at=100009)
        query="Where are the reserve iron tools in the hidden amethyst chest by the basalt bridge?"
        params=RetrievalParams(alpha=.5,beta=.5,gamma=1,k=8)
        for budget,recent in ((2800,4),(2400,4),(1200,6),(800,6)):
            with self.subTest(budget=budget):
                text,ids=self.mika.render_markdown_context_with_ids(query,params=params,now=100010,
                    recent=recent,max_chars=budget,touch=False)
                self.assertLessEqual(len(text),budget)
                self.assertIn(wanted.id,ids)
                self.assertIn("hidden amethyst chest",text)
                self.assertEqual(len(ids),len(set(ids)))
                self.assertNotIn(f"events={wrong}\n",text)
        self.assertEqual(self.mika.get_memory(wanted.id).last_accessed,1)
        self.mika.render_markdown_context_with_ids(query,params=params,now=100011,max_chars=800,touch=True)
        self.assertEqual(self.mika.get_memory(wanted.id).last_accessed,100011)

    def test_two_fitting_relevant_records_survive_competing_recent_context(self):
        self.mika.remember_identity("role", "Character background. " * 70, occurred_at=0)
        first = self.observation("barter-old", "Flint took my axe during our barter and never delivered the agreed payment.", when=1)
        second = self.observation("barter-other", "I considered a barter agreement at a merchant stall, but no exchange was made.", when=2)
        expected = {self.mika.memories_for_event(event)[0].id for event in (first, second)}
        for n in range(6):
            self.observation(f"recent-filler-{n}", "Unrelated terrain observation. " * 20, when=100000+n)
        for budget in (900, 1100, 2800):
            text, ids = self.mika.render_markdown_context_with_ids("barter agreement payment axe", now=100010,
                                                                  recent=6, max_chars=budget, touch=False)
            self.assertLessEqual(len(text), budget)
            self.assertTrue(expected.issubset(ids))

    def test_tight_budget_can_omit_scores_without_truncating_reserved_evidence(self):
        statement="Hidden reserve iron at the basalt bridge."
        eid=self.observation("short","Hidden reserve iron at the basalt bridge.",when=1)
        wanted=self.mika.memories_for_event(eid)[0]
        for n in range(6):
            self.observation(f"recent-{n}", "Unrelated trail observation. " * 30,when=500+n)
        text,ids=self.mika.render_markdown_context_with_ids(statement,now=1000,recent=6,max_chars=340,touch=False)
        self.assertIn(wanted.id,ids)
        self.assertIn(statement,text)
        self.assertIn(f"events={eid}",text)
        self.assertIn("created=1.000000",text)
        self.assertNotIn("relevance=",text)
        self.assertLessEqual(len(text),340)

    def test_private_deliberation_evidence_scope_idempotence_and_projection(self):
        source_event = self.observation("wood-source","Mika found woodland",when=1)
        source = self.mika.memories_for_event(source_event)[0]
        ada_event = self.observation("other-agent","Ada found metal",witnesses=("Ada",),when=1)
        ada_source = self.ada.memories_for_event(ada_event)[0]
        previous = self.store.record_observation("desert","distant","Previous world's coordinates",["Mika"],occurred_at=1)
        previous_source = self.store.agent("Mika","desert").memories_for_event(previous)[0]
        skill_event = self.store.record_skill_outcome("desert","skill","Mika",goal="tools",strategy="mine",outcome="verified",biome="desert",details={},occurred_at=2)
        skill_source = next(m for m in self.mika.memories_for_event(skill_event) if m.kind=="skill_experience")

        private = self.mika.record_deliberation("plan-1",decision="Gather wood secretly",intention="Craft an axe",
                                                rationale="Wood and learned tools can help",source_memory_ids=[source.id,skill_source.id],occurred_at=5)
        plan = self.mika.memories_for_event(private)[0]
        self.assertEqual((plan.kind,plan.epistemic),("deliberation","inferred"))
        self.assertEqual(plan.source_ids,tuple(sorted((source.id,skill_source.id))))
        self.assertEqual(self.mika.event(private)["payload"]["intention"],"Craft an axe")
        self.assertEqual(private,self.store.record_deliberation("forest","plan-1","Mika",decision="Gather wood secretly",intention="Craft an axe",
                                                               rationale="Wood and learned tools can help",source_memory_ids=[skill_source.id,source.id],occurred_at=5))
        self.assertEqual(len(self.mika.memories_for_event(private)),1)
        with self.assertRaises(ValueError):
            self.mika.record_deliberation("plan-1",decision="A different plan",source_memory_ids=[source.id],occurred_at=5)
        with self.assertRaises(ValueError):
            self.mika.record_deliberation("foreign-agent",decision="Guess",source_memory_ids=[ada_source.id])
        with self.assertRaises(ValueError):
            self.mika.record_deliberation("foreign-world",decision="Guess",source_memory_ids=[previous_source.id])
        with self.assertRaises(ValueError):
            self.mika.remember_fact("inventory.axe","Axe has been crafted",[private])
        self.assertIsNone(self.ada.event(private))
        self.assertIsNone(self.ada.get_memory(plan.id))
        self.assertIsNone(self.store.agent("Mika","desert").event(private))
        self.assertFalse(any(e["id"]==private for e in self.store.observer_events("forest")))
        audited = next(e for e in self.store.observer_events("forest",include_private=True) if e["id"]==private)
        self.assertEqual(audited["audience"],["Mika"])
        self.assertTrue(any(m.id==plan.id for m in self.mika.context("craft axe",now=6)["recent"]))
        prompt,ids = self.mika.render_markdown_context_with_ids("Gather wood secretly",now=6,max_chars=1800,touch=False)
        self.assertIn(plan.id,ids)
        self.assertIn("deliberation; inferred",prompt)

        root = Path(self.temp.name)/"exports"
        projection = self.mika.export_markdown(root)
        plans = (projection.directory/"deliberations.md").read_text(encoding="utf-8")
        self.assertIn("Gather wood secretly",plans)
        self.assertIn(f"[Memory {source.id}](episodes.md#memory-{source.id})",plans)
        self.assertIn(f"[Event {private}](deliberations.md#event-{private})",plans)
        for filename in ("events.md","dialogue.md","episodes.md"):
            self.assertNotIn("Gather wood secretly",(projection.directory/filename).read_text(encoding="utf-8"))
        other_projection = self.ada.export_markdown(root)
        self.assertFalse(any("Gather wood secretly" in path.read_text(encoding="utf-8") for path in other_projection.files))
        batch,cursor = self.mika.reflection_candidates()
        self.assertTrue(any(m.id==plan.id for m in batch))
        self.mika.record_reflection("I should follow the declared plan after gathering resources",[plan.id],through_memory_id=cursor)

    def test_separate_character_database_files(self):
        with SocietyMemory(Path(self.temp.name)/"personal-ada.sqlite3") as independent:
            independent.record_deliberation("forest","ada-plan","Ada",decision="Trade mushrooms")
            self.mika.record_deliberation("mika-plan",decision="Explore the forest")
            self.assertTrue(independent.agent("Ada","forest").recall("mushrooms",touch=False))
            self.assertEqual(independent.agent("Mika","forest").recall("explore",touch=False),[])
            self.assertEqual(self.ada.recall("mushrooms",touch=False),[])

    def test_personal_owner_database_keeps_only_the_owners_memory(self):
        path = Path(self.temp.name)/"ada-only.sqlite3"
        with SocietyMemory(path,owner_agent_id="Ada") as personal:
            event = personal.record_dialogue("forest","received","Mika","Let's trade",["Ada","Bob"],
                                             delivery_metadata={"receiver":"Ada","channel":"public"})
            self.assertEqual(personal.owner_agent_id,"Ada")
            self.assertTrue(personal.agent("Ada","forest").memories_for_event(event))
            with self.assertRaises(ValueError):
                personal.agent("Mika","forest")
            with self.assertRaises(ValueError):
                personal.record_observation("forest","unreceived","Other observation",["Mika"])
            with self.assertRaises(ValueError):
                personal.record_dialogue("forest","wrong-receipt","Mika","Let's trade",["Ada","Bob"],
                                         delivery_metadata={"receiver":"Bob"})
            with self.assertRaises(ValueError):
                personal.record_deliberation("forest","foreign","Mika",decision="Go west")
        with closing(sqlite3.connect(path)) as db:
            memory_owners = db.execute("SELECT DISTINCT agent_id FROM memories").fetchall()
            audience = db.execute("SELECT DISTINCT agent_id FROM event_audience").fetchall()
            self.assertEqual(memory_owners,[("Ada",)])
            self.assertEqual(audience,[("Ada",)])
        with SocietyMemory(path) as reopened:
            self.assertEqual(reopened.owner_agent_id,"Ada")
            self.assertEqual(reopened.agent("Ada","forest").event(event)["payload"]["delivery"]["receiver"],"Ada")
        with self.assertRaises(ValueError):
            SocietyMemory(path,owner_agent_id="Mika")
        with self.assertRaises(ValueError):
            SocietyMemory(self.path,owner_agent_id="Mika")


if __name__ == "__main__":
    unittest.main()
