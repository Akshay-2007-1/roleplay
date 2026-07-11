"""Pass 2 — Narrative generation via any OpenAI-compatible endpoint.

Prompt layout is tuned for automatic prompt caching (e.g. aicredits / Anthropic):
the SYSTEM message is a byte-stable prefix (SOUL + immutable character canon) that
repeats unchanged every turn, so the provider can serve it from cache at ~0.1x.
All volatile context (scene, live character state, recent turns, the player's input)
lives AFTER that prefix and never pollutes the cacheable portion.
"""
import json
import re
from pathlib import Path
from openai import OpenAI

# Structured Outputs schema (OpenAI json_schema strict mode): guarantees the
# model actually segments its response by speaker instead of relying on it to
# remember the [SPEAKER: Name] text convention under free generation, which in
# practice it skipped most of the time even in genuinely multi-character
# turns. Not all providers in the fallback chain support this response_format
# — narrate() tries it and falls back to legacy free-text generation (which
# still relies on the SOUL.md prompt instruction) on any failure.
_SEGMENT_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "narrative_segments",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "segments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "speaker": {
                                "type": "string",
                                "description": "Present character's full name, or 'Narrator' for pure scene description not attributable to one character.",
                            },
                            "text": {"type": "string"},
                        },
                        "required": ["speaker", "text"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["segments"],
            "additionalProperties": False,
        },
    },
}


def _segments_to_tagged_text(segments: list[dict]) -> str:
    """Reconstruct legacy [SPEAKER: Name] tagged text from structured segments.

    Keeps core.py's existing parse_segments()/_SPEAKER_RE splitting unchanged —
    structured output only changes how reliably the tags get produced, not the
    downstream contract.
    """
    return "\n\n".join(
        f"[SPEAKER: {s.get('speaker', 'Narrator')}]\n{s.get('text', '')}"
        for s in segments
        if s.get("text")
    )


def _system_message(stable_text: str, cache: bool) -> dict:
    """System message. With cache=True, tag the stable block with an explicit
    ephemeral cache_control breakpoint for providers that honour it; otherwise a
    plain string (automatic prefix caching still applies on supporting backends)."""
    if cache:
        return {
            "role": "system",
            "content": [
                {"type": "text", "text": stable_text,
                 "cache_control": {"type": "ephemeral"}},
            ],
        }
    return {"role": "system", "content": stable_text}


def _continue_truncated(
    client: OpenAI, model: str, messages: list[dict], text: str, max_tokens: int,
) -> tuple[str, dict]:
    """One bounded continuation attempt when a plain-text response was cut
    off by max_tokens (finish_reason == "length") — asks the model to
    continue exactly where it left off, rather than silently returning a
    response truncated mid-sentence. Not applied to structured-output
    truncation (a cut-off JSON structure can't be sensibly text-continued;
    narrate() falls back to a fresh legacy call in that case instead).
    """
    continuation_messages = messages + [
        {"role": "assistant", "content": text},
        {"role": "user", "content": (
            "Continue exactly where you left off — do not repeat anything already "
            "written, do not restart, do not summarize. Just continue the sentence "
            "or scene naturally from the exact cutoff point."
        )},
    ]
    try:
        response = client.chat.completions.create(
            model=model, max_tokens=max_tokens, messages=continuation_messages,
        )
        usage = response.usage
        tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
        more = (response.choices[0].message.content or "").strip()
        return (text + " " + more).strip() if more else text, tokens
    except Exception:
        return text, {"in": 0, "out": 0}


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
    canon: str = "",
    cache: bool = False,
    max_tokens: int = 2200,
    structured: bool = True,
    regeneration_note: str = "",
    world_facts: list[dict] | None = None,
) -> tuple[str, dict]:
    # ── Stable prefix (cache target) — identical every turn ───────────────────
    stable_parts = [f"# SOUL\n{soul}"]
    if canon:
        stable_parts.append(
            "# CHARACTER CANON (immutable reference — never contradict these facts)\n"
            + canon
        )
    if world_facts:
        # Globally known facts, not scoped to any one character — always
        # included in full (never retrieval-trimmed/pre-narration-filtered;
        # expected to stay small). Lives in the STABLE prefix, not the
        # volatile per-turn context: these change rarely (append-only, only
        # when something canon-level happens), unlike scene/present-chars
        # which change every turn — so this is what prompt caching is for.
        # Putting it in the volatile section would mean paying for the full,
        # ever-growing list as fresh uncached input tokens on every single
        # turn, forever, which defeats the point of it staying small/cheap.
        wf_block = "\n".join(f"- {f['content']}" for f in world_facts)
        stable_parts.append(f"# WORLD CANON FACTS (known to everyone, regardless of presence)\n{wf_block}")
    stable_system = "\n\n".join(stable_parts)

    # ── Volatile context — placed in the live user turn, never cached ─────────
    ctx = [f"# CURRENT SCENE\n{scene}"]

    if present_chars:
        chars_block = "\n\n---\n\n".join(f"## {p}\n{c}" for p, c in present_chars.items())
        ctx.append(f"# PRESENT CHARACTERS\n{chars_block}")

    if mentioned_chars:
        mc_block = "\n\n---\n\n".join(
            f"## {p} [MENTIONED]\n{h}" for p, h in mentioned_chars.items()
        )
        ctx.append(
            "# MENTIONED CHARACTERS (referenced in dialogue, not physically present)\n"
            + mc_block
        )

    if extra_files:
        extra_block = "\n\n---\n\n".join(f"## {p}\n{c}" for p, c in extra_files.items())
        ctx.append(f"# REFERENCE FILES\n{extra_block}")

    # Off-screen registry: only characters referenced by name in this turn or the
    # last 2 turns. Keeps the narrator grounded without a flat per-turn token tax.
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
        ctx.append(f"# CHARACTER REGISTRY (off-screen — background only)\n{reg_block}")

    context_block = "\n\n".join(ctx)
    live_user = f"{context_block}\n\n# PLAYER INPUT (Ayanokoji)\n{user_message}"
    if regeneration_note:
        live_user += f"\n\n# CORRECTION REQUIRED (previous attempt leaked private information)\n{regeneration_note}"

    messages = [_system_message(stable_system, cache)]
    messages += list(recent_turns)
    messages.append({"role": "user", "content": live_user})

    if structured:
        try:
            response = client.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                messages=messages,
                response_format=_SEGMENT_RESPONSE_FORMAT,
            )
            usage = response.usage
            tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
            # A response cut off by max_tokens (finish_reason == "length") is
            # untrustworthy here even if it happens to parse — a truncated
            # JSON structure can't be sensibly text-continued the way plain
            # prose can, so fall through to the legacy path below instead of
            # returning a silently-incomplete structured result.
            finish_reason = getattr(response.choices[0], "finish_reason", None)
            parsed = json.loads(response.choices[0].message.content or "{}")
            segments = parsed.get("segments") or []
            text = _segments_to_tagged_text(segments)
            if text and finish_reason != "length":
                return text.strip(), tokens
        except Exception:
            pass  # provider doesn't support structured output, or model returned
            # something that didn't parse — fall back to legacy free-text below.

    response = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=messages,
    )
    usage = response.usage
    tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
    text = (response.choices[0].message.content or "").strip()
    finish_reason = getattr(response.choices[0], "finish_reason", None)
    if finish_reason == "length" and text:
        # Cut off mid-sentence/mid-scene — one bounded continuation rather
        # than silently returning a truncated response and breaking immersion.
        text, more_tokens = _continue_truncated(client, model, messages, text, max_tokens)
        tokens["in"] += more_tokens["in"]
        tokens["out"] += more_tokens["out"]
    return text, tokens
