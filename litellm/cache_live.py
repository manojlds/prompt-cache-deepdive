"""A live, step-by-step look at prompt caching through a LiteLLM endpoint, for showing to an audience.

    cp .env.example .env                                 # then set LITELLM_BASE_URL and LITELLM_API_KEY in it
    uv run cache_live.py                                 # picks a Claude Sonnet, a GPT and a DeepSeek from the endpoint
    uv run cache_live.py claude-sonnet-5-5 gpt-5.6 deepseek-chat   # or name the models, as the endpoint calls them
    uv run cache_live.py --no-pause                      # runs the four steps straight through, then stops

The same request goes to every model at once, in OpenAI Chat Completions format, and each row shows
what the provider reported: input tokens, how many were read from its cache, how many it stored.

1. The request: three tools, a system prompt of about 6,000 tokens, one question.
2. Send it, then send it again. Who reads from a cache with no hints?
3. Add Anthropic-style cache marks and send twice more.
4. Change things yourself: put a clock in the system prompt, change a word, ask a follow-up.

The two settings come from the environment or from a .env file beside this script; the environment
wins. It needs only the standard library. Every run starts its system prompt with a new session id, so
nothing from an earlier run is in any cache. Replies are capped at 300 tokens.
"""

import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# A .env file beside this script is read first. A variable already set in the environment wins.
_ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV):
        _name, _eq, _value = _line.strip().removeprefix("export ").partition("=")
        if _eq and not _name.startswith("#"):
            os.environ.setdefault(_name.strip(), _value.strip().strip("'\""))

BASE = os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:4000").rstrip("/").removesuffix("/v1")
KEY = os.environ.get("LITELLM_API_KEY", "")
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
PAUSE = "--no-pause" not in sys.argv
TEAL, ORANGE, DIM, BOLD, RED, OFF = "\033[48;5;30;97m", "\033[48;5;208;30m", "\033[2m", "\033[1m", "\033[31m", "\033[0m"
BAR = 36

# ---------------------------------------------------------------- the request

TOOLS = [
    {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": list(props)}}}
    for name, desc, props in [
        ("read_file", "Read a file from the repository and return its text.", {"path": {"type": "string"}}),
        ("run", "Run a shell command in the repository and return its output.", {"cmd": {"type": "string"}}),
        ("edit", "Replace one piece of text in a file with another.",
         {"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}),
    ]
]

INTRO = (
    "You are a careful coding agent. You can read files, run shell commands and edit code. "
    "Prefer small diffs. Explain what you changed and why. Answer in one short sentence and do not call a tool.\n\n"
    "Project conventions:\n"
)
_AREAS = ["the parser", "the HTTP client", "the billing module", "the test suite", "the CLI", "the scheduler",
          "the database layer", "the cache", "the logger", "the config loader", "the importer", "the exporter"]
_RULES = ["never swallow an exception without logging it", "keep each function under forty lines",
          "write the test before the fix", "do not add a dependency without asking",
          "name a variable after what it holds", "return early and avoid nested conditions",
          "keep public names stable across a release", "document every flag in the help text",
          "validate input at the boundary and nowhere else", "prefer a plain data class to a dictionary",
          "close what you open, in the same function", "time out every network call",
          "make a retry safe to repeat", "log the request id on every line",
          "keep migrations reversible", "measure before you optimise", "delete dead code when you find it"]
CONVENTIONS = "".join(
    f"{i + 1}. In {_AREAS[i % len(_AREAS)]}, {_RULES[i % len(_RULES)]}.\n" for i in range(len(_AREAS) * len(_RULES) * 2)
)
QUESTION = "Why would a median function fail on an empty list?"


class State:
    def __init__(self):
        self.session = secrets.token_hex(6)
        self.system = INTRO + CONVENTIONS
        self.clock = False      # a line with the time, written again on every send
        self.marks = False      # Anthropic-style cache_control on the system prompt and the last message
        self.turns = {}         # model -> messages after the first question
        self.last = {}          # model -> last result

    def messages(self, model):
        head = f"Session {self.session}.\n"
        if self.clock:
            head = f"The time is {time.strftime('%H:%M:%S')}.\n" + head
        msgs = [{"role": "system", "content": head + self.system}, {"role": "user", "content": QUESTION}]
        msgs += self.turns.get(model, [])
        if self.marks:
            mark = lambda m: {**m, "content": [{"type": "text", "text": m["content"], "cache_control": {"type": "ephemeral"}}]}
            msgs = [mark(msgs[0])] + msgs[1:-1] + [mark(msgs[-1])]
        return msgs


# ---------------------------------------------------------------- sending

def call(path, body=None):
    req = urllib.request.Request(
        f"{BASE}/v1{path}", data=json.dumps(body).encode() if body else None,
        headers={"content-type": "application/json", "authorization": f"Bearer {KEY}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def send(state, model):
    t = time.perf_counter()
    try:
        j = call("/chat/completions", {"model": model, "messages": state.messages(model), "tools": TOOLS, "max_tokens": 300})
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
    u = j.get("usage") or {}
    d = u.get("prompt_tokens_details") or {}
    first = lambda *vals: next((v for v in vals if v), 0)
    return {
        "input": u.get("prompt_tokens") or 0,
        "read": first(d.get("cached_tokens"), u.get("cache_read_input_tokens"), u.get("prompt_cache_hit_tokens")),
        "stored": first(u.get("cache_creation_input_tokens"), d.get("cache_creation_tokens"), d.get("cache_write_tokens")),
        "text": ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "",
        "usage": u,
        "secs": time.perf_counter() - t,
    }


def send_all(state, models, title):
    print(f"{BOLD}{title}{OFF}")
    with ThreadPoolExecutor(len(models)) as pool:
        results = list(pool.map(lambda m: send(state, m), models))
    width = max(len(m) for m in models)
    for model, r in zip(models, results):
        state.last[model] = r
        if "error" in r:
            print(f"  {model:<{width}}  {RED}{r['error']}{OFF}")
            continue
        n = round(BAR * r["read"] / r["input"]) if r["input"] else 0
        bar = f"{TEAL}{' ' * n}{OFF}{ORANGE}{' ' * (BAR - n)}{OFF}"
        stored = f" · {r['stored']:,} stored" if r["stored"] else ""
        print(f"  {model:<{width}}  {bar}  {r['read']:>6,} of {r['input']:>6,} read from cache{stored}  {DIM}{r['secs']:.1f}s{OFF}")
    print()


def step(title):
    if PAUSE:
        input(f"{DIM}press Enter{OFF}")
    print(f"\n{BOLD}== {title}{OFF}\n")


def wait():
    """Between two sends of the same request: a cache entry takes a moment to become readable."""
    if PAUSE:
        input(f"{DIM}press Enter to send it again{OFF}")
        print()
    else:
        time.sleep(4)


def pick_models():
    if ARGS:
        return ARGS
    names = [m["id"] for m in call("/models").get("data", [])]
    picked = []
    for want in ("sonnet", "gpt", "deepseek"):
        match = next((n for n in sorted(names) if want in n.lower()), None)
        if match:
            picked.append(match)
    if not picked:
        sys.exit(f"No model with sonnet, gpt or deepseek in its name at {BASE}. Name the models: uv run cache_live.py MODEL MODEL")
    return picked


HELP = f"""{DIM}  Enter        send the same request again
  t            put a clock at the start of the system prompt (again to take it out)
  w OLD NEW    change a word in the system prompt: w careful sloppy (at the start), w retry attempt (in the middle)
  a TEXT       ask a follow-up: each model's reply and your text are added at the end
  m            cache marks on or off
  s            show each model's last reply
  u            show the usage each provider reported, as LiteLLM returned it
  r            start again with a new session id
  q            quit{OFF}"""


def main():
    try:
        models = pick_models()
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Could not list models at {BASE}: {e}\nSet LITELLM_BASE_URL and LITELLM_API_KEY, in the environment or in a .env file beside this script.")
    state = State()

    print(f"\n{BOLD}== 1. The request{OFF}\n")
    approx = lambda s: f"about {len(s) // 4:,} tokens"
    print(f"  endpoint   {BASE}")
    print(f"  models     {', '.join(models)}\n")
    print(f"  {ORANGE} tools {OFF} {ORANGE}{' system prompt ':^44}{OFF} {ORANGE} your prompt {OFF}\n")
    print(f"  tools          {len(TOOLS)}: {', '.join(t['function']['name'] for t in TOOLS)}")
    print(f"  system prompt  {approx(INTRO + CONVENTIONS)}: an agent's instructions and {CONVENTIONS.count(chr(10))} project conventions")
    print(f"  your prompt    “{QUESTION}”")
    print(f"\n  {TEAL} read from the provider's cache {OFF}  {ORANGE} computed again {OFF}\n")

    step("2. Send it, then send it again: no cache hints at all")
    send_all(state, models, "First time")
    wait()
    send_all(state, models, "The same request again")

    step("3. Add cache marks: “cache up to here” on the system prompt and on the last message")
    state.marks = True
    send_all(state, models, "First time with marks")
    wait()
    send_all(state, models, "The same request again")

    if not PAUSE:
        return
    step("4. Change the request yourself")
    print(HELP + "\n")
    while True:
        try:
            line = input("edit> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        cmd, _, rest = line.partition(" ")
        if cmd == "q":
            break
        if cmd == "":
            title = "The same request again"
        elif cmd == "t":
            state.clock = not state.clock
            title = "A clock at the start of the system prompt, new on every send" if state.clock else "Clock taken out"
        elif cmd == "w" and len(rest.split()) == 2:
            old, new = rest.split()
            places = [i for i in range(len(state.system)) if state.system.startswith(old, i)]
            if not places:
                print(f"{DIM}  “{old}” is not in the system prompt{OFF}\n")
                continue
            at = min(places, key=lambda i: abs(i - len(state.system) // 2))  # the one nearest the middle
            state.system = state.system[:at] + new + state.system[at + len(old):]
            title = f"“{old}” → “{new}”, {100 * at // len(state.system)}% of the way into the system prompt"
        elif cmd == "a" and rest:
            for m in models:
                reply = state.last.get(m, {}).get("text") or "(no text)"
                state.turns.setdefault(m, []).extend([{"role": "assistant", "content": reply}, {"role": "user", "content": rest}])
            title = "A follow-up, added at the end"
        elif cmd == "m":
            state.marks = not state.marks
            title = "Cache marks on" if state.marks else "Cache marks off"
        elif cmd == "s":
            for m in models:
                print(f"  {BOLD}{m}{OFF}  {state.last.get(m, {}).get('text') or state.last.get(m, {}).get('error') or '(no text)'}")
            print()
            continue
        elif cmd == "u":
            for m in models:
                print(f"  {BOLD}{m}{OFF}  {json.dumps(state.last.get(m, {}).get('usage'))}")
            print()
            continue
        elif cmd == "r":
            marks = state.marks
            state = State()
            state.marks = marks
            title = "A new session id: nothing is cached yet"
        else:
            print(HELP + "\n")
            continue
        send_all(state, models, title)


if __name__ == "__main__":
    main()
