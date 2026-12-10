#!/usr/bin/env node
// One agent-shaped conversation through LiteLLM's Chat Completions endpoint,
// the way an app that uses LiteLLM as "the standard API" would send it.
//
//   node experiments/litellm-chat.mjs <model> <variant> [effort]
//   node experiments/litellm-chat.mjs gpt-6-luna plain
//   node experiments/litellm-chat.mjs gpt-6-luna key
//   node experiments/litellm-chat.mjs gpt-6-luna breakpoints
//
// Variants:
//   plain        no cache hints at all
//   key          a prompt_cache_key on every request
//   breakpoints  Anthropic-style cache_control on the system message and on the
//                last message of every request (LiteLLM accepts it for every provider)
//
// Five requests: a ~11k-token system prompt and a question, then two tool
// calls with their results, then an answer and a second question, then one
// more tool call. Each request is the previous one plus the new messages.
// Prints what LiteLLM reported back for each request.

const [MODEL = "gpt-6-luna", VARIANT = "plain", EFFORT = "low"] = process.argv.slice(2);
const BASE = process.env.LITELLM_BASE ?? "http://127.0.0.1:4000/v1";
const KEY = process.env.LITELLM_KEY ?? "sk-litellm-local";

let seed = 13;
const rand = () => ((seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31);
const WORDS = "cache prefix token block request model server reply tool user system entry write read store route key turn time memory".split(" ");
const filler = (n) => Array.from({ length: n }, () => WORDS[Math.floor(rand() * WORDS.length)]).join(" ");
const nonce = `run ${Date.now()}-${Math.random().toString(36).slice(2)}`;

const tools = [{
  type: "function",
  function: {
    name: "read_notes", description: "Read a page of notes.",
    parameters: { type: "object", properties: { page: { type: "integer" } }, required: ["page"] },
  },
}];

const messages = [
  { role: "system", content: `${nonce}\nYou answer every message with the single word OK.\n\nReference notes:\n${filler(11000)}` },
  { role: "user", content: `Question 1. ${filler(200)}` },
];
const call = (i) => [
  { role: "assistant", content: null, tool_calls: [{ id: `call_${i}`, type: "function", function: { name: "read_notes", arguments: JSON.stringify({ page: i }) } }] },
  { role: "tool", tool_call_id: `call_${i}`, content: filler(250) },
];
const steps = [
  ["turn 1", []],
  ["after a tool call", call(1)],
  ["after another tool call", call(2)],
  ["turn 2", [{ role: "assistant", content: "OK" }, { role: "user", content: `Question 2. ${filler(200)}` }]],
  ["after a tool call", call(3)],
];

// Anthropic-style breakpoints: a message's content must be a list of blocks to carry one.
function withBreakpoints(msgs) {
  const addBreakpoint = (m) => {
    const content = typeof m.content === "string" ? [{ type: "text", text: m.content }] : m.content;
    if (!content) return { ...m, cache_control: { type: "ephemeral" } };
    return { ...m, content: content.map((b, i) => (i === content.length - 1 ? { ...b, cache_control: { type: "ephemeral" } } : b)) };
  };
  return msgs.map((m, i) => (i === 0 || i === msgs.length - 1 ? addBreakpoint(m) : m));
}

const rows = [];
for (const [label, add] of steps) {
  messages.push(...add);
  const body = { model: MODEL, messages: VARIANT === "breakpoints" ? withBreakpoints(messages) : messages, tools, max_completion_tokens: 64, reasoning_effort: EFFORT };
  if (VARIANT === "key") body.prompt_cache_key = `chat-${nonce}`;
  // DROP_PARAMS=1: ask LiteLLM to drop parameters the provider does not support (Anthropic refuses prompt_cache_key).
  if (process.env.DROP_PARAMS) body.drop_params = true;
  const res = await fetch(`${BASE}/chat/completions`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${KEY}` },
    body: JSON.stringify(body),
  });
  const out = await res.json();
  if (!res.ok) { console.log(label, "ERROR", JSON.stringify(out.error ?? out).slice(0, 400)); process.exit(1); }
  const u = out.usage ?? {};
  const d = u.prompt_tokens_details ?? {};
  rows.push({
    request: label,
    prompt: u.prompt_tokens,
    cached: d.cached_tokens ?? 0,
    written: d.cache_write_tokens ?? u.cache_creation_input_tokens ?? 0,
    cost: res.headers.get("x-litellm-response-cost"),
  });
}
console.log(`${MODEL} ${VARIANT}`);
console.table(rows);
