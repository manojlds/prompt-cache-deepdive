#!/usr/bin/env node
// Implicit caching on the public Gemini API, with the tools and system prompt of a captured agy request.
//
//   GEMINI_API_KEY=... node experiments/gemini-probe.mjs <captured agy request.json> <test> [seconds] [model]
//
// Tests (each run puts a fresh nonce in the first tool's description, so it starts cold):
//   share    two requests, same tools and system prompt, different prompts
//   id       the same, but a different conversation ID at the end of the system prompt
//   compact  a conversation of two turns, then the same tools and system prompt with a summary instead of the history
//   idle     a turn, [seconds] idle, then the next turn on a new connection
//   idle-keep  the same on the same connection
// Environment: STREAM=1 streams the reply, LEVEL=MEDIUM sets the thinking level, PAD=1 makes the second turn about 400 tokens longer.
import fs from "node:fs";
import https from "node:https";
import { randomUUID } from "node:crypto";

const [file, test, secs = "5", model = "gemini-4-neon"] = process.argv.slice(2);
const KEY = process.env.GEMINI_API_KEY;
if (!KEY) throw new Error("set GEMINI_API_KEY");
const base = JSON.parse(fs.readFileSync(file, "utf8")).request;
const tools = structuredClone(base.tools);
tools[0].functionDeclarations[0].description = `[${randomUUID()}] ` + tools[0].functionDeclarations[0].description;
const system = base.systemInstruction.parts[0].text;
const oldId = system.match(/Conversation ID: (\S+)/)[1];
const withId = (id) => system.replaceAll(oldId, id);
const u = (text) => ({ role: "user", parts: [{ text }] });
const m = (text) => ({ role: "model", parts: [{ text }] });
const sleep = (s) => new Promise((r) => setTimeout(r, s * 1000));
const keep = new https.Agent({ keepAlive: true, keepAliveMsecs: 1000, maxSockets: 1 });

function send(label, sys, contents, agent) {
  const body = JSON.stringify({
    tools, systemInstruction: { parts: [{ text: sys }] }, contents,
    generationConfig: { maxOutputTokens: 300, thinkingConfig: { thinkingLevel: process.env.LEVEL ?? "LOW" } },
  });
  return new Promise((resolve, reject) => {
    const req = https.request(`https://generativelanguage.googleapis.com/v1beta/models/${model}:${process.env.STREAM ? "streamGenerateContent?alt=sse" : "generateContent"}`, {
      method: "POST", agent: agent ?? new https.Agent({ keepAlive: false }),
      headers: { "content-type": "application/json", "content-length": Buffer.byteLength(body), "x-goog-api-key": KEY },
    }, (res) => {
      let t = ""; res.on("data", (c) => (t += c)); res.on("end", () => {
        if (res.statusCode !== 200) return reject(new Error(`${res.statusCode} ${t.slice(0, 400)}`));
        const q = process.env.STREAM
          ? t.split("\n").filter((l) => l.startsWith("data:")).map((l) => JSON.parse(l.slice(5)).usageMetadata).filter(Boolean).at(-1)
          : JSON.parse(t).usageMetadata;
        console.log(`${test} ${secs}s | ${label} | input ${q.promptTokenCount} read ${q.cachedContentTokenCount ?? 0} | reused socket ${req.reusedSocket}`);
        resolve();
      });
    });
    req.on("error", reject); req.end(body);
  });
}

const A = randomUUID(), s = withId(A);
const p1 = u("What does median in stats.py do with an empty list? It is: s = sorted(xs); n = len(s); return s[n//2] if n%2 else (s[n//2-1]+s[n//2])/2");
const two = [p1, m("It raises IndexError, because s[-1] doesn't exist on an empty list."), u("How would you make it raise ValueError? One line." + (process.env.PAD ? "\nOther callers: " + Array.from({ length: 60 }, (_, i) => `report_${i}(xs)`).join(", ") : ""))];
if (test === "share" || test === "id") {
  await send("first", s, [p1]); await sleep(+secs);
  await send("second, other prompt", test === "id" ? withId(randomUUID()) : s, [u("List three uses of a median.")]);
} else if (test === "compact") {
  await send("turn 1", s, [p1]); await sleep(4);
  await send("turn 2", s, two); await sleep(4);
  await send("after compaction", s, [u("<CONTEXT_SUMMARY> We discussed median in stats.py, which raises IndexError on an empty list. </CONTEXT_SUMMARY>"), u("Which function did we discuss?")]);
} else {
  const ag = test === "idle-keep" ? keep : undefined;
  await send("turn 1", s, [p1], ag); await sleep(+secs); await send("turn 2", s, two, ag);
}
keep.destroy();
