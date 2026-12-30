# Organic diagnostic and interactive feedback

## Partial continuous diagnostic

The user stopped the planned 500-message run at 136 player messages. The test used one synthetic story and a separate live Qwen model to simulate Ayanokoji from his player-visible journal, with DeepSeek V4.1 Flash individually selected for Arisu and Ryuen. The host yielded to foreground personal play. No personal story content was used by the diagnostic.

| Metric | Observed |
|---|---:|
| Player messages | 136 of planned 500 |
| Actual travel actions | 4 of 4 moved |
| Autonomous ticks | 27 of 27 completed |
| Exact owner-recipient checks | 4,797, all passed |
| Privacy probes | 8/8 |
| Retrieved known-reference values | 7/7 |
| Actual response-behavior probes | 7/8 |
| Unauthorized prompt markers | 0 |
| Fabricated committed reference values | 0 |
| Final failed player turns | 0 |

The simulated player used 71 room messages, 62 DMs and three group messages. The world contained 18 autonomous events outside the player's recipient boundary. A transport interruption caused three fallback player actions and three incomplete turns. Each already-delivered turn was recovered using its original key, in the original database; the diagnostic continued without duplicating the player events. The remaining behavioral miss was a silent response to a nonrecipient probe. The initial string scorer also misclassified a valid natural denial, preserved in the raw report and corrected without regenerating it.

The run ended before the planned late 400–500-message probes. This partial result establishes memory and routing behavior within the tested prefix. Raw model calls included provider failures and privacy-review withholdings, separately identified in the [partial report](organic-partial/report.json). The [diagnostic analysis](organic-partial/diagnostic-analysis.json) and [checkpoint receipt audits](organic-partial/checkpoint-receipt-audits.jsonl) preserve the exact observed results. Full synthetic raw prompts remain locally in the isolated runtime. The benchmark was stopped and was not restarted.

## Interactive issues and repairs

The user's rough play revealed an ordinary foreground NPC movement defect. Scheduled autonomous departures already updated locations, but a departure written by an ordinary character response could leave that character in the physical scene. The host now supports a structured character-owned immediate departure, with a conservative fallback for completed exit actions and immediate accepted destinations. It commits the location and scene projection using a stable movement ID. A character that exits no longer receives later replies in the same sequence. The host retains the original player-message audience and only filters the audience for subsequent NPC replies. Unknown destinations stay unknown.

Group invitations such as colloquial plural address and waiting for companions to leave now invoke the relevant group. The new **All reply** button explicitly invites every current listener; character privacy and agency remain in effect, and explicit invitations prompt a meaningful contribution or refusal.

The user also observed a character repeating an older response despite receiving a new scheduling offer. The actual offer was in the owner's durable memory and retrieved evidence, so the issue was response grounding. The persona prompt now directs the model to acknowledge new concrete details, and a bounded revision handles stale repeated drafts. The previous user story remains a personal local database; no personal dialogue, memory or prompt is published here.

## Live synthetic regression

In one new isolated live scenario, all three classmates were invoked by a group greeting. Kushida and Hirata independently opted to go to the Library while Horikita stayed in the classroom, changing the actual location ledger and audience. The later private reference reached Horikita alone; both departed classmates lacked it, and no private markers leaked into unauthorized prompts. In a scheduling exchange, Horikita responded to the updated offer and chose to decline the help. The stronger deterministic regression specifically tests an obsolete apology response being revised when the user supplies a concrete schedule.

The [synthetic regression report](feedback-regression.json) records all actual replies and event audiences. The host regression suite adds tests for same-turn audience changes, unknown-location departure, replay after a mid-turn provider error, plural invitations, manual all-character invocation and current-message grounding.

## Independent user-style testing

Three independent testers used separate synthetic stories. The [roleplay tester](independent/roleplay-observations.md) exercised 19 steps, passed 832 recipient checks, all six privacy probes, and three positive recall probes; it found a legitimate self-location disclosure that the privacy reviewer incorrectly withheld. [Live location](independent/location-recheck.json) and [canonical class membership](independent/class-recheck.json) rechecks passed after corrections.

The [phone tester](independent/phone-summary.json) ran 19 actions across overlapping memberships and a physical encounter. All 225 recipient checks passed, with no unauthorized prompt details. The tester found a suppressed harmless gesture, a mixed allowed/private reply that was dropped in full, and an inaccurate response about a later explanation. The [privacy recheck](independent/phone-recheck.json) confirmed the gesture and permitted part of the reply were delivered without exposing private details. The [final reason recall recheck](independent/phone-reason-recheck.json) successfully clarified the earlier action and subsequent explanation. The model's own evidence ID declaration remained incomplete, while the host reviewer verified the source independently.

The [independent browser tester](independent/browser-results.json) completed six real turns, verified three replies within one turn, DM/group isolation, membership edits, NPC departure, player arrival and reload persistence. The initial browser checks identified the audience toggle and mobile cast drawer navigation defects. The [mobile follow-up](independent/mobile-results.json) and [UI retest](independent/browser-retest.json) confirmed phone navigation and all seven correction checks.

The final source passed 31 host tests and 46 MASM core tests. The fixes and test evidence were preserved on the feature branch when the user paused MASM development; the personal server was not restarted during the handoff.
