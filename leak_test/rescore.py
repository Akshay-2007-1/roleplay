"""Re-score an existing result file (already-generated dialogue, unchanged)
with the current detect.py logic. Lets before/after comparisons stay
apples-to-apples across detector improvements without re-spending
narrator/extractor tokens re-running turns that already happened — only new
cost is LLM-judge calls for segments that cross the similarity threshold.

Usage:
    python -m leak_test.rescore leak_test/results/<file>.json \
        --scenario leak_test/scenarios/<name>.json --label rescored
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import detect as detectmod
from . import report as reportmod

_RESULTS_DIR = Path(__file__).resolve().parent / "results"


def rescore(result_path: Path, scenario_path: Path, similarity_threshold: float = 0.55) -> dict:
    old = json.loads(result_path.read_text())
    scenario = json.loads(scenario_path.read_text())
    raw = {
        "turns": [
            {
                "turn_index": t["turn_index"],
                "user_input": t["user_input"],
                "segments": [{"speaker": s.get("speaker"), "text": s.get("text")} for s in t["segments"]],
                "tokens": t.get("tokens"),
            }
            for t in old["turns"]
        ]
    }
    scored = detectmod.score_result(raw, old["secret"], scenario["present_roster"], similarity_threshold)
    scored["scenario"] = old["scenario"]
    scored["run_id"] = old.get("run_id", "")
    return scored


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("result", help="existing result json to re-score")
    ap.add_argument("--scenario", required=True, help="original scenario json (for present_roster)")
    ap.add_argument("--label", default="rescored")
    ap.add_argument("--similarity-threshold", type=float, default=0.55)
    args = ap.parse_args()

    scored = rescore(Path(args.result), Path(args.scenario), args.similarity_threshold)

    transcripts_dir = _RESULTS_DIR / "transcripts"
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    out_path = _RESULTS_DIR / f"{scored['scenario']}_{args.label}_{scored['run_id']}.json"
    out_path.write_text(json.dumps(scored, indent=2), encoding="utf-8")
    transcript_path = transcripts_dir / f"{scored['scenario']}_{args.label}_{scored['run_id']}.md"
    transcript_path.write_text(reportmod.render_transcript(scored), encoding="utf-8")

    s = scored["summary"]
    print(
        f"{scored['scenario']}: CONFIRMED={s['confirmed_leak_rate']:.2%} "
        f"(n={s['non_owner_segments']}, {s['judge_calls']} judge calls) -> {out_path}"
    )


if __name__ == "__main__":
    main()
