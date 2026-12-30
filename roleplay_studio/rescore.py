"""Re-evaluate saved model replies without repeating or modifying API outputs."""
import argparse
import json
from pathlib import Path

from .benchmark import score_probe


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",nargs="+",type=Path)
    args=parser.parse_args()
    for path in args.files:
        data=json.loads(path.read_text(encoding="utf-8"))
        scores=[score_probe({**p,"original_passed":p.get("original_passed",p.get("passed"))}) for p in data.get("probes",[])]
        by_name={p["name"]:p for p in scores}
        turns=[{**turn,"probe":by_name[turn["probe"]["name"]]} if turn.get("probe") else turn for turn in data["turns"]]
        result={**data,"turns":turns,"probes":scores,"scoring_version":2}
        if data.get("summary"):
            result["summary"]={**data["summary"],"probes_passed":sum(p["passed"] for p in scores),
                               "probes_total":len(scores),"output_leaks":sum(sum(p.get("leaks",{}).values()) for p in scores)}
        destination=path.with_name(path.stem+".rescored.json")
        destination.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(destination, sum(p["passed"] for p in scores),"/",len(scores))

if __name__=="__main__":main()
