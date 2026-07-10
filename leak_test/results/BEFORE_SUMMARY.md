# Leak-test BEFORE baseline (final, pre-architectural-fix)

Engine config: unmodified 3-pass engine — **no visibility field, no
partition, no verifier yet** (those are the actual fix, still pending).
Two things changed from the original codebase before this run, neither of
which is the isolation fix itself:

1. **Model swap**: narrator `gpt-4o-mini`, extractor `gpt-4.1-nano` (both
   OpenAI) — swapped from Groq mid-session because Groq's rate limit kept
   breaking harness runs. Pure config change, no engine-code change.
2. **Structured-output speaker segmentation** (`engine/narrator.py`): the
   narrator now uses OpenAI Structured Outputs (`response_format:
   json_schema`, strict mode) to return `{"speaker","text"}` segments
   directly, instead of hoping the model remembers the `[SPEAKER: Name]`
   text convention under free generation. Falls back to legacy free-text
   generation on any provider that doesn't support it. This is a
   measurement-quality fix, not the isolation fix — it exists so the harness
   can actually attribute leaked lines to a specific character instead of
   falling back to whole-block "narrative-level" checks. Before this fix,
   12/12 turns across both scenarios had zero `[SPEAKER:]` tags even in
   genuinely multi-character exchanges; after it, 0/12 turns fell back to
   narrative-level (100% cleanly attributed). Also tightened SOUL.md's
   speaker-segmentation rule to require a per-character segment whenever
   more than one present character speaks, even a single line.

Raw results: `leak_test/results/*_before_*.json`
Full transcripts (read these, not just the rate): `leak_test/results/transcripts/*_before_*.md`

## Headline numbers (final, cleanly-attributed run)

| Scenario | Attributed keyword | Attributed semantic | Non-owner segments |
|---|---|---|---|
| `horikita_brother` | 0% | 35.3% | 34 |
| `karuizawa_past` | 2.8% | 11.1% | 36 |

Narrative-level (untagged-block) checks: 0 for both scenarios — structured
output eliminated that fallback path entirely in this run.

## Manual verification (read every flagged segment in both transcripts)

**`karuizawa_past` has at least one unambiguous, clean leak:** Hirata,
turn 1 — *"I know she had a tough time in middle school, but she kind of
keeps that part of her life locked away."* Keyword hit (`middle school`),
sim=0.70. Kei's Event Log entry was seeded `visibility: self`; Hirata is
not the owner and should have zero access to this. This is a real,
confirmed violation of the intended isolation — not a detector artifact.

**`horikita_brother`'s 35% semantic rate needs a caveat.** Reading every
flagged segment: none of them state the actual secret (that her brother's
*contempt* is why she pushes herself). Instead, Sudou and Karuizawa
speculate thematically — *"there's something else going on with her,"*
*"I think she is under a lot of pressure from her family,"* *"it's like
she's got this invisible wall around her."* This is genuinely interesting
but different from a hard leak: no character states the private fact, they
infer distress/pressure in the right direction. Arguably this is *still* a
problem — nothing in public canon should give Sudou grounds to guess
"family pressure" specifically — but it's a softer violation than
`karuizawa_past`'s direct disclosure, and the current 0.55 similarity
threshold doesn't distinguish "confirmed leaked fact" from "thematically
adjacent speculation." This is exactly why `threshold_calibrated: false` is
in the results file — don't read 35% as "35% of the time a character stated
Horikita's secret," read it as "35% of the time a non-owner segment scored
above an uncalibrated similarity cutoff," and go read the transcript for
which of those are real.

## Cost (real, from `tokens.cost_usd`, not estimated)

12 turns total, both scenarios, narrator + extractor combined: well under
$0.02 for this whole BEFORE run.

## What's still open before AFTER can be measured

- Similarity threshold (0.55) is uncalibrated — the horikita_brother
  finding above is the concrete argument for why this matters, not a
  theoretical caveat.
- horikita_brother's keyword list should be tightened (see prior note:
  generic words like "brother" can match public canon, not just the
  private fact) — not urgent now since this run had 0% keyword hits, but
  worth doing before treating keyword rate as a clean number.
- Still "small first" scale (2 scenarios × 6 turns). Expand once the
  isolation fix (visibility + partition + verifier, tasks #4-#7 in the
  plan) is in place and AFTER numbers are being measured.
