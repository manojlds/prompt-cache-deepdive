#!/usr/bin/env python3
"""Print where cache_control markers sit in a captured Anthropic Messages request,
plus the top-level fields that affect caching."""
import json, sys

def short(s, n=70):
    s = s.replace("\n", "\\n")
    return s if len(s) <= n else s[:n] + "…"

for p in sys.argv[1:]:
    r = json.load(open(p))
    print(f"== {p}  model={r.get('model')}")
    for k in ("cache_control", "thinking", "output_config", "context_management", "diagnostics", "speed", "metadata"):
        if k in r: print(f"  top-level {k}: {json.dumps(r[k])[:200]}")
    tools = r.get("tools", [])
    print(f"  tools: {len(tools)}  names={[t.get('name') for t in tools][:12]}{'…' if len(tools)>12 else ''}")
    for i, t in enumerate(tools):
        if "cache_control" in t: print(f"  MARK tools[{i}] {t.get('name')} {t['cache_control']}")
        if t.get("defer_loading"): pass
    deferred = sum(1 for t in tools if t.get("defer_loading"))
    if deferred: print(f"  deferred tools: {deferred}")
    sysb = r.get("system", [])
    if isinstance(sysb, str): sysb = [{"type": "text", "text": sysb}]
    for i, b in enumerate(sysb):
        mark = f"MARK {b['cache_control']}" if "cache_control" in b else ""
        print(f"  system[{i}] {len(b.get('text',''))} chars {mark}  {short(b.get('text',''))}")
    for mi, m in enumerate(r.get("messages", [])):
        content = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        for bi, b in enumerate(content):
            mark = f"MARK {b['cache_control']}" if "cache_control" in b else ""
            text = b.get("text") or json.dumps(b.get("input") or b.get("content") or "")
            print(f"  msg[{mi}].{m['role']}[{bi}] {b['type']} {mark}  {short(text, 60)}")
