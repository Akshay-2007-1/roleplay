# MASM Roleplay Studio

A local Classroom of the Elite social-roleplay sandbox built on the MASM v0.7 memory architecture. The human exclusively portrays Kiyotaka Ayanokoji. Each other character has an independent persona, agenda, location and durable memory of their actual experiences.

## Start here

From the repository root, with your own `SOCLAAS_API_KEY` in the PowerShell environment:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn roleplay_studio.api:app --host 127.0.0.1 --port 8765
```

Open http://127.0.0.1:8765.

- [Playing guide, setup and dated progress](roleplay_studio/README.md)
- [Living-campus architecture and research comparisons](roleplay_studio/ARCHITECTURE.md)
- [Autonomous world, relationship and phone qualification](roleplay_studio/results/SOCIAL_QUALIFICATION.md)
- [Original 106-turn model comparison](roleplay_studio/results/BENCHMARK.md)
- [MASM memory core](masm_memory/README.md)

## Current goal

The living-campus architecture and preliminary qualification are complete. Across three main live scenarios, 236 steps produced 7,228 exact recipient checks, 37/37 known evidence hits and 55/55 privacy probe passes. The [qualification report](roleplay_studio/results/SOCIAL_QUALIFICATION.md) includes model response misses, additional recovery tests, relationship changes and the strategic model comparison, with [machine-readable evidence](roleplay_studio/results/social/summary.json). The approved organic diagnostic was stopped at 136 player messages at the user's request; its [partial results and follow-up fixes](roleplay_studio/results/FEEDBACK_QUALIFICATION.md) are available. Three interrupted turns recovered on the same database, and all 4,797 audited recipient checks and eight privacy probes passed.
