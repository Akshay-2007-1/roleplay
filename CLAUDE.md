# MASM — Markdown-Based Agentic State Machine

## What This Is
A low-cost AI roleplay engine where **token cost per turn is O(constant)**, not O(history).
All world state lives in `.md` files. The LLM never sees full conversation history.

## Quick Start
```bash
cp .env.example .env          # fill in your API keys (see provider table below)
pip install openai python-dotenv
python engine/main.py
```

## Free API Providers (OpenAI-compatible)

| Provider | Sign-up | Best for | Model suggestions |
|----------|---------|----------|-------------------|
| **Groq** ⭐ | console.groq.com | Narrator + Extractor | `llama-3.3-70b-versatile` / `llama-3.1-8b-instant` |
| **Google Gemini** | aistudio.google.com | Narrator | `gemini-2.0-flash` |
| **Cerebras** | cloud.cerebras.ai | Narrator | `llama-3.3-70b` |
| **Together AI** | together.ai | Narrator | `meta-llama/Llama-3.3-70B-Instruct-Turbo` |

All providers speak the OpenAI REST format. Swap `NARRATOR_BASE_URL` + `NARRATOR_MODEL` in `.env` to change narrator. Same for `EXTRACTOR_*` vars.

## Engine Loop (3 passes per turn)

| Pass | Role | Input | Output |
|------|------|-------|--------|
| 1 — Navigate | Extractor model (cheap) | SCENE + Char_Pres headers + arc_index + user msg | JSON array of file paths |
| 2 — Narrate | Narrator model (quality) | SOUL + SCENE + full chars + extras + last 2 turns | Narrative string |
| 3 — Extract | Extractor model (cheap) | Narrative + SCENE + Char_Pres | JSON state delta |

writer.py applies the delta to disk. LLMs never write files.

## Key Design Rules
- Only the **last 2 dialogue exchanges** (4 messages) are passed to the narrator — no history bloat.
- **Records (`/records/`)** are app-layer only — never passed to any LLM.
- Pass 1 and Pass 3 must return **raw JSON only** (no markdown fences). `_clean_json()` strips accidental fences defensively.
- `trust_delta` is always a **mathematical increment** applied to the existing value, never a replacement.
- New events are **appended** to the character Event Log, never overwritten.
- LLMs never write files — only `writer.py` does.

## World Files
| File | Purpose |
|------|---------|
| `SOUL.md` | Narrator personality + rules |
| `SCENE.md` | Current location, time, active flags |
| `Char_Pres.md` | Which characters are present |
| `Imp_dates.md` | Timeline of key events |
| `arcs/arc_index.md` | Arc roster |
| `arcs/arc_NNN.md` | Individual arc beats and flags |
| `characters/*.md` | Character identity + trust + event log |
| `records/bank/*.md` | App-layer observations (never LLM input) |

## In-Game Commands
```
/scene   — print current SCENE.md
/chars   — print present character sheets
/quit    — exit
```
