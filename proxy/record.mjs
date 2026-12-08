#!/usr/bin/env node
// A pass-through recording proxy for LLM APIs.
//
//   node proxy/record.mjs --port 8899 --out captures/my-run
//
// Point a harness at http://127.0.0.1:8899/<route>/... and every request is
// forwarded to the real upstream. For each request it writes:
//   NNN-request.json   the JSON body as sent (credentials never written)
//   NNN-meta.json      method, path, upstream, redacted headers, status
//   NNN-usage.json     the usage block(s) found in the response (SSE or JSON)
//
// Routes (prefix -> upstream):
//   /anthropic  -> https://api.anthropic.com
//   /openai     -> https://api.openai.com
//   /chatgpt    -> https://chatgpt.com/backend-api
// Anything else is forwarded to https://api.anthropic.com, so a bare
// ANTHROPIC_BASE_URL=http://127.0.0.1:8899 works too.

import http from "node:http";
import https from "node:https";
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, all) => {
    if (a.startsWith("--")) acc.push([a.slice(2), all[i + 1]]);
    return acc;
  }, []),
);
const PORT = Number(args.port ?? 8899);
const OUT = path.resolve(args.out ?? "captures/run");
fs.mkdirSync(OUT, { recursive: true });

const ROUTES = [
  ["/anthropic", "https://api.anthropic.com"],
  ["/openai", "https://api.openai.com"],
  ["/chatgpt", "https://chatgpt.com/backend-api"],
];
const SECRET_HEADERS = /^(authorization|x-api-key|cookie|chatgpt-account-id|openai-organization|openai-project|x-goog-api-key)$/i;

let counter = 0;

function route(url) {
  for (const [prefix, upstream] of ROUTES) {
    if (url === prefix || url.startsWith(prefix + "/")) {
      return { upstream, rest: url.slice(prefix.length) || "/" };
    }
  }
  return { upstream: "https://api.anthropic.com", rest: url };
}

function decode(buf, encoding) {
  if (!buf.length) return buf;
  switch ((encoding ?? "").toLowerCase()) {
    case "gzip": return zlib.gunzipSync(buf);
    case "br": return zlib.brotliDecompressSync(buf);
    case "deflate": return zlib.inflateSync(buf);
    case "zstd": return zlib.zstdDecompressSync(buf);
    default: return buf;
  }
}

// Pull every object that looks like token usage out of a response body,
// whether it is one JSON document or an SSE stream of them.
function findUsage(text) {
  const found = [];
  const visit = (node) => {
    if (!node || typeof node !== "object") return;
    if (node.usage && typeof node.usage === "object") found.push(node.usage);
    if (node.usageMetadata) found.push(node.usageMetadata);
    for (const v of Object.values(node)) if (v && typeof v === "object" && v !== node.usage) visit(v);
  };
  const tryParse = (s) => { try { visit(JSON.parse(s)); } catch {} };
  if (text.includes("data:")) {
    for (const line of text.split("\n")) {
      if (line.startsWith("data:")) tryParse(line.slice(5).trim());
    }
  } else {
    tryParse(text);
  }
  return found;
}

const server = http.createServer((req, res) => {
  const n = String(++counter).padStart(3, "0");
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    const raw = Buffer.concat(chunks);
    const { upstream, rest } = route(req.url);
    const target = new URL(upstream + rest);

    let bodyText = "";
    try { bodyText = decode(raw, req.headers["content-encoding"]).toString("utf8"); } catch { bodyText = ""; }
    const isModelCall = /messages|responses|completions|generateContent/.test(rest) && req.method === "POST";
    if (isModelCall && bodyText) {
      try {
        fs.writeFileSync(path.join(OUT, `${n}-request.json`), JSON.stringify(JSON.parse(bodyText), null, 2));
      } catch {
        fs.writeFileSync(path.join(OUT, `${n}-request.txt`), bodyText);
      }
    }

    const headers = { ...req.headers, host: target.host };
    delete headers["content-length"];
    const redacted = Object.fromEntries(
      Object.entries(req.headers).map(([k, v]) => [k, SECRET_HEADERS.test(k) ? "<redacted>" : v]),
    );

    const up = https.request(
      target,
      { method: req.method, headers: { ...headers, "content-length": raw.length } },
      (upRes) => {
        res.writeHead(upRes.statusCode ?? 502, upRes.headers);
        const out = [];
        upRes.on("data", (c) => { out.push(c); res.write(c); });
        upRes.on("end", () => {
          res.end();
          if (!isModelCall) return;
          let text = "";
          try { text = decode(Buffer.concat(out), upRes.headers["content-encoding"]).toString("utf8"); } catch {}
          const usage = findUsage(text);
          fs.writeFileSync(path.join(OUT, `${n}-usage.json`), JSON.stringify(usage, null, 2));
          fs.writeFileSync(
            path.join(OUT, `${n}-meta.json`),
            JSON.stringify({ method: req.method, path: rest, upstream, status: upRes.statusCode, headers: redacted }, null, 2),
          );
          if (upRes.statusCode >= 400) fs.writeFileSync(path.join(OUT, `${n}-error.txt`), text.slice(0, 4000));
          const last = usage.at(-1) ?? {};
          console.log(`${n} ${req.method} ${rest} -> ${upRes.statusCode} usage=${JSON.stringify(last)}`);
        });
      },
    );
    up.on("error", (e) => { res.writeHead(502); res.end(String(e)); console.error(n, e.message); });
    up.end(raw);
  });
});

server.on("upgrade", (req, socket) => {
  // 426 Upgrade Required: clients such as Codex then fall back to HTTP at once.
  console.error(`websocket upgrade on ${req.url} refused: this proxy records HTTP only`);
  socket.end("HTTP/1.1 426 Upgrade Required\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
});

server.listen(PORT, "127.0.0.1", () => console.log(`recording to ${OUT} on http://127.0.0.1:${PORT}`));
