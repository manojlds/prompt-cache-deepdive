# OpenCode v2.4.5: prompt caching

Source: `vendor/opencode` (gitignored) = github.com/anomalyco/opencode, tag `v2.4.5`
(commit `891bb1ba27226896e237752663fa4d9e5067ed1d`, "release: v2.4.5", 2026-12-04). The installed
binary (`~/.opencode/bin/opencode --version`) reports `opencode v2.4.5`. All paths below are relative to
`vendor/opencode/packages/`.

## 0. Big correction to the brief: v2 does not use the Vercel AI SDK on the main path

v1 used `ai` + `@ai-sdk/*` with a `ProviderTransform.applyCaching` in `transform.ts`. **v2 has none of that.**
LLM calls go through OpenCode's own library `@opencode/ai` (`ai/`, an Effect-based multi-protocol client).
`@ai-sdk/*` package names in models.dev or user config are **rewritten to native entrypoints**:

```ts
// core/src/aisdk-native.ts:116-137
"@ai-sdk/amazon-bedrock": "@opencode/ai/providers/amazon-bedrock",
"@ai-sdk/anthropic": "@opencode/ai/providers/anthropic",
"@ai-sdk/openai": "@opencode/ai/providers/openai",
"@ai-sdk/openai-compatible": "@opencode/ai/providers/openai-compatible",
"@openrouter/ai-sdk-provider": "@opencode/ai/providers/openrouter", ...
```
Routing: `core/src/models-dev.ts:404-418` (prefers `sdk.opencodeai`, else maps the `aisdk` package through
`AISDKNative.native`, and only falls back to `Provider.aisdk(...)` = a real AI SDK package).

The remaining **AI SDK route** (`core/src/aisdk.ts`) is only for unknown third-party packages (gitlab-ai-provider,
the claude-agent provider, SAP AI Core, arbitrary npm packages). It **drops all cache hints**: `callOptions`
(`aisdk.ts:494-516`) sets `providerOptions` only from `request.native` (`:704-715`), and `prompt()` joins every system
part into one string (`:518-541`). No `cacheControl` / `cachePoint` provider options are emitted there.
So "AI SDK provider options carry these fields" is **not true in v2.4.5**; the fields are written straight into
the wire body by OpenCode's own protocol modules.

## 1. Anthropic-style breakpoints (`cache_control`)

### Policy: `ai/src/cache-policy.ts`
Runs once per request in `prepareRequest` (`ai/src/route/client.ts:339-357`, `applyCachePolicy(...)` at :350).

```ts
// cache-policy.ts:29-36
const AUTO = { tools: true, system: true, messages: { tail: 1 } }
const BREAKPOINT_CAP = 4
```
Header comment (:5-9): breakpoints at **the last tool definition, the first and last distinct system parts, and
the conversation tail**. So the default is:
1. last tool (`markLastTool`, :75-85; recurses into namespaces),
2. `system[0]` and `system[last]` (`markSystemBoundaries`, :93-103),
3. the **last 1 message** (`tail: 1`), skipping effort/tool-update marker messages (:155-175, :177). In a message
   it marks the last text part, else the last cacheable part, e.g. a tool result (:116-137).

Not "first 2 system + last 2 messages" (that was v1). Manual hints count against the cap of 4; auto fills what's
left (:11-12, :197). Policy resolution (:38-51): `undefined`/`"auto"` = on by default, `"none"` = off, an object
overrides per key (`ai/src/schema/options.ts:453-469`).

Which routes get markers (`selectPolicy`, :215-225):
- model `compatibility.cacheFormat === "anthropic"`: AUTO; `"alibaba"`: system + tail, no tools.
- API `cachePolicy: "auto"`: Anthropic Messages (`protocols/anthropic-messages.ts:1663`), Bedrock Converse
  (`protocols/bedrock-converse.ts:970`), alibaba/zai/meta messages, DigitalOcean. Vertex Claude spreads
  `AnthropicMessages.api` (`providers/google-vertex.ts:135`).
- `"gateway"` (OpenRouter, Vercel AI Gateway): AUTO only for `anthropic/*` model ids, the Qwen shape for qwen, else
  **none** (:56-66). The comment says why: other upstreams cache without breakpoints, and "Gemini uses only the last
  breakpoint, so a conversation-tail breakpoint writes a new cache every step and costs more than none."
- No policy (OpenAI, Gemini, ...): the pass is skipped (:212-214).

### TTL
`makeHint(ttl)` → `{type:"ephemeral"}` or `{type:"ephemeral", ttl}` (:68-69). The TTL comes only from the model's
`settings.cache.ttl` (`core/src/session/model-request.ts:340`):
```ts
cache: model.cache?.ttl === undefined ? undefined : { ttl: model.cache.ttl },
```
No default TTL is set anywhere in core (grep), so out of the box it is the provider default (5 min on Anthropic).

### Per-protocol lowering
- **Anthropic Messages** `protocols/anthropic-messages.ts:538-548`: `cache_control: {type:"ephemeral", ttl?}`, with its own
  4-breakpoint counter allocated tools → system → messages (:1020-1040); extra breakpoints are dropped with a warning
  (`protocols/utils/cache.ts:22-27`). The system is sent as separate text blocks, each with its own `cache_control` (:1029-1038).
  A top-level `cache_control` (Anthropic auto-caching) is **only passed through** if the user sets the
  `cache_control`/`cacheControl` provider option (:1059); it is not set by default.
- **OpenRouter** `providers/openrouter.ts:122`: OpenAI-chat body with `cache_control: cacheControl()` on parts
  (`utils/cache.ts:29-35`: `{type:"ephemeral", ttl}`, cap 4). The API uses `cachePolicy: "gateway"` (:226).
- **OpenAI-compatible chat** `protocols/openai-chat.ts:894, 922-923`: emits `cache_control` on text, tool, system and
  tool-message parts **only if** the model declares `compatibility.cacheFormat` (e.g. Databricks sets
  `cacheFormat: "anthropic"`, `core/src/plugin/provider/databricks.ts:23-26`). Alibaba chat always does
  (`protocols/alibaba-chat.ts:72`).
- **Bedrock Converse** `protocols/utils/bedrock-cache.ts`: positional `{cachePoint:{type:"default", ttl?}}` blocks after
  the marked content (:5-13, :47-54), cap 4 (:29). Only for Claude ids (or `cacheFormat:"anthropic"`, e.g. inference
  profile ARNs) (:31-44). Legacy Claude 3.x/4.0 ids are capped at 5m: a 1h request is downgraded (:18-26, :52).
  Non-Claude Bedrock models (Nova, etc.) get **no** cachePoint ("Other model families use implicit caching", :38).
- **Vercel AI Gateway** Anthropic route uses the Messages protocol with `cachePolicy: "gateway"`
  (`providers/vercel-ai-gateway.ts:194`) and sends an `x-session-affinity` header (:165-166).

## 2. OpenAI (API key and ChatGPT/Codex sign-in)

### Cache key (`prompt_cache_key`)
Every request carries an **affinity** = the root session id (`core/src/session/affinity.ts:7-8`:
`session.parentID ?? session.fork?.sessionID ?? session.id`, so **subagents and forks share the parent's key**).
`core/src/session/model-request.ts:322-340`: the same value also goes into the headers `x-session-affinity`, `X-Session-Id` and
`x-opencode-session`, and `affinity` is the id with its `ses_` prefix stripped when it is `ses_` + 64 hex (:339), which fits OpenAI's 64-char limit.
There's a TODO (:338): "Persist cache lineage so nested forks reuse the root session's cache key."

`ai/src/protocols/shared.ts:114-134`: `promptCacheKey` truncates to 64 chars and is suppressed when `request.cache === "none"` or the model
has `capabilities.cache.affinity === false`.
- **Responses** (`protocols/open-responses.ts:849-866`): `prompt_cache_key` sent by default.
- **Chat Completions** (`protocols/openai-chat.ts:847-868`): sent **only** when affinity is explicitly true ("strict
  providers 400 on unknown body fields"). OpenAI, Azure, DeepInfra, Cerebras, Fireworks, Moonshot, Meta, OpenRouter
  and DigitalOcean set `capabilities: { cache: { affinity: true } }` (e.g. `providers/openai.ts:85`).
- Twelve catalog providers get it via `core/src/plugin/provider/prompt-cache-key.ts:9-36` (`supportsPromptCacheKey: true`).
- Mistral: `prompt_cache_key: options.promptCacheKey ?? request.affinity` (`protocols/mistral-chat.ts:398-400`);
  Vertex strips it for Mistral (`providers/google-vertex.ts:159-172`). xAI uses a header `x-grok-conv-id`
  (`providers/xai.ts:26`).

### Retention / TTL
`protocols/utils/cache.ts:37-44`:
```ts
if (ttl === "24h") return { prompt_cache_retention: ttl }
return { prompt_cache_options: { ttl } }   // GPT-5.6+, Kimi, DeepInfra
```
Used by Responses (`protocols/openai-responses.ts:323`) and by Chat when no inline markers are placed
(`openai-chat.ts:860`). Only sent if the user configures `cache.ttl`.

### `store`, `previous_response_id`, WebSocket
- `store: false` by default: `providers/open-responses-options.ts:8-10` (`statelessResponses = {store:false,
  include:["reasoning.encrypted_content"]}`) and `providers/openai-options.ts:55-56`; wired in `providers/openai.ts:78-86`.
  Chat sends `store: options.store ?? false` where supported (`openai-chat.ts:857`).
- System prompt goes as a leading **developer message in `input`**, not `instructions`:
  "GPT-6.2 models never cache top-level `instructions`" (`open-responses.ts:837-847`).
- **The OpenAI provider defaults to the Responses WebSocket transport**: `core/src/plugin/provider/openai.ts:278`
  `transport: provider.settings?.transport ?? "websocket"` (header `openai-beta: responses_websockets=2026-02-06`,
  sockets rotated after 55 min: `ai/src/protocols/openai-responses.ts:23-24, 414-420`). Only the durable runner uses it
  (`model-request.ts:90-91, 408-409`: websocket only when `webSocket: "session"` and `transport === "websocket"`; set in `session/runner/llm.ts:297`).
- On that channel, **`previous_response_id` is used for incremental sends**: `protocols/open-responses-continuation.ts:144-163`
  sends `{...fields, input: delta, previous_response_id}` when the new request is the previous request + previous output
  + new items, with all other fields byte-identical (`incremental`, :106-118). Otherwise it sends the full request. On
  `previous_response_not_found` or an unclassified invalid request it retries in full (:170-182). A compaction trigger
  clears the baseline (:184-189). Over plain HTTP there's no `previous_response_id`; requests are stateless full replays.

### ChatGPT / Codex subscription
- Codex sign-in (`core/src/plugin/provider/openai.ts`): base URL `https://chatgpt.com/backend-api/codex` (:26, :279),
  still WebSocket by default, headers `originator: opencode` and `x-codex-beta-features: remote_compaction_v2` (:284-288), and per
  request `session-id: SessionAffinity.get(session)`, commented "ChatGPT routes its prompt cache on this header, so
  children share the parent's" (:322-337).
- "ChatGPT token sharing" sign-in (`core/src/plugin/provider/chatgpt.ts`): forces `transport: "http"`,
  `compaction: {type:"summary"}` (:337-344) and sets the headers `session-id` (affinity), `thread-id` and `x-client-request-id` (:316-329):
  "ChatGPT derives prompt-cache affinity from session-id."
- Not confirmed: whether the Codex backend honours body `prompt_cache_key` in addition to the header. The code
  sends both on Responses.

## 3. Gemini, Bedrock, others
- **Gemini** (`protocols/gemini.ts`): no breakpoints, no policy (implicit caching only). An explicit `cachedContent`
  name is **passed through** if the user supplies it as a provider option (:158, :178, :452). OpenCode never creates
  CachedContent. Usage: `cachedContentTokenCount` → cache read (:475-504). Google Interactions: `total_cached_tokens` (`protocols/google-interactions.ts:523-536`).
- **Bedrock**: see §1 (`cachePoint`, Claude only, 1h unless legacy). Bedrock Mantle Claude uses Anthropic Messages.
- **Claude Agent SDK provider** (`core/src/plugin/provider/claude-agent/`): Claude Code manages caching itself; OpenCode
  only reads `cache_read/creation_input_tokens` (`language-model/usage.ts`).

## 4. Prompt assembly and what it does to the prefix

**Request order**: tools → system → messages.

**System = 2 parts** (`core/src/session/model-request.ts:107-134`, `baseTranscript`):
1. The base prompt: `session/runner/prompt/system.txt` (16 lines, no date or env) with tool guidance chosen by tool names
   (`session/system-prompt.ts:5-28`). It is identical across sessions with the same toolset, and the agent's own `system` replaces it.
2. `Instructions.join(initial)`: every instruction source, joined (`instructions/index.ts:169-178`).

These two parts are exactly what `system[0]` and `system[last]` breakpoints hit.

**Instruction order** is deliberately "most to least shared" (`session/context.ts:218-237`): Code Mode catalog,
MCP, references, skills, machines, discovery (AGENTS.md etc.), **builtins (date + `<env>`)**, cwd instructions,
entries, and **agent instructions last** ("changes whenever the user switches agents, so the sources above stay cached").

**Environment block** (`instructions/builtins.ts:33-98`): `Today's date: <toDateString()>` and
`<env>` with the working directory, workspace root, "Is directory a git repo: yes/no", platform and a temp-dir hint. **No git
status, no file tree.**

**It does not change between turns, even on a date change.** Instruction values are frozen as the "epoch
baseline" (`session/instruction-state.ts:159-168`, "Renders the epoch baseline shown at the start of every model
request"). A changed value (new day, cwd change, edited AGENTS.md) is appended as a chronological `<system-update>`
message using the `changed` renderer ("Today's date is now: …", `builtins.ts:39`); commit freezes the text into
the event (:38-60). The baseline is re-folded only when compaction ends (`advanceEpoch`, :126-139, called from
`session/projector.ts:1164-1168`), when the prefix is rewritten anyway. A revert clears it only if needed, "keeping its baseline
keeps the prompt cache" (:143-157). Anthropic places these updates as native system messages after the latest user turn
or wraps them into the user turn (`protocols/anthropic-messages.ts:834-873`).

**Tools**: sorted by name (byte order), with the Code Mode `execute` tool last (`core/src/tool.ts:721-726`). Tool changes
mid-session can be sent as in-place "tool update" markers so "the leading declaration, and the prompt cache behind
it, stays fixed" (`ai/src/tool-updates.ts:1-4`). On the max-steps final step the tools are kept and `toolChoice: "none"`
is used instead, "to preserve the provider's cached prefix" (`session/runner/llm.ts:295-296`).

**No tool-output pruning** in v2 (v1's `prune` is gone; grep finds none in `core/src/session`).

**Compaction** (`core/src/session/compaction.ts`), which is cache-aware throughout:
- Defaults: `auto: true, keep: 15_000 tokens verbatim, background: true` (:273). It triggers with 15%/≥16k of the
  window free (:128-135). The margin exists "so the whole conversation still goes out unchanged and reuses the cache."
- The summary request is **the normal request plus a summary prompt appended**, "Keeping the normal request's prefix
  intact lets the summary reuse its prompt cache" (:478-500). If it doesn't fit, it falls back to the history before the tail
  (a shorter cached prefix) and then to a text transcript with no tools (:552-557, :737-745).
- It **rewrites history**: later requests open with one user message
  `<conversation-checkpoint><summary>…</summary><recent-context>…</recent-context></conversation-checkpoint>` and then the new
  messages (:486-490), which is one deliberate cache reset per compaction.
- **Background precompute**: within 60k tokens of the ceiling it summarizes the prefix the provider just cached, but
  **holds** it rather than swapping it in ("swapping it in now would rewrite the prefix and throw away the cache", :345-353).
  It skips after a model switch, or when the latest response is older than the cache lifetime minus 30 s
  (`CACHE_LIFETIME = 5 min` unless `cache.ttl`, :159-162, :392-398, :1035-1038).
- Native compaction (Anthropic `compact-2026-01-12` beta, OpenAI `/responses/compact`) when the provider setting
  `compaction: {type:"native"}` is set (`schema/src/provider.ts:38-44`; betas at `ai/src/protocols/anthropic-messages.ts:1626-1634`).

**Cache warming / keep-alive** (`core/src/plugin/warming.ts`), off by default (`schema/src/config.ts:116-118`).
When on, it sends `"This is a keep-alive request... Reply with exactly: OK"` through `session.generate` (same tools, system and
history, **without mutating history**: `session/generate.ts:53-55`) every 90% of `cache.ttl`, or 4 min (:36-38, :63-65),
for 30 min after the last real request (:15-19). It skips subagent sessions (:137), skips when the TTL outlives the window
(:66-72), waits for a running request (:101-110), and **stops after a ping that writes more than it reads** (:123-130).

## 5. Recording and display of cache tokens and cost
- Normalised usage: `nonCachedInputTokens`, `cacheReadInputTokens`, `cacheWriteInputTokens` per protocol (Anthropic
  `anthropic-messages.ts:1092-1125`, where input = non-cached + read + write; OpenAI Responses `open-responses.ts:925-943` uses
  `cached_tokens` and `cache_write_tokens`; Gemini as above).
- Stored as `tokens: {input, output, reasoning, cache: {read, write}}` (`core/src/session/usage.ts:11-19`).
- Cost (`usage.ts:22-36`): `input*in + (output+reasoning)*out + read*cache.read + write*cache.write` per 1M, using the
  context-size tier (>200k pricing) on total prompt tokens. A cost the provider reports wins over the catalog (:62-64).
  **Caveat**: only one cache-write price is kept: "the first TTL listed" (`core/src/models-dev.ts:517-522`), so 5m vs 1h
  writes are not priced separately.
- TUI: with `debug.turn_tokens: true | "verbose"` in the TUI config (`tui/src/config/index.tsx:246-248`), each turn shows
  "N new · M cached" and a per-step table (`tui/src/routes/session/index.tsx:1920-2021`), plus a **"! Likely cache bust: N
  fewer cached tokens than the previous step"** warning (`tui/src/routes/session/rows.ts:425-437`, which ignores model switches
  and OpenAI's 1–2k bucket jitter).
- `opencode stats`: cache read, cache write and the "cached input" % (`cli/src/commands/handlers/stats.ts:193-205`). ACP reports
  `cachedReadTokens`/`cachedWriteTokens` (`cli/src/acp/translate.ts:177-178`).

## 6. User knobs (opencode.json / opencode.jsonc, `core/src/config/discovery.ts:13`)
- `providers.<id>.settings.cache.ttl` and `providers.<id>.models.<m>.settings.cache.ttl`, e.g. `"1h"` or `"24h"`
  (`schema/src/provider.ts:49-74, 90-104`). Variants can't change it (`schema/src/config/provider.ts:100-104`). This drives
  the marker TTL, OpenAI `prompt_cache_retention`/`prompt_cache_options`, the warming interval and compaction's cache-age check.
- `...settings.cache.warming` (per provider/model) or top-level `warming: true | {prompt, interval, duration}`
  (`schema/src/config/warming.ts`).
- `compatibility.supportsPromptCacheKey` (provider or model) and `compatibility.cacheFormat: "anthropic" | "alibaba"`
  (`schema/src/model-compatibility.ts:22-42`; mapped in `core/src/model-resolver.ts:285-296`).
- v1 `options.setCacheKey` is migrated to `compatibility.supportsPromptCacheKey` (`core/src/v1/config/migrate.ts:127-134`).
- `settings.transport: "http" | "websocket"` (OpenAI defaults to websocket) and `settings.compaction: {type:"native"|"summary"}`.
- Top-level `compaction: {auto, background, keep:{tokens}, buffer}` (`schema/src/config/compaction.ts`).
- Pass-through provider options: Anthropic `cache_control`/`cacheControl` (top-level auto-cache), Gemini `cachedContent`,
  Mistral `promptCacheKey`, OpenAI `store`.
- **Not exposed as config**: the `cache: "none" | {tools,system,messages}` policy is a library-level `LLMRequest.cache`;
  core only ever sets `{ttl}` (`model-request.ts:340`). I found no config key that turns breakpoints off.

## Could not confirm
- Runtime behaviour: everything above is from reading source, not from captured traffic. In particular I have not checked
  the WebSocket `previous_response_id` path with `store:false` against live OpenAI, or whether ChatGPT honours body `prompt_cache_key`.
- GitHub Copilot's Claude routing and whether it gets markers: not traced.
- Which AI SDK-only providers users actually hit: their caching depends on the third-party package, since OpenCode adds nothing.
