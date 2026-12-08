# LiteLLM and prompt caching: findings (checked 2026-12-05)

**Sources**
- Code: `vendor/litellm`, a shallow clone of BerriAI/litellm `main` at **eb9dffd4ca56** (2026-12-05), `pyproject.toml` version **1.114.0**. The shallow clone has no tags, so I have not checked which tag this commit is.
- Docs: the docs are no longer in the main repo (there is no `docs/my-website`). They now live in **BerriAI/litellm-docs**, cloned to `vendor/litellm-docs` at **4447b196** (2026-12-04).
  - In these notes, `D:` paths are relative to `vendor/litellm-docs/docs/`.
  - All other paths are relative to `vendor/litellm/litellm/`.
- I read the code. I made no calls to live providers.

## TL;DR

LiteLLM gives every provider one way to *write* cache hints and one way to *read* cache usage:
- **Writing:** Anthropic-style `cache_control` on messages, plus gateway-side `cache_control_injection_points`.
- **Reading:** OpenAI-shaped `usage.prompt_tokens_details.cached_tokens`, plus `cache_read_input_tokens` and `cache_creation_input_tokens`. Cost is computed from per-model cache read and write prices.

That does not make caching provider-agnostic. What one `cache_control` mark does depends on the provider:

| Provider | What a `cache_control` mark becomes |
|---|---|
| Anthropic, Vertex Claude, Bedrock invoke | Native `cache_control`, passed as is |
| Bedrock Converse | A `cachePoint` block |
| OpenAI before GPT-5.6, Azure, DeepSeek | Removed. These providers cache automatically. |
| OpenAI GPT-5.6+ | `prompt_cache_breakpoint` |
| OpenRouter | Kept only for Claude, Gemini, MiniMax and GLM model names |
| Gemini, Vertex Gemini | A **separate, billed `cachedContents` resource**. This turns off Gemini's free implicit caching for that prefix. |

Cache *hits* also stay specific to each provider, account and deployment. LiteLLM can only steer requests toward a warm cache (the `prompt_caching`, `session_affinity` and `deployment_affinity` router checks). Any fallback to another provider or model starts with a cold cache.

---

## 1. How a `cache_control` mark is translated for each provider

### Anthropic (`anthropic/`, `/chat/completions` → Messages API)
- **System messages.** Only the *leading* run of system messages becomes the top-level `system`. Each block's `cache_control` is copied:
  - `llms/anthropic/chat/transformation.py:2532-2585`: `if "cache_control" in system_message_block: ...["cache_control"] = ...`
  - Called with only the leading run at `:2875`.
  - Later system messages are kept in place as user turns (`place_mid_conversation_system`, `:2880`), so they do not reorder the prefix.
- **Content blocks.** `add_cache_control_to_content` copies the mark onto text, image, document and file blocks (`litellm_core_utils/prompt_templates/factory.py:2637-2652`). A string-content message with a message-level `cache_control` becomes one text block that carries it (`factory.py:3658-3673`). Tool results keep their mark too (`factory.py:2163-2190`).
- **Tools.** `tool.cache_control` or `tool.function.cache_control` is copied onto the Anthropic tool (`anthropic/chat/transformation.py:1535-1548`). A top-level `cache_control` (Anthropic's automatic caching) is passed through (`:2472-2474`).
- **TTL.** `{"type":"ephemeral","ttl":"1h"}` is passed through unchanged, and no beta header is added for it (a grep for `extended-cache-ttl` finds only GitHub Copilot).
- **The 4-breakpoint limit.** Under `drop_params`, LiteLLM drops the *oldest* marks first (`transformation.py:2748-2800`, which calls `messages_within_cache_control_cap` in `integrations/anthropic_cache_control_hook.py:1989-2016`). Without `drop_params`, a request with more than 4 marks reaches Anthropic and gets a 400.

### Vertex Claude and Azure AI Claude
- `VertexAIAnthropicConfig(AnthropicConfig)` (`llms/vertex_ai/vertex_ai_partner_models/anthropic/transformation.py:83`) inherits the Anthropic translation above, so marks are kept.
- One difference: `should_strip_billing_metadata() -> True` (`:112`). Claude Code's `x-anthropic-billing-header:` system block (`constants.py:672`) is dropped before the request goes upstream. That is also true for Bedrock invoke and Azure AI.

### Bedrock
- **Invoke (Claude):** `AmazonAnthropicClaudeConfig(AmazonInvokeConfig, AnthropicConfig)` (`llms/bedrock/chat/invoke_transformations/anthropic_claude_transformation.py:87`). The Anthropic body is sent as is, `cache_control` included, with the billing block stripped (`:140`).
- **Converse:** each `cache_control` becomes a separate `cachePoint` block placed *after* the marked block.
  - `llms/bedrock/chat/converse_transformation.py:1912-1949`: `CachePointBlock(type="default")`, plus `ttl` (`"5m"` or `"1h"`) only when `bedrock_cache_point_ttl_supported`.
  - Tools: `factory.py:6643-6665` (`add_cache_point_tool_block`). Tool messages: `factory.py:5974-5990`.
- **Which models get `cachePoint` blocks.** `bedrock_model_accepts_cache_points` decides (`llms/bedrock/common_utils.py:1734-1830`):
  - OpenAI-family models on Bedrock never get them.
  - Otherwise `supports_bedrock_converse_cache_point` decides, with the deployment's value taking precedence over the cost map.
  - Otherwise `supports_prompt_caching` decides.
  - A model the cost map does not list (for example an inference-profile ARN) keeps getting them.
  - Documented in D:`completion/prompt_caching.md:663-678`.

### Gemini and Vertex Gemini (`gemini/`, `vertex_ai/`, `vertex_ai_beta/`)
Yes: a `cache_control` mark becomes an explicit `cachedContents` resource. The steps:
1. `separate_cached_messages` (`llms/vertex_ai/context_caching/transformation.py:175-219`) splits the messages. The cached set is the **whole prefix up to the first continuous block of marked messages**, including the leading system run.
2. LiteLLM computes a cache key from the cached messages, `tools`, `tool_choice` and the model (`vertex_ai_context_caching.py:58-64`, using LiteLLM's response-cache `get_cache_key`).
3. It looks the key up in an in-process memo, `KnownCachedContents` (`:365`). On a memo miss it **lists `cachedContents`** with pagination and matches on `displayName == cache_key` (`check_cache`, `:328-427`).
4. If nothing matches, it POSTs `CachedContentRequestBody{contents, model, displayName=cache_key, ttl?, system_instruction, tools, toolConfig}` (`transformation.py:249-296` and `vertex_ai_context_caching.py:640-694`).
5. The `ttl` comes from `cache_control.ttl`, converted to seconds (`transformation.py:61-114`).
6. `tools` and `tool_choice` are **removed from the generateContent request** because they now live in the cache (`:634-635`).
7. The request is sent with only the uncached tail plus `cachedContent: <name>` (call sites: `llms/vertex_ai/gemini/transformation.py:1737` sync and `:1880` async).

When LiteLLM skips this:
- The model is flagged `supports_explicit_context_caching: false`.
- The cached block ends on a model turn.
- The prefix is below the model's minimum token count.
- A cached turn links web media that Gemini fetches itself.

See `_context_caching_skip_reason` (`:231-253`).

The tokens used to create the cache are recorded as `logging_obj.vertex_ai_cache_creation_input_tokens` (`:113-115`).

**Storage cost is not billed.** The cost map has no field for cache storage (a grep for `storage` in `model_prices_and_context_window.json` finds nothing), so LiteLLM never reports Gemini's hourly storage charge. **Docs warning:** D:`tutorials/prompt_caching.md:33-39` and D:`completion/prompt_caching.md:690-694`.

### OpenAI, Azure, DeepSeek
- **OpenAI (`openai/`) going to api.openai.com:**
  - `remove_cache_control_flag_from_messages_and_tools` removes `cache_control` from messages and tools (`llms/openai/chat/gpt_transformation.py:539-551`).
  - With a **custom `api_base`** (vLLM, another gateway), `cache_control` is *kept* (`_should_preserve_cache_control_for_endpoint`, `:581-594`).
- **GPT-5.6 and newer** (cost-map flag `supports_prompt_cache_breakpoint`, otherwise inferred from the GPT version in the model name):
  - Each `cache_control` is rewritten as `prompt_cache_breakpoint: {"mode":"explicit"}` (`:600-668`).
  - The decision is made in `targets_openai_prompt_cache_breakpoint` (`hook.py:956-989`). It applies to api.openai.com only, unless `prompt_cache_options` is set.
- **Azure** uses the parent class's removal. `prompt_cache_key` is supported, but `prompt_cache_retention` is **not** in Azure's supported-parameter list (`llms/azure/chat/gpt_transformation.py:150-163`). I did not check whether it is dropped or raises an error.
- **DeepSeek:** `DeepSeekChatConfig(OpenAIGPTConfig)` (`llms/deepseek/chat/transformation.py:72`), so marks are removed and caching is automatic.

### OpenRouter
- `cache_control` is kept only when the model name contains `claude`, `gemini`, `minimax`, `glm` or `z-ai` (`llms/openrouter/chat/transformation.py:58-72, 119-128`).
- A message-level mark is moved onto the last content block (`:130-187`).
- For every other model, the mark is removed.

---

## 2. `cache_control_injection_points`

**Type.** Defined in `types/integrations/anthropic_cache_control_hook.py:13-35`:
```python
{"location": "message", "role": "user"|"system"|"assistant"|None, "index": int|str|None, "control": {...}|None}
{"location": "tool_config", "control": {...}|None}
```

**Proxy config.** Set per deployment under `litellm_params.cache_control_injection_points` (D:`tutorials/prompt_caching.md:106-120, 331-366`). You can also send it in the request body, because it is an ordinary completion kwarg. It is in `LITELLM_ONLY_PARAMS` (`utils.py:6913`), so it is never sent upstream.

**Where it is implemented**
- `main.py:848` calls `AnthropicCacheControlHook.maybe_seed_default_injection_points`.
- The prompt-management hook then calls `get_chat_completion_prompt` (`hook.py:835-954`), which calls `_apply_message_injections` (`:1091-1151`).
- `/v1/messages` uses `apply_to_anthropic_messages_request` (`:1398`).
- `tool_config` is placed during the provider transform: `tools_marked_for_a_tool_config_point` (`llms/anthropic/common_utils.py:467-490`), which marks the last tool that is not a tool-search tool and not deferred.

**Rules**
- `index` targets exactly one message. A negative index counts from the end; an out-of-range index logs a warning and is skipped (`hook.py:1153-1183`).
- **`role` targets every message with that role** (`:1184-1187`). Marks are added from the oldest message, up to the 4-mark budget.
- A message the client already marked is left as is. Client marks count toward the limit.
- String content gets a message-level mark. List content gets the mark on the last block that can carry one (`:1220-1248`).
- `control` defaults to `{"type":"ephemeral"}`.

**Automatic injection (`enable_anthropic_prompt_caching` / `LITELLM_ENABLE_ANTHROPIC_PROMPT_CACHING`, plus `anthropic_prompt_caching_ttl`)**
- It adds `[{location: message, role: system}, {location: message, index: -1}]` (`hook.py:1582-1629`, defaults at `:1625-1626`).
- It stands down when the client already set `cache_control` and for Claude Code one-shot subagent calls.
- The code allows Claude on **`anthropic`, `bedrock`, `vertex_ai` and `azure_ai`** (`llms/anthropic/common_utils.py:423-436`). The docs say only anthropic/ and bedrock/ (D:`tutorials/prompt_caching.md:79-80`), so the docs are behind the code.

---

## 3. How usage is normalized and costed

**Anthropic** (`anthropic/chat/transformation.py:3340-3440`)
- `prompt_tokens = input_tokens + cache_creation_input_tokens + cache_read_input_tokens`. This is OpenAI's convention: the prompt count includes cached tokens.
- `prompt_tokens_details = {cached_tokens: cache_read, cache_creation_tokens: cache_creation, cache_creation_token_details: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}, text_tokens: uncached}`.
- `Usage` also keeps the top-level `cache_creation_input_tokens` and `cache_read_input_tokens`.

**Bedrock Converse** (`converse_transformation.py:3234-3280`)
- Same shape: `prompt_tokens = inputTokens + cacheReadInputTokens + cacheWriteInputTokens`.

**Gemini** (`vertex_and_google_ai_studio_gemini.py:3115-3116`)
- `cachedContentTokenCount` → `cached_tokens`, for both implicit and explicit hits.

**DeepSeek and generic providers** (`types/utils.py:2068`, `Usage.__init__`, around `:2147-2167`)
- `prompt_cache_hit_tokens` and `cache_read_input_tokens` are folded into `prompt_tokens_details.cached_tokens`.
- `cache_creation_input_tokens` becomes `cache_write_tokens`.

**Cost** (`cost/shared/utils.py`)
- `generic_cost_per_token` (`:990-1029`) now prices through the Rust engine (`RustPrices`).
- The readable breakdown is in `get_token_type_cost_breakdown` (`:1193-1265`): `cache_read_tokens × cache_read_input_token_cost`, and cache writes priced by `calculate_cache_writing_cost` (`:446-475`).
  - TTL buckets map to price keys (`:43-50`): `5m`/`30m` → `cache_creation_input_token_cost`, `1hr` → `cache_creation_input_token_cost_above_1hr`, `12hr` → `cache_creation_input_token_cost_above_12hr`.
  - Writes with no TTL breakdown are billed at the base write rate.
  - Each field can also have `_above_200k_tokens`, `_batches`, `_flex` and `_priority` variants.
- Example cost-map entries (values per token):

| Model | Input | Cache read | Cache write | Write, longer TTL |
|---|---|---|---|---|
| `claude-sonnet-4-5` | 3e-6 | 3e-7 (0.1×) | 3.75e-6 (1.25×) | 1h: 6e-6 (2×) |
| `gpt-5.6` | 5e-6 | 5e-7 | 6.25e-6 | 12h: 1.25e-5 |
| `gpt-5` | — | 1.25e-7 | none (writes are free) | — |
| `deepseek/deepseek-chat` | — | 2.8e-8 | 0 | — |

---

## 4. Routing that keeps requests on a warm cache

**`prompt_caching` pre-call check:** `router_settings.optional_pre_call_checks: ["prompt_caching"]` (D:`tutorials/claude_code_prompt_cache_routing.md`). It is wired in `router_rust/steps/callbacks.py:358-363`. The check is `router_utils/pre_call_checks/prompt_caching_deployment_check.py`.

*On a successful request* (`async_log_success_event`, `:400-479`)
- Applies to completion and `anthropic_messages` calls; Responses calls use their own path.
- If the prompt reaches the model's minimum token count, LiteLLM stores `prefix-hash → model_id`.
- The pin's TTL is 300 s, or 3600 s when the marks carry `ttl:"1h"` and the model prices 1h writes (`:232-242`; `prompt_caching_cache.py:37-38`).

*Before routing* (`async_preferred_deployment_id`, `:277-395`)
- LiteLLM recomputes the prefix keys and filters the healthy deployments down to the pinned one.
- First it *replays the automatic-injection defaults*, so the key matches what the success event will write (`:348-359`).

*What the key is made of* (`router_utils/prompt_caching_cache.py`)
- `extract_cacheable_prefix` (`:233-314`): the messages **up to and including the last block marked `cache_control`** (or `prompt_cache_breakpoint`).
- A SHA-256 chain over canonical JSON for each content block, with the cache markers left out. The chain is seeded with a hash of the tools with `cache_control` removed (`_positions_of`, `_seed`, `:144-184`).
- Key format: `deployment:<hex>:prompt_caching`.
- Lookback: up to `PROMPT_CACHE_LOOKBACK_POSITIONS=20` earlier block positions (`constants.py:553`). This mirrors Anthropic's 20-block lookback.

*Where pins live*
- In a `DualCache` (in-memory, plus Redis when the router has Redis) (`callbacks.py:166-169`), so they are shared across instances only with Redis.

*What the check depends on and when it does nothing*
- It needs explicit marks. A request with no `cache_control` and no automatic injection has no cacheable prefix, so no pin.
- It skips priority groups and requests with `_target_order`.
- It never returns a deployment already tried in this request (`:390-393`).

**Related checks**
- **`deployment_affinity`:** pins on a hash of the API key; meant for implicit caching (`router_utils/pre_call_checks/deployment_affinity_check.py:1-12`).
- **`session_affinity`:** pins on `x-litellm-session-id` or a vendor session header such as `x-claude-code-session-id` (D:`routing.md:969-1060`).
- **`kubernetes_pod_discovery`:** rendezvous hashing of session to pod, for self-hosted KV caches (D:`proxy/cache_aware_routing.md`).
- **Auto-router:** session and deployment affinity, and cache-aware cost prediction (`llms/anthropic/cache_aware_routing.py`, D:`auto_router/prompt_caching.md`).

---

## 5. Passing cache parameters through

- **`prompt_cache_key` and `prompt_cache_retention`:** supported OpenAI parameters (`gpt_transformation.py:306-307`; D:`completion/prompt_caching.md:197-267`). Azure supports only `prompt_cache_key` (see above).
- **`/v1/messages` → OpenAI Responses:** Claude Code's `metadata.user_id` JSON `session_id` becomes `prompt_cache_key` (`llms/anthropic/messages/responses_adapters/transformation.py:1332-1336`, `messages/utils.py:214-226`).
- **Anthropic `ttl:"1h"`:** passed through unchanged on `/chat/completions` (Anthropic, Vertex, Bedrock invoke). On Bedrock Converse it is kept only for models with `supports_bedrock_prompt_cache_ttl`. On Gemini it becomes the `cachedContents` `ttl`.
- **`/v1/messages` when the backend is not Anthropic:**
  - **Native backends** (anthropic, bedrock, vertex_ai, …): `cache_control` is forwarded as sent (D:`anthropic_unified/native_passthrough.md:52`).
  - **Translated through the chat adapter:** `cache_control` is kept **only** if `target_consumes_cache_control(model)` is true, meaning a Claude model, a Bedrock ARN, any model name containing `"gemini"`, or a Bedrock model known to accept cache points (`llms/anthropic/messages/adapters/transformation.py:568-601, 873-881`). Otherwise it is dropped.
    - **Consequence:** Claude Code sending to a Gemini deployment through `/v1/messages` will create explicit `cachedContents`.
  - **Translated to OpenAI Responses:** Anthropic marks become `prompt_cache_breakpoint` for GPT-5.6+ (D:`tutorials/prompt_caching.md:136-170`).
  - **Opt-in native passthrough** (`model_info.supported_endpoints: ["/v1/messages"]` on an OpenAI-compatible server): `cache_control` is reduced to `{"type":"ephemeral"}` (ttl stripped) unless `model_info.cache_control_ttl: true` (`llms/anthropic/messages/native/handler.py:350-364`, `llms/openai_like/messages/transformation.py:30-34`).

---

## 6. Things in LiteLLM that can break a prefix cache

1. **Fallbacks across providers or models.** Every fallback starts with a cold cache. The injection hook runs again for each fallback in that model's own marker style (`main.py:881`, `each_fallback_writes_its_own_cache_dialect`), but nothing carries the cache over.
2. **Load balancing across deployments** (keys, accounts, regions, Azure resources, Anthropic workspaces). Caches are scoped to the upstream credential, so the default shuffle spreads a conversation over several cold caches.
   - Fix: `prompt_caching` (explicit marks), or `session_affinity` / `deployment_affinity` (implicit caching).
   - Pins are local to each process unless Redis is configured.
   - D:`tutorials/prompt_caching.md:48-56` states the scope: the cache belongs to the provider credential, not the LiteLLM key.
3. **`role:` injection points.** These mark the *oldest* messages of that role first and stop at 4 marks, so a `role: user` point never advances with the conversation (`hook.py:1184-1187`, `1091-1151`). Use `index: -1` instead.
4. **More than 4 marks under `drop_params`.** LiteLLM silently drops the oldest marks (`hook.py:1989-2016`), which moves the breakpoints.
5. **Gemini injection points.** These replace free implicit caching with billed, stored `cachedContents`. The cache key covers the whole prefix *plus tools and tool_choice*, so any change to the tools creates a new cache object.
   - The lookup lists `cachedContents` on every miss in the in-process memo, which adds latency.
   - The memo is per process. Across replicas, the `displayName` match in the list call prevents duplicate caches.
6. **Content LiteLLM adds or removes**
   - Claude Code's `x-anthropic-billing-header:` system block is removed for Bedrock, Vertex and Azure AI (`should_strip_billing_metadata`). This is deterministic, so it does not hurt caching.
   - `chatgpt/` *prepends* the Codex default instructions to `instructions` (`llms/chatgpt/responses/transformation.py:137-143`). This is also deterministic.
   - Anthropic adds a dummy tool when the history has tool blocks but `tools` is missing (`transformation.py:2806-2807`). This changes the tools prefix only when a client sometimes sends `tools` and sometimes leaves it out.
7. **Reordering**
   - Off by default: `openai_system_messages_first` (`__init__.py:347`, `gpt_transformation.py:701-708`) hoists system and developer messages on OpenAI and Azure. It is designed to *stabilize* the prefix. It does change the meaning of the conversation.
   - Anthropic hoists only the leading system run. Later system messages stay in place as user turns.
   - I did not see LiteLLM reorder tools or messages anywhere else, but I did not audit every provider transform.
8. **Changing tool schemas:** for OpenAI, tool `parameters` are rewritten: combinators are flattened and patterns Python cannot compile are dropped (`gpt_transformation.py:670-700`). The rewrite is deterministic, but it differs from what the client sent.
9. **Prefix-hash router key:** the router key leaves out cache markers but includes everything else, so a non-deterministic field in an early block (timestamps, ids) breaks routing affinity as well as the provider cache.

---

## 7. ChatGPT / Codex subscription provider (`chatgpt/`)

Yes, there is one. Docs: D:`providers/chatgpt.md`. Code: `llms/chatgpt/`.

**How it works**
- It sends requests to `https://chatgpt.com/backend-api/codex`, natively on the Responses API.
- `/chat/completions` is bridged to Responses.
- It authenticates with an OAuth device-code flow. The tokens are stored in `~/.config/litellm/chatgpt/auth.json`, or in `CHATGPT_TOKEN_DIR` / `CHATGPT_AUTH_FILE`.
- One login is shared by the whole proxy, and every key and user is billed to that account.
- The cost map records spend as $0.

**Configuration**
```bash
python -c "from litellm.llms.chatgpt.authenticator import Authenticator; Authenticator().get_access_token()"  # sign in once, outside the proxy
```
```yaml
model_list:
  - model_name: codex
    model_info: {mode: responses}
    litellm_params: {model: chatgpt/<model your plan serves>}
```

**Caching behaviour** (code only; I did not test it)
- The request body is reduced to an allow-list that **does not include `prompt_cache_key`** (`responses/transformation.py:151-166`).
- Instead, a `session_id` *header* is set (`common_utils.py:250-268`), chosen by `get_chatgpt_session_id` (`:396-420`) in this order:
  1. the caller's LiteLLM session id or a requested session id;
  2. `prompt_cache_key` (hashed if it is not safe to put in a header);
  3. `litellm_session_id`, `litellm_trace_id` or `litellm_call_id`;
  4. a random uuid.
- **Consequence:** without a session id or `prompt_cache_key`, the header can change on every request (the per-call `litellm_call_id`).
- I could not confirm how the ChatGPT backend uses `session_id` for cache routing.
- `store` is forced to `false` and `stream` to `true`. `reasoning.encrypted_content` is added to `include`.

---

## Could not confirm
- Which release tag this commit belongs to (the shallow clone has no tags), and whether PyPI's latest release equals 1.114.0.
- Whether a deployment-level `prompt_cache_retention` / `prompt_cache_key` in `litellm_params` reaches OpenAI. The docs show `prompt_cache_options` working this way; the other two are untested.
- What happens to `prompt_cache_retention` on Azure: dropped or an error.
- Google's default `cachedContents` TTL when no `ttl` is sent (Google documents 1 h; I did not check this in code).
- How the ChatGPT backend uses the `session_id` header for caching.
- Any live behaviour. Everything here comes from reading the code and docs.
