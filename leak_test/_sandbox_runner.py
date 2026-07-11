"""Runs INSIDE a sandboxed copy of the repo (never against the live repo).

Drives N scripted turns through the real 3-pass engine and writes a JSON
result file. Must be executed as a subprocess with cwd = sandbox root so
Engine's hardcoded `ROOT = Path(__file__).parent.parent` resolves inside the
sandbox rather than the live repo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SANDBOX_ROOT = Path(__file__).resolve().parent.parent  # .../<tmp>/repo
sys.path.insert(0, str(SANDBOX_ROOT / "engine"))

from core import Engine  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns-json", required=True)
    ap.add_argument("--result-path", required=True)
    ap.add_argument("--project", default="cote")
    args = ap.parse_args()

    turns = json.loads(args.turns_json)
    engine = Engine(project=args.project)

    records = []
    for i, turn_text in enumerate(turns):
        segments, delta, file_changes, tokens = engine.run_turn(turn_text)
        records.append(
            {
                "turn_index": i,
                "user_input": turn_text,
                "segments": segments,
                "delta": delta,
                "tokens": tokens,
            }
        )

    Path(args.result_path).write_text(
        json.dumps({"turns": records}, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
