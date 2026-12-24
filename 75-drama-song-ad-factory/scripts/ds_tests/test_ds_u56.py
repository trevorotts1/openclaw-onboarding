#!/usr/bin/env python3
"""U56, rule R-VID-6: the HappyWan Prime prices are read, and Ultra is only offered with a real price.

The Prime price rows are what https://kie.ai/happywan (HappyWan Prime tab,
"Show full pricing") showed on 2026-12-24, billed per second of generated video:

    480P    13.6 credits ($0.068)
    720P    28 credits ($0.14)
    1080P   56 credits ($0.28)
    4K      102 credits ($0.51)
    4K HDR  118 credits ($0.59)

Input reference video is billed separately: 8.16 credits ($0.0408)/s at 480P,
16.8 ($0.084) at 720P, 33.6 ($0.168) at 1080P, 62 ($0.31) at 4K and 4K HDR.
The single "from $0.0408 per second" line on https://kie.ai/pricing is that
480P input rate, not an output price; it is never used as one.

R-VID-6, the hidden and 1080P cases: Ultra (HappyWan Prime) shows only when the
model list holds the Prime price for the size it will run at, with the link it
came from. No Prime price in the list hides Ultra and nothing fails. A 1080P
Prime price with no 4K price runs Ultra at 1080P Prime and the card says so in
one line. With both, Ultra runs at 4K and two takes of every piece are planned.
The engine that sends the two takes and keeps the better one is U35's file
(engine/video_happywan.py); this unit owns the price rows.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u56.py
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
import copy
import json
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
SCRIPTS = SKILL / "scripts"
SKILL_67 = next(p / "67-kie-video" for p in SCRIPTS.parents
                if (p / "67-kie-video" / "models.json").is_file())
LIST = SKILL_67 / "models.json"
sys.path.insert(0, str(SCRIPTS / "core"))
from engine import planner                                # noqa: E402

STD, PRIME = "happywan/video", "happywan/video-prime"
PAGE = "https://kie.ai/happywan"
#: generated-video rate per second read from the HappyWan Prime tab: (credits, USD)
PRIME_USD = {"480P": (13.6, 0.068), "720P": (28, 0.14), "1080P": (56, 0.28),
             "4K": (102, 0.51), "4K HDR": (118, 0.59)}
STD_CREDITS = {"480P": 10, "720P": 20, "1080P": 40}
STD_USD = {"480P": 0.05, "720P": 0.10, "1080P": 0.20}
CREDITS_USD = 0.005
#: R-VID-6: the card's one line when Ultra runs at 1080P Prime instead of 4K
FALLBACK_LINE = "Runs at 1080P Prime: no 4K Prime price is in the model list yet."


def load(path=LIST):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def row_of(doc, model_id):
    return next((m for m in doc.get("models", [])
                 if m.get("canonical_model_id") == model_id), None)


def prime_row(doc):
    return row_of(doc, PRIME)


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0


def priced(row, size):
    """The Prime price row for one size as (credits, USD), or None when empty."""
    pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    usd = (pricing.get("usd_per_second") or {}).get(size)
    credits = (pricing.get("credits_per_second") or {}).get(size)
    return (credits, usd) if _number(credits) and _number(usd) else None


def has_link(row):
    """R-VID-6: a price only counts with the link it came from."""
    pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    link = pricing.get("source_url")
    return isinstance(link, str) and link.strip() == PAGE


def ultra_offer(doc):
    """R-VID-6: Ultra's row for this model list, or None when it is hidden.

    Hidden is not an error: the card simply shows the other choices. When
    shown, Ultra runs at 4K if the 4K Prime price is in the list; else at
    1080P Prime with the one line, when only the 1080P Prime price is there;
    else it is not shown at any size.
    """
    row = prime_row(doc)
    if row is None or not has_link(row):
        return None
    for size in ("4K", "1080P"):
        price = priced(row, size)
        if price:
            return {"label": "Ultra", "video_model": PRIME, "resolution": size,
                    "credits_per_second": price[0], "usd_per_second": price[1],
                    "takes_per_piece": 2,
                    "note": None if size == "4K" else FALLBACK_LINE}
    return None


def problems(doc):
    """Every way the shipped list breaks R-VID-6's price rows ([] = none)."""
    bad = []

    def want(what, got, expected):
        if got != expected:
            bad.append("%s is %r, want %r" % (what, got, expected))

    row = prime_row(doc)
    want("Prime row " + PRIME, row is not None, True)
    if row is None:
        return bad
    pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    want("Prime price link", pricing.get("source_url"), PAGE)
    for size, (credits, usd) in PRIME_USD.items():
        price = priced(row, size)
        want("Prime price at " + size, price, (credits, usd))
        if price:
            want("Prime price at %s in credits and dollars" % size,
                 abs(price[0] * CREDITS_USD - price[1]) < 1e-9, True)
            # Prime is the higher tier, and the pricing page's bare "from" line is not its output price.
            floor = PRIME_USD["4K"][0] if size == "4K HDR" else STD_CREDITS.get(size, STD_CREDITS["1080P"])
            want("Prime is the higher tier at " + size, price[0] > floor, True)

    std = row_of(doc, STD)
    want("standard row " + STD, std is not None, True)
    if std:
        sp = std.get("pricing") if isinstance(std.get("pricing"), dict) else {}
        want("standard price in credits", sp.get("credits_per_second"), STD_CREDITS)
        want("standard price in dollars", sp.get("usd_per_second"), STD_USD)
        want("standard price link", sp.get("source_url"), PAGE)
    return bad


def _priced_only(size, credits=None, usd=None, link=PAGE):
    """A copy of the shipped list where only this Prime size is priced."""
    doc = copy.deepcopy(load(LIST))
    pricing = prime_row(doc)["pricing"]
    for key in ("credits_per_second", "usd_per_second"):
        pricing[key] = {k: None for k in pricing[key]}
    pricing["source_url"] = link
    if size:
        pricing["credits_per_second"][size] = credits
        pricing["usd_per_second"][size] = usd
    return doc


@pytest.fixture
def clean_install(tmp_path):
    """A fresh scratch folder holding a copy of the Skill 67 model list."""
    dest = tmp_path / "skills" / "67-kie-video" / "models.json"
    dest.parent.mkdir(parents=True)
    dest.write_text(LIST.read_text(encoding="utf-8"), encoding="utf-8")
    return dest


def test_the_prime_price_rows_match_the_real_page(clean_install):
    assert problems(load(clean_install)) == []


def test_the_shipped_list_shows_ultra_at_4k_with_two_takes():
    offer = ultra_offer(load(LIST))
    assert offer == {
        "label": "Ultra", "video_model": PRIME, "resolution": "4K",
        "credits_per_second": 102, "usd_per_second": 0.51,
        "takes_per_piece": 2, "note": None}


def test_no_prime_price_hides_ultra_and_nothing_fails(clean_install):
    clean_install.write_text(json.dumps(_priced_only(None)), encoding="utf-8")
    doc = load(clean_install)
    assert [priced(prime_row(doc), s) for s in ("480P", "720P", "1080P", "4K", "4K HDR")] == \
        [None] * 5
    assert ultra_offer(doc) is None          # hidden, not an error


def test_only_a_1080p_prime_price_runs_ultra_at_1080p_and_says_so_in_one_line(clean_install):
    clean_install.write_text(json.dumps(_priced_only("1080P", 56, 0.28)), encoding="utf-8")
    offer = ultra_offer(load(clean_install))
    assert offer is not None
    assert (offer["video_model"], offer["resolution"]) == (PRIME, "1080P")
    assert (offer["credits_per_second"], offer["usd_per_second"]) == (56, 0.28)
    assert offer["note"] == FALLBACK_LINE and "\n" not in offer["note"]


def test_a_missing_4k_row_falls_back_to_1080p_prime(clean_install):
    doc = copy.deepcopy(load(LIST))
    pricing = prime_row(doc)["pricing"]
    pricing["credits_per_second"]["4K"] = None
    pricing["usd_per_second"]["4K"] = None
    clean_install.write_text(json.dumps(doc), encoding="utf-8")
    offer = ultra_offer(load(clean_install))
    assert offer is not None and offer["resolution"] == "1080P"
    assert offer["note"] == FALLBACK_LINE


@pytest.mark.parametrize("size, credits, usd", [("480P", 13.6, 0.068), ("720P", 28, 0.14)])
def test_smaller_prime_prices_do_not_show_ultra(clean_install, size, credits, usd):
    clean_install.write_text(json.dumps(_priced_only(size, credits, usd)), encoding="utf-8")
    assert ultra_offer(load(clean_install)) is None


@pytest.mark.parametrize("link", [None, "", "https://kie.ai/pricing"])
def test_a_price_without_its_link_does_not_show_ultra(clean_install, link):
    clean_install.write_text(json.dumps(_priced_only("4K", 102, 0.51, link=link)), encoding="utf-8")
    assert ultra_offer(load(clean_install)) is None


def test_both_prices_plan_eight_requests_for_four_pieces():
    offer = ultra_offer(load(LIST))
    assert (offer["resolution"], offer["takes_per_piece"], offer["note"]) == ("4K", 2, None)
    # Ultra's two takes of every piece: a 180 s video in 45 s pieces is 4 pieces, 8 clip requests.
    order = {"video": "tv", "music": False, "length_s": 180, "longest_clip_s": 45,
             "takes_per_clip": offer["takes_per_piece"], "characters": 1, "places": 1,
             "products": 0, "see": []}
    clips = [i for i in planner.items(order) if i["kind"] == "clip"]
    assert sorted(i["id"] for i in clips) == [
        "clip-01", "clip-01-take-2", "clip-02", "clip-02-take-2",
        "clip-03", "clip-03-take-2", "clip-04", "clip-04-take-2"]


def _passes(take):
    """R-VID-6: the four eye-check answers (R-QC-1) plus the mouth lines that passed."""
    return sum(1 for answer in take["eye_checks"] if answer is True) + take["mouth_lines_passed"]


def better_take(takes):
    """More passes wins; on a tie, the take that landed first wins."""
    return max(takes, key=lambda t: (_passes(t), -t["landed"]))


def test_the_take_with_more_passes_is_kept():
    first = {"take": "clip-01", "landed": 1,
             "eye_checks": [True, True, False], "mouth_lines_passed": 1}      # 3 passes
    second = {"take": "clip-01-take-2", "landed": 2,
              "eye_checks": [True, True, True], "mouth_lines_passed": 2}     # 5 passes
    assert (_passes(first), _passes(second)) == (3, 5)
    assert better_take([first, second]) is second
    assert better_take([second, first]) is second
    # planted: give the second take fewer passes and the first one is kept instead
    weaker = dict(second, eye_checks=[True, False, False], mouth_lines_passed=0)
    assert better_take([first, weaker]) is first
    # a tie goes to the take that landed first
    tied = dict(second, eye_checks=first["eye_checks"], mouth_lines_passed=first["mouth_lines_passed"])
    assert better_take([first, tied]) is first
    assert better_take([tied, first]) is first


def _put(size, credits, usd):
    def plant(doc):
        prime_row(doc)["pricing"]["credits_per_second"][size] = credits
        prime_row(doc)["pricing"]["usd_per_second"][size] = usd
    return plant


def _link(value):
    def plant(doc):
        prime_row(doc)["pricing"]["source_url"] = value
    return plant


def _drop_prime(doc):
    doc["models"].remove(prime_row(doc))


def _std_usd(size, value):
    def plant(doc):
        row_of(doc, STD)["pricing"]["usd_per_second"][size] = value
    return plant


FAULTS = [
    # (the words the red answer must hold, the fault planted in the real list)
    ("Prime row " + PRIME, _drop_prime),
    ("Prime price at 480P", _put("480P", 10, 0.05)),          # standard price, not Prime
    ("Prime price at 480P", _put("480P", 8.16, 0.0408)),      # the pricing page's bare "from" line
    ("Prime price at 720P", _put("720P", 28, 0.10)),
    ("Prime price at 1080P", _put("1080P", None, None)),      # a row left empty
    ("Prime price at 4K", _put("4K", 80, 0.40)),              # a guessed 4K price
    ("Prime price at 4K HDR", _put("4K HDR", None, None)),
    ("Prime price at 1080P in credits and dollars", _put("1080P", 56, 0.168)),
    ("Prime is the higher tier at 4K", _put("4K", 40, 0.20)),
    ("Prime price link", _link(None)),
    ("Prime price link", _link("https://kie.ai/pricing")),
    ("standard price in dollars", _std_usd("720P", 0.2)),
]


@pytest.mark.parametrize("words, plant", FAULTS, ids=[f[0] for f in FAULTS])
def test_a_planted_fault_turns_the_check_red(clean_install, words, plant):
    doc = load(clean_install)
    plant(doc)
    clean_install.write_text(json.dumps(doc), encoding="utf-8")
    found = problems(load(clean_install))
    assert found and any(words in line for line in found), found


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
