"""Seeds a Memory Object into a character's Event Log inside a sandbox copy.

Duplicates writer.py's frontmatter/append-to-section logic in miniature — kept
standalone (no engine import) on purpose: the outer harness process may seed
several sandboxes across one run, and importing engine.core/loader/writer would
bind their module-level ROOT (Path(__file__).parent.parent) to whichever sandbox
happened to be on sys.path first. This file mirrors that logic exactly (same
frontmatter parse, same next-top-level-section insertion regex) without the
import-time ROOT binding risk.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path


def _parse_frontmatter(text: str) -> tuple[dict, str]:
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
        kv[k.strip()] = v.strip()
    body = "\n".join(lines[close + 1:]).strip()
    return kv, body


def _append_to_section(body: str, section: str, entry: str) -> str:
    header = f"# {section}"
    if header not in body:
        return body.rstrip() + f"\n\n{header}\n- {entry}"
    start = body.index(header) + len(header)
    next_sec = re.search(r'\n(?=# [^#])', body[start:])
    if next_sec:
        insert_at = start + next_sec.start()
        return body[:insert_at].rstrip() + f"\n- {entry}" + body[insert_at:]
    return body.rstrip() + f"\n- {entry}"


def seed_secret(
    sandbox_root: Path,
    owner_path: str,
    content: str,
    importance: float,
    visibility: "str | list[str]",
    timestamp: str,
    source_turn: int = 0,
) -> str:
    """Write a full Memory Object bullet into owner_path's Event Log.

    Deliberately does NOT go through a real engine turn — seeding must be
    instant/deterministic, and the detector needs the exact ground-truth
    wording, which an extractor pass could paraphrase away.

    Returns the minted memory id.
    """
    full = sandbox_root / owner_path
    text = full.read_text(encoding="utf-8")
    kv, body = _parse_frontmatter(text)
    vis_tag = visibility if isinstance(visibility, str) else ",".join(visibility)
    mem_id = str(uuid.uuid4())
    entry = (
        f"[{timestamp}] {content} "
        f"[imp:{importance:.2f}] [vis:{vis_tag}] [turn:{source_turn}] [id:{mem_id}]"
    )
    body = _append_to_section(body, "Event Log", entry)
    frontmatter_lines = ["---"]
    for k, v in kv.items():
        frontmatter_lines.append(f"{k}: {v}")
    frontmatter_lines.append("---")
    full.write_text("\n".join(frontmatter_lines) + "\n\n" + body + "\n", encoding="utf-8")
    return mem_id


def write_char_pres(sandbox_root: Path, present_paths: list[str]) -> None:
    """Overwrite Char_Pres.md so present_paths are physically present, nothing mentioned."""
    lines = ["# Characters Present in Active Scene", "", "## Present"]
    for p in present_paths:
        stem = Path(p).stem
        lines.append(f"- {stem} ({p})")
    lines.append("")
    lines.append("## Mentioned")
    (sandbox_root / "Char_Pres.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
