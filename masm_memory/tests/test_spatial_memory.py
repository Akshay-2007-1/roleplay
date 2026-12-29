from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from masm_memory import MemoryStore, SpatialMemory
except ModuleNotFoundError as exc:
    if exc.name!="masm_memory":
        raise
    from society_memory import MemoryStore
    from spatial_memory import SpatialMemory


class SpatialMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary=TemporaryDirectory()
        self.root=Path(self.temporary.name)
        self.path=self.root/"owner.sqlite3"
        self.store=MemoryStore(self.path,owner_agent_id="A")
        self.memory=self.store.agent("A","coast")
        self.spatial=SpatialMemory(self.memory)

    def tearDown(self):
        self.store.close()
        self.temporary.cleanup()

    def observed(self, key, position, at=10, space="surface", text="I observed a known place.",world="coast"):
        return self.store.record_observation(world,key,text,["A"],actor="A",occurred_at=at,
                                             payload={"position":position,"space":space})

    def place(self, key, position, at=10, *, place_key=None, label="Food grove",space="surface",status="present",importance=5):
        event=self.observed(key,position,at,space)
        return self.spatial.record_place(key,place_key=place_key or key,label=label,description="Known food and wood location",
            space=space,coordinates=position,coordinate_role="observation_location",source_event_id=event,
            evidence_quote="I observed a known place.",coordinate_path=("position",),status=status,importance=importance)

    def report(self, key, position, at=20, *, place_key="grove", status="present"):
        text=f"The food grove is at {position[0]}, {position[1]}, {position[2]}."
        event=self.store.record_dialogue("coast",key,"B",text,["A"],occurred_at=at,delivery_metadata={"receiver":"A","delivery":"received"})
        return self.spatial.record_place(key,place_key=place_key,label="Food grove",description="Directions from B",space="surface",
            coordinates=position,coordinate_role="landmark",source_event_id=event,evidence_quote=text,epistemic="reported",status=status,uncertainty=4)

    def trip(self, key, origin, destination, status, at, end, *, cost=10, unit="seconds",label="north track",end_space=None):
        end_space=end_space or destination.space
        text=f"Actual route result: {status}."
        payload={"start_position":origin.coordinates if origin else None,"end_position":end,"end_space":end_space,
                 "start_space":origin.space if origin else None}
        event=self.store.record_observation("coast",key,text,["A"],actor="A",occurred_at=at,payload=payload)
        return self.spatial.record_travel(key,origin_revision=origin.id if origin else None,destination_revision=destination.id,
            start_coordinates=origin.coordinates if origin else None,start_path=("start_position",) if origin else None,
            end_coordinates=end,end_space=end_space,end_path=("end_position",),route_label=label,status=status,
            travel_cost=cost,cost_unit=unit,source_event_id=event,evidence_quote=text)

    def test_late_report_does_not_erase_observation_and_new_observation_updates_history(self):
        original=self.place("first",(3,64,-5),place_key="grove")
        report=self.report("rumor",(400,80,-300))
        latest=self.spatial.current_places()
        self.assertEqual({p.id for p in latest},{original.id,report.id})
        self.assertEqual(report.epistemic,"reported")
        obsolete=self.place("removed",(3,64,-5),at=30,place_key="grove",status="obsolete")
        self.assertEqual(self.spatial.current_places(),[])
        self.assertEqual([p.id for p in self.spatial.current_places(include_obsolete=True)],[obsolete.id])
        revised=self.place("new-location",(8,64,-3),at=40,place_key="grove")
        self.assertEqual([p.id for p in self.spatial.current_places()],[revised.id])
        self.assertEqual([p.id for p in self.spatial.place_history("grove")],[original.id,report.id,obsolete.id,revised.id])

    def test_out_of_order_observation_remains_historical_and_reported_absence_does_not_erase(self):
        current=self.place("current",(10,20,30),at=100,place_key="grove")
        old=self.place("old",(1,2,3),at=50,place_key="grove")
        report=self.report("rumor",(10,20,30),at=200,status="obsolete")
        self.assertEqual([p.id for p in self.spatial.current_places()],[current.id])
        self.assertEqual([p.id for p in self.spatial.place_history("grove")],[old.id,current.id,report.id])

    def test_coordinates_must_be_measured_or_quoted_from_scoped_evidence(self):
        event=self.observed("measured",(1,2,3))
        fields=dict(place_key="known",label="Known site",description="Observed site",space="surface",coordinates=(3,2,1),
                    coordinate_role="landmark",source_event_id=event,evidence_quote="I observed a known place.",coordinate_path=("position",))
        with self.assertRaises(ValueError): self.spatial.record_place("bad",**fields)
        foreign=self.observed("foreign",(3,2,1),world="desert")
        with self.assertRaises(ValueError): self.spatial.record_place("foreign",**(fields|{"source_event_id":foreign}))
        draft=self.store.agent("A","coast").record_deliberation("plan",decision="Go to 3, 2, 1.")
        with self.assertRaises(ValueError): self.spatial.record_place("plan",**(fields|{"source_event_id":draft,"evidence_quote":"Go to 3, 2, 1."}))
        report=self.store.record_dialogue("coast","rumor","B","Look at 1, 2, 3.",["A"])
        with self.assertRaises(ValueError): self.spatial.record_place("rumor",**(fields|{"source_event_id":report,"epistemic":"reported","evidence_quote":"Look at 1, 2, 3.","coordinate_path":None}))
        self.assertEqual(self.spatial.place_history(),[])

    def test_query_distance_recency_importance_space_and_semantic_evidence(self):
        far=self.place("far",(1000,0,0),at=10)
        near=self.place("near",(4,0,0),at=100)
        other=self.place("other",(1,0,0),at=100,space="cave",importance=10)
        plane=self.place("2d",(1,2),at=100)
        hits=self.spatial.recall_places("food grove",space="surface",position=(0,0,0),now=110,distance_scale=10)
        self.assertEqual([h.place.id for h in hits],[near.id,far.id])
        self.assertEqual(hits[0].distance,4)
        self.assertAlmostEqual(hits[0].recency,2**(-10/86400))
        self.assertTrue(hits[0].place.source_memory_ids)
        semantic=self.spatial.recall_places("provisions",semantic_relevance=lambda query,text:.7)
        self.assertEqual({hit.relevance for hit in semantic},{.7})
        with self.assertRaises(ValueError): self.spatial.recall_places(position=(0,0,0))
        self.assertEqual(self.spatial.recall_places(space="cave")[0].place.id,other.id)
        self.assertEqual(self.spatial.recall_places(space="surface",position=(0,0))[0].place.id,plane.id)

    def test_route_estimate_is_directional_cost_unit_specific_and_only_updates_binary_outcomes(self):
        origin=self.place("camp",(0,0,0),label="Camp")
        dest=self.place("grove",(20,0,0))
        self.trip("one",origin,dest,"arrived",20,(20,0,0),cost=8)
        failure=self.trip("two",origin,dest,"failed",30,(5,0,0),cost=10)
        self.trip("three",origin,dest,"arrived",40,(19,0,0),cost=12)
        self.trip("four",origin,dest,"partial",50,(10,0,0),cost=5)
        self.trip("five",origin,dest,"interrupted",60,(7,0,0),cost=2)
        self.trip("reverse",dest,origin,"arrived",70,(0,0,0))
        self.trip("other-cost",origin,dest,"arrived",80,(20,0,0),unit="energy")
        estimate=next(r for r in self.spatial.route_estimates() if r.origin_revision==origin.id and r.cost_unit=="seconds")
        self.assertEqual((estimate.arrivals,estimate.failures,estimate.partial,estimate.interrupted),(2,1,1,1))
        self.assertEqual((estimate.posterior_alpha,estimate.posterior_beta),(3,2))
        self.assertAlmostEqual(estimate.arrival_probability,.6)
        self.assertEqual(estimate.mean_arrival_cost,10)
        self.assertIn(failure.id,estimate.evidence_attempt_ids)
        self.assertEqual(len(self.spatial.route_estimates()),3)
        best=self.spatial.recall_routes("food grove",space="surface",position=(0,0,0),now=90)
        self.assertEqual(best[0].origin.id,origin.id)

    def test_verified_arrival_checks_actual_coordinate_and_space_and_visit(self):
        origin=self.place("camp",(0,0,0))
        dest=self.place("grove",(20,0,0))
        with self.assertRaises(ValueError): self.trip("invented",origin,dest,"arrived",20,(0,0,0))
        with self.assertRaises(ValueError): self.trip("wrong-space",origin,dest,"arrived",30,(20,0,0),end_space="cave")
        visit=self.trip("visit",None,dest,"arrived",40,(20,0,0))
        self.assertIsNone(visit.origin_revision)
        self.assertEqual(self.spatial.route_estimates()[0].arrival_probability,2/3)

    def test_reobservation_same_position_preserves_routes_moved_endpoint_is_stale(self):
        origin=self.place("camp",(0,0,0))
        dest=self.place("grove",(20,0,0),place_key="grove")
        first=self.trip("route",origin,dest,"arrived",20,(20,0,0))
        refreshed=self.place("refresh",(20,0,0),at=30,place_key="grove")
        second=self.trip("route2",origin,refreshed,"arrived",40,(20,0,0))
        result=self.spatial.route_estimates()[0]
        self.assertEqual(result.destination_revision,refreshed.id)
        self.assertEqual(result.evidence_attempt_ids,(first.id,second.id))
        self.place("move",(40,0,0),at=50,place_key="grove")
        self.assertEqual(self.spatial.route_estimates(),[])
        self.assertTrue(self.spatial.route_estimates(include_stale=True)[0].stale_endpoints)

    def test_idempotence_restart_scope_and_complete_export(self):
        origin=self.place("camp",(0,0,0))
        self.assertEqual(self.place("camp",(0,0,0)).id,origin.id)
        dest=self.place("grove",(20,0,0))
        attempt=self.trip("route",origin,dest,"arrived",20,(20,0,0))
        self.assertEqual(self.trip("route",origin,dest,"arrived",20,(20,0,0)).id,attempt.id)
        duplicate=self.spatial.record_travel("route-retry",origin_revision=origin.id,destination_revision=dest.id,
            start_coordinates=(0,0,0),start_path=("start_position",),end_coordinates=(20,0,0),end_space="surface",end_path=("end_position",),
            route_label="north track",status="arrived",travel_cost=10,cost_unit="seconds",source_event_id=attempt.source_event,evidence_quote="Actual route result: arrived.")
        self.assertEqual(duplicate.id,attempt.id)
        self.store.close()
        self.store=MemoryStore(self.path,owner_agent_id="A")
        self.memory=self.store.agent("A","coast")
        self.spatial=SpatialMemory(self.memory)
        self.assertEqual(self.spatial.travel_history(),[attempt])
        other=SpatialMemory(self.store.agent("A","desert"))
        self.assertIsNone(other.get_place(dest.id)); self.assertEqual(other.travel_history(),[])
        text,place_ids,attempt_ids,memory_ids=self.spatial.render_markdown_context("food",max_chars=4000)
        self.assertIn("### Route estimate",text)
        self.assertEqual(set(place_ids),{origin.id,dest.id})
        self.assertEqual(attempt_ids,(attempt.id,))
        self.assertIn(attempt.source_memory_ids[0],memory_ids)
        self.assertEqual(self.spatial.render_markdown_context("food",max_chars=1),("",(),(),()))
        paths=self.spatial.export_markdown(self.root/"projection")
        self.assertIn("Known food and wood",paths[0].read_text(encoding="utf8"))
        self.assertIn("Actual route result: arrived.",paths[1].read_text(encoding="utf8"))
        modified=[path.stat().st_mtime_ns for path in paths]
        self.assertEqual([p.stat().st_mtime_ns for p in self.spatial.export_markdown(self.root/"projection")],modified)


if __name__=="__main__":
    unittest.main()
