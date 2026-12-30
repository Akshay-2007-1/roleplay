# A living campus with recipient-scoped MASM memory

The design aims for social freedom in an ongoing world. Ayanokoji remains the only human-controlled character; enrolled NPCs have persistent agendas, a location, obligations, individual memories and the freedom to make independent choices.

## Prior art and what this project can establish

The concept has significant precedents. The most promising claim is that this implementation can measure **causal, recipient-scoped long-term recall and information transfer across physical scenes and private phone channels**. This is a qualification objective, not a claim to have invented autonomous social simulation.

| Project or research | Relevant mechanism | Pattern applied here |
|---|---|---|
| [Generative Agents (Smallville)](https://arxiv.org/abs/2304.03442) | Memory, reflection and planning in a social environment | Durable personal evidence and independent plans |
| [Kazusa](https://github.com/f1yingbanana/kazusa) | Consumer-facing multi-character chat, DMs, groups, schedules and map travel | Comparison point for a complete roleplay experience; its published results are project-reported |
| [Concordia Island](https://github.com/google-deepmind/concordia/blob/main/examples/concordia_island/README.md) | Autonomous residents, discrete locations and observations | Physical presence is a host-controlled observation boundary |
| [AI Town](https://github.com/a16z-infra/ai-town/blob/main/ARCHITECTURE.md) | Game loop, asynchronous decisions and stale-operation handling | Separate inference from authoritative event commit |
| [SOTOPIA-TOM](https://arxiv.org/abs/2605.02307) | Information asymmetry, broadcast and private messages | Test recipients, disclosure and social decisions separately |
| [LIFELONG-SOTOPIA](https://arxiv.org/abs/2506.12666) | Long-horizon character behavior and goals | Measure evolving goals and reproducible long-range recall |
| [Matrix history visibility](https://spec.matrix.org/v1.16/client-server-api/#room-history-visibility) | Event-time group membership and joined history | New members receive subsequent messages; earlier receipts stay immutable |

## Authoritative world state

```mermaid
flowchart TB
    P[Player room chat or phone] --> H[Trusted session host]
    W[Campus clock and NPC agendas] --> S[Autonomous scheduler]
    S --> C[Owner-scoped character inference]
    C --> H
    H --> L[(Locations and scene revision)]
    H --> G[(Phone membership intervals)]
    H --> V[Recipient validation and disclosure review]
    V --> J[(Durable event journal)]
    J --> A[(Arisu owner MASM)]
    J --> B[(Ryuen owner MASM)]
    J --> N[(Other actual recipients)]
    J --> F[Player-visible feed and phone inbox]
    A --> C
    B --> C
```

### Physical space and movement

- A story starts with a selected campus cast, initial locations and a clock. The actual player scene is a location plus its visible occupants. Unknown NPC locations are distinct from physical rooms and never create encounters by themselves.
- An ordinary campus movement advances the player to a named venue. Explicit companions decide independently whether to join. NPCs can request a pause or perform an observable obstruction; the host leaves the player at the original location if movement was stopped. A `/go` director command explicitly moves the player. Ambiguous movement language is classified in a structured host-only call, with a conservative fallback to ordinary roleplay.
- Autonomous NPCs can depart for a class, lunch, dormitory or chosen personal activity. An arrival/departure observation and updated cast are ordered within the host lock. Scene revisions prevent stale room controls from writing messages to a character who already left.
- The clock advances with actual player turns and autonomous ticks. Basic class and meal blocks are scheduling obligations and prompts for action. Characters retain the ability to choose a detour or decline.

### Channels and information transfer

| Channel | Actual recipients |
|---|---|
| Room dialogue or action | Current occupants, or the selected in-room witnesses for a whisper |
| Phone DM | Exactly the sender and one remote contact |
| Phone group | Membership at the instant the message is committed |
| Private NPC exchange | The independently interacting NPCs, at a verified quiet location or via a remote message |
| Public campus board | Actual enrolled campus subscribers, including the player |
| Solo deliberation | Its owner, with no other recipient |

Every event is saved with a stable ID and an immutable audience before MASM delivery. Rooms and phone groups are separate. Group membership changes are recorded as distinct observations, and no group member receives pre-join messages. Player history and notifications contain actual player receipts only. The phone directory shows co-presence, last personally observable locations, verified location statements voluntarily shared by their owner, or `?`.

Ordinary foreground responses may also declare the acting character's immediate departure. The host commits that individual's location and updates room occupancy using a stable movement ID. Later speakers in the same turn use the current intersection of the original listeners with actual occupants. The triggering player message retains its original audience. If inference is interrupted after a departure, a retry reuses the committed movement and original reply audience without granting new receipts.

If two NPCs hold a quiet private exchange at a populated venue, the host can create a distinct observed-meeting event for actual co-located bystanders. A witness can remember meeting participants and location without acquiring the words or secrets exchanged. Their later decision to report the observed encounter creates a new attributed receipt for whoever actually receives that report.

Private facts remain in their owner's store and the retrieval context identifies the original source channel, sender and actual recipients. The model may use a remembered private agreement as motivation for a gesture, tactical decision or changed attitude. To deliberately disclose a private detail beyond its original audience, the model must explicitly cite its own source and reason. An exact-identifier check plus a separate owner-scoped semantic review checks candidate visible responses for undeclared releases. A withheld response does not become a shared memory. A declared release produces actual new receipt evidence for only the new recipients. Natural-language reviewer accuracy is an empirical property and is tested separately from the hard routing boundary.

Explicit historical questions receive an additional owner-scoped check for unsupported prior-event claims or denial despite available evidence. The reviewer uses journal sequence and canonical identity aliases to distinguish chronology and given-name/surname references. If needed, the character has one opportunity to revise using the original personal evidence. When a reply mixes permitted and confidential content, the host offers one bounded revision followed by the same privacy guard; an ordinary gesture or acknowledgment can communicate a relationship without describing the private source. A deliberately declared bluff remains possible, and its private reason is stored with the owner's intention. Dialogue is attributed evidence of a statement, while its underlying claim remains unverified until separately observed.

### Autonomous decisions

The scheduler chooses an eligible character and opportunity, prepares a prompt with only that character's personal evidence, releases the room lock for inference, then validates the selected delivery channel and physical state. It records the structured response before routing any event. A single per-story job prevents duplicated autonomous ticks. Durable world-tick and reply IDs support replay after interruption. The scheduler can arrange a private exchange between NPCs, give their interlocutor a separate response, publish a campus notice, send a direct message, or allow an ordinary solo activity.

Arisu's agenda emphasizes intellectual leverage, factional strategy and precise challenges. Ryuen favors intimidation, pressure, risk and practical bargains. Horikita, Ichinose, Kushida, Hashimoto and other NPCs have their own distinct ambitions. MASM deliberation, affect and relationship reviews preserve subjective changes with actual evidence. Neither character can acquire another agent's private perspective by accessing a shared transcript.

For significant interpersonal events, a private appraisal can establish, revise or hold an owner-specific relationship dimension with cited actual evidence. The current appraisal is available to future character prompts independently of dialogue. Character-specific model overrides also preserve the underlying memory store, goals and location. No model name is part of a character's memory identity.

Autonomous activity runs while the browser has an active story and sends campus pulses. It pauses when disabled; reopening a story resumes future ticks without inventing a backlog of events while the application was closed.

## Qualification gates

The 500-turn organic run requires the user's separate approval after this architecture is qualified. Preliminary live scenarios cover physical movements and late arrival, long phone conversations across overlapping groups and evolving membership, and mixed autonomous/physical/phone interactions with intentional disclosures and private signals. The qualification measures routing agreement, unauthorized canaries in actual NPC prompts, actual recipient recall, withheld outputs and deliberate transfer, movement correctness, independent model decisions, persona and latency. Raw synthetic transcripts and model responses are retained for review.

The core design represents durable literal events and retrieves evidence by relevance, recency, lexical and semantic matching, source attribution and personal agenda. Full chat transcripts are not simply appended to every model request. The selected model can still misinterpret correctly retrieved evidence; grading retrieval and rendered behavior separately exposes that distinction.
