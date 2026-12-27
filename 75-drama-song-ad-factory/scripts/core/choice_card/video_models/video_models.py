#!/usr/bin/env python3
"""video_models: the four video models on the intake card, their prices for the
client's chosen length, and the exact KIE request each one sends.

One rates table (video_model_rates.json, with source URL and date). The price
itself is computed in catalog_calculator.card_render.price_envelope: the
question, the final card and dispatch all use that one function, fed by
rated_price_fn below at the resolution each model really renders.

Stdlib only. No network.
"""
import hashlib
import json
import os
import re
from decimal import Decimal

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "video_model_rates.json"), encoding="utf-8") as _f:
    RATES = json.load(_f)
MODELS = RATES["models"]

#: L3 (v2.9.73): the card names models, so its list must resolve against the
#: LIVE KIE catalog the run dispatches into.
REGISTRY_RELS = (
    ("74-kie-live-adapter", "references", "kie-model-registry.json"),
    ("onboarding", "74-kie-live-adapter", "references",
     "kie-model-registry.json"),
    ("skills", "74-kie-live-adapter", "references", "kie-model-registry.json"),
    (".claude", "skills", "74-kie-live-adapter", "references",
     "kie-model-registry.json"),
    ("installer-registration", "helpers", "74-kie-live-adapter", "references",
     "kie-model-registry.json"),
    ("999-setup", "installer-registration", "helpers", "74-kie-live-adapter",
     "references", "kie-model-registry.json"),
)
#: sha256(registry bytes) -> frozenset of its model ids.  Every card render
#: asks for the ids, and re-parsing the ~500 KB registry each time dominated
#: intake runtime.  Keyed on the BYTES, so an edited registry is re-parsed.
REGISTRY_CACHE = {}


class ModelResolutionError(ValueError):
    """A card model list that cannot be resolved from the live catalog.

    Carries the reason code (VIDEO_MODEL_UNRESOLVABLE default) and, for an
    individual row, the model the registry does not carry -- the card is
    refused by name, never printed with an unresolvable model."""

    def __init__(self, reason, message, models=()):
        super().__init__("%s: %s" % (reason, message))
        self.reason = reason
        self.models = list(models)


def resolve_registry(explicit=None):
    """Path to the live registry, or None (fail-closed: no name is invented).
    explicit is a caller-supplied path override (tests, twin installs)."""
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    env = os.environ.get("KIE_MODEL_REGISTRY_JSON")
    if env:
        return env if os.path.isfile(env) else None
    for parent in _registry_roots():
        for rel in REGISTRY_RELS:
            cand = os.path.join(parent, *rel)
            if os.path.isfile(cand):
                return cand
    return None


def _registry_roots():
    """Every walk-up root: this module's dir, its parents, and cwd's parents
    (a script may run from a twin tree)."""
    roots, seen = [], set()
    here = os.path.abspath(_HERE)
    cwd = os.path.abspath(os.getcwd())
    for start in (here, cwd):
        cur = start
        while True:
            if cur not in seen:
                seen.add(cur)
                roots.append(cur)
            nxt = os.path.dirname(cur)
            if nxt == cur:
                break
            cur = nxt
    return sorted(roots, key=len)          # deepest first


def registry_ids(explicit=None):
    """The model ids the live registry carries, or None when unreadable."""
    path = resolve_registry(explicit)
    if not path:
        return None
    with open(path, "rb") as f:
        raw = f.read()
    key = hashlib.sha256(raw).digest()
    ids = REGISTRY_CACHE.get(key)
    if ids is None:
        data = json.loads(raw.decode("utf-8"))
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return None
        ids = frozenset(m.get("id") for m in models
                        if isinstance(m, dict) and m.get("id"))
        REGISTRY_CACHE[key] = ids
    return set(ids)


def resolve_choices(explicit=None):
    """The rate-table rows proven in the live catalog: (rows, None), or
    (None, reason) when they cannot ALL be resolved. The registry must carry
    every row: the card's options are numbered and the client's answer is an
    option number, so a filtered list would silently renumber the card and
    lock a model different from the one the client pointed at -- the live
    defect class. An unreadable registry is also unresolvable. Fail-closed;
    the reason names what could not be resolved."""
    ids = registry_ids(explicit)
    if ids is None:
        registry = resolve_registry(explicit)
        return None, {"reason_code": "VIDEO_MODEL_UNRESOLVABLE",
                      "detail": ("the live KIE model registry cannot be read "
                                 "(%s) -- the card cannot prove its video "
                                 "models exist, so it refuses instead of "
                                 "printing one the catalog does not carry"
                                 % (registry or "no kie-model-registry.json "
                                    "found via KIE_MODEL_REGISTRY_JSON or "
                                    "walk-up"))}
    missing = [m for m in MODELS if m["kie_model"] not in ids]
    if missing:
        return None, {"reason_code": "MODEL_NOT_IN_REGISTRY",
                      "detail": ("the card offers model(s) the live KIE "
                                 "registry does not carry: %s (registry %s, "
                                 "%d ids)"
                                 % ("; ".join("%s (%s)" % (m["name"],
                                                           m["kie_model"])
                                              for m in missing),
                                    resolve_registry(explicit), len(ids)))}
    return list(MODELS), None


def require_choices(explicit=None):
    """MODELS as filtered through the live registry, or ModelResolutionError
    naming what could not be resolved. The card refuses, never guesses."""
    rows, reason = resolve_choices(explicit)
    if reason:
        raise ModelResolutionError(reason["reason_code"], reason["detail"])
    return rows


def assert_resolvable(model, explicit=None):
    """Refuse one model row the live registry does not carry (by exact id,
    or the family pattern when the row carries a lock). ModelResolutionError
    MODEL_NOT_IN_REGISTRY names the model and the registry."""
    ids = registry_ids(explicit)
    registry = resolve_registry(explicit)
    if ids is None:
        raise ModelResolutionError(
            "VIDEO_MODEL_UNRESOLVABLE",
            "the live KIE model registry cannot be read (%s) -- %r cannot be "
            "proven to exist" % (registry or "no registries found", model["name"]))
    if model["kie_model"] not in ids:
        raise ModelResolutionError(
            "MODEL_NOT_IN_REGISTRY",
            "%r's model %r is not in the live KIE registry (%s): the card "
            "refuses to offer a model the catalog does not carry"
            % (model["name"], model["kie_model"], registry))

def length_seconds(label):
    """'60 seconds' / '3 minutes' / '10-minute long version' -> seconds."""
    m = re.match(r"\s*(\d+)\s*[- ]?\s*(second|minute)", str(label).lower())
    if not m:
        raise ValueError("cannot read a length from %r" % (label,))
    return int(m.group(1)) * (60 if m.group(2) == "minute" else 1)


def length_phrase(seconds):
    """60 -> '60-second', 180 -> '3-minute'."""
    return "%d-minute" % (seconds // 60) if seconds >= 180 and seconds % 60 == 0 \
        else "%d-second" % seconds


#: F-QM-4: the Ultra row is NOT in MODELS, so the four numbered card rows and
#: their answer-index mapping never move. Ultra is its own entry, shown only
#: when a live registry model advertises 4K pricing.
ULTRA = RATES.get("ultra") or {}
#: N-55: measured prices (credits) so an estimate refuses only a model with
#: truly no price. Keyed by KIE model id.
MEASURED = {k: v for k, v in (RATES.get("measured") or {}).items()
            if not k.startswith("_")}


def ultra_model(explicit=None):
    """(row, None) for the Ultra route when a live registry model advertises 4K
    pricing, else (None, {"reason_code": "ULTRA_MODEL_UNAVAILABLE", "detail": ...}).

    Shown, never faked: no lower-resolution model is ever substituted for Ultra
    (F-QM-4). An unreadable registry is the same unavailable answer."""
    if not ULTRA:
        return None, {"reason_code": "ULTRA_MODEL_UNAVAILABLE",
                      "detail": "no Ultra row is recorded in the rates table"}
    ids = registry_ids(explicit)
    if ids is None:
        return None, {"reason_code": "ULTRA_MODEL_UNAVAILABLE",
                      "detail": ("the live KIE model registry cannot be read "
                                 "(%s), so no model can be proven to render 4K"
                                 % (resolve_registry(explicit) or "no "
                                    "kie-model-registry.json found"))}
    path = resolve_registry(explicit)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get("models") if isinstance(data, dict) else None
    except (OSError, ValueError):
        rows = None
    named = ULTRA.get("kie_model")
    ordered = sorted((m for m in (rows or []) if isinstance(m, dict)),
                     key=lambda m: 0 if m.get("id") == named else 1)
    for m in ordered:
        # A model qualifies only when its OWN schema takes an Image-to-Video
        # job AND offers a 4K resolution -- never because a price note merely
        # contains the text "4k" (that once matched a 720p model). The rates
        # table's named Ultra model is preferred, so its price is the price.
        tasks = m.get("taskType") or []
        if not any("Image to Video" in str(t) for t in tasks):
            continue
        res = (m.get("input_fields") or {}).get("resolution") or {}
        enum = [str(v).lower() for v in (res.get("enum") or [])]
        if not any(v == "4k" or v.startswith("2160") for v in enum):
            continue
        probe = dict(ULTRA, kie_model=m.get("id"),
                     name=ULTRA.get("name", "Ultra"))
        return probe, None
    return None, {"reason_code": "ULTRA_MODEL_UNAVAILABLE",
                  "detail": ("no model in the live KIE registry (%s) advertises "
                             "4K pricing, so Ultra is shown as unavailable"
                             % path)}


def _clips(seconds, shot_s):
    """Whole clips needed for ``seconds`` of runtime at a per-clip price."""
    shot = int(shot_s or 8)
    return max(1, int(-(-float(seconds) // shot)))


def estimate(model_id, units):
    """Credits for one cost line, or ModelResolutionError PRICE_MISSING.

    N-55: a cost estimate refuses a model only when it truly has no price. It
    reads the one rates table first (card rows and the measured entries), then
    the live registry's own credits. ``units`` is seconds, or clips for a
    per-clip model."""
    for row in MODELS:
        if row["kie_model"] == model_id:
            per = credits_per_unit(row)
            if row["unit"] == "second":
                return per * units
            return per * _clips(units, row.get("shot_s"))
    if ULTRA and ULTRA.get("kie_model") == model_id:
        per = float(ULTRA["rate_usd"]) / 0.005
        if ULTRA.get("unit") == "second":
            return per * units
        return per * _clips(units, ULTRA.get("shot_s"))
    meas = MEASURED.get(model_id)
    if meas:
        if "credits_per_second" in meas:
            per = float(meas["credits_per_second"])
            #: N-55 / 3C.1a: OmniHuman bills 14 credits per second of the clip
            #: it returns, which is the audio rounded UP to a whole second.
            #: 4.2 s of audio is a 5 s clip, 70 credits -- never 58.8.
            if meas.get("unit") == "rounded-second":
                return per * int(-(-float(units) // 1))
            return per * units
        if "credits_low" in meas or "credits_high" in meas:
            #: per image; a measured range is priced at its high end.
            return float(meas.get("credits_high") or meas.get("credits_low")) * units
        by_s = meas.get("credits_by_seconds") or {}
        key = str(int(units))
        if key in by_s:
            return float(by_s[key])
        if "credits" in meas:
            return float(max(meas["credits"].values()))
    path = resolve_registry()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for m in (data.get("models") or []):
                if isinstance(m, dict) and m.get("id") == model_id:
                    est = (m.get("pricing") or {}).get("credits_estimate")
                    if est is not None and float(est) > 0:
                        return float(est) * (units if m.get("pricing", {})
                                             .get("unit") == "per-second" else 1)
        except (OSError, ValueError, TypeError):
            pass
    raise ModelResolutionError(
        "PRICE_MISSING",
        "%r has no price in the rates table or the live KIE registry, so no "
        "estimate can be given for it" % (model_id,))


def model_for(n):
    return next(m for m in MODELS if m["n"] == n)


def credits_per_unit(model):
    """Credits per second (or per clip for Veo) at the resolution this model renders.
    1 KIE credit = $0.005 (same constant the calculator uses)."""
    return float(Decimal(str(model["rate_usd"])) / Decimal("0.005"))


def entry_for_lock(locked):
    """The table entry a run's F14 lock names, or None."""
    return next((m for m in MODELS if m.get("lock", m["kie_model"]) == locked), None)


#: KIE stopped selling these models (2026-12-26): the card no longer offers
#: them, but a campaign already locked to one is told so and asked again.
RETIRED_MODEL_NAMES = {"bytedance/seedance-2-5": "Seedance 2.5",
                       "bytedance/seedance-2-mini": "Seedance 2.0 Mini",
                       "veo3_fast": "Veo 3.1 Fast", "veo3": "Veo 3.1 Quality"}


def retired_lock_sentence(locked):
    """One plain sentence when a campaign's lock names a model KIE no longer
    sells (no card row today), else None. Never a silent swap to another model
    or price: the caller asks the choice again."""
    if not locked or entry_for_lock(locked):
        return None
    name = RETIRED_MODEL_NAMES.get(locked)
    if name:
        return ("KIE no longer sells %s, so please choose a video model again."
                % name)
    return ("%s is not a video model on the card any more, so please choose a "
            "video model again." % locked)


def chosen(state_store=None, run_id=None, n=None):
    """The client's model: explicit n, else the run-state lock, else the default (H3).

    A lock naming a retired model (RETIRED_MODEL_NAMES) raises
    ModelResolutionError MODEL_RETIRED with the plain sentence. Any other
    off-card lock falls back to the recommended model as before."""
    if n is not None:
        return model_for(int(n))
    if state_store and run_id:
        import kie_dispatch.model_lock as ML
        locked = ML.read_locked_model(state_store, run_id)
        m = entry_for_lock(locked)
        if m:
            return m
        if locked in RETIRED_MODEL_NAMES:
            raise ModelResolutionError("MODEL_RETIRED", retired_lock_sentence(locked))
    return next(m for m in MODELS if m["recommended"])


def row_label(model):
    """The card's "Video model" row."""
    return "%s %s%s" % (model["name"], model["resolution"], " (RECOMMENDED)" if model["recommended"] else "")


def catalog_for(model, catalog):
    """The calculator catalog with this model's entry at the shot length and
    resolution the factory really renders (the card prices what dispatch sends)."""
    out = []
    for e in catalog["models"]:
        if e["id"] == model["kie_model"]:
            e = dict(e, max_shot_seconds=model["shot_s"], resolution=model["resolution"])
        out.append(e)
    return {"models": out}


def rated_price_fn(model, base=None):
    """Skill 74 `price` shaped callable for the one card/question price.

    The chosen model is priced from this table at ITS resolution (Skill 74's
    `price` returns the highest listed tier, which the factory never renders).
    Everything else goes to `base` (Skill 74); with no base, keyframes and the
    song use the table too, so the question prices without an adapter.
    """
    def ok(est, unit, src):
        return {"state": "ok", "data": {"credits_estimate": est, "unit": unit,
                                        "price_source": src, "preflight_required": None}}

    def run(model_id, units):
        if model_id == model["kie_model"]:
            per = credits_per_unit(model)
            return ok(per * units if model["unit"] == "second" else per, "per-second" if model["unit"] == "second" else "per-job",
                      "%s %s (%s)" % (model["name"], model["resolution"], RATES["checked"]))
        if base is not None:
            return base(model_id, units)
        if model_id.startswith("google/imagen"):
            return ok(RATES["keyframe_usd"] / 0.005 * units, "per-image", "video_model_rates.json")
        if model_id.startswith("ai-music-api"):
            return ok(RATES["song_usd"] / 0.005, "per-job", "video_model_rates.json")
        #: N-55: a measured price (reference-to-video, OmniHuman, Ultra 4K,
        #: gpt-image) is priced, never refused; only a model with no price at
        #: all refuses, and it refuses PRICE_MISSING.
        try:
            meas = MEASURED.get(model_id) or {}
            unit = "per-second" if "credits_per_second" in meas else "per-job"
            return ok(estimate(model_id, units), unit,
                      "video_model_rates.json (measured)")
        except ModelResolutionError as e:
            return {"state": "fail", "error": {"code": e.reason or "PRICE_MISSING",
                                               "msg": str(e)}}
    return run


def apply_locked_choice(request, locked):
    """The request dispatch sends: the locked model's resolution (and Veo tier)
    stamped into input, so the card's price and the render are the same job."""
    m = entry_for_lock(locked)
    if not m or not isinstance(request.get("input"), dict):
        return request
    inp = dict(request["input"], resolution=m["resolution"])
    if "kie_tier" in m:
        inp["model"] = m["kie_tier"]
    return dict(request, input=inp)


def request_for_run(state_store, run_id, prompt, duration, aspect_ratio="9:16", first_frame_url=None,
                    last_frame_url=None):
    """The shot request for the model this run's client chose (read from run state).

    N-12: the run owner's recorded choice IS the authorization, so the choice
    rides the request as ``run_choice`` for the dispatcher's
    ``never_again.check_model_choice``. Only a real F14 lock is stamped: a run
    with no lock records no choice, and the dispatcher refuses or falls back to
    its own list rather than having an agent's default pass as the owner's pick.
    The stamp is the card row's model id, not the lock's family pattern: the
    lock says ``minimax-h3/*``, and the dispatcher compares exact ids.
    """
    req = build_request(chosen(state_store, run_id), prompt, duration, aspect_ratio, first_frame_url,
                        last_frame_url)
    import kie_dispatch.model_lock as ML
    locked = ML.read_locked_model(state_store, run_id)
    if locked:
        row = entry_for_lock(locked)
        req["run_choice"] = [row["kie_model"] if row else locked]
    return req


def _frame_support():
    import sys
    core = os.path.dirname(os.path.dirname(_HERE))
    if core not in sys.path:
        sys.path.insert(0, core)
    import frame_support
    return frame_support


def build_request(model, prompt, duration, aspect_ratio="9:16", first_frame_url=None,
                  last_frame_url=None):
    """The exact Skill 74 request {model, input} for one silent shot.
    Raises ValueError for a duration the provider would refuse.

    Trevor 2026-12-01: a clip uses a START picture and an END picture.
    ``last_frame_url`` rides the model's own end field (Seedance
    ``last_frame_url``; Veo ``image_urls[1]``). A model that takes no end
    picture (a model that takes first OR last, never both) keeps the start picture,
    never receives an end picture, and records ``end_frame: "unsupported"``
    with the reason in ``end_frame_reason`` on the request.

    The request shape is the table entry's own ``shape`` field -- the row
    names which input fields its provider schema takes, so no model name
    is branched on here (L3):
      plain          prompt/duration/resolution (+ first_frame_url)
      silent_aspect  + aspect_ratio and generate_audio=False (16.2 silent)
      tiered_input   kie_tier rides inside input, with generation_type and
                     image_urls; clip lengths come from ``clip_s``.
    """
    if duration > model["shot_s"] or duration < 4 or duration != int(duration):
        raise ValueError("%s shots run 4 to %d whole seconds" % (model["name"], model["shot_s"]))
    d, kid = int(duration), model["kie_model"]
    allowed = model.get("clip_s")
    if allowed and d not in allowed:
        raise ValueError("%s shots run %s whole seconds"
                         % (model["name"],
                            ", ".join(str(x) for x in allowed)))
    shape = model.get("shape", "plain")
    if shape == "tiered_input":
        inp = {"model": model["kie_tier"], "prompt": prompt, "duration": d,
               "resolution": model["resolution"], "aspect_ratio": aspect_ratio,
               "generation_type": "FIRST_AND_LAST_FRAMES_2_VIDEO"
               if first_frame_url else "TEXT_2_VIDEO"}
        if first_frame_url:
            inp["image_urls"] = [first_frame_url]
            if last_frame_url:
                inp["image_urls"].append(last_frame_url)
        return {"model": kid, "input": inp}
    inp = {"prompt": prompt, "duration": d, "resolution": model["resolution"]}
    if shape == "silent_aspect":
        inp.update({"aspect_ratio": aspect_ratio, "generate_audio": False})
    if first_frame_url:
        inp["first_frame_url"] = first_frame_url
    req = {"model": kid, "input": inp}
    FS = _frame_support()
    n, reason = FS.frames_per_clip(kid)
    field = FS.end_field(kid)
    if kid == FS.H3_IMAGE_TO_VIDEO and (not first_frame_url or not last_frame_url):
        raise ValueError("Image-to-video needs both approved start and end links for this model.")
    if n == 2 and field and last_frame_url:
        inp[field] = last_frame_url
    elif n == 1:
        req["end_frame"] = "unsupported"
        req["end_frame_reason"] = reason
    return req


def lock_choice(state_store, run_id, n):
    """Write the chosen model to the F14 video-model lock (what dispatch checks).

    L3: refuses a model the live registry does not carry -- a lock for a
    model the catalog does not have can never dispatch, so it never writes."""
    m = model_for(n)
    assert_resolvable(m)
    import kie_dispatch.model_lock as ML
    return ML.lock_run_model(state_store, run_id, (lambda m: m.get("lock", m["kie_model"]))(m))


def main(argv=None):
    """``request``: write one shot's KIE request with BOTH approved pictures.

    The production caller of ``request_for_run`` (Trevor 2026-12-01): a model
    that takes an end picture is refused ``END_FRAME_URL_MISSING`` when no
    ``--last-frame-url`` is given, so a two-picture clip is never sent with one
    by accident. A model that takes no end picture (a first-or-last-only model) keeps the start
    picture and records ``end_frame: unsupported``. Link each picture first with
    ``kie_dispatch.py upload-storyboard-frame --role start|end``.
    """
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="video_models.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("request", help="Build a shot request with start and end links.")
    r.add_argument("--state-store", required=True)
    r.add_argument("--run-id", required=True)
    r.add_argument("--prompt-file", required=True)
    r.add_argument("--duration", type=int, required=True)
    r.add_argument("--aspect-ratio", default="9:16")
    r.add_argument("--first-frame-url", required=True)
    r.add_argument("--last-frame-url", default=None)
    r.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.prompt_file, encoding="utf-8") as fh:
        prompt = fh.read()
    model = chosen(a.state_store, a.run_id)
    n, reason = _frame_support().frames_per_clip(model["kie_model"])
    if n == 2 and not a.last_frame_url:
        json.dump({"outcome": "rejected", "reason_code": "END_FRAME_URL_MISSING",
                   "detail": "%s takes a start and an end picture; pass "
                             "--last-frame-url (a clip is never sent with one)"
                             % model["kie_model"]}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    try:
        req = request_for_run(a.state_store, a.run_id, prompt, a.duration,
                              a.aspect_ratio, a.first_frame_url, a.last_frame_url)
    except ValueError as exc:
        json.dump({"outcome": "rejected", "reason_code": "VIDEO_REQUEST_REFUSED",
                   "detail": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(req, fh, indent=2, sort_keys=True)
    json.dump({"outcome": "ok", "out": a.out, "frames": n}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(main())
