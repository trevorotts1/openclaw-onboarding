#!/usr/bin/env python3
"""
test_wfc_llm_score_batch.py — D-06 proof (FABLE-PERSONA-DESIGN-ANSWERS-20261205).

Proves score_layers_batch() in shared-utils/llm_score.py:
  1. a COLD selection of 12 finalists makes 12 requests, not 48
     (four layers x twelve personas today);
  2. a SECOND identical selection makes 0 requests (every layer is served
     from the same 30-day cache keys the per-layer path uses);
  3. a BROKEN batch reply falls back to 4 separate calls for that persona AND
     still returns usable scores — a batch is an optimisation, never a new
     failure mode.

Everything runs against a FAKE transport (llm_score._post_chat is replaced in
memory) inside a throwaway HOME, so no key is used, no socket opens, and no
real cache on this machine is read or written.

Usage: python3 test_wfc_llm_score_batch.py
Exit 0 = all three proofs pass.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
LLM_SCORE = HERE / "llm_score.py"

HOME = Path(tempfile.mkdtemp(prefix="wfc-d06-"))
os.environ["HOME"] = str(HOME)
os.environ["OLLAMA_CLOUD_API_KEY"] = "fake-key-not-used"
os.environ["LLM_SCORE_CHAIN"] = "ollama-cloud:fake-model"
for _k in [k for k in os.environ if k.endswith(("_API_KEY", "_TOKEN"))
           and k != "OLLAMA_CLOUD_API_KEY"]:
    os.environ.pop(_k, None)

spec = importlib.util.spec_from_file_location("llm_score_d06", str(LLM_SCORE))
ls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ls)

PASS = FAIL = 0


def ok(msg):
    global PASS
    PASS += 1
    print(f"  [PASS] {msg}")


def bad(msg):
    global FAIL
    FAIL += 1
    print(f"  [FAIL] {msg}")


# ── Fake transport ──────────────────────────────────────────────────────────
CALLS = {"n": 0, "mode": "good"}


def _batch_reply(persona_scores):
    return json.dumps({layer: {"score": s, "reasoning": f"fake {layer}"}
                       for layer, s in persona_scores.items()})


GOOD_BATCH = {"mission": 0.8, "owner_values": 0.7,
              "company_kpis": 0.6, "dept_kpis": 0.9}


def fake_post_chat(url, headers, body, timeout=None):
    CALLS["n"] += 1
    prompt = body["messages"][0]["content"]
    if CALLS["mode"] == "broken" and '"mission"' in prompt and "FOUR dimensions" in prompt:
        # A batch-shaped request answered with unreadable prose.
        return {"choices": [{"message": {"content": "I think this persona is quite good overall."}}]}
    if "FOUR dimensions" in prompt:
        return {"choices": [{"message": {
            "content": _batch_reply(GOOD_BATCH)}}]}
    # Single-layer request: honour the layer implied by the prompt's question.
    score = 0.5
    for layer, question in ls.LAYER_PROMPTS.items():
        if question in prompt:
            score = GOOD_BATCH[layer]
    return {"choices": [{"message": {
        "content": json.dumps({"score": score, "reasoning": "fake single"})}}]}


ls._post_chat = fake_post_chat

PERSONAS = [f"finalist-{i:02d}" for i in range(12)]
CONTEXTS = {"mission": "Company mission: test",
            "owner_values": "Owner values: test",
            "company_kpis": "Company KPIs: test",
            "dept_kpis": "Department KPIs: test"}


def run_selection(counts):
    """Score `counts` finalists through the batch API; return per-persona dicts."""
    out = []
    for pid in PERSONAS[:counts]:
        out.append(ls.score_layers_batch(pid, f"summary of {pid}", CONTEXTS))
    return out


print("=== test_wfc_llm_score_batch.py (fake transport, throwaway HOME) ===\n")

# ── 1. COLD: 12 finalists -> 12 requests, not 48 ────────────────────────────
print("--- 1. cold selection of 12 finalists ---")
CALLS["n"] = 0
ls.reset_stats()
res = run_selection(12)
cold_requests = CALLS["n"]
if cold_requests == 12:
    ok(f"12 finalists made {cold_requests} requests (old path would make 48)")
else:
    bad(f"12 finalists made {cold_requests} requests (expected 12; 48 = four per persona)")
if all(set(r) == set(ls.BATCH_LAYERS) for r in res):
    ok("every persona returned all four layer scores")
else:
    bad("a persona came back with missing layers")
if abs(res[0]["mission"]["score"] - GOOD_BATCH["mission"]) < 1e-9:
    ok(f"score values survive the batch (mission={res[0]['mission']['score']})")
else:
    bad(f"batch returned the wrong score: {res[0]['mission']}")

# ── 2. WARM: a second identical selection -> 0 requests ─────────────────────
print("\n--- 2. second identical selection (same process, warm cache) ---")
CALLS["n"] = 0
ls.reset_stats()
res2 = run_selection(12)
warm_requests = CALLS["n"]
if warm_requests == 0:
    ok("second identical selection made 0 requests")
else:
    bad(f"second identical selection made {warm_requests} requests (expected 0)")
if all(r["mission"]["cached"] for r in res2):
    ok("second selection served every layer from cache (cached=True)")
else:
    bad("a layer was not marked cached on the second selection")
cached_hits = ls.STATS.get("cache_hits", 0)
if cached_hits == 48:
    ok(f"cache_hits counted {cached_hits} layer reads (12 personas x 4 layers)")
else:
    bad(f"cache_hits={cached_hits} (expected 48)")

# ── 3. BROKEN batch reply -> 4 requests for that persona, scores still good ──
print("\n--- 3. broken batch reply for one persona ---")
CALLS["n"] = 0
CALLS["mode"] = "broken"
fresh = "finalist-broken-reply"
res3 = ls.score_layers_batch(fresh, f"summary of {fresh}", CONTEXTS)
CALLS["mode"] = "good"
broken_requests = CALLS["n"]
if broken_requests == 5:
    # 1 batch attempt (unreadable) + 4 separate layer calls
    ok(f"broken batch made {broken_requests} requests (1 batch + 4 fallback)")
else:
    bad(f"broken batch made {broken_requests} requests (expected 5: 1 batch + 4 fallback)")
if all(set(r) == {"score", "reasoning", "model", "cached", "fallback"} for r in res3.values()):
    ok("broken batch still returned a full result for every layer")
else:
    bad("broken batch returned an incomplete result")
if all(abs(res3[l]["score"] - GOOD_BATCH[l]) < 1e-9 for l in ls.BATCH_LAYERS):
    ok("fallback scores match the per-layer path exactly")
else:
    bad(f"fallback scores wrong: {[(l, res3[l]['score']) for l in ls.BATCH_LAYERS]}")

# ── 4. Switch OFF reproduces today's behaviour (four calls per persona) ─────
print("\n--- 4. PERSONA_SCORE_BATCH off -> four calls per persona ---")
fresh2 = "finalist-old-path"
CALLS["n"] = 0
for layer in ls.BATCH_LAYERS:
    ls.score_layer(fresh2, layer, f"summary of {fresh2}", CONTEXTS[layer])
off_requests = CALLS["n"]
if off_requests == 4:
    ok("per-layer path makes exactly 4 requests for one persona")
else:
    bad(f"per-layer path made {off_requests} requests (expected 4)")

# ── 5. Switch default is ON in the selector, overridable to 0 ───────────────
print("\n--- 5. selector default is ON (PERSONA_SCORE_BATCH default 1) ---")
import re as _re
SELECTOR = REPO / "23-ai-workforce-blueprint" / "scripts" / "persona-selector-v2.py"
_m = _re.search(r'PERSONA_SCORE_BATCH\s*=\s*os\.environ\.get\("PERSONA_SCORE_BATCH",\s*"(\d)"\)\.strip\(\)\s*==\s*"1"',
                SELECTOR.read_text(encoding="utf-8"))
if _m and _m.group(1) == "1":
    ok("selector reads PERSONA_SCORE_BATCH with default 1 (on); =0 turns it off")
else:
    bad("selector PERSONA_SCORE_BATCH default is not 1")

print()
print(f"RESULT: {'PASS' if FAIL == 0 else 'FAIL'} ({PASS} passed, {FAIL} failed)")
shutil.rmtree(HOME, ignore_errors=True)
sys.exit(0 if FAIL == 0 else 1)
