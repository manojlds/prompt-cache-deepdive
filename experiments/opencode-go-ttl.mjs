// Resends one captured Chat Completions request through OpenCode Go after 5 seconds, 5 minutes and
// 20 more minutes, in one session, and prints how much each read from the cache. Used for Part 5.
//
//   OPENCODE_GO_API_KEY=... node experiments/opencode-go-ttl.mjs captures/<run>/001-request.json
import fs from "node:fs";
const KEY = process.env.OPENCODE_GO_API_KEY;
const b = JSON.parse(fs.readFileSync(process.argv[2], "utf8")); const nonce = Math.random().toString(36).slice(2, 10);
b.stream = false; delete b.stream_options; b.max_tokens = 16; b.messages[0].content = `Run ${nonce}.\n` + b.messages[0].content;
const send = async (label) => { const r = await fetch("https://opencode.ai/inference/go/openai/v1/chat/completions", { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${KEY}`, "x-opencode-session": "session-T-" + nonce }, body: JSON.stringify(b) }); const j = await r.json(); console.log(new Date().toISOString().slice(11, 19), label, r.status, "input", j.usage?.prompt_tokens, "cached", j.usage?.prompt_tokens_details?.cached_tokens); };
const wait = (s) => new Promise((r) => setTimeout(r, s * 1000));
await send("first"); await wait(5); await send("after 5 s"); await wait(300); await send("after 5 min"); await wait(1200); await send("after 20 min more");
