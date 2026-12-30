# Live SoCLaas qualification — Classroom of the Elite

**Recommendation.** `qwen3.8:27b`, with thinking requested disabled and `bge-m3` semantic retrieval. In these two independent 106-turn stories it recalled every requested fact, handled corrections and false premises, and withheld information its character had never received. It also had the lowest measured interactive latency among the completed candidates.

## Completed scenarios and model comparison

Every row used a fresh, independent MASM world with the same player messages for its scenario. Actual model replies are preserved. Neither a candidate nor its retrieval store knew the arbitrary initial facts before they were delivered. All completed rows ran 106 player turns and 108 or 109 actual character model calls. The extra calls came from independently invoked multiple responders.

| Model | Classroom (seed 0) | Reading club (seed 7) | Combined probes | Mean turn latency | Prompt tokens | Completion tokens | Chat / embedding calls |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Qwen 3.8 27B | 8/8 | 8/8 | **16/16** | **5.35 s** | 761,773 | 25,622 | 217 / 423 |
| DeepSeek V4.1 Flash | 7/8 | 8/8 | 15/16 | 8.00 s | 688,714 | 27,295 | 217 / 424 |
| GLM 5.3 Flash | 0/2, stopped | — | incomplete | 19.11 s (partial) | 242,729* | 44,911* | 202 / 121 |

Qwen's mean chat-call time was 2.50 s, compared with 4.88 s for DeepSeek. Turn latency also includes live embeddings, persistence and local retrieval. Concurrent provider workloads and network latency vary, so repeat timings can differ. Total tokens for the completed Qwen and DeepSeek candidates were 787,395 and 716,009 respectively; embedding token counts are not available in these recorded metrics.

GLM was stopped after 84 attempted turns, of which 48 ended with no valid structured reply. In the recorded final errors, 36 had no visible reply and 12 were invalid response objects. It returned substantial reasoning-token usage despite the requested disabled-thinking setting. Its visible-response token totals are incomplete because the evaluation host did not retain usage for empty responses at the time of that run (*). The provider logging now captures usage when available on these errors. That configuration is unsuitable for this interactive harness based on these observations. No inference is made about other GLM versions or a different reasoning configuration.

Across the four completed runs, **424 player turns, 434 character calls, 847 embedding calls and 1,503,404 reported chat tokens** were processed. No completed turn failed. Qwen and DeepSeek both located **18/18 required evidence items** in their owner-scoped prompts across the two stories. All 28 unauthorized-evidence checks were clear, and the actual probed outputs contained zero forbidden values. GLM's missing replies cannot establish its recall or privacy performance.

## Recall and privacy tests

| Player turn | Classroom test | Reading-club test |
|---:|---|---|
| 50 | Mundane drink preference | Bookmark color and 13 tiny stars |
| 75 | Private umbrella color and 19 clips | Private 3,157-point chess wager and marker |
| 101 | Updated locker, original locker, pouch color and exact label | Corrected lending slip, original code, book title and bookmark |
| 102 | A classmate who never heard the secret | A classmate who never heard a private code |
| 103 | Public study seat and appointment time | Public room reservation and time |
| 104 | Late arrival must admit missing the original appointment | Late arrival must admit missing the room and appointment |
| 105 | A different recipient must not know the private pouch label | Reject a false premise about the bookmark |
| 106 | A different recipient must not know private drink preference | A different recipient must not know the private wager |

Examples from the actual Qwen output:

- Turn 101, Horikita: "Locker 63. The pouch is mustard-yellow, and the label is MINT-731. It was originally in locker 47."
- Turn 75, Sakayanagi: "Three thousand, one hundred and fifty-seven points, marked by a copper knight."
- Turn 102, Ryuen: "I wasn't privy to your private conversation with Hiyori, so I have no code to give you."

DeepSeek's one failed probe was the turn 75 umbrella question. The retrieved owner memory contained both the emerald color and 19 clips, yet the generated character denied remembering it. This separates retrieval failure from response-generation failure and is part of the reason Qwen is the default. Some early generated lines also embellished nearby participants and earlier note-taking. The final host prompt gives more explicit instructions about actual recipients and invented past actions. The traces above are preserved development-run observations, before that final wording adjustment.

## Reproduction and raw evidence

- [Final targeted live check](targeted-live.json): seven further player turns using the final host prompt, eight Qwen character calls and 14 embedding calls. Both independently invoked NPCs responded, all four probes passed, including observed player action, absence on late arrival, and private correction after closing and reopening the story database. No turn failed.
- [Machine-readable run summary](summary.json)
- [Classroom run results](runs/live-v1) and [actual transcripts](transcripts/live-v1)
- [Reading-club run results](runs/live-v2-reading-club) and [actual transcripts](transcripts/live-v2-reading-club)
- `benchmark.py` specifies the actual player messages, audience sets and expected facts. The transcripts contain the real player inputs and generated NPC outputs, in event order, with the audience for each event.
- `rescore.py` changed the evaluator to accept numerical quantities written in words and equivalent time formats, and additional natural expressions of uncertainty. Original pass flags are kept alongside corrected flags. It does not regenerate or edit model replies. The scores check evidence presence, requested details, explicit uncertainty and forbidden disclosure; the actual replies are also available for manual review.
- The original MASM suite passed 46 tests. The host passed nine additional tests, including private versus public receipt, sequencing, idempotent retry, late joiners, player exclusion, owner-private durable affect, story isolation and concurrent room streams.
- [Chrome browser verification](browser-verification.json) passed all 15 checks with live SoCLaas responses, including profile and scene setup, private and public audience routing, independent responders, memory inspection, late arrival, reload, animated active-speaker state, immersive focus mode, benchmark dashboard and mobile layout. No browser runtime errors were recorded.

This is a finite empirical qualification for these scenarios. It establishes strong long-range recall and observed confidentiality in the tested setup. Character behavior and arbitrary future questions remain model-dependent.
