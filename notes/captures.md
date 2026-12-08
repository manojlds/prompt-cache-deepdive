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
