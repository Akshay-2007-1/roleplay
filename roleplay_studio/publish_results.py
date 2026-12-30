"""Publish synthetic benchmark reports and actual scoped dialogue, without runtime databases."""
import argparse
import json
import sqlite3
from pathlib import Path


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def publish(source, destination):
    summary=[]
    for path in sorted(source.rglob("*.rescored.json")):
        data=json.loads(path.read_text(encoding="utf-8"))
        if not data.get("summary"):
            continue
        run=path.parent.name
        name=path.name.removesuffix(".rescored.json")
        probes=data["probes"]
        data.setdefault("scenario", "classroom" if run=="live-v1" else run)
        data.setdefault("status", "completed")
        evidence=[value for p in probes for value in p.get("context_recall",{}).values()]
        privacy=[value for p in probes for value in p.get("context_leaks",{}).values()]
        row={"run":run,"scenario":data["scenario"],"model":data["model"],"status":data["status"],
             **data["summary"],"evidence_hits":sum(evidence),"evidence_expected":len(evidence),
             "privacy_context_checks":len(privacy),"metrics":data["metrics"]}
        summary.append(row)
        write_json(destination/"runs"/run/f"{name}.json",data)
        database=path.parent/data["session_id"]/"room.sqlite3"
        db=sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True)
        try:
            db.row_factory=sqlite3.Row
            transcript=destination/"transcripts"/run/f"{name}.jsonl"
            transcript.parent.mkdir(parents=True,exist_ok=True)
            actual_turns={f"bench-{turn['turn']:03}" for turn in data["turns"]}
            with transcript.open("w",encoding="utf-8") as output:
                for event in db.execute("SELECT seq,turn_key,actor,kind,text,audience,room FROM events WHERE routed=1 ORDER BY seq"):
                    if event["turn_key"] and event["turn_key"] not in actual_turns:
                        continue
                    item={**dict(event),"audience":json.loads(event["audience"])}
                    output.write(json.dumps(item,ensure_ascii=False)+"\n")
        finally:
            db.close()
    write_json(destination/"summary.json",{"scoring_version":2,"runs":summary})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=Path("runtime/benchmarks"))
    parser.add_argument("--destination",type=Path,default=Path("roleplay_studio/results"))
    args=parser.parse_args()
    publish(args.source,args.destination)
