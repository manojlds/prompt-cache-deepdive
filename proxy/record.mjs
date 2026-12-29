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
//   /opencode-go -> https://opencode.ai/inference/go
//   /gemini     -> https://generativelanguage.googleapis.com
// With --upstream URL, everything is forwarded there instead (for clients such as
// agy that take a host but not a path: CLOUD_CODE_URL=http://127.0.0.1:8899).
// Anything else is forwarded to https://api.anthropic.com, so a bare
// ANTHROPIC_BASE_URL=http://127.0.0.1:8899 works too.
//
// WebSockets are refused with 426 (Codex then falls back to HTTP) unless the
// proxy is started with --websocket 1: then the socket is passed through and
// each response.create frame and its response.completed usage are recorded.
//
// --delay-ms N holds each HTTP model request N ms before forwarding it, to see
// whether the cache needs time after a response before it can be read.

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
  ["/opencode-go", "https://opencode.ai/inference/go"],
  ["/gemini", "https://generativelanguage.googleapis.com"],
];
const SECRET_HEADERS = /^(authorization|x-api-key|cookie|chatgpt-account-id|openai-organization|openai-project|x-goog-api-key)$/i;

let counter = 0;

function route(url) {
  if (args.upstream) return { upstream: args.upstream, rest: url };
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
function findUsage(text, { sse = text.includes("data:") } = {}) {
  const found = [];
  const visit = (node) => {
    if (!node || typeof node !== "object") return;
    if (node.usage && typeof node.usage === "object") found.push(node.usage);
    if (node.usageMetadata) found.push(node.usageMetadata);
    for (const v of Object.values(node)) if (v && typeof v === "object" && v !== node.usage) visit(v);
  };
  const tryParse = (s) => { try { visit(JSON.parse(s)); } catch {} };
  if (sse) {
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
    const isModelCall = /messages|responses|completions|generateContent|interactions/i.test(rest) && req.method === "POST";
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

    const delay = isModelCall ? Number(args["delay-ms"] ?? 0) : 0;
    if (delay) console.log(`${n} holding ${delay} ms before forwarding`);
    setTimeout(() => forward(), delay);
    function forward() {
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
    }
  });
});

// WebSocket frames, one direction at a time. Client frames are masked; server
// frames are not. Text messages may be split over continuation frames.
function frameReader(onMessage) {
  let buf = Buffer.alloc(0);
  let parts = [];
  return (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    for (;;) {
      if (buf.length < 2) return;
      const fin = buf[0] & 0x80, op = buf[0] & 0x0f, masked = buf[1] & 0x80;
      let len = buf[1] & 0x7f, off = 2;
      if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); off = 4; }
      else if (len === 127) { if (buf.length < 10) return; len = Number(buf.readBigUInt64BE(2)); off = 10; }
      const maskOff = off; if (masked) off += 4;
      if (buf.length < off + len) return;
      const payload = Buffer.from(buf.subarray(off, off + len));
      if (masked) for (let i = 0; i < len; i++) payload[i] ^= buf[maskOff + (i % 4)];
      buf = buf.subarray(off + len);
      if (op === 0x1 || op === 0x0) {
        parts.push(payload);
        if (fin) { onMessage(Buffer.concat(parts).toString("utf8")); parts = []; }
      }
    }
  };
}

server.on("upgrade", (req, socket, head) => {
  if (!args.websocket) {
    // 426 Upgrade Required: clients such as Codex then fall back to HTTP at once.
    console.error(`websocket upgrade on ${req.url} refused (start with --websocket 1 to record it)`);
    socket.end("HTTP/1.1 426 Upgrade Required\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
    return;
  }
  // Pass the WebSocket through and record each response.create the client sends
  // and the usage in each response.completed the server sends back. Compression
  // is not offered upstream, so the frames can be read as they pass.
  const { upstream, rest } = route(req.url);
  const target = new URL(upstream + rest);
  const headers = { ...req.headers, host: target.host };
  delete headers["sec-websocket-extensions"];
  const redacted = Object.fromEntries(
    Object.entries(req.headers).map(([k, v]) => [k, SECRET_HEADERS.test(k) ? "<redacted>" : v]),
  );
  const up = https.request(target, { method: "GET", headers });
  up.on("upgrade", (upRes, upSocket, upHead) => {
    const lines = [`HTTP/1.1 ${upRes.statusCode} ${upRes.statusMessage}`];
    for (let i = 0; i < upRes.rawHeaders.length; i += 2) lines.push(`${upRes.rawHeaders[i]}: ${upRes.rawHeaders[i + 1]}`);
    socket.write(lines.join("\r\n") + "\r\n\r\n");
    console.log(`websocket open on ${rest}`);
    let current = null;
    const fromClient = frameReader((text) => {
      let msg; try { msg = JSON.parse(text); } catch { return; }
      if (msg.type !== "response.create") return;
      current = String(++counter).padStart(3, "0");
      fs.writeFileSync(path.join(OUT, `${current}-request.json`), JSON.stringify(msg, null, 2));
      fs.writeFileSync(path.join(OUT, `${current}-meta.json`),
        JSON.stringify({ transport: "websocket", path: rest, upstream, headers: redacted }, null, 2));
    });
    const fromServer = frameReader((text) => {
      let msg; try { msg = JSON.parse(text); } catch { return; }
      if (!current || !/^response\.(completed|failed|incomplete)$|^error$/.test(msg.type)) return;
      // a WebSocket message is one JSON document, never SSE, even if it contains "data:"
      const usage = findUsage(text, { sse: false });
      fs.writeFileSync(path.join(OUT, `${current}-usage.json`), JSON.stringify(usage, null, 2));
      if (msg.type !== "response.completed") fs.writeFileSync(path.join(OUT, `${current}-error.txt`), text.slice(0, 4000));
      console.log(`${current} ws ${msg.type} usage=${JSON.stringify(usage.at(-1) ?? {})}`);
    });
    if (upHead?.length) { fromServer(upHead); socket.write(upHead); }
    if (head?.length) { fromClient(head); upSocket.write(head); }
    socket.on("data", (c) => { fromClient(c); upSocket.write(c); });
    upSocket.on("data", (c) => { fromServer(c); socket.write(c); });
    socket.on("close", () => upSocket.destroy());
    upSocket.on("close", () => socket.destroy());
    socket.on("error", () => upSocket.destroy());
    upSocket.on("error", () => socket.destroy());
  });
  up.on("response", (upRes) => {
    // the upstream refused the upgrade: pass its status back
    console.error(`websocket upgrade on ${rest} refused upstream: ${upRes.statusCode}`);
    socket.end(`HTTP/1.1 ${upRes.statusCode} ${upRes.statusMessage}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);
  });
  up.on("error", (e) => { console.error("websocket", e.message); socket.destroy(); });
  up.end();
});

server.listen(PORT, "127.0.0.1", () => console.log(`recording to ${OUT} on http://127.0.0.1:${PORT}`));
