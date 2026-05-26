"""File loading utilities — all I/O relative to project root."""
from pathlib import Path

ROOT = Path(__file__).parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def read_header_only(path: str) -> str:
    """Return frontmatter + biography for a character file, stripping Event Log.
    Keeps the navigator's input small while preserving identity/trust data."""
    text = read(path)
    cutoff = text.find("# Event Log")
    if cutoff != -1:
        text = text[:cutoff].rstrip()
    return text


def ensure_character_exists(path: str) -> None:
    """Create a character file from template if it doesn't exist yet."""
    full = ROOT / path
    if full.exists():
        return
    name = full.stem.replace("_", " ").title()
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(
        f"---\nname: {name}\ntrust: 50\n---\n"
        f"# Biography\nNo information recorded yet.\n\n"
        f"# Event Log\n- File auto-created.\n",
        encoding="utf-8",
    )
