"""Send one OpenAI-format request with cache marks through LiteLLM to five
providers, and record what each provider would actually receive.

    uv run --with litellm what_litellm_sends.py

Nothing leaves the machine: httpx's transport is patched in-process, so
LiteLLM builds its real requests against the real provider URLs (its
behaviour depends on the URL), and each request gets a canned reply. The
requests are written to ../captures/litellm/<provider>-<n>.json, and a summary
is printed.
"""
import json
import os
import re
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent.parent / "captures" / "litellm"
OUT.mkdir(parents=True, exist_ok=True)
for f in OUT.glob("*.json"):
    f.unlink()

for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY"):
    os.environ[k] = "fake-key-for-recording"
os.environ.update(AWS_ACCESS_KEY_ID="AKIAFAKE", AWS_SECRET_ACCESS_KEY="fake", AWS_REGION_NAME="us-east-1")

SEEN = []

USAGE_OPENAI = {"prompt_tokens": 3000, "completion_tokens": 5, "total_tokens": 3005,
                "prompt_tokens_details": {"cached_tokens": 2944}}


def canned(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    body = request.content.decode() if request.content else ""
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = body
    SEEN.append((request.method, url, parsed))
    host = request.url.host
    if "anthropic.com" in host:
        data = {"id": "msg_x", "type": "message", "role": "assistant", "model": "claude",
                "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 12, "output_tokens": 2, "cache_read_input_tokens": 2900,
                          "cache_creation_input_tokens": 88}}
    elif "bedrock" in host:
        data = {"output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}}, "stopReason": "end_turn",
                "usage": {"inputTokens": 12, "outputTokens": 2, "totalTokens": 14,
                          "cacheReadInputTokens": 2900, "cacheWriteInputTokens": 88}, "metrics": {"latencyMs": 1}}
    elif "googleapis.com" in host and "cachedContents" in url:
        data = {"name": "cachedContents/demo123", "model": "models/gemini-2.5-flash",
                "expireTime": "2026-12-05T13:00:00Z", "usageMetadata": {"totalTokenCount": 2900}}
        if request.method == "GET":
            data = {"cachedContents": []}
    elif "googleapis.com" in host:
        data = {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 3000, "candidatesTokenCount": 2, "totalTokenCount": 3002,
                                  "cachedContentTokenCount": 2900}}
    elif url.endswith("/responses"):
        data = {"id": "resp_x", "object": "response", "created_at": 0, "status": "completed", "model": "m",
                "output": [{"type": "message", "id": "msg_x", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": "ok", "annotations": []}]}],
                "usage": {"input_tokens": 3000, "output_tokens": 2, "total_tokens": 3002,
                          "input_tokens_details": {"cached_tokens": 2944, "cache_write_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 0}}}
    else:  # OpenAI-compatible chat completions
        data = {"id": "chatcmpl-x", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": USAGE_OPENAI}
    return httpx.Response(200, json=data, request=request)


class Recorder(httpx.BaseTransport):
    def handle_request(self, request):
        request.read()
        return canned(request)


class AsyncRecorder(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request):
        await request.aread()
        return canned(request)


_init, _ainit = httpx.Client.__init__, httpx.AsyncClient.__init__
httpx.Client.__init__ = lambda self, *a, **kw: _init(self, *a, **{**kw, "transport": Recorder()})
httpx.AsyncClient.__init__ = lambda self, *a, **kw: _ainit(self, *a, **{**kw, "transport": AsyncRecorder()})

import litellm  # noqa: E402  (after the patch, so its clients use the recorder)

LONG = ("You are a careful coding agent. Prefer small diffs and explain your changes. " * 120).strip()
MESSAGES = [
    {"role": "system", "content": [{"type": "text", "text": LONG, "cache_control": {"type": "ephemeral"}}]},
    {"role": "user", "content": "Read stats.py."},
    {"role": "assistant", "content": "It defines mean and median."},
    {"role": "user", "content": [{"type": "text", "text": "What does median do with an empty list?",
                                  "cache_control": {"type": "ephemeral"}}]},
]
TOOLS = [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
          "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]

TARGETS = [
    ("anthropic", "anthropic/claude-sonnet-5-5"),
    ("bedrock", "bedrock/converse/anthropic.claude-sonnet-4-5-20250929-v1:0"),
    ("openai", "openai/gpt-5.5"),
    ("openai-5.6", "openai/gpt-5.6"),
    ("deepseek", "deepseek/deepseek-chat"),
    ("gemini", "gemini/gemini-2.5-flash"),
]


def marks(node, path="$"):
    """Every place a cache instruction appears in a request body."""
    found = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("cache_control", "cachePoint", "prompt_cache_breakpoint", "cachedContent", "prompt_cache_options"):
                found.append(f"{path}.{k}={json.dumps(v)[:60]}")
            found += marks(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            found += marks(v, f"{path}[{i}]")
    return found


for label, model in TARGETS:
    SEEN.clear()
    try:
        r = litellm.completion(model=model, messages=MESSAGES, tools=TOOLS, max_tokens=64)
        usage = r.usage.model_dump() if hasattr(r.usage, "model_dump") else dict(r.usage)
        outcome = f"usage -> prompt_tokens={usage.get('prompt_tokens')} cached={(usage.get('prompt_tokens_details') or {}).get('cached_tokens')}"
    except Exception as e:  # noqa: BLE001
        outcome = f"error: {type(e).__name__}: {str(e)[:160]}"
    print(f"\n== {label} ({model})  {outcome}")
    for i, (method, url, body) in enumerate(SEEN):
        (OUT / f"{label}-{i}.json").write_text(json.dumps({"method": method, "url": url, "body": body}, indent=2))
        short_url = re.sub(r"key=[^&]+", "key=…", url)
        print(f"  {method} {short_url}")
        for m in marks(body) or ["(no cache instructions in the body)"]:
            print(f"     {m}")
