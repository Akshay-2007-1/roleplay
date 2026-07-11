# MASM — Markdown-Based Agentic State Machine

## What This Is
A low-cost AI roleplay engine where **token cost per turn is O(constant)**, not O(history).
All world state lives in `.md` files. The LLM never sees full conversation history.

## Quick Start
```bash
cp .env.example .env          # fill in your API keys (see provider table below)
pip install openai python-dotenv fastapi uvicorn
pip install chromadb sentence-transformers  # optional: semantic absent-char retrieval
uvicorn engine.api:app --reload   # preferred: web UI at http://localhost:8000
# or: python engine/main.py       # CLI fallback
```
The frontend (React + Vite) builds directly into `static/`, which is already committed —
`uvicorn` serves it as-is with no build step required. To modify the frontend:
```bash
cd frontend && npm install
npm run dev      # dev server with API proxy to a locally-running uvicorn on :8000
npm run build     # rebuilds static/ (must re-run before the change is visible to uvicorn)
```

## Multi-Project Architecture
The engine is project-scoped: every world file (characters/, records/, arcs/, SCENE.md,
Char_Pres.md, Imp_dates.md, SOUL.md, seed_characters.json, plus runtime files like
dialogue_log.jsonl/world_facts.json/cost_meter.json/.chroma_db) lives under
`projects/<name>/`, never at repo root. `.env` and the `projects/` directory itself are
the only things at the true repo root (`engine/paths.py`'s `REPO_ROOT`). One project is
active at a time — switching is a reload (`Engine(project=name)` reconstructs the whole
engine, including the vector store singleton), not concurrent multi-tenancy. Two projects
ship today: `cote` (Classroom of the Elite, the original world) and `one_piece` (10 core
Straw Hats + Boa Hancock). Adding a third project means creating
`projects/<name>/{SOUL.md,SCENE.md,Char_Pres.md,Imp_dates.md,arcs/arc_index.md,
seed_characters.json,characters/USER.md}` by hand — there is no in-app "create project" flow,
only switch/start-session.

## Free API Providers (OpenAI-compatible)

| Provider | Sign-up | Best for | Model suggestions |
|----------|---------|----------|-------------------|
| **Groq** ⭐ | console.groq.com | Narrator + Extractor | `llama-3.3-70b-versatile` / `llama-3.1-8b-instant` |
| **Google Gemini** | aistudio.google.com | Narrator | `gemini-2.0-flash` |
| **Cerebras** | cloud.cerebras.ai | Narrator | `llama-3.3-70b` |
| **Together AI** | together.ai | Narrator | `meta-llama/Llama-3.3-70B-Instruct-Turbo` |

All providers speak the OpenAI REST format. Swap `NARRATOR_BASE_URL` + `NARRATOR_MODEL` in `.env` to change narrator. Same for `EXTRACTOR_*` vars. If `EXTRACTOR_API_KEY` / `EXTRACTOR_BASE_URL` are unset, they fall back to the `NARRATOR_*` values — so a single-key `.env` works out of the box.

## Engine Loop (5 passes per turn)

| Pass | Role | Input | Output |
|------|------|-------|--------|
| 1 — Navigate | Extractor model (cheap) | SCENE + Char_Pres + arc_index + **all** present/absent char headers + record headers + `CHAR_KEY_TABLE` + user msg | JSON array of file paths |
| 1.5 — Pre-narration | Narrator model (needs real judgment, not routing) | user msg + per-present-character embedding-coarse-filtered Event Log candidates (`retrieval.score_and_select`, top 30) + World Canon Facts (context only) | JSON array of memory `id`s to keep |
| 2 — Narrate | Narrator model (quality) | SOUL + CANON (incl. per-character Voice notes) + World Canon Facts + SCENE + pre-narration-selected present chars + navigator-selected extras + **selective** Character Registry (absent headers for mentioned chars only) + last 2 turns | Narrative string (Structured Outputs — schema-guaranteed `[SPEAKER:]` segmentation, not just prompted) |
| 2.5 — Verify | Narrator model (same reasoning why as 1.5 — extractor-tier silently missed real disclosures in testing) | Narrative + present characters' PRIVATE facts | JSON array of violations; triggers ≤1 regeneration + a redaction fallback |
| 3 — Extract | Extractor model (cheap) | Narrative + SCENE + Char_Pres + `CHAR_KEY_TABLE` + each present character's own known facts (retrieval-trimmed) | JSON state delta |

`engine/core.py:Engine.run_turn()` owns the 5-pass loop; `writer.py` applies the delta to disk. LLMs never write files directly. `run_turn()` returns a 4-tuple `(segments, delta, file_changes, tokens)` and runs under `self._turn_lock` so a double-send can't race on `full_log`/file writes. Real measured cost: ~$0.0015-0.0023/turn on `gpt-4o-mini` across both narrator/extractor roles — the extra passes (1.5, 2.5) are cheap because their inputs are small (short candidate lines / a private-facts list) and outputs are tiny (an id list / a violations list), not because they're skipped.

**Note:** When a brand-new character enters the scene for the first time, an **extra LLM call** fires after Pass 3 — `_enrich_new_character()` calls the extractor model to generate a canonical biography and writes it into the new character file. This is largely moot in the current predefined-roster build (see Key Design Rules — dynamic onboarding is disabled; unresolved names are logged, not auto-created), but the code path still exists for whatever grandfathered/manually-added characters slip through.

**Truncation handling:** narrator responses cut off by `max_tokens` (`finish_reason == "length"`) get one bounded continuation call (`narrator.py:_continue_truncated`) asking the model to continue exactly where it left off, instead of silently returning a response truncated mid-sentence. Only applies to the legacy plain-text path — a truncated Structured Output (broken JSON) falls through to a fresh legacy call instead of being text-continued.

## In-Game Datetime

- `SCENE.md` frontmatter carries `game_datetime: YYYY-MM-DD HH:MM` (project-specific epoch — COTE: Day 1 = 7 April 2024; One Piece: an arbitrary start date, no "Day N" convention assumed).
- Pass 3 extractor outputs `scene.time_advance: {days, hours, minutes}` — how much in-story time the turn consumed. Default 15 minutes; sleep/overnight = 7-8 h; explicit time-skips ("2 days later") must match exactly. The extractor checks the **player's own raw message**, not just the generated narrative, for explicit skip phrases ("time passes", "a few hours later") — a skip the narrator's prose doesn't restate is still honored.
- `writer.py` applies the advance to `game_datetime` via `advance_game_datetime()`. **Guaranteed floor**: if the delta omits `time_advance` entirely (or it's all-zero), `writer.py` applies the `{days:0,hours:0,minutes:15}` default itself — time advances every turn, in code, not just when the extractor remembers to say so. `core.py` no longer gates `apply_delta` on a non-empty delta (`if delta:` was removed) specifically so this floor fires even on a turn where nothing else changed.
- All Event Log entries and Ledger entries are automatically timestamped `[DD Mon YYYY HH:MM]` at write time (using the pre-advance datetime — when the event happened).
- Event Log entries carry the full Memory Object tag set — see "Character Memory" below, not just an importance tag.
- The frontend status bar displays the actual date/time directly (`formatGameTime` in `frontend/src/lib/helpers.js`) rather than a computed "Day N" — the old frontend hardcoded a COTE-specific April-7-2024 epoch for that computation, which silently broke for any other project.
- `full_reset()` (COTE-specific legacy path) resets `game_datetime` to `2024-04-09 14:00` (Day 3 afternoon) via `start_session()`.

## Character Memory — Memory Objects, never summarized

Event Log entries are never compressed or summarized. This was a deliberate architecture
fix, not always true: an earlier `_maybe_compress_event_log` mechanism used to roll old
entries into a lossy `# Memory` summary once a character exceeded 12 Event Log bullets —
it has been **removed entirely**. The actual point of memory here (matching MemGPT/
Smallville's real design principle) is: never destroy raw memory; let retrieval scoring
decide what's relevant at generation time. A character's Event Log now simply grows
forever, uncompressed. There is no `# Memory` section anymore.

Each Event Log entry is a structured **Memory Object**, serialized as an inline-tagged
markdown bullet (append-only, still git-diffable — `writer._append_to_section`):
```
- [09 Apr 2024 19:15] <content> [imp:0.60] [vis:all] [turn:6] [id:71b5377f-...]
```
| Field | Meaning |
|---|---|
| `content` | The event text (unchanged from before) |
| `imp` | `importance`, float 0.0-1.0, LLM-scored at creation (Park et al. poignancy scale) — replaces the old 1-5 int scale |
| `vis` | `visibility` — `all` (everyone present witnessed it), `self` (private), or a comma-list of witnessing character keys. The core isolation-fix field: `writer.py` restricts any explicit list to characters actually present that turn, regardless of what the extractor claims. Legacy untagged entries parse as `vis:all` |
| `turn` | `source_turn` — provenance, `Engine.turn_counter` (monotonic, independent of `dialogue_log.jsonl`'s LOG_KEEP trimming) |
| `id` | uuid4, minted once, never reused |

`loader.read_event_log_for_viewer(path, viewer_key)` returns only the Memory Objects
`viewer_key` is entitled to see (vis `all`, named in a vis list, or the file's own owner).
`loader.read_event_log_partitioned(path)` splits a file's Event Log into (shared, private)
buckets for the narrator's SHARED/PRIVATE prompt partition (see Isolation Fix below).

**Relevance filtering, not compression, is what keeps prompts bounded**: `engine/retrieval.py`
scores Memory Objects by `w_recency*recency + w_importance*importance + w_relevance*relevance`
(recency = exponential decay vs. in-game time; relevance = cosine similarity via the same
embedding model `vectorstore.py` already loads). `core.py`'s `_gather_present_character_candidates`
uses this for a coarse, cheap embedding-only cut (`_COARSE_CANDIDATE_K`, currently 30) before
the pre-narration LLM pass makes the final precision cut (see Engine Loop table). This whole
pipeline is precision-only, not recall-restoring: if a memory scores outside the coarse cutoff,
neither the LLM pass nor anything downstream can rescue it — see `engine/prenarration.py`'s
docstring for the honest limitation and the `importance`-term partial mitigation.

`full_reset()`/`start_session()` still strip the whole `# Event Log` section for a fresh
session (this is a session reset, not memory management) — but nothing compresses it mid-session.

## World Canon Facts

A second, separate memory store for facts that are globally true and known by **everyone**,
regardless of who was present when they became true (e.g. "the semester has advanced to
Year 2") — as opposed to Event Log entries, which are always scoped to one character's own
witnessed history and gated by `visibility`. Reuses the Memory Object shape
(`id`/`content`/`timestamp`/`importance`/`source_turn`) minus `visibility`, since that field
doesn't apply when something is unconditionally known.

- Storage: `projects/<name>/world_facts.json`, a plain JSON list — `loader.read_world_facts()` /
  `loader.append_world_fact()`. Committed to git (real world state, like character Event Logs),
  not gitignored.
- Pass 3 schema field `world_facts_add: [{"content": "...", "importance": 0.7}]` — the extractor
  rule is explicit that this is ONLY for facts no one specifically witnesses (a semester
  advancing, a school-wide policy, a public announcement) and NOT a substitute for a
  character-specific `new_standalone_event`.
- **Lives in the narrator's STABLE (cached) prefix**, not the volatile per-turn context —
  this was a real bug caught before shipping: world facts change rarely (append-only, only
  on canon-level events) unlike scene/present-chars which change every turn, so putting them
  in the volatile section would mean paying for the full, ever-growing list as fresh uncached
  input tokens every single turn forever. `narrator.py`'s stable prefix (SOUL + CANON + World
  Canon Facts) is what prompt caching targets.
- Always included in full, never retrieval-trimmed or pre-narration-filtered — expected to
  stay small/foundational, not become a searchable archive.
- `start_session()` clears `world_facts.json` for a fresh session (same as Event Log/trust).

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
- **`CHAR_KEY_TABLE`** — built from `loader.build_identity_table()`'s `names` map at startup (every character file's `canonical_id` + `aliases` frontmatter, project-specific, not a hardcoded dict); injected into navigator and extractor prompts so models always use the correct canonical surname key (e.g. `"kei"` → `karuizawa`, `"arisu"` → `sakayanagi`).
- **`build_identity_table()`** (`engine/loader.py`) is the single source of truth for name/alias resolution, replacing three formerly-separate mechanisms (`_FIRST_TO_STEM`/`_STEM_TO_FIRST`, a hardcoded 14-entry `writer.py` alias dict, and the navigator's ad hoc key guessing). It reads every character file's `canonical_id` + `aliases` frontmatter and returns `{"names": {...}, "aliases": {...}}`; both `core.py` (arrival verification, `CHAR_KEY_TABLE`) and `writer.py` (`char_pres_add` resolution) call it fresh each turn rather than caching a stale table.
- **`Engine.known_chars`** (loaded via `core._load_known_chars()` from `projects/<name>/seed_characters.json`) — per-project predetermined roster + canonical bios (COTE: 12 characters; One Piece: 10 Straw Hats + Boa Hancock), no longer a hardcoded module-level dict. Each entry is `{name, bio, aliases, voice}` — `voice` (speech style + physical tells) is optional per character but every seeded character in both current projects has one; SOUL.md points at each present character's own Voice line in the CANON block instead of hardcoding one character's voice guide. `_seed_known_characters()` runs at every engine startup but **only writes to disk when something is actually missing or wrong** (name/identity mismatch or no bio section) — manual edits and `uvicorn --reload` restarts do not clobber files.
- **Predefined roster only** (hackathon-scope decision): dynamic character onboarding is disabled. `core._resolve_roster()` and `writer.py`'s `char_pres_add` validation both drop any name that doesn't resolve to an existing character file or a `known_chars` entry, logging it as an "unresolved mention" instead of auto-creating a stub. Grandfathered characters created before this schema existed (e.g. COTE's `tanaka`) still resolve fine via file-stem fallback in `build_identity_table()`.
- **Roster locking**: `Engine.roster_locked` (set by `start_session()`, default `True` for the character-picker flow, `False` for legacy `full_reset()`) — when locked, `core._run_turn` strips `char_pres_add`/`char_pres_remove` from the Pass-3 delta before `apply_delta` ever sees them, so no character can enter or exit for the rest of that session regardless of what the extractor infers. `char_mentioned_add` is still allowed (off-screen discussion, not physical presence).
- **Character file section names** — `known_chars`-seeded files and `_enrich_new_character()` both write `# Background`. Stubs created by `ensure_character_exists()` (for unresolved names, now rare given the predefined-roster restriction) write `# Biography\nNo information recorded yet.` instead. `read_header_only()` cuts at `# Event Log` regardless, so both section names work for context assembly.
- **`_enrich_new_character()`** — called after Pass 3 only for characters that are genuinely new to the scene this turn (`p not in pre_delta_paths`). Makes one additional extractor LLM call, generates a COTE bio, writes `# Background` into the file.
- **`_strip_bio_sections()`** — strips both `# Background` and `# Biography` sections from a body string. Used by seeding to avoid creating duplicate bio sections when rewriting a file.
- **Records (`/records/bank/`)** — Pass 1 receives frontmatter-only headers for present characters' record files. The navigator routes money/item turns to full record files for the narrator's context. Pass 3 writes `records` delta back via `writer.py`.
- **Atomic writes** — `writer.py`'s `_write()` uses a temp-file-then-rename strategy (`path.with_suffix(".tmp")` → `tmp.replace(path)`). A mid-write server kill cannot corrupt state files.
- Pass 1 and Pass 3 must return **raw JSON only** (no markdown fences). `_clean_json()` defensively extracts the first complete `{}`/`[]` block from any LLM output, handling fences, prefix text, and trailing content.
- **Trust is a per-pair dict**, not a scalar: `trust: {horikita: 63, karuizawa: 40, user: 71}`, keyed by the other party's canonical id (`"user"` for trust toward Ayanokoji). Pass 3's `trust_delta` is a small dict (`{"user": 3, "karuizawa": -2}`) so one event can shift trust toward multiple parties at once. Each per-pair delta is a **mathematical increment**, never a replacement, **capped at ±8 per turn per pair** (`writer.py`), and only lands if **both** the owning character and the target are physically present this turn (`"user"`/Ayanokoji counts as always present) — absent parties cannot gain or lose trust from a conversation they cannot witness. Each pair's lifetime value is clamped 0–100.
- `cash_delta` in the records delta is a signed integer applied to the existing `cash` value, never a replacement.
- New events are **appended** to the character Event Log, never overwritten. `_append_to_section()` inserts the bullet directly under the target `# Section` header, before the next top-level section — not at end-of-file.
- New ledger entries are **appended** to the `# Ledger` section of record files, never overwritten.
- LLMs never write files — only `writer.py` does.
- All spoken dialogue in narratives must be wrapped in standard double-quote characters `" "` so the frontend can identify and italicise it. Narration lines must NOT be quoted.
- Multi-character turns use `[SPEAKER: Full Name]` header blocks; single-character turns write normally with no tags. The narrator call uses **OpenAI Structured Outputs** to guarantee this segmentation is schema-enforced, not just prompted — a plain-prompted model frequently omitted `[SPEAKER:]` tags in multi-character turns, silently misattributing every line to one default speaker (a real bug this fixed, also required for the leak-isolation verifier to see per-speaker boundaries at all). Structured Outputs is only available on the primary path; a truncated/malformed structured response falls through to the legacy plain-text call rather than being patched.
- `writer.py` validates `char_pres_add` entries: (1) resolves first-name/nickname aliases to canonical stem keys via `build_identity_table()["aliases"]` (project-specific, sourced from each character file's frontmatter, not a hardcoded dict); (2) rejects player keys `"ayanokoji"`, `"kiyotaka"`, `"ayanokoji_kiyotaka"`; (3) rejects keys longer than 25 chars or containing non-alpha characters; (4) rejects keys that are two known character stems joined by underscore (hallucination guard); (5) if `Engine.roster_locked` is set for the session, `char_pres_add`/`char_pres_remove` are stripped from the delta entirely before reaching this validation — no one enters or exits regardless of what the extractor infers.
- `parse_frontmatter` / `dump_frontmatter` are shared utilities in `loader.py` — import from there, never duplicate. `dump_frontmatter` quotes string values containing colons so they survive round-trips through `parse_frontmatter`.
- `parse_segments()` lives in `engine/core.py` (not extractor or narrator).

## Multi-Character Segments
`run_turn()` returns `(segments, delta, file_changes, tokens)` where `segments` is a list of `{speaker, text}` dicts split on `[SPEAKER: Name]` blocks. Single-character turns produce one segment with no tags. The frontend and CLI both iterate segments.

## Cost Meter
- `run_turn()` tracks tokens **per role**: narrator (Pass 2) vs extractor (Pass 1 + Pass 1.5 pre-narration + Pass 3 + bio-enrichment, folded in via `_track_extra`).
- `tokens` dict shape: `{in, out, narrator:{in,out}, extractor:{in,out}, cost_usd, session:{in,out,cost_usd,turns,project}}`.
- `_cost_usd()` uses per-MTok prices from `NARRATOR_PRICE_IN/OUT` + `EXTRACTOR_PRICE_IN/OUT`. Estimate only — provider invoice is authoritative.
- **Cost meter is per-project and persisted to disk**, not just in-memory: `_load_cost_meter()`/`_save_cost_meter()` read/write `projects/<name>/cost_meter.json` (gitignored — real spend, not world state), so the session cost survives server restarts and each project tracks its own budget independently. Cumulative `session_tokens`/`session_cost`/`session_turns` live on the `Engine`; exposed via `GET /cost` and the `session` key of `GET /state`; zeroed by `reset_session_meter()` (called from both reset endpoints, which also calls `_save_cost_meter()`). The frontend shows a live session cost meter + per-turn token/$ pill, labeled with the active project.

## Prompt Caching (cost)
- The narrator system prompt is split into a **stable prefix** (SOUL + immutable character canon + World Canon Facts) followed by **volatile context** (scene, live char state, recent turns, player input) which now lives in the user turn — so the prefix is byte-identical every turn and gets served from cache on supporting backends (aicredits/Anthropic automatic prefix caching at ~0.1×).
- `CACHE_CANON_IN_SYSTEM=true` (default) folds all `Engine.known_chars` canon bios into that prefix, pushing it past the 1024-token cache threshold AND grounding the narrator against hallucination. Set `false` on a no-cache backend (e.g. free Groq) to save the flat per-turn tokens.
- **World Canon Facts live in this same stable prefix**, not the volatile per-turn context — see World Canon Facts above for the caching bug this specifically fixes (an ever-growing facts list would otherwise be a permanent uncached tax).
- Present characters' `# Background`/`# Biography` bio is stripped from their per-turn header when the character is covered by `Engine.known_chars` (their bio is already in the cached canon block) — this avoids paying for the same bio twice per turn, once cached and once not.
- `ENABLE_PROMPT_CACHE=true` (default false) adds explicit `cache_control: {type: ephemeral}` breakpoints for native Anthropic-style APIs. Plain OpenAI-compatible endpoints get automatic caching from the stable prefix regardless.

## Robustness Guards (don't-fail / don't-waste invariants)
- **Network**: all OpenAI clients built via `_mk_openai()` with `REQUEST_TIMEOUT` (default 90 s) + `REQUEST_MAX_RETRIES`. `_is_retriable()` fails a hung/rate-limited/overloaded call over to the next provider in the chain instead of stalling the turn.
- **Navigator path guard**: `_safe_extra_paths()` only admits existing `.md` files under `characters/`/`records/`/`arcs/`, strips `..`/absolute paths, dedupes, and caps at `MAX_EXTRA_FILES` (default 8) — a misbehaving cheap model cannot bloat the paid narrator prompt or read stray files (`.env`, `SOUL.md`).
- **writer None-safety**: cheap extractors emit explicit JSON `null` for "unchanged" optional fields. `writer._s()` / `_int()` coerce any None/float/`"+5"`-string safely so `apply_delta` never crashes mid-write and half-applies a delta. `_clean_scene_field()` rejects over-long/meta-commentary location strings (max 100 chars) so junk never lands in `SCENE.md`.
- **Pre-narration fallback**: if the Pass 1.5 `select_relevant_memories()` call fails or returns unparseable output, `core.py` falls back to the full coarse candidate set from `retrieval.py` rather than sending nothing to the narrator — a broken filtering pass degrades to "no filtering," never to "no memory."
- **Truncation continuation**: see Engine Loop table — a `finish_reason == "length"` narrator response gets one bounded continuation call instead of being returned mid-sentence; a truncated *structured* response falls through to a fresh legacy call instead.
- **Leak verifier bounded retry**: the Pass 2.5 verifier's regeneration path retries at most once on a detected violation, then falls back to mechanical redaction rather than looping — worst case is 2 narrator calls + 1–2 verifier calls per turn, not unbounded.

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
      "trust_delta": {"user": 3, "karuizawa": -2},
      "new_standalone_event": "under 15 words",
      "event_importance": 0.7,
      "event_visibility": "all"
    }
  },
  "imp_dates_entry": "timeline string",
  "char_pres_add": ["name (characters/name.md)"],
  "char_pres_remove": ["char_key"],
  "char_mentioned_add": ["surname (characters/surname.md)"],
  "world_facts_add": [{"content": "...", "importance": 0.7}],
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
`trust_delta` is a dict keyed by target canonical id (or `"user"`), not a single int. `event_importance` is a float 0–1 (Park et al. poignancy scale), not the old 1–5 int. `event_visibility` is `"all"` / `"self"` / a list of canonical ids — defaults to `"all"` if omitted. `world_facts_add` is for facts no one specifically witnesses (semester advancing, school-wide policy) — never a substitute for a character-specific event.

## World Files
| File | Purpose |
|------|---------|
| `projects/<name>/` | One directory per project (`cote`, `one_piece`) — everything below lives under here; `engine/paths.py`'s `set_project()`/`get_root()` point all I/O at the active one |
| `projects/<name>/seed_characters.json` | Predetermined roster + canonical bios/aliases/voice for that project — replaces the old hardcoded `KNOWN_CHARS` dict |
| `projects/<name>/SOUL.md` | Narrator personality + rules (character-agnostic voice pointer, not hardcoded to one character) |
| `projects/<name>/SCENE.md` | Current location, time (`game_datetime`), active flags |
| `projects/<name>/Char_Pres.md` | Which characters are physically present (`## Present`) or substantively discussed this turn (`## Mentioned`). **Mentioned resets every turn** — no accumulation. Never includes the player. |
| `projects/<name>/Imp_dates.md` | Timeline of key events |
| `projects/<name>/world_facts.json` | World Canon Facts store — global facts, committed to git |
| `projects/<name>/cost_meter.json` | Persisted per-project session cost meter — gitignored |
| `projects/<name>/arcs/arc_index.md` | Arc roster |
| `projects/<name>/arcs/arc_NNN.md` | Individual arc beats and flags |
| `projects/<name>/characters/*.md` | Character identity (`canonical_id`, `aliases`) + per-pair `trust` dict + `# Background`/`# Biography` + `# Memory Objects`/`# Event Log` (never compressed) |
| `projects/<name>/records/bank/*.md` | Precision ledgers: cash, Ledger, Inventory, Emails |
| `engine/paths.py` | Centralizes `REPO_ROOT`/`PROJECTS_DIR`; `set_project()`, `get_root()`, `current_project()`, `list_projects()` — the single seam every other module resolves paths through |
| `engine/vectorstore.py` | Optional ChromaDB layer — `index_character`, `find_relevant_absent`, `reset()` (rebuilds on project switch); no-ops if chromadb not installed |
| `engine/retrieval.py` | Cheap embedding-only coarse filter — `score_and_select()`, recency+importance+relevance, zero LLM cost |
| `engine/prenarration.py` | Pass 1.5 — one consolidated LLM call, precision-filters the coarse candidates down to what's actually relevant this turn; documented recall-ceiling limitation |
| `engine/core.py` | `Engine` class — 5-pass turn logic, `known_chars` (per-project), `CHAR_KEY_TABLE`, `parse_segments`, character seeding, `_enrich_new_character`, `_build_vector_index`, `start_session`/`full_reset` |
| `engine/api.py` | FastAPI server — see API Endpoints below |
| `engine/narrator.py` | Pass 2 — builds narrator system prompt (stable prefix incl. World Canon Facts + volatile context); Structured Outputs speaker segmentation; truncation continuation |
| `engine/extractor.py` | Pass 1 (navigate) + Pass 3 (extract, incl. `world_facts_add`, per-pair `trust_delta`) — both receive `CHAR_KEY_TABLE`; `_clean_json` handles all LLM output patterns |
| `engine/loader.py` | File I/O, shared frontmatter helpers (incl. nested-dict values), character + record stubs, `build_identity_table`, World Canon Facts helpers |
| `engine/writer.py` | Applies state deltas to disk; atomic writes; alias resolution via `build_identity_table`; per-pair trust delta capped ±8; roster-lock stripping |
| `engine/main.py` | CLI fallback — iterates segments, prints per-speaker |
| `frontend/` | Vite + React source — builds into `static/` (`npm run build`, `base: '/static/'`); `static/` itself is generated output served by FastAPI, not hand-edited |
| `leak_test/` | Sandboxed leak-measurement harness (`harness.py`, `seed.py`, `detect.py`, `report.py`) — never touches live project state |

## In-Game Commands (CLI)
```
/scene   — print current SCENE.md
/chars   — print present character sheets
/quit    — exit
```

## API Endpoints (web server)
```
POST /chat                    — run one turn {message: str} → {segments: [{speaker, text}], delta, file_changes, tokens}
                                tokens carries the per-role breakdown + cost_usd + session meter (see Cost Meter)
                                Note: turns with a first-time character or a leak-verifier retry may fire more than 5 LLM calls
GET  /state                   — current scene + character stats (per-pair trust + cash merged per key) + session meter;
                                always includes the player's cash even though they are never in Char_Pres.md
GET  /cost                    — cumulative session token + estimated-cost meter {in, out, cost_usd, turns, project}
GET  /session-info            — {is_new, exchange_count}
POST /session/reset           — deletes dialogue_log.jsonl AND wipes engine.full_log + engine.recent_turns in memory
POST /session/full-reset      — resets mutable state to day-1 (trust, event logs, cash, scene, Char_Pres, dialogue log, world facts);
                                preserves # Background bios for known_chars; deletes records for unknown characters entirely;
                                re-runs _seed_known_characters() to restore any corrupt bios
POST /session/start           — generalized session start: {present_characters, scene_text, location, time_label?, roster_locked?}
                                validates present_characters against Engine.known_chars, 400s on any unresolved name
GET  /history                 — full retained log (up to 20 messages) as [{type, text}] or [{type, segments}] for replay
GET  /start-text               — START.md content
GET  /projects                 — {projects: [...], active: "cote"} — list available projects + which is currently loaded
GET  /projects/{name}/roster   — that project's seed_characters.json roster (for the character-picker UI)
POST /projects/switch          — {name: str} — reconstructs the Engine against a different project (guarded by a lock + the turn lock; one active project at a time, not concurrent)
```
