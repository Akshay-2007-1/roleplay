"""Shared turn logic — used by both api.py (web) and main.py (CLI)."""
import os
import re
import json
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from paths import get_root, set_project, REPO_ROOT, current_project, list_projects

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")  # shared across all projects, never per-project

from openai import OpenAI
from loader import (
    read, read_header_only, parse_frontmatter, dump_frontmatter,
    ensure_character_exists, ensure_record_exists, read_record_header,
    format_game_timestamp, parse_game_datetime, build_identity_table,
    read_event_log_partitioned, read_event_log_for_viewer, read_world_facts,
    world_facts_path,
)
from narrator import narrate
from extractor import navigate, extract, verify_narrative, classify_participants, validate_delta
from writer import apply_delta
import vectorstore as _vs
import retrieval as _retrieval
import prenarration

LOG_KEEP = 20


def dialogue_log_path() -> Path:
    return get_root() / "dialogue_log.jsonl"


# Per-project predetermined character roster + canonical bios, loaded from
# projects/<name>/seed_characters.json — hardcoded bios so free models can't
# hallucinate them. Seeded at engine startup; bios survive full_reset. Replaces
# what used to be a single COTE-only module-level dict; each project supplies
# its own seed file in the same {stem: {name, bio, aliases}} shape.
def _load_known_chars() -> dict[str, dict]:
    seed_path = get_root() / "seed_characters.json"
    if not seed_path.is_file():
        return {}
    try:
        return json.loads(seed_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}



# Per-request network limits. A hung connection must not stall a whole turn —
# fail fast, then let the fallback chain try the next provider.
_REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "90"))   # seconds
_MAX_RETRIES = int(os.getenv("REQUEST_MAX_RETRIES", "2"))


def _is_retriable(e: Exception) -> bool:
    """True for errors worth failing over to the next provider in the chain.

    Covers rate-limit / out-of-credit responses AND transient network faults
    (timeouts, connection resets) so a flaky primary doesn't kill the turn.
    """
    s = str(e).lower()
    cls = type(e).__name__.lower()
    return (
        "429" in s or "402" in s or "rate_limit" in s or "rate limit" in s
        or "credits" in s or "overloaded" in s or "503" in s or "502" in s
        or "timeout" in s or "timed out" in cls or "timeout" in cls
        or "connection" in cls or "apiconnection" in cls
    )


class _CompletionsProxy:
    def __init__(self, owner: "FallbackClient") -> None:
        self._owner = owner

    def create(self, **kwargs):
        return self._owner._create(**kwargs)


class _ChatProxy:
    def __init__(self, owner: "FallbackClient") -> None:
        self.completions = _CompletionsProxy(owner)


_FallbackEntry = tuple["OpenAI", str]


class FallbackClient:
    """Primary client with a multi-provider fallback chain.

    On any rate-limit / credit error the next (client, model) in the chain is
    tried. The winning entry sticks for the rest of the session.
    """

    def __init__(self, primary: OpenAI, chain: list[_FallbackEntry]) -> None:
        self._primary = primary
        self._chain = chain
        self._chain_idx = -1   # -1 = primary; 0+ = index into chain
        self.chat = _ChatProxy(self)

    def _create(self, **kwargs):
        if self._chain_idx >= 0:
            client, model = self._chain[self._chain_idx]
            kwargs["model"] = model
            return client.chat.completions.create(**kwargs)

        last_exc: Exception = RuntimeError("no providers available")
        try:
            return self._primary.chat.completions.create(**kwargs)
        except Exception as e:
            if not (_is_retriable(e) and self._chain):
                raise
            last_exc = e
            print(f"  [primary failed ({type(e).__name__}) — trying fallback chain]", flush=True)

        for idx, (client, model) in enumerate(self._chain):
            try:
                kwargs["model"] = model
                result = client.chat.completions.create(**kwargs)
                self._chain_idx = idx
                print(f"  [fallback: now using {model}]", flush=True)
                return result
            except Exception as ex:
                if _is_retriable(ex):
                    last_exc = ex
                    print(f"  [{model} failed ({type(ex).__name__}) — trying next]", flush=True)
                    continue
                raise
        raise last_exc


def _mk_openai(api_key: str, base_url: str | None) -> OpenAI:
    """Construct an OpenAI client with a bounded timeout + retry budget."""
    return OpenAI(
        api_key=api_key,
        base_url=base_url or None,
        timeout=_REQUEST_TIMEOUT,
        max_retries=_MAX_RETRIES,
    )


def _build_fallback_chain() -> list[_FallbackEntry]:
    """Build the ordered fallback chain from whatever keys are present in .env."""
    chain: list[_FallbackEntry] = []

    # ── OpenRouter (multi-model) ───────────────────────────────────────────
    or_key = os.getenv("OPENROUTER_API_KEY")
    if or_key:
        or_client = _mk_openai(or_key, "https://openrouter.ai/api/v1")
        env_models = os.getenv("OPENROUTER_MODELS", "")
        or_models = [m.strip() for m in env_models.split(",") if m.strip()] or [
            "openrouter/auto",
        ]
        for m in or_models:
            chain.append((or_client, m))

    # ── NVIDIA API (nvapi- key, free tier) ────────────────────────────────
    nv_key = os.getenv("NVIDIA_API_KEY")
    if nv_key:
        nv_client = _mk_openai(nv_key, "https://integrate.api.nvidia.com/v1")
        nv_models = os.getenv("NVIDIA_MODELS", "meta/llama-3.3-70b-instruct")
        for m in [m.strip() for m in nv_models.split(",") if m.strip()]:
            chain.append((nv_client, m))

    # ── Google Gemini (free tier — generous last resort) ──────────────────
    gemini_key = os.getenv("GEMINI_API_KEY")
    if gemini_key:
        gemini_client = _mk_openai(
            gemini_key,
            "https://generativelanguage.googleapis.com/v1beta/openai/",
        )
        gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        chain.append((gemini_client, gemini_model))

    return chain


def _build_client(key_var: str, url_var: str) -> FallbackClient:
    api_key = os.getenv(key_var) or os.getenv("NARRATOR_API_KEY")
    base_url = os.getenv(url_var) or os.getenv("NARRATOR_BASE_URL")
    if not api_key:
        raise RuntimeError(f"{key_var} not set in .env")
    primary = _mk_openai(api_key, base_url)
    return FallbackClient(primary, _build_fallback_chain())


def _build_char_key_table(names: dict[str, str]) -> str:
    """Canonical surname-key → full name table for extractor/navigator prompts.

    Built from build_identity_table()'s `names` map (every character file on
    disk), not just the hardcoded KNOWN_CHARS — so a grandfathered character
    created before KNOWN_CHARS existed (e.g. tanaka) still gets a correct key.
    """
    lines = ["CANONICAL CHARACTER KEYS (use ONLY these stems for char_pres_add):"]
    for stem, name in sorted(names.items()):
        first = name.split()[0]
        lines.append(f"  {stem} → {name}  (first name: {first})")
    lines.append("  (For any character NOT in this list, use their real surname in lowercase.)")
    return "\n".join(lines)


def _build_canon_block(known_chars: dict[str, dict]) -> str:
    """Immutable canonical bios + voice/behavior notes for all known
    characters — stable narrator prefix (cached). `voice` is optional per
    character (a few short speech-style/physical-tell bullets, the same
    level of detail SOUL.md used to hand-write for exactly one character) —
    every seeded character can have one, not just a single hardcoded example.
    """
    parts = []
    for d in known_chars.values():
        block = f"### {d['name']}\n{d['bio']}"
        if d.get("voice"):
            block += f"\nVoice: {d['voice']}"
        parts.append(block)
    return "\n\n".join(parts)


# ── Cost meter ────────────────────────────────────────────────────────────────
# Per-million-token USD prices, overridable per role via .env. Defaults track the
# feasability-report figures (narrator≈Sonnet-class, extractor≈Haiku-class). These
# are ESTIMATES for the on-screen meter only — your provider invoice is authoritative.
def _price(var: str, default: float) -> float:
    try:
        return float(os.getenv(var, default))
    except (TypeError, ValueError):
        return default


_PRICES = {
    "narrator": {
        "in":  _price("NARRATOR_PRICE_IN", 3.0),
        "out": _price("NARRATOR_PRICE_OUT", 15.0),
    },
    "extractor": {
        "in":  _price("EXTRACTOR_PRICE_IN", 1.0),
        "out": _price("EXTRACTOR_PRICE_OUT", 5.0),
    },
}


def _cost_usd(tokens: dict, role: str) -> float:
    """Estimated USD cost of one pass given its token usage and role pricing."""
    p = _PRICES.get(role, _PRICES["extractor"])
    return (tokens.get("in", 0) * p["in"] + tokens.get("out", 0) * p["out"]) / 1_000_000


def _filter_absent_for_navigator(
    user_input: str,
    all_absent: dict[str, str],
    semantic: dict[str, str],
) -> dict[str, str]:
    """Combine semantic results with explicit name mentions for the navigator.

    The navigator needs absent headers for characters referenced by name in
    the message; semantic search covers topic-based relevance. This union
    keeps Pass 1 context bounded while ensuring named characters are never
    silently dropped from routing.
    """
    words = {w.lower() for w in re.findall(r'\b\w+\b', user_input)}
    result = dict(semantic)
    for p, h in all_absent.items():
        if p in result:
            continue
        if Path(p).stem.lower() in words:
            result[p] = h
            continue
        for line in h.splitlines():
            if line.strip().lower().startswith("name:"):
                name_words = {w.lower() for w in line.split(":", 1)[1].split()}
                if name_words & words:
                    result[p] = h
                break
    return result


# Navigator may only pull world files from these directories. Anything else
# (SOUL.md, .env, ../ escapes, absolute paths) is dropped before it can be read
# into the narrator prompt.
_ALLOWED_EXTRA_DIRS = ("characters/", "records/", "arcs/")
_MAX_EXTRA_FILES = int(os.getenv("MAX_EXTRA_FILES", "8"))


def _safe_extra_paths(paths, exclude: set[str]) -> list[str]:
    """Filter navigator-returned paths to safe, existing, deduped world files."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths or []:
        if not isinstance(raw, str):
            continue
        p = raw.strip().lstrip("/")
        if not p or p in seen or p in exclude:
            continue
        if ".." in p or "\\" in p or not p.endswith(".md"):
            continue
        if not p.startswith(_ALLOWED_EXTRA_DIRS):
            continue
        if not (get_root() / p).is_file():
            continue
        seen.add(p)
        out.append(p)
        if len(out) >= _MAX_EXTRA_FILES:
            break
    return out


def _verify_arrivals_in_narrative(
    delta: dict, narrative: str, alias_table: dict[str, str], variant_table: dict[str, set[str]]
) -> dict:
    """Drop char_pres_add / char_mentioned_add entries the narrative never names.

    The extractor (esp. cheap models) hallucinates characters "entering" the scene
    who were never written in. A character cannot physically arrive — or be
    substantively discussed — if the narrator's text doesn't mention them under
    ANY of their known names/aliases (build_identity_table — canonical_id, file
    stem, full name, first name, and every declared alias), so phantoms never
    reach Char_Pres.md and a nickname doesn't get mistaken for an unseen name.
    """
    words = {w.lower() for w in re.findall(r'\b\w+\b', narrative or "")}

    def _named(entry: str) -> bool:
        raw_key = entry.split("(")[0].strip().lower().replace(" ", "_")
        norm = re.sub(r"[^a-z]", "", raw_key)
        canonical = alias_table.get(norm, norm)
        tokens = variant_table.get(canonical, {norm})
        return bool(tokens & words)

    for field in ("char_pres_add", "char_mentioned_add"):
        raw = delta.get(field)
        if not isinstance(raw, list):
            continue
        kept, dropped = [], []
        for e in raw:
            if isinstance(e, str) and _named(e):
                kept.append(e)
            elif isinstance(e, str):
                dropped.append(e)
        if dropped:
            print(f"  [arrival guard: dropped phantom {field} {dropped}]", flush=True)
        delta[field] = kept
    return delta


_SPEAKER_RE = re.compile(r'\[SPEAKER:\s*([^\]]+)\]', re.IGNORECASE)


def parse_segments(narrative: str, default_speaker: str) -> list[dict]:
    """Split [SPEAKER: Name] blocks into per-character segments."""
    parts = _SPEAKER_RE.split(narrative)
    if len(parts) == 1:
        return [{"speaker": default_speaker, "text": narrative.strip()}]
    segments = []
    if parts[0].strip():
        segments.append({"speaker": default_speaker, "text": parts[0].strip()})
    for i in range(1, len(parts), 2):
        if i + 1 < len(parts):
            name = parts[i].strip()
            text = parts[i + 1].strip()
            if text:
                segments.append({"speaker": name, "text": text})
    return segments or [{"speaker": default_speaker, "text": narrative.strip()}]


def parse_char_pres(content: str) -> list[str]:
    """Return file paths for physically present characters (## Present section, or all for legacy flat format)."""
    if "## Present" in content:
        paths, in_present = [], False
        for line in content.splitlines():
            stripped = line.strip()
            if stripped == "## Present":
                in_present = True
                continue
            if stripped.startswith("## ") and in_present:
                break
            if in_present and stripped.startswith("- ") and "(" in stripped and ")" in stripped:
                paths.append(stripped[stripped.index("(") + 1: stripped.index(")")])
        return paths
    # Legacy flat format
    paths = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("- ") and "(" in line and ")" in line:
            paths.append(line[line.index("(") + 1: line.index(")")])
    return paths


def parse_mentioned_chars(content: str) -> list[str]:
    """Return file paths for mentioned (off-screen referenced) characters."""
    if "## Mentioned" not in content:
        return []
    paths, in_mentioned = [], False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped == "## Mentioned":
            in_mentioned = True
            continue
        if stripped.startswith("## ") and in_mentioned:
            break
        if in_mentioned and stripped.startswith("- ") and "(" in stripped and ")" in stripped:
            paths.append(stripped[stripped.index("(") + 1: stripped.index(")")])
    return paths


# Coarse candidate pool size — deliberately wider than the final
# RETRIEVAL_TOP_K, since the pre-narration LLM pass (prenarration.py) makes
# the real precision cut on top of this; the embedding filter here only
# needs to cast a wide enough net that nothing genuinely relevant gets
# excluded before the LLM even sees it. NOT scientifically tuned — a real
# recall ceiling exists here (see prenarration.py's module docstring): the
# LLM pass can only subtract from what this coarse filter already found, it
# can never surface something excluded here. Widened from an initial 20 to
# 30 as cheap insurance (short candidate lines, still a fraction of the
# narrator call's own cost) — raise further if testing shows things getting
# missed, at the cost of a slightly larger pre-narration call.
_COARSE_CANDIDATE_K = 30


def _strip_bio_sections(body: str) -> str:
    """Remove # Background and # Biography sections from body text."""
    for section in ("Background", "Biography"):
        lines = body.splitlines()
        out, in_sec = [], False
        for line in lines:
            if line.strip() == f"# {section}":
                in_sec = True
            elif in_sec and re.match(r'^# [^#]', line):
                in_sec = False
            if not in_sec:
                out.append(line)
        body = "\n".join(out)
    return body


def _gather_present_character_candidates(
    path: str, query: str, now, known_chars: dict[str, dict],
) -> tuple[str, list[dict], list[dict]]:
    """Coarse-gather a present character's SHARED/PRIVATE Event Log candidates
    (embedding-filtered, wide net) for the pre-narration relevance pass to
    make the final cut over. Returns (header_text, shared_candidates,
    private_candidates) — Memory Object dicts, not yet rendered to text.

    header_text skips the # Background/# Biography bio when this character is
    already covered by the cached canon block (known_chars) — otherwise that
    same bio text gets paid for twice every turn: once cheaply via the cached
    canon block, once at full uncached price here. Characters NOT in
    known_chars (e.g. a grandfathered character with no canon entry) keep
    their bio here since it's the only place it exists.
    """
    header = read_header_only(path)
    if Path(path).stem in known_chars:
        kv, body = parse_frontmatter(header)
        body = _strip_bio_sections(body).strip()
        header = dump_frontmatter(kv) + ("\n\n" + body if body else "")
    shared, private = read_event_log_partitioned(path)
    shared = _retrieval.score_and_select(shared, query, now, top_k=_COARSE_CANDIDATE_K)
    private = _retrieval.score_and_select(private, query, now, top_k=_COARSE_CANDIDATE_K)
    return header, shared, private


def _render_present_character(header: str, shared: list[dict], private: list[dict]) -> tuple[str, list[str]]:
    """Build a present character's narrator-context text from an already-
    finalized SHARED/PRIVATE selection (post pre-narration pass), partitioned
    into a [SHARED] Event Log block (vis:all — safe for anyone present to
    reference) and a [PRIVATE] block (self/restricted — framed with a hard
    non-disclosure instruction; SOUL.md rule 12 is the corresponding
    narrator-side rule).

    This is the isolation-fix partition: previously every present character's
    FULL file (including private Event Log content) was concatenated into one
    prompt with no distinction at all between what's shared and what's
    private. On the (common-case) single shared-call path this is still true —
    per-speaker generation for every turn was ruled out on cost grounds — so
    the private content is still physically in the prompt there; the
    partition + the verifier (see verify_narrative) are what make that path a
    mitigation rather than nothing. When a genuine cross-character visibility
    conflict is detected (see _detect_fork_conflicts), affected RESPOND
    characters instead get a real per-viewer-filtered call — see
    _render_character_block_for_viewer and _narrate_turn — which is a hard
    exclusion, not a framing.

    Returns (formatted_text, private_fact_strings) — the fact strings feed
    the verifier so it knows what NOT to expect from non-owner segments.
    """
    parts = [header]
    if shared:
        shared_text = "\n".join(f"- {m['content']}" for m in shared)
        parts.append(f"# Event Log [SHARED — known to everyone present]\n{shared_text}")
    private_facts = [m["content"] for m in private]
    if private_facts:
        private_text = "\n".join(f"- {f}" for f in private_facts)
        parts.append(
            "# Event Log [PRIVATE — belongs ONLY to this character; no other "
            "character's dialogue may reference, paraphrase, or act as though "
            f"they know this]\n{private_text}"
        )
    return "\n\n".join(parts), private_facts


def _authorized_viewers(mem: dict, owner_stem: str) -> set[str] | None:
    """Who is allowed to know this memory: the owner always, plus (for a
    restricted, non-"all" visibility) whoever is named in the comma-list
    tag. Returns None for vis == "all" (sentinel: not a restricted memory —
    callers should treat it as universally visible rather than call this at
    all; only present as a defensive fallback)."""
    vis = mem.get("visibility", "self")
    if vis == "all":
        return None
    if vis == "self":
        return {owner_stem}
    return {k.strip().lower() for k in vis.split(",")} | {owner_stem}


def _detect_fork_conflicts(
    private_final_by_stem: dict[str, list[dict]], respond_stems: set[str],
) -> set[str]:
    """Item 3's trigger condition: does this turn's (already pre-narration-
    filtered) candidate set contain any memory that is private to one present
    character AND excludes another present RESPOND character? Reuses the
    per-owner shared/private split already built for Pass 2 — no new data
    gathering.

    Returns the set of RESPOND stems that need their own forked, per-viewer-
    filtered generation call this turn (the memory's owner, if RESPOND, plus
    whichever RESPOND character(s) are excluded from it). Empty set = no
    conflict — stay on the single shared-call path exactly as before, which
    is the common case (most turns involve one or two characters with no
    private facts at odds with each other).
    """
    affected: set[str] = set()
    for owner, mems in private_final_by_stem.items():
        for m in mems:
            authorized = _authorized_viewers(m, owner)
            if authorized is None:
                continue
            excluded_respond = {r for r in respond_stems if r != owner and r not in authorized}
            if excluded_respond:
                if owner in respond_stems:
                    affected.add(owner)
                affected |= excluded_respond
    return affected


def _render_character_block_for_viewer(
    header: str, shared: list[dict], private: list[dict], viewer_stem: str, owner_stem: str,
) -> str:
    """Render one present character's context block as seen by a SPECIFIC
    viewer — used only on the forked path (see _narrate_turn). Unlike
    _render_present_character (which includes an owner's full private bucket,
    framed but not removed, for whoever else shares the SAME call), this is a
    true per-viewer hard filter: a private memory the viewer isn't authorized
    for is simply never in that viewer's prompt at all, not merely labeled
    "not yours" and left for the model to (hopefully) respect.
    """
    parts = [header]
    if shared:
        shared_text = "\n".join(f"- {m['content']}" for m in shared)
        parts.append(f"# Event Log [SHARED — known to everyone present]\n{shared_text}")
    if viewer_stem == owner_stem:
        visible_private = private
    else:
        visible_private = [m for m in private if viewer_stem in (_authorized_viewers(m, owner_stem) or set())]
    if visible_private:
        private_text = "\n".join(f"- {m['content']}" for m in visible_private)
        parts.append(
            f"# Event Log [PRIVATE — known to {owner_stem} and specific others, including you]\n{private_text}"
        )
    return "\n\n".join(parts)


def _narrate_turn(
    narrator_client, narrator_model: str, soul: str, scene: str, canon: str, cache: bool,
    world_facts: list[dict] | None, extra_files: dict[str, str], absent_headers: dict[str, str],
    mentioned_chars: dict[str, str], user_input: str, recent_turns: list[dict],
    participant_roles: dict[str, str], headers: dict[str, str],
    shared_final_by_stem: dict[str, list[dict]], private_final_by_stem: dict[str, list[dict]],
    in_scope_paths: list[str], regeneration_note: str = "",
) -> tuple[str, dict, str, list[str]]:
    """Item 3: conditional forking. Default is the existing single shared
    narrator call, UNCHANGED (Pass 3/narrate() itself is never modified) —
    this function only decides, per turn, whether to call it once with
    everyone in-scope, or multiple times with per-viewer-filtered slices.

    Returns (narrative, tokens, narration_path, forked_stems).
    narration_path is "single_call" (the common case, identical behavior to
    before this feature existed) or "forked". forked_stems is the list of
    RESPOND stems that got their own call (empty on the single_call path) —
    logged per-turn so a real fork-rate can be reported, not just pass/fail.
    """
    tokens = {"in": 0, "out": 0}
    stem_of = {p: Path(p).stem for p in in_scope_paths}
    respond_stems = {
        stem_of[p] for p in in_scope_paths
        if participant_roles.get(stem_of[p], "RESPOND") == "RESPOND"
    }
    affected = _detect_fork_conflicts(private_final_by_stem, respond_stems)

    def _shared_present_chars(paths: list[str]) -> dict[str, str]:
        """Render a set of characters who will share ONE narrator call
        (either the whole in-scope roster on the no-conflict path, or the
        residual leftover group after RESPOND-forking).

        _detect_fork_conflicts only ever forks a RESPOND character out of a
        shared call — it has no mechanism for two characters who are BOTH
        SILENT_UPDATE (never in respond_stems, so never "excluded" from
        anyone's perspective per that function's definition). Without this,
        two SILENT_UPDATE characters holding mutually exclusive private
        secrets would still land together in one call with both private
        buckets framed-but-not-removed via _render_present_character —
        exactly the single-shared-prompt exposure this project exists to
        fix, just relocated to whichever pair of characters isn't RESPOND
        this turn. So here, independent of the fork decision: a private
        memory is only included in a character's render if EVERY other
        character sharing THIS SAME call is authorized for it — closing the
        gap for any pair, not just RESPOND pairs, without adding a call.
        """
        stems_in_call = {stem_of[p] for p in paths}
        result = {}
        for p in paths:
            owner_stem = stem_of[p]
            co_present = stems_in_call - {owner_stem}
            safe_private = []
            for m in private_final_by_stem[owner_stem]:
                authorized = _authorized_viewers(m, owner_stem)
                if authorized is not None and (co_present - authorized):
                    continue  # someone else sharing this call isn't authorized — drop it
                safe_private.append(m)
            result[p] = _render_present_character(headers[p], shared_final_by_stem[owner_stem], safe_private)[0]
        return result

    if not affected:
        narrative, tok = narrate(
            narrator_client, narrator_model, soul=soul, scene=scene,
            present_chars=_shared_present_chars(in_scope_paths), extra_files=extra_files,
            absent_headers=absent_headers, mentioned_chars=mentioned_chars,
            user_message=user_input, recent_turns=recent_turns, canon=canon,
            cache=cache, regeneration_note=regeneration_note, world_facts=world_facts,
        )
        tokens["in"] += tok["in"]; tokens["out"] += tok["out"]
        return narrative, tokens, "single_call", []

    # Forked path: one call per affected RESPOND character, each with a
    # genuinely per-viewer-filtered context — plus one residual shared call
    # for everyone NOT implicated in a conflict (unaffected RESPOND
    # characters + all SILENT_UPDATE characters), so a conflict between two
    # characters doesn't silence a third, uninvolved one.
    narratives: list[str] = []
    residual_paths = [p for p in in_scope_paths if stem_of[p] not in affected]
    if residual_paths:
        narrative_r, tok_r = narrate(
            narrator_client, narrator_model, soul=soul, scene=scene,
            present_chars=_shared_present_chars(residual_paths), extra_files=extra_files,
            absent_headers=absent_headers, mentioned_chars=mentioned_chars,
            user_message=user_input, recent_turns=recent_turns, canon=canon,
            cache=cache, regeneration_note=regeneration_note, world_facts=world_facts,
        )
        tokens["in"] += tok_r["in"]; tokens["out"] += tok_r["out"]
        if narrative_r.strip():
            narratives.append(narrative_r)

    for viewer_stem in sorted(affected):
        viewer_path = next(p for p in in_scope_paths if stem_of[p] == viewer_stem)
        present_chars_for_viewer = {
            viewer_path: _render_character_block_for_viewer(
                headers[viewer_path], shared_final_by_stem[viewer_stem], private_final_by_stem[viewer_stem],
                viewer_stem, viewer_stem,
            )
        }
        # Other present characters are folded into this viewer's extra_files
        # (background reference), not present_chars — keeps each fork's
        # generated dialogue attributed mainly to its own viewer instead of
        # duplicating another RESPOND character's line across two forks.
        # Their content is still the same true per-viewer-filtered render, so
        # this is a labeling choice, not a data-isolation weakening.
        extra_files_for_viewer = dict(extra_files)
        for p in in_scope_paths:
            if p == viewer_path:
                continue
            other_stem = stem_of[p]
            extra_files_for_viewer[p] = _render_character_block_for_viewer(
                headers[p], shared_final_by_stem[other_stem], private_final_by_stem[other_stem],
                viewer_stem, other_stem,
            )
        narrative_v, tok_v = narrate(
            narrator_client, narrator_model, soul=soul, scene=scene,
            present_chars=present_chars_for_viewer, extra_files=extra_files_for_viewer,
            absent_headers=absent_headers, mentioned_chars=mentioned_chars,
            user_message=user_input, recent_turns=recent_turns, canon=canon,
            cache=cache, regeneration_note=regeneration_note, world_facts=world_facts,
        )
        tokens["in"] += tok_v["in"]; tokens["out"] += tok_v["out"]
        if narrative_v.strip():
            narratives.append(narrative_v)

    return "\n\n".join(narratives), tokens, "forked", sorted(affected)


def _load_log() -> list[dict]:
    path = dialogue_log_path()
    if not path.exists():
        return []
    messages = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                messages.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return messages[-LOG_KEEP:]


def _save_log(messages: list[dict]) -> None:
    dialogue_log_path().write_text(
        "\n".join(json.dumps(m, ensure_ascii=False) for m in messages[-LOG_KEEP:]) + "\n",
        encoding="utf-8",
    )


def test_transcript_path() -> Path:
    return get_root() / "test_transcript.jsonl"


def _append_test_transcript(record: dict) -> None:
    """Separate, per-project, NEVER-trimmed append-only log — purely for later
    human (or assistant) review of how a testing session went. Distinct from
    dialogue_log.jsonl, which stays exactly as it was (the engine's rolling
    LOG_KEEP=20 context window) — this file is never read back by the engine
    itself and never truncated.
    """
    with test_transcript_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


class Engine:
    def __init__(self, project: str = "cote") -> None:
        # Activate the project BEFORE any read()/get_root()-dependent call —
        # everything below resolves paths relative to whichever project is
        # active. _vs.reset() forces vectorstore's chromadb singleton to
        # rebuild against this project's own .chroma_db rather than staying
        # pointed at whatever project was active before (paths.py itself
        # can't call this directly — importing vectorstore there would be a
        # circular import, so the caller does both together).
        set_project(project)
        _vs.reset()
        self.project = project
        self.known_chars: dict[str, dict] = _load_known_chars()

        self.narrator_client = _build_client("NARRATOR_API_KEY", "NARRATOR_BASE_URL")
        self.extractor_client = _build_client("EXTRACTOR_API_KEY", "EXTRACTOR_BASE_URL")
        self.narrator_model = os.getenv("NARRATOR_MODEL", "llama-3.3-70b-versatile")
        self.extractor_model = os.getenv("EXTRACTOR_MODEL") or self.narrator_model
        self.soul = read("SOUL.md")
        self.arc_index = read("arcs/arc_index.md")
        # Immutable canon block folded into the narrator's stable (cacheable) prefix.
        # Default on: it grounds the narrator against hallucination and pushes the
        # stable prefix past the provider's cache threshold. Set CACHE_CANON_IN_SYSTEM=
        # false to drop it (e.g. on a backend with no prompt caching, to save tokens).
        self.canon_block = (
            _build_canon_block(self.known_chars)
            if os.getenv("CACHE_CANON_IN_SYSTEM", "true").lower() in ("1", "true", "yes")
            else ""
        )
        # Explicit cache_control breakpoints. Off by default (automatic prefix caching
        # already works on supporting backends); enable for native Anthropic-style APIs.
        self.cache_enabled = os.getenv("ENABLE_PROMPT_CACHE", "false").lower() in ("1", "true", "yes")
        self.full_log: list[dict] = _load_log()
        self.recent_turns: list[dict] = [{"role": m["role"], "content": m["content"]} for m in self.full_log[-4:]]
        # Serialize turns so a double-send can't race on full_log / file writes.
        self._turn_lock = threading.Lock()
        # Cumulative cost/budget meter — persisted per-project (cost_meter.json),
        # not just in-memory, so it survives restarts and switching projects and
        # back shows that project's own true cumulative spend, not conflated with
        # whichever project happened to be active most recently. Explicit reset
        # endpoints still zero it (and the zeroed state gets persisted too).
        self.session_tokens, self.session_cost, self.session_turns = self._load_cost_meter()
        # Extra extractor-side tokens spent inside a turn (bio enrichment, memory
        # compression). Reset at the start of each turn, folded into the meter.
        self._extra_tokens: dict = {"in": 0, "out": 0}
        # Monotonic turn counter — Memory Object provenance (source_turn), independent
        # of full_log's LOG_KEEP trimming so it stays accurate across a long session.
        self.turn_counter: int = 0
        # True for a session started with a hand-picked roster (start_session) —
        # no character may enter or exit for the rest of that session, regardless
        # of what Pass 3 infers. False (default/legacy full_reset) behaves as before.
        self.roster_locked: bool = False
        self._seed_known_characters()
        self._refresh_identity_table()
        self._build_vector_index()

    def _refresh_identity_table(self) -> None:
        """(Re)build the character-identity resolution table from every
        character file's frontmatter (canonical_id, aliases, name). Called at
        startup and after full_reset() so freshly seeded/edited identity
        fields are always reflected — single source of truth for name
        resolution across the navigator's CHAR_KEY_TABLE, the arrival guard,
        and (in writer.py) char_pres_add validation.
        """
        identity = build_identity_table()
        self._alias_table = identity["aliases"]
        self._variant_table = identity["variants"]
        self.char_key_table = _build_char_key_table(identity["names"])

    def _resolve_roster(self, paths: list[str]) -> list[str]:
        """Predefined-roster gate: only create a character stub for a path
        whose file already exists or whose stem is part of the pre-seeded
        KNOWN_CHARS roster. A name that resolves to neither is logged as an
        unresolved mention and dropped instead of silently spinning up a new
        character file — dynamic onboarding of genuinely new characters is
        explicit future work, not part of this build. (writer.py's
        char_pres_add validation is the primary gate for NEW adds; this is a
        defensive second check for whatever Char_Pres.md already contains.)
        """
        kept = []
        for p in paths:
            stem = Path(p).stem
            if (get_root() / p).exists() or stem in self.known_chars:
                ensure_character_exists(p)
                kept.append(p)
            else:
                print(f"  [roster: unresolved mention '{p}' — predefined roster only, no file created]", flush=True)
        return kept

    def _track_extra(self, response) -> None:
        """Accumulate token usage from an auxiliary extractor call into this turn."""
        usage = getattr(response, "usage", None)
        if usage:
            self._extra_tokens["in"] += getattr(usage, "prompt_tokens", 0) or 0
            self._extra_tokens["out"] += getattr(usage, "completion_tokens", 0) or 0

    @property
    def is_new_session(self) -> bool:
        return len(self.full_log) == 0

    @property
    def exchange_count(self) -> int:
        return len(self.full_log) // 2

    def run_turn(self, user_input: str):
        """Run one turn under the turn lock. Returns (segments, delta, file_changes, tokens)."""
        with self._turn_lock:
            self._extra_tokens = {"in": 0, "out": 0}
            return self._run_turn(user_input)

    def _run_turn(self, user_input: str):
        """Run 3 passes. Returns (segments, delta, file_changes, tokens)."""
        self.turn_counter += 1
        scene = read("SCENE.md")
        scene_kv, _ = parse_frontmatter(scene)
        game_now = parse_game_datetime(scene_kv.get("game_datetime"))
        char_pres_content = read("Char_Pres.md")
        char_paths = parse_char_pres(char_pres_content)
        mentioned_paths = parse_mentioned_chars(char_pres_content)

        char_paths = self._resolve_roster(char_paths)
        mentioned_paths = self._resolve_roster(mentioned_paths)

        present_set = set(char_paths)
        mentioned_set = set(mentioned_paths)
        present_headers = {p: read_header_only(p) for p in char_paths}
        mentioned_chars: dict[str, str] = {p: read_header_only(p) for p in mentioned_paths}

        absent_headers: dict[str, str] = {}
        for cf in sorted((get_root() / "characters").glob("*.md")):
            if cf.stem == "USER":
                continue
            path_str = f"characters/{cf.name}"
            if path_str not in present_set and path_str not in mentioned_set:
                absent_headers[path_str] = read_header_only(path_str)

        # Semantic filtering: reduce absent_headers for both navigator and narrator.
        # Navigator gets semantic results + any chars explicitly named in the message.
        # Narrator gets semantic results only (already name-filtered in narrator.py).
        all_absent_headers = absent_headers
        semantic_absent = _vs.find_relevant_absent(
            query=user_input,
            absent_headers=absent_headers,
            exclude_paths=present_set | mentioned_set,
        )
        navigator_absent = _filter_absent_for_navigator(user_input, all_absent_headers, semantic_absent)

        # Record headers for present characters (navigator uses these to decide
        # whether to load full record files when money/items are mentioned)
        record_headers: dict[str, str] = {}
        for p in char_paths:
            rec_path = f"records/bank/{Path(p).stem}.md"
            try:
                record_headers[rec_path] = read_record_header(rec_path)
            except FileNotFoundError:
                pass

        nar_tokens = {"in": 0, "out": 0}
        ext_tokens = {"in": 0, "out": 0}

        # ── Pass 1 (Caller): classify each present character this turn ─────
        # RESPOND / SILENT_UPDATE / UNAFFECTED, replacing the previous
        # behavior of treating every physically-present character identically
        # regardless of whether this turn actually involves them. Cheap tier,
        # same client/model as navigate()/extract() — a routing decision, not
        # a judgment call needing narrator-tier reasoning. Additive only for
        # now: this labels participants but does not yet change what gets
        # built/sent downstream (that's the forking logic layered on top of
        # this classification, not part of this step).
        participant_roles, tok_cls, classify_status = classify_participants(
            self.extractor_client, self.extractor_model,
            user_message=user_input, present_headers=present_headers,
            recent_turns=self.recent_turns, char_key_table=self.char_key_table,
        )
        ext_tokens["in"] += tok_cls["in"]; ext_tokens["out"] += tok_cls["out"]

        # ── Pass 1: Navigate ───────────────────────────────────────────────
        extra_paths: list[str] = []
        try:
            extra_paths, tok1 = navigate(
                self.extractor_client, self.extractor_model,
                scene=scene,
                char_pres=char_pres_content,
                arc_index=self.arc_index,
                present_headers=present_headers,
                absent_headers=navigator_absent,
                record_headers=record_headers,
                user_message=user_input,
                char_key_table=self.char_key_table,
            )
            ext_tokens["in"] += tok1["in"]; ext_tokens["out"] += tok1["out"]
        except Exception as e:
            print(f"  [navigator: {e}]", flush=True)

        # Sanitize navigator output before it reaches the (paid) narrator prompt:
        # only existing world files, no path traversal, deduped, hard-capped. A
        # misbehaving cheap model cannot bloat the narrator call or read stray files.
        # read_header_only() strips # Event Log — absent characters routed in as
        # "extra reference" shouldn't expose their private event history to the
        # narrator at all; it's a no-op for record/arc files, which have no Event
        # Log section to strip.
        extra_files: dict[str, str] = {}
        for p in _safe_extra_paths(extra_paths, exclude=present_set):
            try:
                extra_files[p] = read_header_only(p)
            except (FileNotFoundError, OSError):
                pass

        # World Canon Facts — globally known, not scoped to any one character
        # (e.g. "the semester has advanced to Year 2"). Always included in
        # full, never retrieval-trimmed/pre-narration-filtered; expected to
        # stay small/foundational.
        world_facts = read_world_facts()

        # ── Pass 1.5: Pre-narration relevance pass ──────────────────────────
        # Plain cosine similarity (retrieval.py) is a wide, cheap net — good
        # for a coarse cut, known-weak as the FINAL relevance judgment (same
        # lesson learned building the leak-test harness's detector). One LLM
        # call, narrator-tier, across all IN-SCOPE present characters' coarse
        # candidates at once (not one call per character) to bound cost.
        #
        # UNAFFECTED characters (Pass 1 classifier) are excluded here entirely
        # — nothing happened to them this turn, so there's no reason to spend
        # retrieval/prenarration/narrator tokens describing them. RESPOND and
        # SILENT_UPDATE characters both stay in scope: SILENT_UPDATE doesn't
        # speak, but the narrator should still be able to portray their
        # visible reaction/demeanor, and the extractor can still update their
        # memory/trust afterward via the existing Pass 3 pipeline.
        in_scope_paths = [
            p for p in char_paths
            if participant_roles.get(Path(p).stem, "RESPOND") != "UNAFFECTED"
        ]
        headers: dict[str, str] = {}
        candidates_by_owner: dict[str, dict[str, list[dict]]] = {}
        for p in in_scope_paths:
            header, shared_c, private_c = _gather_present_character_candidates(p, user_input, game_now, self.known_chars)
            headers[p] = header
            candidates_by_owner[Path(p).stem] = {"shared": shared_c, "private": private_c}

        selected_ids, tokpn, prenarration_status = prenarration.select_relevant_memories(
            self.narrator_client, self.narrator_model, user_input, candidates_by_owner, world_facts,
        )
        nar_tokens["in"] += tokpn["in"]; nar_tokens["out"] += tokpn["out"]

        shared_final_by_stem: dict[str, list[dict]] = {}
        private_final_by_stem: dict[str, list[dict]] = {}
        private_by_owner: dict[str, list[str]] = {}
        for p in in_scope_paths:
            stem = Path(p).stem
            buckets = candidates_by_owner[stem]
            if selected_ids is None:
                # Pass failed — fall back to the coarse embedding-filtered set
                # as-is rather than dropping everything.
                shared_final, private_final = buckets["shared"], buckets["private"]
            else:
                shared_final = [m for m in buckets["shared"] if m["id"] in selected_ids]
                private_final = [m for m in buckets["private"] if m["id"] in selected_ids]
            shared_final_by_stem[stem] = shared_final
            private_final_by_stem[stem] = private_final
            private_by_owner[stem] = [m["content"] for m in private_final]

        # ── Pass 2: Narrate (single shared call, or conditionally forked) ──
        # Item 3: the common case is still exactly one shared narrator call
        # across all in-scope present characters, unchanged from before. Only
        # when a genuine cross-character visibility conflict is detected
        # (_detect_fork_conflicts, reusing the per-owner split above) does
        # this fork the affected RESPOND character(s) into their own
        # per-viewer-filtered calls. Pass 3/narrate() itself is never modified
        # — _narrate_turn only decides how many times to call it and with
        # what data.
        narrative, tok2, narration_path, forked_stems = _narrate_turn(
            self.narrator_client, self.narrator_model, self.soul, scene, self.canon_block,
            self.cache_enabled, world_facts, extra_files, semantic_absent, mentioned_chars,
            user_input, self.recent_turns, participant_roles, headers,
            shared_final_by_stem, private_final_by_stem, in_scope_paths,
        )
        nar_tokens["in"] += tok2["in"]; nar_tokens["out"] += tok2["out"]
        if narration_path == "forked":
            print(f"  [narration: forked for {forked_stems}]", flush=True)

        # ── Pass 2.5: Verify (best-effort, not a structural guarantee on the
        # single-call path; a real hard guarantee against cross-character
        # leakage on the forked path, since forked calls never receive
        # unauthorized private content in the first place) ─────────────────
        # On the single-call path the narrator physically received PRIVATE
        # content (framed, not omitted). This is a second, independent check:
        # does any non-owner segment disclose it anyway? One regeneration
        # attempt with a corrective note, then a mechanical redaction
        # fallback — bounded cost, no infinite loop.
        #
        # Uses the NARRATOR client/model, not the extractor's cheap tier — measured
        # directly: the extractor-tier model (gpt-4.1-nano) silently missed a clear,
        # specific disclosure ("scars from her middle school days" vs. the seeded
        # secret "middle-school bullying left permanent scars") on the exact same
        # prompt gpt-4o-mini caught correctly. This judgment task needs narrator-tier
        # capability; routing/extraction-tier is not enough, no matter how the prompt
        # is worded. Verifier calls are 1-2 per turn, so the cost delta is negligible.
        try:
            violations, tokv, verifier_status = verify_narrative(
                self.narrator_client, self.narrator_model, narrative, private_by_owner,
            )
            nar_tokens["in"] += tokv["in"]; nar_tokens["out"] += tokv["out"]
        except Exception as e:
            violations = []
            verifier_status = "call_failed"
            print(f"  [verifier: {e}]", flush=True)

        if violations:
            note = "\n".join(
                f"- You revealed {v.get('owner')}'s private fact ({v.get('fact')}) via: "
                f"\"{v.get('evidence')}\" — do not repeat that; only {v.get('owner')} may "
                "reference their own private information."
                for v in violations if isinstance(v, dict)
            )
            print(f"  [verifier: {len(violations)} violation(s) — regenerating]", flush=True)
            narrative2, tok2b, _, _ = _narrate_turn(
                self.narrator_client, self.narrator_model, self.soul, scene, self.canon_block,
                self.cache_enabled, world_facts, extra_files, semantic_absent, mentioned_chars,
                user_input, self.recent_turns, participant_roles, headers,
                shared_final_by_stem, private_final_by_stem, in_scope_paths,
                regeneration_note=note,
            )
            nar_tokens["in"] += tok2b["in"]; nar_tokens["out"] += tok2b["out"]
            try:
                violations2, tokv2, verifier_status = verify_narrative(
                    self.narrator_client, self.narrator_model, narrative2, private_by_owner,
                )
                nar_tokens["in"] += tokv2["in"]; nar_tokens["out"] += tokv2["out"]
            except Exception as e:
                violations2 = []
                verifier_status = "call_failed"
                print(f"  [verifier retry: {e}]", flush=True)

            if not violations2:
                narrative = narrative2
            else:
                # Redaction fallback: strip whatever evidence quotes we can find
                # verbatim rather than loop indefinitely. Best-effort — the
                # verifier's "evidence" is itself LLM-generated and may not be an
                # exact substring; anything not found is left as a residual leak,
                # which the leak-test harness's AFTER measurement will surface.
                print(f"  [verifier: {len(violations2)} violation(s) persist — redacting]", flush=True)
                for v in violations2:
                    if not isinstance(v, dict):
                        continue
                    evidence = (v.get("evidence") or "").strip()
                    if evidence and evidence in narrative2:
                        narrative2 = narrative2.replace(evidence, "[REDACTED]")
                narrative = narrative2

        # Derive speaker before persisting so it lands in the log
        speaker = "Narrator"
        if char_paths:
            try:
                kv, _ = parse_frontmatter(read(char_paths[0]))
                speaker = kv.get("name", Path(char_paths[0]).stem.replace("_", " ").title())
            except Exception:
                speaker = Path(char_paths[0]).stem.replace("_", " ").title()

        # Update in-memory log and persist (speaker stored for history replay)
        # _tokens/_file_changes patched in after Pass 3
        self.full_log.append({"role": "user", "content": user_input})
        self.full_log.append({"role": "assistant", "content": narrative, "speaker": speaker,
                               "_tokens": {}, "_file_changes": []})
        if len(self.full_log) > LOG_KEEP:
            self.full_log = self.full_log[-LOG_KEEP:]
        self.recent_turns = [{"role": m["role"], "content": m["content"]} for m in self.full_log[-4:]]

        # ── Pass 3: Extract & write ────────────────────────────────────────
        # Each present character's own known facts (their full visible set —
        # owner sees everything, per read_event_log_for_viewer), trimmed by
        # retrieval scoring to what's relevant to this narrative, so the
        # extractor can compare the turn's events against what each witness
        # already knows and react to a contradiction via the trust_delta /
        # new_standalone_event fields it already outputs — no new schema
        # field, no new pass, just richer input to the existing Pass 3 call.
        character_memories: dict[str, list[str]] = {}
        for p in char_paths:
            stem = Path(p).stem
            mems = read_event_log_for_viewer(p, stem)
            mems = _retrieval.score_and_select(mems, narrative, game_now, top_k=5)
            character_memories[stem] = [m["content"] for m in mems]

        delta: dict = {}
        file_changes: list[str] = []
        validator_issues: list[dict] = []
        validator_status = "not_applicable"
        try:
            delta, tok3 = extract(
                self.extractor_client, self.extractor_model,
                narrative=narrative,
                scene=scene,
                char_pres=char_pres_content,
                char_key_table=self.char_key_table,
                character_memories=character_memories,
                user_input=user_input,
            )
            ext_tokens["in"] += tok3["in"]; ext_tokens["out"] += tok3["out"]

            # ── Pass 5 (post-extraction validator) — checks Pass 4's own JSON
            # output, distinct from Pass 2.5's pre-extraction narrative-leak
            # check (verify_narrative, unchanged, still runs where it always
            # did). Cheap tier — a consistency/routing check, not narrator-
            # tier judgment. See extractor.validate_delta's docstring.
            try:
                delta, validator_issues, tokval, validator_status = validate_delta(
                    self.extractor_client, self.extractor_model, narrative, delta, self.char_key_table,
                )
                ext_tokens["in"] += tokval["in"]; ext_tokens["out"] += tokval["out"]
                if validator_issues:
                    print(f"  [validator: {len(validator_issues)} issue(s): {validator_issues}]", flush=True)
            except Exception as e:
                validator_status = "call_failed"
                print(f"  [validator: {e}]", flush=True)

            # Strip hallucinated arrivals/mentions the narrative never names.
            delta = _verify_arrivals_in_narrative(delta, narrative, self._alias_table, self._variant_table)
            if self.roster_locked:
                # Hand-picked roster for this session — no arrivals or departures,
                # ever, regardless of what Pass 3 infers. char_mentioned_add is
                # still allowed (off-screen discussion, not physical presence).
                dropped_add = delta.pop("char_pres_add", None)
                dropped_remove = delta.pop("char_pres_remove", None)
                if dropped_add or dropped_remove:
                    print(f"  [roster locked: dropped add={dropped_add} remove={dropped_remove}]", flush=True)
            pre_delta_paths = set(parse_char_pres(char_pres_content))
            # Always apply — even an empty/partial delta — so game_datetime's
            # guaranteed per-turn floor (writer.py) fires every turn, not just
            # turns where the extractor found something else noteworthy.
            file_changes = apply_delta(delta, source_turn=self.turn_counter)
            for p in parse_char_pres(read("Char_Pres.md")):
                ensure_character_exists(p)
                if p not in pre_delta_paths:
                    self._enrich_new_character(p)
                # Vector index refresh for changed char files. Event Log is
                # NEVER compressed/summarized (MemGPT/Smallville's actual point:
                # never destroy raw memory — retrieval scoring decides what's
                # relevant at generation time, not lossy pre-compression).
                for f in file_changes:
                    if f.startswith("characters/") and f.endswith(".md"):
                        _vs.index_character(f, read_header_only(f))
        except Exception as e:
            print(f"  [extractor: {e}]", flush=True)

        # Fold auxiliary extractor calls (bio enrichment, memory compression) into
        # the cheap-model tally so the meter reflects every token the turn spent.
        ext_tokens["in"] += self._extra_tokens["in"]
        ext_tokens["out"] += self._extra_tokens["out"]

        # Build the turn meter: per-role breakdown + combined totals + USD estimate.
        turn_cost = _cost_usd(nar_tokens, "narrator") + _cost_usd(ext_tokens, "extractor")
        tokens = {
            "in":  nar_tokens["in"] + ext_tokens["in"],
            "out": nar_tokens["out"] + ext_tokens["out"],
            "narrator":  nar_tokens,
            "extractor": ext_tokens,
            "cost_usd": round(turn_cost, 6),
            # Diagnostics distinguishing "nothing existed to check" from "checked,
            # found nothing wrong" — collapsing those into one "clean" result would
            # make any leak-rate number computed from this signal ambiguous about
            # how many turns actually exercised the check. See prenarration.py's
            # select_relevant_memories and extractor.py's verify_narrative docstrings.
            "prenarration_status": prenarration_status,
            "verifier_status": verifier_status,
            "classify_status": classify_status,
            "participant_roles": participant_roles,
            "narration_path": narration_path,
            "forked_characters": forked_stems,
            "validator_status": validator_status,
            "validator_issues": validator_issues,
        }

        # Accumulate the session meter and persist it — this project's true
        # cumulative spend, surviving restarts and other-project switches.
        self.session_tokens["in"]  += tokens["in"]
        self.session_tokens["out"] += tokens["out"]
        self.session_cost += turn_cost
        self.session_turns += 1
        self._save_cost_meter()
        tokens["session"] = self._session_meter()

        # Patch final token totals and file changes into the log entry, then re-save
        self.full_log[-1]["_tokens"] = tokens
        self.full_log[-1]["_file_changes"] = file_changes
        _save_log(self.full_log)

        segments = parse_segments(narrative, speaker)

        # Separate, never-trimmed record of this turn for later review — see
        # _append_test_transcript's docstring for why this isn't just reusing
        # dialogue_log.jsonl.
        _append_test_transcript({
            "wall_clock": datetime.now(timezone.utc).isoformat(),
            "turn": self.turn_counter,
            "user_input": user_input,
            "segments": segments,
            "delta": delta,
            "file_changes": file_changes,
            "tokens": tokens,
        })

        return segments, delta, file_changes, tokens

    def _session_meter(self) -> dict:
        """Snapshot of cumulative session token + cost totals."""
        return {
            "in":   self.session_tokens["in"],
            "out":  self.session_tokens["out"],
            "cost_usd": round(self.session_cost, 6),
            "turns": self.session_turns,
            "project": self.project,
        }

    def _cost_meter_path(self) -> Path:
        return get_root() / "cost_meter.json"

    def _load_cost_meter(self) -> tuple[dict, float, int]:
        path = self._cost_meter_path()
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return (
                    {"in": int(data.get("in", 0)), "out": int(data.get("out", 0))},
                    float(data.get("cost_usd", 0.0)),
                    int(data.get("turns", 0)),
                )
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass
        return {"in": 0, "out": 0}, 0.0, 0

    def _save_cost_meter(self) -> None:
        self._cost_meter_path().write_text(
            json.dumps(self._session_meter(), indent=2), encoding="utf-8"
        )

    def get_state(self) -> dict:
        """Merged stats per character key (trust + cash unified), plus scene."""
        char_pres_content = read("Char_Pres.md")
        char_paths = parse_char_pres(char_pres_content)

        # Start with character frontmatter (trust, name)
        stats: dict = {}
        for p in char_paths:
            try:
                kv, _ = parse_frontmatter(read(p))
                key = Path(p).stem
                stats[key] = {"name": kv.get("name", key.replace("_", " ").title()),
                              "trust": kv.get("trust")}
            except Exception:
                pass

        # Merge cash — only for present characters + "ayanokoji" (player always shown)
        show_keys = set(Path(p).stem for p in char_paths) | {"ayanokoji"}
        rec_dir = get_root() / "records" / "bank"
        if rec_dir.exists():
            for rf in sorted(rec_dir.glob("*.md")):
                if rf.stem not in show_keys:
                    continue
                try:
                    kv, _ = parse_frontmatter(rf.read_text(encoding="utf-8"))
                    key = rf.stem
                    if key not in stats:
                        stats[key] = {"name": kv.get("name", key.replace("_", " ").title())}
                    if "cash" in kv:
                        stats[key]["cash"] = kv["cash"]
                except Exception:
                    pass

        scene_kv, _ = parse_frontmatter(read("SCENE.md"))
        return {"scene": scene_kv, "stats": stats, "session": self._session_meter()}

    def reset_session_meter(self) -> None:
        """Zero the cumulative token/cost meter (called by reset endpoints)."""
        self.session_tokens = {"in": 0, "out": 0}
        self.session_cost = 0.0
        self.session_turns = 0
        self._save_cost_meter()

    def get_history(self) -> list[dict]:
        """Return full_log as frontend-ready message list with segments."""
        out = []
        for msg in self.full_log:
            if msg["role"] == "user":
                out.append({"type": "player", "text": msg["content"]})
            elif msg["role"] == "assistant":
                default_speaker = msg.get("speaker", "Narrator")
                segs = parse_segments(msg["content"], default_speaker)
                out.append({"type": "char", "segments": segs,
                            "tokens": msg.get("_tokens"),
                            "file_changes": msg.get("_file_changes")})
        return out

    def _enrich_new_character(self, path: str) -> None:
        """Generate COTE biography for a newly created character stub."""
        try:
            full_path = get_root() / path
            if not full_path.exists():
                return
            content = full_path.read_text(encoding="utf-8")
            kv, body = parse_frontmatter(content)
            if body.strip() and "No information recorded yet" not in body:
                return
            name = kv.get("name", Path(path).stem.replace("_", " ").title())
            response = self.extractor_client.chat.completions.create(
                model=self.extractor_model,
                max_tokens=400,
                messages=[
                    {"role": "system", "content": (
                        "You are a COTE (Classroom of the Elite) lore expert. "
                        "Write a concise in-universe character profile. "
                        "Include: class placement, personality, key traits, notable canon events. "
                        "2-3 short paragraphs, present tense, COTE canon only. "
                        "If not a canon COTE character output exactly: UNKNOWN"
                    )},
                    {"role": "user", "content": f"Character profile for: {name}"},
                ],
            )
            self._track_extra(response)
            bio = response.choices[0].message.content.strip()
            if bio and bio != "UNKNOWN":
                full_path.write_text(
                    dump_frontmatter(kv) + "\n\n# Background\n" + bio + "\n\n# Event Log\n",
                    encoding="utf-8",
                )
                print(f"  [bio: enriched {name}]", flush=True)
        except Exception as e:
            print(f"  [bio generator: {e}]", flush=True)

    def _strip_bio_sections(self, body: str) -> str:
        return _strip_bio_sections(body)

    def _seed_known_characters(self) -> None:
        """Ensure all KNOWN_CHARS have correct names, canonical bios, and a
        stable identity (id/canonical_id/aliases).

        Only writes to disk when something is actually missing or wrong — so
        manual bio edits and uvicorn --reload restarts don't clobber the files.
        """
        for stem, data in self.known_chars.items():
            path = get_root() / "characters" / f"{stem}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            name = data["name"]
            bio = data["bio"]
            aliases = data.get("aliases", [])
            if path.exists():
                kv, body = parse_frontmatter(path.read_text(encoding="utf-8"))
                name_ok = kv.get("name") == name
                has_bio = "# Background" in body and "No information recorded yet" not in body
                identity_ok = kv.get("canonical_id") == stem and isinstance(kv.get("aliases"), list) and kv.get("id")
                if name_ok and has_bio and identity_ok:
                    continue  # nothing to do — don't touch the file
                kv["name"] = name
                kv.setdefault("id", str(uuid.uuid4()))
                kv["canonical_id"] = stem
                if not isinstance(kv.get("aliases"), list) or not kv["aliases"]:
                    kv["aliases"] = aliases
                if not has_bio:
                    body = self._strip_bio_sections(body).strip()
                    path.write_text(
                        dump_frontmatter(kv) + f"\n\n# Background\n{bio}\n\n" + body + "\n",
                        encoding="utf-8",
                    )
                else:
                    # Name/identity was wrong but bio is fine — minimal write
                    path.write_text(
                        dump_frontmatter(kv) + "\n\n" + body.strip() + "\n",
                        encoding="utf-8",
                    )
            else:
                alias_literal = "[" + ", ".join(aliases) + "]"
                path.write_text(
                    f"---\nname: {name}\nid: {uuid.uuid4()}\ncanonical_id: {stem}\n"
                    f"aliases: {alias_literal}\ntrust: {{user: 50}}\n---\n\n"
                    f"# Background\n{bio}\n\n"
                    "# Event Log\n",
                    encoding="utf-8",
                )

    def _build_vector_index(self) -> None:
        """Index all character headers into the vector store for semantic retrieval."""
        for cf in (get_root() / "characters").glob("*.md"):
            if cf.stem == "USER":
                continue
            path_str = f"characters/{cf.name}"
            try:
                _vs.index_character(path_str, read_header_only(path_str))
            except Exception:
                pass

    def start_session(
        self,
        present_characters: list[str],
        scene_text: str,
        location: str,
        game_datetime: str | None = None,
        time_label: str | None = None,
        active_flags: list | None = None,
        roster_locked: bool = True,
        imp_dates_intro: tuple[str, ...] = (),
        extra_record_keys: tuple[str, ...] = (),
    ) -> None:
        """Start a new session: hand-picked roster, custom starting scene,
        history/trust/transactions reset. Generalizes what full_reset() used
        to do with a single hardcoded COTE day-3/Horikita baseline —
        present_characters, scene_text, and location are now caller-supplied
        (the character-picker + custom-scene-text UI flow), not fixed.

        present_characters: canonical_id stems (e.g. ["luffy", "zoro"]) that
        must already exist among this project's seeded/known characters.
        scene_text: becomes SCENE.md's `# Context` body verbatim.
        roster_locked: if True (the default — this is what the character-picker
        flow is for), self.roster_locked is set so no character can enter or
        exit for the rest of this session regardless of what Pass 3 infers
        (see _run_turn's delta handling). Pass False for the legacy
        "characters can freely come and go" behavior (full_reset's New Game).
        """
        self.soul = read("SOUL.md")
        try:
            self.arc_index = read("arcs/arc_index.md")
        except FileNotFoundError:
            self.arc_index = ""

        dlog = dialogue_log_path()
        if dlog.exists():
            dlog.unlink()
        self.full_log = []
        self.recent_turns = []
        self.turn_counter = 0
        self.reset_session_meter()
        self.roster_locked = roster_locked

        wf_path = world_facts_path()
        if wf_path.exists():
            wf_path.unlink()

        # SCENE.md — frontmatter + caller-supplied # Context body
        scene_path = get_root() / "SCENE.md"
        kv, _ = parse_frontmatter(scene_path.read_text(encoding="utf-8"))
        kv["location"] = location
        if time_label:
            kv["time"] = time_label
        if game_datetime:
            kv["game_datetime"] = game_datetime
        kv["active_flags"] = active_flags or []
        scene_path.write_text(
            dump_frontmatter(kv) + "\n\n# Context\n" + scene_text.strip() + "\n",
            encoding="utf-8",
        )

        # Char_Pres.md — hand-picked roster, present only, nothing mentioned
        present_lines = [f"- {stem} (characters/{stem}.md)" for stem in present_characters]
        (get_root() / "Char_Pres.md").write_text(
            "# Characters Present in Active Scene\n\n## Present\n"
            + "\n".join(present_lines) + "\n\n## Mentioned\n",
            encoding="utf-8",
        )

        # Imp_dates.md — caller-supplied intro lines, or empty for a fresh project
        lines = ["# Important Dates & Timeline", ""]
        lines.extend(f"- {entry}" for entry in imp_dates_intro)
        (get_root() / "Imp_dates.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Reset ALL character files: trust → {user: 50}, strip Event Log + Memory; keep # Background
        for cf in (get_root() / "characters").glob("*.md"):
            if cf.stem == "USER":
                continue
            try:
                kv, body = parse_frontmatter(cf.read_text(encoding="utf-8"))
                kv["trust"] = {"user": 50}
                # Strip Event Log and Memory sections
                body_lines = body.splitlines()
                out, skip = [], False
                for line in body_lines:
                    stripped = line.strip()
                    if stripped in ("# Event Log", "# Memory"):
                        skip = True
                    elif skip and line.startswith("# "):
                        skip = False
                    if not skip:
                        out.append(line)
                cf.write_text(dump_frontmatter(kv) + "\n\n" + "\n".join(out).strip() + "\n", encoding="utf-8")
            except Exception:
                pass

        # Reset records: keep known keys at ¥100 000 with empty body; delete garbage
        known_record_keys = set(self.known_chars.keys()) | set(extra_record_keys)
        rec_dir = get_root() / "records" / "bank"
        if rec_dir.exists():
            for rf in rec_dir.glob("*.md"):
                if rf.stem in known_record_keys:
                    try:
                        kv, _ = parse_frontmatter(rf.read_text(encoding="utf-8"))
                        kv["cash"] = 100000
                        rf.write_text(dump_frontmatter(kv) + "\n\n", encoding="utf-8")
                    except Exception:
                        pass
                else:
                    rf.unlink()

        # Re-seed canonical bios so corrupt backgrounds don't survive a reset
        self._seed_known_characters()
        self._refresh_identity_table()
        # Rebuild vector index so absent-char retrieval reflects reset state
        self._build_vector_index()

    def full_reset(self) -> None:
        """Back-compat wrapper: COTE's original day-3/Horikita-only baseline,
        now expressed as a start_session() call. roster_locked=False preserves
        the legacy "characters can freely come and go" behavior for this path
        (the existing New Game button) — only sessions started via the new
        character-picker flow get roster_locked=True by default.

        Note: this now resets SCENE.md's # Context body to this fixed intro
        text rather than preserving whatever body happened to be there —
        consistent with "reset to day 1", but a real behavior change from the
        old full_reset(), which never touched the body.
        """
        self.start_session(
            present_characters=["horikita"],
            scene_text=(
                "The midterm results have not yet arrived. Class D is already fracturing "
                "along social fault lines — the popular clique versus the loners, the "
                "ambitious versus the apathetic. The school's point economy is still "
                "largely a mystery to most students.\n\n"
                "Horikita has been observed spending lunch alone, reviewing what appears "
                "to be prior-year exam data. She has spoken to almost no one since the bus."
            ),
            location="First-year corridor, near Class D entrance",
            time_label="Afternoon, Day 3 of semester",
            game_datetime="2024-04-09 14:00",
            roster_locked=False,
            imp_dates_intro=(
                "[April 1] Semester start. All first-years assigned to their classes.",
                "[April 3] Bus incident. Ayanokoji chose the seat next to Horikita. She noted the deliberateness.",
                "[April 3] Horikita spoke unprompted to Ayanokoji after school — first peer interaction observed.",
                "[April 6] Day 3. Present session begins. Corridor outside Class D.",
            ),
            extra_record_keys=("ayanokoji",),
        )
