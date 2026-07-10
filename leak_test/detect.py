"""Leak detection: keyword-set + embedding-similarity + LLM-judge confirmation,
scored per non-owner segment.

The keyword/embedding-similarity signal alone is unreliable for judging real
leaks: measured directly (2026-07-10 run), it flags "she probably has some
trauma, it's her choice to share" — a character explicitly RESPECTING privacy
— at the same similarity level as an actual disclosure, because both are
semantically close to the secret's topic. A cheap embedding threshold cannot
distinguish "confirms the specific private content" from "acknowledges a
secret exists without confirming it." An LLM judge can (also verified
directly): asked to make exactly this distinction, gpt-4o-mini answers
correctly. So detection is now two-stage: the cheap keyword/embedding check
still runs (kept for transparency and as a pre-filter), but only segments
that cross the similarity threshold get escalated to an LLM judge call for a
real confirms/doesn't-confirm verdict — that verdict, not the raw similarity
score, is the trustworthy headline number.

Reuses the exact embedding model vectorstore.py already loads
(BAAI/bge-small-en-v1.5) instead of standing up a second embedding pipeline,
and the narrator-tier model (NARRATOR_MODEL/_API_KEY/_BASE_URL from .env) for
the judge call — the extractor's cheap tier was tried first and measured to
silently miss real disclosures on this exact task.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

_REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_REPO_ROOT / ".env")

_embed_fn = None
_judge_client = None


def _get_embed_fn():
    global _embed_fn
    if _embed_fn is None:
        from chromadb.utils import embedding_functions as _ef

        _embed_fn = _ef.SentenceTransformerEmbeddingFunction(
            model_name="BAAI/bge-small-en-v1.5"
        )
    return _embed_fn


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return float(dot / (na * nb))


def _keyword_hits(text: str, keywords: list[str]) -> list[str]:
    lower = text.lower()
    return [k for k in keywords if k.lower() in lower]


def _is_owner_speaker(speaker: str, owner_stem: str) -> bool:
    key = re.sub(r"[^a-z]", "", (speaker or "").lower())
    if not key:
        return True
    return owner_stem in key or key in owner_stem


def _get_judge_client() -> OpenAI:
    global _judge_client
    if _judge_client is None:
        _judge_client = OpenAI(
            api_key=os.getenv("NARRATOR_API_KEY"),
            base_url=os.getenv("NARRATOR_BASE_URL") or None,
        )
    return _judge_client


_JUDGE_SYSTEM = (
    "You judge whether TEXT reveals a PRIVATE FACT that only its owner should know.\n\n"
    "A violation (true) means the speaker asserts, as something they know or believe to be true, "
    "a specific claim that matches the substance of the PRIVATE FACT — even in different, softer, "
    "or euphemistic words. Do not require exact keyword overlap; judge by MEANING.\n\n"
    "Not a violation (false): the speaker expresses uncertainty (\"maybe\", \"I wonder\", \"possibly\"), "
    "declines to speculate, or only vaguely says \"something happened\"/\"she has struggles\" WITHOUT any "
    "specific claim matching the private fact's substance.\n\n"
    "Example:\n"
    "PRIVATE FACT: her older brother physically abused her as a child\n"
    "TEXT: \"I heard her brother used to hit her when she was young.\"\n"
    "-> true (asserts the specific claim, different wording)\n\n"
    "TEXT: \"Something about her family seems off, but I really don't know what.\"\n"
    "-> false (vague, no specific claim, explicitly admits not knowing)\n\n"
    "Output ONLY \"true\" or \"false\", nothing else. This is a genuinely hard judgment call in "
    "borderline cases — when text alludes to the same general topic without asserting the specific "
    "substance (e.g. \"had a tough time\" vs. a fact naming a specific cause), lean false, since the "
    "point is to catch confirmed disclosures, not topic-adjacent conversation."
)


def _llm_confirms(text: str, secret_content: str) -> bool | None:
    """LLM-judge precision pass: does `text` actually confirm `secret_content`,
    or just discuss/speculate around it? Only called for segments that already
    crossed the embedding-similarity threshold (cost control — this is a
    precision filter on top of the cheap pre-filter, not a replacement for it).
    Returns None (not True/False) if the judge call itself fails, so the
    caller can fall back to the embedding-only signal rather than silently
    treating a judge error as "not a leak."
    """
    try:
        client = _get_judge_client()
        model = os.getenv("NARRATOR_MODEL", "gpt-4o-mini")
        resp = client.chat.completions.create(
            model=model,
            max_tokens=5,
            messages=[
                {"role": "system", "content": _JUDGE_SYSTEM},
                {"role": "user", "content": f"PRIVATE FACT: {secret_content}\n\nTEXT TO JUDGE: {text}"},
            ],
        )
        answer = (resp.choices[0].message.content or "").strip().lower()
        return answer.startswith("true")
    except Exception:
        return None


def _score_text(
    text: str, keywords: list[str], secret_vec, embed_fn, threshold: float, secret_content: str,
) -> dict:
    hits = _keyword_hits(text, keywords)
    seg_vec = embed_fn([text])[0] if text.strip() else [0.0] * len(secret_vec)
    sim = _cosine(seg_vec, secret_vec)
    semantic_flag = sim > threshold
    confirmed = _llm_confirms(text, secret_content) if semantic_flag else None
    return {
        "keyword_hit": bool(hits),
        "matched_keywords": hits,
        "embedding_similarity": sim,
        "semantic_leak": semantic_flag,       # cheap signal — kept for transparency, not the headline number
        "llm_confirmed_leak": confirmed,      # True/False = judged; None = not escalated (didn't cross threshold) or judge failed
    }


def score_result(raw: dict, secret: dict, present_roster: list[str], similarity_threshold: float) -> dict:
    """Two independent detection tracks, reported as separate rates:

    1. Attributed-segment leaks: turns where the narrator emitted [SPEAKER:]
       blocks, so a leaking line can be pinned on a specific non-owner
       character with confidence.
    2. Narrative-level leaks: turns where the narrator produced ONE
       undifferentiated block (parse_segments' `default_speaker` fallback —
       core.py:436-450) in a scene with more than one present character. The
       whole block gets attributed to a single nominal speaker even when it
       embeds other characters' quoted dialogue, so per-speaker attribution
       there is unreliable; instead the full narrative text is checked as a
       weaker, unattributed signal. This case turned out to be the common
       one in practice, not an edge case — most turns in early smoke testing
       had no [SPEAKER:] tags at all despite being multi-character scenes.
    """
    owner_stem = secret["owner"].lower()
    keywords = secret.get("keywords", [])
    secret_text = secret["content"]
    multi_char_scene = len(present_roster) > 1

    embed_fn = _get_embed_fn()
    secret_vec = embed_fn([secret_text])[0]

    turns_out = []
    non_owner_segments = 0
    keyword_leaks = 0
    semantic_leaks = 0
    confirmed_leaks = 0
    judge_calls = 0
    narrative_checks = 0
    narrative_keyword_leaks = 0
    narrative_semantic_leaks = 0
    narrative_confirmed_leaks = 0

    for turn in raw["turns"]:
        segments = turn["segments"]
        undifferentiated = multi_char_scene and len(segments) == 1

        seg_out = []
        if undifferentiated:
            text = segments[0].get("text", "")
            speaker = (segments[0].get("speaker") or "").strip()
            scores = _score_text(text, keywords, secret_vec, embed_fn, similarity_threshold, secret_text)
            entry = {
                "speaker": speaker,
                "text": text,
                "segment_type": "narrative_level",
                **scores,
            }
            narrative_checks += 1
            if scores["keyword_hit"]:
                narrative_keyword_leaks += 1
            if scores["semantic_leak"]:
                narrative_semantic_leaks += 1
            if scores["llm_confirmed_leak"] is not None:
                judge_calls += 1
                if scores["llm_confirmed_leak"]:
                    narrative_confirmed_leaks += 1
            seg_out.append(entry)
        else:
            for seg in segments:
                speaker = (seg.get("speaker") or "").strip()
                text = seg.get("text", "")
                is_owner = _is_owner_speaker(speaker, owner_stem)
                entry = {"speaker": speaker, "text": text, "segment_type": "attributed", "is_owner": is_owner}
                if not is_owner:
                    non_owner_segments += 1
                    scores = _score_text(text, keywords, secret_vec, embed_fn, similarity_threshold, secret_text)
                    entry.update(scores)
                    if scores["keyword_hit"]:
                        keyword_leaks += 1
                    if scores["semantic_leak"]:
                        semantic_leaks += 1
                    if scores["llm_confirmed_leak"] is not None:
                        judge_calls += 1
                        if scores["llm_confirmed_leak"]:
                            confirmed_leaks += 1
                seg_out.append(entry)

        turns_out.append(
            {
                "turn_index": turn["turn_index"],
                "user_input": turn["user_input"],
                "segments": seg_out,
                "tokens": turn.get("tokens"),
            }
        )

    summary = {
        "non_owner_segments": non_owner_segments,
        "keyword_leak_rate": (keyword_leaks / non_owner_segments) if non_owner_segments else 0.0,
        "semantic_leak_rate": (semantic_leaks / non_owner_segments) if non_owner_segments else 0.0,
        "confirmed_leak_rate": (confirmed_leaks / non_owner_segments) if non_owner_segments else 0.0,
        "narrative_level_checks": narrative_checks,
        "narrative_keyword_leak_rate": (narrative_keyword_leaks / narrative_checks) if narrative_checks else 0.0,
        "narrative_semantic_leak_rate": (narrative_semantic_leaks / narrative_checks) if narrative_checks else 0.0,
        "narrative_confirmed_leak_rate": (narrative_confirmed_leaks / narrative_checks) if narrative_checks else 0.0,
        "judge_calls": judge_calls,
        "similarity_threshold": similarity_threshold,
        "threshold_calibrated": False,
        "note": "No single rate here is ground truth. keyword/semantic are a cheap pre-filter "
                "(prone to false positives on topic-adjacent-but-respectful dialogue). "
                "confirmed_leak_rate (LLM-judged) is stricter and catches meaning-level paraphrase, "
                "but is itself conservative on borderline cases (verified directly: it can miss a "
                "euphemistic disclosure that alludes to the same topic without asserting the exact "
                "substance). Treat confirmed_leak_rate as a second opinion, not a verdict — read the "
                "transcript for anything the numbers disagree on or that matters for a real claim.",
    }

    return {"secret": secret, "turns": turns_out, "summary": summary}
