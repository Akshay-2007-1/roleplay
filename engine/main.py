"""MASM — main game loop. Run: python engine/main.py"""
import os
import sys
import json
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from openai import OpenAI
from loader import read, read_header_only, ensure_character_exists
from narrator import narrate
from extractor import navigate, extract
from writer import apply_delta


def _build_client(key_var: str, url_var: str, fallback_key_var: str, fallback_url_var: str) -> OpenAI:
    api_key = os.getenv(key_var) or os.getenv(fallback_key_var)
    base_url = os.getenv(url_var) or os.getenv(fallback_url_var)
    if not api_key:
        print(f"Error: {key_var} (or {fallback_key_var}) not set in .env")
        sys.exit(1)
    return OpenAI(api_key=api_key, base_url=base_url or None)


def _parse_char_pres(content: str) -> list[str]:
    paths = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("- ") and "(" in line and ")" in line:
            paths.append(line[line.index("(") + 1 : line.index(")")])
    return paths


DIALOGUE_LOG = ROOT / "dialogue_log.jsonl"
LOG_KEEP = 20  # messages = 10 full exchanges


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
    kept = messages[-LOG_KEEP:]
    DIALOGUE_LOG.write_text(
        "\n".join(json.dumps(m, ensure_ascii=False) for m in kept) + "\n",
        encoding="utf-8",
    )


def _sep() -> None:
    print("\n" + "─" * 62 + "\n")


def main() -> None:
    narrator_client = _build_client(
        "NARRATOR_API_KEY", "NARRATOR_BASE_URL",
        "NARRATOR_API_KEY", "NARRATOR_BASE_URL",
    )
    extractor_client = _build_client(
        "EXTRACTOR_API_KEY", "EXTRACTOR_BASE_URL",
        "NARRATOR_API_KEY", "NARRATOR_BASE_URL",
    )
    narrator_model = os.getenv("NARRATOR_MODEL", "llama-3.3-70b-versatile")
    extractor_model = os.getenv("EXTRACTOR_MODEL") or narrator_model

    soul = read("SOUL.md")
    arc_index = read("arcs/arc_index.md")

    # Load persisted dialogue; seed narrator with last 2 exchanges (4 messages)
    full_log: list[dict] = _load_log()
    recent_turns: list[dict] = full_log[-4:]

    resuming = len(full_log) > 0
    try:
        if not resuming:
            print(read("START.md"))
        else:
            print(f"[Resuming session — {len(full_log) // 2} prior exchange(s) loaded.]\n")
    except FileNotFoundError:
        pass
    _sep()

    while True:
        try:
            user_input = input("Ayanokoji > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n\n[Session ended.]")
            break

        if not user_input:
            continue

        low = user_input.lower()

        if low in ("/quit", "/exit", "quit", "exit"):
            print("\n[Session ended.]")
            break

        if low == "/scene":
            print("\n" + read("SCENE.md"))
            continue

        if low == "/chars":
            char_pres = read("Char_Pres.md")
            for p in _parse_char_pres(char_pres):
                print(f"\n{'─'*40}\n{p}\n{'─'*40}")
                print(read(p))
            continue

        # ── Reload mutable state each turn ────────────────────────────────
        scene = read("SCENE.md")
        char_pres_content = read("Char_Pres.md")
        char_paths = _parse_char_pres(char_pres_content)

        for p in char_paths:
            ensure_character_exists(p)

        present_set = set(char_paths)
        present_headers = {p: read_header_only(p) for p in char_paths}

        # Headers for every known character NOT currently in the scene
        absent_headers: dict[str, str] = {}
        for cf in sorted((ROOT / "characters").glob("*.md")):
            if cf.stem == "USER":
                continue
            path_str = f"characters/{cf.name}"
            if path_str not in present_set:
                absent_headers[path_str] = read_header_only(path_str)

        # ── PASS 1: Navigate ───────────────────────────────────────────────
        extra_paths: list[str] = []
        try:
            extra_paths = navigate(
                extractor_client, extractor_model,
                scene=scene,
                char_pres=char_pres_content,
                arc_index=arc_index,
                present_headers=present_headers,
                absent_headers=absent_headers,
                user_message=user_input,
            )
        except Exception as e:
            print(f"  [navigator: {e} — loading no extras]")

        extra_files: dict[str, str] = {}
        for p in extra_paths:
            try:
                extra_files[p] = read(p)
            except FileNotFoundError:
                pass

        present_chars = {p: read(p) for p in char_paths}

        # ── PASS 2: Narrate ────────────────────────────────────────────────
        try:
            narrative = narrate(
                narrator_client, narrator_model,
                soul=soul,
                scene=scene,
                present_chars=present_chars,
                extra_files=extra_files,
                user_message=user_input,
                recent_turns=recent_turns,
            )
        except Exception as e:
            print(f"\n[narrator error: {e}]")
            continue

        _sep()
        print(narrative)
        _sep()

        full_log.append({"role": "user", "content": user_input})
        full_log.append({"role": "assistant", "content": narrative})
        if len(full_log) > LOG_KEEP:
            full_log = full_log[-LOG_KEEP:]
        recent_turns = full_log[-4:]  # narrator always sees last 2 exchanges
        _save_log(full_log)

        # ── PASS 3: Extract & write ────────────────────────────────────────
        try:
            delta = extract(
                extractor_client, extractor_model,
                narrative=narrative,
                scene=scene,
                char_pres=char_pres_content,
            )
            if delta:
                apply_delta(delta)
                # Create stub files for any characters just added to Char_Pres.md
                for p in _parse_char_pres(read("Char_Pres.md")):
                    ensure_character_exists(p)
        except Exception as e:
            print(f"  [extractor: {e} — state not updated this turn]")


if __name__ == "__main__":
    main()
