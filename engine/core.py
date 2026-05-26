"""Shared turn logic — used by both api.py (web) and main.py (CLI)."""
import os
import re
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from openai import OpenAI
from loader import (
    read, read_header_only, parse_frontmatter,
    ensure_character_exists, ensure_record_exists, read_record_header,
)
from narrator import narrate
from extractor import navigate, extract
from writer import apply_delta

DIALOGUE_LOG = ROOT / "dialogue_log.jsonl"
LOG_KEEP = 20


def _build_client(key_var: str, url_var: str) -> OpenAI:
    api_key = os.getenv(key_var) or os.getenv("NARRATOR_API_KEY")
    base_url = os.getenv(url_var) or os.getenv("NARRATOR_BASE_URL")
    if not api_key:
        raise RuntimeError(f"{key_var} not set in .env")
    return OpenAI(api_key=api_key, base_url=base_url or None)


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
    paths = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("- ") and "(" in line and ")" in line:
            paths.append(line[line.index("(") + 1: line.index(")")])
    return paths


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
        self.full_log: list[dict] = _load_log()
        self.recent_turns: list[dict] = self.full_log[-4:]

    @property
    def is_new_session(self) -> bool:
        return len(self.full_log) == 0

    @property
    def exchange_count(self) -> int:
        return len(self.full_log) // 2

    def run_turn(self, user_input: str) -> tuple[list[dict], dict]:
        """Run 3 passes. Returns (segments, delta)."""
        scene = read("SCENE.md")
        char_pres_content = read("Char_Pres.md")
        char_paths = parse_char_pres(char_pres_content)

        for p in char_paths:
            ensure_character_exists(p)

        present_set = set(char_paths)
        present_headers = {p: read_header_only(p) for p in char_paths}

        absent_headers: dict[str, str] = {}
        for cf in sorted((ROOT / "characters").glob("*.md")):
            if cf.stem == "USER":
                continue
            path_str = f"characters/{cf.name}"
            if path_str not in present_set:
                absent_headers[path_str] = read_header_only(path_str)

        # Record headers for present characters (navigator uses these to decide
        # whether to load full record files when money/items are mentioned)
        record_headers: dict[str, str] = {}
        for p in char_paths:
            rec_path = f"records/bank/{Path(p).stem}.md"
            try:
                record_headers[rec_path] = read_record_header(rec_path)
            except FileNotFoundError:
                pass

        # ── Pass 1: Navigate ───────────────────────────────────────────────
        extra_paths: list[str] = []
        try:
            extra_paths = navigate(
                self.extractor_client, self.extractor_model,
                scene=scene,
                char_pres=char_pres_content,
                arc_index=self.arc_index,
                present_headers=present_headers,
                absent_headers=absent_headers,
                record_headers=record_headers,
                user_message=user_input,
            )
        except Exception as e:
            print(f"  [navigator: {e}]", flush=True)

        extra_files: dict[str, str] = {}
        for p in extra_paths:
            try:
                extra_files[p] = read(p)
            except FileNotFoundError:
                pass

        present_chars = {p: read(p) for p in char_paths}

        # ── Pass 2: Narrate ────────────────────────────────────────────────
        narrative = narrate(
            self.narrator_client, self.narrator_model,
            soul=self.soul,
            scene=scene,
            present_chars=present_chars,
            extra_files=extra_files,
            user_message=user_input,
            recent_turns=self.recent_turns,
        )

        # Derive speaker before persisting so it lands in the log
        speaker = "Narrator"
        if char_paths:
            try:
                kv, _ = parse_frontmatter(read(char_paths[0]))
                speaker = kv.get("name", Path(char_paths[0]).stem.replace("_", " ").title())
            except Exception:
                speaker = Path(char_paths[0]).stem.replace("_", " ").title()

        # Update in-memory log and persist (speaker stored for history replay)
        self.full_log.append({"role": "user", "content": user_input})
        self.full_log.append({"role": "assistant", "content": narrative, "speaker": speaker})
        if len(self.full_log) > LOG_KEEP:
            self.full_log = self.full_log[-LOG_KEEP:]
        self.recent_turns = [{"role": m["role"], "content": m["content"]} for m in self.full_log[-4:]]
        _save_log(self.full_log)

        # ── Pass 3: Extract & write ────────────────────────────────────────
        delta: dict = {}
        try:
            delta = extract(
                self.extractor_client, self.extractor_model,
                narrative=narrative,
                scene=scene,
                char_pres=char_pres_content,
            )
            if delta:
                apply_delta(delta)
                for p in parse_char_pres(read("Char_Pres.md")):
                    ensure_character_exists(p)
                    self._enrich_new_character(p)
        except Exception as e:
            print(f"  [extractor: {e}]", flush=True)

        segments = parse_segments(narrative, speaker)
        return segments, delta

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
        return {"scene": scene_kv, "stats": stats}

    def get_history(self) -> list[dict]:
        """Return full_log as frontend-ready message list with segments."""
        out = []
        for msg in self.full_log:
            if msg["role"] == "user":
                out.append({"type": "player", "text": msg["content"]})
            elif msg["role"] == "assistant":
                default_speaker = msg.get("speaker", "Narrator")
                segs = parse_segments(msg["content"], default_speaker)
                out.append({"type": "char", "segments": segs})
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
            bio = response.choices[0].message.content.strip()
            if bio and bio != "UNKNOWN":
                from loader import dump_frontmatter
                full_path.write_text(
                    dump_frontmatter(kv) + "\n\n# Background\n" + bio + "\n",
                    encoding="utf-8",
                )
                print(f"  [bio: enriched {name}]", flush=True)
        except Exception as e:
            print(f"  [bio generator: {e}]", flush=True)

    def full_reset(self) -> None:
        """Reset everything to day-1 state."""
        from loader import dump_frontmatter

        # Clear dialogue log
        if DIALOGUE_LOG.exists():
            DIALOGUE_LOG.unlink()
        self.full_log = []
        self.recent_turns = []

        # Reset SCENE.md frontmatter, keep narrative body
        scene_path = ROOT / "SCENE.md"
        kv, body = parse_frontmatter(scene_path.read_text(encoding="utf-8"))
        kv["location"] = "First-year corridor, near Class D entrance"
        kv["time"] = "Afternoon, Day 3 of semester"
        kv["active_flags"] = []
        scene_path.write_text(dump_frontmatter(kv) + "\n\n" + body.strip() + "\n", encoding="utf-8")

        # Reset Char_Pres.md to just horikita
        (ROOT / "Char_Pres.md").write_text(
            "# Characters Present in Active Scene\n\n- horikita (characters/horikita.md)\n",
            encoding="utf-8",
        )

        # Reset horikita: trust → 50, strip Event Log section
        hpath = ROOT / "characters" / "horikita.md"
        if hpath.exists():
            kv, body = parse_frontmatter(hpath.read_text(encoding="utf-8"))
            kv["trust"] = 50
            lines = body.splitlines()
            out_lines, in_events = [], False
            for line in lines:
                if line.strip() == "# Event Log":
                    in_events = True
                elif in_events and line.startswith("# "):
                    in_events = False
                if not in_events:
                    out_lines.append(line)
            hpath.write_text(dump_frontmatter(kv) + "\n\n" + "\n".join(out_lines).strip() + "\n", encoding="utf-8")

        # Delete extra character files (keep horikita, USER)
        for cf in (ROOT / "characters").glob("*.md"):
            if cf.stem not in {"horikita", "USER"}:
                cf.unlink()

        # Reset records: ayanokoji + horikita → cash 100000, clear body; delete others
        rec_dir = ROOT / "records" / "bank"
        if rec_dir.exists():
            for rf in rec_dir.glob("*.md"):
                if rf.stem in {"ayanokoji", "horikita"}:
                    kv, _ = parse_frontmatter(rf.read_text(encoding="utf-8"))
                    kv["cash"] = 100000
                    rf.write_text(dump_frontmatter(kv) + "\n\n", encoding="utf-8")
                else:
                    rf.unlink()
