#!/usr/bin/env node
// Does a request's prompt-cache entry need time before the next request can read it?
//
//   OPENAI_API_KEY=... node experiments/openai-timing.mjs [model] [gaps]
//   node experiments/openai-timing.mjs gpt-6-luna 0,0,5,15,60,0
//   node experiments/openai-timing.mjs gpt-6-luna 0,0,0 tool
//   node experiments/openai-timing.mjs gpt-6-luna 0,0,0 tool+developer
//
// Shapes: "user" (default) adds a user message each request. "tool" makes each
// request after the first add a function call and its output, as an agent
// does mid-turn. "tool+developer" also adds a developer message after the
// output, as Codex does when it announces late tools.
//
// Sends one growing conversation to the Responses API: a unique ~12k-token
// developer message, then user turns. Each request is the previous request
// plus a fixed assistant reply and a new user message, with the same
// prompt_cache_key and no cache options (implicit mode, as Codex and pi send).
// Before request n+1 it waits gaps[n] seconds after request n finished, and
// prints what each request read from the cache against what the previous
// request had sent.

const MODEL = process.argv[2] ?? "gpt-6-luna";
const GAPS = (process.argv[3] ?? "0,0,5,15,60,0").split(",").map(Number);
const SHAPE = process.argv[4] ?? "user";
const KEY = process.env.OPENAI_API_KEY;
if (!KEY) throw new Error("set OPENAI_API_KEY");

// Deterministic filler, prefixed with a nonce so no earlier run's cache matches.
let seed = 7;
const rand = () => ((seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31);
const WORDS = "cache prefix token block request model server reply tool user system entry write read store route key turn time memory".split(" ");
const filler = (n) => Array.from({ length: n }, () => WORDS[Math.floor(rand() * WORDS.length)]).join(" ");
const nonce = `run ${Date.now()}-${Math.random().toString(36).slice(2)}`;

const input = [
  { role: "developer", content: `${nonce}\nYou answer every message with the single word OK.\n\nReference notes:\n${filler(11000)}` },
];
const cacheKey = `timing-${nonce}`;

async function send() {
  const res = await fetch("https://api.openai.com/v1/responses", {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${KEY}` },
    body: JSON.stringify({
      model: MODEL,
      input,
      prompt_cache_key: cacheKey,
      tools: [{ type: "function", name: "read_notes", description: "Read a page of notes.",
        parameters: { type: "object", properties: { page: { type: "integer" } }, required: ["page"], additionalProperties: false } }],
      store: false,
      reasoning: { effort: "low" },
      max_output_tokens: 64,
    }),
  });
  const body = await res.json();
  if (!res.ok) throw new Error(JSON.stringify(body.error ?? body));
  return body.usage;
}

const rows = [];
let prevInput = 0;
for (let i = 0; i <= GAPS.length; i++) {
  if (SHAPE === "user" || i === 0) {
    input.push({ role: "user", content: `Message ${i + 1}. ${filler(300)}` });
  } else {
    const call_id = `call_${i}`;
    input.push({ type: "function_call", call_id, name: "read_notes", arguments: JSON.stringify({ page: i }) });
    input.push({ type: "function_call_output", call_id, output: filler(300) });
    if (SHAPE === "tool+developer") input.push({ role: "developer", content: `Note ${i}: ${filler(40)}` });
  }
  const t0 = Date.now();
  const u = await send();
  const d = u.input_tokens_details ?? {};
  rows.push({
    req: i + 1,
    waited_s: i === 0 ? "-" : GAPS[i - 1],
    input: u.input_tokens,
    cached: d.cached_tokens ?? 0,
    written: d.cache_write_tokens ?? 0,
    prev_input: prevInput || "-",
    took_s: ((Date.now() - t0) / 1000).toFixed(1),
  });
  console.log(JSON.stringify(rows.at(-1)));
  prevInput = u.input_tokens;
  if (SHAPE === "user") input.push({ role: "assistant", content: "OK" });
  if (i < GAPS.length && GAPS[i]) await new Promise((r) => setTimeout(r, GAPS[i] * 1000));
}
console.table(rows);
