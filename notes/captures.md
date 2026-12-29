# What the harnesses sent (captured 2026-12-05)

Raw captures stay in `captures/` (gitignored: they hold each harness's full system prompt and local paths). This is
the summary. Each harness ran the same two-turn task in `experiments/sample-project`: first "what does median do with
an empty list", then, as a new process resuming the session, "how would you make it raise ValueError".

| Harness | Version | Model and login | Route through the proxy |
|---|---|---|---|
| Claude Code | 2.1.337 | Sonnet 5.5, Claude subscription | `ANTHROPIC_BASE_URL=http://127.0.0.1:8899` |
| Codex CLI | 0.174.0 | gpt-5.6-sol, ChatGPT login | `-c 'openai_base_url="http://127.0.0.1:8902/chatgpt/codex"'`; the proxy answers the WebSocket upgrade with 426 |
| pi | 1.8.0 | gpt-6.2-sol via `openai-codex` | a temporary `~/.pi/agent/models.json` with `providers.openai-codex.baseUrl` |
| OpenCode | 2.4.5 | gpt-6.2-sol via ChatGPT sign-in | `opencode.json`: `{"providers":{"openai":{"settings":{"baseURL":"…/chatgpt/codex","transport":"http"}}}}` |

## Usage per request

Prompt = everything the model read. Anthropic: `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`.
OpenAI: `input_tokens` (which includes `cached_tokens`).

| Harness | Request | Prompt | Cached (read) | Written |
|---|---|---:|---:|---:|
| Claude Code | first | 17,968 | 0 | 17,966 (1h TTL) |
| | after a tool call | 18,315 | 17,966 | 347 |
| | resumed, new process | 18,400 | 18,313 | 83 |
| | after a tool call | 18,663 | 18,396 | 265 |
| Codex | first | 16,488 | 11,136 | 0 |
| | after a tool call | 16,706 | 16,384 | 0 |
| | fresh session, first | 16,489 | 11,136 | 0 |
| | resumed, new process | 16,572 | 16,384 | 0 |
| pi | first | 1,924 | 0 | 0 |
| | after a tool call | 2,024 | 1,792 | 0 |
| | resumed, new process | 2,079 | 1,792 | 0 |
| OpenCode | first (an earlier session had warmed the prefix) | 7,917 | 7,680 | 0 |
| | after a tool call | 8,034 | 7,680 | 0 |
| | resumed, new process | 8,086 | 7,936 | 0 |

- The ChatGPT backend reported `cache_write_tokens: 0` on every request, and every `cached_tokens` value was a
  multiple of 128.
- `proxy/prefix_diff.py` found every capture append-only: each request starts with the whole previous one, once
  cache markers are stripped and a bare string is treated like a one-element text-block list.

## Where the cache instructions were

**Claude Code** (Anthropic Messages)
- `cache_control: {type: ephemeral, ttl: 1h}` on `system[1]` and `system[2]`, and on the newest block(s) at the end
  of `messages`: 4 breakpoints once the conversation has a few turns.
- `system[0]` is a billing header with the version; it carries no marker.
- The environment (date, working directory, whether it is a git repo, the skill list) is a `role: "system"` message
  right after the first user message, not part of the top-level system prompt.
- Tools found through tool search are announced in a `role: "system"` message at the end; the tool list keeps a
  `DeferredToolPlaceholder` and does not change.
- Top level: `thinking: {type: adaptive, display: omitted}`, `output_config.effort: medium`,
  `context_management.edits: [clear_thinking_20251015, keep: all]`.

**pi** (Anthropic Messages; this request got a 400 for credit, so only its shape is shown)
- `cache_control: {type: ephemeral}` (5 minutes) on the last real tool (skipping `__pi_deferred_placeholder__`), on
  the system prompt and on the newest user message.
- Top level `output_config.effort: low` (pinned; the real level travels in the messages) and
  `thinking.block_binding.prefix_mismatch_behavior: drop_block`.

**pi** (Codex backend, Responses API)
- `prompt_cache_key` = session id, `store: false`, `include: [reasoning.encrypted_content]`, no `instructions`.
- Input: an `additional_tools` item (the tools), a developer message (the system prompt), then the conversation.

**OpenCode** (Codex backend, Responses API)
- `prompt_cache_key` = session id (`ses_…`), `store: false`, top-level `tools` (11, sorted by name), no
  `instructions`; the system prompt is the first developer message in `input`.
- Headers include `session-id`, `x-session-affinity` and `x-opencode-session-id`.

**Codex** (Codex backend, Responses API)
- `prompt_cache_key` = thread id, `store: false`, no `instructions`, `parallel_tool_calls: false`,
  `reasoning.context: all_turns`.
- Input: `additional_tools`, the base prompt and skills/agent blocks as developer messages, then a user message with
  `AGENTS.md` and `environment_context`, then the conversation. Each item has a client-made, time-based id that
  differs per session; the first request of a fresh session still read 11,136 cached tokens.

## Claude Code, interactive (recorded 2026-12-08, Part 2)

Claude Code 2.1.339, Opus 5.5, Claude subscription, interactive session in a copy of `experiments/sample-project`,
routed with `ANTHROPIC_BASE_URL`. Two prompts: what `median` does with an empty list, then make it raise `ValueError`.

| Request | Prompt | Read | Written | Uncached |
|---|---:|---:|---:|---:|
| session title (own system prompt, no tools, no markers) | 1,184 | 0 | 0 | 1,184 |
| turn 1 | 32,653 | 0 | 32,651 | 2 |
| turn 1, after Read | 32,847 | 32,651 | 194 | 2 |
| next-prompt suggestion (conversation + one unmarked user message) | 33,453 | 32,845 | 102 | 506 |
| turn 2 | 32,971 | 32,947 | 20 | 4 |
| turn 2, after Edit | 33,230 | 32,967 | 261 | 2 |
| turn 2, after a Bash check | 33,436 | 33,228 | 206 | 2 |

- 20 tools (12 built in, 7 MCP, `DeferredToolPlaceholder`). `system[0]` billing header (no marker), `system[1]` "You are
  Claude Code, Anthropic's official CLI for Claude." and `system[2]` main prompt, both `ttl: 1h`.
- `messages[1]` is `role: "system"`: environment, agent types, MCP instructions, skills, the date, then three
  `tool_addition` blocks (`inline-tools-2026-09-15` beta), the last one carrying the moving marker.
- Later requests mark the last two blocks of the conversation: 4 breakpoints.

## Claude Code, new sessions and the billing header (2026-12-08)

Three `claude -p` sessions in a row, same directory:

| Session | First prompt | `cc_version` | First request read | Written |
|---|---|---|---:|---:|
| 1 | "In one word, what language is stats.py written in?" | `2.1.339.fac` | 0 | 22,627 |
| 2 | same | `2.1.339.fac` | 22,627 | 0 |
| 3 | "How many functions does stats.py define? …" | `2.1.339.8e9` | 12,814 | 9,817 |

Sessions 1 and 3: tools, `system[1]`, `system[2]` and the environment message identical; `system[0]` (the billing
header) and `messages[0]` (the prompt) differed. 12,814 is about tools + system (tools alone about 10,700, estimated
from length), so the read stopped at `system[2]`'s breakpoint and the miss starts at `messages[0]`. No tool carries a
marker, so a read past the changed header means the header is not part of the cache key.

## Claude Code, compaction (recorded 2026-12-08, Part 2)

Same setup and prompts as the interactive session, then `/compact`, then "Add a docstring to median." Captures in
`captures/claude-code-compact/`.

| Request | Prompt | Read | Written | Uncached |
|---|---:|---:|---:|---:|
| turn 2, last before `/compact` | 34,569 | 33,831 | 736 | 2 |
| compaction (1,055 output tokens) | 36,988 | 34,567 | 244 | 2,177 |
| first after compaction | 33,981 | 20,105 | 13,874 | 2 |
| next | 34,404 | 33,979 | 423 | 2 |

- Compaction request: same tools, system and messages; appends a user message "CRITICAL: Respond with TEXT ONLY. Do
  NOT call any tools. …" (no marker). Its breakpoints carry no `ttl` (5 min) yet read the 1h entries.
- After: `messages[0]` is the summary, `messages[1]` an empty system message carrying `output_config`, then the last
  answer verbatim, the reminders and `/compact` record with the new prompt, then the environment message and
  `tool_addition` blocks again. Billing header `.00e` -> `.d7c`; tools + system still read (20,105).

## Claude Code, custom system prompts (recorded 2026-12-08, Part 2)

Same question each time ("In one word, what language is stats.py written in?"), sessions one after another. Captures
in `captures/claude-code-sysprompt/`. Tools identical in all interactive runs (20) and all `-p` runs (12).

| Mode | Flag | `system[1]` | First request read | Wrote |
|---|---|---|---:|---:|
| `-p` | none | "You are a Claude agent, built on Anthropic's Claude Agent SDK." | 0 | 22,617 |
| `-p` | `--system-prompt` | same | 11,258 | 9,714 |
| `-p` | `--append-system-prompt` | "You are Claude Code, Anthropic's official CLI for Claude, running within the Claude Agent SDK." | 0 | 22,637 |
| `-p` | none, again | default | 22,617 | 0 |
| interactive | none | "You are Claude Code, Anthropic's official CLI for Claude." | 0 | 32,691 |
| interactive | `--system-prompt` | same | 18,398 | 12,649 |
| interactive | `--append-system-prompt` | same | 18,398 | 14,386 |

The reads of 11,258 and 18,398 are the entry ending at `system[1]`'s marker: tools + billing header + identity line.
`--system-prompt` replaces `system[2]`; `--append-system-prompt` appends to it (interactive), and in `-p` also swaps the
identity line, so it falls back to nothing.

## Codex, gpt-6-luna, HTTP and WebSocket (recorded 2026-12-09, for Part 3)

Codex CLI 0.174.0, `-m gpt-6-luna`, ChatGPT login, `codex exec` then `codex exec resume` in a fresh copy of
`experiments/sample-project`. Two prompts: what `median` does with an empty list, then make `mean` and `median` raise
`ValueError`. Codex sends no `prompt_cache_options`, so the backend runs in implicit mode. Every response reported
`cache_write_tokens: 0`. Raw captures: `captures/codex-luna-http`, `captures/codex-luna-ws` (gitignored).

**HTTP** (proxy answers the WebSocket upgrade with 426). Every request resends the full input; each one is the
previous one plus new items (checked item by item, ids included).

| Req | Turn | `x-codex-turn-state` | Input | Cached | Sent after previous finished |
|---|---|---|---:|---:|---|
| 003 | 1, first | none | 14,818 | 11,264 | — |
| 004 | 1 | A | 21,504 | 11,264 | 0.4 s |
| 005 | 1 | A | 21,663 | 14,592 | 0.0 s |
| 007 | 2, first (resumed, new process) | none | 23,908 | 11,264 | 8.9 s |
| 008 | 2 | B | 24,089 | 21,504 | 0.1 s |

**WebSocket** (`--websocket 1`, frames recorded as they pass).

| Req | What | Items sent | Input | Cached |
|---|---|---:|---:|---:|
| 003 | prewarm: `generate: false`, no input, no tools | 0 | 2 | 0 |
| 004 | turn 1, first | 7 (all) | 14,841 | 11,264 |
| 005 | | 3 (new only) | 21,369 | 11,264 |
| 006 | | 1 | 21,499 | 14,720 |
| 008 | prewarm on the resumed process's new socket | 0 | 2 | 0 |
| 009 | turn 2, first | 16 (all) | 23,752 | 21,376 |
| 010 | | 1 | 23,870 | 23,552 |
| 011 | | 1 | 24,035 | 21,248 |
| 012 | | 1 | 24,173 | 23,808 |

- 11,264 is the stable start every session shares (tools, base prompt, skills, multi-agent blocks).
- The request right after the first one of a turn read only that start in both runs (HTTP 004, WS 005), though
  its input begins with the whole previous request. The one after that read up to the end of the request two back
  (HTTP 005: 14,592 = 003's 14,818 rounded down to 128; WS 006: 14,720 ≈ 004's 14,841). One reading: a request's
  cache write is not yet readable by a request sent within a second of it finishing. Not proven by two runs.
- The first request of a turn carries no `x-codex-turn-state`; later ones replay it (sticky routing within a turn).
  HTTP 007 (first of turn 2) read only the 11,264 start; WS 009 read 21,376.
- After the first tool call, Codex appends a developer message, an `additional_tools` item (28,719 characters:
  apps/connector tools that arrived late) and a `<tools>` developer message after the tool result: the tool list is
  extended at the end, not rewritten at the start.
- Over WebSocket every request after the prewarm carries `previous_response_id` and, once the socket has seen the
  history, only the new items. `input_tokens` is still the full conversation, and `cached_tokens` behaves as over HTTP:
  the socket saves resending bytes, not the cache lookup.
- The prewarm sends no input and no tools and is billed 2 input tokens, so in this version it does not warm the
  prompt cache.

### The same question on the API (`experiments/openai-timing.mjs`, 2026-12-09)

Responses API with an API key, `gpt-6-luna`, a unique ~11,000-token developer message, `prompt_cache_key` set, no
cache options (implicit mode). Each request is the previous one plus new items.

- Shape `user`, gaps 0, 0, 5, 15, 60, 0 s: every request read all of the previous request but 3 tokens (11,338 of
  11,341, …, 12,913 of 12,916) and wrote only the new ~315 tokens, with no wait at all. Writes are reported
  (`cache_write_tokens`), unlike on the ChatGPT backend.
- Shape `tool` (function call + output each request), no waits: the same, all but 3 tokens read.
- Shape `tool+developer` (a developer message after each output, like Codex's late-tool notices): each request
  missed that trailing developer message (~50 tokens) and re-wrote it. The implicit breakpoint sits at the end of
  the tool output, as the docs say ("the last tool response in a group").

So on the API there is no delay before a write can be read. The Codex misses (a whole previous request, thousands of
tokens) are not explained by the cache needing time; they come from the ChatGPT backend's routing or accounting, or
something else in Codex's requests that the API run doesn't reproduce.

### Codex on the API, and pi on the ChatGPT backend (2026-12-09)

**Codex with an API key** (`codex login --with-api-key` into a temporary `CODEX_HOME`, `openai_base_url` =
proxy `/openai/v1`, HTTP after a 426; capture `captures/codex-luna-api`). Same two prompts, `gpt-6-luna`. Requests
have the same shape as on the ChatGPT backend (`additional_tools` at the head), but no late connector tools and no
`x-codex-turn-state` header.

| Req | Input | Cached | Written (30m) |
|---|---:|---:|---:|
| 001 prompt 1 | 13,534 | 0 | 13,531 |
| 002 | 13,672 | 13,531 | 138 |
| 003 | 13,841 | 13,669 | 169 |
| 004 prompt 2, resumed | 13,942 | 13,838 | 101 |
| 005 | 14,220 | 13,939 | 278 |

Every request read all of the previous request but 3 tokens, including the first request of the resumed turn.

**pi 1.8.0, `openai-codex/gpt-6-luna`** (ChatGPT login; temporary `~/.pi/agent/models.json` with
`providers.openai-codex.baseUrl` = proxy `/chatgpt`, removed after; WebSocket passed through; `pi -p --session-id`
twice; capture `captures/pi-luna-codex`). Same `prompt_cache_key` and `session_id` on every request, no
`prompt_cache_options`; deltas with `previous_response_id` on a socket, full input on a new one.

| Req | Input | Cached |
|---|---:|---:|
| 001 prompt 1 | 1,871 | 0 |
| 002 | 1,920 | 1,792 |
| 003 | 2,020 | 1,792 (not 002's 1,920) |
| 004 prompt 2, new process | 2,084 | 0 |
| 005 | 2,320 | 1,920 |

So the misses follow the backend, not the harness: two harnesses on the ChatGPT backend miss the previous request
(and sometimes everything, on a new process), and Codex itself on the API does not. The ChatGPT backend also never
reports writes.

**pi 1.8.0, `openai/gpt-6-luna` with an API key** (a temporary, empty `--agent-dir` holding only
`providers.openai.baseUrl` = proxy `/openai/v1`, removed after; HTTP; capture `captures/pi-luna-api`, requests
003–007, 001–002 being 400s from a first attempt). With the user's normal agent dir, pi's saved ChatGPT sign-in for
`openai` wins over `OPENAI_API_KEY` ("subscription sharing") and refused the request with
`subscription_sharing_unsupported_capability`.

| Req | Input | Cached | Written (30m) |
|---|---:|---:|---:|
| 003 prompt 1 | 1,558 | 0 | 1,555 |
| 004 | 1,610 | 1,555 | 52 |
| 005 | 1,710 | 1,607 | 100 |
| 006 prompt 2, new process | 1,783 | 1,707 | 73 |
| 007 | 1,935 | 1,780 | 152 |

Every request read all of the previous one but 3 tokens. Four runs now: both harnesses read everything on the API, and
both miss on the ChatGPT backend.

## Through LiteLLM to OpenAI (recorded 2026-12-09, for Part 4)

LiteLLM 1.113.0 proxy (`litellm/config.openai.yaml`: one model, `openai/gpt-6-luna`, `api_base` = the recording proxy
on `/openai/v1`), bound to 127.0.0.1:4000, master key `sk-litellm-local`. Harnesses used `http://127.0.0.1:4000/v1`
with that key. The recording proxy sits between LiteLLM and OpenAI, so the captures are what OpenAI received.

**Codex 0.174, `gpt-6-luna`, two prompts** (temporary `CODEX_HOME`; capture `captures/litellm-openai-codex`).
LiteLLM accepted Codex's WebSocket on `/v1/responses` and opened its own to OpenAI (`/v1/responses?model=gpt-6-luna`).

| Req | What | Items sent | Input | Read | Written |
|---|---|---:|---:|---:|---:|
| 001 | prewarm | 0 | 2 | 0 | 0 |
| 002 | turn 1 | 7 | 13,551 | 0 | 13,548 |
| 003 | after a tool call | 1 | 13,683 | 13,548 | 132 |
| 004 | after another | 1 | 13,847 | 13,680 | 164 |
| 005 | prewarm, new process | 0 | 2 | 0 | 0 |
| 006 | turn 2 | 15 | 13,938 | 13,844 | 91 |
| 007 | after the edit | 1 | 14,217 | 13,935 | 279 |
| 008 | after a check | 1 | 14,484 | 14,214 | 267 |

**pi 1.8, `openai/gpt-6-luna`, two prompts** (temporary `--agent-dir` with `providers.openai.baseUrl` = LiteLLM,
`OPENAI_API_KEY` = the master key; HTTP + SSE; capture `captures/litellm-openai-pi`): 7 requests, each read everything
the previous one wrote (1,554 → 1,605 → 1,705 → 1,781 → 1,956 → 2,098), all writes 30-minute.

**What LiteLLM changed on the way** (compared with the direct API captures `codex-luna-api-ws/002` and
`pi-luna-api/003`):
- Request bodies: nothing. Same top-level fields, same `prompt_cache_key`, same input items in the same order
  (`additional_tools`, developer messages, encrypted reasoning, `configuration_update`); the only differences are
  the project path and each run's own session id.
- Headers: LiteLLM drops the harness's own headers. Codex loses `session-id`, `thread-id`, `x-client-request-id`,
  `openai-beta`, `originator` and its `x-codex-*` headers; pi loses `session-id`, `x-client-request-id` and the SDK's
  `x-stainless-*` headers. On the API this did not matter: routing to the cache follows `prompt_cache_key`, in the body.
- Cache: same as direct. Every request read everything the previous one wrote.

## Chat Completions through LiteLLM (recorded 2026-12-10, for Part 4)

`experiments/litellm-chat.mjs <model> <variant> [effort]` against LiteLLM 1.113.0 (`litellm/config.chat.yaml`), recording
proxy behind it. Five requests: ~11k-token system prompt + question, two tool calls, answer + second question, one
more tool call. Variants: `plain` (no hints), `key` (`prompt_cache_key`), `breakpoints` (Anthropic-style `cache_control` on
the system message and the last message). Captures: `captures/litellm-chat/<model>-<variant>[-effort]/`.

**OpenAI** (`gpt-6-luna`, `gpt-5.6-luna`, `gpt-5.4-mini`): the cache held in every case. Each request read everything
the previous one wrote; variant made no difference.
- With `reasoning_effort: "low"` and function tools, LiteLLM did not call Chat Completions at all: it sent
  `/v1/responses` (its bridge, `litellm/responses/bridge_check.py`: function tools + active reasoning on GPT-5.4+).
  The `cache_control` breakpoints were dropped on that path; `prompt_cache_key` was kept.
- With `reasoning_effort: "none"`, LiteLLM sent `/v1/chat/completions`, with the `cache_control` breakpoints passed through
  as-is. OpenAI accepted and ignored them.
- `gpt-6-luna` (from turn 1): wrote 11,275, then read 11,275 → 11,554 → 11,833 → 12,048.
- `gpt-5.4-mini` (older model, no writes reported): read in 128-token steps, 11,136 → 11,392 → 11,776 → 11,904
  (effort low); with effort none, 10,880 → 11,392 → 11,392 → 11,904.

**Anthropic** (`claude-haiku-5-5`, LiteLLM sends `/v1/messages`):
- `plain`: nothing cached. 0 read, 0 written on all five requests (16,041 → 17,567 input).
- `breakpoints`: LiteLLM translated the breakpoints: system → a system text block with a breakpoint; the last message → a breakpoint on its text
  block (user) or on the text block inside the `tool_result` (tool message). Wrote 16,034, then read 16,034 → 16,439 →
  16,860 → 17,148.
- `cache_control_injection_points` in the deployment config (system message + `index: -1`), with a plain client:
  the same breakpoints (on the `tool_result` block itself), the same numbers (16,033 → 17,147).
- LiteLLM's `prompt_tokens` for Anthropic includes the cached and written tokens (Anthropic's `input_tokens` excludes
  them).

### Thinking through Chat Completions (`experiments/litellm-chat-live.mjs`, effort medium)

A real tool loop: the model's own assistant messages go back. Turn 1 asks it to read pages 1 and 2 and count
words, turn 2 to read page 3 and recount. Captures `captures/litellm-chat/<model>-<variant>-medium/`.

- `reasoning_effort: "medium"` → Anthropic `thinking: {type: "adaptive", display: "summarized"}`,
  `output_config: {effort: "medium"}`. On a trivial task Sonnet did not think at all (adaptive).
- LiteLLM returns Claude's thinking as `thinking_blocks` on the assistant message and OpenAI's reasoning as
  `reasoning_items` (with `encrypted_content`; the gpt-6-luna request still went to `/v1/responses`). Sent back
  unchanged, they reach the provider intact: the Sonnet thinking block had its 1,047-char summary and 8,508-char
  signature; gpt-6-luna got 8 reasoning items back.
- `claude-sonnet-5-5 breakpoints`: wrote 15,826; read 15,826 → 16,682 → 18,612. Turn 2 wrote 1,930 (answer with thinking +
  new question). `plain`: 0 read, 0 written, with thinking on too.
- `gpt-6-luna plain` (reasoning kept): read 11,123 → 11,699 → 15,733; turn 2 input grew by the ~4,000 reasoning tokens.
- `-strip` (only role, content, tool_calls sent back; thinking/reasoning dropped): the cache still held
  (Sonnet 15,827 → 16,683 → 16,775; luna 11,122 → 11,698 → 11,740), because the dropped blocks were output of the
  previous request and never part of a cached prefix. Later requests were smaller (Sonnet turn 2: 16,779 vs 18,616
  input) and the model lost its earlier reasoning. Not exercised: dropping a thinking block that preceded a tool call
  in the same turn (in these runs the tool-calling requests did not think).

### OpenAI cache settings on Chat Completions (direct, 2026-12-10)

- Explicit mode works on Chat Completions: `prompt_cache_options: {mode: "explicit"}` plus
  `prompt_cache_breakpoint: {mode: "explicit"}` on a `text` content part of the developer message. First request
  wrote 9,010; a second with a different question read 9,010.
- `prompt_cache_key` and `prompt_cache_retention: "24h"` were accepted on Chat Completions (`gpt-6-luna`,
  `gpt-5.4-mini`).
- Through LiteLLM with `reasoning_effort: "none"`, the `key` variant reached `/v1/chat/completions` with
  `prompt_cache_key` kept; same cache numbers as plain.
- `claude-haiku-5-5 key` (effort none): LiteLLM refused the request: `UnsupportedParamsError: anthropic does not
  support parameters: ['prompt_cache_key']`. With `drop_params: true` in the request (`DROP_PARAMS=1`), the key was
  removed before Anthropic and nothing was cached (0 read, 0 written; 16,040 → 17,566).

### OpenAI's own breakpoint through LiteLLM (2026-12-10)

System message as a text part with `prompt_cache_breakpoint: {mode: "explicit"}`, plus `prompt_cache_options: {mode: "explicit"}`,
two requests with different questions. Captures `captures/litellm-chat/{gpt-6-luna-openai-bp-*,claude-openai-bp*}`.
- `gpt-6-luna`, reasoning low (→ `/v1/responses`) and none (→ `/v1/chat/completions`): both fields passed unchanged.
  Wrote 9,039 / read 9,039 (low); wrote 9,121 / read 9,121 (none).
- `claude-haiku-5-5`: LiteLLM turned the breakpoint into `cache_control` on the system text, but passed
  `prompt_cache_options` on to Anthropic: 400 "prompt_cache_options: Extra inputs are not permitted". Same with
  `drop_params: true`. Breakpoint without the options: wrote 14,415, then read 14,415.

## pi on Anthropic (recorded 2026-12-12, for Part 2)

**pi 1.10.0, `anthropic/claude-haiku-5-5` with an API key** (a temporary `--agent-dir` holding only
`providers.anthropic.baseUrl` = proxy `/anthropic`; `pi -p --session-id`, two prompts in a copy of
`experiments/sample-project`; capture `captures/pi-anthropic-haiku`).

Three breakpoints, no `ttl` (5 minutes): the `write` tool (the last real tool; a `__pi_deferred_placeholder__` tool with
`defer_loading: true` follows it), the one system block, and the last block of the conversation. After each user
message, an empty `role: "system"` message with `output_config: {effort: "medium"}`; top-level `output_config.effort`
is `low`. Betas: `mid-conversation-output-config-2026-07-01`, `thinking-binding-controls-2026-08-01`,
`inline-tools-2026-09-15`. The system prompt ends with the skills, the model and the cwd; no date.

| Req | Prompt | Read | Written (5m) | Uncached |
|---|---:|---:|---:|---:|
| 001 prompt 1 | 3,092 | 0 | 3,088 | 4 |
| 002 | 3,279 | 3,088 | 189 | 2 |
| 003 prompt 2, new process | 3,429 | 3,277 | 148 | 4 |
| 004 | 3,608 | 3,425 | 181 | 2 |

**New sessions** (`captures/pi-anthropic-haiku-sessions`, started about two minutes after the run above, same folder):

| Req | Session | Read | Written |
|---|---|---:|---:|
| 001 | 1, "In one word, what language is stats.py written in?" | 2,992 | 86 |
| 002 | 2, the same prompt | 3,078 | 0 |
| 003 | 3, a different prompt | 2,992 | 90 |
| 006 | 4, `PI_CACHE_RETENTION=long` (all three breakpoints `ttl: "1h"`) | 0 | 3,074 (1h) |

Session 4 did not read the live 5-minute entries for the same tools and system prompt. Requests 004, 005 and 007 are
the follow-ups after tool calls in sessions 3 and 4.

## Changing the effort mid-session (recorded 2026-12-12, for Part 2)

**Claude Code 2.1.346**, `claude -p --session-id`, then `--resume` twice, with `--effort medium`, `high`, `low`
(capture `captures/claude-code-effort`; 001, 004, 006 are side requests):

| Req | Top-level effort | Effort messages | Read | Written |
|---|---|---|---:|---:|
| 002 | medium | m1 medium | 0 | 20,711 |
| 003 | medium | m1 medium | 20,711 | 2,293 |
| 005 | high | m1 medium, m7 high | 23,004 | 559 |
| 007 | low | m1 medium, m7 high, m10 low | 23,563 | 75 |
| 008 | low | the same | 23,638 | 2,246 |
| 009 | low | the same | 25,884 | 119 |

The top-level `output_config.effort` changed with each turn and the cache was still read in full.

**pi 1.10.0 on `anthropic/claude-haiku-5-5`**, `--thinking` default, then `high`, then `off`
(capture `captures/pi-anthropic-haiku-effort`): 003 (high) added `{role: system, content: [], output_config:
{effort: high}}` and read 3,277, wrote 153. 005 (off) sent `thinking: {type: disabled}`, no top-level
`output_config`, no `block_binding`, and none of the earlier effort messages; Anthropic answered 400, "Invalid
`signature` in `thinking` block. The block is bound to a different conversation."

## pi cache warming on Anthropic (recorded 2026-12-12, for Part 2)

pi 1.10.0 source (`pi-ai/dist/cache-warming.js`, `pi-coding-agent/dist/core/cache-warmer.js`): a timer at 90% of the
model's `promptCache` lifetime replays the last request with `maxTokens: 1`; it runs only when the expected saving is
at least $0.05 (continuation probability 1 while the agent runs, 0.15 while idle; limits of 60 and 30 minutes).
Catalog: `claude-*-5-5` declare `promptCache {short: 300, long: 3600}`; none of the 43 `openai` models declare one.

**`anthropic/claude-sonnet-5-5`, one prompt:** read three ~49 KB text files, run `sleep 330`, answer. Two folders,
run in parallel (captures `pi-anthropic-warm-on`, `pi-anthropic-warm-off`; the second with `{"cacheWarming":"off"}`
in the agent dir's `settings.json`).

| Req | Time | Warming on | Time | Warming off |
|---|---|---|---|---|
| 001 | 20:08:03 | read 0, wrote 3,141 | 20:08:03 | read 0, wrote 3,141 |
| 002 | 20:08:06 | read 3,141, wrote 58,141 | 20:08:05 | read 3,141, wrote 58,318 |
| 003 | 20:12:36 | `max_tokens: 1`: read 61,282, wrote 0 | 20:13:36 | read 1,310, wrote 60,231 |
| 004 | 20:13:39 | read 61,282, wrote 82 | | |

The 1,310 read in the "off" session is the tools entry (same tools, different cwd in the system prompt), kept alive
by the "on" session's requests.

## OpenCode 2.5.1 and pi 1.10.0 (recorded 2026-12-12, for Parts 2 and 3)

`opencode upgrade` reported 2.5.1 as already the latest. OpenCode ran with its own `XDG_*` directories, `--standalone`
and a project `opencode.json` that points the provider's `baseURL` at the proxy (`transport: "http"` for OpenAI).

**OpenCode on Anthropic, `claude-haiku-5-5`** (`opencode-anthropic-haiku`; the turn 2 run reused the folder, so
001–002 are turn 2 and 003 is turn 1's second request; turn 1's first request and the title request were overwritten
and their numbers below come from the first run's output). 12 tools, 4 system blocks, breakpoints on the last tool
(`execute`), `system[0]`, `system[3]` and the last message block. `system[2]` holds Code Mode, skills, the date and
`<env>`. No `output_config`.

| Request | Read | Wrote | Uncached |
|---|---:|---:|---:|
| Turn 1 | 0 | 11,129 | 4 |
| Turn 1, after `read` | 11,129 | 239 | 2 |
| Turn 2 (`-c`, new process) | 11,368 | 175 | 4 |
| Turn 2, after `edit` | 11,543 | 207 | 2 |
| Title request (no tools, thinking disabled) | 0 | 633 | 4 |

New sessions (`opencode-anthropic-haiku-sessions`, `-folder`): same folder read 11,033 / wrote 86; same prompt again
read 11,119 / wrote 0; another folder read 5,416 / wrote 5,705.

**OpenCode on OpenAI, `gpt-6-luna`** (`opencode-openai-luna`, `-session2`): 11 tools in `tools`, one developer
message, `prompt_cache_key` = session id, no `reasoning`. Inputs 6,873 / 6,954 / 7,071 / 7,134 / 7,308 / 7,551 /
7,686 / 7,811, each reading all but 3 tokens of the previous request's input. New session: cached 0, wrote 6,870.
The title request (447 tokens) went to model `gpt-6-luna-healthcare` and was never cached.

**pi 1.10.0 on OpenAI, `gpt-6-luna`** (`pi-luna-api-1.10`): same request shape as 1.8. Inputs 1,591 / 1,644 / 1,744 /
1,807 / 1,959; cached 0 / 1,588 / 1,641 / 1,741 / 1,804. New session: cached 0, wrote 1,588.

**OpenCode warming** (`opencode-anthropic-warm`; read from the 2.5.1 binary, then run). Off unless `warming` is set
(top level, or `settings.cache.warming` per provider): `true` or `{prompt, interval, duration}`; defaults: interval
`auto` (90% of the model's `cache.ttl`, else 4 minutes), duration 30 minutes; stops after a keep-alive with
read < write; skipped for sessions with a parent. With `{"interval":"20 seconds","duration":"3 minutes"}` and a
75-second `sleep`: turn 1 wrote 11,137; keep-alives at +20/+40/+60 s (`max_tokens: 32000`, a user message
"This is a keep-alive request…") read 11,137 / 11,170 / 11,170 and wrote 33 / 0 / 0, 4 output tokens each; the
request after the sleep read 11,137 and wrote 202. Not run: `settings.cache.ttl`, `setCacheKey`.

## dsh (DeepSeek Harness) on DeepSeek V4.1 Flash through OpenCode Go (2026-12-14)

`@deepseek-ai/dsh` 0.3.0-rc.2 (updated from 0.2.2-rc.5), `headless` profile, with a `--patch` overlay that sets the
`llm-pi-ai` provider `opencode-go` to `baseURL: http://127.0.0.1:8931/opencode-go/openai/v1` and the default model to
`opencode-go` / `deepseek-v4.1-flash` (catalog name "DeepSeek V4.1 Flash 1017"; pi-ai 1.10.0 is bundled). The proxy got a
new route, `/opencode-go` → `https://opencode.ai/inference/go`. No DeepSeek API key was available, so nothing here went
to api.deepseek.com; which upstream OpenCode Go uses for this model is not visible from outside. dsh's own default
route is `deepseek-official` / `deepseek-flash`.

**Request** (`dsh-opencode-go-flash`): `POST /openai/v1/chat/completions`; body keys `model`, `messages`, `tools` (23),
`stream`, `stream_options`, `max_tokens: 384000`. No cache field of any kind. Messages: `system` (3,231 chars, no date,
no cwd), the user prompt, then two `user` messages wrapped in `<system-reminder>`: session details (cwd, file policy,
approvals, agent name) and the skills list. No date anywhere in the request. Header `x-opencode-session: session-<uuid>`
(added by pi-ai's OpenCode provider). Assistant messages go back with `reasoning_content`. A separate title request
(2 messages, no tools, `thinking: {type: "enabled"}`, `reasoning_effort: "low"`, 171 tokens) was never cached.

**Turn by turn** (usage as OpenCode Go returns it: `prompt_tokens`, `prompt_tokens_details.cached_tokens`):

| Request | Input | Cached |
|---|---:|---:|
| turn 1 | 6,403 | 0 |
| after a tool call | 6,466 | 6,400 |
| after another | 6,673 | 6,400 |
| after a third | 6,871 | 6,656 |
| turn 2 (`--session-id`, new process; `dsh-opencode-go-flash-turn2`) | 7,385 | 6,784 |
| | 7,623 | 7,296 |
| | 7,857 | 7,552 |
| | 8,109 | 7,808 |

Every cached count is the previous request's input rounded down to a multiple of 128; the previous reply is not
cached until it is sent back. OpenCode's `list_cost` matches $0.15/M input, $0.003/M cached, $0.60/M output, no write
cost. Turn 2 was run with `--approval-policy never --permission-mode workspace-write`; dsh left the first session
reminder in place and appended a new one after the new prompt ("It replaces earlier versions of this context").

**New sessions, same folder**: the same prompt (request byte-identical to the first session's;
`dsh-opencode-go-flash-session3`) read 512 of 6,403; a different prompt (`-session4`) read 0; a run with the same
prompt but `--approval-policy never` (`-session2`, differs in the session reminder) read 640 of 6,405. After the first
request each session cached as above (6,400 on its second request).

**Probe** (`experiments/opencode-go-probe.mjs`, the captured first request with a fresh first line, non-streaming,
`max_tokens: 16`):

| Request | `x-opencode-session` | Input | Cached |
|---|---|---:|---:|
| fresh | A | 6,410 | 0 |
| same | A | 6,410 | 6,400 |
| same | B | 6,410 | 0 |
| same | B | 6,410 | 6,400 |
| same | none | – | 400 `MissingSessionID`: "Request is missing x-opencode-session and cannot be routed efficiently" |
| last message changed | A | 6,060 | 6,016 |
| user prompt changed | A | 6,406 | 5,760 |
| first tool's description changed | A | 6,416 | 896 |
| last tool's description changed | A | 6,416 | 5,632 |

So the token order is system prompt, tools, messages, and a session reads only what was written under its own
session header. The 512 and 640 partial reads of new sessions are unexplained (possibly a prefix of dsh's system
prompt written by another session on the same route).

**Lifetime** (`experiments/opencode-go-ttl.mjs`, one session, same request): 0 of 6,413 on the first send; 6,400
after 5 seconds, after 5 minutes more, and after 20 minutes more. Longer gaps were not tried.

## Codex 0.180.0, gpt-6-luna (recorded 2026-12-28, for Part 3)

Replaces the 0.174 numbers in Part 3. API key in a temporary `CODEX_HOME`, the same two prompts, fresh copies of
`experiments/sample-project`. Captures `captures/codex180-*` (gitignored). Every request left 3 tokens uncached unless noted.

**HTTP** (`codex180-http`): the first five input items (tools, four developer messages) are 10,827 tokens by the token counter.

| Req | Input | Read | Written |
|---|---:|---:|---:|
| 001 prompt 1 | 11,183 | 0 | 11,180 |
| 002 | 11,283 | 11,180 | 100 |
| 003 | 11,430 | 11,280 | 147 |
| 004 prompt 2, resumed | 11,568 | 11,427 | 138 |
| 005 | 11,709 | 11,565 | 141 |
| 006 | 11,831 | 11,706 | 122 |
| 007 | 12,087 | 11,828 | 256 |

**New session** (`codex180-newsession`): first request read 0, wrote 11,180.

**WebSocket** (`codex180-ws`): no prewarm frame (0.174 sent one with `generate: false`). The first request on each
connection sends all items, later ones only new items with `previous_response_id`, `store: false` throughout. Reads:
0, 11,180, 11,288, 11,418 (new process, new socket), 11,547.

**Sub-agents:** same `prompt_cache_key` as the parent.
- Default (`codex180-subagent`): `fork_turns` defaults to `all` (`multi_agents_v2/spawn.rs`), so the child starts with the
  parent's conversation, then its role and task. First request: input 12,100, read 11,207 (all the parent had written), wrote 131,
  762 uncached (the developer and agent messages after the last eligible message).
- `fork_turns: "none"` (`codex180-subagent-none`): input 11,017, read 0, wrote 10,953. Its `<multi_agent_role>` differs.

**`/compact`** (interactive; `codex180-compact2`, `features.fast_mode=false`):

| Req | Input | Read | Written | Uncached |
|---|---:|---:|---:|---:|
| 007 last before | 12,351 | 12,060 | 288 | 3 |
| 008 compaction (`compaction_trigger` at the end) | 12,426 | 12,348 | 0 | 78 |
| 009 first after | 11,511 | 0 | 11,508 | 3 |

009's input: tools, base prompt, **the first user prompt**, skills, multi-agent role, multi-agent mode, environment, the second
prompt, the `compaction` item, the new prompt. The initial developer group now ends after the base prompt, where nothing was written.
An earlier run (`codex180-compact`) also read 0, but the TUI had switched to `service_tier: priority` for that request.
The TUI also sends a separate request for a session title (own key, about 7,400 tokens, read 0).

**ChatGPT sign-in** (`codex180-chatgpt`, HTTP): inputs 13,315 / 13,392 / 13,522 / 13,602 / 13,754 / 13,897, reads 9,600 / 13,312 /
13,389 / 13,519 / 13,599 / 13,751, writes always reported as 0. Unlike 0.174 on 2026-12-09, every request read all of the previous
one but 3 tokens, and no late connector tools appeared. A second session with another first prompt (`codex180-chatgpt-b`) also read
9,600 on its first request.

**Late tools** (`codex180-latetools`, API key): a stdio MCP server that answers `initialize` after 5 s. Request 003 ends with a
developer message after the tool result: `<tools> Added deferred tool namespaces: - mcp__notes </tools>`. No second
`additional_tools` item and no definitions. 003: input 11,542, read 11,432, wrote 86, uncached 24. 004: input 11,685, read 11,518,
wrote 164 (includes the 21), uncached 3.

## Antigravity CLI (`agy`) 1.6.5, Gemini 4 Neon medium (recorded 2026-12-29, for Part 4)

Signed in with a Google account, so this is Antigravity's backend, not the public Gemini API. `CLOUD_CODE_URL=http://127.0.0.1:<port>`
(undocumented; found in the binary) with `proxy/record.mjs --upstream https://daily-cloudcode-pa.googleapis.com`, and `--no-server` so that
no shared server answers instead. Headless (`-p`), resumed with `--conversation <id>`. Captures `captures/agy165-*` (gitignored);
`agy165-test` holds four sessions, because its proxy was still on the port when the next three runs started.

Request: `{model, requestType, request: {systemInstruction, tools, contents, generationConfig, labels, sessionId}}`. No cache fields.
15 tools and the system prompt are about 11,690 tokens. The last lines of the system prompt hold the folder, the conversation ID and a path with the ID.

**Main session** (`agy165-test`, conversation 34874707): input 11,837 / 12,143 / 12,603 / 13,497 / 13,729, read 0 / 9,642 / 10,096 / 10,556 / 11,450.
Reads are the previous input minus 2,047, or the end of the system prompt (about 11,690) once at least 2,050 tokens follow it. The first
follow-up reads to about 2,048 before the end of the system prompt.

**First requests**: 27 sessions with the same tools; one read 9,634 (`agy165-gap150-a`), the rest 0.

**Resumed in a new process**, seconds from the last response to the next request: 10 sessions at 19 s or less all read about 10,000; 34 s: one 10,008,
one 0; 49, 49, 64, 78, 154 and 305 s: 0.
In the same process, waiting for a background `sleep` (`agy165-tool*`): 44 s read 10,601, 46 s read 10,605, 106 s read 11,015, 226 s read 0.

**Effort / model** (resumed after 4 s): medium to high read 0 of 12,606; Neon to Helium read 0 of 12,428.

**`/compact`** (`requestType: checkpoint`): after 4 s it read 10,095 of 13,528 and 10,061 of 13,540; after 78 s it read 0 of 14,862. The next request read 0
in all three (12,703 / 12,595 / 12,980), with tools and system prompt unchanged. With `-p`, `/compact` was twice taken as an ordinary prompt instead.

**MCP** (`agy165-late`): three generic tools and an `<mcp_servers>` list of names in the system prompt. A server that takes 5 s to start was in the first request.

**Sub-agent** (`agy165-subagent`): own system prompt, 6 tools, no parent conversation: 5,632 / 5,803 / 6,016 / 6,730, read 0 / 3,416 / 3,756 / 3,969.

**With an API key** (`agy165-api-a`, `-b`; `--settings '{"modelProvider":"gemini"}'`, `GOOGLE_GEMINI_BASE_URL` = the proxy with `--upstream
https://generativelanguage.googleapis.com`): input 11,764 / 12,185 / 12,794 / 13,725 / 13,955, read 0 / 9,567 / 10,138 / 11,615 / 11,615.

**`experiments/gemini-probe.mjs`** on the public API: unfinished, the project reached its spending cap. Same tools and system prompt, other prompt, 5 s later:
0 read in 3 of 3 pairs. Different conversation ID: 0 in 4 of 4. But a plain second turn 5 s later also read 0 in 3 of 4 (9,747 in the other), so
the probe can't tell a sharing rule from an unreliable cache. Idle and compaction were not measured.
Second round, at most two at a time: plain second turn after 5 s on a new connection 2 of 4 hit, on the same connection 1 of 4; after 1 s 1 of 4; streaming, medium
thinking and a turn 400 tokens longer 3 of 4. With the first round, 8 of 20 follow-ups hit (this is in Part 4). A repeat of agy's first prompt (`agy165-apirep1`)
hit: 9,570 of 12,045. New sessions with the same ID: 0 in 4 of 4 pairs over both rounds. Then 429 "to prevent exceeding its monthly spending cap" again, with two runs in parallel.
