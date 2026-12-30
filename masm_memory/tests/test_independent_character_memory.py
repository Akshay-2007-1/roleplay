"""Generic roleplay memory contracts with controlled synthetic evidence only."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import time
import unittest

from masm_memory import (AffectLedger,MemoryStore,RelationshipLedger,WorldMemory,
                         normalize_affect_response,affect_declaration)
from masm_memory.example_roleplay import run,CHARACTERS


class IndependentCharacterTests(unittest.TestCase):
    def test_twelve_private_characters_reachable_from_installed_demo(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            result=run(root)
            self.assertEqual(result["characters"],12)
            self.assertEqual(result["actual_shared_events"],1)
            self.assertEqual((result["owner_trust_in_counterpart"],result["counterpart_independent_trust"]),(55,80))
            self.assertEqual(result["owner_affect_tracks"],1)
            self.assertNotIn("blue ledger",result["uninformed_character_context"])
            files=list((root/"personal-views").rglob("relationships.md"))
            self.assertEqual(len(files),12)
            self.assertEqual(len(list((root/"personal-views").rglob("affect.md"))),12)
            with MemoryStore(root/"character-02.sqlite3",owner_agent_id=CHARACTERS[2]) as uninformed:
                self.assertNotIn("blue ledger",(uninformed.agent(CHARACTERS[2],"example-reading-circle").render_markdown_context("blue ledger",now=20)))
                with self.assertRaises(ValueError):uninformed.agent(CHARACTERS[0],"example-reading-circle")

    def test_directional_evidence_private_revisions_and_no_alleged_or_hidden_receipts(self):
        with TemporaryDirectory() as temp,MemoryStore(Path(temp)/"shared-test.sqlite3") as store:
            owner=store.agent("Ava Vale","scene");other=store.agent("Bram Linden","scene")
            ledger=RelationshipLedger(owner);reverse=RelationshipLedger(other)
            ledger.seed_prior("Bram Linden","initial","colleague",{"trust":40},peer_id="B",occurred_at=0)
            reverse.seed_prior("Ava Vale","initial","rival",{"trust":5},peer_id="A",occurred_at=0)
            event=ledger.record_interaction("help","Bram Linden","Bram repaired the cabinet hinge while Ava watched.",peer_id="B",occurred_at=1)
            store.record_dialogue("scene","draft","Bram Linden","unconfirmed line",["Ava Vale"],occurred_at=2)
            hidden=store.record_dialogue("scene","hidden","Bram Linden","private statement",["Else"],occurred_at=2,
                delivery_metadata={"delivery":"received","receiver":"Else"})
            context=ledger.assessment_context("Bram Linden",event_ids=[event,hidden],peer_id="B")
            self.assertEqual(context.event_ids,(event,))
            self.assertIn("repaired the cabinet hinge",context.text)
            raw={"dimensions":[{"dimension":"trust","value":85,"confidence":70,"reason":"I saw helpful conduct.",
                                 "evidence":[{"event_id":event,"quote":"repaired the cabinet hinge"}]}]}
            applied=ledger.apply_model_assessment("assessment",context=context,proposed=raw,model_id="controlled",occurred_at=3)
            self.assertEqual(ledger.apply_model_assessment("assessment",context=context,proposed=raw,model_id="controlled",occurred_at=3),applied)
            self.assertEqual(ledger.profile("Bram Linden")["trust"].value,85)
            self.assertEqual(reverse.profile("Ava Vale")["trust"].value,5)
            self.assertEqual(owner.get_memory(applied[0].memory_id).epistemic,"inferred")
            self.assertIsNone(other.get_memory(applied[0].memory_id))
            wrong={"dimensions":[{**raw["dimensions"][0],"evidence":[{"event_id":event,"quote":"a fabricated claim"}]}]}
            with self.assertRaises(ValueError):ledger.apply_model_assessment("bad",context=context,proposed=wrong,model_id="controlled")
            with self.assertRaises(ValueError):reverse.apply_model_assessment("bad",context=context,proposed=raw,model_id="controlled")

    def test_affect_requires_actual_owner_deliberation_and_supports_explicit_hold_and_resolution(self):
        with TemporaryDirectory() as temp,MemoryStore(Path(temp)/"shared.sqlite3") as store:
            owner=store.agent("Ava Vale","scene");other=store.agent("Bram Linden","scene")
            receipt=store.record_dialogue("scene","receipt","Bram Linden","I will keep your confidence.",["Ava Vale"],occurred_at=1,
                delivery_metadata={"delivery":"received","receiver":"Ava Vale","sender_id":"B"})
            assert owner.memories_for_event(receipt)
            mid=owner.memories_for_event(receipt)[0].id;ledger=AffectLedger(owner)
            def choose(raw,key,at):
                context,sources=ledger.context([mid],people=["Bram Linden"])
                result={"source":"model",**normalize_affect_response(raw,context)}
                with self.assertRaises(ValueError):ledger.apply(context,result,key,model_id="controlled",occurred_at=at)
                decision=owner.record_deliberation(f"decision:{key}",decision="Consider my feelings",rationale=affect_declaration(result),source_memory_ids=sources,occurred_at=at)
                return ledger.apply(context,result,key,model_id="controlled",decision_event=decision,occurred_at=at)
            ids=choose({"affect_updates":[{"action":"establish","emotion":"concern","subject":"Bram Linden","intensity":60,"confidence":50,
                "reason":"His actual words affect my confidence","source_ids":[mid]}]},"first",2)
            self.assertTrue(ids)
            first,=ledger.current();self.assertEqual(first["intensity"],60)
            choose({"affect_updates":[{"action":"hold","affect_id":first["id"],"reason":"No new information","source_ids":[mid]}]},"hold",3)
            self.assertEqual(ledger.current()[0]["intensity"],60)
            choose({"affect_updates":[{"action":"resolve","affect_id":first["id"],"reason":"I choose to let this concern go","source_ids":[mid]}]},"resolve",4)
            self.assertEqual(ledger.current()[0]["status"],"resolved")
            self.assertEqual(AffectLedger(other).current(),[])
            self.assertEqual(AffectLedger(store.agent("Ava Vale","other-world")).current(),[])
            self.assertIsNone(other.get_memory(ids[0]))

    def test_hundred_day_private_archives_reopen_and_render_old_specific_memory(self):
        names=CHARACTERS;world="long-roleplay";days=100;per_day=3
        with TemporaryDirectory() as temp:
            root=Path(temp);start=time.perf_counter();old_events={}
            for index,name in enumerate(names):
                path=root/f"character-{index:02}.sqlite3"
                with MemoryStore(path,owner_agent_id=name) as store:
                    owner=store.agent(name,world)
                    owner.remember_identity("persona",f"{name} has a long individual history. "+"Independent observations guide choices. "*30,occurred_at=0)
                    marker=f"quartzgarden{index:02} violet envelope"
                    text=f"I saw {marker} in my own locked drawer on day one."
                    old=store.record_observation(world,"old-salient",text,[name],actor=name,importance=10,occurred_at=0)
                    old_events[name]=(old,text,hashlib.sha256(text.encode()).hexdigest())
                    for day in range(days):
                        for sequence in range(per_day):
                            store.record_observation(world,f"day-{day}-{sequence}",f"Routine personal journal day {day+1} entry {sequence+1}. I made notes about the reading schedule.",
                                [name],actor=name,occurred_at=day*86400+sequence+1,importance=3)
                    before,cursor=owner.reflection_candidates(limit=2)
                    late=store.record_observation(world,"late-scene","I changed the schedule after the reflection snapshot.",[name],actor=name,occurred_at=days*86400)
                    owner.record_reflection("I remember the earlier scene as personal evidence.",[record.id for record in before],through_memory_id=cursor,occurred_at=days*86400+1)
                    self.assertTrue(owner.reflection_candidates()[0])
                    all_events=store.observer_events(world,limit=1000)
                    self.assertEqual(len(all_events),days*per_day+2)
            append_seconds=time.perf_counter()-start;retrieval=[];export_start=time.perf_counter()
            for index,name in enumerate(names):
                with MemoryStore(root/f"character-{index:02}.sqlite3",owner_agent_id=name) as store:
                    owner=store.agent(name,world);old,expected,digest=old_events[name]
                    record=owner.event(old);self.assertEqual(record["text"],expected)
                    self.assertEqual(hashlib.sha256(record["text"].encode()).hexdigest(),digest)
                    query=f"where is quartzgarden{index:02} violet envelope"
                    t=time.perf_counter();context,ids=owner.render_markdown_context_with_ids(query,now=days*86400,max_chars=900)
                    retrieval.append((time.perf_counter()-t)*1000)
                    self.assertTrue(ids);self.assertIn(expected,context);self.assertLessEqual(len(context),900)
                    for other in range(len(names)):
                        if other!=index:self.assertNotIn(f"quartzgarden{other:02}",context)
                    self.assertIsNone(store.agent(name,"different-world").event(old))
                    export=owner.export_markdown(root/"views",history_limit=None)
                    self.assertEqual(export.events,days*per_day+2)
                    self.assertIn(expected,(export.directory/"events.md").read_text(encoding="utf-8"))
                    self.assertEqual(owner.export_markdown(root/"views",history_limit=None).changed,())
            print(f"Controlled 12-owner/100-day horizon: {len(names)*(days*per_day+2)} distinct owner events, append/restart fixture {append_seconds:.2f}s, max rendered recall {max(retrieval):.2f}ms, export+read {time.perf_counter()-export_start:.2f}s")


if __name__=="__main__":unittest.main()
