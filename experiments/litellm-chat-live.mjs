#!/usr/bin/env node
// A real tool loop through LiteLLM's Chat Completions endpoint: the model's own
// assistant messages (with any thinking_blocks LiteLLM returns) go back as-is.
//
//   node experiments/litellm-chat-live.mjs <model> <variant> [effort]
//   node experiments/litellm-chat-live.mjs claude-sonnet-5-5 breakpoints medium
//
// Variants: plain (no hints) | breakpoints (cache_control on the system message and the last message)
// Add "-strip" (plain-strip, breakpoints-strip) to send back only role, content and tool_calls, as many
// apps store an assistant message: LiteLLM's thinking_blocks / reasoning_items are dropped.

const [MODEL = "claude-sonnet-5-5", VARIANT = "plain", EFFORT = "medium"] = process.argv.slice(2);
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
    name: "read_notes", description: "Read one page of notes.",
    parameters: { type: "object", properties: { page: { type: "integer" } }, required: ["page"] },
  },
}];

const messages = [
  { role: "system", content: `${nonce}\nYou are a terse assistant. When asked to read pages, call read_notes once per page, one call at a time, then answer the question in one short line.\n\nReference notes:\n${filler(11000)}` },
];

function withBreakpoints(msgs) {
  const addBreakpoint = (m) => {
    const content = typeof m.content === "string" ? [{ type: "text", text: m.content }] : m.content;
    if (!content || content.length === 0) return { ...m, cache_control: { type: "ephemeral" } };
    return { ...m, content: content.map((b, i) => (i === content.length - 1 ? { ...b, cache_control: { type: "ephemeral" } } : b)) };
  };
  return msgs.map((m, i) => (i === 0 || i === msgs.length - 1 ? addBreakpoint(m) : m));
}

const rows = [];
async function send(label) {
  const body = { model: MODEL, messages: VARIANT.startsWith("breakpoints") ? withBreakpoints(messages) : messages, tools, max_completion_tokens: 4000, reasoning_effort: EFFORT };
  const res = await fetch(`${BASE}/chat/completions`, {
    method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${KEY}` }, body: JSON.stringify(body),
  });
  const out = await res.json();
  if (!res.ok) { console.log(label, "ERROR", JSON.stringify(out.error ?? out).slice(0, 600)); process.exit(1); }
  const u = out.usage ?? {}; const d = u.prompt_tokens_details ?? {};
  const msg = out.choices[0].message;
  rows.push({
    request: label, prompt: u.prompt_tokens, cached: d.cached_tokens ?? 0,
    written: d.cache_write_tokens ?? u.cache_creation_input_tokens ?? 0,
    reasoning: u.completion_tokens_details?.reasoning_tokens ?? 0,
    thinking_blocks: msg.thinking_blocks?.length ?? 0,
    calls: (msg.tool_calls ?? []).map((c) => c.function.arguments).join(" "),
  });
  // Send back exactly what came back, minus nulls.
  const kept = VARIANT.endsWith("-strip") ? ["role", "content", "tool_calls"] : Object.keys(msg);
  const back = Object.fromEntries(Object.entries(msg).filter(([k, v]) => kept.includes(k) && v !== null && v !== undefined));
  messages.push(back);
  for (const c of msg.tool_calls ?? []) messages.push({ role: "tool", tool_call_id: c.id, content: `Page ${JSON.parse(c.function.arguments).page}: ${filler(250)}` });
  return (msg.tool_calls ?? []).length > 0;
}

async function turn(name, prompt) {
  messages.push({ role: "user", content: prompt });
  for (let i = 0; i < 5; i++) if (!(await send(i === 0 ? name : `${name}, after tool`))) break;
}
await turn("turn 1", "Read pages 1 and 2. Which word appears most often across both pages, and how many times? Count carefully before answering.");
await turn("turn 2", "Now read page 3. Is that word still the most common across all three pages? Count carefully.");
console.log(`${MODEL} ${VARIANT} ${EFFORT}`);
console.table(rows);
