// Probes a prompt cache behind OpenCode Go (https://opencode.ai/docs/console/go/) with one captured
// Chat Completions request. Used for Part 5 with DeepSeek V4.1 Flash.
//
//   OPENCODE_GO_API_KEY=... node experiments/opencode-go-probe.mjs captures/<run>/001-request.json
//
// Sends the request with a fresh first line (so nothing earlier is cached), then again with the same
// and with a different x-opencode-session header, then with one part changed at a time. Prints the
// input and cached token counts of each. Replies are capped at 16 tokens.
import fs from "node:fs";
const KEY = process.env.OPENCODE_GO_API_KEY;
const base = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const nonce = Math.random().toString(36).slice(2, 10);
const mk = (edit) => { const b = structuredClone(base); b.stream = false; delete b.stream_options; b.max_tokens = 16; edit?.(b); return b; };
async function send(label, body, session) {
  const headers = { "content-type": "application/json", authorization: `Bearer ${KEY}` };
  if (session) headers["x-opencode-session"] = session;
  const r = await fetch("https://opencode.ai/inference/go/openai/v1/chat/completions", { method: "POST", headers, body: JSON.stringify(body) });
  const j = await r.json(); const u = j.usage ?? {};
  console.log(label.padEnd(46), r.status, "input", u.prompt_tokens, "cached", u.prompt_tokens_details?.cached_tokens, j.error ? JSON.stringify(j.error).slice(0, 200) : "");
  await new Promise((r) => setTimeout(r, 4000));
}
// a fresh system prompt start so nothing earlier is in the cache
const fresh = (b) => { b.messages[0].content = `Run ${nonce}.\n` + b.messages[0].content; };
await send("1 fresh, session A", mk(fresh), "session-A-" + nonce);
await send("2 same, session A", mk(fresh), "session-A-" + nonce);
await send("3 same, session B", mk(fresh), "session-B-" + nonce);
await send("4 same, session B again", mk(fresh), "session-B-" + nonce);
await send("5 same, no session header", mk(fresh));
await send("6 same, no session header again", mk(fresh));
await send("7 session A, last message changed", mk((b) => { fresh(b); b.messages.at(-1).content = "changed " + nonce; }), "session-A-" + nonce);
await send("8 session A, user prompt changed", mk((b) => { fresh(b); b.messages[1].content = "Different question " + nonce; }), "session-A-" + nonce);
await send("9 session A, one tool description changed", mk((b) => { fresh(b); b.tools[0].function.description += " " + nonce; }), "session-A-" + nonce);
await send("10 session A, last tool description changed", mk((b) => { fresh(b); b.tools.at(-1).function.description += " " + nonce; }), "session-A-" + nonce);
