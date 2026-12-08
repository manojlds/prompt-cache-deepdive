#!/usr/bin/env python3
"""Does each request extend the one before it?

    python3 proxy/prefix_diff.py captures/<run>

A prefix cache can only help a request whose prompt starts with the bytes of an
earlier prompt. This script renders each captured request into the order the
provider reads it (Anthropic: tools, system, messages; OpenAI Responses:
instructions, tools, input; Chat Completions: tools, messages), strips the cache
markers (they move every turn and are not part of the prompt), and reports, for
each request, how much of the previous request it starts with and where they
first differ.
"""
import json
import sys
from pathlib import Path

MARKER_KEYS = {"cache_control", "prompt_cache_breakpoint", "cachePoint"}


def strip(node):
    if isinstance(node, dict):
        return {k: strip(v) for k, v in node.items() if k not in MARKER_KEYS}
    if isinstance(node, list):
        return [strip(v) for v in node]
    return node


def segments(req):
    """The prompt as a list of (label, canonical JSON) in reading order."""
    req = strip(req)
    out = []
    if "messages" in req and ("system" in req or "anthropic_version" in req or "max_tokens" in req and "input" not in req):
        out += [(f"tools[{i}] {t.get('name', '')}", t) for i, t in enumerate(req.get("tools", []))]
        system = req.get("system", [])
        if isinstance(system, str):
            system = [{"type": "text", "text": system}]
        out += [(f"system[{i}]", b) for i, b in enumerate(system)]
        for mi, m in enumerate(req["messages"]):
            # A bare string and a one-element text-block list render to the same tokens.
            content = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
            out += [(f"messages[{mi}].{m['role']}[{bi}]", b) for bi, b in enumerate(content)]
    elif "input" in req:
        if req.get("instructions"):
            out.append(("instructions", req["instructions"]))
        out += [(f"tools[{i}] {t.get('name', '')}", t) for i, t in enumerate(req.get("tools", []))]
        items = req["input"] if isinstance(req["input"], list) else [req["input"]]
        for i, it in enumerate(items):
            if isinstance(it, dict) and isinstance(it.get("content"), str):
                kind = "output_text" if it.get("role") == "assistant" else "input_text"
                it = {**it, "content": [{"type": kind, "text": it["content"]}]}
            out.append((f"input[{i}] {it.get('type') or it.get('role')}", it))
    else:
        out += [(f"tools[{i}]", t) for i, t in enumerate(req.get("tools", []))]
        out += [(f"messages[{i}].{m.get('role')}", m) for i, m in enumerate(req.get("messages", []))]
    return [(label, json.dumps(v, sort_keys=False, ensure_ascii=False)) for label, v in out]


def main(folder):
    files = sorted(Path(folder).glob("*-request.json"))
    prev = None
    for f in files:
        seg = segments(json.loads(f.read_text()))
        size = sum(len(s) for _, s in seg)
        if prev is None:
            print(f"{f.name}: {len(seg)} blocks, {size:,} chars (first request)")
        else:
            same = 0
            for (la, a), (lb, b) in zip(prev, seg):
                if a != b:
                    break
                same += 1
            prev_size = sum(len(s) for _, s in prev)
            kept = sum(len(s) for _, s in seg[:same])
            if same == len(prev):
                print(f"{f.name}: extends the previous request ({kept:,} of {size:,} chars reused, +{len(seg) - same} blocks)")
            else:
                label = seg[same][0] if same < len(seg) else "(end)"
                print(f"{f.name}: DIVERGES at block {same} {label}; {kept:,} of previous {prev_size:,} chars can be reused")
                old, new = prev[same][1], seg[same][1] if same < len(seg) else ""
                i = next((k for k in range(min(len(old), len(new))) if old[k] != new[k]), min(len(old), len(new)))
                print(f"    was: …{old[max(0, i - 40):i + 80]!r}")
                print(f"    now: …{new[max(0, i - 40):i + 80]!r}")
        prev = seg


if __name__ == "__main__":
    main(sys.argv[1])
