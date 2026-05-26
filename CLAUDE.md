# MASM — Markdown-Based Agentic State Machine

## What This Is
A low-cost AI roleplay engine where **token cost per turn is O(constant)**, not O(history).
All world state lives in `.md` files. The LLM never sees full conversation history.

## Quick Start
```bash
cp .env.example .env          # fill in your API keys (see provider table below)
pip install openai python-dotenv fastapi uvicorn
uvicorn engine.api:app --reload   # preferred: web UI at http://localhost:8000
# or: python engine/main.py       # CLI fallback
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
| 1 — Navigate | Extractor model (cheap) | SCENE + Char_Pres headers + arc_index + present/absent char headers + record headers + user msg | JSON array of file paths |
| 2 — Narrate | Narrator model (quality) | SOUL + SCENE + full chars + extras + last 2 turns | Narrative string |
| 3 — Extract | Extractor model (cheap) | Narrative + SCENE + Char_Pres | JSON state delta |

`engine/core.py:Engine.run_turn()` owns the 3-pass loop; `writer.py` applies the delta to disk. LLMs never write files directly.

## Key Design Rules
- Only the **last 2 dialogue exchanges** (4 messages) are passed to the narrator — no history bloat.
- **Records (`/records/bank/`)** — Pass 1 receives frontmatter-only headers for present characters' record files. The navigator routes money/item turns to full record files for the narrator's context. Pass 3 writes `records` delta back via `writer.py`.
- Pass 1 and Pass 3 must return **raw JSON only** (no markdown fences). `_clean_json()` strips accidental fences defensively.
- `trust_delta` is always a **mathematical increment** applied to the existing value, never a replacement.
- `cash_delta` in the records delta is a signed integer applied to the existing `cash` value, never a replacement.
- New events are **appended** to the character Event Log, never overwritten.
- New ledger entries are **appended** to the `# Ledger` section of record files, never overwritten.
- LLMs never write files — only `writer.py` does.
- All spoken dialogue in narratives must be wrapped in standard double-quote characters `" "` so the frontend can identify and italicise it. Narration lines must NOT be quoted.
- Multi-character turns use `[SPEAKER: Full Name]` header blocks; single-character turns write normally with no tags.
- `writer.py` validates `char_pres_add` entries — rejects keys that are two known character stems joined by underscore (LLM hallucination guard).
- `parse_frontmatter` / `dump_frontmatter` are shared utilities in `loader.py` — import from there, never duplicate.

## Multi-Character Segments
`run_turn()` returns `(segments, delta)` where `segments` is a list of `{speaker, text}` dicts split on `[SPEAKER: Name]` blocks. Single-character turns produce one segment with no tags. The frontend and CLI both iterate segments.

## Pass 3 Delta Schema
```json
{
  "scene": {"location": "...", "time": "...", "active_flags": []},
  "characters": {
    "char_key": {"trust_delta": 0, "new_standalone_event": "under 15 words"}
  },
  "imp_dates_entry": "timeline string",
  "char_pres_add": ["name (characters/name.md)"],
  "char_pres_remove": ["char_key"],
  "records": {
    "char_key": {
      "cash_delta": 0,
      "ledger_entry": "[date] +/-N ¥ — description",
      "inventory_add": "item (xN)",
      "inventory_remove": "item name"
    }
  }
}
```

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
| `records/bank/*.md` | Precision ledgers: cash, Ledger, Inventory, Emails |
| `engine/core.py` | `Engine` class — shared 3-pass turn logic for CLI + API |
| `engine/api.py` | FastAPI server — `/chat`, `/state`, `/session-info`, `/session/reset` |
| `engine/loader.py` | File I/O, shared frontmatter helpers, character + record stubs |
| `engine/writer.py` | Applies state deltas to disk |
| `static/` | Frontend assets served by FastAPI |

## In-Game Commands (CLI)
```
/scene   — print current SCENE.md
/chars   — print present character sheets
/quit    — exit
```

## API Endpoints (web server)
```
POST /chat            — run one turn {message: str} → {narrative, delta, speaker}
GET  /state           — current scene + character + record frontmatter
GET  /session-info    — {is_new, exchange_count}
POST /session/reset      — clear dialogue_log.jsonl
POST /session/full-reset — restore day-1 state (scene, chars, records)
GET  /history            — full log as [{type, segments}] for replay
GET  /start-text         — START.md content
```
