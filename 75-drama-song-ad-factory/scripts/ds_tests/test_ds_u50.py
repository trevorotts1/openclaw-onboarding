#!/usr/bin/env python3
"""U50, R-REG-4: the client's own plan gets a list entry made from its real pages.

Agnes Video 3.0 Preview is the own-plan video entry in Skill 67's model list.
The facts below are what the public Agnes AI wiki pages said on 2026-12-23
(reached from today's Agnes road, 75-drama-song-ad-factory/scripts/core/
agnes_dispatch/agnes_dispatch.py: API_BASE https://apihub.agnes-ai.com):
  https://wiki.agnes-ai.com/en/docs/agnes-video-30-preview.md
  https://wiki.agnes-ai.com/en/docs/pricing.md
  https://wiki.agnes-ai.com/en/docs/tokenplan.md
A fact the pages do not publish stays empty, and an own-plan entry with any
of R-REG-4's fields (or the link each came from) empty keeps the own-plan
video choice hidden. No network, no key, no spend.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u50.py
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
import shutil
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_67 = next(p / "67-kie-video" for p in SCRIPTS.parents if (p / "67-kie-video" / "models.json").is_file())
LIST = SKILL_67 / "models.json"

MODEL_ID = "agnes-video-3.0-preview"
PAGE = "https://wiki.agnes-ai.com/en/docs/agnes-video-30-preview.md"
PRICING_PAGE = "https://wiki.agnes-ai.com/en/docs/pricing.md"
PLAN_PAGE = "https://wiki.agnes-ai.com/en/docs/tokenplan.md"
WIKI = "https://wiki.agnes-ai.com/en/docs/"

#: every fact R-REG-4 names, in the rule's order
FACTS = ("model_id", "longest_clip", "sizes", "prompt_limit",
         "picture_inputs", "sound_inputs", "price_or_plan_rule")


def _is_link(value):
    return isinstance(value, str) and value.strip().startswith(("http://", "https://"))


def _empty(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    return False


def _held(fact, entry):
    """True when the entry itself holds one R-REG-4 fact (a found value, not empty)."""
    if fact == "model_id":
        return not _empty(entry.get("canonical_model_id"))
    if fact == "longest_clip":
        return not _empty(entry.get("duration_window_seconds"))
    if fact == "sizes":
        return isinstance(entry.get("resolutions"), list) and len(entry["resolutions"]) > 0
    if fact == "prompt_limit":
        cap = entry.get("vendor_hard_cap_chars")
        return isinstance(cap, int) and not isinstance(cap, bool) and cap > 0
    if fact == "picture_inputs":
        n = entry.get("max_reference_images")
        return isinstance(n, int) and not isinstance(n, bool) and n >= 0
    if fact == "sound_inputs":
        n = entry.get("max_reference_audios")
        return isinstance(n, int) and not isinstance(n, bool) and n >= 0 and not _empty(entry.get("native_audio"))
    if fact == "price_or_plan_rule":
        pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
        rows = pricing.get("usd_per_second")
        priced = isinstance(rows, dict) and any(
            isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in rows.values())
        plan = entry.get("plan_rule") if isinstance(entry.get("plan_rule"), dict) else {}
        ruled = any(isinstance(plan.get(k), str) and plan.get(k).strip()
                    for k in ("agent_plan", "token_plan"))
        return priced or ruled
    return False


def missing_facts(entry):
    """R-REG-4: the facts (or their links) this own-plan entry does not hold."""
    sources = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
    return [fact for fact in FACTS if not (_held(fact, entry) and _is_link(sources.get(fact)))]


def choice_shown(entry):
    """R-REG-4: the own-plan video choice turns on only when its entry holds every fact and link."""
    return not missing_facts(entry)


def own_plan(doc):
    """The Agnes 3.0 own-plan entry in a loaded Skill 67 list, or None."""
    return next((m for m in doc.get("models", [])
                 if m.get("own_plan") is True and m.get("canonical_model_id") == MODEL_ID), None)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def problems(path):
    """Every way the list breaks R-REG-4 against the real Agnes 3.0 pages ([] = none)."""
    bad = []

    def want(what, got, expected):
        if got != expected:
            bad.append("%s is %r, want %r" % (what, got, expected))

    doc = load(path)
    if not [m for m in doc.get("models", []) if m.get("own_plan") is True]:
        bad.append("own-plan mark: no model row carries own_plan true")
    entry = own_plan(doc)
    want("own-plan entry for " + MODEL_ID, entry is not None, True)
    if entry is None:
        return bad
    want("display name", entry.get("display_name"), "Agnes Video 3.0 Preview")
    want("modality", entry.get("modality"), "video")
    want("provider", entry.get("provider"), "agnes")
    want("sizes", entry.get("resolutions"), ["1080P"])
    want("tasks", entry.get("tasks"), ["text-to-video"])
    want("picture inputs", (entry.get("max_reference_images"), entry.get("max_reference_videos")), (0, 0))
    want("sound inputs", (entry.get("max_reference_audios"), entry.get("native_audio")), (0, False))
    want("control fields", entry.get("control_fields"), [])
    want("prompt limit (not published)", (entry.get("vendor_hard_cap_chars"), entry.get("cap_status")),
         (None, "NOT_PUBLISHED"))
    want("longest clip (not published)", entry.get("duration_window_seconds"), None)
    want("house band of an uncapped row",
         (entry.get("house_prompt_min_chars"), entry.get("house_prompt_target_chars"),
          entry.get("house_prompt_max_chars")), (None, None, None))
    pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
    want("list price per second", pricing.get("usd_per_second"), {"1080P": 0.08})
    want("price link", pricing.get("source_url"), PRICING_PAGE)
    plan = entry.get("plan_rule") if isinstance(entry.get("plan_rule"), dict) else {}
    want("plan rule link", plan.get("source_url"), PLAN_PAGE)
    want("agent plan rule names the list price",
         "list price" in str(plan.get("agent_plan", "")).lower(), True)
    want("token plan rule names Flash", "flash" in str(plan.get("token_plan", "")).lower(), True)
    want("model page link", entry.get("source_url"), PAGE)
    want("create endpoint", entry.get("create_endpoint"), "https://apihub.agnes-ai.com/v1/videos")
    want("query endpoint", entry.get("query_endpoint"),
         "https://apihub.agnes-ai.com/agnesapi?video_id=<VIDEO_ID>&model_name=" + MODEL_ID)
    want("pin only (unpinned KIE routing ignores it)", entry.get("pin_only"), True)
    want("active", entry.get("active"), True)
    sources = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
    for fact in FACTS + ("plan_rule",):
        link = sources.get(fact)
        if not (isinstance(link, str) and link.startswith(WIKI)):
            bad.append("link of %s is %r, want a wiki.agnes-ai.com page" % (fact, link))
    want("facts the pages do not publish stay empty", sorted(missing_facts(entry)),
         ["longest_clip", "prompt_limit"])
    want("choice hidden while a fact is empty", choice_shown(entry), False)
    return bad


@pytest.fixture
def clean_install(tmp_path):
    """A fresh scratch folder holding a copy of the Skill 67 model list."""
    dest = tmp_path / "skills" / "67-kie-video" / "models.json"
    dest.parent.mkdir(parents=True)
    shutil.copy(LIST, dest)
    return dest


def complete(entry):
    """A fake complete own-plan entry: every R-REG-4 fact and link held."""
    e = copy.deepcopy(entry)
    e["duration_window_seconds"] = [4, 10]      # fake stand-in for the unpublished longest clip
    e["vendor_hard_cap_chars"] = 20000          # fake stand-in for the unpublished prompt limit
    return e


def _blank(fact):
    """A planted fault that empties one fact on an entry."""
    def plant(entry):
        if fact == "model_id":
            entry["canonical_model_id"] = ""
        elif fact == "longest_clip":
            entry["duration_window_seconds"] = None
        elif fact == "sizes":
            entry["resolutions"] = []
        elif fact == "prompt_limit":
            entry["vendor_hard_cap_chars"] = None
        elif fact == "picture_inputs":
            entry["max_reference_images"] = None
        elif fact == "sound_inputs":
            entry["max_reference_audios"] = None
        elif fact == "price_or_plan_rule":
            entry["pricing"] = {}
            entry["plan_rule"] = {}
    return plant


def test_the_agnes_3_0_entry_matches_the_real_pages(clean_install):
    assert problems(clean_install) == []


def test_the_shipped_entry_stays_hidden_until_the_unpublished_facts_exist(clean_install):
    entry = own_plan(load(clean_install))
    assert missing_facts(entry) == ["longest_clip", "prompt_limit"]
    assert choice_shown(entry) is False


def test_a_complete_own_plan_entry_turns_the_choice_on(clean_install):
    entry = complete(own_plan(load(clean_install)))
    assert missing_facts(entry) == []
    assert choice_shown(entry) is True


@pytest.mark.parametrize("fact", FACTS)
def test_any_empty_field_keeps_the_choice_hidden(clean_install, fact):
    entry = complete(own_plan(load(clean_install)))
    _blank(fact)(entry)
    assert fact in missing_facts(entry)
    assert choice_shown(entry) is False


@pytest.mark.parametrize("fact", FACTS)
def test_a_fact_with_no_link_keeps_the_choice_hidden(clean_install, fact):
    entry = complete(own_plan(load(clean_install)))
    entry["sources"][fact] = None
    assert fact in missing_facts(entry)
    assert choice_shown(entry) is False


FAULTS = [
    # (the words the red answer must hold, the change planted in the real list entry)
    ("own-plan entry", lambda e: e.update(canonical_model_id="agnes-video-3.0")),
    ("longest clip", lambda e: e.update(duration_window_seconds=10)),
    ("prompt limit", lambda e: e.update(vendor_hard_cap_chars=20000)),
    ("sizes", lambda e: e.update(resolutions=["720P"])),
    ("picture inputs", lambda e: e.update(max_reference_images=5)),
    ("sound inputs", lambda e: e.update(max_reference_audios=1)),
    ("list price per second", lambda e: e["pricing"].update(usd_per_second={"1080P": 0.025})),
    ("price link", lambda e: e["pricing"].update(source_url="")),
    ("link of sizes", lambda e: e["sources"].update(sizes=None)),
    ("own-plan mark", lambda e: e.pop("own_plan")),
]


@pytest.mark.parametrize("words, plant", FAULTS, ids=[f[0] for f in FAULTS])
def test_a_planted_fault_turns_the_check_red(clean_install, words, plant):
    doc = load(clean_install)
    plant(own_plan(doc))
    clean_install.write_text(json.dumps(doc), encoding="utf-8")
    found = problems(clean_install)
    assert found and any(words in line for line in found), found


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
