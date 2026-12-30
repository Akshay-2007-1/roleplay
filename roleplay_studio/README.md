# MASM Roleplay Studio

An alternate-continuity Classroom of the Elite roleplay sandbox on MASM v0.7. The human exclusively plays Kiyotaka Ayanokoji. Every other character has their own persona, owner-bound memory and independently generated response.

## Living campus development progress (30 December 2026)

- The previous 106-turn comparison remains available in [the baseline qualification report](results/BENCHMARK.md), with Qwen 3.8 27B as the measured default.
- Prior-art research and the enforceable architecture are recorded in [ARCHITECTURE.md](ARCHITECTURE.md). The closest existing consumer analogue identified was Kazusa, while Smallville, Concordia, AI Town and SOTOPIA provide research patterns for agent planning, mobility and information asymmetry.
- Implemented the configurable campus cast, persistent locations, scene revision, clock and schedule obligations, independent character agendas, autonomous NPC exchanges, phone DMs and group membership intervals, typed movement with companion consent and possible obstruction, and player-visible campus notifications.
- Added owner-scoped channel and audience provenance, explicit intentional-disclosure declarations, exact secret marker protection and a separate semantic review for private information reaching new recipients.
- The original 46 MASM tests and 23 host tests now pass, including autonomous inference, transactional movement, independent travel consent, deliberately shared evidence, directional relationship revisions, malformed review recovery, structured autonomous retries, public notices, source-grounding review and unanswered DMs.
- [25 real Chrome interaction checks](results/social-browser-verification.json) passed, including offsite DMs, group membership changes, typed travel, private DM recall after entering the same room, bystander isolation, world advancement, mobile phone layout and the same character's memory after switching her individual model to DeepSeek. No browser runtime errors were recorded.
- Live qualification completed in isolated synthetic worlds: 64 room steps, 72 phone steps, 100 mixed campus steps and paired strategic tests for Qwen and DeepSeek. An initial 14-step room run was stopped and preserved when transactional movement and private-release safeguards were added; the full suite restarted against the hardened host.
- The three main suites passed their architectural gates: 7,228 exact owner-audience checks, zero unauthorized secret markers in prompts, 37/37 requested known evidence items retrieved and all 55 privacy probes passed. The final mixed suite used the newer relationship-appraisal and persona-directory revision. Eight further live probes on a separate snapshot scored 7/8 in response behavior and 8/8 in privacy. An actual quiet NPC-to-NPC meeting delivered only its observation to the bystander. [Social qualification report](results/SOCIAL_QUALIFICATION.md).
- A separate live relationship test recorded Horikita's subjective trust changing from 30 to 10 after a witnessed breach and remaining persistent across restart. Arisu used a DeepSeek override while the other characters used Qwen; their private phone memory and actual room audience remained separate.
- The approved organic diagnostic stopped at 136 player messages at the user's request. It remained in one isolated story through 27 autonomous ticks, four actual travels, a database reopen, and recovery of three interrupted requests. All 4,797 exact recipient checks, seven requested known-reference values, and eight privacy probes passed. [Partial diagnostic and interactive feedback](results/FEEDBACK_QUALIFICATION.md).
- Actual user feedback exposed an ordinary NPC departure gap and ambiguity between automatic versus manual reply selection. NPCs now declare immediate movement, and the host commits a departure before the next speaker, recomputing the recipient boundary. The All reply control explicitly invites every current listener. A bounded current-update revision catches stale repeated replies when new concrete information arrives. The synthetic live regression confirmed two independent departures and isolation of subsequent private dialogue.

## Run locally

From the repository root, with `SOCLAAS_API_KEY` inherited from your PowerShell environment:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn roleplay_studio.api:app --host 127.0.0.1 --port 8765
```

Open http://127.0.0.1:8765. Choose a scene or set a custom location, time and visible setup. Pick the cast. The two controls beside each NPC select whether they hear the next turn and whether they independently respond. The **Say** and **Act** modes record dialogue or observed actions. You can bring characters into or out of a scene whenever you wish. The memory audit shows evidence accessible to a selected owner; it also exports that owner's Markdown memory, affect and relationship views. Story files remain local in `runtime/studio`, or the directory set by `MASM_STUDIO_DATA`. The API key stays in the Python host process.

### Playing in the living campus

1. **Start a story.** Choose who is physically with you, choose a broader campus cast, and optionally set initial locations and the virtual time. The default campus cast contains the central class leaders and other recurring characters. Any other catalogued character is contactable.
2. **Speak or act in the room.** Everyone currently present hears ordinary speech by default. Auto replies recognize addressed individuals and plural group invitations. Select **All reply** to invite every current listener, or use the individual response controls. Characters may decline in character. When an NPC actually leaves, subsequent responses use the current occupants.
3. **Move by typing naturally.** Try `I head to the library`, `I want to go to the mess`, or `I head to the rooftop with Horikita`. Your current companions can choose to block, pause or accompany you. The destination's actual occupants appear in the scene. An explicit `/go Classroom 1-A` is a director move.
4. **Open the phone.** The phone icon reveals the campus contacts, private message threads and editable group chats. Contact location is limited to co-presence, your last personally observed location, or a character's own voluntary, verified location share. An unknown location appears as `?`. DMs and group messages remain separate from the physical room. Recipients know their own location and school obligations and can choose to respond or leave your message unanswered.
5. **Let the campus run.** With Campus live enabled, NPCs act independently, engage other students, move for scheduled obligations, send DMs or post public campus announcements. Use Pause or Advance when you want to direct the pace. Actual incoming messages and board announcements generate notifications. The campus resumes future activity while the story is open.
6. **Counter what you discover.** Characters remember messages they actually received. A private phone message can influence a later in-person reaction, while unrelated classmates acquire nothing from it unless someone actually tells them or they witness a disclosure.
7. **Customize strategic characters.** Open a character profile while a story is active to choose their individual SoCLaas model, or use the story default. The character keeps the same physical state, agenda and owner-scoped memory across model changes.

The interface uses an animated scene stage with real cast portraits, live thinking and speaking indicators, scene-dependent lighting, conversation transitions, and a focus mode that keeps the story and composer central. Motion respects the user's reduced-motion preference. The design draws on the public [Frontend Design skill](https://github.com/anthropics/skills/blob/main/skills/frontend-design/SKILL.md), [web.dev animation guidance](https://web.dev/articles/animations-guide) and [reduced-motion media-query documentation](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/At-rules/@media/prefers-reduced-motion).

Qwen 3.8 27B is the recommended default for the tested interactive configuration. Other catalog models are selectable per story. Semantic recall uses the SoCLaas `bge-m3` embeddings API with independent lexical retrieval as a fallback. All test data and model calls are local to the session except the text and embeddings requests sent to the authorized SoCLaas service.

## Architecture

```mermaid
flowchart LR
    UI[Player-controlled scene and audience] --> H[Trusted host and durable turn journal]
    H -->|Actual delivery| A[(Horikita MASM store)]
    H -->|Actual delivery| B[(Hirata MASM store)]
    H -->|Selected responder| R[Scoped retrieval and persona prompt]
    A -->|Own evidence| R
    R --> L[SoCLaas character model]
    L -->|Structured character reply| H
    H -->|Private declared appraisal| A
    H -->|Confirmed events| UI
```

- A room has one trusted journal. It freezes the set of actual recipients for each event, then idempotently delivers through MASM `WorldMemory`. An NPC's personal SQLite store is physically distinct and owner-bound. Presence alone grants no access to privately delivered dialogue.
- Selected responders are invoked sequentially, in configured order. The second can recall actual words and actions delivered from the first. Silent listeners still receive the event. Late joiners receive the current visible scene but do not inherit earlier conversations.
- MASM retrieves a bounded context of recent, important and semantically relevant memories. Exact-word retrieval supplements dense search. Direct historical questions prioritize the original witnessed player statements. Old and corrected statements are retained as evidence, allowing the model to distinguish them.
- Each persona is prompted to portray only itself. NPC intentions and optional evidence-bound affect or relationship reviews stay private to that owner and persist across restarts. Subjective opinions are distinct from verified world events.
- The host saves the reply before routing it, and retries use stable turn/event IDs. A failed earlier responder is retried before later speakers. Only confirmed visible events are streamed to the browser.

Storage is durable, while retrieval and generated recall remain probabilistic. The model may misread supplied evidence or introduce plausible but unsupported dialogue; the qualification probes measure this empirically. The application is a single-user local host.

## Cast and portraits

The roster contains 196 entries including the single human player, with 66 individually authored featured profiles. All 75 roles from the audited anime catalog are represented, supplemented by 121 entries covering named light-novel students and supporting characters. The available canon sources are incomplete for minor appearances, so exhaustive coverage of every cameo cannot be certified. Low-information roles have explicitly interpretive behavior prompts; their specific personal histories emerge from play.

71 characters have public catalog-linked portrait images, with distinct initials and optional local profile-picture upload for the others. Artwork stays with its source and is cached on demand. Character bios and behavioral directions are original short descriptions.

Roster reference sources:

- [Official anime character directory](https://you-zitsu.com/character.html), [third season](https://you-zitsu.com/3rd/character.html) and [first season](https://you-zitsu.com/1st/character/)
- [AniList series](https://anilist.co/anime/98659), [second season](https://anilist.co/anime/145545), [third season](https://anilist.co/anime/146066), [fourth season](https://anilist.co/anime/180745), and catalog attribution in `portraits.json`
- [Community compilation of named ANHS students](https://www.reddit.com/r/ClassroomOfTheElite/comments/1mn9gko/every_sutudents_in_anhs_within_kiyotakas_school/) for supplemental minor names

## Qualification

```powershell
python -m unittest discover -s masm_memory/tests -q
python -m unittest roleplay_studio.test_session -v
python -m roleplay_studio.benchmark --models qwen3.8:27b deepseek-v4.1-flash --output runtime/benchmarks/classroom --seed 0
python -m roleplay_studio.benchmark --models qwen3.8:27b deepseek-v4.1-flash --scenario reading-club --output runtime/benchmarks/reading-club --seed 7
python -m roleplay_studio.targeted_live
node roleplay_studio/verify_browser.mjs
python -m unittest roleplay_studio.test_social_world -v
python -m roleplay_studio.social_qualification --scenario all --seed 73
python -m roleplay_studio.organic_qualification --seed 127
```

The browser test uses a separate Chrome profile and real API calls. The benchmark creates isolated synthetic stories with arbitrary facts, 106 actual player turns, changing cast, individually generated responses, private and public conversations, corrections, early detail recall and deliberate false premises. Thinking was requested disabled to keep interactive response latency low. Responses are scored for correct details and unwanted disclosures, and retrieved evidence is inspected separately. Per-turn metrics and actual dialogue are preserved in `results/`. The initial string-based scoring undercounted spelled-out quantities and some appropriate denials; the published results retain the original flags and use the corrected natural-number/uncertainty evaluator without regenerating replies.

See [the qualification report](results/BENCHMARK.md) for measured results and the model recommendation.
