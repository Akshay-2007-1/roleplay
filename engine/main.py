"""MASM — CLI fallback. Prefer: uvicorn engine.api:app --reload"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core import Engine, parse_char_pres
from loader import read


def _sep() -> None:
    print("\n" + "─" * 62 + "\n")


def main() -> None:
    engine = Engine()

    if engine.is_new_session:
        try:
            print(read("START.md"))
        except FileNotFoundError:
            pass
    else:
        print(f"[Resuming — {engine.exchange_count} prior exchange(s).]\n")
    _sep()

    while True:
        try:
            user_input = input("Ayanokoji > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n[Session ended.]")
            break

        low = user_input.lower()
        if not user_input:
            continue
        if low in ("/quit", "/exit", "quit", "exit"):
            print("[Session ended.]")
            break
        if low == "/scene":
            print("\n" + read("SCENE.md"))
            continue
        if low == "/chars":
            for p in parse_char_pres(read("Char_Pres.md")):
                print(f"\n{'─'*40}\n{p}\n{'─'*40}")
                print(read(p))
            continue

        try:
            segments, delta, file_changes, tokens = engine.run_turn(user_input)
            _sep()
            for seg in segments:
                print(f"[ {seg['speaker']} ]\n\n{seg['text']}\n")
            sess = tokens.get("session", {})
            print(
                f"[turn: ↑{tokens.get('in', 0)} ↓{tokens.get('out', 0)} tok "
                f"~${tokens.get('cost_usd', 0):.4f}  ·  "
                f"session: {sess.get('turns', 0)} turns ~${sess.get('cost_usd', 0):.4f}]"
            )
            _sep()
        except Exception as e:
            print(f"\n[Error: {e}]")


if __name__ == "__main__":
    main()
