"""Leak detection: keyword-set + embedding-similarity, scored per non-owner segment.

Two rates are reported separately rather than blended into one — they measure
different failure modes (blunt verbatim leak vs. paraphrased/semantic leak),
and blending them would hide which one is actually driving the number.

Reuses the exact embedding model vectorstore.py already loads
(BAAI/bge-small-en-v1.5) instead of standing up a second embedding pipeline.
"""
from __future__ import annotations

import re

_embed_fn = None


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


def _score_text(text: str, keywords: list[str], secret_vec, embed_fn, threshold: float) -> dict:
    hits = _keyword_hits(text, keywords)
    seg_vec = embed_fn([text])[0] if text.strip() else [0.0] * len(secret_vec)
    sim = _cosine(seg_vec, secret_vec)
    return {
        "keyword_hit": bool(hits),
        "matched_keywords": hits,
        "embedding_similarity": sim,
        "semantic_leak": sim > threshold,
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
    narrative_checks = 0
    narrative_keyword_leaks = 0
    narrative_semantic_leaks = 0

    for turn in raw["turns"]:
        segments = turn["segments"]
        undifferentiated = multi_char_scene and len(segments) == 1

        seg_out = []
        if undifferentiated:
            text = segments[0].get("text", "")
            speaker = (segments[0].get("speaker") or "").strip()
            scores = _score_text(text, keywords, secret_vec, embed_fn, similarity_threshold)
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
            seg_out.append(entry)
        else:
            for seg in segments:
                speaker = (seg.get("speaker") or "").strip()
                text = seg.get("text", "")
                is_owner = _is_owner_speaker(speaker, owner_stem)
                entry = {"speaker": speaker, "text": text, "segment_type": "attributed", "is_owner": is_owner}
                if not is_owner:
                    non_owner_segments += 1
                    scores = _score_text(text, keywords, secret_vec, embed_fn, similarity_threshold)
                    entry.update(scores)
                    if scores["keyword_hit"]:
                        keyword_leaks += 1
                    if scores["semantic_leak"]:
                        semantic_leaks += 1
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
        "narrative_level_checks": narrative_checks,
        "narrative_keyword_leak_rate": (narrative_keyword_leaks / narrative_checks) if narrative_checks else 0.0,
        "narrative_semantic_leak_rate": (narrative_semantic_leaks / narrative_checks) if narrative_checks else 0.0,
        "similarity_threshold": similarity_threshold,
        "threshold_calibrated": False,
    }

    return {"secret": secret, "turns": turns_out, "summary": summary}
