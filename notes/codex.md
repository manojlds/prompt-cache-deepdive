# OpenAI Codex CLI and prompt caching

Source: `vendor/codex` is a shallow clone of tag **`rust-v0.174.0`** (commit `2d42293d1d32`), the same version as the installed `codex-cli 0.174.0`.
Paths below are relative to `vendor/codex/codex-rs/`. Line numbers refer to that tag.

"Probe" means a local run on 2026-12-05. I ran `codex exec` (0.174.0, ChatGPT login) against a stub on `127.0.0.1:8899`.
The stub logged each request's path, its headers (auth values redacted) and its body. It refused every request, so nothing reached OpenAI's inference endpoint.
The captures are in the scratchpad, not the repo.

---

## 1. Endpoint and base URL

**Default base URL depends on the auth mode.** `ModelProviderInfo::to_api_provider` (`model-provider-info/src/lib.rs:475-492`):

```rust
let default_base_url = if matches!(auth_mode, Some(AuthMode::Chatgpt | AuthMode::ChatgptAuthTokens | ...)) {
    CHATGPT_CODEX_BASE_URL            // "https://chatgpt.com/backend-api/codex"  (lib.rs:88)
} else { "https://api.openai.com/v1" };
let base_url = self.base_url.clone().unwrap_or_else(|| default_base_url.to_string());
```

- With a ChatGPT login, the endpoint is `POST https://chatgpt.com/backend-api/codex/responses`. The WebSocket uses the same path. The probe confirmed both paths, plus `GET .../codex/models?client_version=0.174.0` for the model catalog.
- With an API key, the endpoint is `https://api.openai.com/v1/responses`.

**How to override the base URL:**

| Knob | Effect |
|---|---|
| `openai_base_url = "..."` (top-level `config.toml` key, or `-c openai_base_url=...`) | Sets the built-in `openai` provider's `base_url` (`config_toml.rs:449-450`, `core/src/config/mod.rs:4286-4292`, `built_in_model_providers(openai_base_url)` at `model-provider-info/src/lib.rs:771-775`). An explicit `base_url` wins over the auth-mode default, **including for ChatGPT login** (`lib.rs:490-493`). |
| `[model_providers.openai] base_url = ...` | **Ignored.** Only `model_catalog_url` is honoured for the built-in `openai` id (`lib.rs:815-835`, comment: "Keep the built-in identity, inference routing, and authentication"). |
| `chatgpt_base_url` | Covers the *non-inference* ChatGPT backend (`https://chatgpt.com/backend-api/`, `model-provider/src/chatgpt_base_url.rs:6`): connectors/apps, workspace routing, statsig, and so on. It does **not** change the `/codex/responses` URL. |
| `OPENAI_BASE_URL` env var | **Not read by core inference in 0.174.** The only reader is the sandbox network-proxy credential broker (`network-proxy/src/credential_broker/providers/openai.rs:14`). |
| `CODEX_OSS_BASE_URL` | Only for the `--oss` providers (`lib.rs:924`). |
| Project-local `.codex/config.toml` | Cannot set `openai_base_url`, `chatgpt_base_url`, `model_provider(s)` and similar keys. They are on a denylist (`config/src/loader/mod.rs:101-117`). Use the user config or `-c`. |

**Workspace routing can rewrite the host.** For ChatGPT auth, `route_responses_api_provider` (`model-provider/src/provider.rs:253-292`) may call `apply_workspace_routing` (`model-provider/src/workspace_routing.rs:40-75`). That call replaces scheme, host and port with a discovered `https` backend origin.
It applies only when the provider URL is "workspace-bound": it equals `CHATGPT_CODEX_BASE_URL`, or its origin equals the `chatgpt_base_url` origin (`app-server/src/request_processors/account_processor/workspace_routing.rs:545-563`).
So **set only `openai_base_url` to the proxy. Do not also point `chatgpt_base_url` at it**, or a routed workspace account could have its requests redirected past the proxy.

**WebSockets are on by default, and the Responses WebSocket opens first.** The built-in OpenAI provider has `supports_websockets: true` (`lib.rs:612`). The old `responses_websockets*` feature flags are `Stage::Removed` (`features/src/lib.rs:2586-2597`), so you cannot switch WebSockets off with `--disable`.
If the WebSocket handshake returns **HTTP 426 Upgrade Required**, Codex switches to HTTP for the rest of the session at once (`core/src/client.rs:1966-1974`, `2470-2478`). Any other failure is retried up to `stream_max_retries` before it falls back (`core/src/responses_retry.rs:134-148`).
The probe confirmed both behaviours. An HTTP/1.0 response produced 5 reconnects and then the message "Falling back from WebSockets to HTTPS transport". A 426 produced 1 WebSocket attempt and then a POST straight away.

### Routing a ChatGPT-login `codex exec` through `http://127.0.0.1:8899` (verified with the probe)

```bash
codex exec -c 'openai_base_url="http://127.0.0.1:8899/backend-api/codex"' --json "..."
# or, persistent, in ~/.codex/config.toml (user layer, not project):
# openai_base_url = "http://127.0.0.1:8899/backend-api/codex"
```

- Keep the `/backend-api/codex` suffix. `supports_codex_backend_routes()` checks for it (`model-provider-info/src/lib.rs:716-723`), and the proxy can then forward the path unchanged to `https://chatgpt.com`.
- The proxy sees the `authorization: Bearer <ChatGPT access token>` and `chatgpt-account-id` headers and must forward them. Plain `http://` to localhost is accepted; the probe received the POST.
- The request body is **zstd-compressed** (`content-encoding: zstd`). Decompress it before logging.
- To log full HTTP bodies, either answer `GET /backend-api/codex/responses` with `Upgrade: websocket` by returning **426**, which forces HTTP/SSE, or proxy the WebSocket and log its `response.create` frames.
- `/codex/models` also goes through the proxy. Forward it too, otherwise the model catalog refresh logs a 404 error.

## 2. Cache-related request fields and headers

Every request is built in `ModelClient::build_responses_request` (`core/src/client.rs:1255-1407`):

```rust
let mut include = vec!["reasoning.encrypted_content".to_string()];      // 1343
if self.state.output_token_replay_enabled && is_openai { include.push("output.encrypted_content") } // 1344-1345
...
store: false,                                                          // 1393
prompt_cache_key: self.prompt_cache_key(responses_metadata),           // 1398
prompt_cache_options: prompt.prompt_cache_ttl.map(|ttl| PromptCacheOptions { ttl }), // 1399-1401
```

- **`prompt_cache_key` is sent.** The default policy is `PromptCacheKey::SessionDerived` (`core/src/thread_manager.rs:348-358`). `session_derived_cache_key` (`client.rs:811-823`) returns the session id, which equals the **root thread id** (`core/src/session/session.rs:1012-1021`: "session_id is equal to the root thread's ID").
  - The probe confirmed this: `prompt_cache_key` equals the `thread_id` from `thread.started`, and equals both `session-id` and `thread-id` headers.
  - Overrides: Guardian reviewers use `guardian:<parent_thread_id>` (`ext/guardian-reviewer/src/session.rs:18-30`). Internal sessions use `<source>:<parent_thread_id>` (`client.rs:818-822`). Ephemeral forks reuse the source session's id (`session.rs:984-997`, `1955-1960`). Subagents inherit the root's session id. Hosts may set `Custom` or `Omit` (`thread_manager.rs:351-357`), but 0.174 only ever uses the default (`thread_manager.rs:468`).
- **Headers** (`codex-api/src/requests/headers.rs:27-36`, `client.rs:1796-1820`): `session-id` and `thread-id` (hyphenated in 0.174; there is no `conversation_id` header), plus `x-client-request-id` (the thread id), `x-codex-window-id`, `x-codex-turn-metadata` (JSON), `x-codex-turn-state` (a sticky-routing token replayed within a turn, `client.rs:396-409`, `2977-3005`), `originator: codex_exec`, `x-codex-exclude`, and `x-codex-beta-features`.
  - Source comment at `client.rs:825-826`: *"ChatGPT derives cache affinity from the Responses session-id header."* For the ChatGPT backend, then, the header matters as well as `prompt_cache_key`.
- **`store: false`** is hard-coded (`client.rs:1393`). The probe body has `"store": false`.
- **`include: ["reasoning.encrypted_content"]`** is always sent (probe confirmed). Encrypted reasoning items are replayed in later inputs, which is how a stateless conversation keeps its reasoning.
- **`previous_response_id`**: the HTTP struct `ResponsesApiRequest` has **no such field** (`codex-api/src/common.rs:407-438`). Only the WebSocket `ResponseCreateWsRequest` has one (`common.rs:475`). See §5.
- **`prompt_cache_retention`**: not used under that name. Codex sends `prompt_cache_options: {ttl: "30m" | "12h"}` (`common.rs:401-405`, `protocol/src/turn_input.rs:277-284`), but only when a turn sets `prompt_cache_ttl`. Both app-server and exec pass `prompt_cache_ttl: None` (`app-server/src/request_processors/turn_processor.rs:782`), so the field is **omitted for CLI/TUI/exec**. The probe body had no `prompt_cache_options`.
- `client_metadata` carries `session_id`, `thread_id`, `turn_id`, `x-codex-window-id`, `x-codex-turn-metadata` and other fields (probe; `core/src/responses_metadata.rs`). These are request metadata, not prompt content.

## 3. How a request is built each turn

**Over HTTP it is stateless: the full input goes out every request.** `build_responses_request` takes `prompt.get_formatted_input_for_request` (the whole history) and **prepends** the tool and instruction prefix:

```rust
// client.rs:1286-1309
if model_info.use_responses_lite { prefix.push(ResponseItem::AdditionalTools{ role:"developer", tools, .. }) ; None }
else { Some(create_tools_raw_json_for_responses_api(&prompt.tools)?) }      // normal `tools` field
if !prompt.base_instructions.text.is_empty() {
    prefix.push(BaseInstructionsFragment(prompt.base_instructions.text)) // role "developer"
}
input.splice(0..0, prefix);
```

- In 0.174 **there is no top-level `instructions` field** (the struct at `common.rs:407-438` has none). The base prompt travels as a **`developer` message inside `input`** (`core/src/context/base_instructions.rs:10-60`, role `"developer"` at line 46).
- **Responses Lite**: with `gpt-5.6-sol` (the user's model) the catalog sets `use_responses_lite`. Tools then go in an `additional_tools` input item, not the `tools` field, and the request carries `x-openai-internal-codex-responses-lite: true` (`add_responses_lite_header`, `client.rs:3023-3030`; probe confirmed). `reasoning.context` is set to `all_turns` (`client.rs:1249-1251`).

**Order the probe observed** (first request, `codex exec "say hi"`, with an `AGENTS.md` in the cwd):

| # | item | role | size (chars) | volatility |
|---|---|---|---|---|
| 0 | `additional_tools` (namespaces `functions`, `collaboration`) | developer | ~37k JSON | byte-identical across two separate sessions |
| 1 | base instructions ("You are Codex, an agent based on GPT-5...") | developer | 17.7k | stable per model |
| 2 | `<skills_instructions>`, `<permissions instructions>`, `<apps_instructions>`, `<plugins_instructions>`, `<tools>` (deferred MCP namespaces, names only), `<recommended_plugins>` | developer | ~13k | stable per config |
| 3 | `<multi_agent_role>` | developer | 2.3k | stable |
| 4 | `<multi_agent_mode>` | developer | 0.3k | stable |
| 5 | `# AGENTS.md instructions for <cwd>` and then `<environment_context>` | user | small | cwd, shell, **`current_date` (day)**, timezone, filesystem permissions |
| 6 | the user prompt | user | | |

- The world-state sections come from `Session::build_world_state_for_step` (`core/src/session/world_state.rs:114-330`), for example `AgentsMdState` at line 282.
- **Nothing volatile sits before the environment block.** The only time-varying field is `<current_date>`, at day granularity (`local_time_context` at `core/src/session/turn_context.rs:1044-1052`). It sits after roughly 60k characters of stable prefix.
- **Changes are appended, not rewritten.** The world state keeps a snapshot baseline and renders only *diffs* as new items (`core/src/context/world_state/mod.rs:359-428`, `render_history_diff` at `:683`, used from `core/src/context_manager/history.rs:647-660`).
  - A changed date, cwd, network or permission setting emits a new `<environment_context>` update later in the history (`core/src/context/world_state/environment.rs:197-259`; tests `session/tests.rs:10365`, `:10486` "emits_environment_item_for_time_changes").
  - Without that, the earlier prefix stays byte-stable, which is good for prefix caching.
- **Possible caveats (unconfirmed effect on the cache):**
  - Each input item carries an `id` (`msg_...`, `at_...`) and `internal_chat_message_metadata_passthrough` (`turn_id`, `create_time`). Both differed between two sessions for identical content.
  - Within one session the ids should stay fixed once an item is stamped (`stamp_response_item_for_history`, `core/src/session/mod.rs:4168-4172`).
  - I could not confirm whether the backend's prefix hashing ignores these fields. Codex itself ignores them when it checks for an incremental WebSocket request (`response_items_equal_ignoring_internal_metadata`, `client.rs:570-588`).
- **Tools:** the probe found the tool JSON byte-identical across sessions. MCP/app tools are "deferred": only their namespace names appear in the `<tools>` developer text, not full schemas. That keeps the tool block stable while connectors vary. I did not trace the full ordering code.

## 4. Compaction

- **Remote compaction "v2" is the default for the OpenAI provider** (`model-provider/src/capabilities.rs:33-43`: `remote_compaction = V2` if `is_openai()`). It is dispatched in `core/src/session/turn.rs:1965-2028`. Local summarisation (`run_inline_auto_compact_task`) is only the fallback for `Unsupported` providers. The probe headers carry `x-codex-beta-features: remote_compaction_v2`.
- **There is no separate `/compact` endpoint.** v2 sends a normal `/responses` request built from the **same prefix** (tools, base instructions, full history, same `prompt_cache_key`). It appends a trailing `ResponseItem::CompactionTrigger {}` item (`core/src/compact_remote_v2_attempt.rs:196-256`, push at line 254).
  - The output schema is kept deliberately: "Preserve the cached output-format prefix except for known legacy compaction models" (`:209`).
  - So **the compaction request itself should hit the conversation's cache**.
- Afterwards, history is replaced by the compaction output plus retained items (`compact_remote_v2.rs:607-760`). The tools and base-instruction prefix stay identical, but everything after it is new, so the cache restarts from the end of the stable prefix.
- **Auto-compact** triggers at `min(config auto_compact_token_limit, 90% of context window)` (`protocol/src/openai_models.rs:575-586`). It is configurable with `model_auto_compact_token_limit` and `model_auto_compact_token_limit_scope` (`core/src/config/mod.rs:688-692`).
- Manual `/compact` goes through `run_remote_compact_task` (`compact_remote_v2.rs:152`). The local path uses `SUMMARIZATION_PROMPT` and `SUMMARY_PREFIX` (`core/src/compact.rs:67-68`, `405`).

## 5. WebSocket transport and incremental input

- The Responses-over-WebSocket transport is the **default** (`responses_websocket_enabled`, `client.rs:1436-1443`), with beta header `OpenAI-Beta: responses_websockets=2026-02-06` (`client.rs:186`, `1744-1747`).
- **Incremental requests.** On a socket, if the new request has identical non-input fields, and its input extends the previous request's input plus the items the server returned, then Codex sends only the **delta** with `previous_response_id` (`get_incremental_items` and `prepare_websocket_request`, `client.rs:1835-1900`; payload at `2566-2608`).
  - Any change to model, tools, reasoning, `include`, `prompt_cache_key` or similar sends the full input again (`responses_request_properties_mismatch`, `client.rs:495-563`). So does shortened or edited input (`InputShortened` / `InputMismatch`).
  - The server holds the conversation state per connection; `store` stays `false`.
- **Prewarm**: a `response.create` with `generate: false` is sent at session or turn start (`client.rs:17-21`, `2792-2840`; `core/src/session/startup_prewarm.rs:516`). The first real request then chains from it with `previous_response_id`.
  - This probably also warms the prompt cache, but I could not confirm that from the client code alone.
- The socket is cached across turns on the `ModelClient` (`take_cached_websocket_session` and `store_cached_websocket_session`, `client.rs:862-877`). Only the sticky `x-codex-turn-state` is per turn.
- For caching, the WebSocket path cuts bytes on the wire and server-side re-tokenisation. Billing still reports `cached_tokens` for the prefix, through the same usage block. Over HTTP the full prefix is re-sent and must be matched by the prefix cache keyed on `prompt_cache_key` and `session-id`.

## 6. Reporting cached tokens

- **Parsing**: `response.completed.usage.input_tokens_details.cached_tokens` maps to `TokenUsage.cached_input_tokens`, and `cache_write_tokens` maps to `cache_write_input_tokens` (`codex-api/src/sse/responses.rs:133-156`). The struct is at `protocol/src/protocol.rs:2600-2617`, with helpers `cached_input()`, `non_cached_input()` and `blended_total()` = non-cached input + output (`protocol.rs:2783-2800`).
- **`codex exec --json`**: `turn.completed` carries `usage: {input_tokens, cached_input_tokens, cache_write_input_tokens, output_tokens, reasoning_output_tokens}` (`exec/src/exec_events.rs:60-73`).
  - The values are the **thread's cumulative total** (`last_total_token_usage.total`, from `ThreadTokenUsageUpdated`; `exec/src/event_processor_with_jsonl_output.rs:120-131`, `513-539`), summed over every request in the turn.
  - For the cache hit rate, use `cached_input_tokens / input_tokens`. `input_tokens` includes the cached ones.
- **Human `codex exec` output**: "tokens used" is the blended total, which excludes cached input (`exec/src/event_processor_with_human_output.rs:535-539`).
- **TUI**: the `/status` card shows `non_cached_input` and the blended total (`tui/src/status/card.rs:347-352`). The thread-usage row prints `"<n> input (<m> cached) + <k> output"` (`tui/src/status/thread_usage.rs:149-158`). The status line also reads `cached_input_tokens` (`tui/src/chatwidget/statusline_state/usage.rs:75-94`).

## Not confirmed

- Whether per-item `id`, `create_time` and `turn_id` metadata affect server-side prefix-cache matching.
- Whether WebSocket prewarm (`generate:false`) populates the prompt cache.
- The real `cached_tokens` values per turn. The probe never reached OpenAI; a forwarding proxy run is needed for that.
- The full tool-ordering algorithm. I only observed byte-identical tool JSON across two sessions.
