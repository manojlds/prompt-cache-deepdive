"""A live, step-by-step version of kv_demo.py for showing to an audience.

    .venv/bin/python kv_live.py            # pauses for Enter between steps
    .venv/bin/python kv_live.py --no-pause # runs straight through

Same model (SmolLM2-135M-Instruct, bfloat16, CPU) and same prompt as kv_demo.py. Four steps:

1. The prompt as tokens.
2. The KV cache that reading it leaves behind, and its size.
3. Answer the question twice, from scratch and with the system message's cache: same next token.
4. Edit the prompt yourself and see how much of the cache survives. For each edit it shows the
   tokens in two colours (still usable, must be computed again) and checks the claim against the
   real keys and values.
"""

import shutil
import sys
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from transformers.cache_utils import DynamicCache

MODEL = "HuggingFaceTB/SmolLM2-135M-Instruct"
PAUSE = "--no-pause" not in sys.argv
TEAL, ORANGE, DIM, BOLD, OFF = "\033[48;5;30;97m", "\033[48;5;208;30m", "\033[2m", "\033[1m", "\033[0m"

SYSTEM = (
    "You are a careful coding agent. You can read files, run shell commands and "
    "edit code. Prefer small diffs. Explain what you changed and why. "
    "Tools: read_file(path) returns a file. run(cmd) runs a shell command. "
    "edit(path, old, new) replaces text in a file."
)
QUESTION = "Why does median fail on an empty list?"


def step(title):
    if PAUSE:
        input(f"\n{DIM}press Enter{OFF}")
    print(f"\n{BOLD}== {title}{OFF}\n")


print(f"{DIM}loading {MODEL} …{OFF}")
tok = AutoTokenizer.from_pretrained(MODEL)
model = AutoModelForCausalLM.from_pretrained(MODEL, dtype=torch.bfloat16).eval()
cfg = model.config


def chat(system, user=None):
    msgs = [{"role": "system", "content": system}]
    if user is not None:
        msgs.append({"role": "user", "content": user})
    return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=user is not None)


def ids(text):
    return tok(text, return_tensors="pt").input_ids


def layers_of(cache):
    if hasattr(cache, "layers"):
        return [(layer.keys, layer.values) for layer in cache.layers]
    return [(cache.key_cache[i], cache.value_cache[i]) for i in range(len(cache.key_cache))]


def copy_of(cache, upto=None):
    c = DynamicCache()
    for i, (k, v) in enumerate(layers_of(cache)):
        c.update(k[:, :, :upto].clone(), v[:, :, :upto].clone(), i)
    return c


@torch.no_grad()
def run(input_ids, cache=None):
    t = time.perf_counter()
    out = model(input_ids=input_ids, past_key_values=cache, use_cache=True)
    return out.logits[0, -1].float(), out.past_key_values, (time.perf_counter() - t) * 1000


def strip(token_ids, split, width=None):
    """The tokens, the first `split` in teal and the rest in orange."""
    width = width or shutil.get_terminal_size((100, 20)).columns
    col = 0
    for i, t in enumerate(token_ids):
        s = tok.decode([t]).replace("\n", "⏎")
        if col + len(s) + 1 > width:
            print()
            col = 0
        print(f"{TEAL if i < split else ORANGE}{s}{OFF}", end=" ")
        col += len(s) + 1
    print()


def top5(scores):
    p = scores.softmax(-1)
    return "  ".join(f"{tok.decode([t])!r} {p[t].item():.0%}" for t in scores.topk(5).indices.tolist())


# ------------------------------------------------------------------ 1. tokens
step("1. The prompt, as the model sees it")
full, prefix = ids(chat(SYSTEM, QUESTION)), ids(chat(SYSTEM))
n_sys, n_all = prefix.shape[1], full.shape[1]
assert torch.equal(full[:, :n_sys], prefix)
print(chat(SYSTEM, QUESTION))
print(f"\nThat is {n_all} tokens: {TEAL} system message, {n_sys} {OFF} {ORANGE} question, {n_all - n_sys} {OFF}\n")
strip(full[0].tolist(), n_sys)

# ------------------------------------------------------------------ 2. size
step("2. Read it once. What is left behind?")
scratch, cache, ms_scratch = run(full)
layers = layers_of(cache)
k0 = layers[0][0]
measured = sum(k.numel() * k.element_size() + v.numel() * v.element_size() for k, v in layers)
head = cfg.hidden_size // cfg.num_attention_heads
per_token = 2 * cfg.num_hidden_layers * cfg.num_key_value_heads * head * k0.element_size()
print(f"{len(layers)} layers. In each one, for every token: {cfg.num_key_value_heads} keys and {cfg.num_key_value_heads} values of {head} numbers.")
print(f"shape of the keys in one layer: {tuple(k0.shape)}  (batch, KV heads, tokens, numbers)")
print(f"\nmeasured:   {BOLD}{measured:,} bytes{OFF} for {n_all} tokens")
print(f"worked out: 2 × {cfg.num_key_value_heads} × {head} numbers × {cfg.num_hidden_layers} layers × {k0.element_size()} bytes = {per_token:,} bytes a token, × {n_all} = {per_token * n_all:,}")
print(f"\nper token: {BOLD}{per_token / 1024:.1f} KiB{OFF}. A 100,000-token conversation at this rate: {BOLD}{per_token * 100_000 / 2**30:.1f} GiB{OFF}")
for name, L, kvh, hd in [("Llama 3.1 8B", 32, 8, 128), ("Llama 3.1 70B", 80, 8, 128), ("Llama 3.1 405B", 126, 8, 128)]:
    print(f"  the same conversation on {name:15s} {2 * L * kvh * hd * 2 * 100_000 / 2**30:5.1f} GiB")

# ------------------------------------------------------------------ 3. reuse
step("3. Answer twice: from scratch, and with the system message's cache")
_, sys_cache, _ = run(prefix)
cached, _, ms_cached = run(full[:, n_sys:], copy_of(sys_cache))
print(f"from scratch     computed {n_all:3d} tokens   next token: {top5(scratch)}")
print(f"with the cache   computed {n_all - n_sys:3d} tokens   next token: {top5(cached)}")
print(f"\nlargest difference in any score: {(scratch - cached).abs().max().item():.2f}, on scores from {scratch.min().item():.0f} to {scratch.max().item():.0f}: rounding.")

long_sys = SYSTEM + " " + " ".join([SYSTEM] * 20)
lf, lp = ids(chat(long_sys, QUESTION)), ids(chat(long_sys))
run(lf[:, :64])  # warm up
_, _, t_full = run(lf)
_, lc, _ = run(lp)
_, _, t_cached = run(lf[:, lp.shape[1]:], copy_of(lc))
print(f"\nThe same with a {lf.shape[1]:,}-token prompt, timed on this CPU just now:")
print(f"from scratch     {t_full:7.0f} ms")
print(f"with the cache   {t_cached:7.0f} ms   ({t_full / t_cached:.0f}× faster)")

# ------------------------------------------------------------------ 4. edits
step("4. Now change the prompt. How much of the cache survives?")
HELP = f"""  t                 put a timestamp at the start of the system message
  w OLD NEW         replace a word in the system message
  a TEXT            add TEXT to the end of the system message
  q TEXT            ask a different question
  s TEXT            type a whole new system message
  r                 back to the original
  (empty line)      finish"""
print(HELP)
base = full[0].tolist()
system, question = SYSTEM, QUESTION


def show(system, question):
    new = ids(chat(system, question))
    new_ids = new[0].tolist()
    same = next((i for i, (x, y) in enumerate(zip(base, new_ids)) if x != y), min(len(base), len(new_ids)))
    _, new_cache, _ = run(new)
    n = min(len(base), len(new_ids))
    diff = torch.zeros(n)
    for (k1, v1), (k2, v2) in zip(layers, layers_of(new_cache)):
        diff = torch.maximum(diff, (k1[:, :, :n] - k2[:, :, :n]).float().abs().amax(dim=(0, 1, 3)))
        diff = torch.maximum(diff, (v1[:, :, :n] - v2[:, :, :n]).float().abs().amax(dim=(0, 1, 3)))
    changed = (diff > 1e-4).nonzero()
    kv_same = changed[0].item() if len(changed) else n
    print()
    strip(new_ids, same)
    print(f"\n{TEAL} read from the cache {OFF} {same} of {len(new_ids)} tokens   {ORANGE} computed again {OFF} {len(new_ids) - same}")
    tail = "" if kv_same == n else f"; from token {kv_same} on they differ"
    print(f"checked against the real keys and values: the first {BOLD}{kv_same}{OFF} tokens have the same K and V in all {len(layers)} layers{tail}.")


if PAUSE:
    while True:
        try:
            line = input(f"\n{BOLD}edit>{OFF} ").strip()
        except EOFError:
            break
        if not line:
            break
        cmd, _, rest = line.partition(" ")
        if cmd == "t":
            system = time.strftime("%H:%M") + "\n" + system
        elif cmd == "w" and len(rest.split()) >= 2:
            old, new_word = rest.split()[0], " ".join(rest.split()[1:])
            if old not in system:
                print(f"  “{old}” is not in the system message")
                continue
            system = system.replace(old, new_word, 1)
        elif cmd == "a" and rest:
            system = system + " " + rest
        elif cmd == "q" and rest:
            question = rest
        elif cmd == "s" and rest:
            system = rest
        elif cmd == "r":
            system, question = SYSTEM, QUESTION
        else:
            print(HELP)
            continue
        show(system, question)
else:
    for label, s, q in [
        ("a different question", SYSTEM, "What does mean return for an empty list?"),
        ("one word changed in the system message", SYSTEM.replace("small", "tiny", 1), QUESTION),
        ("a timestamp at the start", "12:04\n" + SYSTEM, QUESTION),
    ]:
        print(f"\n{BOLD}{label}{OFF}")
        show(s, q)
