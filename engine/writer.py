"""Apply JSON state deltas back to .md files. LLMs never touch files directly."""
import re
import uuid
from pathlib import Path
from loader import (
    parse_frontmatter, dump_frontmatter, ensure_record_exists,
    parse_game_datetime, format_game_datetime, format_game_timestamp, advance_game_datetime,
    build_identity_table, append_world_fact,
)
from paths import get_root

# Cheap extractor models routinely emit explicit JSON null for "unchanged"
# optional fields. `.get(key, "")` returns that None (the key exists), so a bare
# `.strip()` would crash apply_delta mid-write and half-apply the delta. _s()
# coerces any None/number/garbage into a clean string so every field is safe.
def _s(v) -> str:
    return str(v).strip() if v is not None else ""


def _int(v, default: int = 0) -> int:
    """Coerce a model-supplied number (int/float/str like '+5') to int; never raise."""
    if v is None:
        return default
    try:
        return int(float(str(v).strip().lstrip("+")))
    except (TypeError, ValueError):
        return default


def _float(v, default: float = 0.5) -> float:
    """Coerce a model-supplied number to float; never raise."""
    if v is None:
        return default
    try:
        return float(str(v).strip().lstrip("+"))
    except (TypeError, ValueError):
        return default


def _normalize_visibility(v, present_char_keys: set[str], owner_key: str) -> str:
    """Normalize event_visibility (\"all\" | \"self\" | [keys]) into the Event
    Log tag string. Restricts any explicit list to keys actually present this
    turn (plus the owner) — a memory can't be witnessed by someone who wasn't
    there, regardless of what the extractor claims."""
    if not v or v == "all":
        return "all"
    if v == "self":
        return "self"
    if isinstance(v, str):
        v = [v]
    if isinstance(v, list):
        keys = {str(k).strip().lower() for k in v if str(k).strip()}
        keys &= (present_char_keys | {owner_key})
        return ",".join(sorted(keys)) if keys else "self"
    return "all"


# A real scene location is a short place name. Reject the verbose meta-commentary
# cheap models sometimes emit ("The room where you are meeting (not explicitly...)")
# so it never lands in SCENE.md / the UI status bar.
_MAX_SCENE_FIELD = 100


def _clean_scene_field(v) -> str | None:
    s = _s(v)
    if not s or len(s) > _MAX_SCENE_FIELD:
        return None
    return s


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _write(p: Path, text: str) -> None:
    """Atomic write — temp file then rename so a mid-write kill can't corrupt state."""
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def _append_to_section(body: str, section: str, entry: str) -> str:
    """Append a bullet entry directly under the named # Section header.

    Inserts before the next top-level section so the entry lands in the correct
    block even when multiple # sections exist in the file.
    """
    header = f"# {section}"
    if header not in body:
        return body.rstrip() + f"\n\n{header}\n- {entry}"
    start = body.index(header) + len(header)
    # Find the start of the next top-level (single-#) section after this one
    next_sec = re.search(r'\n(?=# [^#])', body[start:])
    if next_sec:
        insert_at = start + next_sec.start()
        return body[:insert_at].rstrip() + f"\n- {entry}" + body[insert_at:]
    return body.rstrip() + f"\n- {entry}"


def _parse_char_pres_sections(content: str) -> tuple[list[str], list[str]]:
    """Return (present_bullets, mentioned_bullets) — raw '- key (path)' lines."""
    if "## Present" not in content:
        present = [l.strip() for l in content.splitlines() if l.strip().startswith("- ")]
        return present, []
    present, mentioned, section = [], [], None
    for line in content.splitlines():
        stripped = line.strip()
        if stripped == "## Present":
            section = "present"
        elif stripped == "## Mentioned":
            section = "mentioned"
        elif stripped.startswith("## "):
            section = None
        elif stripped.startswith("- ") and section == "present":
            present.append(stripped)
        elif stripped.startswith("- ") and section == "mentioned":
            mentioned.append(stripped)
    return present, mentioned


def _write_char_pres(present_lines: list[str], mentioned_lines: list[str]) -> str:
    out = ["# Characters Present in Active Scene", "", "## Present"]
    out.extend(present_lines)
    out.append("")
    out.append("## Mentioned")
    out.extend(mentioned_lines)
    return "\n".join(out) + "\n"


def apply_delta(delta: dict, source_turn: int = 0) -> list[str]:
    """Write a state delta returned by Pass 3 back to disk. Returns list of changed file names."""
    changed: list[str] = []

    # Read old scene state before applying delta — needed for location-change detection and timestamps
    old_location: str | None = None
    game_dt = None
    try:
        old_kv, _ = parse_frontmatter(_read(get_root() / "SCENE.md"))
        old_location = old_kv.get("location")
        game_dt = parse_game_datetime(old_kv.get("game_datetime"))
    except Exception:
        pass
    # Timestamp string used for all event/ledger entries this turn
    ts = format_game_timestamp(game_dt) if game_dt else None

    # Keys of characters physically present — used to gate trust changes
    present_char_keys: set[str] = set()
    try:
        cp_lines, _ = _parse_char_pres_sections(_read(get_root() / "Char_Pres.md"))
        for l in cp_lines:
            key = l.split("(")[0].strip().lstrip("- ").lower()
            if key:
                present_char_keys.add(key)
    except Exception:
        pass

    # ── SCENE.md ──────────────────────────────────────────────────────────────
    # game_datetime advances every turn, guaranteed — a "steady increase" even
    # if the extractor's delta is empty or omits time_advance entirely (its
    # prompt asks it not to, but this is the code-level floor, not just a
    # request). {days:0,hours:0,minutes:15} matches the extractor's own
    # brief-conversation default, so a compliant extractor changes nothing;
    # this only fills the gap when it doesn't comply.
    scene_delta = delta.get("scene") or {}
    ta = scene_delta.get("time_advance") if scene_delta else None
    if not isinstance(ta, dict) or not (ta.get("days") or ta.get("hours") or ta.get("minutes")):
        ta = {"days": 0, "hours": 0, "minutes": 15}

    path = get_root() / "SCENE.md"
    kv, body = parse_frontmatter(_read(path))
    if "location" in scene_delta:
        loc = _clean_scene_field(scene_delta["location"])
        if loc:
            kv["location"] = loc
    if "time" in scene_delta:
        tm = _clean_scene_field(scene_delta["time"])
        if tm:
            kv["time"] = tm
    if "active_flags" in scene_delta and isinstance(scene_delta["active_flags"], list):
        kv["active_flags"] = scene_delta["active_flags"]
    base = game_dt or parse_game_datetime(kv.get("game_datetime"))
    new_dt = advance_game_datetime(
        base,
        days=int(ta.get("days", 0)),
        hours=int(ta.get("hours", 0)),
        minutes=int(ta.get("minutes", 0)),
    )
    kv["game_datetime"] = format_game_datetime(new_dt)
    _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")
    changed.append("SCENE.md")

    # ── Character files ────────────────────────────────────────────────────────
    for char_key, char_delta in (delta.get("characters") or {}).items():
        path = get_root() / "characters" / f"{char_key}.md"
        if not path.exists():
            continue
        kv, body = parse_frontmatter(_read(path))

        # trust is a per-pair dict keyed by target ("user" or another present
        # character's key). Migrate a legacy scalar trust: N in-place the
        # first time this file is touched under the new schema.
        trust = kv.get("trust")
        if not isinstance(trust, dict):
            trust = {"user": _int(trust, 50)}

        raw_td = char_delta.get("trust_delta")
        # Back-compat: a bare int/str from an older-style extractor response
        # means "trust toward the player", same as before this schema existed.
        if isinstance(raw_td, dict):
            td_map = raw_td
        elif raw_td is not None:
            td_map = {"user": raw_td}
        else:
            td_map = {}

        for target_id, raw_delta in td_map.items():
            target_id = str(target_id).strip().lower()
            if not target_id:
                continue
            # Only apply if the target is physically present this turn (the
            # player is always present) — a pairwise trust change can't land
            # toward someone who wasn't there to be affected by it.
            if target_id != "user" and target_id not in present_char_keys:
                continue
            if char_key not in present_char_keys:
                continue
            td = _int(raw_delta)
            if not td:
                continue
            td = max(-8, min(8, td))
            trust[target_id] = max(0, min(100, _int(trust.get(target_id), 50) + td))
        kv["trust"] = trust

        event = _s(char_delta.get("new_standalone_event"))
        if event:
            imp = max(0.0, min(1.0, _float(char_delta.get("event_importance"), 0.5)))
            vis = _normalize_visibility(char_delta.get("event_visibility"), present_char_keys, char_key)
            mem_id = uuid.uuid4()
            # Memory Object, serialized as an inline-tagged bullet (append-only,
            # git-diffable — see loader.read_event_log_for_viewer for the parser):
            # [timestamp] content [imp:0.00-1.00] [vis:all|self|k1,k2] [turn:N] [id:uuid]
            tags = f"[imp:{imp:.2f}] [vis:{vis}] [turn:{source_turn}] [id:{mem_id}]"
            entry = f"[{ts}] {event} {tags}" if ts else f"{event} {tags}"
            body = _append_to_section(body, "Event Log", entry)

        _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")
        changed.append(f"characters/{char_key}.md")

    # ── Imp_dates.md ───────────────────────────────────────────────────────────
    entry = (delta.get("imp_dates_entry") or "").strip()
    if entry:
        path = get_root() / "Imp_dates.md"
        _write(path, _read(path).rstrip() + f"\n- {entry}\n")
        changed.append("Imp_dates.md")

    # ── World Canon Facts — globally true, not scoped to any one character ─────
    for wf in (delta.get("world_facts_add") or []):
        if not isinstance(wf, dict):
            continue
        content = _s(wf.get("content"))
        if not content:
            continue
        importance = _float(wf.get("importance"), 0.7)
        append_world_fact(content, importance, source_turn, timestamp=ts)
        changed.append("world_facts.json")

    # ── Char_Pres.md — add/remove/mentioned characters ─────────────────────────
    adds_raw = [_s(s) for s in (delta.get("char_pres_add") or []) if _s(s)]
    removes = [_s(s).lower() for s in (delta.get("char_pres_remove") or []) if _s(s)]
    mentioned_adds_raw = [_s(s) for s in (delta.get("char_mentioned_add") or []) if _s(s)]

    # Built from every character file's own canonical_id/aliases frontmatter
    # (loader.build_identity_table) — the single source of truth for name
    # resolution, replacing what used to be a hardcoded 14-entry map here.
    _ALIASES = build_identity_table()["aliases"]
    PLAYER_KEYS = {"ayanokoji", "kiyotaka", "ayanokoji_kiyotaka"}
    known_stems = {p.stem for p in (get_root() / "characters").glob("*.md") if p.stem != "USER"}

    def _normalize_add(entry: str) -> str:
        raw_key = entry.split("(")[0].strip().lower().replace(" ", "_")
        norm = re.sub(r"[^a-z]", "", raw_key)
        key = _ALIASES.get(norm, raw_key)
        return f"{key} (characters/{key}.md)"

    def _valid_add(entry: str) -> bool:
        key = entry.split("(")[0].strip().lower().replace(" ", "_")
        if key in PLAYER_KEYS:
            return False
        if len(key) > 25 or not key.replace("_", "").isalpha():
            return False
        parts = key.split("_")
        if len(parts) >= 2:
            for i in range(1, len(parts)):
                left  = "_".join(parts[:i])
                right = "_".join(parts[i:])
                if left in known_stems and right in known_stems:
                    return False
        # Predefined roster only: a name that doesn't resolve to an existing
        # character file is dropped rather than allowed to spin one up.
        # Dynamic onboarding of genuinely new characters is explicit future
        # work, not part of this build.
        if key not in known_stems:
            print(f"  [roster: unresolved char_pres_add '{entry}' — predefined roster only, dropped]", flush=True)
            return False
        return True

    normalized_adds = [_normalize_add(e) for e in adds_raw]
    adds = [e for e in normalized_adds if _valid_add(e)]
    normalized_mentioned_adds = [_normalize_add(e) for e in mentioned_adds_raw]

    # Always rewrite Char_Pres.md: reset Mentioned to this turn's output only (prevents accumulation)
    path = get_root() / "Char_Pres.md"
    present_lines, _ = _parse_char_pres_sections(_read(path))  # discard old mentioned_lines

    # Apply present removes
    if removes:
        def _not_removed(line: str) -> bool:
            return not any(
                line.startswith(f"- {r} ") or line == f"- {r}" for r in removes
            )
        present_lines = [l for l in present_lines if _not_removed(l)]

    # Apply present adds
    present_keys = {l.split("(")[0].strip().lstrip("- ").lower() for l in present_lines}
    for e in adds:
        key = e.split("(")[0].strip().lower()
        if key not in present_keys:
            present_lines.append(f"- {e}")
            present_keys.add(key)

    # Build fresh Mentioned from this turn only (no accumulation across turns)
    mentioned_lines: list[str] = []
    mentioned_keys: set[str] = set()
    for e in normalized_mentioned_adds:
        if not _valid_add(e):
            continue
        key = e.split("(")[0].strip().lower()
        if key not in present_keys and key not in mentioned_keys:
            mentioned_lines.append(f"- {e}")
            mentioned_keys.add(key)

    _write(path, _write_char_pres(present_lines, mentioned_lines))
    changed.append("Char_Pres.md")

    # ── Records (precision ledgers) ────────────────────────────────────────────
    for char_key, rec_delta in (delta.get("records") or {}).items():
        rec_path = f"records/bank/{char_key}.md"
        ensure_record_exists(rec_path)
        path = get_root() / rec_path
        kv, body = parse_frontmatter(_read(path))

        cd = _int(rec_delta.get("cash_delta"))
        if cd:
            kv["cash"] = _int(kv.get("cash"), 100000) + cd

        if le := _s(rec_delta.get("ledger_entry")):
            # Prepend timestamp if not already timestamped
            if ts and not le.startswith("["):
                le = f"[{ts}] {le}"
            body = _append_to_section(body, "Ledger", le)

        if ia := _s(rec_delta.get("inventory_add")):
            body = _append_to_section(body, "Inventory", ia)

        if ir := _s(rec_delta.get("inventory_remove")):
            ir_lower = ir.lower()
            body = "\n".join(
                l for l in body.splitlines()
                if not (
                    l.strip().lower() == f"- {ir_lower}"
                    or l.strip().lower() == ir_lower
                    or l.strip().lower().startswith(f"- {ir_lower} ")
                    or l.strip().lower().startswith(f"- {ir_lower}(")
                )
            )

        _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")
        changed.append(f"records/bank/{char_key}.md")

    return changed
