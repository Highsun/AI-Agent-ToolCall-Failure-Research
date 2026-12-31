"""Single MLX process per model. No network, no executable model repository code."""

import json
import os
import sys
import time
from pathlib import Path

os.environ.update(
    HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false"
)
import mlx.core as mx
from mlx_lm import load, stream_generate
from mlx_lm.models.cache import make_prompt_cache, trim_prompt_cache
from mlx_lm.sample_utils import make_sampler

model_path = (
    Path(__file__).resolve().parents[2]
    / "runtime/models"
    / ("Qwen3-" + sys.argv[1] + "B-4bit")
)
model, tok = load(str(model_path), tokenizer_config={"trust_remote_code": False})
cache = make_prompt_cache(model)
prefix = []


def respond(req):
    global prefix, cache
    # Only reuse a token-identical prefix. No reuse of generated answers across arms.
    text = tok.apply_chat_template(
        req["messages"],
        tools=req["tools"],
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    tokens = tok.encode(text, add_special_tokens=False)
    if len(tokens) > 8192:
        raise ValueError("context limit")
    n = 0
    for a, b in zip(prefix, tokens[:-1]):
        if a != b:
            break
        n += 1
    discard = cache[0].offset - n
    if discard and trim_prompt_cache(cache, discard) != discard:
        cache = make_prompt_cache(model)
        n = 0
    out = []
    start = time.perf_counter()
    for r in stream_generate(
        model,
        tok,
        tokens[n:],
        sampler=make_sampler(temp=0),
        prompt_cache=cache,
        max_tokens=req["max_tokens"],
    ):
        out.append(r.text)
    prefix = tokens[: cache[0].offset]
    return {
        "raw": "".join(out),
        "prompt": len(tokens),
        "cached": n,
        "completion": r.generation_tokens,
        "finish": r.finish_reason,
        "tps": round(r.generation_tps, 2),
        "peakGB": round(r.peak_memory, 3),
        "computeMs": round((time.perf_counter() - start) * 1000),
    }


print(
    json.dumps({"ready": True, "device": mx.device_info()["device_name"]}), flush=True
)
for line in sys.stdin:
    print(json.dumps(respond(json.loads(line)), ensure_ascii=False), flush=True)
