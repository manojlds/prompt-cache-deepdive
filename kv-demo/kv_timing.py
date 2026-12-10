"""Does reusing the KV cache make the model faster? The timing table in Part 1.

Times SmolLM2-135M-Instruct on a GPU, from scratch and with the system message's
keys and values reused, at three prompt lengths (median of 50 runs each).
It needs a GPU build of PyTorch. The post's numbers are from a Radeon RX 9070 XT
with PyTorch 2.15 (ROCm 10.0), run in a container from this folder:

    docker run --rm --device=/dev/kfd --device=/dev/dri --group-add $(getent group render | cut -d: -f3) \
      --security-opt seccomp=unconfined -v $PWD:/w -v ~/.cache/huggingface:/root/.cache/huggingface \
      python:3.12-slim bash -c "pip install -q torch --index-url https://download.pytorch.org/whl/rocm10.0 \
      && pip install -q transformers && python /w/kv_timing.py"
"""
import time, statistics, torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from transformers.cache_utils import DynamicCache
dev="cuda"
print("device:", torch.cuda.get_device_name(0), "torch", torch.__version__)
M="HuggingFaceTB/SmolLM2-135M-Instruct"
tok=AutoTokenizer.from_pretrained(M); model=AutoModelForCausalLM.from_pretrained(M,dtype=torch.bfloat16).to(dev).eval()
SYS=("You are a careful coding agent. You can read files, run shell commands and edit code. Prefer small diffs. Explain what you changed and why. "
     "Tools: read_file(path) returns a file. run(cmd) runs a shell command. edit(path, old, new) replaces text in a file.")
Q="Why does median fail on an empty list?"
def chat(s,u=None):
    m=[{"role":"system","content":s}]+([{"role":"user","content":u}] if u else [])
    return tok.apply_chat_template(m,tokenize=False,add_generation_prompt=u is not None)
ids=lambda t: tok(t,return_tensors="pt").input_ids.to(dev)
def clone(c):
    d=DynamicCache()
    for i,l in enumerate(c.layers): d.update(l.keys.clone(),l.values.clone(),i)
    return d
@torch.no_grad()
def bench(sys_text,n=50):
    full,prefix=ids(chat(sys_text,Q)),ids(chat(sys_text))
    assert torch.equal(full[:,:prefix.shape[1]],prefix)
    suffix=full[:,prefix.shape[1]:]
    pc=model(input_ids=prefix,use_cache=True).past_key_values
    caches=[clone(pc) for _ in range(n+5)]; it=iter(caches)
    fs={"full":lambda: model(input_ids=full,use_cache=True),
        "cached":lambda: model(input_ids=suffix,past_key_values=next(it),use_cache=True)}
    res={}
    for name,f in fs.items():
        for _ in range(5): f()
        torch.cuda.synchronize(); ts=[]
        for _ in range(n):
            s=time.perf_counter(); f(); torch.cuda.synchronize(); ts.append(time.perf_counter()-s)
        res[name]=statistics.median(ts)*1000
    print(f"{prefix.shape[1]:>6} cached + {suffix.shape[1]} new = {full.shape[1]:>6}: from scratch {res['full']:7.2f} ms, with cache {res['cached']:6.2f} ms, {res['full']/res['cached']:5.1f}x")
bench(SYS)
for k in [60, 120]:
    bench(SYS+" "+" ".join([SYS]*k))
