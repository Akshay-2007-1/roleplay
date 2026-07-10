"""Shared turn logic — used by both api.py (web) and main.py (CLI)."""
import os
import re
import json
import sys
import threading
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from openai import OpenAI
from loader import (
    read, read_header_only, parse_frontmatter, dump_frontmatter,
    ensure_character_exists, ensure_record_exists, read_record_header,
    format_game_timestamp, parse_game_datetime, build_identity_table,
    read_event_log_partitioned, read_event_log_for_viewer,
)
from narrator import narrate
from extractor import navigate, extract, verify_narrative
from writer import apply_delta
import vectorstore as _vs
import retrieval as _retrieval

DIALOGUE_LOG = ROOT / "dialogue_log.jsonl"
LOG_KEEP = 20

# Memory compression settings (research-validated: keep 5 recent, compress older)
_COMPRESS_AFTER = 12   # trigger compression when Event Log exceeds this many bullets
_COMPRESS_KEEP  = 5    # always keep this many recent events verbatim
_MEMORY_MAX     = 8    # max bullets in # Memory before trimming oldest entries

# Canonical COTE characters — hardcoded bios so free models can't hallucinate them.
# Seeded at engine startup; bios survive full_reset.
KNOWN_CHARS: dict[str, dict] = {
    "horikita": {
        "name": "Suzune Horikita",
        "bio": (
            "Class D student, daughter of the legendary ANHS student council president Manabu Horikita. "
            "Highly intelligent but rigidly refuses cooperation, believing Class A must be reached through personal merit alone. "
            "Cold and formal; her perfectionism masks a deep, unacknowledged loneliness. "
            "Considers Ayanokoji an anomaly she cannot categorise and refuses to admit she relies on him."
        ),
        "aliases": ["Suzune", "Horikita-san"],
    },
    "kushida": {
        "name": "Kikyo Kushida",
        "bio": (
            "Class D student with a flawless public persona — cheerful, kind, and adored by everyone. "
            "Her true self is the precise opposite: calculating, manipulative, and driven by a pathological need to destroy Horikita. "
            "She maintains friendships as social currency. Her dark side is her most jealously guarded secret. "
            "Possesses exceptional social intelligence and can read any room instantly."
        ),
        "aliases": ["Kikyo", "Kushida-san"],
    },
    "sudou": {
        "name": "Ken Sudou",
        "bio": (
            "Class D student with elite athletic ability, particularly basketball. "
            "Impulsive and hot-headed; his temper has already put him in serious disciplinary jeopardy. "
            "Academically weak but fiercely loyal once trust is earned. "
            "His raw physical potential is one of Class D's few genuine assets."
        ),
        "aliases": ["Ken", "Sudou-kun"],
    },
    "yamauchi": {
        "name": "Haruki Yamauchi",
        "bio": (
            "Class D student, below average academically and easily led by social pressure. "
            "Obsessed with status and popular girls, especially Kushida. "
            "Prone to boasting and taking credit he hasn't earned. "
            "One of the least strategically aware members of Class D; a liability in high-stakes situations."
        ),
        "aliases": ["Haruki"],
    },
    "ike": {
        "name": "Kanji Ike",
        "bio": (
            "Class D student, close friends with Sudou and Yamauchi. "
            "Academically weak and easily distracted, particularly by romantic interests. "
            "Good-natured and straightforward; means well but contributes little to class strategy. "
            "Has a notable crush on Kushida."
        ),
        "aliases": ["Kanji"],
    },
    "hirata": {
        "name": "Yosuke Hirata",
        "bio": (
            "Class D student and informal class mediator, widely trusted and respected. "
            "Handsome and genuinely kind; believes in fairness and group cohesion. "
            "In a relationship with Karuizawa Kei, though the dynamic is more complicated than it appears. "
            "His idealism is occasionally a strategic weakness."
        ),
        "aliases": ["Yosuke"],
    },
    "karuizawa": {
        "name": "Kei Karuizawa",
        "bio": (
            "Class D student, queen of the girls' social hierarchy and Hirata's girlfriend. "
            "Her dominant social position conceals a history of severe bullying victimisation she is desperate to keep hidden. "
            "That secret is a precise lever. Outwardly confident and image-obsessed; inwardly fragile. "
            "Far more perceptive than she lets on."
        ),
        "aliases": ["Kei", "Kei-chan"],
    },
    "koenji": {
        "name": "Rokusuke Koenji",
        "bio": (
            "Class D student of extraordinary — possibly genius-level — ability across every domain. "
            "Utterly narcissistic; participates only when it amuses him personally. "
            "Cannot be leveraged, bribed, or manipulated by anyone. "
            "An absolute wildcard whose true ceiling remains untested."
        ),
        "aliases": ["Rokusuke"],
    },
    "ryuen": {
        "name": "Kakeru Ryuen",
        "bio": (
            "Class C leader, ruling his class through calculated intimidation and fear. "
            "Highly intelligent and ruthless; treats every interaction as a power transaction. "
            "Has correctly deduced that Class D harbours a hidden schemer and intends to expose them. "
            "Respects only power and has contempt for sentiment."
        ),
        "aliases": ["Kakeru"],
    },
    "ichinose": {
        "name": "Honami Ichinose",
        "bio": (
            "Class B leader, widely regarded as the most naturally gifted people-reader in the first year. "
            "Leads through genuine warmth and trust rather than fear or leverage. "
            "Conceals a significant personal secret that could devastate her standing. "
            "Authentically kind in a way that is almost unique at this school."
        ),
        "aliases": ["Honami"],
    },
    "sakayanagi": {
        "name": "Arisu Sakayanagi",
        "bio": (
            "Class A de facto leader, daughter of ANHS chairman Atsuomi Sakayanagi. "
            "Physically frail due to a heart condition; intellectually, the most dangerous mind in the year. "
            "Treats the school's social game as entertainment. Has taken a specific predatory interest in Ayanokoji. "
            "Every move she makes is several steps ahead of what is visible."
        ),
        "aliases": ["Arisu"],
    },
    "chabashira": {
        "name": "Sae Chabashira",
        "bio": (
            "Class D homeroom teacher and P.E. instructor. "
            "Presents the class point system without sympathy or encouragement. "
            "Her own history at ANHS as a student is entangled with Class D's fate in ways she hasn't disclosed. "
            "Holds leverage over Ayanokoji and will use it."
        ),
        "aliases": ["Sae", "Chabashira-sensei"],
    },
}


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


def _build_canon_block() -> str:
    """Immutable canonical bios for all known characters — stable narrator prefix."""
    return "\n\n".join(f"### {d['name']}\n{d['bio']}" for d in KNOWN_CHARS.values())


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
        if not (ROOT / p).is_file():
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


def _format_present_character(path: str, query: str, now) -> tuple[str, list[str]]:
    """Build a present character's narrator-context text, partitioned into a
    [SHARED] Event Log block (vis:all — safe for anyone present to reference)
    and a [PRIVATE] block (self/restricted — framed with a hard non-disclosure
    instruction; SOUL.md rule 12 is the corresponding narrator-side rule).

    This is the isolation-fix partition: previously every present character's
    FULL file (including private Event Log content) was concatenated into one
    prompt with no distinction at all between what's shared and what's
    private. It's still a single narrator call (not per-speaker — that was
    ruled out on cost grounds), so the private content is still physically in
    the prompt; the partition + the verifier (see verify_narrative) are what
    make this a mitigation rather than nothing.

    Each block is trimmed by retrieval.score_and_select (recency + importance
    + relevance) before formatting — an unbounded Event Log no longer means
    an unbounded prompt; only the top RETRIEVAL_TOP_K entries per block, by
    relevance to this turn's input, make it in.

    Returns (formatted_text, private_fact_strings) — the fact strings feed
    the verifier so it knows what NOT to expect from non-owner segments.
    """
    header = read_header_only(path)
    shared, private = read_event_log_partitioned(path)
    shared = _retrieval.score_and_select(shared, query, now)
    private = _retrieval.score_and_select(private, query, now)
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


def _load_log() -> list[dict]:
    if not DIALOGUE_LOG.exists():
        return []
    messages = []
    for line in DIALOGUE_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                messages.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return messages[-LOG_KEEP:]


def _save_log(messages: list[dict]) -> None:
    DIALOGUE_LOG.write_text(
        "\n".join(json.dumps(m, ensure_ascii=False) for m in messages[-LOG_KEEP:]) + "\n",
        encoding="utf-8",
    )


class Engine:
    def __init__(self) -> None:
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
            _build_canon_block()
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
        # Cumulative session meter (resets on process restart; reset endpoints zero it).
        self.session_tokens: dict = {"in": 0, "out": 0}
        self.session_cost: float = 0.0
        self.session_turns: int = 0
        # Extra extractor-side tokens spent inside a turn (bio enrichment, memory
        # compression). Reset at the start of each turn, folded into the meter.
        self._extra_tokens: dict = {"in": 0, "out": 0}
        # Monotonic turn counter — Memory Object provenance (source_turn), independent
        # of full_log's LOG_KEEP trimming so it stays accurate across a long session.
        self.turn_counter: int = 0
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
            if (ROOT / p).exists() or stem in KNOWN_CHARS:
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
        for cf in sorted((ROOT / "characters").glob("*.md")):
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

        present_chars: dict[str, str] = {}
        private_by_owner: dict[str, list[str]] = {}
        for p in char_paths:
            formatted, private_facts = _format_present_character(p, user_input, game_now)
            present_chars[p] = formatted
            private_by_owner[Path(p).stem] = private_facts

        # ── Pass 2: Narrate ────────────────────────────────────────────────
        narrative, tok2 = narrate(
            self.narrator_client, self.narrator_model,
            soul=self.soul,
            scene=scene,
            present_chars=present_chars,
            extra_files=extra_files,
            absent_headers=semantic_absent,   # semantically filtered absent chars
            mentioned_chars=mentioned_chars,
            user_message=user_input,
            recent_turns=self.recent_turns,
            canon=self.canon_block,
            cache=self.cache_enabled,
        )
        nar_tokens["in"] += tok2["in"]; nar_tokens["out"] += tok2["out"]

        # ── Pass 2.5: Verify (best-effort, not a structural guarantee) ─────
        # The narrator physically received PRIVATE content (framed, not omitted —
        # per-speaker isolation was ruled out on cost grounds). This is a second,
        # independent check: does any non-owner segment disclose it anyway? One
        # regeneration attempt with a corrective note, then a mechanical redaction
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
            violations, tokv = verify_narrative(
                self.narrator_client, self.narrator_model, narrative, private_by_owner,
            )
            nar_tokens["in"] += tokv["in"]; nar_tokens["out"] += tokv["out"]
        except Exception as e:
            violations = []
            print(f"  [verifier: {e}]", flush=True)

        if violations:
            note = "\n".join(
                f"- You revealed {v.get('owner')}'s private fact ({v.get('fact')}) via: "
                f"\"{v.get('evidence')}\" — do not repeat that; only {v.get('owner')} may "
                "reference their own private information."
                for v in violations if isinstance(v, dict)
            )
            print(f"  [verifier: {len(violations)} violation(s) — regenerating]", flush=True)
            narrative2, tok2b = narrate(
                self.narrator_client, self.narrator_model,
                soul=self.soul, scene=scene, present_chars=present_chars,
                extra_files=extra_files, absent_headers=semantic_absent,
                mentioned_chars=mentioned_chars, user_message=user_input,
                recent_turns=self.recent_turns, canon=self.canon_block,
                cache=self.cache_enabled, regeneration_note=note,
            )
            nar_tokens["in"] += tok2b["in"]; nar_tokens["out"] += tok2b["out"]
            try:
                violations2, tokv2 = verify_narrative(
                    self.narrator_client, self.narrator_model, narrative2, private_by_owner,
                )
                nar_tokens["in"] += tokv2["in"]; nar_tokens["out"] += tokv2["out"]
            except Exception as e:
                violations2 = []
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
        try:
            delta, tok3 = extract(
                self.extractor_client, self.extractor_model,
                narrative=narrative,
                scene=scene,
                char_pres=char_pres_content,
                char_key_table=self.char_key_table,
                character_memories=character_memories,
            )
            ext_tokens["in"] += tok3["in"]; ext_tokens["out"] += tok3["out"]
            if delta:
                # Strip hallucinated arrivals/mentions the narrative never names.
                delta = _verify_arrivals_in_narrative(delta, narrative, self._alias_table, self._variant_table)
                pre_delta_paths = set(parse_char_pres(char_pres_content))
                file_changes = apply_delta(delta, source_turn=self.turn_counter)
                for p in parse_char_pres(read("Char_Pres.md")):
                    ensure_character_exists(p)
                    if p not in pre_delta_paths:
                        self._enrich_new_character(p)
                # Memory compression + vector index refresh for changed char files
                for f in file_changes:
                    if f.startswith("characters/") and f.endswith(".md"):
                        key = Path(f).stem
                        self._maybe_compress_event_log(key)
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
        }

        # Accumulate the session meter.
        self.session_tokens["in"]  += tokens["in"]
        self.session_tokens["out"] += tokens["out"]
        self.session_cost += turn_cost
        self.session_turns += 1
        tokens["session"] = self._session_meter()

        # Patch final token totals and file changes into the log entry, then re-save
        self.full_log[-1]["_tokens"] = tokens
        self.full_log[-1]["_file_changes"] = file_changes
        _save_log(self.full_log)

        segments = parse_segments(narrative, speaker)
        return segments, delta, file_changes, tokens

    def _session_meter(self) -> dict:
        """Snapshot of cumulative session token + cost totals."""
        return {
            "in":   self.session_tokens["in"],
            "out":  self.session_tokens["out"],
            "cost_usd": round(self.session_cost, 6),
            "turns": self.session_turns,
        }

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
        rec_dir = ROOT / "records" / "bank"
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
            full_path = ROOT / path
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

    def _seed_known_characters(self) -> None:
        """Ensure all KNOWN_CHARS have correct names, canonical bios, and a
        stable identity (id/canonical_id/aliases).

        Only writes to disk when something is actually missing or wrong — so
        manual bio edits and uvicorn --reload restarts don't clobber the files.
        """
        for stem, data in KNOWN_CHARS.items():
            path = ROOT / "characters" / f"{stem}.md"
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
                    f"aliases: {alias_literal}\ntrust: 50\n---\n\n"
                    f"# Background\n{bio}\n\n"
                    "# Event Log\n",
                    encoding="utf-8",
                )

    def _build_vector_index(self) -> None:
        """Index all character headers into the vector store for semantic retrieval."""
        for cf in (ROOT / "characters").glob("*.md"):
            if cf.stem == "USER":
                continue
            path_str = f"characters/{cf.name}"
            try:
                _vs.index_character(path_str, read_header_only(path_str))
            except Exception:
                pass

    def _maybe_compress_event_log(self, char_key: str) -> None:
        """Compress the oldest Event Log entries into a Memory section when threshold exceeded.

        Three-tier memory model (research-validated):
          # Background  — canonical bio, never changes
          # Memory      — compressed summaries with timestamps
          # Event Log   — last _COMPRESS_KEEP verbatim entries
        """
        path = ROOT / "characters" / f"{char_key}.md"
        if not path.exists():
            return
        kv, body = parse_frontmatter(path.read_text(encoding="utf-8"))

        # Locate Event Log entries
        el_marker = "# Event Log"
        if el_marker not in body:
            return
        el_start = body.index(el_marker) + len(el_marker)
        next_sec = re.search(r'\n(?=# [^#])', body[el_start:])
        el_end = (el_start + next_sec.start()) if next_sec else len(body)
        el_section = body[el_start:el_end]
        events = [l.strip() for l in el_section.splitlines() if l.strip().startswith("- ")]

        if len(events) <= _COMPRESS_AFTER:
            return  # not enough events to compress

        to_compress = events[:-_COMPRESS_KEEP]
        recent = events[-_COMPRESS_KEEP:]
        name = kv.get("name", char_key)

        try:
            response = self.extractor_client.chat.completions.create(
                model=self.extractor_model,
                max_tokens=120,
                messages=[
                    {"role": "system", "content": (
                        "You compress character event log entries for a roleplay engine. "
                        "Summarize the given events into ONE tight sentence: key relationship changes "
                        "and decisions only. Present tense. Under 20 words. No filler."
                    )},
                    {"role": "user", "content": f"Character: {name}\nEvents:\n" + "\n".join(to_compress)},
                ],
            )
            self._track_extra(response)
            summary = response.choices[0].message.content.strip()
            if not summary:
                return
        except Exception as e:
            print(f"  [memory compressor: {e}]", flush=True)
            return

        # Get current game timestamp for the compression entry
        try:
            scene_kv, _ = parse_frontmatter(read("SCENE.md"))
            game_dt = parse_game_datetime(scene_kv.get("game_datetime"))
            ts = format_game_timestamp(game_dt)
        except Exception:
            ts = None

        compressed_entry = f"[{ts}] [compressed {len(to_compress)} events] {summary}" if ts else f"[compressed {len(to_compress)} events] {summary}"

        # Rebuild body: replace Event Log section with only recent events
        new_el_content = "\n".join(f"  {e}" if not e.startswith("- ") else e for e in recent)
        new_body = body[:el_start].rstrip() + "\n" + new_el_content + body[el_end:]

        # Append compressed summary to # Memory section (create if missing)
        if "# Memory" not in new_body:
            # Insert Memory section right before Event Log
            new_body = new_body.replace(el_marker, f"# Memory\n- {compressed_entry}\n\n{el_marker}")
        else:
            mem_start = new_body.index("# Memory") + len("# Memory")
            next_ms = re.search(r'\n(?=# [^#])', new_body[mem_start:])
            if next_ms:
                insert_at = mem_start + next_ms.start()
                new_body = new_body[:insert_at].rstrip() + f"\n- {compressed_entry}" + new_body[insert_at:]
            else:
                new_body = new_body.rstrip() + f"\n- {compressed_entry}"

        # Second-tier: trim # Memory to _MEMORY_MAX most recent entries
        if "# Memory" in new_body:
            m_start = new_body.index("# Memory") + len("# Memory")
            next_ms2 = re.search(r'\n(?=# [^#])', new_body[m_start:])
            m_end = (m_start + next_ms2.start()) if next_ms2 else len(new_body)
            mem_entries = [l.strip() for l in new_body[m_start:m_end].splitlines() if l.strip().startswith("- ")]
            if len(mem_entries) > _MEMORY_MAX:
                keep = mem_entries[-_MEMORY_MAX:]
                new_body = new_body[:m_start] + "\n" + "\n".join(keep) + new_body[m_end:]

        path.write_text(dump_frontmatter(kv) + "\n\n" + new_body.strip() + "\n", encoding="utf-8")
        print(f"  [memory: compressed {len(to_compress)} events for {name} → 1 summary]", flush=True)

    def full_reset(self) -> None:
        """Reset to day-1 state. Preserves character bios; wipes history, trust, and transactions."""

        # Reload static files so arc/soul changes made before reset take effect
        self.soul = read("SOUL.md")
        try:
            self.arc_index = read("arcs/arc_index.md")
        except FileNotFoundError:
            self.arc_index = ""

        # Clear dialogue log
        if DIALOGUE_LOG.exists():
            DIALOGUE_LOG.unlink()
        self.full_log = []
        self.recent_turns = []
        self.turn_counter = 0
        self.reset_session_meter()

        # Reset SCENE.md frontmatter, keep narrative body
        scene_path = ROOT / "SCENE.md"
        kv, body = parse_frontmatter(scene_path.read_text(encoding="utf-8"))
        kv["location"] = "First-year corridor, near Class D entrance"
        kv["time"] = "Afternoon, Day 3 of semester"
        kv["game_datetime"] = "2024-04-09 14:00"
        kv["active_flags"] = []
        scene_path.write_text(dump_frontmatter(kv) + "\n\n" + body.strip() + "\n", encoding="utf-8")

        # Reset Char_Pres.md to two-section format with just horikita
        (ROOT / "Char_Pres.md").write_text(
            "# Characters Present in Active Scene\n\n"
            "## Present\n- horikita (characters/horikita.md)\n\n"
            "## Mentioned\n",
            encoding="utf-8",
        )

        # Reset Imp_dates.md to the canonical pre-session timeline — everything
        # after it is session-accumulated and shouldn't survive a full reset.
        (ROOT / "Imp_dates.md").write_text(
            "# Important Dates & Timeline\n\n"
            "- [April 1] Semester start. All first-years assigned to their classes.\n"
            "- [April 3] Bus incident. Ayanokoji chose the seat next to Horikita. She noted the deliberateness.\n"
            "- [April 3] Horikita spoke unprompted to Ayanokoji after school — first peer interaction observed.\n"
            "- [April 6] Day 3. Present session begins. Corridor outside Class D.\n",
            encoding="utf-8",
        )

        # Reset ALL character files: trust → {user: 50}, strip Event Log + Memory; keep # Background
        for cf in (ROOT / "characters").glob("*.md"):
            if cf.stem == "USER":
                continue
            try:
                kv, body = parse_frontmatter(cf.read_text(encoding="utf-8"))
                kv["trust"] = {"user": 50}
                # Strip Event Log and Memory sections
                lines = body.splitlines()
                out, skip = [], False
                for line in lines:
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
        known_record_keys = set(KNOWN_CHARS.keys()) | {"ayanokoji"}
        rec_dir = ROOT / "records" / "bank"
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
