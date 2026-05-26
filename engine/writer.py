"""Apply JSON state deltas back to .md files. LLMs never touch files directly."""
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _write(p: Path, text: str) -> None:
    p.write_text(text, encoding="utf-8")


def _parse_frontmatter(text: str) -> tuple[dict, str]:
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
        try:
            kv[k.strip()] = int(v)
        except ValueError:
            if v.startswith("[") and v.endswith("]"):
                inner = v[1:-1].strip()
                kv[k.strip()] = (
                    [x.strip().strip("\"'") for x in inner.split(",")]
                    if inner
                    else []
                )
            else:
                kv[k.strip()] = v

    body = "\n".join(lines[close + 1 :]).strip()
    return kv, body


def _dump_frontmatter(kv: dict) -> str:
    lines = ["---"]
    for k, v in kv.items():
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(str(x) for x in v)}]")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines)


def apply_delta(delta: dict) -> None:
    """Write a state delta returned by Pass 3 back to disk."""

    # ── SCENE.md ──────────────────────────────────────────────────────────
    scene_delta = delta.get("scene") or {}
    if scene_delta:
        path = ROOT / "SCENE.md"
        kv, body = _parse_frontmatter(_read(path))
        if "location" in scene_delta:
            kv["location"] = scene_delta["location"]
        if "time" in scene_delta:
            kv["time"] = scene_delta["time"]
        if "active_flags" in scene_delta:
            kv["active_flags"] = scene_delta["active_flags"]
        _write(path, _dump_frontmatter(kv) + "\n\n" + body + "\n")

    # ── Character files ────────────────────────────────────────────────────
    for char_key, char_delta in (delta.get("characters") or {}).items():
        path = ROOT / "characters" / f"{char_key}.md"
        if not path.exists():
            continue
        kv, body = _parse_frontmatter(_read(path))

        td = char_delta.get("trust_delta", 0)
        if td:
            kv["trust"] = max(0, min(100, int(kv.get("trust", 50)) + td))

        event = char_delta.get("new_standalone_event", "").strip()
        if event:
            if "# Event Log" in body:
                body = body.rstrip() + f"\n- {event}"
            else:
                body = body.rstrip() + f"\n\n# Event Log\n- {event}"

        _write(path, _dump_frontmatter(kv) + "\n\n" + body + "\n")

    # ── Imp_dates.md ───────────────────────────────────────────────────────
    entry = (delta.get("imp_dates_entry") or "").strip()
    if entry:
        path = ROOT / "Imp_dates.md"
        content = _read(path).rstrip()
        _write(path, content + f"\n- {entry}\n")

    # ── Char_Pres.md — add/remove characters from active scene ────────────
    adds = [s.strip() for s in (delta.get("char_pres_add") or []) if s.strip()]
    removes = [s.strip().lower() for s in (delta.get("char_pres_remove") or []) if s.strip()]

    if adds or removes:
        path = ROOT / "Char_Pres.md"
        lines = _read(path).splitlines()
        # Remove departing characters (match on the name key before the space)
        if removes:
            lines = [
                l for l in lines
                if not any(
                    l.strip().startswith(f"- {r} ") or l.strip() == f"- {r}"
                    for r in removes
                )
            ]
        # Append arriving characters (skip duplicates)
        existing = "\n".join(lines).lower()
        for entry in adds:
            key = entry.split("(")[0].strip().lower()
            if key not in existing:
                lines.append(f"- {entry}")
        _write(path, "\n".join(lines).rstrip() + "\n")
