"""Benchmark actual local SQLite memory retrieval with synthetic game observations.

The optional 384-dimensional vectors are deterministic random numerical vectors,
so the dense test measures exact stored-vector search, not semantic embedding
quality or model inference. No network or paid API calls are made.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import platform
from pathlib import Path
import sqlite3
import statistics
import tempfile
import time

from .society_memory import RetrievalParams, SocietyMemory


def latency_summary(samples: list[float]) -> dict:
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered)-1,int(0.95*len(ordered)))]
    return {"count":len(samples),"p50_ms":round(statistics.median(samples),3),"p95_ms":round(p95,3),"max_ms":round(max(samples),3)}


def exercise(store, agents, targets, now, vectors=None):
    params = RetrievalParams()

    def retrieve(agent_index, target):
        query = f"beacon{target:06d} waypoint supply cache"
        vector = vectors[agent_index,target] if vectors is not None else None
        begin = time.perf_counter()
        hits = agents[agent_index].recall(query if vector is None else "unrelated query",now=now,params=params,
                                         touch=True,query_vector=vector,embedding_model="synthetic-384" if vector is not None else None)
        elapsed_ms = (time.perf_counter()-begin)*1000
        expected = f"beacon{target:06d}"
        return elapsed_ms,any(expected in hit.memory.text and hit.memory.agent_id==f"agent-{agent_index}" for hit in hits), all(hit.memory.agent_id==f"agent-{agent_index}" for hit in hits)

    # Warm the caches and the optional numerical backend before measuring.
    retrieve(0,targets[0])
    sequential = [retrieve(agent_index,target) for agent_index in range(len(agents)) for target in targets]
    concurrent = []
    groups = []
    with ThreadPoolExecutor(max_workers=len(agents)) as pool:
        for target in targets:
            begin = time.perf_counter()
            futures = [pool.submit(retrieve,agent_index,target) for agent_index in range(len(agents))]
            concurrent.extend(f.result() for f in futures)
            groups.append((time.perf_counter()-begin)*1000)
    return {
        "sequential":latency_summary([m[0] for m in sequential]),
        "simultaneous_agents":latency_summary([m[0] for m in concurrent]),
        "whole_simultaneous_batch":latency_summary(groups),
        "target_recall_at_8":sum(m[1] for m in sequential+concurrent)/len(sequential+concurrent),
        "all_scopes_correct":all(m[2] for m in sequential+concurrent),
    }


def benchmark(agent_count=10, per_agent=1000, queries=10, dense=False):
    if agent_count<1 or per_agent<queries or queries<1:
        raise ValueError("Require at least as many per-agent memories as queries")
    targets = sorted({int(i*(per_agent-1)/max(1,queries-1)) for i in range(queries)})
    target_set = set(targets)
    vectors = {}
    if dense:
        import numpy as np
        rng = np.random.default_rng(317)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="minecraft-memory-bench-") as folder:
        path = Path(folder)/"bench.sqlite3"
        with SocietyMemory(path) as store:
            agents = [store.agent(f"agent-{i}","benchmark-world") for i in range(agent_count)]
            for i,agent in enumerate(agents):
                for n in range(per_agent):
                    text = f"Character observed beacon{n:06d} waypoint supply cache, trail landmark and resource supplies near a forest."
                    eid = store.record_observation("benchmark-world",f"{i}-{n}",text,[agent.agent_id],
                                                   occurred_at=1000000+n*30,importance=10 if n in target_set else (n%7)+1)
                    if dense:
                        vector = rng.standard_normal(384,dtype=np.float32)
                        memory = agent.memories_for_event(eid)[0]
                        agent.add_embedding(memory.id,"synthetic-384",vector)
                        if n in target_set:
                            vectors[i,n] = vector
            ingestion_s = time.perf_counter()-started
            now = 1000000+per_agent*30
            lexical = exercise(store,agents,targets,now)
            exact_dense = exercise(store,agents,targets,now,vectors) if dense else None
        size = path.stat().st_size
    return {"platform":platform.platform(),"python":platform.python_version(),"sqlite":sqlite3.sqlite_version,
            "agents":agent_count,"memories_per_agent":per_agent,"memory_count":agent_count*per_agent,
            "ingest_seconds":round(ingestion_s,2),"database_mib":round(size/2**20,2),
            "k":8,"candidate_limit":64,"queries_per_agent":len(targets),"lexical":lexical,
            "dense_synthetic_384":exact_dense}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agents",type=int,default=10)
    parser.add_argument("--per-agent",type=int,default=1000)
    parser.add_argument("--queries",type=int,default=10)
    parser.add_argument("--dense",action="store_true")
    opts = parser.parse_args()
    print(json.dumps(benchmark(opts.agents,opts.per_agent,opts.queries,opts.dense),indent=2))
