#!/usr/bin/env python3
"""skill74_bridge.py - Skill 58 reads the cover model and its price from Skill 74 (the one KIE source).

Skill 74 (74-kie-live-adapter) owns the KIE model list and the price authority. This bridge loads its
kie_live_adapter.py in-process (the way Skill 83 does) and asks read-only questions; never a paid call:
  cover_model(current)  newest GPT Image text-to-image model from `latest-family` (Skill 66's rule)
  image_usd(model)      one cover picture's USD: a per-picture priced model from `cmd_price`, else the
                        2K tier of `cmd_default_price` (KIE's published per-picture reference table at
                        medium quality, the KIE default when the request names none)
Absent, broken or offline adapter -> None: the caller keeps its own N43 pin and fallback constants.
STDLIB ONLY. Never raises. Never prints a key (the adapter resolves it itself).
Env: KIE_LIVE_ADAPTER_PATH overrides the adapter path; set it to the empty string to disable the bridge.
The cost ledger asks `image_usd` in hermetic mode (empty key, throwaway cache): it reads only the shipped
registry and price evidence, so the ledger's no-network rule holds even when a real KIE key is ambient.

CLI:  python3 skill74_bridge.py cover-model [--current ID]
      python3 skill74_bridge.py cover-price [--model ID] [--quality Q] [--size 2K]
"""
import argparse
import importlib.util
import os
import re
import sys
import threading

PINNED_COVER_MODEL = "gpt-image-2-6/sunburst-text-to-image"  # AGENTS.md N43 pin: the fallback only
USD_PER_CREDIT = 0.005      # kie.ai/pricing: 1 credit ~= $0.005 (Skill 47 and Skill 75 use the same)
COVER_QUALITY = "medium"    # KIE's default GPT Image quality when the request names none
COVER_SIZE = "2K"           # generate_cover.sh KIE_COVER_RESOLUTION default (one 2K square cover)
COVER_MODEL_TIMEOUT = 60    # seconds for the whole `cover-model` lookup (Skill 74's own timeouts are per request)
PICTURE_UNITS = ("per-image", "per-job")  # Skill 74's picture-price units


def find_adapter():
    env = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    if env is not None:
        return env if env and os.path.isfile(env) else None
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [os.path.abspath(os.path.join(here, "..", "..")),
             os.path.join(os.path.expanduser("~"), ".openclaw", "skills"),
             "/data/.openclaw/skills"]
    for root in roots:
        for name in ("74-kie-live-adapter", "kie-live-adapter"):
            path = os.path.join(root, name, "scripts", "kie_live_adapter.py")
            if os.path.isfile(path):
                return path
    return None


def load_adapter(path=None, offline=False):
    """(module, Adapter instance) for Skill 74, or (None, None) when it cannot be loaded.

    offline=True (the cost ledger's path) builds the Adapter with an explicit env that carries an empty
    key and a throwaway cache, so it reads only the shipped registry and price evidence: no key lookup,
    no network, no receipt or cache write outside that temp dir."""
    path = path or find_adapter()
    if not path:
        return None, None
    try:
        spec = importlib.util.spec_from_file_location("skill58_kie_live_adapter", path)
        if spec is None or spec.loader is None:
            return None, None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if offline:
            import atexit
            import shutil
            import tempfile
            tmp = tempfile.mkdtemp(prefix="skill58-skill74-")
            atexit.register(shutil.rmtree, tmp, True)
            env = {"HOME": tmp, "KIE_API_KEY": "", "KIE_LIVE_CACHE_DIR": tmp,
                   "KIE_LIVE_RECEIPT_DIR": tmp, "KIE_LIVE_ADAPTER_MODE": "off"}
            return module, module.Adapter(env=env)
        return module, module.Adapter()
    except Exception:
        return None, None


def _call(adapter, method, *args, **kwargs):
    fn = getattr(adapter, method, None)
    if not callable(fn):
        return None
    try:
        got = fn(*args, **kwargs)
    except Exception:
        return None
    return got if isinstance(got, dict) else None


def cover_model(current=PINNED_COVER_MODEL, adapter=None):
    """Newest GPT Image text-to-image model per Skill 74 `latest-family`; None when Skill 74 cannot answer."""
    ad = adapter if adapter is not None else load_adapter()[1]
    got = _call(ad, "cmd_latest_family", "gpt-image", current=current)
    if got and got.get("state") == "success" and isinstance(got.get("data"), dict):
        routes = got["data"].get("routes") or {}
        model = routes.get("Text to Image") or got["data"].get("default")
        if isinstance(model, str) and model:
            return model
    return None


def _tier_usd(desc, size):
    """The named size tier's dollars in a credits-and-dollars price line (e.g. "10 credits ($0.05) for 2 K")."""
    if not isinstance(desc, str) or not desc:
        return None
    want = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[kK]\s*$", str(size or ""))
    if not want:
        return None
    tier = re.compile(r"(?<![0-9.])" + re.escape(want.group(1)) + r"\s*[kK]\b")
    for clause in re.split(r"[;,\n]", desc):
        if tier.search(clause):
            m = re.search(r"\$\s*(\d+(?:\.\d+)?)", clause)
            if m:
                return float(m.group(1))
    return None


def _picture_usd(got, size):
    if not isinstance(got, dict) or got.get("state") == "fail":
        return None
    data = got.get("data") if isinstance(got.get("data"), dict) else {}
    if data.get("unit") not in PICTURE_UNITS:
        return None
    usd = _tier_usd(data.get("pricing_desc"), size)
    if usd is not None:
        return round(usd, 6)
    credits = data.get("credits_estimate")
    if isinstance(credits, (int, float)) and not isinstance(credits, bool):
        return round(float(credits) * USD_PER_CREDIT, 6)
    return None


def image_usd(model_id=None, size=COVER_SIZE, quality=COVER_QUALITY, adapter=None, offline=True):
    """One cover picture's USD from Skill 74; None when Skill 74 cannot price it (caller keeps its table).
    offline=True by default: the cost ledger's path is hermetic (registry and price evidence only)."""
    ad = adapter if adapter is not None else load_adapter(offline=offline)[1]
    if ad is None:
        return None
    if model_id:
        usd = _picture_usd(_call(ad, "cmd_price", model_id, 1), size)
        if usd is not None:
            return usd
    got = _call(ad, "cmd_default_price", "gpt-image", quality=quality)
    if got is None:
        return None
    priced_model = got.get("model_id")
    if model_id and priced_model and model_id != priced_model:
        return None  # the default-price answer is for another model: never quote its price for this one
    return _picture_usd(got, size)


def _main(argv=None):
    ap = argparse.ArgumentParser(description="Skill 58 -> Skill 74 read-only cover model and price bridge")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("cover-model", help="print the cover model id (Skill 74 latest-family), else nothing")
    p1.add_argument("--current", default=PINNED_COVER_MODEL)
    p2 = sub.add_parser("cover-price", help="print one cover picture's USD from Skill 74, else exit 1")
    p2.add_argument("--model", default=None)
    p2.add_argument("--quality", default=COVER_QUALITY)
    p2.add_argument("--size", default=COVER_SIZE)
    a = ap.parse_args(argv)
    if a.cmd == "cover-model":
        # Out of time: leave with no answer, which is the caller's fallback. It ends the process, so a call
        # that is stuck inside the adapter cannot hold the cover step.
        limit = threading.Timer(COVER_MODEL_TIMEOUT, os._exit, (0,))
        limit.daemon = True
        limit.start()
        sys.stdout.write((cover_model(a.current) or "") + "\n")
        return 0
    usd = image_usd(a.model, size=a.size, quality=a.quality)
    if usd is None:
        return 1
    sys.stdout.write(("%.6f" % usd).rstrip("0").rstrip(".") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
