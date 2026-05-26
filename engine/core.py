"""Shared turn logic — used by both api.py (web) and main.py (CLI)."""
import os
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

    def run_turn(self, user_input: str) -> tuple[str, dict, str]:
        """Run 3 passes. Returns (narrative, delta, speaker_display_name)."""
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

        # Update in-memory log and persist
        self.full_log.append({"role": "user", "content": user_input})
        self.full_log.append({"role": "assistant", "content": narrative})
        if len(self.full_log) > LOG_KEEP:
            self.full_log = self.full_log[-LOG_KEEP:]
        self.recent_turns = self.full_log[-4:]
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
        except Exception as e:
            print(f"  [extractor: {e}]", flush=True)

        # Derive speaker display name from first present character
        speaker = "Narrator"
        if char_paths:
            try:
                kv, _ = parse_frontmatter(read(char_paths[0]))
                speaker = kv.get("name", Path(char_paths[0]).stem.replace("_", " ").title())
            except Exception:
                speaker = Path(char_paths[0]).stem.replace("_", " ").title()

        return narrative, delta, speaker

    def get_state(self) -> dict:
        """Current scene + present character frontmatter + all record frontmatter."""
        char_pres_content = read("Char_Pres.md")
        char_paths = parse_char_pres(char_pres_content)

        characters: dict = {}
        for p in char_paths:
            try:
                kv, _ = parse_frontmatter(read(p))
                characters[Path(p).stem] = kv
            except Exception:
                pass

        records: dict = {}
        rec_dir = ROOT / "records" / "bank"
        if rec_dir.exists():
            for rf in sorted(rec_dir.glob("*.md")):
                try:
                    kv, _ = parse_frontmatter(rf.read_text(encoding="utf-8"))
                    records[rf.stem] = kv
                except Exception:
                    pass

        scene_kv, _ = parse_frontmatter(read("SCENE.md"))
        return {"scene": scene_kv, "characters": characters, "records": records}
