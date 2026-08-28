"""Pre-narration relevance pass — Pass 1.5, between the navigator and the
narrator.

Plain cosine-similarity retrieval (retrieval.py's `relevance` term) is a
known-weak proxy for "is this memory actually worth including this turn" —
confirmed directly while building the leak-test harness's detector, which
needed an LLM judge to catch what embedding similarity alone missed (it
conflates "confirms this" with "topically near this"). This pass applies the
same fix here: an LLM call makes the final relevance call over an
embedding-coarse-filtered candidate set, instead of trusting cosine
similarity as the last word.

One consolidated call per turn (not one per present character) to bound
cost — input is short id+content candidate lines, output is just the ids to
keep, so this stays cheap relative to the narrator call itself.

Real, honest limitation: this pass is precision-only, not recall-restoring.
It can only DROP candidates the coarse embedding filter already found — it
can never surface a memory the coarse filter excluded in the first place. If
the true best match scores outside core.py's _COARSE_CANDIDATE_K cutoff
(easy for an old, oddly-phrased, or highly-specific memory once Event Logs
grow unboundedly — compression was deliberately removed, see core.py), this
pass never even sees it, no matter how good its judgment is. The retrieval
formula's `importance` term is the only existing partial mitigation (a
memory scored highly important at creation can still surface even with weak
query-relevance) — there is no fix here for recall itself; widening
_COARSE_CANDIDATE_K is the blunt lever, and a smarter one (e.g. query-type-
aware retrieval for "first/earliest" style questions) is unimplemented
future work.
"""
from __future__ import annotations

import json

from openai import OpenAI

from extractor import _clean_json


def select_relevant_memories(
    client: OpenAI,
    model: str,
    user_input: str,
    candidates_by_owner: dict[str, dict[str, list[dict]]],
    world_facts: list[dict] | None = None,
    max_tokens: int = 500,
) -> tuple[set[str] | None, dict, str]:
    """candidates_by_owner: {owner_stem: {"shared": [Memory Object, ...],
    "private": [Memory Object, ...]}} — already coarse-filtered by
    retrieval.score_and_select, this is a precision pass on top, not a
    replacement for it.

    world_facts is passed as READ-ONLY CONTEXT ONLY (not filtered, never
    dropped) — World Canon Facts are deliberately always-included in full
    regardless of relevance (that's their entire purpose: unconditionally
    known, not gated). Including them here just lets the model judge
    character-memory relevance with awareness of what's already globally
    known, avoiding redundant selections.

    Returns (selected_ids, tokens, status), scoped ONLY to candidates_by_owner's
    memory ids — world_facts ids are never included or excluded by this
    function. selected_ids is:
      - a set of id strings to keep (may be empty — "nothing is relevant"
        is a valid, respected answer, not a failure)
      - None if the call itself failed — callers should fall back to
        keeping the coarse (embedding-filtered) set as-is, not drop
        everything, consistent with this project's "never fail a turn
        because a nice-to-have failed" pattern (_safe_extra_paths,
        vectorstore's fallback-to-unfiltered).

    status distinguishes WHY selected_ids looks the way it does — this
    matters because "no candidates existed to filter" and "the LLM looked at
    real candidates and kept/dropped them" are different outcomes that must
    not collapse into the same reported result (this conflation previously
    made it impossible to tell, from the outside, whether an empty result
    meant "nothing to check" or "checked and rejected everything"):
      - "not_applicable": rows was empty — no LLM call was made at all,
        there was nothing to filter.
      - "checked": the LLM call ran and returned a (possibly empty) id set.
      - "call_failed": the call raised/returned unparseable output.
    """
    rows: list[tuple[str, str, str, str]] = []
    for owner, buckets in candidates_by_owner.items():
        for tier in ("shared", "private"):
            for mem in buckets.get(tier, []):
                rows.append((mem["id"], owner, tier, mem["content"]))

    if not rows:
        return set(), {"in": 0, "out": 0}, "not_applicable"

    candidates_block = "\n".join(
        f"- id={cid} owner={owner} ({tier}): {content}" for cid, owner, tier, content in rows
    )
    world_block = ""
    if world_facts:
        world_block = "\n\nALREADY GLOBALLY KNOWN (context only, not something you select — always included):\n" + "\n".join(
            f"- {f['content']}" for f in world_facts
        )
    system = (
        "You select which candidate memories are actually relevant and worth including "
        "in a narrator's context for THIS turn, given the player's message. Candidates were "
        "already coarsely pre-filtered by embedding similarity — your job is a precision pass: "
        "drop anything only superficially/topically similar but not actually useful for "
        "responding to this specific message, and keep anything genuinely relevant even if "
        "phrased very differently from the message. When in doubt, prefer including a candidate "
        "over dropping it — this is a recall-preserving filter, not an aggressive cut. "
        'Output ONLY a raw JSON array of the "id" values to KEEP, e.g. ["id1", "id2"]. '
        "Output [] if none are relevant. No markdown, no explanation."
    )
    user_content = f"PLAYER MESSAGE: {user_input}\n\nCANDIDATES:\n{candidates_block}{world_block}"

    try:
        response = client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        )
        usage = response.usage
        tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
        parsed = json.loads(_clean_json(response.choices[0].message.content))
        if isinstance(parsed, list):
            return {str(x) for x in parsed}, tokens, "checked"
        return None, tokens, "call_failed"
    except Exception:
        return None, {"in": 0, "out": 0}, "call_failed"
