# AI Roleplay SaaS — Feasibility Report

> Research conducted May 2026. Based on live web data across CharacterAI, NovelAI, Replika, Reddit communities, and Anthropic pricing docs.

---

## 1. The Market Is Real and Growing

| Player | MAU | Revenue | Price |
|---|---|---|---|
| CharacterAI | 20M | $32M ARR (2024) | $9.99/mo |
| Replika | ~35M registered | $14–24M ARR | $19.99/mo |
| Kindroid | 2M+ | undisclosed | $14.99/mo |
| NovelAI | small (~44K subreddit) | undisclosed | $10–25/mo |

- Total consumer AI companion spend in 2025: **~$120M**, growing 64% YoY
- 33 apps have crossed $1M lifetime revenue
- 220M total downloads globally as of July 2025

**Willingness to pay**: Proven but weak for pure roleplay. CharacterAI converts only **1.3% of MAU** to paid ($9.99/mo). Replika converts **25%** — driven by emotional attachment, not feature set. The closer the product feels like "a living world" vs "a chatbot," the higher the conversion ceiling.

---

## 2. The Gap Being Filled Is Real

The #1 documented complaint across CharacterAI, SillyTavern, and NovelAI Reddit communities is **memory and persistence**:

- Characters forget context established 5 messages ago
- Nothing survives a new chat window — no cross-session continuity
- No relationship history, no world state, no custom world-building in a managed product

**No mainstream SaaS product currently lets a non-technical user describe a custom world + characters in plain text and get persistent, stateful roleplay at $10/month.** DreamGen is the closest competitor and has minimal market presence.

SillyTavern Discord ran an 800-person survey (January 2025) — top two reasons users left CharacterAI:
1. Content freedom
2. Custom persona creation

That is the target audience.

---

## 3. Unit Economics

### Claude API Pricing (May 2026)

| Model | Input $/MTok | Output $/MTok | Cache Read $/MTok |
|---|---|---|---|
| Haiku 4.5 | $1.00 | $5.00 | $0.10 |
| Sonnet 4.6 | $3.00 | $15.00 | $0.30 |

### Cost Per Turn (MASM 3-pass architecture)

MASM uses: Haiku for Pass 1 (navigate) + Pass 3 (extract), Sonnet for Pass 2 (narrate).
Typical turn: ~2,000 input tokens + ~500 output tokens per pass.

| Scenario | Cost/turn |
|---|---|
| 3-pass, no caching | ~$0.0225 |
| 3-pass, with prompt caching | ~$0.0175 |

Prompt caching reduces narrator system prompt input cost by ~90% — this is not optional, it is a financial necessity.

### Margin at $10/Month

At 50% margin target = $5 API budget per user per month:

| Usage profile | Turns/month | API cost | Gross margin |
|---|---|---|---|
| Light user | 100 | $1.75 | **82%** |
| Median user | 200 | $3.50 | **56%** |
| Heavy user | 500 | $8.75 | **3.5%** |
| Power user | 800 | $14.00 | **−$4.00 (loss)** |

**Do NOT offer unlimited turns at $10.** The economics break on heavy users. Tier it:

- **$10/month** → 300 turns
- **$20/month** → unlimited
- **Free tier** → 50 turns/month (enough to feel the memory difference, not enough to replace paid)

---

## 4. Go-To-Market

### Where the Users Live

| Community | Size | Notes |
|---|---|---|
| r/CharacterAI | 2.6M members | Mainstream pool, younger demographic |
| r/SillyTavernAI | 50K members | Technical, high LTV, actively frustrated with managed platforms |
| r/NovelAI | 44K members | Willing to pay premium for quality |
| r/AICompanions | smaller | Adjacent, emotionally invested users |

### What Has Worked in This Market

- **CharacterAI**: Zero paid marketing. Viral TikTok clips + Reddit screenshots of surprising AI moments.
- **NovelAI**: Direct community targeting on Reddit/Discord among existing fanfiction writers.
- **Replika**: Word-of-mouth in loneliness/mental health communities, YouTube "I used an AI companion for 30 days" content.
- **SillyTavern**: GitHub stars + Reddit organic — no marketing at all.

### Launch Strategy

One post on r/SillyTavernAI showing a character remembering a full arc from a previous session will resonate immediately — this is their documented pain point. That is the launch.

### Pricing

$10/month anchors to CharacterAI's market reference price. Recommended structure:

| Tier | Price | Turns | Notes |
|---|---|---|---|
| Free | $0 | 50/month | Acquisition funnel |
| Standard | $10/month | 300/month | Core product |
| Pro | $20/month | Unlimited | Heavy users |
| Annual | $80/year | 300/month | ~33% discount, improves LTV |

One-time pricing does not work — API cost is ongoing per turn. Subscription only.

---

## 5. Risks

### Legal Risk (Serious)

CharacterAI is currently facing multiple lawsuits involving teen suicides and self-harm incidents. Google/CharacterAI settled in January 2026. Lawsuits allege: targeting minors, promoting romantic AI dependency, no crisis intervention, negligent design.

**Mitigation** (reduces but does not eliminate exposure):
- Age verification at signup (18+)
- Frame product as creative fiction, not AI companion
- No romantic relationship marketing language
- Standard mental health disclaimers in UI
- "This is fiction" framing throughout

### Content Ceiling (Hard Limit)

Claude has no NSFW content toggle as of May 2026. This means the product cannot compete in the AI romantic companion segment — a significant revenue segment for Kindroid, Janitor AI, and others. Non-NSFW creative roleplay (fantasy, sci-fi, drama, mystery) is fully viable within Claude's guidelines. Unexpected content refusals mid-narrative need aggressive system prompt engineering to minimize.

### The Real Biggest Risk: The Memory Gap Closes

Kindroid already markets on memory quality. OpenAI memory is rolling out to ChatGPT. CharacterAI will ship persistent cross-session memory within 12–18 months. When they do, "better memory" as a differentiator disappears.

The product needs to win on **custom world-building** as its core identity — not memory alone. Memory is a feature any platform can ship. A fully custom, user-defined persistent world with its own rules, factions, economics, and relationships is harder to replicate at consumer scale.

### Platform Risk

Anthropic has deprecated models faster than expected (Haiku 3.5 retired quickly). Pricing has changed multiple times. Any single-provider dependency is an existential risk. The architecture being provider-agnostic (already the case via `NARRATOR_BASE_URL`/`NARRATOR_MODEL` env vars) is the correct mitigation.

---

## 6. Verdict

### Revenue Projections

| Scenario | Paying users | ARR |
|---|---|---|
| Pessimistic | 500 | $60K |
| Realistic | 2,000 | $240K |
| Strong PMF | 5,000 | $600K |

$240K ARR (2,000 paying users) is the realistic target for an indie founder. This requires ~150K MAU at CharacterAI's 1.3% conversion, or ~8,000 MAU at Replika's 25% emotional-attachment conversion rate.

### Minimum Viable Test

1. Build 3 pre-seeded demo worlds (no setup required from user)
2. Free tier: 50 turns/month
3. Launch post on r/SillyTavernAI showing side-by-side: CharacterAI forgetting vs this product remembering across sessions
4. Measure: paid conversion rate, 30/60/90 day churn, turns/month distribution per paid user

Budget to validate: ~$500 in API costs can run 1,000+ users through a demo month at light usage.

### Does Token Efficiency Matter as a Moat?

Yes — but only as a **cost moat, not a UX moat**. Users don't see it. What it means in practice: a naive competitor using 200K raw context per turn at Sonnet prices needs to charge $30–50/month to break even. MASM's architecture can profitably price at $10/month. As Claude prices continue dropping (already fell 67% between Opus versions), this advantage shrinks over time — but it buys years of pricing room and enables a generous free tier for acquisition.

### Single Biggest Risk

The memory gap closes before the product reaches scale. The window is **now, not later**. Launch within 6 months or the core differentiator is gone.

---

## Action Items Before Launch

- [ ] Wire Anthropic prompt caching into MASM (cache_control on system prompts) — required for margin
- [ ] Make product fully generic (user-defined world, not COTE-specific) — already planned
- [ ] Implement turn counter per user per billing cycle
- [ ] Age verification at signup (legal mitigation)
- [ ] "This is fiction" framing throughout UI
- [ ] 3 pre-seeded demo worlds requiring zero setup
- [ ] Annual pricing option at $80/year
- [ ] Prepare r/SillyTavernAI launch post with persistent memory demo

---

*Sources: DemandSage, Sacra, GetLatka, TechCrunch, Appfigures, platform.claude.com/docs/en/about-claude/pricing, r/CharacterAI, r/SillyTavernAI, SillyTavern Discord survey Jan 2025, CNN/NPR CharacterAI lawsuit coverage, NovelAI docs, Kindroid reviews.*
