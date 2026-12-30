"""Runnable offline, independent-character memory integration example.

Events are explicitly staged controlled fixtures, not spontaneous character
behavior. The same owner-bound context interfaces can serve any model.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from pathlib import Path
import json
import tempfile

from . import AffectLedger, MemoryStore, RelationshipLedger, WorldMemory, normalize_affect_response, affect_declaration

CHARACTERS=("Ava Vale","Bram Linden","Celia North","Dorian Moss","Eve Lake","Finn Reed",
            "Gia Rowan","Hale Fern","Iris Stone","Jon Alder","Kira Dawn","Liam Brook")
WORLD="example-reading-circle"


def run(root: Path):
    root.mkdir(parents=True,exist_ok=True)
    a,b=CHARACTERS[:2]
    with ExitStack() as stack:
        stores={name:stack.enter_context(MemoryStore(root/f"character-{index:02}.sqlite3",owner_agent_id=name))
                for index,name in enumerate(CHARACTERS)}
        owned={name:store.agent(name,WORLD) for name,store in stores.items()}
        world=stack.enter_context(WorldMemory(root/"trusted-routing.sqlite3",WORLD,stores))
        world.set_active_roster(CHARACTERS)
        for name,owner in owned.items():owner.remember_identity("character",f"{name} has their own private interests and history.",occurred_at=0)
        relationships=RelationshipLedger(owned[a]);other=RelationshipLedger(owned[b])
        relationships.seed_prior(b,"initial","former colleague",{"trust":30},occurred_at=0)
        other.seed_prior(a,"initial","old friend",{"trust":80},occurred_at=0)
        # Only Ava actually received Bram's private line in this fixture.
        message="The blue ledger is in the east cabinet. Please keep it private."
        world.record_dialogue("private-ledger",b,message,[a],occurred_at=10,
            receipts={a:{"delivery":"received","sender":b,"receiver":a}})
        receipt=next(event for event in stores[a].observer_events(WORLD) if event["event_key"]=="world:private-ledger")
        review=relationships.assessment_context(b,event_ids=[receipt["id"]])
        # Controlled model-shaped optional output; a real integration can hold,
        # replace or omit an appraisal independently.
        relationships.apply_model_assessment("first-review",context=review,model_id="controlled-example",occurred_at=11,
            proposed={"dimensions":[{"dimension":"trust","value":55,"confidence":60,
                "reason":"I interpret the confidence as a sign of trust.","evidence":[{"event_id":receipt["id"],"quote":"Please keep it private."}]}]})
        with_affect=AffectLedger(owned[a]);context,source_ids=with_affect.context(list(review.memory_ids),people=[b])
        evidence=next(row for row in context["evidence"] if row["kind"]=="dialogue")
        response={"source":"model",**normalize_affect_response({"affect_updates":[{"action":"establish","subject":b,"emotion":"concern",
            "intensity":35,"confidence":65,"reason":"I am concerned about keeping the confidence.","source_ids":[evidence["memory_id"]]}]},context)}
        decision=owned[a].record_deliberation("private-decision:1",decision="Consider keeping the confidence",intention="Decide when to speak independently",
            rationale=affect_declaration(response),source_memory_ids=source_ids,occurred_at=12)
        with_affect.apply(context,response,"private-affect:1",model_id="controlled-example",decision_event=decision,occurred_at=12)
        # Everyone actually receives the open meeting announcement.
        world.record_dialogue("meeting-public",a,"The reading circle starts tomorrow.",CHARACTERS[1:],occurred_at=13,share_globally=True,
            receipts={name:{"delivery":"received","sender":a,"receiver":name} for name in CHARACTERS[1:]})
        for name,owner in owned.items():
            owner.export_markdown(root/"personal-views",history_limit=None)
            RelationshipLedger(owner).export_markdown(root/"personal-views")
            AffectLedger(owner).export_markdown(root/"personal-views")
        world.export_global_markdown(root/"public-views")
        private_context,ids=owned[a].render_markdown_context_with_ids("blue ledger east cabinet",now=20,max_chars=1400)
        absent_context,_=owned[CHARACTERS[2]].render_markdown_context_with_ids("blue ledger east cabinet",now=20,max_chars=1400)
        assert "blue ledger" in private_context and "blue ledger" not in absent_context
        assert other.profile(a)["trust"].value==80
        return {"characters":len(owned),"actual_shared_events":len(world.currently_shared_events()),
                "owner_private_context":private_context,"rendered_memory_ids":list(ids),"uninformed_character_context":absent_context,
                "owner_trust_in_counterpart":relationships.profile(b)["trust"].value,"counterpart_independent_trust":other.profile(a)["trust"].value,
                "owner_affect_tracks":len(with_affect.current())}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,help="New output directory; omit to use a temporary directory")
    args=parser.parse_args()
    if args.directory:
        if args.directory.exists() and any(args.directory.iterdir()):raise ValueError("Choose an empty directory for this example")
        result=run(args.directory)
    else:
        with tempfile.TemporaryDirectory() as root:result=run(Path(root))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":main()
