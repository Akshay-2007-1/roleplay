"""File loading and frontmatter utilities — all I/O relative to project root."""
from datetime import datetime, timedelta
from pathlib import Path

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

ROOT = Path(__file__).parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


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

def read_header_only(path: str) -> str:
    """Frontmatter + Background + Memory, no Event Log — keeps navigator context small."""
    text = read(path)
    cutoff = text.find("# Event Log")
    return text[:cutoff].rstrip() if cutoff != -1 else text


def ensure_character_exists(path: str, name: str | None = None) -> None:
    full = ROOT / path
    if full.exists():
        return
    if name is None:
        name = full.stem.replace("_", " ").title()
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(
        f"---\nname: {name}\ntrust: 50\n---\n"
        "# Biography\nNo information recorded yet.\n\n"
        "# Event Log\n- File auto-created.\n",
        encoding="utf-8",
    )


# ── Record helpers ─────────────────────────────────────────────────────────────

def ensure_record_exists(path: str) -> None:
    """Create a precision-ledger record stub if missing."""
    full = ROOT / path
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
