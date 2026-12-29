# MASM — Markdown-Based Agentic State Machine

## What This Is
A low-cost AI roleplay engine where **token cost per turn is O(constant)**, not O(history).
All world state lives in `.md` files. The LLM never sees full conversation history.

## Reusable Memory Core

The standalone [`masm_memory`](masm_memory/README.md) package implements durable, individually scoped observations, dialogue, knowledge slots, reflections, ranked memory retrieval, owner-bound private decision streams, delivery-gated global knowledge, hierarchical group events and scoped human-readable Markdown projections for any agent project. It can be installed independently (`python -m pip install ./masm_memory`) or imported from a pinned checkout. The existing Markdown-backed roleplay engine retains its current storage path; future projects can use this core directly.

## Quick Start
```bash
cp .env.example .env          # fill in your API keys (see provider table below)
pip install openai python-dotenv fastapi uvicorn
pip install chromadb sentence-transformers  # optional: semantic absent-char retrieval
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

All providers speak the OpenAI REST format. Swap `NARRATOR_BASE_URL` + `NARRATOR_MODEL` in `.env` to change narrator. Same for `EXTRACTOR_*` vars. If `EXTRACTOR_API_KEY` / `EXTRACTOR_BASE_URL` are unset, they fall back to the `NARRATOR_*` values — so a single-key `.env` works out of the box.

## Engine Loop (3 passes per turn)

| Pass | Role | Input | Output |
|------|------|-------|--------|
| 1 — Navigate | Extractor model (cheap) | SCENE + Char_Pres + arc_index + **all** present/absent char headers + record headers + `CHAR_KEY_TABLE` + user msg | JSON array of file paths |
| 2 — Narrate | Narrator model (quality) | SOUL + SCENE + full present chars + navigator-selected extras + **selective** Character Registry (absent headers for mentioned chars only) + last 2 turns | Narrative string |
| 3 — Extract | Extractor model (cheap) | Narrative + SCENE + Char_Pres + `CHAR_KEY_TABLE` | JSON state delta |

`engine/core.py:Engine.run_turn()` owns the 3-pass loop; `writer.py` applies the delta to disk. LLMs never write files directly. `run_turn()` returns a 4-tuple `(segments, delta, file_changes, tokens)` and runs under `self._turn_lock` so a double-send can't race on `full_log`/file writes.

**Note:** When a brand-new character enters the scene for the first time, a **4th LLM call** fires after Pass 3 — `_enrich_new_character()` calls the extractor model to generate a canonical COTE biography and writes it into the new character file. Turns with a first-time character arrival therefore cost 4 API calls, not 3.

## In-Game Datetime

- `SCENE.md` frontmatter carries `game_datetime: YYYY-MM-DD HH:MM` (COTE canon: Day 1 = 7 April 2024).
- Pass 3 extractor outputs `scene.time_advance: {days, hours, minutes}` — how much in-story time the turn consumed. Default 15 minutes; sleep/overnight = 7-8 h; explicit time-skips ("2 days later") must match exactly.
- `writer.py` applies the advance to `game_datetime` via `advance_game_datetime()`.
- All Event Log entries and Ledger entries are automatically timestamped `[DD Mon YYYY HH:MM]` at write time (using the pre-advance datetime — when the event happened).
- Event Log entries also carry an importance tag `[imp:N]` (1=trivial … 5=critical) set by the extractor.
- The frontend status bar displays game_datetime formatted as "Day N · HH:MM". The time-advance delta appears as a teal pill in the turn's DeltaNotice.
- `full_reset()` resets `game_datetime` to `2024-04-09 14:00` (Day 3 afternoon).

## Three-Tier Character Memory

Character files use a **three-tier hierarchy** to keep prompts O(constant) regardless of play length:

| Tier | Section | Content | Kept in |
|------|---------|---------|---------|
| Long-term | `# Background` | Canonical bio (never changes) | Always |
| Mid-term | `# Memory` | Compressed summaries of old events (timestamped) | Always (via read_header_only) |
| Short-term | `# Event Log` | Last 5 verbatim timestamped events | Full char file only |

**Compression trigger** (`_maybe_compress_event_log`): when Event Log exceeds 12 bullets, the oldest `N-5` entries are compressed via one cheap extractor call into a single summary bullet, which is appended to `# Memory`. The Event Log is trimmed to the last 5 events. Cost: 1 extra LLM call per compression (rare, amortized over many turns).

`full_reset()` strips both `# Memory` and `# Event Log` sections.

## Semantic Absent-Character Retrieval (Vector DB)

- **Optional** — requires `pip install chromadb sentence-transformers`.
- At startup, `Engine._build_vector_index()` upserts all character `read_header_only` texts into a ChromaDB PersistentClient (`.chroma_db/`, `BAAI/bge-small-en-v1.5` embeddings).
- In `run_turn()`, `vectorstore.find_relevant_absent()` returns the top-6 most semantically relevant absent character headers for the current user message. These are passed to the narrator instead of all absent headers.
- The navigator (Pass 1) still receives **all** absent headers for routing decisions.
- If chromadb/sentence-transformers are not installed, the system falls back to the existing name-stem matching strategy — no degradation in correctness.
- Vector index is updated whenever a character file changes (after apply_delta) and after full_reset.

## Key Design Rules

- Only the **last 2 dialogue exchanges** (4 messages) are passed to the narrator — no history bloat. The persistent dialogue log retains the last 20 messages (`LOG_KEEP = 20`) for the `/history` endpoint, but only `[-4:]` of those go to the narrator.
- **Character Registry** — the narrator receives `absent_headers` (frontmatter + `# Background`, no Event Log) **only for characters whose name or stem appears in the current user message or the last 2 turns**. Completely unmentioned off-screen characters are excluded to avoid a flat ~5k token tax. Pass 1 (navigator) is different — it always receives full absent headers for all characters.
- **`CHAR_KEY_TABLE`** — built from `KNOWN_CHARS` at startup; injected into navigator and extractor prompts so models always use the correct canonical surname key (e.g. `"kei"` → `karuizawa`, `"arisu"` → `sakayanagi`).
- **`KNOWN_CHARS`** (`engine/core.py`) — 12 pre-seeded canonical COTE characters with hardcoded accurate bios. `_seed_known_characters()` runs at every engine startup but **only writes to disk when something is actually missing or wrong** (name mismatch or no bio section) — manual edits and `uvicorn --reload` restarts do not clobber files.
- **Character file section names** — `KNOWN_CHARS`-seeded files and `_enrich_new_character()` both write `# Background`. Stubs created by `ensure_character_exists()` (for unknown characters) write `# Biography\nNo information recorded yet.` instead. `read_header_only()` cuts at `# Event Log` regardless, so both section names work for context assembly. The `# Memory` section (created by `_maybe_compress_event_log`) sits between Background/Biography and Event Log — it is included in `read_header_only()` output.
- **`_enrich_new_character()`** — called after Pass 3 only for characters that are genuinely new to the scene this turn (`p not in pre_delta_paths`). Makes one additional extractor LLM call, generates a COTE bio, writes `# Background` into the file.
- **`_strip_bio_sections()`** — strips both `# Background` and `# Biography` sections from a body string. Used by seeding to avoid creating duplicate bio sections when rewriting a file.
- **Records (`/records/bank/`)** — Pass 1 receives frontmatter-only headers for present characters' record files. The navigator routes money/item turns to full record files for the narrator's context. Pass 3 writes `records` delta back via `writer.py`.
- **Atomic writes** — `writer.py`'s `_write()` uses a temp-file-then-rename strategy (`path.with_suffix(".tmp")` → `tmp.replace(path)`). A mid-write server kill cannot corrupt state files.
- Pass 1 and Pass 3 must return **raw JSON only** (no markdown fences). `_clean_json()` defensively extracts the first complete `{}`/`[]` block from any LLM output, handling fences, prefix text, and trailing content.
- `trust_delta` is a **mathematical increment** applied to the existing value, never a replacement. It is also **capped at ±8 per turn** (`writer.py`) and **only applied for characters physically present in the scene** — absent characters cannot gain or lose trust from a conversation they cannot witness. The lifetime range is clamped 0–100.
- `cash_delta` in the records delta is a signed integer applied to the existing `cash` value, never a replacement.
- New events are **appended** to the character Event Log, never overwritten. `_append_to_section()` inserts the bullet directly under the target `# Section` header, before the next top-level section — not at end-of-file.
- New ledger entries are **appended** to the `# Ledger` section of record files, never overwritten.
- LLMs never write files — only `writer.py` does.
- All spoken dialogue in narratives must be wrapped in standard double-quote characters `" "` so the frontend can identify and italicise it. Narration lines must NOT be quoted.
- Multi-character turns use `[SPEAKER: Full Name]` header blocks; single-character turns write normally with no tags.
- `writer.py` validates `char_pres_add` entries: (1) resolves first-name/abbreviation aliases to canonical surname keys via the `_ALIASES` dict (14 entries: `"suzune"→"horikita"`, `"kikyo"→"kushida"`, `"ken"→"sudou"`, `"haruki"→"yamauchi"`, `"yosuke"→"hirata"`, `"kei"→"karuizawa"`, `"rokusuke"→"koenji"`, `"kakeru"→"ryuen"`, `"honami"→"ichinose"`, `"arisu"→"sakayanagi"`, `"sae"→"chabashira"`, `"kanji"→"ike"`, `"saka"→"sakayanagi"`, `"hori"→"horikita"`); (2) rejects player keys `"ayanokoji"`, `"kiyotaka"`, `"ayanokoji_kiyotaka"`; (3) rejects keys longer than 25 chars or containing non-alpha characters; (4) rejects keys that are two known character stems joined by underscore (hallucination guard).
- `parse_frontmatter` / `dump_frontmatter` are shared utilities in `loader.py` — import from there, never duplicate. `dump_frontmatter` quotes string values containing colons so they survive round-trips through `parse_frontmatter`.
- `parse_segments()` lives in `engine/core.py` (not extractor or narrator).

## Multi-Character Segments
`run_turn()` returns `(segments, delta, file_changes, tokens)` where `segments` is a list of `{speaker, text}` dicts split on `[SPEAKER: Name]` blocks. Single-character turns produce one segment with no tags. The frontend and CLI both iterate segments.

## Cost Meter
- `run_turn()` tracks tokens **per role**: narrator (Pass 2) vs extractor (Pass 1 + Pass 3 + bio-enrichment + memory-compression, folded in via `_track_extra`).
- `tokens` dict shape: `{in, out, narrator:{in,out}, extractor:{in,out}, cost_usd, session:{in,out,cost_usd,turns}}`.
- `_cost_usd()` uses per-MTok prices from `NARRATOR_PRICE_IN/OUT` + `EXTRACTOR_PRICE_IN/OUT` (defaults ≈ Sonnet/Haiku). Estimate only — provider invoice is authoritative.
- Cumulative `session_tokens` / `session_cost` / `session_turns` live on the Engine; exposed via `GET /cost` and the `session` key of `GET /state`; zeroed by `reset_session_meter()` (called from both reset endpoints). The frontend shows a live session cost meter + per-turn token/$ pill.

## Prompt Caching (cost)
- The narrator system prompt is split into a **stable prefix** (SOUL + immutable character canon) followed by **volatile context** (scene, live char state, recent turns, player input) which now lives in the user turn — so the prefix is byte-identical every turn and gets served from cache on supporting backends (aicredits/Anthropic automatic prefix caching at ~0.1×).
- `CACHE_CANON_IN_SYSTEM=true` (default) folds all `KNOWN_CHARS` canon bios into that prefix, pushing it past the 1024-token cache threshold AND grounding the narrator against hallucination. Set `false` on a no-cache backend (e.g. free Groq) to save the flat per-turn tokens.
- `ENABLE_PROMPT_CACHE=true` (default false) adds explicit `cache_control: {type: ephemeral}` breakpoints for native Anthropic-style APIs. Plain OpenAI-compatible endpoints get automatic caching from the stable prefix regardless.

## Robustness Guards (don't-fail / don't-waste invariants)
- **Network**: all OpenAI clients built via `_mk_openai()` with `REQUEST_TIMEOUT` (default 90 s) + `REQUEST_MAX_RETRIES`. `_is_retriable()` fails a hung/rate-limited/overloaded call over to the next provider in the chain instead of stalling the turn.
- **Navigator path guard**: `_safe_extra_paths()` only admits existing `.md` files under `characters/`/`records/`/`arcs/`, strips `..`/absolute paths, dedupes, and caps at `MAX_EXTRA_FILES` (default 8) — a misbehaving cheap model cannot bloat the paid narrator prompt or read stray files (`.env`, `SOUL.md`).
- **writer None-safety**: cheap extractors emit explicit JSON `null` for "unchanged" optional fields. `writer._s()` / `_int()` coerce any None/float/`"+5"`-string safely so `apply_delta` never crashes mid-write and half-applies a delta. `_clean_scene_field()` rejects over-long/meta-commentary location strings (max 100 chars) so junk never lands in `SCENE.md`.

## Pass 3 Delta Schema
```json
{
  "scene": {
    "location": "...",
    "time": "human-readable e.g. Late afternoon, Day 3",
    "time_advance": {"days": 0, "hours": 0, "minutes": 15},
    "active_flags": []
  },
  "characters": {
    "char_key": {
      "trust_delta": 0,
      "new_standalone_event": "under 15 words",
      "event_importance": 3
    }
  },
  "imp_dates_entry": "timeline string",
  "char_pres_add": ["name (characters/name.md)"],
  "char_pres_remove": ["char_key"],
  "char_mentioned_add": ["surname (characters/surname.md)"],
  "records": {
    "char_key": {
      "cash_delta": 0,
      "ledger_entry": "+/-N ¥ — description (no date prefix, writer adds timestamp)",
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
| `Char_Pres.md` | Which characters are physically present (`## Present`) or substantively discussed this turn (`## Mentioned`). **Mentioned resets every turn** — no accumulation. Never includes ayanokoji. |
| `Imp_dates.md` | Timeline of key events |
| `arcs/arc_index.md` | Arc roster |
| `arcs/arc_NNN.md` | Individual arc beats and flags |
| `characters/*.md` | Character identity + trust + `# Background` or `# Biography` + `# Event Log` |
| `records/bank/*.md` | Precision ledgers: cash, Ledger, Inventory, Emails |
| `engine/vectorstore.py` | Optional ChromaDB layer — `index_character`, `find_relevant_absent`; no-ops if chromadb not installed |
| `engine/core.py` | `Engine` class — 3-pass turn logic, `KNOWN_CHARS`, `CHAR_KEY_TABLE`, `parse_segments`, character seeding, `_enrich_new_character`, `_maybe_compress_event_log`, `_build_vector_index`, `full_reset` |
| `engine/api.py` | FastAPI server — see API Endpoints below |
| `engine/narrator.py` | Pass 2 — builds narrator system prompt including selective Character Registry |
| `engine/extractor.py` | Pass 1 (navigate) + Pass 3 (extract) — both receive `CHAR_KEY_TABLE`; `_clean_json` handles all LLM output patterns |
| `engine/loader.py` | File I/O, shared frontmatter helpers, character + record stubs |
| `engine/writer.py` | Applies state deltas to disk; atomic writes; alias resolution + validation for `char_pres_add`; trust delta capped ±8 |
| `engine/main.py` | CLI fallback — iterates segments, prints per-speaker |
| `static/` | React CDN frontend served by FastAPI |

## In-Game Commands (CLI)
```
/scene   — print current SCENE.md
/chars   — print present character sheets
/quit    — exit
```

## API Endpoints (web server)
```
POST /chat               — run one turn {message: str} → {segments: [{speaker, text}], delta, file_changes, tokens}
                           tokens carries the per-role breakdown + cost_usd + session meter (see Cost Meter)
                           Note: turns with a first-time character may fire 4 LLM calls (Pass 1+2+3 + bio enrichment)
GET  /state              — current scene + character stats (trust + cash merged per key) + session meter;
                           always includes ayanokoji cash even though he is never in Char_Pres.md
GET  /cost               — cumulative session token + estimated-cost meter {in, out, cost_usd, turns}
GET  /session-info       — {is_new, exchange_count}
POST /session/reset      — deletes dialogue_log.jsonl AND wipes engine.full_log + engine.recent_turns in memory
POST /session/full-reset — resets mutable state to day-1 (trust, event logs, cash, scene, Char_Pres, dialogue log);
                           preserves # Background bios for KNOWN_CHARS; deletes records for unknown characters entirely;
                           re-runs _seed_known_characters() to restore any corrupt bios
GET  /history            — full retained log (up to 20 messages) as [{type, text}] or [{type, segments}] for replay
GET  /start-text         — START.md content
```
