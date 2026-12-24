#!/usr/bin/env python3
"""U04, rule R-REG-1 (video rows): HappyWan and HappyWan Prime are in both model lists.
And, from the walk-through of wave 1: no Kling id can be sent (the second half).

The lists are asked through the programs that read them, never through a copy of
the numbers: the prompt-limit check (prompt_limits and Skill 74 prompt-budget),
the picture-count check (video_router), Skill 74 validate and price. Every fault
planted below must turn the same check red.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u04.py
No network, no key, no spend; writes only in pytest's own temp folder.
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import importlib
import itertools
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import kie_dispatch.model_lock as ML                    # noqa: E402
import prompt_limits as PL                              # noqa: E402
import spend_ledger as L                                # noqa: E402
from video_router import video_router as VR             # noqa: E402

KD = importlib.import_module("kie_dispatch.kie_dispatch")

CATALOG = PL.find_catalogs()[1]
assert CATALOG, "Skill 67 models.json was not found beside this skill"
SKILL_74 = Path(CATALOG).parents[1] / "74-kie-live-adapter"
REGISTRY = SKILL_74 / "references" / "kie-model-registry.json"
sys.path.insert(0, str(SKILL_74 / "scripts"))
import kie_live_adapter as K                            # noqa: E402

STD, PRIME = "happywan/video", "happywan/video-prime"
H3, OMNI = "minimax-h3/reference-to-video", "omnihuman-2-0"
PAGE = "https://kie.ai/happywan"
SIZES = {STD: ["480P", "720P", "1080P"], PRIME: ["480P", "720P", "1080P", "4K"]}
SHAPES = ["adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
CREDITS = {"480P": 10, "720P": 20, "1080P": 40}
USD = {"480P": 0.05, "720P": 0.10, "1080P": 0.20}
FILE_LIMITS = {"reference_image_urls": ("30 MB", "240 to 8000 pixels", "8:1"),
               "reference_video_urls": ("2 to 45 seconds", "100 MB", "45 seconds or less in total", "90 seconds"),
               "reference_audio_urls": ("2 to 45 seconds", "15 MB", "45 seconds or less in total")}


def problems(catalog, registry, tmp):
    """Every way the two lists break the rule. Empty means they keep it."""
    bad = []

    def want(what, got, expected):
        if got != expected:
            bad.append("%s: got %r, want %r" % (what, got, expected))

    rows = {m["canonical_model_id"]: m for m in json.loads(Path(catalog).read_text(encoding="utf-8"))["models"]}
    live = {m["id"]: m for m in json.loads(Path(registry).read_text(encoding="utf-8"))["models"]}
    for name, have in (("Skill 67 list", rows), ("Skill 74 list", live)):
        want("rows in the " + name, [m for m in (STD, PRIME) if m in have], [STD, PRIME])
    if bad:
        return bad
    # The router serves these rows to an explicit pin only, until a later unit
    # puts them on the price menu; unpinned routing must ignore them.
    for model in (STD, PRIME):
        want("pin_only mark of " + model, rows[model].get("pin_only"), True)
    # No key: Skill 74 cannot ask KIE and answers from the list itself.
    ad = K.Adapter(env={"HOME": str(tmp), "PATH": os.environ.get("PATH", ""), "KIE_LIVE_REGISTRY": str(registry),
                        "KIE_LIVE_CACHE_DIR": str(tmp / "cache"), "KIE_LIVE_RECEIPT_DIR": str(tmp / "receipts")})

    for model, cap in ((STD, 20000), (PRIME, 20000), (H3, 7000), (OMNI, 300)):
        want("Skill 74 prompt limit of " + model, ad.cmd_prompt_budget(model)["data"]["max"], cap)
        if model != OMNI:                               # OmniHuman is in the Skill 74 list only
            want("Skill 67 prompt limit of " + model, PL.video_caps(model, models_path=catalog)["prompt"], cap)

    def routed(model, **ask):
        return VR.route(dict(ask, pin=model, audio="any"), catalog_path=str(catalog))["outcome"]

    for model, top in ((STD, 50), (PRIME, 50), (H3, 9)):
        want("picture count of %s" % model,
             [routed(model, capabilities=["multi_reference"], reference_images=n) for n in (top, top + 1)],
             ["ok", "parked"])

    def accepted(model, **inp):
        return ad.cmd_validate(model, dict(inp, prompt="x"))["state"] == "validated"

    for model in (STD, PRIME):
        row, reg = rows[model], live[model]
        fields = reg["input_fields"]
        want("clip length of %s, Skill 67" % model,
             [routed(model, duration_seconds=n) for n in (-1, 2, 45, 1, 46)], ["ok"] * 3 + ["parked"] * 2)
        want("clip length of %s, Skill 74" % model,
             [accepted(model, duration=n) for n in (-1, 2, 45, 46)], [True] * 3 + [False])
        want("sizes of %s, Skill 67" % model, row["resolutions"], SIZES[model])
        want("sizes of %s, Skill 74" % model, fields["resolution"]["enum"], SIZES[model])
        want("small letters in a size of %s" % model, accepted(model, resolution="720p"), False)
        want("shapes of %s" % model, fields["aspect_ratio"]["enum"],
             SHAPES + (["UHD", "DCI"] if model == PRIME else []))
        want("HDR on %s" % model, "hdr" in fields.get("dynamic_range", {}).get("enum", []), model == PRIME)
        want("reference tops of %s, Skill 67" % model,
             [row["max_reference_" + k] for k in ("images", "videos", "audios")], [50, 10, 10])
        want("reference tops of %s, Skill 74" % model, [fields[f]["maxItems"] for f in FILE_LIMITS], [50, 10, 10])
        for field, words in FILE_LIMITS.items():
            want("file limits of %s %s" % (model, field),
                 [w for w in words if w not in fields[field]["description"]], [])
        docs = "https://docs.kie.ai/market/%s.md" % model
        want("links of %s, Skill 67" % model, [row["source_url"], row["pricing"].get("source_url")], [docs, PAGE])
        want("links of %s, Skill 74" % model,
             [reg["schema"].get("source_url"), reg["pricing"].get("source_url")], [docs, PAGE])

    want("standard price in credits", rows[STD]["pricing"]["credits_per_second"], CREDITS)
    want("standard price in dollars", rows[STD]["pricing"]["usd_per_second"], USD)
    want("45 seconds at the top size, Skill 74 price", ad.cmd_price(STD, 45)["data"]["credits_estimate"], 1800.0)
    # A Prime price is empty until somebody reads it (unit U56). One that is filled in must be whole,
    # and above the standard model's: Prime is the higher tier, and the price list's bare "from" line is not.
    prime = rows[PRIME]["pricing"]
    want("Prime price rows", [s for s in SIZES[PRIME] if s not in prime["credits_per_second"]], [])
    for size, credits in prime["credits_per_second"].items():
        usd = prime["usd_per_second"].get(size)
        if credits is None and usd is None:
            continue
        whole = None not in (credits, usd) and abs(credits * 0.005 - usd) < 1e-9
        want("Prime price at " + size, whole and credits > CREDITS.get(size, CREDITS["1080P"]), True)
    if live[PRIME]["pricing"]["raw"] is None:
        want("Prime price, Skill 74", ad.cmd_price(PRIME)["data"]["credits_estimate"], None)
    return bad


def test_both_lists_hold_happywan(tmp_path):
    assert problems(CATALOG, REGISTRY, tmp_path) == []


def _answer(out):
    # The catalog block names the file that was loaded; the routing answer is
    # everything else (outcome, model, candidates, warnings, park reason).
    return {k: v for k, v in out.items() if k != "catalog"}


def test_unpinned_routing_ignores_the_pin_only_rows(tmp_path):
    doc = json.loads(Path(CATALOG).read_text(encoding="utf-8"))
    stripped = tmp_path / "models.json"
    stripped.write_text(json.dumps({**doc, "models": [
        m for m in doc["models"] if m["canonical_model_id"] not in (STD, PRIME)]}),
        encoding="utf-8")
    asks = [{"capabilities": caps} for caps in
            ([], ["multi_reference"], ["image_to_video"], ["text_to_video"],
             ["first_last_frame"], ["multi_shot"])]
    asks += [{"capabilities": ["multi_reference"], "reference_images": n}
             for n in (1, 2, 9, 10, 20, 50, 51)]
    for seconds in (-1, 2, 5, 15, 30, 40, 45, 46):
        asks.append({"capabilities": ["image_to_video"], "duration_seconds": seconds})
        asks.append({"capabilities": ["multi_reference"], "reference_images": 20,
                     "duration_seconds": seconds})
    for size in ("480P", "720P", "1080P", "4K", "2K"):
        asks.append({"capabilities": ["multi_reference"], "reference_images": 20,
                     "resolution": size})
        asks.append({"capabilities": ["image_to_video"], "duration_seconds": 40,
                     "resolution": size})
    for audio in ("disabled", "enabled", "any"):
        asks.append({"capabilities": ["multi_reference"], "reference_images": 50,
                     "audio": audio})
        asks.append({"capabilities": ["image_to_video"], "duration_seconds": 40,
                     "audio": audio})
    asks += [{"capabilities": ["image_to_video"], "prompt_chars": n}
             for n in (0, 5000, 20000, 30000)]
    asks += [
        {"capabilities": ["multi_reference"], "reference_images": 50,
         "duration_seconds": 40, "resolution": "4K", "audio": "any",
         "aspect_ratio": "16:9"},
        {"capabilities": ["multi_reference"], "reference_images": 50,
         "duration_seconds": 45, "resolution": "1080P"},
        {"capabilities": ["first_last_frame"], "duration_seconds": 40,
         "resolution": "4K", "audio": "enabled"},
        {"capabilities": ["image_to_video"], "prefer": "fast"},
        {"capabilities": ["multi_reference"], "reference_images": 20,
         "candidates": 2, "budget_plan": {"approved": True, "ceiling": 1000,
                                           "max_candidates": 3}},
    ]
    for ask in asks:
        assert _answer(VR.route(dict(ask), catalog_path=str(CATALOG))) == \
            _answer(VR.route(dict(ask), catalog_path=str(stripped))), ask
    for pin, size in ((STD, "720P"), (PRIME, "4K")):
        out = VR.route({"pin": pin, "capabilities": ["multi_reference"],
                        "reference_images": 50, "duration_seconds": 40,
                        "resolution": size, "audio": "any"},
                       catalog_path=str(CATALOG))
        assert (out["outcome"], out["model_id"]) == ("ok", pin), out


def _set(*path_and_value):
    """A fault: put the last argument at the path inside one model row."""
    *path, value = path_and_value

    def plant(row):
        for key in path[:-1]:
            row = row[key]
        row[path[-1]] = value
    return plant


def _guess(row):
    row["pricing"]["credits_per_second"]["480P"], row["pricing"]["usd_per_second"]["480P"] = 8.16, 0.0408


def _unmark(row):
    row.pop("pin_only", None)


SMALL = ["480p", "720p", "1080p"]
FAULTS = [
    # (list, model, fault, the words the red answer must hold)
    (67, STD, None, "rows in the Skill 67 list"),
    (74, PRIME, None, "rows in the Skill 74 list"),
    (67, STD, _set("vendor_hard_cap_chars", 32000), "Skill 67 prompt limit of " + STD),
    (74, PRIME, _set("prompt_field", "maxLength", 2000), "Skill 74 prompt limit of " + PRIME),
    (74, OMNI, _set("prompt_field", "maxLength", 3000), "Skill 74 prompt limit of " + OMNI),
    (67, STD, _set("max_reference_images", 20), "picture count of " + STD),
    (67, H3, _set("max_reference_images", 50), "picture count of " + H3),
    (74, STD, _set("input_fields", "reference_image_urls", "maxItems", 20), "reference tops of %s, Skill 74" % STD),
    (67, PRIME, _set("duration_window_seconds", "2-30s (or -1 auto)"), "clip length of %s, Skill 67" % PRIME),
    (74, STD, _set("input_fields", "duration", "maximum", 60), "clip length of %s, Skill 74" % STD),
    (67, STD, _set("resolutions", SMALL), "sizes of %s, Skill 67" % STD),
    (74, STD, _set("input_fields", "resolution", "enum", SMALL), "small letters in a size of " + STD),
    (74, STD, _set("input_fields", "reference_audio_urls", "description", "Up to 10 clips."), "file limits of " + STD),
    (67, STD, _set("pricing", "usd_per_second", "720P", 0.2), "standard price in dollars"),
    (74, STD, _set("pricing", "raw", "20 credits/s"), "Skill 74 price"),
    (67, PRIME, _guess, "Prime price at 480P"),
    (67, PRIME, _set("pricing", "credits_per_second", "4K", 80), "Prime price at 4K"),
    (74, PRIME, _set("pricing", "source_url", None), "links of %s, Skill 74" % PRIME),
    (67, STD, _set("source_url", ""), "links of %s, Skill 67" % STD),
    (67, STD, _unmark, "pin_only mark of " + STD),
    (67, PRIME, _unmark, "pin_only mark of " + PRIME),
]


@pytest.mark.parametrize("skill, model, fault, words", FAULTS, ids=["%s %s" % (f[0], f[3]) for f in FAULTS])
def test_a_planted_fault_turns_the_check_red(skill, model, fault, words, tmp_path):
    files = {67: Path(CATALOG), 74: REGISTRY}
    doc = json.loads(files[skill].read_text(encoding="utf-8"))
    key = "canonical_model_id" if skill == 67 else "id"
    row = next(m for m in doc["models"] if m[key] == model)
    if fault is None:
        doc["models"].remove(row)
    else:
        fault(row)
    files[skill] = tmp_path / "list.json"
    files[skill].write_text(json.dumps(doc), encoding="utf-8")
    found = problems(files[67], files[74], tmp_path)
    assert any(words in p for p in found), found


# --- No Kling id can be sent: the router's pin, its unpinned pool, the model lock ---

def is_kling(model):
    return model.strip().lower().startswith("kling")


def kling_ids():
    """Every Kling id in the two lists, plus a family name as the price menu
    writes it and one no list has."""
    named = {m["canonical_model_id"] for m in json.loads(Path(CATALOG).read_text(encoding="utf-8"))["models"]}
    named |= {m["id"] for m in json.loads(REGISTRY.read_text(encoding="utf-8"))["models"]}
    return sorted(filter(is_kling, named)) + ["kling-3.0-omni/*", "kling-9.9/video"]


SPELLINGS = [lambda m: m, str.upper, str.title, lambda m: "  " + m, lambda m: m + " \n",
             lambda m: "\t" + m.upper() + " "]


@pytest.fixture
def parsed_once(monkeypatch):
    """The real list, read from disk once: these tests ask it thousands of times."""
    loaded = VR.load_catalog(CATALOG)
    monkeypatch.setattr(VR, "load_catalog", lambda path: loaded)


def every_kind_of_request():
    """All pairs of the capabilities the router knows, against every other field it reads."""
    caps = sorted({c for c in VR.CAP_ALIASES.values() if not c.startswith("@")})
    for picked in itertools.chain.from_iterable(itertools.combinations(caps, n) for n in (0, 1, 2)):
        for audio in (None,) + VR.AUDIO_MODES:
            base = {"capabilities": list(picked), **({"audio": audio} if audio else {})}
            for seconds, size in itertools.product((None, -1, 2, 5, 12, 30), (None, "720p", "1080P", "2K", "4K")):
                yield dict(base, **({"duration_seconds": seconds} if seconds else {}),
                           **({"resolution": size} if size else {}))
            for pictures, letters in ((1, 100), (2, 2501), (4, 3073), (7, 7001), (9, 20001), (30, 40000)):
                yield dict(base, reference_images=pictures, prompt_chars=letters)
                yield dict(base, reference_images=pictures, prompt_chars=letters, prefer="fast")
            yield dict(base, candidates=3, budget_plan={"approved": True, "ceiling": 9, "max_candidates": 3})


def ask(request):
    return VR.route(dict(request), catalog_path=str(CATALOG))


def picks(out):
    return [c["model_id"] for c in out.get("candidates", [])]


def kling_holes():
    """Every way a Kling id gets past a door, or is refused without the plain reason."""
    found = []
    for name in (spell(m) for m in kling_ids() for spell in SPELLINGS):
        out = ask({"pin": name, "audio": "any"})
        if out["outcome"] != "rejected" or "Kling models are not used any more" not in out["reason"]:
            found.append("router pin %r: %s" % (name, out.get("model_id") or out.get("code")))
        try:
            found.append("model lock %r: allowed as %r" % (name, ML.assert_allowed(name)))
        except ML.ModelLockError as exc:
            if "Kling models are not used any more" not in exc.message:
                found.append("model lock %r: %s" % (name, exc.reason))
    for request in every_kind_of_request():
        if any(map(is_kling, picks(ask(request)))):
            found.append("unpinned router: %s" % request)
    return found


def test_no_kling_id_can_be_sent(parsed_once):
    assert len(kling_ids()) > 10
    assert kling_holes() == []
    assert ML.kling_refusal is VR.kling_refusal          # one rule, not two copies


@pytest.mark.parametrize("module, doors", [(VR, {"router pin", "unpinned router"}), (ML, {"model lock"})],
                         ids=["router", "model lock"])
def test_a_hole_in_either_door_turns_the_check_red(module, doors, parsed_once, monkeypatch):
    real = VR.kling_refusal
    monkeypatch.setattr(module, "kling_refusal", lambda model: None)
    found = kling_holes()
    assert {d for d in ("router pin", "unpinned router", "model lock") if any(f.startswith(d) for f in found)} == doors
    # a rule that knows only the plain spelling lets capitals and stray blanks by
    monkeypatch.setattr(module, "kling_refusal", lambda m: real(m) if str(m).startswith("kling") else None)
    door = "model lock" if module is ML else "router pin"
    found = kling_holes()
    assert any(f.startswith("%s '  kling-3.0/video'" % door) for f in found)
    assert any(f.startswith("%s 'KLING-3.0/VIDEO'" % door) for f in found)


def test_other_models_still_pass_the_model_lock():
    others = [m for m in ML.ALLOWED_VIDEO_MODELS if not is_kling(m)]
    assert len(others) > 5
    assert [ML.assert_allowed(m) for m in others] == others
    with pytest.raises(ML.ModelLockError) as off_menu:
        ML.assert_allowed("bytedance/seedance-1.5-pro")
    assert off_menu.value.reason == "MODEL_NOT_ON_MENU"


def test_only_requests_that_picked_a_kling_model_get_another_answer(parsed_once, monkeypatch):
    requests = list(every_kind_of_request())
    after = [ask(r) for r in requests]
    monkeypatch.setattr(VR, "kling_refusal", lambda model: None)        # the router as it was
    before = [ask(r) for r in requests]
    kept = moved = nobody = 0
    for request, was, now in zip(requests, before, after):
        rest = [m for m in picks(was) if not is_kling(m)]
        assert picks(now) == rest, request
        if not picks(was):                               # nobody could do it then either
            assert (now["outcome"], now["code"]) == (was["outcome"], was["code"]), request
        elif not is_kling(was["model_id"]):
            kept += 1
            drop = ("candidates", "race", "catalog")
            assert {k: v for k, v in now.items() if k not in drop} == \
                {k: v for k, v in was.items() if k not in drop}, request
        elif rest:
            moved += 1
            assert (now["outcome"], now["model_id"]) == ("ok", rest[0]), request
        else:
            nobody += 1
            assert (now["outcome"], now["code"]) == ("parked", "UNMET_CAPABILITY"), request
            assert "kling" not in json.dumps({k: v for k, v in now.items() if k != "catalog"}).lower(), request
    assert kept and moved and nobody, (kept, moved, nobody)


def test_multi_shot_with_no_model_named_gets_the_plain_none_fits_answer():
    out = ask({"capabilities": ["multi_shot"]})
    assert (out["outcome"], out["code"]) == ("parked", "UNMET_CAPABILITY")
    assert out["reason"].startswith("no active catalog model satisfies the request")
    assert "model_id" not in out


@pytest.mark.parametrize("model", ["kling-3.0/video", "Kling-3.0-omni/image-to-video ", "bytedance/seedance-2-mini"])
def test_an_old_order_locked_to_kling_stops_before_any_spend(model, tmp_path):
    """The lock was written before this rule. Its own model is refused, and the
    order is not quietly given another one."""
    state, ledger = str(tmp_path / "state.db"), str(tmp_path / "spend.db")
    with sqlite3.connect(state) as con:
        con.execute(ML._LOCK_DDL)
        con.execute("INSERT INTO video_model_lock VALUES('old', 'kling-3.0/video', 'then', 1)")
    con.close()
    L.init_run(ledger, "old", 10000)
    calls = []
    out = KD.dispatch(model=model, request={"input": {"prompt": "a quiet kitchen"}}, save_dir=str(tmp_path / "out"),
                      ledger_db=ledger, run_id="old", logical_key="clip-1", attempt_id="a1", estimated_cost=100,
                      prompt="a quiet kitchen", adapter_path=__file__, state_store=state,
                      runner=lambda argv: calls.append(argv))
    assert (out["outcome"], out["reason_code"]) == \
        ("rejected", "KLING_NOT_USED" if is_kling(model) else "VIDEO_MODEL_MISMATCH"), out
    if is_kling(model):
        shown = out["client_explanation"]["what_happened"].lower()
        assert "kling" in shown and "nothing was charged" in shown, out
        assert "kling" in out["next_action"].lower(), out["next_action"]
    assert calls == []
    with sqlite3.connect(ledger) as con:
        assert con.execute("SELECT COUNT(*) FROM jobs").fetchone() == (0,)
    con.close()
    assert ML.read_locked_model(state, "old") == "kling-3.0/video"


def test_a_kling_model_is_never_locked_for_a_run(tmp_path):
    state = str(tmp_path / "state.db")
    with pytest.raises(ML.ModelLockError):
        ML.lock_run_model(state, "new", "kling-3.0/video")
    assert ML.read_locked_model(state, "new") is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
