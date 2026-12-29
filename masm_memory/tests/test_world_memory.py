"""Trusted world knowledge, actual witnesses and dynamic subgroup tests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from masm_memory import MemoryStore
from masm_memory import WorldMemory


class WorldMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.personal = {a:MemoryStore(self.root/f"{a}.sqlite3",owner_agent_id=a) for a in "ABCD"}
        self.observer = MemoryStore(self.root/"observer.sqlite3")
        self.path = self.root/"world-routing.sqlite3"
        self.world = WorldMemory(self.path,"forest",self.personal,observer_store=self.observer)
        self.world.set_active_roster("A B C".split())

    def tearDown(self):
        self.world.close()
        self.observer.close()
        for store in self.personal.values():
            store.close()
        self.temp.cleanup()

    def texts(self, agent):
        return [event["text"] for event in self.personal[agent].observer_events("forest")]

    def test_global_requires_public_full_roster_and_two_participants(self):
        result = self.world.record_observation("subset","Private mine location",["A","B"],share_globally=True,
                                               payload={"coords":[1,2,3]})
        self.assertFalse(result.globalized)
        self.assertIn("Private mine location",self.texts("A"))
        self.assertIn("Private mine location",self.texts("B"))
        self.assertNotIn("Private mine location",self.texts("C"))
        self.assertFalse(self.world.record_observation("nonpublic","Routine shared sight",["A","B","C"]).globalized)
        full = self.world.record_observation("broadcast","Bridge open for all",["A","B","C"],share_globally=True,
                                             occurred_at=4,payload={"private_details":"observer-only-raw"})
        self.assertTrue(full.globalized)
        self.assertEqual([e["text"] for e in self.world.global_history()],["Bridge open for all"])
        self.assertIn("Bridge open for all",self.texts("C"))
        self.assertEqual(len(self.observer.observer_events("forest")),3)
        self.world.set_active_roster([])
        self.assertFalse(self.world.record_observation("empty","No witnesses",[],share_globally=True).globalized)
        self.world.set_active_roster(["A"])
        self.assertFalse(self.world.record_observation("solo","I ate bread",["A"],share_globally=True).globalized)
        self.assertEqual(len(self.world.global_history()),1)
        self.assertEqual(len(self.observer.observer_events("forest")),5)

    def test_full_dialogue_is_exact_and_receipts_stay_private(self):
        receipt = {"receiver":"B","message_id":"signed-1","position":"private-position"}
        result = self.world.record_dialogue("chat","A","Meet at dawn",["B","C"],receipts={"B":receipt},share_globally=True)
        self.assertTrue(result.globalized)
        self.assertEqual(self.world.global_history()[0]["text"],"Meet at dawn")
        self.assertNotIn("private-position",str(self.world.global_history()))
        event = self.personal["B"].observer_events("forest")[0]
        self.assertEqual(event["payload"]["utterance"],"Meet at dawn")
        self.assertEqual(event["payload"]["delivery"],receipt)
        self.assertNotIn("private-position",str(self.personal["C"].observer_events("forest")))
        self.assertIn("private-position",str(self.observer.observer_events("forest")))

    def test_event_time_roster_replay_and_restart_complete_export(self):
        first = self.world.record_observation("one","First shared event",["A","B","C"],share_globally=True,occurred_at=1)
        self.world.record_observation("partial","Subset private",["A","B"],share_globally=True,occurred_at=2)
        self.world.set_active_roster(["A","B","D"])
        self.assertEqual(self.world.currently_shared_events(),[])
        replay = self.world.record_observation("one","First shared event",["A","B","C"],share_globally=True,occurred_at=1)
        self.assertEqual(replay,first)
        self.assertFalse(self.world.global_events_for("D"))
        self.assertNotIn("First shared event",self.texts("D"))
        with self.assertRaises(ValueError):
            self.world.record_observation("one","First shared event",["A","B","D"],share_globally=True,occurred_at=1)
        second = self.world.record_observation("two","Second shared event",["A","B","D"],share_globally=True,occurred_at=3)
        self.assertTrue(second.globalized)
        self.assertEqual([e["text"] for e in self.world.currently_shared_events()],["Second shared event"])
        self.world.close()
        self.world = WorldMemory(self.path,"forest",self.personal,observer_store=self.observer)
        self.assertEqual(self.world.active_roster(),("A","B","D"))
        self.assertEqual([e["text"] for e in self.world.global_events_for("D")],["Second shared event"])
        path = self.world.export_global_markdown(self.root/"public")
        text = path.read_text(encoding="utf-8")
        self.assertIn("First shared event",text)
        self.assertIn("Second shared event",text)
        self.assertNotIn("Subset private",text)
        mtime = path.stat().st_mtime_ns
        self.world.export_global_markdown(self.root/"public")
        self.assertEqual(path.stat().st_mtime_ns,mtime)

    def test_dynamic_group_hierarchy_no_retroactive_membership_knowledge(self):
        self.world.create_group("found","traders","Traders",["A","B"])
        self.world.create_group("sub","miners","Miners",["B"],parent_id="traders")
        self.assertEqual(self.world.affiliations("C"),[])
        self.assertFalse(self.texts("C"))
        self.assertEqual({g["id"] for g in self.world.affiliations("B")},{"traders","miners"})
        self.assertEqual(next(g for g in self.world.affiliations("B") if g["id"]=="miners")["parent_id"],"traders")
        with self.assertRaises(ValueError):
            self.world.join_group("invalid","miners","C")
        self.world.join_group("accept","traders","C",witnessed_by=["A"])
        self.world.join_group("acceptsub","miners","C")
        self.assertEqual({g["id"] for g in self.world.affiliations("C")},{"traders","miners"})
        self.assertNotIn("A, B formed Traders.",self.texts("C"))
        self.assertNotIn("B formed Miners as a subgroup of Traders.",self.texts("C"))
        self.assertTrue(any("C joined Miners" in t for t in self.texts("C")))
        self.assertFalse(self.texts("D"))
        self.assertFalse(self.world.global_history())
        with self.assertRaises(ValueError):
            self.world.leave_group("invalid-leave","traders","C")
        self.world.leave_group("leftsub","miners","C")
        self.world.leave_group("left","traders","C")
        self.assertFalse(self.world.affiliations("C"))
        self.world.close()
        self.world = WorldMemory(self.path,"forest",self.personal,observer_store=self.observer)
        self.assertEqual(self.world.affiliations("C"),[])
        self.assertEqual({g["id"] for g in self.world.affiliations("B")},{"traders","miners"})

    def test_pending_delivery_retries_original_eligibility(self):
        with patch.object(self.personal["B"],"record_observation",side_effect=OSError("temporary unavailable")):
            with self.assertRaises(OSError):
                self.world.record_observation("retry","Confirmed announcement",["A","B","C"],share_globally=True)
        self.assertIn("Confirmed announcement",self.texts("A"))
        self.assertFalse(self.world.global_history())
        self.world.set_active_roster(["A","B","D"])
        result = self.world.record_observation("retry","Confirmed announcement",["A","B","C"],share_globally=True)
        self.assertEqual(result.active_roster,("A","B","C"))
        self.assertTrue(result.globalized)
        self.assertEqual(self.texts("A").count("Confirmed announcement"),1)
        self.assertEqual(self.texts("C").count("Confirmed announcement"),1)
        self.assertFalse(self.texts("D"))


if __name__ == "__main__":
    unittest.main()
