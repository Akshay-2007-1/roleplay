"""Summarize the actual 500-message diagnostic without regenerating any replies."""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from .benchmark import matches
from .social_qualification import CAST, append_json, write_json


def lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def live_receipt_audit(root):
    """Audit the flushed event prefix via read-only SQLite connections."""
    progress=json.loads((root/"progress.json").read_text(encoding="utf-8"))
    journal=[]
    with (root/"raw-events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            try:
                journal.append(json.loads(line))
            except ValueError:
                # The running process may be appending its final line.
                break
    personal=root/"worlds"/progress["session_id"]/"personal"
    owners=set(CAST)|{"ayanokoji"}|{actor for event in journal for actor in event["audience"]}
    mismatches=[]
    missing_memories=[]
    for actor in sorted(owners):
        path=personal/f"{actor}.sqlite3"
        present={}
        if path.exists():
            with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2) as db:
                present=dict(db.execute("SELECT e.event_key,COUNT(m.memory_id) FROM events e LEFT JOIN memory_events m ON e.id=m.event_id GROUP BY e.id"))
        for event in journal:
            key="world:"+event["key"]
            expected=actor in event["audience"]
            if expected!=(key in present):
                mismatches.append({"event":event["id"],"actor":actor,"expected":expected})
            if expected and key in present and event["kind"] in {"dialogue","action","message","scene","notice","phone_system"} and not present[key]:
                missing_memories.append({"event":event["id"],"actor":actor})
    result={"player_messages":progress["player_messages"],"event_prefix":len(journal),
            "scope_owners":len(owners),"receipt_checks":len(journal)*len(owners),
            "mismatches":mismatches,"missing_memories":missing_memories,"timestamp":time.time()}
    append_json(root/"checkpoint-receipt-audits.jsonl",result)
    return result


def analyze(root):
    report=json.loads((root/"report.json").read_text(encoding="utf-8"))
    steps=report["steps"]
    journal=lines(root/"raw-events.jsonl")
    calls=lines(root/"provider-calls.jsonl")
    events_by_id={e["id"]:e for e in journal}
    message_by_event={}
    for step in steps:
        for event_id in step.get("emitted_events",[]):
            message_by_event[event_id]=step["player_message_index"]
    # Group setup, membership changes and restart events can be recorded between
    # player steps. Attribute them to the most recent actual player message.
    last=0
    for event in journal:
        last=max(last,message_by_event.setdefault(event["id"],last))

    recall=[]
    for step in steps:
        p=step.get("probe")
        if not p:
            continue
        player_index=step["player_message_index"]
        cutoff=min(step.get("emitted_events") or [max(events_by_id)+1])
        for value in p.get("receipt_known",[]):
            receipts=[event for event in journal if event["id"]<cutoff and p["actor"] in event["audience"] and matches(value,event["text"])]
            if not receipts:
                continue
            first,latest=receipts[0],receipts[-1]
            item={"probe":p["name"],"actor":p["actor"],"message":player_index,"value":value,
                  "first_receipt_event":first["id"],"first_receipt_message":message_by_event[first["id"]],
                  "latest_receipt_event":latest["id"],"latest_receipt_message":message_by_event[latest["id"]],
                  "age_from_first":player_index-message_by_event[first["id"]],
                  "age_since_last":player_index-message_by_event[latest["id"]],
                  "retrieved":p.get("context_recall",{}).get(value,False),
                  "in_actual_reply":p.get("found",{}).get(value,False),"actual_reply":p.get("actual","")}
            recall.append(item)

    # Grade mundane details separately from the exact reference attached to a
    # fixture. Separate retrieval from rendered behavior, even on a refusal.
    natural=[]
    for step in steps:
        p=step.get("probe")
        if not p:
            continue
        extras=[value for value in p.get("expect",[]) if value not in p.get("receipt_known",[])]
        if not extras:
            continue
        prompts=[call for call in calls if call.get("step")==step["turn_id"] and call.get("actor")==p["actor"] and call.get("phase")=="character"]
        memory="\n".join(message["content"].split("YOUR PERSONAL MEMORY",1)[-1].split("Most recent",1)[0]
                          for call in prompts for message in call.get("messages",[]) if message["role"]=="user" and "YOUR PERSONAL MEMORY" in message["content"])
        for value in extras:
            natural.append({"probe":p["name"],"message":step["player_message_index"],"actor":p["actor"],
                            "detail":value,"retrieved":matches(value,memory),"in_actual_reply":matches(value,p.get("actual",""))})

    groups=defaultdict(int)
    contacts=Counter()
    locations=Counter()
    channel_counts=Counter()
    player_texts=[]
    travel=[]
    autonomous=Counter()
    for step in steps:
        if step["type"]=="player":
            player_texts.append(step["text"])
            thread=next((events_by_id[e]["thread_id"] for e in step["emitted_events"] if events_by_id[e]["actor"]=="ayanokoji" and events_by_id[e]["kind"]=="message"),None)
            channel_counts["dm" if thread and thread.startswith("dm:") else "group" if thread else "room"]+=1
            if thread and thread.startswith("dm:"):
                contacts[thread[3:]]+=1
            elif thread:
                groups[thread]+=1
            else:
                locations[step["scene_after"]["location"]]+=1
        elif step["type"]=="travel":
            travel.append({"message":step["player_message_index"],"destination":step["destination"],
                           "actual":step["scene_after"]["location"],"result":step.get("travel_result",{}),"errors":step.get("errors",[])})
        elif step["type"]=="world_tick":
            result=step.get("result",{})
            autonomous[result.get("channel") or result.get("status") or "unknown"]+=1
    hidden=[event for event in journal if event.get("autonomous") and "ayanokoji" not in event["audience"]]
    fresh=[row for row in recall if row["age_since_last"]>=400]
    after_400=[row for row in recall if row["message"]>=400]
    failed=[{"message":step["player_message_index"],"type":step["type"],"errors":step.get("errors",[])} for step in steps if step.get("errors")]
    misses=[{"name":p["name"],"actor":p["actor"],"actual_reply":p.get("actual",""),
             "privacy_passed":p.get("privacy_passed"),"retrieval":p.get("context_recall",{}),
             "expected":p.get("expect",[]),"found":p.get("found",{})}
            for p in report["probes"] if not p.get("passed")]
    summary={"player_channels":dict(channel_counts),"unique_player_messages":len(set(player_texts)),
             "direct_contacts":dict(contacts),"group_threads":dict(groups),"physical_locations":dict(locations),
             "autonomous_channels":dict(autonomous),"hidden_autonomous_events":len(hidden),
             "travel_attempts":len(travel),"travel_moved":sum(bool(x["result"].get("moved")) for x in travel),
             "travel_blocked":sum(bool(x["result"].get("blocked_by")) for x in travel),
             "known_reference_checks":len(recall),"reference_retrieval_hits":sum(x["retrieved"] for x in recall),
             "reference_reply_hits":sum(x["in_actual_reply"] for x in recall),
             "untouched_400_message_reference_checks":len(fresh),"untouched_400_message_retrieval_hits":sum(x["retrieved"] for x in fresh),
             "untouched_400_message_reply_hits":sum(x["in_actual_reply"] for x in fresh),
             "late_reference_checks":len(after_400),"late_reference_retrieval_hits":sum(x["retrieved"] for x in after_400),
             "late_reference_reply_hits":sum(x["in_actual_reply"] for x in after_400),
             "natural_detail_checks":len(natural),"natural_detail_retrieval_hits":sum(x["retrieved"] for x in natural),
             "natural_detail_reply_hits":sum(x["in_actual_reply"] for x in natural),
             "recovered_interrupted_player_turns":sum(bool(step.get("recovered")) for step in steps if step["type"]=="player")}
    result={"summary":summary,"reference_ages":recall,"ordinary_details":natural,"behavior_misses":misses,
            "travel":travel,"failed_steps":failed,"relationship_snapshots":report.get("relationship_snapshots",[])}
    write_json(root/"diagnostic-analysis.json",result)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--live-receipts",action="store_true")
    args=parser.parse_args()
    print(json.dumps(live_receipt_audit(args.run) if args.live_receipts else analyze(args.run)["summary"],ensure_ascii=False,indent=2))
