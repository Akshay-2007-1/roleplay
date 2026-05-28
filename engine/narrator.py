"""Pass 2 — Narrative generation via any OpenAI-compatible endpoint."""
import re
from pathlib import Path
from openai import OpenAI


def narrate(
    client: OpenAI,
    model: str,
    soul: str,
    scene: str,
    present_chars: dict[str, str],
    extra_files: dict[str, str],
    absent_headers: dict[str, str],
    mentioned_chars: dict[str, str],
    user_message: str,
    recent_turns: list[dict],
) -> str:
    parts = [f"# SOUL\n{soul}", f"# CURRENT SCENE\n{scene}"]

    if present_chars:
        chars_block = "\n\n---\n\n".join(
            f"## {p}\n{c}" for p, c in present_chars.items()
        )
        parts.append(f"# PRESENT CHARACTERS\n{chars_block}")

    if mentioned_chars:
        mc_block = "\n\n---\n\n".join(
            f"## {p} [MENTIONED]\n{h}" for p, h in mentioned_chars.items()
        )
        parts.append(f"# MENTIONED CHARACTERS (referenced in dialogue, not physically present)\n{mc_block}")

    if extra_files:
        extra_block = "\n\n---\n\n".join(
            f"## {p}\n{c}" for p, c in extra_files.items()
        )
        parts.append(f"# REFERENCE FILES\n{extra_block}")

    # Include absent character headers for characters referenced in this turn.
    # Skips mentioned_chars (already in their own block above) and present_chars.
    mentioned_words = {w.lower() for w in re.findall(r'\b\w+\b', user_message)}
    for turn in recent_turns:
        mentioned_words.update(w.lower() for w in re.findall(r'\b\w+\b', turn.get("content", "")))

    registry = {}
    already_covered = set(present_chars) | set(extra_files) | set(mentioned_chars)
    for p, h in absent_headers.items():
        if p in already_covered:
            continue
        stem = Path(p).stem.lower()
        name_words: set[str] = set()
        for line in h.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("name:"):
                name_words = {w.lower() for w in stripped.split(":", 1)[1].split()}
                break
        if stem in mentioned_words or name_words & mentioned_words:
            registry[p] = h

    if registry:
        reg_block = "\n\n---\n\n".join(
            f"## {p} [OFF-SCREEN]\n{h}" for p, h in registry.items()
        )
        parts.append(f"# CHARACTER REGISTRY (off-screen — background only)\n{reg_block}")

    system_prompt = "\n\n".join(parts)

    messages = [{"role": "system", "content": system_prompt}]
    messages += list(recent_turns)
    messages.append({"role": "user", "content": user_message})

    response = client.chat.completions.create(
        model=model,
        max_tokens=1536,
        messages=messages,
    )
    usage = response.usage
    tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
    return (response.choices[0].message.content or "").strip(), tokens
