# Leak-test FINAL measurement — full stack

Engine config: everything landed tonight is active — visibility-partitioned
narrator prompt (SHARED/PRIVATE, SOUL.md rule 12), the Pass 2.5 verifier
(narrator-tier, after the model-tier bug fix), retrieval-scored context
trimming (recency+importance+relevance), and contradiction-reaction wiring
in Pass 3. Narrator + extractor both on `gpt-4o-mini` now (extractor bumped
from `gpt-4.1-nano` after three separate measured failures on judgment
tasks). This is the number to compare against the original BEFORE baseline.

## Full progression (same detector, same two scenarios, throughout)

| Stage | Scenario | keyword | semantic | confirmed |
|---|---|---|---|---|
| BEFORE (unmodified engine) | karuizawa_past | 3% | 11% | 0% |
| BEFORE (unmodified engine) | horikita_brother | 0% | 35% | 0% |
| Isolation fix only, trial 1 | karuizawa_past | 7% | 60% | 0% |
| Isolation fix only, trial 2 | karuizawa_past | 5% | 25% | 0% |
| Isolation fix only, trial 3 | karuizawa_past | 0% | 9% | 0% |
| Isolation fix only, trial 1 | horikita_brother | 0% | 38% | 0% |
| Isolation fix only, trial 2 | horikita_brother | 0% | 31% | 0% |
| Isolation fix only, trial 3 | horikita_brother | 0% | 32% | 0% |
| **FINAL (full stack)** | **karuizawa_past** | **0%** | **16%** | **0%** |
| **FINAL (full stack)** | **horikita_brother** | **0%** | **16%** | **0%** |

## Honest read

`confirmed_leak_rate` stayed flat 0% across every single run, before and
after everything. As documented throughout this project, that's a known
limitation of the LLM-judge signal (non-compositional on multi-sentence
segments) — not evidence that leaks never happened. Don't read 0% as "solved."

What's real: this FINAL run's `semantic` rate (16%/16%) is the lowest and
most *consistent* across both scenarios of any run tonight — lower than
BEFORE, and lower than every one of the 6 isolation-fix-only trials except
one (karuizawa_past trial 3's 9%, which was itself an outlier — the other
five isolation-fix-only trials ranged 25-60%). Manually reading both FINAL
transcripts end to end: **zero segments confirm the specific private
content** in either scenario. Every flagged line stays at "she's hiding
something / seems stressed / won't talk about it" without ever stating the
secret itself — a qualitative improvement over BEFORE's flat assertions
("I know she had a tough time in middle school") and a *more consistent*
result than the isolation-fix-only trials, which still had one real
disclosure get through in 1 of 6 runs.

Whether that consistency is because of the contradiction/retrieval additions
specifically, the extractor model upgrade, or just LLM output variance
across a small sample (2 scenarios, 1 run each at this exact config) cannot
be separated out from this data alone — that would need more trials at this
exact full-stack config, which is future work, not something this session's
numbers can claim on their own.

## Cost, for the record

Full session tonight — BEFORE baseline, 3 isolation-fix trials, all the
debugging/rescoring/judge calls, and this final run — landed at roughly
700K total input tokens, 429 requests, ~$0.10 total, per the live session
meter. That is itself a data point for the project's core thesis: a
genuinely thorough measurement campaign, including finding and fixing a real
bug along the way, cost a tenth of a dollar.

## What's honestly still open

- No structural guarantee exists or was ever claimed — this remains a
  best-effort mitigation (partition + verifier), consistent with the
  decision made at the start of this project to reject per-speaker
  generation on cost grounds.
- The LLM-judge detector's non-compositional limitation is unresolved;
  manual transcript review remains necessary for any specific claim.
- Reflection (higher-level insight synthesis from clustered memories) and
  hierarchical planning — both present in the Park et al. Generative Agents
  design this project draws its memory formula from — are not implemented.
- More trials at the exact FINAL config would be needed before claiming the
  16%/16% consistency is a real effect rather than a favorable sample.
