#!/usr/bin/env node
// Does prompt_cache_key keep cache entries apart, and can a request with a different prompt
// still read the developer message in implicit mode?
//
//   OPENAI_API_KEY=... node experiments/openai-keys.mjs [model]
//
// Sends one unique ~11,000-token developer message five times, each with a different one-word
// user message, no cache options (implicit mode) and no breakpoints: key A, key B, key A again,
// no key, no key again.
//
// gpt-6-luna, 2026-12-09 (input 11,022 each time):
//   key A         read 0       written 11,019
//   key B         read 0       written 11,019
//   key A again   read 11,014  written 5
//   no key        read 0       written 11,019
//   no key again  read 11,014  written 5

const MODEL = process.argv[2] ?? "gpt-6-luna";
const KEY = process.env.OPENAI_API_KEY;
if (!KEY) throw new Error("set OPENAI_API_KEY");

let seed = 23;
const rand = () => ((seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31);
const WORDS = "cache prefix token block request model server reply tool user".split(" ");
const filler = (n) => Array.from({ length: n }, () => WORDS[Math.floor(rand() * WORDS.length)]).join(" ");
const nonce = `keys ${Date.now()}`;
const developer = `${nonce}\nAnswer OK.\n${filler(11000)}`;

async function send(label, key, message) {
  const res = await fetch("https://api.openai.com/v1/responses", {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${KEY}` },
    body: JSON.stringify({
      model: MODEL,
      input: [{ role: "developer", content: developer }, { role: "user", content: message }],
      ...(key ? { prompt_cache_key: key } : {}),
      store: false,
      reasoning: { effort: "low" },
      max_output_tokens: 64,
    }),
  });
  const body = await res.json();
  if (!res.ok) throw new Error(JSON.stringify(body.error ?? body));
  const d = body.usage.input_tokens_details;
  console.log(`${label.padEnd(14)} input ${body.usage.input_tokens}  read ${d.cached_tokens}  written ${d.cache_write_tokens}`);
}

await send("key A", `A-${nonce}`, "one");
await send("key B", `B-${nonce}`, "two");
await send("key A again", `A-${nonce}`, "three");
await send("no key", null, "four");
await send("no key again", null, "five");
