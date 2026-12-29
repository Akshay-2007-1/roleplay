"""Mechanism-level memory tests. No model APIs, simulated game, or external data."""
import tempfile
from pathlib import Path
import unittest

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


if __name__ == "__main__":
    unittest.main()
