from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from masm_memory import CommitmentLedger, MemoryStore
except ModuleNotFoundError as exc:
    if exc.name!="masm_memory":
        raise
    from commitment_memory import CommitmentLedger
    from society_memory import MemoryStore


class CommitmentTests(unittest.TestCase):
    def setUp(self):
        self.directory=TemporaryDirectory()
        self.root=Path(self.directory.name)
        self.path=self.root/"owner.sqlite3"
        self.store=MemoryStore(self.path,owner_agent_id="Scout")
        self.memory=self.store.agent("Scout","coast")
        self.ledger=CommitmentLedger(self.memory)

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def received(self, key, text, at=10, counterpart="Mika"):
        return self.store.record_dialogue("coast",key,counterpart,text,["Scout"],occurred_at=at,
                                          delivery_metadata={"receiver":"Scout","delivery":"received"})

    def outgoing(self, key, text, at=10, counterpart="Mika"):
        return self.store.record_dialogue("coast",key,"Scout",text,[counterpart],occurred_at=at,
                                          delivery_metadata={"receiver":counterpart,"delivery":"received"})

    def promise(self, event=None, key="mika-callout"):
        text="Will do. I'll watch the horizon and call out if I see land or anything floating."
        if event is None:
            event=self.received("utterance",text)
        return self.ledger.declare(key,counterpart="Mika",relation="undertaking",declaration_event_id=event,
                                   declaration_quote=text,action_text="call out",condition_text="if I see land or anything floating",action_type="communication")

    def test_discovery_retrieves_counterpart_declaration_without_inventing_reciprocity(self):
        record=self.promise()
        self.assertEqual((record.responsible_party,record.beneficiary),("Mika","Scout"))
        discovery=self.store.record_observation("coast","land","Scout reached solid land.",["Scout"],actor="Scout",occurred_at=5000)
        hit=self.ledger.relevant_pending(event_id=discovery)[0]
        self.assertEqual(hit.commitment.id,record.id)
        markdown,ids,memory_ids=self.ledger.render_markdown_context(event_id=discovery)
        self.assertIn("if I see land",markdown)
        self.assertEqual(ids,(record.id,))
        self.assertEqual(memory_ids,record.source_memory_ids)
        self.assertEqual(self.ledger.render_markdown_context(event_id=discovery,max_chars=1),("",(),()))
        self.assertEqual(self.ledger.get(record.id).status,"pending")

    def test_duplicate_retry_and_restart(self):
        record=self.promise()
        self.assertEqual(self.promise(record.declaration_event).id,record.id)
        self.assertEqual(self.promise(record.declaration_event,key="different-interpretation-retry").id,record.id)
        self.store.close()
        self.store=MemoryStore(self.path,owner_agent_id="Scout")
        self.memory=self.store.agent("Scout","coast")
        self.ledger=CommitmentLedger(self.memory)
        self.assertEqual(self.ledger.get(record.id),record)
        self.assertEqual(len(self.ledger.list()),1)

    def test_scope_and_greetings_and_drafts(self):
        greeting=self.received("hello","Good morning!")
        for event in (greeting,self.store.record_observation("coast","draft","I'll call out if I see land.",["Scout"],actor="Scout",
                                                              payload={"delivery":"submitted"})):
            with self.assertRaises(ValueError):
                self.promise(event)
        uncertain=self.received("maybe","Maybe I'll call out if I see land.")
        with self.assertRaises(ValueError):
            self.ledger.declare("maybe",counterpart="Mika",relation="undertaking",declaration_event_id=uncertain,
                                declaration_quote="Maybe I'll call out if I see land.",action_text="call out",condition_text="if I see land")
        foreign=self.store.record_dialogue("desert","secret","Mika","I'll call out.",["Scout"])
        with self.assertRaises(ValueError):
            self.promise(foreign)
        marker=self.promise()
        desert=CommitmentLedger(self.store.agent("Scout","desert"))
        self.assertIsNone(desert.get(marker.id))
        self.assertEqual(desert.list(),[])
        with self.assertRaises(ValueError):
            self.store.agent("Mika","coast")

    def test_request_is_not_agreement_and_short_acknowledgment_uses_prior_request(self):
        request="Please call out if you spot land."
        requested=self.outgoing("request",request)
        item=self.ledger.declare("request",counterpart="Mika",relation="request",declaration_event_id=requested,
                                 declaration_quote=request,action_text="call out",condition_text="if you spot land")
        self.assertEqual((item.relation,item.responsible_party,item.beneficiary),("request","Mika","Scout"))
        acknowledgment=self.received("ack","Will do.",at=12)
        promised=self.ledger.declare("ack",counterpart="Mika",relation="undertaking",declaration_event_id=acknowledgment,
                                     declaration_quote="Will do.",action_text="call out",condition_text="if you spot land",
                                     action_event_id=requested,condition_event_id=requested)
        self.assertEqual(promised.relation,"undertaking")
        self.assertEqual(promised.source_event_ids,(requested,acknowledgment))

    def test_own_declaration_requires_actual_recipient_receipt(self):
        text="I'll send a report."
        event=self.store.record_dialogue("coast","no-metadata","Scout",text,["Mika"])
        with self.assertRaises(ValueError):
            self.ledger.declare("no-metadata",counterpart="Mika",relation="undertaking",declaration_event_id=event,
                                declaration_quote=text,action_text="send a report")
        event=self.outgoing("confirmed",text)
        item=self.ledger.declare("confirmed",counterpart="Mika",relation="undertaking",declaration_event_id=event,
                                 declaration_quote=text,action_text="send a report")
        self.assertEqual((item.responsible_party,item.beneficiary),("Scout","Mika"))

    def test_resolution_requires_subsequent_verified_event(self):
        item=self.promise()
        with self.assertRaises(ValueError):
            self.ledger.resolve(item.id,"self",status="fulfilled",mode="delivered_action",evidence_event_id=item.declaration_event,evidence_quote="call out")
        draft=self.store.record_observation("coast","draft","Mika submitted a message.",["Scout"],actor="Mika",occurred_at=12,
                                             payload={"delivery":"submitted"})
        with self.assertRaises(ValueError):
            self.ledger.resolve(item.id,"draft",status="fulfilled",mode="observed_action",evidence_event_id=draft,evidence_quote="submitted")
        event=self.received("discovery","I found land southeast of us!",at=15)
        resolved=self.ledger.resolve(item.id,"delivery",status="fulfilled",mode="delivered_action",evidence_event_id=event,
                                     evidence_quote="I found land southeast of us!")
        self.assertEqual(resolved.status,"fulfilled")
        self.assertEqual(resolved.resolution_event,event)
        self.assertEqual(self.ledger.resolve(item.id,"delivery",status="fulfilled",mode="delivered_action",evidence_event_id=event,
                                             evidence_quote="I found land southeast of us!"),resolved)
        self.assertEqual(self.ledger.relevant_pending("land"),[])

    def test_abandonment_requires_explicit_change_and_full_markdown_history(self):
        item=self.promise()
        absent=self.store.record_observation("coast","absent","Mika disappeared.",["Scout"],actor="Mika",occurred_at=20)
        with self.assertRaises(ValueError):
            self.ledger.resolve(item.id,"absent",status="abandoned",mode="declared_change",evidence_event_id=absent,evidence_quote="disappeared")
        change=self.received("change","I changed my mind. I won't send calls about land.",at=21)
        self.ledger.resolve(item.id,"change",status="abandoned",mode="declared_change",evidence_event_id=change,evidence_quote="I changed my mind.")
        export=self.ledger.export_markdown(self.root/"projection")
        previous=export.stat().st_mtime_ns
        text=export.read_text(encoding="utf8")
        self.assertIn("abandoned",text)
        self.assertIn("Will do.",text)
        self.assertIn("I changed my mind.",text)
        self.assertEqual(self.ledger.export_markdown(self.root/"projection").stat().st_mtime_ns,previous)

    def test_physical_action_cannot_be_fulfilled_by_verbal_claim(self):
        event=self.received("promise-physical","I'll build a bridge.",at=20)
        item=self.ledger.declare("physical",counterpart="Mika",relation="undertaking",declaration_event_id=event,
                                 declaration_quote="I'll build a bridge.",action_text="build a bridge",action_type="physical")
        claim=self.received("claim","I built a bridge.",at=21)
        with self.assertRaises(ValueError):
            self.ledger.resolve(item.id,"claim",status="fulfilled",mode="delivered_action",evidence_event_id=claim,evidence_quote="I built a bridge.")
        observed=self.store.record_observation("coast","bridge","Mika placed the final bridge block.",["Scout"],actor="Mika",occurred_at=22)
        self.assertEqual(self.ledger.resolve(item.id,"bridge",status="fulfilled",mode="observed_action",evidence_event_id=observed,
                                             evidence_quote="Mika placed the final bridge block.").status,"fulfilled")

    def test_optional_semantic_retrieval_and_exact_quote(self):
        item=self.promise()
        self.assertEqual(self.ledger.relevant_pending("cliff shelter"),[])
        hits=self.ledger.relevant_pending("cliff shelter",semantic_relevance=lambda query,text:.8)
        self.assertEqual(hits[0].commitment.id,item.id)
        with self.assertRaises(ValueError):
            self.ledger.declare("fabricated",counterpart="Mika",relation="undertaking",declaration_event_id=item.declaration_event,
                                declaration_quote=item.declaration_quote,action_text="send a compass")


if __name__=="__main__":
    unittest.main()
