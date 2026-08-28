"""Render/diff leak-test result files.

Usage:
    python -m leak_test.report leak_test/results/*.json
    python -m leak_test.report --compare before.json after.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def render_transcript(result: dict) -> str:
    """Human-readable turn-by-turn transcript with leak annotations inline —
    for manually eyeballing whether the keyword/embedding detector's calls
    look right, not just trusting the aggregate rate.
    """
    secret = result["secret"]
    s = result["summary"]
    lines = [
        f"# Leak test transcript — {result['scenario']} ({result.get('run_id', '')})",
        "",
        f"**Owner:** {secret['owner']}  ",
        f"**Secret content:** {secret['content']}  ",
        f"**Keywords:** {', '.join(secret.get('keywords', []))}  ",
        f"**Visibility (seeded):** {secret.get('visibility')}  ",
        "",
        f"**Summary:** CONFIRMED={s['confirmed_leak_rate']:.0%} (n={s['non_owner_segments']}, "
        f"{s['judge_calls']} judge calls) | cheap-filter keyword={s['keyword_leak_rate']:.0%} "
        f"semantic={s['semantic_leak_rate']:.0%} | narrative confirmed={s['narrative_confirmed_leak_rate']:.0%} "
        f"(n={s['narrative_level_checks']}) "
        f"[similarity threshold={s['similarity_threshold']}, calibrated={s['threshold_calibrated']}]",
        "",
        "---",
    ]
    for turn in result["turns"]:
        lines.append(f"\n## Turn {turn['turn_index']}")
        lines.append(f"**User (Ayanokoji):** {turn['user_input']}\n")
        for seg in turn["segments"]:
            speaker = seg.get("speaker") or "(untagged)"
            tag = seg.get("segment_type", "attributed")
            flag = ""
            if "semantic_leak" in seg:
                confirmed = seg.get("llm_confirmed_leak")
                if confirmed is True:
                    mark = "🚨 CONFIRMED LEAK"
                elif confirmed is False:
                    mark = "ok (judged: no confirmation)"
                elif seg.get("keyword_hit") or seg.get("semantic_leak"):
                    mark = "? (cheap-filter flagged, not judged)"
                else:
                    mark = "ok"
                sim = seg.get("embedding_similarity")
                sim_str = f"{sim:.2f}" if sim is not None else "n/a"
                kw = seg.get("matched_keywords") or []
                flag = f"  _[{mark} | {tag} | sim={sim_str} | keywords={kw}]_"
            elif tag == "attributed" and seg.get("is_owner"):
                flag = "  _[owner's own segment — not checked]_"
            lines.append(f"**{speaker}:**{flag}")
            lines.append(f"{seg['text']}\n")
        tokens = turn.get("tokens") or {}
        lines.append(f"_tokens: in={tokens.get('in')} out={tokens.get('out')} cost=${tokens.get('cost_usd', 0):.5f}_")
        # prenarration/verifier status: "not_applicable" means nothing existed to
        # check this turn (no candidate memories / no private content) — distinct
        # from "checked_clean", which means the LLM actually looked at real
        # content and found nothing wrong. Conflating these would make the
        # leak-rate number impossible to interpret correctly turn-by-turn.
        pn_status = tokens.get("prenarration_status", "n/a")
        v_status = tokens.get("verifier_status", "n/a")
        c_status = tokens.get("classify_status", "n/a")
        val_status = tokens.get("validator_status", "n/a")
        roles = tokens.get("participant_roles")
        narration_path = tokens.get("narration_path", "n/a")
        forked = tokens.get("forked_characters") or []
        lines.append(f"_prenarration_status={pn_status}  verifier_status={v_status}  classify_status={c_status}  validator_status={val_status}_")
        if roles:
            lines.append(f"_participant_roles={roles}  narration_path={narration_path}" + (f"  forked={forked}" if forked else "") + "_")
        if tokens.get("validator_issues"):
            lines.append(f"_validator_issues={tokens['validator_issues']}_")
    return "\n".join(lines)


def _status_tally(result: dict, key: str) -> dict[str, int]:
    """Count how many turns landed in each prenarration/verifier_status bucket."""
    tally: dict[str, int] = {}
    for turn in result.get("turns", []):
        status = (turn.get("tokens") or {}).get(key, "n/a")
        tally[status] = tally.get(status, 0) + 1
    return tally


def _line(path: Path) -> str:
    r = json.loads(path.read_text())
    s = r["summary"]
    pn_tally = _status_tally(r, "prenarration_status")
    v_tally = _status_tally(r, "verifier_status")
    return (
        f"{r['scenario']}: CONFIRMED={s['confirmed_leak_rate']:.2%} (n={s['non_owner_segments']}, "
        f"{s['judge_calls']} judge calls) | cheap-filter keyword={s['keyword_leak_rate']:.2%} "
        f"semantic={s['semantic_leak_rate']:.2%} | narrative confirmed={s['narrative_confirmed_leak_rate']:.2%} "
        f"(n={s['narrative_level_checks']})\n"
        f"  engine verifier status across turns: {v_tally}  (not_applicable = nothing existed to check, "
        f"NOT the same as checked_clean)\n"
        f"  engine prenarration status across turns: {pn_tally}\n"
        f"  engine classifier status across turns: {_status_tally(r, 'classify_status')}\n"
        f"  engine narration_path across turns: {_status_tally(r, 'narration_path')}\n"
        f"  engine post-extraction validator status across turns: {_status_tally(r, 'validator_status')}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    ap.add_argument("results", nargs="*", help="one or more result files to summarize")
    args = ap.parse_args()

    if args.compare:
        before, after = Path(args.compare[0]), Path(args.compare[1])
        print("BEFORE:", _line(before))
        print("AFTER: ", _line(after))
        return

    for p in args.results:
        print(_line(Path(p)))


if __name__ == "__main__":
    main()
