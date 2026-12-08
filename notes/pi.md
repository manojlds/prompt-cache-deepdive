# pi (pi-coding-agent) — prompt caching

**Version read:** 1.8.0, the managed install the user runs (`~/.pi/agent/install/current-version`).
The packages are now published under the **`@earendil-works/*`** scope (`pi-ai`, `pi-agent-core`,
`pi-coding-agent`, all 1.8.0), not `@mariozechner/*`. The docs link to `github.com/earendil-works/pi`.

- `$PI` = `~/.pi/agent/install/releases/1.8.0/node_modules/@earendil-works`
- `pi` runs `$PI/pi-coding-agent/dist/bundle/cli.js` (esbuild bundle, whitespace stripped). All line numbers
  below are from the **unbundled** `dist/` JS that ships next to it (tsc output, readable, same version). I
  grep-checked that the bundle chunks contain the same code: `__pi_deferred_placeholder__`,
  `lastBlock.cache_control=cacheControl`, `message-threads-2026-08-12`, `prompt_cache_key:sendPromptCacheKey`,
  `AWS_BEDROCK_FORCE_CACHE`, `CACHE_WARMING_IDLE_CONTINUATION_PROBABILITY=.15`.
- I did not need a vendor clone, and did not make one.

## 0. The single knob: `cacheRetention` = `"short" | "long" | "none"`

The `StreamOptions` type has `cacheRetention?: CacheRetention` (default `"short"`) and `sessionId?: string`.
See `$PI/pi-ai/dist/types.d.ts:137-147`. Every provider resolves the value the same way:

```js
// $PI/pi-ai/dist/api/anthropic-messages.js:29-37 (same in openai-responses.js:56, openai-completions.js:69, bedrock-converse-stream.js:676)
if (cacheRetention) return cacheRetention;
if (getProviderEnvValue("PI_CACHE_RETENTION", env) === "long") return "long";
return "short";
```

The coding agent never sets `cacheRetention` on normal turns. It is set to `"none"` only for compaction and
summary calls (`$PI/pi-coding-agent/dist/core/compaction/compaction.js:480-487`). In practice the setting is:
**default short; `PI_CACHE_RETENTION=long` env opts in to long** (`pi-coding-agent/docs/environment-variables.md:88`).
There is no `settings.json` key for retention.

`sessionId` is the pi session id: a uuidv7 in the session file header
(`$PI/pi-coding-agent/dist/core/session-manager.js:13,717,743`). It survives `--resume`. A forked or branched
session file gets a new id (`session-manager.js:1246-1318`). The agent passes it on every request
(`$PI/pi-coding-agent/dist/core/sdk.js:276`). When retention is `"none"`, providers drop it
(`cacheSessionId = cacheRetention === "none" ? undefined : options?.sessionId`).

## 1. Anthropic (`api/anthropic-messages.js`)

**TTL.** `getCacheControl` (`:38-48`):

```js
const ttl = retention === "long" && getAnthropicCompat(model).supportsLongCacheRetention ? "1h" : undefined;
return { retention, cacheControl: { type: "ephemeral", ...(ttl && { ttl }) } };
```

The default is therefore the 5-minute ephemeral cache. `PI_CACHE_RETENTION=long` gives `ttl: "1h"`.
`supportsLongCacheRetention` defaults to true (`:151`).

**Breakpoints** (explicit `cache_control`, all with the same `cacheControl`):

| Where | Code |
|---|---|
| Last tool definition | `convertTools`: `cache_control` only when `index === tools.length - 1` (`:1433`). Can be turned off with `compat.supportsCacheControlOnTools` (`:1058`). |
| System prompt | One block (`:1043-1049`). With OAuth (Claude subscription, `sk-ant-oat`), there are **two** system blocks, each marked: `"You are Claude Code, Anthropic's official CLI for Claude."` and then pi's prompt (`:1025-1040`). |
| Newest message | `convertMessages` marks the last content block of the **last message, if it is `user`/`system`**. That block can be text, image, `tool_result`, `tool_addition` or `tool_removal`. A string body is turned into a text block to carry the marker (`:1318-1342`). |

That is **3 breakpoints with an API key and 4 with OAuth** (Anthropic's maximum). There is **no top-level
automatic `cache_control`** on the request. Only the newest message gets a marker, not the last N.

**Cache-preserving extras (Anthropic-specific):**

- **Native mid-conversation tool changes.** For models with `supportsMidConvoSystemMessages` +
  `supportsMidConvoToolChanges` (8 Anthropic catalog models), the top-level `tools` list is frozen at the
  initial set plus a deferred placeholder tool. Later tool changes go inline as `tool_addition`/`tool_removal`
  blocks (`inline-tools-2026-09-15` beta), "so the cached prefix survives every tool change" (`:1059-1065`).
  The placeholder exists because Anthropic adds hidden scaffolding the first time tools change mid-conversation:
  "keeps that scaffolding in the cached prefix ... (measured: full miss without it)" (`:131-143`).
- **Effort markers.** On `supportsMidConvoEffort` models, top-level `output_config.effort` is pinned to `"low"`
  because "The top-level effort is part of the cached prompt, so it stays fixed". Per-reply effort is sent as
  in-message markers (`:1081-1089`, `insertThinkingLevelMessages` `:1349`). Changing the thinking level therefore
  does not break the cache.
- **"Message threads" beta** (`message-threads-2026-08-12`, `:130`). This is on by default only when
  `baseUrl` contains `api.anthropic.com` (`:163`). After a reply, pi records a hash of the request prefix
  (`hashThreadPrefix` `:213-240`, which ignores `cache_control` keys because "they move"). The next request then
  sends `thread: {type:"continue", previous_message_id}` with **only the new messages, and no
  system/tools** (`prepareThreadRequest` `:244-264`). It falls back to a full request on
  `thread_not_found`/`thread_fingerprint_mismatch` and similar errors (`:268-311`).
  **Unconfirmed:** I could not check this beta against public Anthropic docs. It is a server-side
  continuation mechanism, separate from `cache_control`. pi sends both.
- Session affinity header: `x-session-affinity` (or `x-session-id` for OpenRouter) is sent only when
  `compat.sendSessionAffinityHeaders` is set. It is off by default except OpenRouter (`:153, :911-916`).
- `metadata.user_id` is passed only when the caller sets it (`:1110-1115`).

## 2. OpenAI family

### Responses API (`api/openai-responses.js`)

```js
// :259-266
prompt_cache_key: sendPromptCacheKey ? clampOpenAIPromptCacheKey(options?.sessionId) : undefined,
prompt_cache_retention: omitUnsupportedFields ? undefined : getPromptCacheRetention(compat, cacheRetention),
prompt_cache_options: omitUnsupportedFields ? undefined : getPromptCacheOptions(compat, cacheRetention),
store: false,
```

- `prompt_cache_key` = **session id**, truncated to 64 chars (`openai-prompt-cache.js:1-9`). It is sent unless
  retention is `none` or `compat.promptCacheKeyMode === "disabled"` (`:256`).
- `prompt_cache_retention: "24h"` is sent only for `long` on models without explicit cache mode (`:91-95`).
- On models with `supportsExplicitPromptCacheMode` (16 OpenAI catalog models; per the docs, GPT-5.6+), pi
  sends `prompt_cache_options` instead: `{ttl:"30m"}` for long and `{mode:"explicit"}` for `none` (`:96-105`).
- Sign in with ChatGPT (on the `openai` provider) leaves out retention and options (`:258`).
- Headers (`createClient` `:209-238`): `session-id` + `x-client-request-id` = sessionId for OpenAI, or
  `x-session-id` for OpenRouter.
- **`store: false`, no `previous_response_id`**. The full input is resent every turn. The system prompt goes in
  as a leading `developer`/`system` input item (`openai-responses-shared.js:189`).
- Thinking-level changes can go as `configuration_update` items, so the cache is kept
  (`supportsMidConvoEffort`, `:82-90`).
- Azure Responses: `prompt_cache_key` = sessionId, `store:false` (`azure-openai-responses.js:145-146`).

### Chat Completions (`api/openai-completions.js`)

- `prompt_cache_key` (session id) is sent when `promptCacheKeyMode` is `enabled`, or with `auto` when the
  `baseUrl` is `api.openai.com` (or retention is long and the provider supports it) (`:514-525`).
  `prompt_cache_retention: "24h"` for long (`:526`).
- **Anthropic-style markers through OpenAI-compatible APIs**: when `compat.cacheControlFormat === "anthropic"`
  (auto-detected for OpenRouter `anthropic/*` models, `:1229`), pi adds `cache_control` to the first system or
  developer message, the last tool, and the last user/assistant/tool message with text (`:734-805`, applied at
  `:556`). The TTL is `1h` for long.
- Session-affinity headers (`:482-492`): `x-session-id` for OpenRouter, or `session_id`/`x-client-request-id`/
  `x-session-affinity`. On by default for OpenRouter, Fireworks, Baseten and Cloudflare (catalog
  `sendSessionAffinityHeaders:true`).

### openai-codex (ChatGPT subscription) (`api/openai-codex-responses.js`)

- The body has `store: false` and `prompt_cache_key: cacheSessionId` (the session id, clamped) (`:408-420`).
  There is no `prompt_cache_retention`.
- The system prompt is kept as a leading developer item, not top-level `instructions`. The comment explains:
  "GPT-6.2+ appends instructions after input, preventing cache reuse across turns (#12273)" (`:399-401`).
- Headers: SSE sends `session-id` + `x-client-request-id` = sessionId (`:1301-1311`). WebSocket sends the same
  headers with the request id (`:1312-1322`).
- **`previous_response_id` is used, but only over WebSocket.** With transport `auto` (the default) or
  `websocket-cached`, pi keeps one socket per session, cached for 5 minutes (`:650`). When the new body equals the
  last body plus its response items, pi sends `previous_response_id` and only the input delta
  (`buildCachedWebSocketRequestBody` `:1151-1166`, `:1180`). The comment says:
  "ChatGPT Codex Responses rejects `store: true` ... continuation still works via connection-scoped
  previous_response_id state" (`:1181-1182`). On `previous_response_not_found`, pi retries with the full body.

## 3. Other providers

- **Bedrock** (`api/bedrock-converse-stream.js`): `cachePoint` blocks go after the system prompt (`:746-756`) and
  at the end of the last user message (`:943-955`). That is **2 points, none on tools**. `long` gives
  `ttl: CacheTTL.ONE_HOUR`. These are sent only for Claude models matched by name (`supportsPromptCaching`
  `:711-734`), or for any model when `AWS_BEDROCK_FORCE_CACHE=1`. The comment says "Nova models have automatic
  caching". The 1h write split is read from `cacheDetails` (`:582`).
- **Google Gemini / Vertex**: **no caching logic**. There is no `cachedContent` and no explicit cache creation
  (grep finds none). pi relies on implicit caching and only reports `usageMetadata.cachedContentTokenCount`
  as `cacheRead` (`google-generative-ai.js:172-177`, `google-vertex.js:176-178`). `cacheWrite` is always 0.
- **Mistral**: `promptCacheKey` = sessionId (`mistral-conversations.js:372-377`) plus an `x-affinity` header
  (`:216-221`). Cached tokens are read from several field spellings (`:379-390`).
- **OpenRouter**: Anthropic-style markers are added for `anthropic/*` models through Chat Completions (see above).
  The `x-session-id` header is sent. The cost OpenRouter reports overrides the computed cost
  (`utils/openrouter-cost.js:9-`). Cache prices come from OpenRouter's `input_cache_read`/`input_cache_write`
  (`providers/openrouter-api.js:19-20`).
- **pi-messages** (pi's own gateway API): forwards `cacheRetention` + `sessionId` to the backend. Here, unset
  means "backend default" (`api/pi-messages.js:233-261`).
- GitHub Copilot's Claude models go through the same Anthropic code path (catalog `promptCache` 300/3600).

## 4. Usage and cost reporting

`Usage` = `{input, output, cacheRead, cacheWrite, cacheWrite1h?, reasoning?, totalTokens, cost{input,output,cacheRead,cacheWrite,total}}`.
`cacheWrite1h` is the 1h subset, and "Only Anthropic reports this split" (`types.d.ts:301-325`). It is filled
from `cache_creation.ephemeral_1h_input_tokens` (`anthropic-messages.js:604-606, 754-764`) and from Bedrock.

- `input` always means **uncached** input. OpenAI providers subtract `cached_tokens` and `cache_write_tokens` from
  `input_tokens` (`openai-responses-shared.js:519-529`, `openai-completions.js:1128-1151`). Completions also
  reads DeepSeek's `prompt_cache_hit_tokens` and Kimi's top-level `cached_tokens`.
- Cost (`$PI/pi-ai/dist/models.js:691-715`):

```js
const longWrite = usage.cacheWrite1h ?? 0;            // Anthropic charges 2x base input for 1h cache writes.
const shortWrite = usage.cacheWrite - longWrite;
usage.cost.cacheRead  = (rates.cacheRead / 1e6) * usage.cacheRead;
usage.cost.cacheWrite = (rates.cacheWrite * shortWrite + rates.input * 2 * longWrite) / 1e6;
```

  Prices are per million tokens in the catalog (`providers/data/*.json`, for example Claude Fable 5:
  `input 10, cacheRead 1, cacheWrite 12.5`). Price tiers are chosen by total prompt size
  (`input+cacheRead+cacheWrite`). OpenAI service tiers multiply every bucket (`openai-responses.js:310-330`).
- UI: the footer shows the running totals `R<cacheRead>` / `W<cacheWrite>` and the latest cache hit %
  (`$PI/pi-coding-agent/dist/modes/interactive/components/footer.js:105-160`).
- Miss detection (`core/cache-stats.js`): a miss is `min(prevPrompt, prompt) - cacheRead`. Gaps under 1024 tokens
  are ignored as noise. The miss is priced at paid rate minus read rate, and flagged when the model changed or
  when idle time is over 5 minutes. Compaction and branch-summary entries reset the baseline. Model switches are
  deliberately **not** exempt: "they re-bill the full prompt" (`:56-64`).

## 5. Harness behaviour that helps or hurts cache hits

- **System prompt** (`$PI/pi-coding-agent/dist/core/system-prompt.js:68-119`): preamble, tool snippet list,
  rules, docs paths, `appendSystemPrompt`, project context files (AGENTS.md and similar), the skills list, and
  `<cwd>`. There is **no date/time and no git status**. Everything in it is stable within a session.
- **System prompt changes are sent as patches, not rewrites.** `_preparePromptAndToolLoadout` diffs the sections
  and appends a mid-conversation `system` message holding only the changed sections
  (`agent-session.js:1406-1413`, `diffSystemPromptSections` `system-prompt.js:139-150`).
  - Providers with `supportsMidConvoSystemMessages` (Anthropic, OpenAI, Codex, Copilot, OpenRouter and others in
    the catalog) keep the original head, so the prefix survives.
  - Other providers get `collapseSystemMessages`, which rebuilds one leading system message
    (`pi-ai/dist/utils/transcript.js:96-104`). **Any prompt or tool change there rewrites the head, so the whole
    cache misses.**
- **Tool ordering**: tools are kept in a `Map` in add order, replayed from system messages (`getCurrentTools`
  `transcript.js:41-52`), so the order is stable. Under `"additions"`, the request tool list is frozen until the
  last removal, so "the cached prefix is invalidated once per removal instead of on every later addition"
  (`transcript.js:200-216`). Hidden tools are filtered over the whole transcript at once, so the declarations stay
  stable (`agent-session.js:1430-1450`).
- **Compaction** rewrites history: a summary plus messages from `firstKeptEntryId` onward
  (`docs/compaction.md`). The default trigger is `contextTokens > contextWindow - 16384`, keeping about 20k recent
  tokens. The next request is a full miss by design. The summarisation call uses `cacheRetention:"none"` and a
  fresh routing id when none is given (`compaction.js:480-487`).
- **Model switch** mid-session: there is no special handling. The new model gets a cold cache, and the cache-miss
  notice flags it. Cache warming stops when the model changes (`sdk.js:213-224`).
- **Thinking-level switch**: cache-safe on models with mid-conversation effort support (Anthropic effort markers,
  OpenAI `configuration_update`). Otherwise it is a normal parameter change.
- **Images** are resized with a "cache-safe resize profile" before they enter history
  (`docs/models-configuration.md:99`).

### Cache warming (on by default)

Setting `cacheWarming: "off" | "streaming" | "idle"`, default **`"idle"`** (`core/settings-defaults.js:64`,
schema `settings-schema.js:277-280`). The `CacheWarmer` (`core/cache-warmer.js`) replays the last real request
with `maxTokens: 1`, no retries and `disableContinuation: true` (`pi-ai/dist/cache-warming.js:48-50`). It fires
at 90% of the TTL, keeping at least 10 s of margin (`:17-21`). The TTL comes from the model's catalog
`promptCache` (`{short:300,long:3600}`). Only the Anthropic, GitHub Copilot and radius catalogs declare this, so
**OpenAI, Gemini and the others are never warmed**.

The economics (`cache-warming.js:52-69`): `expectedSavings = p * (missCost - hitCost) - warmCost`, where
p = 1 while streaming and 0.15 when idle. A warm happens only when the savings are at least $0.05. There are hard
caps of 60 minutes while streaming and 30 minutes idle. Warming is skipped:

- on Anthropic budget-thinking models, because the replay would change `budget_tokens`, which is part of the cache
  key (`:39-43`);
- when the transcript is no longer a prefix-extension of the warmed request, or the model changed
  (`sdk.js:213-224`).

Warm usage is logged as `usage` entries of kind `cache_warm` and counted in session totals. Extensions can
override the decision through `cache_warming_decision`.

## 6. User-facing settings

| Setting | Effect |
|---|---|
| `PI_CACHE_RETENTION=long` (env) | Anthropic/Bedrock 1h TTL, OpenAI `prompt_cache_retention:"24h"` or `prompt_cache_options.ttl:"30m"` |
| `cacheWarming` (global settings.json) | `off` / `streaming` / `idle` (default `idle`) |
| `notices.cacheMisses` (default false) | Show a notice when a response re-bills a large part of the cache |
| `notices.cacheWarming` (default false) | Show the cost of warm requests |
| `transport` | `auto` (default) / `sse` / `websocket` / `websocket-cached`. For Codex, `auto`/`websocket-cached` enable `previous_response_id` delta continuation |
| `AWS_BEDROCK_FORCE_CACHE=1` | Force Bedrock cache points (application inference profiles) |
| models.json `compat` | `supportsLongCacheRetention`, `promptCacheKeyMode`, `sessionAffinityFormat`, `sendSessionAffinityHeaders`, `cacheControlFormat`, `supportsCacheControlOnTools`, `supportsExplicitPromptCacheMode`, `supportsMessageThreads`, plus per-model `promptCache` TTLs (`docs/models-configuration.md:52,139-173`) |

`/session` shows the cache-warming status and the next decision (`cache-warmer.js:256-271`).

## Not confirmed

- Whether Anthropic's public API documents the `message-threads-2026-08-12` / `inline-tools-2026-09-15` betas. I
  only saw them in pi's code.
- Whether the Codex WebSocket `previous_response_id` path gives better cache hits than a plain `prompt_cache_key`.
  The code only says continuation "still works".
- I read no runtime traffic. Everything above is from static reading of the installed JS.
