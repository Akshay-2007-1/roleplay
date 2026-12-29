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
- `record_dialogue` records exact delivered utterances and the actual recipient IDs, alongside the speaker.
- `record_skill_outcome` records a completed externally verified task outcome and a location-free, personal transfer record. Its backwards-compatible `goal`, `strategy`, `biome` and `outcome` fields can represent stable task and context labels in any project. Raw details remain scoped to the producing world.
- `store.agent(agent_id, world_id)` binds retrieval to one character and project scope. `remember_identity` stores pinned configured identity, `remember_fact` updates observed facts and retains their previous values, and `remember_belief` records subjective claims.
- `recall` returns scored records. `context` provides bounded pinned, recent and recalled groups. Importance, recency, relevance and evidence IDs remain available for explanation and evaluation.
- `reflection_due` and `reflection_candidates` let a scheduler snapshot recent memories when enough importance accumulates. A caller-generated reflection is stored by `record_reflection` with evidence IDs and the snapshot cursor. Reflections are explicitly inferred. Later events remain pending when reflection is asynchronous.
- `add_embedding` may index a precomputed normalized vector for a memory. Pass the query vector and its embedding model to recall. The core scans exact cosine candidates for the bound agent and context, using NumPy when available.
- `observer_events` is the trusted observer's append-order event feed with raw payload, game tick and audience. Give ordinary decision-making code the agent-bound interface.

The dispatcher defines actual visibility and delivery and is the trusted boundary. This library validates source ownership and observation scope, while the caller must validate the content of factual claims against the observed source. Model-generated conclusions are recorded as beliefs or reflections rather than authoritative application state.

## Scoring and scope

The default score is recency + normalized importance + relevance. Recency decays exponentially from the last access, with a default decay of 0.004 per caller-clock hour. Retrieval uses indexed lexical FTS5 candidates plus recent and important memories, or optional exact cosine search for stored dense vectors. The bounded-context interface is based on character count and record count, with caller-controlled prompt assembly and actual model token budgets.

World-scoped observations are not visible in another world. Identity and explicitly recorded generalized skills persist across world changes. Fact supersession preserves evidence and prior history. Reflection batches carry a cursor to avoid dropping new events while an external model reasons.

The benchmark uses synthetic events and deterministic numeric vectors (for actual stored-vector search performance only). It measures retrieval cost, including access-time writes. It does not measure semantic embedding generation or LLM reasoning quality. Evaluate semantic recall, contradictions, false-memory traps and actual planner outcomes before production use.

## Sources

- [Generative Agents, Park et al., §4.1–4.3](https://arxiv.org/html/2304.03442v2#S4) describes Smallville's observations, retrieval, planning and reflection.
- [MASM roleplay architecture](../CLAUDE.md) informs bounded recent context, persistent background, and witnessed interactions.
- [MemoryLab](https://github.com/Akshay-2007-1/memorylab) informs the compatible ranking, factual supersession, provenance and separate numerical retrieval evaluation.