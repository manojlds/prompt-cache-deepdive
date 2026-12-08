# Prompt caching: provider facts (checked 2026-12-05)

Every fact below was read from the page linked next to it on 2026-12-05. **[UNCONFIRMED]** marks a claim I could not find on a primary source. **[CHANGED]** marks an older, widely quoted claim that the current docs no longer state.

---

## 1. OpenAI

Main guide: https://developers.openai.com/api/docs/guides/prompt-caching (platform.openai.com/docs/guides/prompt-caching now returns a 301 redirect to it.) All facts in this section come from that page unless a different URL is given.

The docs now split models into two generations: **GPT-5.6 and later** (new explicit/implicit breakpoint model with write pricing) and **earlier models** (the classic automatic cache).

**Basics**
- Caching is on by default for supported models. Reads are "discounted up to 95%". The cache stores KV tensors, not the tokens themselves.
- What can be in a cacheable prefix: "OpenAI-provided instructions, developer messages, tool definitions, and conversation history containing text, images, documents, and supported audio". Settings that change the prefix: `model`, `tools` (names, descriptions, schemas, ordering), `parallel_tool_calls`, `text.format` (Structured Outputs), `reasoning.effort`, `text.verbosity`, and `context_management` (compaction).
  - On supported GPT-6+ models you can append a format update so the original schema stays in the prefix.
  - On supported models a `configuration_update` input item changes reasoning effort without rewriting the prefix.

**Minimum length and 128-token granularity**
- The minimum is 1,024 visible input tokens on GPT-5.6+. On earlier models it "varies by request settings" (tools, images, output schemas, reasoning effort, verbosity). Hidden OpenAI system tokens do not count toward the minimum.
- **[CHANGED]** The old rule "cache hits in 128-token increments" now applies only to earlier models. For them, reported `cached_tokens` = last matched breakpoint − hidden system tokens, "rounding down to the nearest multiple of 128". GPT-5.6+ reports the exact eligible boundary.
- Implicit breakpoints on earlier models: GPT-5.5 and GPT-5.5 Pro space them "at regular 2,048-token intervals". Other earlier models use "regular, model-dependent intervals".

**Routing**
- "Cached states live on individual machines, where traffic above 15 requests per minute can lead to overflow routing."
- Routing depends on three things: machine load; "a hash of the initial tokens after the hidden OpenAI content, including tool definitions when present. **The number of tokens hashed varies by model.**"; and the optional `prompt_cache_key`.
- **[CHANGED / UNCONFIRMED]** The current guide no longer states the older "hash of the first ~256 tokens" figure.
- Caches are not shared across organizations or across regional processing boundaries.

**`prompt_cache_key`**
- Before GPT-5.6, use a stable key for requests that share a prefix. "For busy groups, aim for about 15 requests per minute in total across all prefixes using each key." Split higher volume across several keys using a deterministic mapping. "Keys influence routing; they do not pin requests to a machine or guarantee a cache hit."
- On GPT-5.6+, OpenAI routes automatically. The key is then optional and serves "separate cache accounting for customers, users, or workspaces". It also "helps prevent cache-hit probing across customers".

**Retention**

Earlier models use `prompt_cache_retention`:
- `in_memory`: "around 5 to 10 minutes of inactivity, up to one hour".
- `24h`: "typically keeps entries available for around 30 minutes and can retain them for up to 24 hours".
- Models that support `24h`: gpt-5.5, gpt-5.5-pro, gpt-5.4, gpt-5.2, gpt-5.1-codex-max, gpt-5.1, gpt-5.1-codex, gpt-5.1-codex-mini, gpt-5.1-chat-latest, gpt-5, gpt-5-codex, gpt-4.1. GPT-5.5 / 5.5 Pro support `"24h"` only.
- Default: `24h` for organizations without Zero Data Retention (ZDR), `in_memory` for organizations with ZDR.

GPT-5.6+ uses `prompt_cache_options.ttl` (Responses API):
- `"30m"` (default) is a 30-minute *minimum* lifetime, written at 1.25× input.
- `"12h"` is a 12-hour minimum, written at 2.5× input.
- Read price is the same for both lifetimes. `prompt_cache_breakpoint.ttl` overrides the TTL for one breakpoint.
- "A 30-minute read refreshes coverage to at least 30 minutes after that read". It "does not restart a 12-hour clock".

General:
- Manual cache clearing is not available.
- Cached tokens **do** count toward TPM rate limits.
- The data-retention section says: "All prompt caching features are compatible with Zero Data Retention (ZDR)". Tensors may be stored as encrypted state in GPU-local storage, "maximum retention period of 24 hours".

**Pricing / write premium**
- Earlier models: "No additional cache-write charge". The cached-input rate depends on the model.
- GPT-5.6+:
  - Writes are 1.25× (30m) or 2.5× (12h). These are total rates, "not an additive fee".
  - Reads are 0.1× on most models, and 0.05× on GPT-6.2 Astra, GPT-6.2 Sol, GPT-6.1 Sol and GPT-6.1 Terra.
  - Worked example from the docs: one write plus nine full reads = 2.15×, versus 10× uncached.
- Price examples (per 1M tokens, standard tier), from https://developers.openai.com/api/docs/pricing:

| Model | Input | Cached input | 30m write | 12h write |
|---|---|---|---|---|
| gpt-5 / gpt-5.1 | $1.25 | $0.125 | n/a | n/a |
| gpt-5.2 | $1.75 | $0.175 | n/a | n/a |
| gpt-5.4 | $2.50 | $0.25 | n/a | n/a |
| gpt-5.5 | $5.00 | $0.50 | n/a | n/a |
| gpt-5.6-sol | $5.00 | $0.50 | $6.25 | $12.50 |
| gpt-6.2-sol | $2.00 | $0.10 | $2.50 | $5.00 |
| gpt-4.1 | $2.00 | $0.50 (75% off) | n/a | n/a |

  The gpt-5.x family is a flat 90% discount. Pro models list no cached price.

**Explicit caching (new, GPT-5.6+)**
- Turn it on with `prompt_cache_options.mode: "explicit"` plus `prompt_cache_breakpoint: {"mode":"explicit"}` on content blocks. Each request can make up to 4 cache writes.
- With explicit mode and no breakpoints marked, nothing is cached. Content after the last breakpoint is billed at the uncached rate with no write charge.
- Implicit mode puts a breakpoint at the end of the latest eligible message: a user message, the last tool response in a group, or the last developer message in the initial group. That breakpoint uses one of the 4 write slots.
- Lookup boundaries:
  - Explicit-only mode: the first 2 and latest 50 explicit breakpoints.
  - Implicit mode: those, plus the implicit breakpoint, up to 20 earlier eligible message endings, and the end of the initial developer block.
- Top-level `instructions` cannot hold a breakpoint. From GPT-6.2, `instructions` are appended *after* `input`, billed uncached on every request, and "do not carry over with `previous_response_id`". Put reusable text in a developer message at the start of `input` instead.
- Prewarm: `prompt_cache_options.prewarm: true` writes the cache without generating output. It is billed at the write rate.
- Gotchas the docs list:
  - Extending a message (A becomes A+B) loses the boundary after A.
  - Switching from implicit to explicit-only can miss the earlier implicit write.
  - Compaction resets reuse.
  - Tools: use `tool_choice:"none"` or `allowed_tools` instead of removing tools. `defer_loading` tool search appends discovered tools at the end. `additional_tools` input items take no breakpoints.

**Usage fields**
- Responses API: `usage.input_tokens_details.cached_tokens` (billed reads) and `cache_write_tokens`, with `cache_write_tokens_details.{ttl_30m_tokens, ttl_12h_tokens}`. Ordinary input = `input_tokens − cached_tokens − cache_write_tokens`.
- Chat Completions: `usage.prompt_tokens_details.cached_tokens`. This field name comes from earlier docs and the xAI-compatible docs. **[UNCONFIRMED on current OpenAI page]**: the new guide shows only the Responses field names.
- There is a Prompt Caching Dashboard and a "Prompt Cache Diagnostics tool" (it appears in the guide's navigation; the guessed URL `/guides/prompt-cache-diagnostics` returned 404).

**Conversation state, Conversations API, WebSocket mode**
- `previous_response_id`: "all previous input tokens for responses in the chain are billed as input tokens in the API". Caching still discounts them; nothing is free. Source: https://developers.openai.com/api/docs/guides/conversation-state
- Conversations API: a durable conversation object. Its items are "not subject to the 30 day TTL", unlike stored Responses, which default to 30 days. Source: same page.
- WebSocket mode is "one persistent connection to `/v1/responses`" for tool-heavy loops. Each turn sends new items plus `previous_response_id`. Source: https://developers.openai.com/api/docs/guides/websocket-mode
  - Previous-response state is kept in a "connection-local in-memory cache" and never written to disk, so it works with `store=false`/ZDR, with "no persisted fallback".
  - Claimed latency gain: "up to roughly 40% faster end-to-end execution" for 20+ tool-call rollouts.
  - The page says nothing about billing. This is a response-state cache, not a separate KV-cache price.

---

## 2. Anthropic (Claude)

Main page: https://platform.claude.com/docs/en/build-with-claude/prompt-caching (raw markdown at `.../prompt-caching.md`; examples use `anthropic-version: 2026-10-21`). All facts in this section come from that page unless a different URL is given.

**Modes and breakpoints**
- Opt in with `cache_control`, either at the top level (automatic) or on blocks (explicit). Managed Agents: "Always on", 5-minute default.
- Automatic caching: one top-level `cache_control` puts the breakpoint on the last cacheable block and moves it forward as the conversation grows. It returns a 400 on Bedrock.
- "You can define up to 4 cache breakpoints". The automatic breakpoint takes one of the 4 slots. Sending 4 explicit breakpoints plus automatic caching returns a 400.
- Lookback: "The system checks at most 20 positions for each breakpoint, counting the breakpoint itself as the first." On the Claude API, a run of consecutive `tool_use` blocks (or of `tool_result` blocks) counts as one position.

**TTL, write and read multipliers**
- 5-minute default. "The cache is refreshed for no additional cost each time the cached content is used." **Confirmed: a read refreshes the TTL.**
- The lifetime is measured "from the start of the request that writes or reads the cache entry, not from the end of its response".
- Write prices: 5m write = 1.25× base input; 1h write (`"ttl":"1h"`) = 2× base.
- Read prices: normally 0.1× base, with newer exceptions:
  - Opus 5.5 and Sonnet 5.5: **0.05×**.
  - Fable 5.2/5.1 and Mythos 5.2/5.1: **0.025×**.
  - Fable 5 / Mythos 5: $1 on a $10 base, i.e. 0.1×.
- Example prices per MTok:
  - Opus 5.5: $4 base, $5 for 5m write, $8 for 1h write, $0.20 hit.
  - Sonnet 5.5: $2, $2.50, $4, $0.10.
  - Haiku 4.5: $1, $1.25, $2, $0.10.
- Mixed TTLs: 1h entries must come before 5m entries. Reading a 5m entry restarts its 5m lifetime even when the request now asks for `1h`.
- Cache hits don't count against rate limits.

**Minimum cacheable tokens** (Claude API / Claude Platform on AWS / Google-managed / Foundry). A shorter prompt is silently not cached.
- 512 tokens: Fable 5.2, Mythos 5.2, Fable 5.1, Mythos 5.1, Opus 5.5, Opus 5, Sonnet 5.5, Fable 5, Mythos 5, Haiku 5.5.
- 1,024 tokens: Opus 4.8, Sonnet 5, Sonnet 4.6, Opus 4.1, Opus 4, Sonnet 4.
- 2,048 tokens: Mythos Preview, Opus 4.7.
- 4,096 tokens: Opus 4.6, Opus 4.5, Haiku 4.5.

**What invalidates the cache**
- The cache hierarchy is tools → system → messages. Changing tool definitions invalidates everything.
- Changes that invalidate system and messages but keep tools cached: the web-search/citations toggle and the speed setting (`fast`).
- Changes that invalidate only messages: `tool_choice` and adding or removing images.
- Thinking params and `output_config.effort` are model-specific. Setting effort explicitly to its default does not invalidate.
- On Opus 4.5+, Sonnet 4.6+, Haiku 5.5 and Fable/Mythos, earlier thinking blocks are kept and stay cached.

**Isolation**
- "Different organizations never share caches."
- Caches are isolated per workspace on the Claude API, Claude Platform on AWS and Microsoft Foundry. They are per organization only on Google-managed and Bedrock.
- Hits need "100 percent identical prompt segments".

**Usage fields**
- `cache_creation_input_tokens`, `cache_read_input_tokens`, `input_tokens` (tokens after the last breakpoint), and `cache_creation.{ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}`.
- Total input = read + creation + input_tokens.

**Late-2026 additions on the page**
- Pre-warming with `max_tokens: 0`: writes the cache with no output, returns an empty `content` and `stop_reason:"max_tokens"`. It is rejected with streaming, thinking, structured outputs, forced `tool_choice` and in Batches. The docs prefer it to the old `max_tokens:1` trick.
- Mid-conversation `{"role":"system"}` messages: append one instead of editing top-level `system`, so the prefix stays intact (not supported on Sonnet 5).
- `inline-tools-2026-09-15` beta: add or change a tool mid-conversation through a `tool_addition` block "without editing `tools`".
- **Cache diagnostics** (status: stable) is documented at https://platform.claude.com/docs/en/build-with-claude/cache-diagnostics
  - Send `diagnostics: {previous_message_id: <prior response id | null>}`. The API compares fingerprints of the two requests and reports the first divergence: model, system, tools or messages.
  - Fingerprints are only hashes and token estimates, are kept briefly, and are scoped to organization and workspace.
  - Available on the Claude API and Google Cloud (Anthropic-managed).

---

## 3. Google Gemini

Main page: https://aistudio.google.com/docs/caching (ai.google.dev/gemini-api/docs/caching now redirects there). Facts come from that page unless a different URL is given.

**Implicit caching**
- "enabled by default on all Gemini 2.5 and newer models". No storage fee and no cache-write surcharge.
- Minimums and discounts:
  - Gemini 4 Neon/Carbon/Hydrogen/Argon: 4,096 tokens, **95%** discount on all tiers.
  - Gemini 3.8 Flash and 3.6 Flash: 4,096 tokens, 90%.
  - Gemini 3.1 Pro Preview: 4,096 tokens, 90% on Standard/Priority and 80% on Flex/Batch.
  - Gemini 2.5: "2,048 tokens".
- Implicit entries have a "best-effort time to live (TTL) of up to 24 hours in memory (RAM)" and are isolated per project.
- Gemini 4 may move evicted prefixes to encrypted SSD "for up to 12 hours", with the same 95% discount and no storage fee. Projects with ZDR stay RAM-only.
- It works in both stateful (`previous_interaction_id`) and stateless (`store=False`) Interactions API modes.
- Deferred tools (`defer_loading`) are sorted alphabetically by name, so reordering them does not break the cache.
- Long decode: each continuation hop's resent prefix is discounted 95%.
- Usage fields:
  - Interactions API: `usage.total_cached_tokens` and `usage.total_input_tokens`.
  - generateContent: `usage_metadata.cached_content_token_count` (`cachedContentTokenCount`).

**Explicit caching (`cachedContents`)**
- Only on Gemini 3 and Gemini 2.5 via `generateContent`. "Not supported on Gemini 4 models". The Interactions API is implicit-only, and the docs include a migration guide away from explicit caching. Source: https://aistudio.google.com/docs/caching?generate-content=true
- TTL: "If not set, the TTL defaults to 1 hour." "There are no minimum or maximum bounds on the TTL." Storage is billed by TTL × cached tokens.
- Prices (standard tier, per 1M tokens) from https://aistudio.google.com/docs/pricing:

| Model | Cached input | Storage (per 1M tokens per hour) |
|---|---|---|
| Gemini 3.1 Pro Preview | $0.20 (≤200k prompts) / $0.40 (>200k) | $4.50 |
| Gemini 3.8 Flash / 3.6 Flash | $0.075 through 2026-12-31, then $0.15 | $0.50, then $1.00 from 2027-01-01 |
| Gemini 3 Flash Preview / 3.1 Flash-Lite / 2.5 Flash-Lite | $0.05 / $0.025 / $0.01 (text) | $1.00 |
| Gemini 4 | $0.075 to $0.20 cached | none (implicit only) |

- **[UNCONFIRMED]** The explicit-cache read discount percentage is not stated as a percentage on the caching page.

---

## 4. DeepSeek, xAI and others

**DeepSeek** (https://api-docs.deepseek.com/guides/kv_cache)
- On by default. Every request "will trigger the construction of a hard disk cache".
- Hits need a full match of a "cache prefix unit". Units are created at request boundaries and at "fixed token intervals" for long inputs or outputs. The interval size is not stated: **[UNCONFIRMED]** the often-quoted 64-token unit is not on the current page.
- The common prefix of two divergent requests is stored as its own unit.
- Where it lives (DeepSeek's own write-ups, read 2026-12-05):
  - 2025 V3/R1 overview (open-infra-index, OpenSourceWeek day 6): "608B, of which 342B tokens (56.3%) hit the on-disk KV cache", over one 24-hour window.
  - DeepInfer deployment Q&A (github.com/deepseek-ai/DeepInfer/blob/main/doc/inference_deployment_qa.md): block KV cache on "a dedicated 3FS storage cluster, not in local host memory"; "roughly 100 PiB of SSD storage for the KV cache"; servers with "20 × 30.73 TB SSDs"; TTL "3 days for agent traffic and 7 days for chatbot traffic"; a ~3-day TTL "costs chatbot traffic 0.5%–1% of KV cache hit rate"; "no expiry logic on the kvcache-store side", an LRU GC worker per storage node; the sliding-window KV cache "does not enter the persistent cache".
  - The KV cache system and load balancers are "not included in this release" of DeepInfer.
  - No DeepSeek source gives the 96–97% hit rates some blogs quote.
- Entries are cleared when no longer used, typically after "a few hours to a few days". Best-effort, no 100% guarantee.
- Usage fields: `prompt_cache_hit_tokens` and `prompt_cache_miss_tokens`.
- Prices (https://api-docs.deepseek.com/quick_start/pricing), per 1M tokens:
  - `deepseek-flash` (V4.1-Flash): $0.006 hit vs $0.30 miss at peak (about 98% off). Off-peak is half: $0.003 vs $0.15.
  - `deepseek-v4-pro`: $0.044 vs $1.32 at peak (about 97% off).
  - No write premium is listed.

**xAI / Grok** (docs moved to docs.grok.com)
- Automatic and prefix-based. Cache entries live per server and "can be evicted due to memory pressure". Source: https://docs.grok.com/developers/advanced-api-usage/prompt-caching/how-it-works.md
- "Set `prompt_cache_key` (or `x-grok-conv-id`) to maximize cache hit rates". Source: same page.
- `x-grok-conv-id` is a sticky-routing HTTP header (gRPC metadata in the SDK). In the Responses API, `prompt_cache_key` "functions identically". Source: https://docs.x.ai/developers/advanced-api-usage/prompt-caching/maximizing-cache-hits (from search snippet; that page was not fetched directly).
- Usage fields: `usage.input_tokens_details.cached_tokens` (Responses) and `usage.prompt_tokens_details.cached_tokens` (Chat Completions). Source: https://docs.grok.com/developers/advanced-api-usage/prompt-caching/usage-and-pricing.md
- Cached tokens are "substantially lower" in price, with exact rates per model. No write cost or TTL is stated. Source: same page.

---

## 5. Engineering write-ups

**PagedAttention / vLLM**
- Kwon et al., *Efficient Memory Management for Large Language Model Serving with PagedAttention*, SOSP 2023. https://arxiv.org/abs/2309.06180
- It applies OS-style paging to the KV cache: "near-zero waste", sharing within and across requests, and 2–4× throughput vs FasterTransformer and Orca.

**vLLM Automatic Prefix Caching** (https://docs.vllm.ai/en/latest/design/prefix_caching.html)
- Each KV block is hashed as `hash(parent_hash, block_tokens, extra_keys)`. Extra keys include LoRA id, multimodal hashes and `cache_salt`; the salt goes into the first block for tenant isolation.
- "We only cache full blocks."
- Default hash is `sha256` since v0.11. `sha256_cbor`, `xxhash` and `xxhash_cbor` are optional; the docs warn that xxhash raises collision and leak risk.
- Eviction is LRU through a doubly linked free queue. A finished request's blocks are freed in reverse, so its tail block is evicted first.

**SGLang RadixAttention**
- LMSYS blog, 2024-01-17: https://www.lmsys.org/blog/2024-01-17-sglang
  - The KV cache for prompts *and* generations is kept in a radix tree (tree on CPU, KV in GPU pages of one token each).
  - LRU "recursively evicts leaf nodes", plus a cache-aware scheduling policy.
  - Up to 5× throughput.
- Paper: https://arxiv.org/abs/2312.07104 (NeurIPS 2024).

**Manus, "Context Engineering for AI Agents: Lessons from Building Manus"** (Yichao "Peak" Ji, 2025-07-18): https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus
- "the KV-cache hit rate is the single most important metric for a production-stage AI agent".
- Input:output ratio is about 100:1. On Claude Sonnet, $0.30 cached vs $3 uncached.
- Advice:
  - No timestamps in the prefix.
  - Append-only context.
  - Deterministic JSON serialization.
  - Explicit breakpoints that account for expiry.
  - Session-ID routing for self-hosted vLLM.
  - Mask tool logits rather than removing tools.

**Anthropic, "Lessons from building Claude Code: Prompt caching is everything"** (Thariq Shihipar, 2026-04-30): https://claude.dev/blog/lessons-from-building-claude-code-prompt-caching-is-everything/ (claude.com/blog URL redirects there)
- They alert on cache hit rate and "declare SEVs if they're too low".
- Static content first, dynamic content last.
- Updates go in `<system-reminder>` messages, not system-prompt edits.
- Never switch models mid-session; use subagents instead, since switching to Haiku would cost more than staying on Opus.
- Never add or remove tools: plan mode is itself a tool, and `defer_loading` stubs replace removed tools.
- Compaction uses a cache-safe fork with the identical prefix.
- **[UNCONFIRMED]** The "92% hit rate" figure for Claude Code appears only in secondary write-ups, e.g. https://dev.to/shilpamitra/how-claude-code-achieves-a-92-cache-hit-rate-a-deep-dive-into-prompt-caching-for-ai-agents-1hca, not in the Anthropic post.

**OpenAI's own design advice**
- The guide's worked examples report about 70% token hit rate for a single-turn judge with an explicit breakpoint after the rubric, and over 90% for a multi-turn agent with breakpoints after each tool result. Source: the guide URL above.

**Also found, not verified in depth**
- *Don't Break the Cache: An Evaluation of Prompt Caching*: https://arxiv.org/abs/2601.06007
