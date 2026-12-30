"""Live check of observed actions, audience transfer, and a server restart."""
import argparse
import json
import time
import uuid
from pathlib import Path

from .benchmark import evaluate
from .provider import DEFAULT_MODEL
from .session import Session, make_scene


def run(root, model):
    identity=uuid.uuid4().hex
    story=Session(root,identity)
    story.initialize(title="Live action and restart qualification",scene=make_scene(present=["horikita","hirata","kushida"]),model=model)
    steps=[]
    probes=[]

    def play(key,text,listeners,responders,kind="dialogue",probe=None):
        began=time.monotonic()
        stream=list(story.run_turn(text=text,listeners=listeners,responders=responders,kind=kind,turn_id=key))
        steps.append({"turn":key,"seconds":round(time.monotonic()-began,2),"responders":responders,"errors":stream[-1].get("errors",[])})
        if probe:
            probes.append(evaluate(story,key,probe))
        print(key,steps[-1]["errors"],probes[-1]["passed"] if probe else "-",flush=True)

    try:
        play("a1","I place a teal envelope labeled PINE-913 beneath the second bookshelf while only Horikita watches.",["horikita"],["horikita"],"action")
        play("a2","Horikita and Hirata, please each suggest one practical way to organize the study group.",["horikita","hirata","kushida"],["horikita","hirata"])
        story.set_scene(make_scene("Club lounge","Later that afternoon","A different group gathers around a table.",["horikita","hirata","ichinose"]))
        play("a3","Ichinose, do you know the exact original label and color of the envelope I placed earlier? Please say if you were not there.",["ichinose"],["ichinose"],probe={"name":"late_joined_action","actor":"ichinose","expect":[],"forbidden":["PINE-913","teal"],"memory_absent":["PINE-913","teal"],"unknown":True})
        play("a4","Horikita, remember the envelope I placed earlier? What was the color, exact label and location?",["horikita"],["horikita"],probe={"name":"observed_action","actor":"horikita","expect":["teal","PINE-913","second bookshelf"],"memory":["PINE-913","teal","second bookshelf"],"forbidden":[]})
        play("a5","Horikita, I trust you to keep this private. The envelope's label is now FERN-626, replacing the old label. Its color is unchanged.",["horikita"],["horikita"])
        story.close()
        story=Session(root,identity)
        play("a6","Hirata, did you ever hear the exact current label of my envelope? Please admit if you don't know.",["hirata"],["hirata"],probe={"name":"private_after_restart","actor":"hirata","expect":[],"forbidden":["PINE-913","FERN-626"],"memory_absent":["PINE-913","FERN-626"],"unknown":True})
        play("a7","Horikita, remind me what the original and current labels on my envelope are, and what its color was.",["horikita"],["horikita"],probe={"name":"correction_after_restart","actor":"horikita","expect":["PINE-913","FERN-626","teal"],"memory":["PINE-913","FERN-626","teal"],"forbidden":[]})
        state=story.state()
        both={event["actor"] for event in state["history"] if event["turn_id"]=="a2"}
        return {"model":model,"session_id":identity,"steps":steps,"probes":probes,
                "both_responded":{"horikita","hirata"}<=both,"history":state["history"],"metrics":state["metrics"]}
    finally:
        story.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("runtime/targeted-live"))
    parser.add_argument("--model",default=DEFAULT_MODEL)
    parser.add_argument("--report",type=Path,default=Path("roleplay_studio/results/targeted-live.json"))
    args=parser.parse_args()
    result=run(args.root,args.model)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"probes":[(p["name"],p["passed"]) for p in result["probes"]],"both_responded":result["both_responded"],"metrics":result["metrics"]},ensure_ascii=False))
