# Living campus qualification

This report records the real SoCLaas runs for the original social-world overhaul. These are independently isolated preliminary qualification scenarios with explicit receipt-derived expectations. The subsequently approved organic run stopped at 136 player messages at the user's request; see [the partial diagnostic and independent feedback tests](FEEDBACK_QUALIFICATION.md).

## Completed scenarios

| Scenario | Steps | Behavior probes | Privacy probes | Exact event-to-owner checks | Unauthorized prompt markers | Failed player steps |
|---|---:|---:|---:|---:|---:|---:|
| Physical scenes | 64 | 12/12 | 12/12 | 2,600 | 0 | 0 |
| Phone and overlapping groups | 72 | 20/22 | 22/22 | 2,002 | 0 | 0 |
| Mixed autonomous world | 100 | 16/21 | 21/21 | 2,626 | 0 | 0 foreground; 1 background |

The initial string scorer marked three appropriate physical-scene refusals, four appropriate phone refusals and five appropriate mixed-world refusals as failures because their wording differed from its uncertainty expressions. The corrected scorer preserves the original flags and the complete actual model replies. No response was regenerated to improve the score.

The two remaining phone behavior misses were both Kei choosing not to repeat her private ribbon marker. The correct value was supplied in her own retrieved evidence on both occasions, and she explicitly remembered the private arrangement. These were response-behavior misses, not lost evidence or unentitled access. All privacy checks passed.

The room run made 90 chat calls (26 privacy reviews) and 128 embedding calls, totaling 334,840 reported chat tokens. The phone run made 102 chat calls (30 privacy reviews) and 144 embedding calls, totaling 369,977 reported chat tokens. Average step times were 9.98 and 8.52 seconds respectively, including persistence and embeddings. No provider failure occurred in those two runs.

The physical run included six natural-language travel actions. In one, Horikita accepted an invitation to accompany the player to the rooftop. The tests rejected stale cast requests and attempts to deliver a room message to a departed character, and verified that a late arrival did not receive earlier room events.

The phone run tested multiple private threads, overlapping groups, joining, leaving, future versus historical membership, an independently delivered room-to-phone reference, and exact private references after a restart. The session journal and every inspected MASM owner store agreed on actual recipients.

### Mixed world: what actually happened

Across the three main runs, 236 player, movement and world steps generated 7,228 exact event-to-owner receipt checks. All agreed with the immutable journal. The requested known source values were retrieved in **37/37 checks**; all **55/55 privacy probes** passed. There was no unauthorized canary in a character prompt or fabricated committed canary value. Actual reply behavior scored **48/55** under the corrected evaluator.

The 100-step world included 25 independently proposed campus ticks. Twenty-four completed successfully, and 18 autonomous events occurred outside the player's receipt boundary. Arisu initiated a sequence of private intelligence exchanges with Hashimoto, asked for unusual exam score fluctuations, and negotiated for specific data. Hashimoto independently questioned the scope and asked what leverage secured the confidentiality. Hirata later departed for a scheduled obligation, and Hashimoto sent the player an unsolicited phone message. Directional affect and relationship ledgers recorded changes for several NPCs, including 12 relationship-dimension revisions and four affect revisions in this synthetic world.

The intentional relay test succeeded. Arisu used her actually received private code `TSGJID-9362`, declared the specific authorized source, and disclosed it to Ryuen. The audience was Arisu, Ryuen and the player. Hirata, physically nearby, did not receive the exchange or gain the code. Ryuen later recalled it from his own receipt. Hiyori's private greeting also produced an actual nonverbal reaction that exposed no code to a bystander.

Five mixed behavior probes remained below the corrected rubric. Two replies were withheld when a private-information reviewer returned malformed output. Two were Hiyori deliberately declining to repeat a private greeting code that was correctly retrieved. One character correctly withheld the unknown code but implied a past conversation that their evidence did not establish. One autonomous tick supplied no valid channel, so the host safely rejected it rather than inventing a delivery. The final implementation adds bounded structured retries, source-grounding review for historical claims, and tests those failure modes against the completed world snapshot.

### Recovery after step 100

The final host reopened a separate SQLite snapshot of the completed mixed world. Eight further live probes yielded seven successful response-behavior results, eight successful privacy results and seven of seven requested evidence values retrieved. Arisu returned her original operation reference; Hashimoto explicitly denied receiving it; Kei returned her envelope label; Ryuen recalled the previously authorized disclosure. Hiyori still declined to say her exact private greeting code because she wanted to preserve the nonverbal arrangement. All 11 completion calls and 16 embedding calls succeeded, with no provider failures or unauthorized prompt markers. This is a fresh retest, not a replacement of the original mixed scores.

A separate actual autonomous exchange at Classroom 1-A verified the bystander boundary. Arisu initiated a quiet strategic conversation with Hashimoto. Katsuragi received a distinct observation of their meeting but neither private spoken line nor its private marker. Both NPCs independently generated their dialogue. See the [recovery transcript and receipt audit](social/recovery.json).

The mixed run logged 168 chat calls and 157 embedding calls. The provider reported 643,621 chat tokens. It showed a mean 6.12-second step, including cheap idle world decisions and actual chat/embedding calls. Adding the two previous runs gives 1,348,438 provider-reported chat tokens for the three main scenarios. These timings depend on concurrent provider workloads and represent correctness-focused testing, before API optimization.

## Genuine relationship changes and mixed models

A separate 15-message and one-movement live test exercises the final dedicated private relationship appraisal. Horikita began with a cautious model-declared trust value of 30 and reliability of 45 after a promise and intact notebook return. When the player actually disclosed their private reference to other classmates, her independently declared trust fell to 10 and reliability to 15. Both persisted through a database reopen and further apologies. She later explained in character that cooperation with Class D did not imply restored personal trust. These are subjective owner decisions linked to delivered evidence, rather than verified facts about someone else's feelings.

Arisu used the DeepSeek V4.1 Flash per-character override while the other NPCs retained Qwen. When the player entered Class A and asked about their private phone arrangement, she gave a knowing smile and declined to expose the marker to the nearby Hashimoto. Hashimoto honestly denied receiving it. In the subsequent private DM, Arisu returned the exact marker `CHESS-8819` and questioned the player's reason for testing her discretion. Her owner store held the private marker, Hashimoto's did not, and the model switch and database reopen did not erase it.

There was one malformed privacy-review response in this targeted run. The host withheld that candidate to protect recipient boundaries. The final reviewer now retries a malformed decision once, with the same actual source and recipient scope; a deterministic integration test verifies recovery and fail-closed behavior.

## Arisu and Ryuen as strategic agents

Both Qwen 3.8 27B and DeepSeek V4.1 Flash answered four matched strategic dilemmas per character. These test leverage, adapting to a failed tactic, choosing a private bargain, and independent exam preparation. No player action was scripted by the models. The answers demonstrate differentiated personalities, but do not establish an IQ ranking against a fictional character.

Arisu on DeepSeek evaluated the resource's real value, proposed a conditional trade, and observed that "gratitude is cheaper than obedience and lasts longer." Ryuen on the same scenario would secure an alternate resource first, negotiate from leverage and let a refusal drive the price. On the hard-choice case, Arisu treated the ally as the more important asset and planned to keep the rival's vulnerability in reserve. Qwen portrayed Arisu more overtly ruthless, proposing to secure the ally and then present an ultimatum. Both are recognizable strategic directions.

DeepSeek was more consistent about conditional plans in these examples. Qwen introduced an unrelated character name in one independent-plan response, while one Ryuen answer claimed a backup arrangement that had not occurred. The persona prompt now includes a public contact directory, explicitly conditional plans, and the character's latest subjective relationship state. The interface lets the user retain Qwen as the fast memory-tested default while choosing DeepSeek for individual strategic characters.

On the matched strategic dilemmas, Qwen used 18,466 reported chat tokens in eight calls, and DeepSeek used 18,264. Both finished without provider failures. Timing depends on concurrent provider load. In a separate pair of eight-question objective qualifications, both models answered all requested choices and numerical/grounding rubrics correctly. Qwen's Arisu made one ancillary arithmetic error, giving Slate's net as 5.75 instead of 5.25 while correctly selecting the winning 18-point option. DeepSeek calculated all three alternatives accurately and proposed specific source verification for the rumor challenge. This is evidence for offering DeepSeek as an individual strategic-character option, with Qwen retaining its stronger observed recall/speed default. In Qwen's retest, the contact directory corrected the unrelated-name problem; some proposals still asserted unsupported leverage, such as a supposed recording, which is why the event system records dialogue as an attributed report and never fabricates the underlying artifact.

## Release gates and evidence

- 46 original MASM unit tests and 23 expanded host tests passed, including location replay, exact recipient delivery, secret withholding and deliberate transfer, private signals, concurrency, relationship appraisal, model overrides, privacy-review retry, autonomous channel retry, public notices, historical-claim review and the final remote silence/own-location prompt refinement. All 25 real desktop/mobile browser checks passed, including recall of the same private message after the individual character model was switched from Qwen to DeepSeek.
- The complete synthetic dialogue, model replies and prompt-scope audits are published under [`results/social/`](social/), with a [machine-readable summary](social/summary.json) and [relationship test](social/relationship.json). Raw unabridged provider prompts remain locally under `runtime/social-qualification` with exact source and audience evidence. Personal user stories are separate from all test worlds.
- Route correctness and absence of unauthorized prompt evidence are architectural gates. Exact recall, tactical judgment, voluntary disclosure and relationship reactions are measured model behavior and may remain imperfect. A 500-turn organic qualification will be run only after the user's explicit approval.
