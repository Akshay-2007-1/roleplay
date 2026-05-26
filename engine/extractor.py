"""Pass 1 (Navigator) and Pass 3 (Extractor) via any OpenAI-compatible endpoint."""
import json
from openai import OpenAI


def _clean_json(text: str) -> str:
    """Strip accidental markdown fences before json.loads."""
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
    user_message: str,
) -> list[str]:
    """Pass 1: Return list of extra file paths the narrator needs."""
    present_block = "\n\n".join(f"### {p} [IN SCENE]\n{h}" for p, h in present_headers.items())
    absent_block = "\n\n".join(f"### {p} [OFF-SCREEN]\n{h}" for p, h in absent_headers.items())
    headers_block = "\n\n".join(filter(None, [present_block, absent_block]))

    system = (
        "You are a file router for a roleplay engine. "
        "Given current scene state, present characters, arc index, all known character headers, "
        "and the user message, output ONLY a valid JSON array of file paths to load.\n\n"
        "Rules:\n"
        "- Output ONLY a raw JSON array. No markdown fences, no explanation.\n"
        "- Always include arc files relevant to the active beat.\n"
        "- Include [IN SCENE] character files — they are always needed by the narrator.\n"
        "- Include [OFF-SCREEN] character files if the user message or scene references that "
        "character by name, or if context about them is needed to respond well.\n"
        "- Never include SOUL.md, SCENE.md, or Char_Pres.md.\n"
        "- Use exact paths as shown in the headers (e.g. characters/horikita.md).\n"
        "- If nothing extra is needed output []\n\n"
        'Example: ["arcs/arc_001.md", "characters/horikita.md", "characters/kushida.md"]'
    )

    user_content = (
        f"SCENE.md:\n{scene}\n\n"
        f"Char_Pres.md:\n{char_pres}\n\n"
        f"arc_index.md:\n{arc_index}\n\n"
        f"All Known Character Headers:\n{headers_block}\n\n"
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
        "Given a narrative response and current scene/character state, "
        "output ONLY a valid JSON object of what changed.\n\n"
        "Output schema (omit any field that did not change):\n"
        "{\n"
        '  "scene": {\n'
        '    "location": "new location string",\n'
        '    "time": "new time string",\n'
        '    "active_flags": ["flag_a", "flag_b"]\n'
        "  },\n"
        '  "characters": {\n'
        '    "character_filename_no_ext": {\n'
        '      "trust_delta": 0,\n'
        '      "new_standalone_event": "brief event under 15 words"\n'
        "    }\n"
        "  },\n"
        '  "imp_dates_entry": "timeline entry string",\n'
        '  "char_pres_add": ["name (characters/name.md)"],\n'
        '  "char_pres_remove": ["character_filename_no_ext"]\n'
        "}\n\n"
        "Rules:\n"
        "- Output ONLY raw JSON. No markdown fences, no explanation.\n"
        "- trust_delta: positive = trust gained, negative = lost, 0 = unchanged.\n"
        "- active_flags replaces the entire flags array when provided.\n"
        "- char_pres_add: list characters who NEWLY ENTERED the scene in this narrative. "
        "Format each as 'firstname_lastname (characters/firstname_lastname.md)' using snake_case. "
        "Only add characters not already in Char_Pres.md.\n"
        "- char_pres_remove: list filename stems of characters who LEFT or are no longer present.\n"
        "- If nothing changed output {}"
    )

    user_content = (
        f"Narrative Response:\n{narrative}\n\n"
        f"Current SCENE.md:\n{scene}\n\n"
        f"Current Char_Pres.md:\n{char_pres}"
    )

    response = client.chat.completions.create(
        model=model,
        max_tokens=512,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
    )
    return json.loads(_clean_json(response.choices[0].message.content))
