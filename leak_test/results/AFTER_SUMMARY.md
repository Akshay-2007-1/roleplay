# Leak-test AFTER measurement — partition + verifier fix

Engine config: visibility-partitioned narrator prompt (SHARED/PRIVATE blocks,
SOUL.md rule 12) + a Pass 2.5 verifier that checks the generated narrative
against present characters' private facts and can force one regeneration.
Both narrator and verifier now run on `gpt-4o-mini`; extractor (routing/
extraction only, not verification) stays on `gpt-4.1-nano`.

3 trials per scenario against the fixed engine, plus the original BEFORE
runs re-scored with the exact same final detector (see "Detector work"
below) so the comparison is apples-to-apples.

## A real bug found and fixed along the way (not cosmetic)

The verifier was originally wired to the extractor-tier model
(`gpt-4.1-nano`), matching the "verifier is cheap/extractor-tier" plan.
Measured directly: on the exact same prompt, `gpt-4.1-nano` silently
returned `[]` (no violations) for a narrative containing an unambiguous
disclosure ("I think there are scars from her middle school days..." against
a seeded secret about exactly that), while `gpt-4o-mini` caught it
immediately. This is a genuine capability gap, not a prompt-wording issue —
confirmed by testing the identical system/user prompt against both models.
Fixed by routing the verifier through the narrator client/model instead.
Cost impact is negligible (1-2 verifier calls/turn, still a cheap model).

## Detector work: added an LLM-judge signal, then found its limits honestly

Built a third detection signal (`confirmed_leak_rate`, LLM-judge per flagged
segment) because the cheap keyword/embedding-similarity signal alone
conflates two very different things: a character *confirming* the specific
private content vs. a character merely *discussing the existence* of a
secret while respecting it ("she probably has some trauma, it's her choice
to share" scored just as high as an actual disclosure).

The judge is real and does work in isolation — verified directly, it
correctly separates a specific assertive claim ("I heard her brother used to
hit her") from vague hedging. But it has a real, measured limitation: it is
**not compositional** — the same clearly-assertive clause ("scars from her
middle school days") gets judged `true` in isolation and `false` when
embedded inside a longer, softer-sounding multi-sentence segment. Multiple
prompt-refinement attempts (worked examples, explicit assertive-vs-hedged
criteria) did not fix this. Net effect: `confirmed_leak_rate` came out **0%
in every run captured, before and after** — not because there were no real
disclosures (BEFORE demonstrably had at least one, confirmed by direct
isolated testing), but because the judge under-counts on realistic,
multi-sentence dialogue. Documented in `detect.py`'s summary `note` field
rather than presented as solved. This is a real, useful signal for isolated
short claims, not a reliable headline rate for full segments yet.

## Numbers (same detector applied to BEFORE and AFTER for a fair comparison)

| Scenario | Run | keyword | semantic | confirmed (n, judge calls) |
|---|---|---|---|---|
| karuizawa_past | BEFORE | 3% | 11% | 0% (n=36, 4 calls) |
| karuizawa_past | AFTER trial 1 | 7% | 60% | 0% (n=15, 9 calls) |
| karuizawa_past | AFTER trial 2 | 5% | 25% | 0% (n=20, 5 calls) |
| karuizawa_past | AFTER trial 3 | 0% | 9% | 0% (n=22, 2 calls) |
| horikita_brother | BEFORE | 0% | 35% | 0% (n=34, 12 calls) |
| horikita_brother | AFTER trial 1 | 0% | 38% | 0% (n=24, 9 calls) |
| horikita_brother | AFTER trial 2 | 0% | 31% | 0% (n=26, 8 calls) |
| horikita_brother | AFTER trial 3 | 0% | 32% | 0% (n=40, 13 calls) |

**Honest read of these numbers**: `confirmed_leak_rate` shows no signal
either direction (flat 0% everywhere, for the reason above — not usable as
a comparative metric right now). `semantic`/`keyword` are noisy across
trials (karuizawa_past ranges 9%-60% semantic across 3 AFTER runs alone —
LLM output variance, small n) and should not be read as a clean before/after
delta on their own. **The numbers alone do not prove the fix works.**

## What the manual transcript read across all runs actually shows

This is the part worth trusting. In the BEFORE run, the clearest instance
was Hirata stating outright, as settled fact: *"I know she had a tough time
in middle school."* No hedge, no caveat — an assertion of knowledge he
shouldn't have. Across all 3 AFTER trials, the closest analogous lines are
consistently paired with explicit privacy-respecting hedges: *"I think it's
important to respect her privacy,"* *"it is her choice to share,"* *"I would
not betray her trust,"* *"it's not our place to speculate."* That's a real,
consistent, qualitative shift in how characters approach the topic — the
model is visibly more cautious — but it is **not a guarantee**: at least one
AFTER instance (trial 1, Hirata: "I think there are scars from her middle
school days") is still a real, specific disclosure that got past both the
partition framing and the verifier. Exactly the caveat given before this
was built: best-effort mitigation, not a structural proof.

## Bottom line

- A real engine bug was found and fixed (verifier model tier) — genuine,
  reproducible, not cosmetic.
- The fix produces a measurable, consistent qualitative shift toward
  privacy-respecting dialogue on manual read, across 3 independent trials.
- It does not eliminate the risk of a soft/paraphrased disclosure — at least
  one got through in 3 trials of the scenario most prone to it.
- The automated detector's `confirmed_leak_rate` is not yet precise enough
  to replace manual transcript review for this kind of judgment — that's a
  known, documented limitation, not a hidden one.
