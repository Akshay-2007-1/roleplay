"""Pass 2 — Narrative generation via any OpenAI-compatible endpoint."""
from openai import OpenAI


def narrate(
    client: OpenAI,
    model: str,
    soul: str,
    scene: str,
    present_chars: dict[str, str],
    extra_files: dict[str, str],
    user_message: str,
    recent_turns: list[dict],
) -> str:
    parts = [f"# SOUL\n{soul}", f"# CURRENT SCENE\n{scene}"]

    if present_chars:
        chars_block = "\n\n---\n\n".join(
            f"## {p}\n{c}" for p, c in present_chars.items()
        )
        parts.append(f"# PRESENT CHARACTERS\n{chars_block}")

    if extra_files:
        extra_block = "\n\n---\n\n".join(
            f"## {p}\n{c}" for p, c in extra_files.items()
        )
        parts.append(f"# REFERENCE FILES\n{extra_block}")

    system_prompt = "\n\n".join(parts)

    messages = [{"role": "system", "content": system_prompt}]
    messages += list(recent_turns)
    messages.append({"role": "user", "content": user_message})

    response = client.chat.completions.create(
        model=model,
        max_tokens=1024,
        messages=messages,
    )
    return response.choices[0].message.content.strip()
