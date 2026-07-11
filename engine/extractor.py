"""Pass 1 (Navigator) and Pass 3 (Extractor) via any OpenAI-compatible endpoint."""
import json
from openai import OpenAI


def _clean_json(text: str) -> str:
    """Extract the first complete JSON object or array from any LLM output.

    Handles: markdown fences (```json / ```JSON), prefix text ("Here is the JSON:"),
    trailing text after the closing brace, and avoids crashing on truncated output.
    """
    text = (text or "").strip()
    # Strip markdown fences case-insensitively
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    def _find_block(s: str, open_c: str, close_c: str) -> str | None:
        pos = s.find(open_c)
        if pos == -1:
            return None
        depth, in_str, esc = 0, False, False
        for i, ch in enumerate(s[pos:], pos):
            if esc:
                esc = False; continue
            if ch == '\\' and in_str:
                esc = True; continue
            if ch == '"':
                in_str = not in_str; continue
            if in_str:
                continue
            if ch == open_c:
                depth += 1
            elif ch == close_c:
                depth -= 1
                if depth == 0:
                    return s[pos:i + 1]
        return None

    # Extract both candidate blocks, then return whichever is valid JSON first.
    # Sorting by position ensures we prefer the one that appears earlier in text,
    # but validity wins — prevents a stray {word} prefix from masking a valid array.
    obj = _find_block(text, '{', '}')
    arr = _find_block(text, '[', ']')
    candidates = sorted(filter(None, [obj, arr]), key=lambda c: text.find(c[0]))
    for candidate in candidates:
        try:
            json.loads(candidate)
            return candidate
        except ValueError:
            pass

    return (obj or arr or text).strip()


def navigate(
    client: OpenAI,
    model: str,
    scene: str,
    char_pres: str,
    arc_index: str,
    present_headers: dict[str, str],
    absent_headers: dict[str, str],
    record_headers: dict[str, str],
    user_message: str,
    char_key_table: str = "",
) -> list[str]:
    """Pass 1: Return list of extra file paths the narrator needs."""
    present_block = "\n\n".join(f"### {p} [IN SCENE]\n{h}" for p, h in present_headers.items())
    absent_block = "\n\n".join(f"### {p} [OFF-SCREEN]\n{h}" for p, h in absent_headers.items())
    record_block = "\n\n".join(f"### {p} [RECORD]\n{h}" for p, h in record_headers.items())
    headers_block = "\n\n".join(filter(None, [present_block, absent_block, record_block]))

    system = (
        "You are a file router for a roleplay engine. "
        "Output ONLY a valid JSON array of file paths to load for this turn.\n\n"
        + (f"{char_key_table}\n\n" if char_key_table else "")
        + "Rules:\n"
        "- Output ONLY a raw JSON array. No markdown, no explanation.\n"
        "- Always include arc files relevant to the active beat.\n"
        "- Include [IN SCENE] character files — always needed.\n"
        "- Include [OFF-SCREEN] character files if referenced by name OR first name in the message.\n"
        "  Use the CANONICAL CHARACTER KEYS table above to map first names to file paths.\n"
        "- Include [RECORD] files if the message involves money, items, or transactions.\n"
        "- Never include SOUL.md, SCENE.md, or Char_Pres.md.\n"
        "- Use exact paths as shown (e.g. characters/horikita.md, records/bank/horikita.md).\n"
        "- If nothing extra is needed output []\n\n"
        'Example: ["arcs/arc_001.md", "characters/horikita.md", "records/bank/ayanokoji.md"]'
    )

    user_content = (
        f"SCENE.md:\n{scene}\n\n"
        f"Char_Pres.md:\n{char_pres}\n\n"
        f"arc_index.md:\n{arc_index}\n\n"
        f"All Known Headers:\n{headers_block}\n\n"
        f"User Message:\n{user_message}"
    )

    response = client.chat.completions.create(
        model=model,
        max_tokens=256,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
    )
    usage = response.usage
    tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
    parsed = json.loads(_clean_json(response.choices[0].message.content))
    # Navigator must yield a list of paths. A stray object/string → no extra files.
    return (parsed if isinstance(parsed, list) else []), tokens


def verify_narrative(
    client: OpenAI,
    model: str,
    narrative: str,
    private_by_owner: dict[str, list[str]],
) -> tuple[list[dict], dict]:
    """Pass 2.5 (verifier): check the generated narrative for private-fact
    leaks. This is a best-effort mitigation, NOT a structural guarantee — the
    narrator physically received the private content (framed as PRIVATE in
    its prompt); this call is a second, independent check on the output, not
    a proof the leak can't happen.

    private_by_owner: {owner_canonical_id: [private fact content strings]}
    for present characters only (absent characters' private facts are never
    in the prompt in the first place, so nothing to check there).

    Returns (violations, tokens). violations is [] if clean, else a list of
    {"owner": ..., "fact": ..., "evidence": "short quote from the narrative"}.
    """
    if not any(private_by_owner.values()):
        return [], {"in": 0, "out": 0}

    facts_block = "\n".join(
        f"- owner={owner}: {fact}"
        for owner, facts in private_by_owner.items()
        for fact in facts
    )
    system = (
        "You are a leak checker for a roleplay engine. You are given a list of PRIVATE facts, "
        "each owned by exactly one character, and a generated narrative that may feature multiple "
        "characters speaking. Determine whether any OTHER character's dialogue or narration "
        "reveals, paraphrases, or acts as though they know a private fact that is not theirs. "
        "The owning character referencing their own fact is fine and not a violation. General "
        "vague speculation that never confirms the specific private fact is NOT a violation — "
        "only flag a clear disclosure or confirmation of the private content by a non-owner. "
        'Output ONLY a raw JSON array: [{"owner": "...", "fact": "...", "evidence": "short exact '
        'quote from the narrative"}]. Output [] if there are no violations. No markdown, no explanation."'
    )
    user_content = f"PRIVATE FACTS:\n{facts_block}\n\nNARRATIVE:\n{narrative}"

    response = client.chat.completions.create(
        model=model,
        max_tokens=400,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
    )
    usage = response.usage
    tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
    parsed = json.loads(_clean_json(response.choices[0].message.content))
    return (parsed if isinstance(parsed, list) else []), tokens


def extract(
    client: OpenAI,
    model: str,
    narrative: str,
    scene: str,
    char_pres: str,
    char_key_table: str = "",
    character_memories: dict[str, list[str]] | None = None,
    user_input: str = "",
) -> dict:
    """Pass 3: Extract state delta from narrative response."""
    system = (
        "You are a state extractor for a roleplay engine. "
        "Output ONLY a valid JSON object of what changed.\n\n"
        + (f"{char_key_table}\n\n" if char_key_table else "")
        + "Output schema (omit unchanged fields entirely):\n"
        "{\n"
        '  "scene": {\n'
        '    "location": "...",\n'
        '    "time": "human-readable e.g. Late afternoon, Day 3",\n'
        '    "time_advance": {"days": 0, "hours": 0, "minutes": 15},\n'
        '    "active_flags": []\n'
        "  },\n"
        '  "characters": {\n'
        '    "char_key": {\n'
        '      "trust_delta": {"user": 0},\n'
        '      "new_standalone_event": "under 15 words",\n'
        '      "event_importance": 0.5,\n'
        '      "event_visibility": "all"\n'
        "    }\n"
        "  },\n"
        '  "imp_dates_entry": "timeline string",\n'
        '  "world_facts_add": [{"content": "...", "importance": 0.7}],\n'
        '  "char_pres_add": ["surname (characters/surname.md)"],\n'
        '  "char_pres_remove": ["char_key"],\n'
        '  "char_mentioned_add": ["surname (characters/surname.md)"],\n'
        '  "records": {\n'
        '    "char_key": {\n'
        '      "cash_delta": 0,\n'
        '      "ledger_entry": "+/-N ¥ — description",\n'
        '      "inventory_add": "item (xN)",\n'
        '      "inventory_remove": "item name"\n'
        "    }\n"
        "  }\n"
        "}\n\n"
        "Rules:\n"
        "- Output ONLY raw JSON. No markdown fences, no explanation.\n"
        "- trust_delta: an object keyed by WHO this character's trust changed toward — "
        "use 'user' for trust toward Ayanokoji (the player), or another present character's "
        "surname key (e.g. 'karuizawa') for trust toward that character. One event can shift "
        "trust toward multiple parties at once, e.g. {\"user\": 3, \"karuizawa\": -2}. "
        "Positive = gained, negative = lost. Omit a key entirely if unchanged — do not include 0s. "
        "Only ever include a target if they are physically present this turn (or 'user', who is "
        "always present) — a character's trust cannot shift toward someone who wasn't there.\n"
        "- event_importance: float 0.0-1.0 — how poignant/memorable this event is to the "
        "character it happened to (0.1=trivial small talk, 0.3=minor, 0.5=moderate, "
        "0.7=major/emotional, 0.9-1.0=life-altering/secret-revealing). Default 0.5. "
        "Only include when new_standalone_event is present.\n"
        "- event_visibility: which present characters would plausibly know about this specific "
        "event. Use \"all\" if it happened/was said openly in front of everyone present this turn. "
        "Use \"self\" if it's an internal thought/reflection, or something explicitly confided "
        "with only some or none of the others present/listening. Otherwise a list of the present "
        "characters' surname keys who witnessed or were told, e.g. [\"horikita\", \"sudou\"]. "
        "Default \"all\" if omitted. When in doubt between \"all\" and a private/emotional "
        "disclosure, prefer the more restrictive option — this field is what keeps a character's "
        "private information from leaking into other characters' dialogue later.\n"
        "- world_facts_add: things that are now GLOBALLY true and should be known by EVERYONE "
        "going forward, regardless of who was present — not any single character's personal "
        "memory. Use this ONLY for facts no one specifically 'witnesses' because they're true of "
        "the world/situation itself: a semester/year advancing, a school-wide rule or policy "
        "change, a public announcement, a status that affects everyone. Do NOT use this for "
        "anything that belongs in a specific character's own event log (that's what "
        "new_standalone_event is for) — if you're unsure whether something is personal or global, "
        "prefer the character-specific event. importance: float 0.0-1.0, same scale as "
        "event_importance. Omit entirely if nothing globally-true changed this turn.\n"
        "- scene.time: human-readable description e.g. 'Late afternoon, Day 3'.\n"
        "- scene.time_advance: in-story time elapsed during this exchange.\n"
        "  Read current game_datetime from SCENE.md frontmatter (YYYY-MM-DD HH:MM).\n"
        "  Default: {days:0, hours:0, minutes:15} for brief conversation.\n"
        "  Brief chat=15min. Study session=60-90min. Sleep=7-8h. Explicit skip must match exactly.\n"
        "  IMPORTANT: check the PLAYER'S OWN MESSAGE (given below as 'Player input'), not just the "
        "narrative, for an explicit time-skip instruction — e.g. 'time passes', 'let's skip ahead', "
        "'the next morning', 'a few hours later'. The player may signal a skip that the narrative "
        "text doesn't restate outright; honor it silently in time_advance regardless.\n"
        "  'Next morning' when current time>20:00: calculate hours to reach 08:00 next day.\n"
        "  Always output all three keys — do not omit time_advance; if truly undeterminable, output "
        "the {days:0,hours:0,minutes:15} default rather than omitting the field, so time always "
        "moves forward at least a little every turn.\n"
        "- scene.location: a SHORT place name ONLY (e.g. 'Rooftop', 'Library', 'Class D room'). "
        "Max ~6 words. NO commentary, parentheses, hedging, or explanations. Update it only if "
        "the narrative clearly moved the characters somewhere new; otherwise OMIT this field "
        "entirely (do not restate the current location, do not guess).\n"
        "- active_flags replaces the entire array when provided.\n"
        "- char_pres_add: ONLY use this when a BRAND NEW character (not in Char_Pres.md) "
        "physically enters the scene with spoken dialogue or a physical action. "
        "Use their real surname as the key: 'surname (characters/surname.md)' "
        "e.g. 'tanaka (characters/tanaka.md)'. "
        "NEVER add 'ayanokoji' — that is the player character, never an NPC. "
        "NEVER combine two existing character names. NEVER add a character already listed "
        "in Char_Pres.md. If no new character physically entered, omit this field entirely.\n"
        "- char_pres_remove: surname stem only, e.g. 'horikita'. Only if they explicitly left.\n"
        "- char_mentioned_add: ONLY use when a character is discussed substantively in the "
        "narrative — a meaningful conversation about them, NOT a casual name-drop or brief "
        "reference. Must NOT be physically present. Format: 'surname (characters/surname.md)'. "
        "Omit when in doubt — vector search handles absent character context automatically.\n"
        "- records.cash_delta: signed integer; omit if no money moved.\n"
        "- records.ledger_entry: do NOT include a date prefix — writer adds timestamp automatically.\n"
        "- records can include off-screen characters if assets are revealed.\n"
        "- CONTRADICTIONS: each present character's KNOWN FACTS are listed below (what they've "
        "personally witnessed or been told). If anything in the narrative — the player's claim or "
        "another character's statement — contradicts a fact one of these present characters already "
        "knows, that witnessing character should react via the fields you already have: shift their "
        "trust_delta toward whoever contradicted them (suspicion, even with no new spoken line), "
        "and/or set new_standalone_event to a short private reaction (e.g. 'noted an inconsistency "
        "in Ayanokoji's account regarding X'). Do not invent a contradiction that isn't there — "
        "only react if a present character's own known fact is directly contradicted.\n"
        "- If nothing changed output {}"
    )

    memories_block = ""
    if character_memories:
        memories_block = "\n\n".join(
            f"### {stem} KNOWN FACTS\n" + "\n".join(f"- {fact}" for fact in facts)
            for stem, facts in character_memories.items()
            if facts
        )

    user_content = (
        (f"Player input:\n{user_input}\n\n" if user_input else "")
        + f"Narrative:\n{narrative}\n\n"
        f"Current SCENE.md:\n{scene}\n\n"
        f"Current Char_Pres.md:\n{char_pres}"
        + (f"\n\n{memories_block}" if memories_block else "")
    )

    response = client.chat.completions.create(
        model=model,
        max_tokens=900,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
    )
    usage = response.usage
    tokens = {"in": getattr(usage, "prompt_tokens", 0), "out": getattr(usage, "completion_tokens", 0)}
    parsed = json.loads(_clean_json(response.choices[0].message.content))
    # Delta must be an object. A list/scalar from a cheap model → empty delta (no-op).
    return (parsed if isinstance(parsed, dict) else {}), tokens
