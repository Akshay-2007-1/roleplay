"""Pass 1 (Navigator) and Pass 3 (Extractor) via any OpenAI-compatible endpoint."""
import json
from openai import OpenAI


def _clean_json(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines)
    return text.strip()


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
) -> list[str]:
    """Pass 1: Return list of extra file paths the narrator needs."""
    present_block = "\n\n".join(f"### {p} [IN SCENE]\n{h}" for p, h in present_headers.items())
    absent_block = "\n\n".join(f"### {p} [OFF-SCREEN]\n{h}" for p, h in absent_headers.items())
    record_block = "\n\n".join(f"### {p} [RECORD]\n{h}" for p, h in record_headers.items())
    headers_block = "\n\n".join(filter(None, [present_block, absent_block, record_block]))

    system = (
        "You are a file router for a roleplay engine. "
        "Output ONLY a valid JSON array of file paths to load for this turn.\n\n"
        "Rules:\n"
        "- Output ONLY a raw JSON array. No markdown, no explanation.\n"
        "- Always include arc files relevant to the active beat.\n"
        "- Include [IN SCENE] character files — always needed.\n"
        "- Include [OFF-SCREEN] character files if referenced by name in the message.\n"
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
    return json.loads(_clean_json(response.choices[0].message.content))


def extract(
    client: OpenAI,
    model: str,
    narrative: str,
    scene: str,
    char_pres: str,
) -> dict:
    """Pass 3: Extract state delta from narrative response."""
    system = (
        "You are a state extractor for a roleplay engine. "
        "Output ONLY a valid JSON object of what changed.\n\n"
        "Output schema (omit unchanged fields entirely):\n"
        "{\n"
        '  "scene": {"location": "...", "time": "...", "active_flags": []},\n'
        '  "characters": {\n'
        '    "char_key": {"trust_delta": 0, "new_standalone_event": "under 15 words"}\n'
        "  },\n"
        '  "imp_dates_entry": "timeline string",\n'
        '  "char_pres_add": ["name (characters/name.md)"],\n'
        '  "char_pres_remove": ["char_key"],\n'
        '  "records": {\n'
        '    "char_key": {\n'
        '      "cash_delta": 0,\n'
        '      "ledger_entry": "[date] +/-N ¥ — description",\n'
        '      "inventory_add": "item (xN)",\n'
        '      "inventory_remove": "item name"\n'
        "    }\n"
        "  }\n"
        "}\n\n"
        "Rules:\n"
        "- Output ONLY raw JSON. No markdown fences, no explanation.\n"
        "- trust_delta: positive = gained, negative = lost, 0 = unchanged.\n"
        "- active_flags replaces the entire array when provided.\n"
        "- char_pres_add: ONLY use this when a BRAND NEW character (not in Char_Pres.md) "
        "physically enters the scene in the narrative. Use their real surname as the key: "
        "'surname (characters/surname.md)' e.g. 'kushida (characters/kushida.md)'. "
        "NEVER combine two existing character names. NEVER add a character already listed "
        "in Char_Pres.md. If no new character entered, omit this field entirely.\n"
        "- char_pres_remove: surname stem only, e.g. 'horikita'. Only if they left the scene.\n"
        "- records.cash_delta: signed integer; omit if no money moved.\n"
        "- records can include off-screen characters if assets are revealed.\n"
        "- If nothing changed output {}"
    )

    user_content = (
        f"Narrative:\n{narrative}\n\n"
        f"Current SCENE.md:\n{scene}\n\n"
        f"Current Char_Pres.md:\n{char_pres}"
    )

    response = client.chat.completions.create(
        model=model,
        max_tokens=600,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
    )
    return json.loads(_clean_json(response.choices[0].message.content))
