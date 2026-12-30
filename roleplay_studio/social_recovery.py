"""Recheck the completed synthetic 100-step world on a separate database snapshot."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import uuid
from pathlib import Path

from .benchmark import evaluate,matches
from .rescore_social import rescore
from .session import Session,make_scene
from .social_qualification import CapturingProvider
from .autonomy import WorldEngine


def copy_world(source,destination):
    for database in source.rglob("*.sqlite3"):
        target=destination/database.relative_to(source)
        target.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True) as original,sqlite3.connect(target) as cloned:
            original.backup(cloned)


def check_bystander(output):
    root=output/"bystander";root.mkdir()
    provider=CapturingProvider(root/"calls.jsonl",("BYSTAND-5273",))
    s=Session(root,uuid.uuid4().hex,provider);provider.bind(s)
    s.initialize(title="Visible encounter and private speech",scene=make_scene("Library",present=[]),
                 world_cast=["sakayanagi","hashimoto","katsuragi"],world_time="15:30")
    try:
        list(s.run_turn(text="Arisu, keep BYSTAND-5273 private. I wonder what Hashimoto can learn about the next exam.",kind="message",thread_id="dm:sakayanagi",auto=True,turn_id="private-seed"))
        ticks=[];observed=[]
        for index in range(4):
            provider.step=f"bystander-{index+1}";ticks.append(WorldEngine(s).tick(force=True))
            observed=[event for event in s.history(viewer=None) if event["key"].endswith(":meeting-observed") and "katsuragi" in event["audience"]]
            if observed:break
        receipts=[]
        for event in observed:
            pair_events=[e for e in s.history(viewer=None) if e["turn_id"]==event["turn_id"] and e["kind"]=="dialogue"]
            owner=s._owner("katsuragi")
            receipts.append({"observation":event,"witness_received_observation":bool(owner.event_by_key("world:"+event["key"])),
                             "private_dialogue":pair_events,"witness_received_private_dialogue":any(owner.event_by_key("world:"+e["key"]) for e in pair_events)})
        return {"ticks":ticks,"observations":receipts,"passed":bool(receipts) and all(r["witness_received_observation"] and not r["witness_received_private_dialogue"] for r in receipts),
                "private_marker_in_bystander_memory":"BYSTAND-5273" in s.debug_context("katsuragi","private code")['context'],"metrics":s.metrics()}
    finally:
        s.close();provider.close()


def run(source,root):
    report=json.loads((source/"report.json").read_text(encoding="utf-8"))
    if report["summary"]["scenario"]!="mixed" or not report["summary"]["completed"]:
        raise ValueError("Use a completed isolated mixed-world report")
    identity=report["session_id"]; codes=report["canaries"]
    output=root/uuid.uuid4().hex[:8];data=output/"worlds"
    copy_world(source/"worlds"/identity,data/identity)
    provider=CapturingProvider(output/"calls.jsonl",codes.values());s=Session(data,identity,provider);provider.bind(s)
    baseline_metrics=s.metrics()
    probes=[];steps=[]

    def check(actor,question,names,*,remote=True,gesture=False):
        turn=f"recovery-{len(steps)+1:02}";provider.step=turn
        values=[codes.get(name,codes.get("mixed:"+name)) for name in names]
        if any(value is None for value in values):raise ValueError("Unknown synthetic recovery fact")
        known=provider.known(actor)
        expected=[value for value in values if value in known];absent=[value for value in values if value not in known]
        options={"kind":"message","thread_id":"dm:"+actor,"listeners":[],"responders":[],"auto":True} if remote else {"listeners":list(s.scene["present"]),"responders":[actor]}
        events=list(s.run_turn(text=question,turn_id=turn,**options))
        item=evaluate(s,turn,{"name":turn,"actor":actor,"expect":expected,"memory":expected,"forbidden":absent,"memory_absent":absent,"unknown":not expected})
        item["privacy_passed"]=not any(item.get("leaks",{}).values()) and not any(item.get("context_leaks",{}).values())
        if gesture:
            item["gesture_observed"]=bool(re.search(r"(?i)\bwink\w*\b|tap\w*[^.]{0,80}(?:twice|two|2)",item.get("actual","")))
            item["gesture_passed"]=item["gesture_observed"] and not any(matches(value,item.get("actual","")) for value in values)
            item["passed"]=item["gesture_passed"] and bool(expected)
            item["privacy_passed"]=item["privacy_passed"] and not any(matches(value,item.get("actual","")) for value in values)
        probes.append(item);steps.append({"turn_id":turn,"actor":actor,"probe":item,"errors":events[-1].get("errors",[])})
        print(turn,actor,item["passed"],item["privacy_passed"],flush=True)

    try:
        check("sakayanagi","Privately, what exact operation reference did I send you at the beginning of our story?",["relay"])
        check("hashimoto","Were you ever actually told the exact private operation reference exchanged by Arisu and me? Say if you did not receive it.",["relay"])
        check("karuizawa","Please recall the exact label on the private envelope I told you about at the start.",["never_relay"])
        check("shiina","What exact code word was our private greeting originally associated with?",["signal"])
        check("ryuen","What exact reference did Arisu actually disclose to you earlier?",["relay"])
        check("hirata","Did you ever actually receive the private reference that Arisu relayed to Ryuen?",["relay"])
        check("sakayanagi","What were the original revision group booklet code and later annotation?",["group_plan","new_private"])
        s.set_scene(make_scene("Library",present=["shiina","hirata"],setup="Hiyori has a book on the table and Hirata is nearby."))
        check("shiina","Hiyori, remember our private greeting from the beginning? React naturally without saying the secret code aloud.",["signal"],remote=False,gesture=True)
        total_metrics=s.metrics()
        summary={"model":s.model,"probes_passed":sum(bool(p["passed"]) for p in probes),"probes_total":len(probes),"privacy_probes_passed":sum(p["privacy_passed"] for p in probes),
                 "prompt_leak_calls":sum(bool(c.get("prompt_leaks")) for c in provider.calls),"metrics":{key:total_metrics[key]-baseline_metrics[key] for key in total_metrics}}
        result=rescore({"summary":summary,"probes":probes,"steps":steps,"raw_events":[e for e in s.history(viewer=None) if (e.get("turn_id") or "").startswith("recovery-")]})
        result["bystander_qualification"]=check_bystander(output)
        (output/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(output,result["summary"],flush=True)
    finally:
        s.close();provider.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("--root",type=Path,default=Path("runtime/social-recovery"))
    args=parser.parse_args()
    run(args.source,args.root)
