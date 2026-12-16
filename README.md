# prompt-cache-deepdive

The companion repo for the stacktoheap series *Prompt Caching Deep Dive*, starting with
[Part 1: Inside the KV Cache](https://stacktoheap.com/blog/2026/12/08/prompt-caching-part-1/). Later parts cover
Anthropic and Claude Code, then OpenAI, the other harnesses and LiteLLM. Everything was run or read between 2026-12-05
and 2026-12-10.

| Folder | What it is |
|---|---|
| `kv-demo/` | `kv_demo.py`: a small real chat model (SmolLM2-135M-Instruct, bfloat16, on CPU) and one prompt, showing what a KV cache holds, that reusing it gives the same answer, and why only a prefix can be reused. Writes the figures in `figures/`. `kv_timing.py`: times the model on a GPU, from scratch and with the cache, for the table in Part 1. |
| `proxy/` | `record.mjs`: a pass-through recording proxy for Anthropic, OpenAI and the ChatGPT/Codex backend. `prefix_diff.py`: checks that each captured request starts with the previous one, and names the first difference. `markers.py`: lists where `cache_control` sits in an Anthropic request. |
| `litellm/` | `what_litellm_sends.py`: one OpenAI-format request with cache marks through LiteLLM to six models, recorded in-process with nothing sent. `cache_live.py`: a step-by-step demo for an audience that sends one request to several models through a LiteLLM endpoint and shows how much each provider read from its cache, with and without cache marks, and as you change the request. `config.live.yaml`: a local proxy config for it. `config.example.yaml`: a proxy config with the caching knobs explained. `config.openai.yaml` and `config.chat.yaml`: the proxy configs for the Part 4 runs, with every model sent through the recording proxy. |
| `notes/` | What each harness and LiteLLM do, from their source with file:line references (`pi.md`, `opencode.md`, `codex.md`, `litellm.md`), the provider docs (`providers.md`), and the captured traffic (`captures.md`). |
| `experiments/` | `sample-project/`: the one-file repo every harness was asked about. `openai-timing.mjs`: the OpenAI cache timing script from Part 3. `litellm-chat.mjs`: one agent-shaped Chat Completions conversation through LiteLLM, plain, with a `prompt_cache_key`, or with `cache_control` breakpoints. `litellm-chat-live.mjs`: a real tool loop through LiteLLM with thinking on. `opencode-go-probe.mjs` and `opencode-go-ttl.mjs`: one captured request sent through OpenCode Go with the session header and parts of the request changed, and again after a wait, for Part 5. |

## Run it

```bash
# The KV cache on a small model
cd kv-demo && uv sync
uv run kv_demo.py
uv run kv_live.py     # the same thing step by step, for showing live: press Enter between steps, then edit the prompt

# Record a harness (Claude Code here) and check its prefix
node proxy/record.mjs --port 8899 --out captures/claude-code &
cd experiments/sample-project && git init -q && git add -A && git commit -qm init
ANTHROPIC_BASE_URL=http://127.0.0.1:8899 claude -p "Read stats.py and tell me what median does with an empty list."
cd ../.. && python3 proxy/prefix_diff.py captures/claude-code && python3 proxy/markers.py captures/claude-code/*-request.json

# What LiteLLM sends
cd litellm && uv run --with litellm what_litellm_sends.py

# Caching through a LiteLLM endpoint, live: the same request to a Claude, a GPT and a DeepSeek, side by side
cp .env.example .env    # then set LITELLM_BASE_URL and LITELLM_API_KEY in it
uv run cache_live.py
```

How to route Codex, pi and OpenCode through the proxy is in `notes/captures.md`.

`captures/` is gitignored: raw requests contain each harness's full system prompt, your paths and account metadata.
The proxy never writes credential headers, but read a capture before sharing it.
