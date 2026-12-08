"""What a prompt cache actually stores, shown on one small real model and one prompt.

    .venv/bin/python kv_demo.py

Uses HuggingFaceTB/SmolLM2-135M-Instruct (a Llama-architecture chat model with RoPE and
grouped-query attention) on CPU in bfloat16, the 16-bit format models are usually served in, and one prompt: a short agent
system prompt and a user question, in the model's chat template. It prints five steps and writes two
figures to ../figures/.

1. The prompt as tokens.
2. The KV cache that prefill leaves behind: its shape, measured size, and the
   same size from layers x KV heads x head size.
3. Reusing the system prompt's cache for the question gives the same next
   token as computing everything from scratch (scores differ only by 16-bit rounding).
4. Changing one token changes the keys and values of every later position in
   every layer above the first, and nothing before it.
5. Putting a timestamp in front shifts every position, so none of the old
   cache can be reused even though the text after it is identical.
"""

import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from transformers.cache_utils import DynamicCache

MODEL = "HuggingFaceTB/SmolLM2-135M-Instruct"
FIG = Path(__file__).resolve().parent.parent / "figures"
FIG.mkdir(exist_ok=True)
torch.manual_seed(0)

tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16)
model.eval()
cfg = model.config

SYSTEM = (
    "You are a careful coding agent. You can read files, run shell commands and "
    "edit code. Prefer small diffs. Explain what you changed and why. "
)
TOOLS = (
    "Tools: read_file(path) returns a file. run(cmd) runs a shell command. "
    "edit(path, old, new) replaces text in a file."
)
QUESTION = "Why does median fail on an empty list?"


def chat(system, user=None):
    """The prompt as the model sees it: its chat template, with role markers."""
    msgs = [{"role": "system", "content": system}]
    if user is not None:
        msgs.append({"role": "user", "content": user})
    return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=user is not None)


def ids(text):
    return tok(text, return_tensors="pt").input_ids


def kv_by_layer(cache):
    """[(K, V)] per layer, each shaped (batch, kv_heads, seq, head_dim)."""
    if hasattr(cache, "layers"):
        return [(layer.keys, layer.values) for layer in cache.layers]
    return [(cache.key_cache[i], cache.value_cache[i]) for i in range(len(cache.key_cache))]


@torch.no_grad()
def prefill(input_ids, cache=None):
    out = model(input_ids=input_ids, past_key_values=cache, use_cache=True)
    return out.logits, out.past_key_values


# ---------------------------------------------------------------- 1. tokens
SYS = SYSTEM + TOOLS
full_text, prefix_text = chat(SYS, QUESTION), chat(SYS)
assert full_text.startswith(prefix_text)
full = ids(full_text)
prefix = ids(prefix_text)
assert torch.equal(full[:, :prefix.shape[1]], prefix)
suffix = full[:, prefix.shape[1]:]
print(full_text)
print("== 1. The prompt as tokens")
print(f"system message: {prefix.shape[1]} tokens, question: {suffix.shape[1]} tokens, total: {full.shape[1]}")
print("first 12 tokens:", [tok.decode([t]) for t in full[0, :12]])
print("last 8 tokens:", [tok.decode([t]) for t in full[0, -8:]])

# ---------------------------------------------------------------- 2. size
print("\n== 2. The KV cache prefill leaves behind")
full_logits, full_cache = prefill(full)
layers = kv_by_layer(full_cache)
k0, v0 = layers[0]
measured = sum(k.numel() * k.element_size() + v.numel() * v.element_size() for k, v in layers)
head_dim = cfg.hidden_size // cfg.num_attention_heads
nbytes = k0.element_size()
per_token = 2 * cfg.num_hidden_layers * cfg.num_key_value_heads * head_dim * nbytes
print(f"{len(layers)} layers; each keeps keys {tuple(k0.shape)} and values {tuple(v0.shape)} (batch, KV heads, tokens, head size), dtype {k0.dtype}")
print(f"{cfg.num_attention_heads} query heads share {cfg.num_key_value_heads} KV heads")
print(f"measured: {measured:,} bytes for {full.shape[1]} tokens = {measured / full.shape[1] / 1024:.1f} KiB per token")
print(f"worked out: 2 (key, value) x {cfg.num_hidden_layers} layers x {cfg.num_key_value_heads} KV heads x {head_dim} numbers x {nbytes} bytes = {per_token:,} bytes = {per_token/1024:.1f} KiB per token")
print(f"100k tokens = {per_token * 100_000 / 2**30:.1f} GiB")
for name, L, kvh, hd in [("Llama 3.1 8B", 32, 8, 128), ("Llama 3.1 70B", 80, 8, 128), ("Llama 3.1 405B", 126, 8, 128)]:
    bpt = 2 * L * kvh * hd * 2
    print(f"  for scale, {name:15s} {bpt/1024:4.0f} KiB/token -> 100k tokens = {bpt*100_000/2**30:5.1f} GiB")

# ---------------------------------------------------------------- 3. reuse
print("\n== 3. Reusing the system prompt's cache")
_, prefix_cache = prefill(prefix)
c = DynamicCache()
for i, (k, v) in enumerate(kv_by_layer(prefix_cache)):
    c.update(k.clone(), v.clone(), i)
cached_logits, _ = prefill(suffix, c)
f, g = full_logits[0, -1].float(), cached_logits[0, -1].float()
print(f"from scratch: computed {full.shape[1]} tokens; with the cache: computed {suffix.shape[1]}")
print(f"next token from scratch {tok.decode([f.argmax().item()])!r}, with the cache {tok.decode([g.argmax().item()])!r}")
print(f"largest score difference: {(f - g).abs().max().item():.3g} (scores range {f.min().item():.1f} to {f.max().item():.1f})")
top_f, top_g = f.topk(5).indices.tolist(), g.topk(5).indices.tolist()
print(f"top 5 from scratch: {[tok.decode([t]) for t in top_f]}")
print(f"top 5 with cache:   {[tok.decode([t]) for t in top_g]}")
pf, pg = f.softmax(-1), g.softmax(-1)
print(f"probability of the top token: {pf.max().item():.3f} vs {pg.max().item():.3f}")

# ---------------------------------------------------------------- 3. one changed token
print("\n== 4. Change one token in the system prompt")
a = full
b = a.clone()
you = tok(" you", add_special_tokens=False).input_ids[0]
p = [i for i in range(a.shape[1]) if a[0, i] == you][-1]   # the " you" in "Explain what you changed"
b[0, p] = tok(" banana", add_special_tokens=False).input_ids[-1]
print("around it:", repr(tok.decode(a[0, p-6:p+5])))
print(f"{a.shape[1]} tokens; token {p} changed from {tok.decode(a[0, p])!r} to {tok.decode(b[0, p])!r}")
_, ca = prefill(a)
_, cb = prefill(b)

def per_position_change(c1, c2):
    rows = []
    for (k1, v1), (k2, v2) in zip(kv_by_layer(c1), kv_by_layer(c2)):
        d = (k1 - k2).float().abs().amax(dim=(0, 1, 3)) + (v1 - v2).float().abs().amax(dim=(0, 1, 3))
        rows.append(d.numpy())
    return np.stack(rows)  # layers x positions

change = per_position_change(ca, cb)
changed = change > 1e-4
print(f"layer 0: positions changed = {np.flatnonzero(changed[0]).tolist()}")
print(f"layer 1: first changed position = {np.flatnonzero(changed[1]).min()}, all after it changed: {bool(changed[1, p:].all())}")
print(f"any change before position {p} in any layer: {bool(changed[:, :p].any())}")

# ---------------------------------------------------------------- 4. one token at the front
print("\n== 5. Put a timestamp in front")
# The timestamp goes at the start of the system message, on its own line, as a harness would put it.
shifted = ids(chat("12:04\n" + SYS, QUESTION))
extra = shifted.shape[1] - a.shape[1]
q = next(i for i in range(a.shape[1]) if a[0, i] != shifted[0, i])   # where the timestamp starts
assert torch.equal(a[0, :q], shifted[0, :q]) and torch.equal(a[0, q:], shifted[0, q + extra:])
print(f"timestamp tokens: {[tok.decode([t]) for t in shifted[0, q:q + extra]]}, inserted after {q} tokens: {[tok.decode([t]) for t in a[0, :q]]}")
_, cs = prefill(shifted)
# Match each original token with the same token in the shifted run: the same position
# before the timestamp, `extra` positions later after it.
same_text = []
for (k1, v1), (k2, v2) in zip(kv_by_layer(ca), kv_by_layer(cs)):
    k2a = torch.cat([k2[:, :, :q], k2[:, :, q + extra:]], dim=2)
    v2a = torch.cat([v2[:, :, :q], v2[:, :, q + extra:]], dim=2)
    d = (k1 - k2a).float().abs().amax(dim=(0, 1, 3)) + (v1 - v2a).float().abs().amax(dim=(0, 1, 3))
    same_text.append(d.numpy())
same_text = np.stack(same_text)
reusable = (same_text < 1e-4).all(axis=0).sum()
print(f"{extra} token(s) added; tokens whose K and V are unchanged in every layer: {reusable} of {a.shape[1]} (the {q} before the timestamp: {bool((same_text[:, :q] < 1e-4).all())})")

# ---------------------------------------------------------------- figures
def heat(data, title, path, mark=None):
    fig, ax = plt.subplots(figsize=(12, 3.6), dpi=150)
    ax.imshow(data > 1e-4, aspect="auto", cmap="Oranges", interpolation="nearest", vmin=0, vmax=1.4)
    ax.set_xlabel("token position in the prompt")
    ax.set_ylabel("layer")
    ax.set_title(title, loc="left", fontsize=11)
    if mark is not None:
        ax.axvline(mark - 0.5, color="#1f3a5f", lw=1.2)
    ax.invert_yaxis()
    fig.tight_layout()
    fig.savefig(path)
    fig.savefig(path.with_suffix(".svg"))
    plt.close(fig)

heat(change, f"Which keys and values change when token {p} changes (orange = changed)", FIG / "kv-one-token-changed.png", mark=p)
heat(same_text, "The same prompt with a timestamp at the start of the system message (orange = changed)", FIG / "kv-timestamp-prepended.png")
print(f"\nfigures written to {os.path.relpath(FIG)}")
