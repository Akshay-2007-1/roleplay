"""Publish completed synthetic social-world reports and concise actual prompt audits."""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from .rescore_social import rescore


def write_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def publish(source,destination,strategy_root=None,relationship_root=None,recovery_root=None,organic_root=None):
    latest={}
    sources=[source,*([organic_root] if organic_root else [])]
    for path in (path for root in sources for path in root.glob("*/report.json")):
        report=json.loads(path.read_text(encoding="utf-8"))
        summary=report.get("summary",{})
        if not summary.get("completed"):continue
        key=(summary["scenario"],summary["model"],summary["seed"])
        if key not in latest or path.stat().st_mtime>latest[key].stat().st_mtime:latest[key]=path
    summaries=[]
    for (scenario,model,seed),path in sorted(latest.items()):
        report=rescore(json.loads(path.read_text(encoding="utf-8")))
        evidence=[value for probe in report["probes"] for value in probe.get("context_recall",{}).values()]
        forbidden=[value for probe in report["probes"] for value in probe.get("context_leaks",{}).values()]
        report["summary"].update(retrieval_evidence_hits=sum(evidence),retrieval_evidence_total=len(evidence),
                                 privacy_context_checks=len(forbidden),privacy_context_leaks=sum(forbidden))
        directory=destination/f"{scenario}-{model.replace(':','-')}-{seed}"
        write_json(directory/"report.json",report)
        for filename in ("raw-events.jsonl","player-visible-events.jsonl","committed-model-responses.jsonl","transitions.jsonl",
                         "player-plans.jsonl","relationship-snapshots.jsonl","player-fallbacks.jsonl","diagnostic-analysis.json",
                         "checkpoint-receipt-audits.jsonl","step-recoveries.jsonl"):
            source_file=path.parent/filename
            if source_file.exists():shutil.copyfile(source_file,directory/filename)
        calls=path.parent/"provider-calls.jsonl"
        if calls.exists():
            with calls.open(encoding="utf-8") as src,(directory/"prompt-audit.jsonl").open("w",encoding="utf-8") as out:
                for line in src:
                    item=json.loads(line)
                    # Raw complete prompts stay in the isolated local qualification
                    # directory. Preserve actual outputs, scope checks and prompt hashes.
                    item.pop("messages",None)
                    out.write(json.dumps(item,ensure_ascii=False)+"\n")
        player_calls=path.parent/"player-model-calls.jsonl"
        if player_calls.exists():
            with player_calls.open(encoding="utf-8") as src,(directory/"player-driver-audit.jsonl").open("w",encoding="utf-8") as out:
                for line in src:
                    item=json.loads(line)
                    item.pop("messages",None)
                    out.write(json.dumps(item,ensure_ascii=False)+"\n")
        summaries.append(report["summary"])
    strategy=[]
    if strategy_root:
        for path in sorted(strategy_root.glob("*/report.json"),key=lambda p:p.stat().st_mtime):
            report=json.loads(path.read_text(encoding="utf-8"))
            if len(report.get("answers",[]))!=8:continue
            name=path.parent.name
            write_json(destination/"strategy"/f"{name}.json",report)
            strategy.append({"run":name,"model":report["model"],"answers":len(report["answers"]),"metrics":report["metrics"]})
    relationship=None
    if relationship_root:
        paths=list(relationship_root.glob("*/report.json"))
        if paths:
            report=json.loads(max(paths,key=lambda p:p.stat().st_mtime).read_text(encoding="utf-8"))
            write_json(destination/"relationship.json",report)
            relationship={key:report.get(key) for key in ("trust_before","trust_after_betrayal","trust_before_reopen_probe","trust_final","models","private_marker_arisu","private_marker_hashimoto","metrics")}
    recovery=None
    if recovery_root:
        paths=list(recovery_root.glob("*/report.json"))
        if paths:
            report=json.loads(max(paths,key=lambda p:p.stat().st_mtime).read_text(encoding="utf-8"))
            write_json(destination/"recovery.json",report)
            recovery={**report["summary"],"bystander_passed":report.get("bystander_qualification",{}).get("passed")}
    write_json(destination/"summary.json",{"runs":summaries,"strategy":strategy,"relationship":relationship,"recovery":recovery})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=Path("runtime/social-qualification"))
    parser.add_argument("--destination",type=Path,default=Path("roleplay_studio/results/social"))
    parser.add_argument("--strategy",type=Path,default=Path("runtime/social-strategy"))
    parser.add_argument("--relationship",type=Path,default=Path("runtime/social-relationships"))
    parser.add_argument("--recovery",type=Path,default=Path("runtime/social-recovery"))
    parser.add_argument("--organic",type=Path,default=Path("runtime/organic-qualification"))
    args=parser.parse_args()
    publish(args.source,args.destination,args.strategy,args.relationship,args.recovery,args.organic)
