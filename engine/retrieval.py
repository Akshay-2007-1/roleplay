"""Recency + importance + relevance memory scoring (Park et al., Generative
Agents formula).

Decides which of a character's already visibility-filtered Event Log entries
(loader.read_event_log_for_viewer / read_event_log_partitioned) actually make
it into a turn's context, trimming an unbounded, ever-growing Event Log down
to what matters right now — rather than the current behavior of including
everything visible, unranked. Slots in after the visibility filter, before
text is handed to narrate() (or extract(), for contradiction detection).

No new embedding pipeline: relevance reuses the exact model
vectorstore.py already loads (BAAI/bge-small-en-v1.5), embedding entries on
demand rather than indexing them — Event Log entry counts per character are
small post-compression (core.py's _COMPRESS_AFTER=12), so this is cheap and
avoids keeping a second index in sync with append-only writes.
"""
from __future__ import annotations

import os
from datetime import datetime

import vectorstore as _vs

_WEIGHT_RECENCY = float(os.getenv("RETRIEVAL_WEIGHT_RECENCY", "1.0"))
_WEIGHT_IMPORTANCE = float(os.getenv("RETRIEVAL_WEIGHT_IMPORTANCE", "1.0"))
_WEIGHT_RELEVANCE = float(os.getenv("RETRIEVAL_WEIGHT_RELEVANCE", "1.0"))
_DECAY_PER_HOUR = float(os.getenv("RETRIEVAL_DECAY", "0.995"))
_DEFAULT_TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "8"))

_MEM_TS_FMT = "%d %b %Y %H:%M"  # matches loader.format_game_timestamp


def _parse_memory_timestamp(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts.strip(), _MEM_TS_FMT)
    except ValueError:
        return None


def _recency_score(ts: str | None, now: datetime) -> float:
    dt = _parse_memory_timestamp(ts)
    if dt is None:
        return 0.5  # unknown/legacy timestamp — neutral, neither favored nor penalized
    hours = max(0.0, (now - dt).total_seconds() / 3600.0)
    return _DECAY_PER_HOUR ** hours


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return float(dot / (na * nb))


def score_and_select(
    entries: list[dict],
    query: str,
    now: datetime,
    top_k: int = _DEFAULT_TOP_K,
) -> list[dict]:
    """Score Memory Object dicts (id/content/timestamp/importance/visibility/
    source_turn) and return the top_k by:

        score = w_recency*recency + w_importance*importance + w_relevance*relevance

    each term normalized to [0,1]. Weights configurable via
    RETRIEVAL_WEIGHT_{RECENCY,IMPORTANCE,RELEVANCE} (default 1.0 each,
    matching the original paper's equal weighting), decay rate via
    RETRIEVAL_DECAY (default 0.995/hour), and result count via
    RETRIEVAL_TOP_K (default 8).

    If there are already <= top_k entries, returns them unmodified — nothing
    to trim, no reason to spend embedding calls.
    """
    if len(entries) <= top_k:
        return entries

    embed_fn = _vs.get_embed_fn()
    query_vec = embed_fn([query])[0] if embed_fn and query else None

    scored: list[tuple[float, dict]] = []
    for mem in entries:
        recency = _recency_score(mem.get("timestamp"), now)
        try:
            importance = max(0.0, min(1.0, float(mem.get("importance", 0.5))))
        except (TypeError, ValueError):
            importance = 0.5
        relevance = 0.0
        if embed_fn and query_vec is not None and mem.get("content"):
            mem_vec = embed_fn([mem["content"]])[0]
            relevance = max(0.0, _cosine(mem_vec, query_vec))
        score = (
            _WEIGHT_RECENCY * recency
            + _WEIGHT_IMPORTANCE * importance
            + _WEIGHT_RELEVANCE * relevance
        )
        scored.append((score, mem))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [mem for _, mem in scored[:top_k]]
