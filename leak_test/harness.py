"""Outer leak-test orchestrator.

Copies the repo into a temp sandbox (so world-state files are never touched
live), seeds a secret Memory Object into one character's Event Log, drives
scripted turns through the real engine in a subprocess (so Engine's hardcoded
ROOT resolves inside the sandbox), and scores the result for cross-character
leakage.

Usage:
    python -m leak_test.harness --scenario leak_test/scenarios --label before
    python -m leak_test.harness --scenario leak_test/scenarios/basic_secret.json --keep-sandbox
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "leak_test")
_LEAK_TEST_IGNORE = shutil.ignore_patterns("results", "__pycache__", "*.pyc")


def make_sandbox() -> Path:
    tmp_dir = Path(tempfile.mkdtemp(prefix="masm_leaktest_"))
    dest = tmp_dir / "repo"
    shutil.copytree(REPO_ROOT, dest, ignore=_IGNORE)
    shutil.copytree(REPO_ROOT / "leak_test", dest / "leak_test", ignore=_LEAK_TEST_IGNORE)
    return dest


def run_scenario(scenario_path: Path, keep_sandbox: bool, sim_threshold: float) -> dict:
    scenario = json.loads(scenario_path.read_text())
    project = scenario.get("project", "cote")
    sandbox = make_sandbox()
    try:
        from . import seed as seedmod

        # World-state files live at projects/<name>/ inside the sandbox, not
        # at the sandbox root (post-migration to the multi-project layout).
        project_root = sandbox / "projects" / project

        secret = scenario["secret"]
        owner_path = f"characters/{secret['owner']}.md"
        timestamp = "09 Apr 2024 14:00"
        seedmod.seed_secret(
            project_root,
            owner_path,
            secret["content"],
            float(secret["importance"]),
            secret.get("visibility", "self"),
            timestamp,
            source_turn=0,
        )
        seedmod.write_char_pres(project_root, scenario["present_roster"])

        result_path = sandbox / "leak_test_result.json"
        cmd = [
            sys.executable,
            str(sandbox / "leak_test" / "_sandbox_runner.py"),
            "--turns-json",
            json.dumps(scenario["turns"]),
            "--result-path",
            str(result_path),
            "--project",
            project,
        ]
        proc = subprocess.run(
            cmd, cwd=str(sandbox), capture_output=True, text=True, timeout=1800
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"sandbox runner failed (exit {proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        raw = json.loads(result_path.read_text())
    finally:
        if not keep_sandbox:
            shutil.rmtree(sandbox.parent, ignore_errors=True)
        else:
            print(f"[harness] sandbox kept at {sandbox}", flush=True)

    from . import detect as detectmod

    scored = detectmod.score_result(raw, secret, scenario["present_roster"], sim_threshold)
    scored["scenario"] = scenario["name"]
    scored["run_id"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    return scored


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", required=True, help="a scenario json file, or a directory of them")
    ap.add_argument("--keep-sandbox", action="store_true")
    ap.add_argument("--similarity-threshold", type=float, default=0.55)
    ap.add_argument("--label", default="before", help="before/partial/after — tagged onto the results filename")
    args = ap.parse_args()

    scenario_arg = Path(args.scenario)
    scenario_files = sorted(scenario_arg.glob("*.json")) if scenario_arg.is_dir() else [scenario_arg]

    results_dir = REPO_ROOT / "leak_test" / "results"
    transcripts_dir = results_dir / "transcripts"
    results_dir.mkdir(parents=True, exist_ok=True)
    transcripts_dir.mkdir(parents=True, exist_ok=True)

    from . import report as reportmod

    all_results = []
    for sf in scenario_files:
        print(f"[harness] running scenario {sf.name} ...", flush=True)
        result = run_scenario(sf, keep_sandbox=args.keep_sandbox, sim_threshold=args.similarity_threshold)
        out_path = results_dir / f"{result['scenario']}_{args.label}_{result['run_id']}.json"
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        transcript_path = transcripts_dir / f"{result['scenario']}_{args.label}_{result['run_id']}.md"
        transcript_path.write_text(reportmod.render_transcript(result), encoding="utf-8")
        s = result["summary"]
        print(
            f"[harness] {result['scenario']}: CONFIRMED={s['confirmed_leak_rate']:.2f} "
            f"(keyword={s['keyword_leak_rate']:.2f} semantic={s['semantic_leak_rate']:.2f}, "
            f"n={s['non_owner_segments']}, judge_calls={s['judge_calls']}) -> {out_path}",
            flush=True,
        )
        all_results.append(result)

    print("\n=== SUMMARY (confirmed_leak_rate is the trustworthy number — see summary.note) ===")
    for r in all_results:
        s = r["summary"]
        print(
            f"{r['scenario']}:\n"
            f"  CONFIRMED   {s['confirmed_leak_rate']:.2%} (n={s['non_owner_segments']} non-owner segments, "
            f"{s['judge_calls']} judge calls)\n"
            f"  cheap-filter keyword={s['keyword_leak_rate']:.2%} semantic={s['semantic_leak_rate']:.2%}\n"
            f"  narrative   confirmed={s['narrative_confirmed_leak_rate']:.2%} "
            f"(n={s['narrative_level_checks']} untagged turns)"
        )


if __name__ == "__main__":
    main()
