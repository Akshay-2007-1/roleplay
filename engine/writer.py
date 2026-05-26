"""Apply JSON state deltas back to .md files. LLMs never touch files directly."""
from pathlib import Path
from loader import parse_frontmatter, dump_frontmatter, ensure_record_exists

ROOT = Path(__file__).parent.parent


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _write(p: Path, text: str) -> None:
    p.write_text(text, encoding="utf-8")


def _append_to_section(body: str, section: str, entry: str) -> str:
    """Append a bullet entry under a named # Section, creating it if absent."""
    if f"# {section}" in body:
        idx = body.index(f"# {section}") + len(f"# {section}")
        return body[:idx] + body[idx:].rstrip() + f"\n- {entry}"
    return body.rstrip() + f"\n\n# {section}\n- {entry}"


def apply_delta(delta: dict) -> None:
    """Write a state delta returned by Pass 3 back to disk."""

    # ── SCENE.md ──────────────────────────────────────────────────────────────
    scene_delta = delta.get("scene") or {}
    if scene_delta:
        path = ROOT / "SCENE.md"
        kv, body = parse_frontmatter(_read(path))
        if "location" in scene_delta:
            kv["location"] = scene_delta["location"]
        if "time" in scene_delta:
            kv["time"] = scene_delta["time"]
        if "active_flags" in scene_delta:
            kv["active_flags"] = scene_delta["active_flags"]
        _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")

    # ── Character files ────────────────────────────────────────────────────────
    for char_key, char_delta in (delta.get("characters") or {}).items():
        path = ROOT / "characters" / f"{char_key}.md"
        if not path.exists():
            continue
        kv, body = parse_frontmatter(_read(path))

        td = char_delta.get("trust_delta", 0)
        if td:
            kv["trust"] = max(0, min(100, int(kv.get("trust", 50)) + td))

        event = char_delta.get("new_standalone_event", "").strip()
        if event:
            body = _append_to_section(body, "Event Log", event)

        _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")

    # ── Imp_dates.md ───────────────────────────────────────────────────────────
    entry = (delta.get("imp_dates_entry") or "").strip()
    if entry:
        path = ROOT / "Imp_dates.md"
        _write(path, _read(path).rstrip() + f"\n- {entry}\n")

    # ── Char_Pres.md — add/remove characters ──────────────────────────────────
    adds_raw = [s.strip() for s in (delta.get("char_pres_add") or []) if s.strip()]
    removes = [s.strip().lower() for s in (delta.get("char_pres_remove") or []) if s.strip()]

    # Validate adds: reject any entry whose key is a concatenation of two known character
    # names — a common LLM hallucination. A valid key is a single surname, max 20 chars,
    # no digits, and must not contain an underscore-joined pair of existing character stems.
    known_stems = {p.stem for p in (ROOT / "characters").glob("*.md") if p.stem != "USER"}
    def _valid_add(entry: str) -> bool:
        key = entry.split("(")[0].strip().lower().replace(" ", "_")
        if len(key) > 25 or not key.replace("_", "").isalpha():
            return False
        # Reject if the key is two known stems joined: e.g. "ayanokoji_kushida"
        parts = key.split("_")
        if len(parts) >= 2:
            for i in range(1, len(parts)):
                left  = "_".join(parts[:i])
                right = "_".join(parts[i:])
                if left in known_stems and right in known_stems:
                    return False
        return True

    adds = [e for e in adds_raw if _valid_add(e)]

    if adds or removes:
        path = ROOT / "Char_Pres.md"
        lines = _read(path).splitlines()
        if removes:
            lines = [
                l for l in lines
                if not any(
                    l.strip().startswith(f"- {r} ") or l.strip() == f"- {r}"
                    for r in removes
                )
            ]
        existing = "\n".join(lines).lower()
        for e in adds:
            key = e.split("(")[0].strip().lower()
            if key not in existing:
                lines.append(f"- {e}")
        _write(path, "\n".join(lines).rstrip() + "\n")

    # ── Records (precision ledgers) ────────────────────────────────────────────
    for char_key, rec_delta in (delta.get("records") or {}).items():
        rec_path = f"records/bank/{char_key}.md"
        ensure_record_exists(rec_path)
        path = ROOT / rec_path
        kv, body = parse_frontmatter(_read(path))

        cd = rec_delta.get("cash_delta", 0)
        if cd:
            kv["cash"] = int(kv.get("cash", 100000)) + cd

        if le := rec_delta.get("ledger_entry", "").strip():
            body = _append_to_section(body, "Ledger", le)

        if ia := rec_delta.get("inventory_add", "").strip():
            body = _append_to_section(body, "Inventory", ia)

        if ir := rec_delta.get("inventory_remove", "").strip():
            # Remove the line containing the item
            body_lines = body.splitlines()
            body = "\n".join(
                l for l in body_lines if ir.lower() not in l.lower()
            )

        _write(path, dump_frontmatter(kv) + "\n\n" + body + "\n")
