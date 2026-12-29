# MASM memory core

A project-independent Python library for durable agent experiences, factual knowledge, beliefs, reflection and bounded retrieval. It is independent of Minecraft, classroom roleplay, an LLM provider and any particular UI. The existing roleplay engine can continue maintaining its Markdown files while future integrations use this database directly.

The memory core is standard-library Python 3.11+ and SQLite with the FTS5 extension. Optional NumPy accelerates exact cosine search over precomputed vectors. Installation does not download an embedding model.

## Install and test

From a checkout of this repository, import `masm_memory` with the repository root on Python's import path.

```bash
python -m pip install ./masm_memory
python -m unittest discover -s masm_memory/tests -v
python -m masm_memory.benchmark_society_memory --agents 10 --per-agent 1000 --queries 10 --dense
```

For a minimal integration, copy the standalone `masm_memory/society_memory.py` file from an exact Git commit and import it directly. The exported names `MemoryStore` and `SocietyMemory` refer to the same class. Existing society clients can continue using the original imports and API.

## Minimal example

```python
from masm_memory import MemoryStore

with MemoryStore("local-agent-memory.sqlite3") as store:
    # world_id names the caller's scenario, session or simulation namespace.
    # Only real observers or delivered recipients get this event.
    event_id = store.record_observation(
        "project-run-1", "observation:1", "Station A has three spare parts",
        witnesses=["agent-a"], importance=7, occurred_at=100.0,
    )
    agent = store.agent("agent-a", "project-run-1")
    agent.remember_identity("role", "Responsible maintenance worker", occurred_at=0)
    agent.remember_fact("station-a.parts", "Station A has three spare parts", [event_id], occurred_at=100.0)
    context = agent.context("Which station has spare parts?", now=120.0)
    other_agent = store.agent("agent-b", "project-run-1")
    assert other_agent.recall("spare parts", now=120.0) == []
```

For reliable replay, use stable unique event keys within each world ID, with the original event timestamp and audience. Time values are seconds from the project clock; simulation ticks can be supplied separately. The store records both current and historical facts.

## APIs and boundaries

- `record_observation` records evidence actually observed by the supplied agent IDs. Payloads can contain project-specific structured state.
- `record_dialogue` records exact delivered utterances and the actual recipient IDs, alongside the speaker. After native delivery acknowledgement, callers may supply `delivery_metadata` with fields such as sender, receiver, channel, message ID, session identity and domain tick. Its verified sender/receiver labels must match the event audience, and receipt fields are stored under `payload['delivery']` beside the authoritative `payload['utterance']`. Replay requires the same receipt payload and audience. The observer can access receipt metadata; the agent's Markdown dialogue projection renders the exact utterance without broadcasting the audience list.
- `record_deliberation` records a character's declared decision, intention and concise rationale summary, separately from verified actions and speech. It accepts only accessible source-memory IDs and stores an inferred, solo-audience event with immutable replay semantics.
- `record_skill_outcome` records a completed externally verified task outcome and a location-free, personal transfer record. Its backwards-compatible `goal`, `strategy`, `biome` and `outcome` fields can represent stable task and context labels in any project. Raw details remain scoped to the producing world.
- `store.agent(agent_id, world_id)` binds retrieval to one character and project scope. `remember_identity` stores pinned configured identity, `remember_fact` updates observed facts and retains their previous values, and `remember_belief` records subjective claims.
- `recall` returns scored records. `context` provides bounded pinned, recent and recalled groups. Importance, recency, relevance and evidence IDs remain available for explanation and evaluation.
- `reflection_due` and `reflection_candidates` let a scheduler snapshot recent memories when enough importance accumulates. A caller-generated reflection is stored by `record_reflection` with evidence IDs and the snapshot cursor. Reflections are explicitly inferred. Later events remain pending when reflection is asynchronous.
- `add_embedding` may index a precomputed normalized vector for a memory. Pass the query vector and its embedding model to recall. The core scans exact cosine candidates for the bound agent and context, using NumPy when available.
- `observer_events` is the trusted observer's append-order event feed with raw payload, game tick and audience. It excludes private deliberations by default; `include_private=True` is reserved for an explicitly authorized personal audit. Give ordinary decision-making code the agent-bound interface.

The dispatcher defines actual visibility and delivery and is the trusted boundary. This library validates source ownership and observation scope, while the caller must validate the content of factual claims against the observed source. Model-generated conclusions are recorded as beliefs or reflections rather than authoritative application state.

## Per-character databases and private deliberations

A world or project can use physically independent SQLite databases for each character. Create a new database with its durable owner binding. Events must be received by that owner; only the owner's memory and audience row are retained in the file. Reopening it preserves that binding and rejects a different owner. Existing unowned databases keep the shared-store behavior.

```text
runtime/
  personal/
    mika.sqlite3
    ada.sqlite3
  observer/
    public-events.sqlite3
  memory_views/
    agent-<safe-name>-<digest>/
      world-<safe-name>-<digest>/
```

```python
with MemoryStore("runtime/personal/mika.sqlite3", owner_agent_id="Mika") as personal:
    personal.record_observation(
        "forest", "obs:1", "Mika found wood", ["Mika"], occurred_at=10.0,
    )
    mika = personal.agent("Mika", "forest")
    prompt, visible_ids = mika.render_markdown_context_with_ids(
        "Find tools", now=11.0, touch=True,
    )
    # Persist the actual structured decision returned by the planner.
    mika.record_deliberation(
        "decision:1",
        decision="Collect wood",
        intention="Craft an axe",
        rationale="Wood is available nearby",
        source_memory_ids=visible_ids,
        occurred_at=12.0,
    )
    # A later skill trial or observation separately verifies what happened.
    mika.export_markdown("runtime/memory_views")
```

The deliberation event records only declared choices, intended actions and an optional concise rationale summary supplied by the controller or model. This is inferred information, so it cannot itself promote a factual slot. Its actor and only audience are the deciding character. It can inform subsequent recall, recent context and evidence-linked reflections. Validate model citations against the actual IDs returned by the rendered context; the store then independently validates agent and world scope. Source memory IDs are local to their originating database, while stable event keys or message IDs can associate the same verified event across separate character files.

To process private dialogue in individual databases, dispatch independently verified receipts to actual owners. The owner store retains only its owner row, and the exact speaker and utterance remain attributed. A recipient's receipt metadata must identify that recipient. For a distinct trusted observer archive, open an unowned database at a separate path and ingest only genuinely public world events. Private deliberations should remain in personal stores; the observer's ordinary feed additionally excludes them. Do not give the planner unrestricted access to the observer archive.

## Global knowledge and hierarchical groups

`WorldMemory` is a trusted, optional event router. Its state database maintains an active roster, immutable dispatch IDs and current group affiliations. It routes actual observations and acknowledged deliveries into the owner's personal databases. Register individually owner-bound stores and keep any observer archive separate.

```python
from masm_memory import MemoryStore, WorldMemory

with MemoryStore("runtime/personal/mika.sqlite3", owner_agent_id="Mika") as mika, \
     MemoryStore("runtime/personal/ada.sqlite3", owner_agent_id="Ada") as ada, \
     MemoryStore("runtime/observer.sqlite3") as observer:
    with WorldMemory("runtime/world-routing.sqlite3", "forest",
                     {"Mika": mika, "Ada": ada}, observer_store=observer) as world:
        world.set_active_roster(["Mika", "Ada"])
        world.record_observation("saw-ore", "Ore was spotted", ["Mika"])
        world.record_dialogue("broadcast", "Mika", "The bridge is open", ["Ada"],
                              share_globally=True)
        world.create_group("formed", "miners", "Miners", ["Mika", "Ada"])
        world.create_group("formed-sub", "scouts", "Scouts", ["Mika"],
                           parent_id="miners")
        print(world.affiliations("Mika"))
        world.export_global_markdown("runtime/world_public")
```

An event enters global memory only when all three conditions hold.

1. The trusted caller explicitly marks it `share_globally=True` after confirming a public/worldwide occurrence.
2. At least two characters are active.
3. Every member of the active roster at that occurrence is in the actual informed audience.

The default flag is false. Partial-routed events always remain outside global history, including intended broadcasts that did not reach everyone. Actual witness/recipient details remain intact in their owner-bound personal memories and the independent observer archive. Global history preserves the exact shared event text and its actor, timestamp, domain tick and delivery-roster evidence; per-recipient receipt metadata and unshared raw details remain with personal/observer records. Each capture uses a stable event key. A recoverable partial dispatch can be replayed idempotently, with the original roster and eligibility preserved even if the roster later changes.

The atomic `global.md` export is a complete historical timeline of events proven worldwide at their occurrence. It includes a current-shared index, so a newly active character cannot silently gain old public knowledge. `currently_shared_events()` returns the global records actually known by the entire current roster and `global_events_for(agent_id)` returns only those actually delivered to that character. Planner memory remains individually scoped. Give the trusted coordinator file and complete historical export to the observer, not directly to an agent.

Call `create_group`, `join_group` and `leave_group` only after actual acceptance or departure. Each group has a stable ID and optional immutable parent group. Subgroup members must already belong to their parent; a parent departure requires leaving its subgroups first. The affected characters always receive their own membership event, and other witnesses are included only when they actually received it. An agent's own current affiliation lookup exposes its memberships and parent links. Membership never grants retroactive access to prior group events or conversations. The private coordinator state tracks affiliations; it is not an unrestricted agent-visible directory. No private deliberation is routed to global memory.

```bash
python -m unittest discover -s masm_memory/tests -v
```

## Human-readable Markdown memory layout

SQLite holds durable event IDs, scoped knowledge, supersession, reflection checkpoints and retrieval indexes. The Markdown files are deterministic, regenerable views of these records. Agent or observer applications can generate them on demand, inspect the files, and change current facts through the validated API with source evidence. Do not import arbitrary edits to the views as authoritative events. Keep human-only annotations in a separate file such as `personal-notes.md`; exports update only the managed projection files.

```python
projection = agent.export_markdown("memory_views", history_limit=500)
print(projection.directory)
context, rendered_ids = agent.render_markdown_context_with_ids(
    "What does this worker know about replenishment?",
    now=120.0,
    max_chars=3000,
)
# Pass context to the planner and validate any model citations against rendered_ids.
```

Each agent/world pair gets its own readable, collision-resistant directory. Human-oriented files use stable names and anchor headings linked by memory and event ID.

```text
memory_views/
  agent-<safe-name>-<digest>/
    world-<safe-name>-<digest>/
      README.md       Scope, counts and manifest hashes
      identity.md     Persistent configured identity
      knowledge.md    Current facts, inferred beliefs and supersession history
      episodes.md     Witnessed episodes and native skill trials
      dialogue.md     Attributed dialogue memories
      deliberations.md Private decisions, intentions and evidence
      reflections.md  Inferences with links to source memories
      skills.md       Personal generalized skill experiences
      events.md       Delivered events and literal raw evidence for this world
```

Every file retains stable memory or event IDs, epistemic status, relevant timestamps and evidence links. Dialogue is represented as attributed, literal text; the event file includes the exact delivered utterance, with fences that also handle text containing Markdown or HTML. It contains only events the bound agent witnessed in that world. Private declared decisions have their own `deliberations.md` evidence section; they are excluded from the witnessed raw `events.md` projection. Generalized skill records may refer to earlier-world event IDs without exposing that world's raw locations.

The default historical limit is 500 records per group; active knowledge and identity stay complete, and visible events cited by exported records are included beyond the recent-event window. Pass `history_limit=None` for a complete projection. Output bytes remain stable while their database snapshot is unchanged. Each file is replaced atomically; the manifest is written last to detect incomplete snapshots or manual changes. A store instance serializes its exports. Designate a single exporter for a shared output root if separate processes use the database.

The planning API uses the existing recency, importance and relevance retrieval rather than reading the whole Markdown directory. `render_markdown_context()` returns only text. `render_markdown_context_with_ids()` returns the text and exactly the IDs rendered in that text, which is the trusted set for validating reflection citations. Each rendered memory includes its evidence IDs, and full retrieved entries include score components. When relevance contributes to ranking, the renderer reserves room for up to two strongly relevant fitting records from the bounded ranked results before filling identity and recent groups. This allows older query-relevant evidence to survive a crowded prompt. At tight budgets the reserved entries may omit numerical ranking diagnostics, while preserving exact full text, epistemic status, timestamp, and evidence IDs. The output still follows the normal group order, fits the whole requested character budget including headers and metadata, and touches only included records. Oversized entries are omitted as whole records. Use a separate provider-specific token budget at prompt assembly. Emit historical statements as attributed evidence, and validate decisions against live observations.

## Scoring and scope

The default score is recency + normalized importance + relevance. Recency decays exponentially from the last access, with a default decay of 0.004 per caller-clock hour. Retrieval uses indexed lexical FTS5 candidates plus recent and important memories, or optional exact cosine search for stored dense vectors. The bounded-context interface is based on character count and record count, with caller-controlled prompt assembly and actual model token budgets.

World-scoped observations are not visible in another world. Identity and explicitly recorded generalized skills persist across world changes. Fact supersession preserves evidence and prior history. Reflection batches carry a cursor to avoid dropping new events while an external model reasons.

The benchmark uses synthetic events and deterministic numeric vectors (for actual stored-vector search performance only). It measures retrieval cost, including access-time writes. It does not measure semantic embedding generation or LLM reasoning quality. Evaluate semantic recall, contradictions, false-memory traps and actual planner outcomes before production use.

## Sources

- [Generative Agents, Park et al., §4.1–4.3](https://arxiv.org/html/2304.03442v2#S4) describes Smallville's observations, retrieval, planning and reflection.
- [MASM roleplay architecture](../CLAUDE.md) informs bounded recent context, persistent background, and witnessed interactions.
- [MemoryLab](https://github.com/Akshay-2007-1/memorylab) informs the compatible ranking, factual supersession, provenance and separate numerical retrieval evaluation.

## Open commitments and requests

`CommitmentLedger(agent)` extends the bound AgentMemory's same SQLite database without changing the existing memory API. Its declarations are world- and owner-scoped, exact quotes preserve the original speech, and pending items remain durable even when normal recency-ranked recall drops their source. The speaker's undertaking is a reported commitment. A request is separately identifiable and does not establish agreement or a reciprocal promise.

```python
from masm_memory import CommitmentLedger, MemoryStore

with MemoryStore("worker.sqlite3", owner_agent_id="worker") as store:
    agent = store.agent("worker", "project")
    received = store.record_dialogue(
        "project", "receipt:1", "partner",
        "I'll send a report if I find a replacement part.",
        ["worker"], occurred_at=10.0,
        delivery_metadata={"receiver": "worker", "delivery": "received"},
    )
    commitments = CommitmentLedger(agent)
    record = commitments.declare(
        "commitment:1", counterpart="partner", relation="undertaking",
        declaration_event_id=received,
        declaration_quote="I'll send a report if I find a replacement part.",
        action_text="send a report", condition_text="if I find a replacement part",
        action_type="communication",
    )
    context, commitment_ids, memory_ids = commitments.render_markdown_context(
        "A replacement part was discovered."
    )
    # The supplied evidence informs the agent's decision; retrieval never
    # causes a message, modifies the commitment, or proves the condition occurred.
    commitments.export_markdown("memory-projection")
```

The adapter chooses an extractive declaration from actual delivered dialogue. Action and condition fragments must be quoted verbatim; an explicit short affirmation may cite an earlier delivered request via `action_event_id` and `condition_event_id`. Own outgoing speech requires trusted recipient metadata; a local submission or private draft is insufficient. English declaration/withdrawal markers conservatively reject greetings and hesitant phrasing. Unclear semantics should stay in the normal dialogue stream.

A pending entry closes only through `resolve(commitment_id, resolution_key, status=..., mode=..., evidence_event_id=..., evidence_quote=...)` and a later scoped event. `fulfilled` with `observed_action` requires actual action evidence by the responsible party; `delivered_action` applies only to communication commitments. The adapter must verify the evidence really implements the declared act. `abandoned` with `declared_change` requires an explicit withdrawal or change of intent from an authorized party. A reported physical accomplishment cannot alone certify a physical action. Resolutions are immutable and idempotent.

`relevant_pending(query, event_id=..., counterpart=..., limit=..., semantic_relevance=...)` performs local lexical relevance over durable pending entries, optionally incorporating the caller's normalized semantic score. It does not call a model. `render_markdown_context(...)` supplies a size-bounded rendering and authentic commitment/source-memory IDs. `export_markdown(root)` writes a complete atomic `commitments.md` projection beside the normal per-agent/world memory files; the database remains canonical.

## Spatial knowledge and travel outcomes

`SpatialMemory(agent)` is an optional independent extension in the same scoped database. It accepts ordinary two- or three-dimensional Cartesian coordinates in a caller-defined space (for example, a room, geographic local frame or game dimension). Coordinates only compare inside the same world/space and coordinate convention.

```python
from masm_memory import MemoryStore, SpatialMemory

with MemoryStore("scout.sqlite3", owner_agent_id="scout") as store:
    agent = store.agent("scout", "project")
    spatial = SpatialMemory(agent)
    eid = store.record_observation(
        "project", "sensor:1", "Observed fruit at this location.",
        ["scout"], actor="scout", occurred_at=10.0,
        payload={"space": "surface", "position": [24, 7]},
    )
    place = spatial.record_place(
        "location:1", place_key="grove-1", label="Fruit grove",
        description="An observed food source", space="surface",
        coordinates=(24, 7), coordinate_role="observation_location",
        source_event_id=eid, evidence_quote="Observed fruit at this location.",
        coordinate_path=("position",), importance=8,
    )
    remembered = spatial.recall_places("food", space="surface", position=(20, 7))
    spatial.export_markdown("memory-projection")
```

Observed positions must match a cited, structured coordinate field of a real observation (or verified skill event). Use coordinate role `landmark` for actually measured target positions and `observation_location` for the vantage point where something was observed. The adapter identifies the space and role from its actual sensory data. For `epistemic="reported"`, coordinates must be explicitly quoted from scoped delivered speech from another party. Labels and descriptions are the caller's evidence-linked interpretation; the exact evidence is retained. A report is unconfirmed, even if its coordinates are precise. A newer report cannot invalidate an earlier observation; an observed absence can mark a place obsolete. `place_history(place_key)` retains every revision.

`record_travel(...)` stores an actual attempt against known place revisions. Cite an observed outcome and measured endpoint coordinate path, and include measured start plus origin revision/path for a directed route. For a standalone visit omit the origin. Actual arrival must match destination space and tolerance; declared intention or delivered speech cannot certify movement. `travel_cost` is caller-measured in an explicit unit. Arrivals and actual failures update a Beta(1,1) posterior; interrupted/partial outcomes remain evidence without modifying binary arrival counts. Reverse routes and different cost units remain separate. Revalidation of the same anchored position preserves historical route evidence; relocated or obsolete endpoints make earlier routes stale. No untraversed path is invented.

`recall_places` and `recall_routes` rank current evidence by lexical or caller-supplied normalized semantic relevance, distance, recency, importance, and applicable confidence. `render_markdown_context(...)` returns a bounded text projection and authentic place, travel-attempt, and source-memory IDs. `export_markdown(root)` regenerates complete scoped `places.md` and `routes.md` beside MASM memory. These records support planning at decision times, not motion control, obstacle avoidance or combat ticks. Current navigability and actual travel costs remain the responsibility of the caller's sensors and navigation tools.
