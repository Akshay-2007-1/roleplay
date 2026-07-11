"""File loading and frontmatter utilities — all I/O relative to the active project root."""
import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from paths import get_root

# ── In-game datetime helpers ──────────────────────────────────────────────────

_GAME_FMT = "%Y-%m-%d %H:%M"
_GAME_DISPLAY_FMT = "%d %b %Y %H:%M"
# Day 1 = Monday 7 April 2024 (ANHS semester start, COTE canon)
GAME_BASE_DATETIME = datetime(2024, 4, 7, 9, 0)


def parse_game_datetime(dt_str: str | None) -> datetime:
    """Parse frontmatter game_datetime. Fallback: Day 3 afternoon."""
    try:
        return datetime.strptime(str(dt_str or "").strip(), _GAME_FMT)
    except ValueError:
        return datetime(2024, 4, 9, 14, 0)


def format_game_datetime(dt: datetime) -> str:
    """Format for frontmatter storage (YYYY-MM-DD HH:MM)."""
    return dt.strftime(_GAME_FMT)


def format_game_timestamp(dt: datetime) -> str:
    """Format for event log / ledger prefix: '09 Apr 2024 14:00'."""
    return dt.strftime(_GAME_DISPLAY_FMT)


def advance_game_datetime(dt: datetime, days: int = 0, hours: int = 0, minutes: int = 0) -> datetime:
    """Apply a time delta to the in-game datetime."""
    return dt + timedelta(days=days, hours=hours, minutes=minutes)

def read(path: str) -> str:
    return (get_root() / path).read_text(encoding="utf-8")


# ── Frontmatter helpers (used by loader, writer, core) ────────────────────────

def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Parse YAML frontmatter into a plain dict. Returns (kv, body)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    close = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            close = i
            break
    if close is None:
        return {}, text
    kv: dict = {}
    for line in lines[1:close]:
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        v = v.strip()
        # Strip outer quotes added by dump_frontmatter for colon-containing values
        if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            kv[k.strip()] = v[1:-1].replace('\\"', '"')
            continue
        try:
            kv[k.strip()] = int(v)
        except ValueError:
            if v.startswith("[") and v.endswith("]"):
                inner = v[1:-1].strip()
                kv[k.strip()] = (
                    [x.strip().strip("\"'") for x in inner.split(",")]
                    if inner else []
                )
            elif v.startswith("{") and v.endswith("}"):
                kv[k.strip()] = _parse_dict_value(v)
            else:
                kv[k.strip()] = v
    body = "\n".join(lines[close + 1:]).strip()
    return kv, body


def _parse_dict_value(v: str) -> dict:
    """Parse a single-line `{key: val, key: val}` frontmatter value.

    Only used for flat string->int/str dicts (e.g. per-pair `trust`), matching
    the same simplicity as the existing bracket-list handling above. Values
    are int where possible, else left as strings.
    """
    inner = v[1:-1].strip()
    if not inner:
        return {}
    out: dict = {}
    for pair in inner.split(","):
        if ":" not in pair:
            continue
        k, _, val = pair.partition(":")
        k = k.strip().strip("\"'")
        val = val.strip().strip("\"'")
        try:
            out[k] = int(val)
        except ValueError:
            out[k] = val
    return out


def dump_frontmatter(kv: dict) -> str:
    lines = ["---"]
    for k, v in kv.items():
        if isinstance(v, dict):
            inner = ", ".join(f"{dk}: {dv}" for dk, dv in v.items())
            lines.append(f"{k}: {{{inner}}}")
        elif isinstance(v, list):
            lines.append(f"{k}: [{', '.join(str(x) for x in v)}]")
        elif isinstance(v, str) and ":" in v:
            # Quote strings containing colons so parse_frontmatter round-trips cleanly
            escaped = v.replace('"', '\\"')
            lines.append(f'{k}: "{escaped}"')
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines)


# ── Character helpers ──────────────────────────────────────────────────────────

def build_identity_table() -> dict:
    """Single source of truth for character name resolution.

    Scans characters/*.md frontmatter for canonical_id + aliases + name and
    returns:
      aliases:  {normalized_variant: canonical_id} — every way a character can
                be referred to (canonical_id, file stem, full name, first
                name, declared aliases), normalized to lowercase-alpha-only.
      names:    {canonical_id: display_name}
      variants: {canonical_id: {normalized_variant, ...}} — reverse of
                aliases, for "does the narrative mention this character under
                ANY of their names" checks.

    Replaces what used to be three separate partial mechanisms: core.py's
    KNOWN_CHARS-only first-name map, writer.py's hardcoded 14-entry _ALIASES
    dict, and the navigator's KNOWN_CHARS-only CHAR_KEY_TABLE. A nickname or
    any name not equal to a character's canonical first name (e.g.
    "Suzune-chan") now resolves correctly, since it's read from the
    character's own declared aliases rather than a hardcoded map.
    """
    aliases: dict[str, str] = {}
    names: dict[str, str] = {}
    variants: dict[str, set[str]] = {}
    char_dir = get_root() / "characters"
    if not char_dir.is_dir():
        return {"aliases": aliases, "names": names, "variants": variants}
    for f in sorted(char_dir.glob("*.md")):
        if f.stem == "USER":
            continue
        try:
            kv, _ = parse_frontmatter(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        canonical = str(kv.get("canonical_id") or f.stem).strip().lower()
        display_name = kv.get("name") or f.stem.replace("_", " ").title()
        names[canonical] = display_name
        keys = {canonical, f.stem.lower(), display_name.lower(), display_name.split()[0].lower()}
        raw_aliases = kv.get("aliases") or []
        if isinstance(raw_aliases, str):
            raw_aliases = [raw_aliases]
        keys.update(str(a).lower() for a in raw_aliases)
        normed = {re.sub(r"[^a-z]", "", k) for k in keys}
        normed.discard("")
        variants[canonical] = normed
        for k in normed:
            aliases[k] = canonical
    return {"aliases": aliases, "names": names, "variants": variants}


def read_header_only(path: str) -> str:
    """Frontmatter + Background + Memory, no Event Log — keeps navigator context small."""
    text = read(path)
    cutoff = text.find("# Event Log")
    return text[:cutoff].rstrip() if cutoff != -1 else text


_MEM_TAG_PATTERNS = (
    (re.compile(r'\[imp:([\d.]+)\]'), "importance", float),
    (re.compile(r'\[vis:([^\]]+)\]'), "visibility", str),
    (re.compile(r'\[turn:(\d+)\]'), "source_turn", int),
    (re.compile(r'\[id:([^\]]+)\]'), "id", str),
)
_MEM_TAG_STRIP = re.compile(r'\s*\[(?:imp|vis|turn|id):[^\]]+\]')
_MEM_TS_RE = re.compile(r'^\[([^\]]+)\]\s*(.*)$')


def _parse_event_log(body: str) -> list[dict]:
    """Parse the # Event Log section into Memory Objects: {id, content,
    timestamp, importance (float 0-1), visibility ("all"|"self"|"k1,k2"),
    source_turn}.

    Legacy entries (pre-Memory-Object, or the old [imp:N] 1-5 int scale) get
    sane defaults so old and new bullets can coexist without a migration
    pass: missing importance -> 0.6 neutral default; a value >1 is assumed
    to be the old 1-5 scale and divided down; missing visibility -> "all"
    (matches pre-visibility-field behavior — everyone present could know).
    """
    section = "# Event Log"
    if section not in body:
        return []
    start = body.index(section) + len(section)
    rest = body[start:]
    next_sec = re.search(r'\n(?=# [^#])', rest)
    block = rest[:next_sec.start()] if next_sec else rest

    memories: list[dict] = []
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("-"):
            continue
        text = line[1:].strip()
        ts_match = _MEM_TS_RE.match(text)
        timestamp, remainder = (ts_match.group(1), ts_match.group(2)) if ts_match else (None, text)

        mem = {"id": None, "content": remainder, "timestamp": timestamp,
               "importance": 0.6, "visibility": "all", "source_turn": 0}
        for pattern, key, cast in _MEM_TAG_PATTERNS:
            m = pattern.search(remainder)
            if m:
                try:
                    mem[key] = cast(m.group(1))
                except ValueError:
                    pass
        if mem["importance"] > 1:
            mem["importance"] = max(0.0, min(1.0, mem["importance"] / 5.0))
        mem["content"] = _MEM_TAG_STRIP.sub("", remainder).strip()
        memories.append(mem)
    return memories


def read_event_log_partitioned(path: str) -> tuple[list[dict], list[dict]]:
    """Split a character's Event Log into (shared, private) Memory Objects.

    shared = visibility "all" — safe to place verbatim in a single shared
    narrator prompt, since every present character is already entitled to it.
    private = "self" or a restricted list — belongs only to the owner (or the
    named characters); the narrator partition frames these separately with a
    hard non-disclosure instruction, and the verifier checks the output
    against them. This is the building block for the isolation-fix partition.
    """
    _, body = parse_frontmatter(read(path))
    memories = _parse_event_log(body)
    shared = [m for m in memories if m["visibility"] == "all"]
    private = [m for m in memories if m["visibility"] != "all"]
    return shared, private


def read_event_log_for_viewer(path: str, viewer_key: str) -> list[dict]:
    """Return Memory Objects from path's Event Log that viewer_key is
    entitled to see: visibility "all", viewer_key named in the visibility
    list, or viewer_key is this file's own owner (a character always sees
    their own memories regardless of tag).
    """
    kv, body = parse_frontmatter(read(path))
    owner = str(kv.get("canonical_id") or Path(path).stem).strip().lower()
    viewer_key = str(viewer_key).strip().lower()
    out = []
    for mem in _parse_event_log(body):
        vis = mem["visibility"]
        if vis == "all" or viewer_key == owner:
            out.append(mem)
        elif vis != "self":
            allowed = {k.strip() for k in vis.split(",")}
            if viewer_key in allowed:
                out.append(mem)
    return out


def world_facts_path() -> Path:
    return get_root() / "world_facts.json"


def read_world_facts() -> list[dict]:
    """World Canon Facts: things globally true and known by everyone,
    regardless of who was present when they became true (e.g. "the semester
    has advanced to Year 2") — as opposed to Event Log entries, which are
    always scoped to one character's own witnessed history. Reuses the same
    Memory Object shape (id/content/timestamp/importance/source_turn) minus
    visibility, since that field doesn't apply here by definition.

    Dynamic read/write, project-scoped, never retrieval-trimmed (expected to
    stay small/foundational — always included in full in the narrator's
    context, unlike Event Log entries).
    """
    path = world_facts_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def append_world_fact(content: str, importance: float, source_turn: int, timestamp: str | None = None) -> str:
    """Append a new World Canon Fact. Returns the minted id."""
    facts = read_world_facts()
    fact_id = str(uuid.uuid4())
    facts.append({
        "id": fact_id,
        "content": content,
        "timestamp": timestamp,
        "importance": max(0.0, min(1.0, importance)),
        "source_turn": source_turn,
    })
    world_facts_path().write_text(json.dumps(facts, indent=2, ensure_ascii=False), encoding="utf-8")
    return fact_id


def ensure_character_exists(path: str, name: str | None = None) -> None:
    full = get_root() / path
    if full.exists():
        return
    if name is None:
        name = full.stem.replace("_", " ").title()
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(
        f"---\nname: {name}\ntrust: {{user: 50}}\n---\n"
        "# Biography\nNo information recorded yet.\n\n"
        "# Event Log\n- File auto-created.\n",
        encoding="utf-8",
    )


# ── Record helpers ─────────────────────────────────────────────────────────────

def ensure_record_exists(path: str) -> None:
    """Create a precision-ledger record stub if missing."""
    full = get_root() / path
    if full.exists():
        return
    name = full.stem.replace("_", " ").title()
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(
        f"---\nname: {name}\ncash: 100000\n---\n"
        "# Ledger\n\n# Inventory\n\n# Emails\n",
        encoding="utf-8",
    )


def read_record_header(path: str) -> str:
    """Return only the frontmatter of a record file (for navigator context)."""
    text = read(path)
    kv, _ = parse_frontmatter(text)
    return dump_frontmatter(kv)
