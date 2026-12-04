"""client_constraints: the prompts are held to the client's recorded corrections.

Neutral fixture names only ("Example Brand Co", "Lead"). No network, no key."""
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
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from client_constraints import client_constraints as CC  # noqa: E402

LOOK = "High-end cinematic CGI animation, never photoreal live-action."
RULES = {
    "max_clips_per_location": {"loc_car": 1},
    "forbidden_people": ["daughter", "son"],
    "forbidden_terms": ["doorway", "doubt"],
    "required_identity_phrases": ["African American woman"],
    "expression_rules": ["lips together whenever Lead is in frame, no large smile"],
    "screens": {"5/start": "phone", "7/end": "laptop"},
}
BANNED = ["photoreal", "photo", "live-action"]


def prompt(shot="Lead sets a cup of tea in front of her mother.", screen=False, extra="",
           avoid="no extra people; no large smile; no laughing."):
    body = [LOOK,
            "Lead is a 50-year-old African American woman with mixed gray hair.",
            "Expression rules: lips together whenever Lead is in frame.",
            "Shot: " + shot + extra]
    if screen:
        body.append(CC.SCREEN_BLOCK)
    body.append("Negatives: " + avoid)
    return "\n\n".join(body)


def probs(text, **kw):
    kw.setdefault("look_block", LOOK)
    kw.setdefault("banned_words", BANNED)
    return CC.check_prompt(text, RULES, **kw)


def names(ps):
    return {(p["problem"], p.get("detail")) for p in ps}


def test_a_corrected_prompt_passes():
    assert probs(prompt()) == []
    assert probs(prompt(screen=True), screen="phone") == []


def test_forbidden_people_and_terms_are_refused_anywhere():
    for bad in ("Her daughter watches", "Lead stands in the doorway", "a flicker of doubt"):
        assert any(p["problem"] == "FORBIDDEN_TERM" for p in probs(prompt(extra=" " + bad)))
    assert not any(p["problem"] == "FORBIDDEN_TERM" for p in probs(prompt(extra=" a sonata plays")))
    assert ("FORBIDDEN_TERM", "daughter") in names(probs(prompt(avoid="no daughter")))


def test_missing_identity_phrase_and_expression_rule_are_refused():
    ps = probs(prompt().replace("African American woman", "woman"))
    assert ("REQUIRED_IDENTITY_MISSING", "African American woman") in names(ps)
    ps = probs(prompt().replace("lips together whenever Lead is in frame", "calm"))
    assert ("EXPRESSION_RULE_MISSING", "lips together whenever Lead is in frame") in names(ps)
    assert probs(prompt().replace("African American woman", "woman"), lead=False) == []


def test_expression_words_stand_only_on_the_avoid_line():
    for w in ("smile", "grin", "laugh", "teeth", "open mouth"):
        ps = probs(prompt(extra=" She will %s." % w))
        assert ("EXPRESSION_WORD_OUTSIDE_AVOID", w) in names(ps), w
    assert probs(prompt(avoid="no smile, no grin, no laugh, no teeth, no open mouth")) == []


def test_look_banned_words_outside_the_look_block_are_refused():
    ps = probs(prompt(extra=" shot as a photo"))
    assert ("LOOK_BANNED_WORD", "photo") in names(ps)
    assert not any(p["problem"] == "LOOK_BANNED_WORD" for p in probs(prompt()))   # photoreal is in the look block
    assert not any(p["problem"] == "LOOK_BANNED_WORD"
                   for p in probs(prompt(avoid="no photoreal skin")))             # a ban is not a use


def test_screen_prompts_need_the_exact_green_screen_block():
    assert ("SCREEN_SPEC_MISSING", "#00FF00") in names(probs(prompt(), screen="phone"))
    assert ("GREEN_SCREEN_IN_NON_SCREEN_PICTURE", None) in names(probs(prompt(screen=True)))


def test_location_limit():
    assert CC.check_locations({1: "loc_home", 3: "loc_car"}, RULES) == []
    ps = CC.check_locations({1: "loc_car", 2: "loc_home", 3: "loc_car"}, RULES)
    assert ps and ps[0]["problem"] == "LOCATION_OVER_LIMIT"


def test_check_prompts_aggregates_and_refuses_with_the_code():
    ok = [{"key": "k%d" % i, "text": prompt(), "clip": i, "location_id": "loc_%d" % i}
          for i in range(1, 4)]
    r = CC.check_prompts("unused", ok, RULES, banned_words=BANNED, look_block=LOOK)
    assert r["verdict"] == "PASS" and r["reason_code"] is None
    bad = ok + [{"key": "k9", "text": prompt(), "clip": 9, "location_id": "loc_car"},
                {"key": "k10", "text": prompt(), "clip": 10, "location_id": "loc_car"}]
    r = CC.check_prompts("unused", bad, RULES, banned_words=BANNED, look_block=LOOK)
    assert r["verdict"] == "FAIL" and r["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
    assert r["problems"][0]["problem"] == "LOCATION_OVER_LIMIT"


def test_rejected_old_style_prompts_fail_every_rule():
    old = ("Lead with caramel-colored skin, hair style and length from the approved reference "
           "photo. Her mother laughs. Her daughter watches from the doorway. She smiles.")
    got = names(probs(old))
    assert ("FORBIDDEN_TERM", "daughter") in got and ("FORBIDDEN_TERM", "doorway") in got
    assert ("REQUIRED_IDENTITY_MISSING", "African American woman") in got
    assert ("EXPRESSION_WORD_OUTSIDE_AVOID", "laugh") in got          # 'laughs' is the same breach
    assert ("EXPRESSION_WORD_OUTSIDE_AVOID", "smile") in got          # 'smiles' too
    assert ("LOOK_BANNED_WORD", "photo") in got


def test_expression_rule_split_sends_bans_to_the_avoid_line():
    pos, neg = CC.split_expression_rules(RULES["expression_rules"])
    assert pos == ["lips together whenever Lead is in frame"] and neg == ["no large smile"]


def test_load_and_validate(tmp_path):
    assert CC.load(tmp_path) is None
    (tmp_path / "control").mkdir()
    f = tmp_path / CC.RELPATH
    f.write_text(json.dumps(RULES))
    assert CC.load(tmp_path)["max_clips_per_location"] == {"loc_car": 1}
    f.write_text("{not json")
    with pytest.raises(CC.ConstraintError) as e:
        CC.load(tmp_path)
    assert e.value.code == "CLIENT_CONSTRAINTS_UNREADABLE"
    f.write_text(json.dumps({"forbidden_terms": "doorway", "extra": 1, "screens": {"5/start": "tv"}}))
    with pytest.raises(CC.ConstraintError) as e:
        CC.load(tmp_path)
    assert e.value.code == "CLIENT_CONSTRAINTS_INVALID"
    assert {"BAD_LIST:forbidden_terms", "UNKNOWN_KEY:extra", "BAD_MAP:screens"} <= \
        set(e.value.problems or CC.validate(json.loads(f.read_text())))


def test_gate_zero(tmp_path):
    assert CC.gate_zero(None, "x") is None
    assert CC.gate_zero(tmp_path, "daughter") is None            # no file: no constraints
    (tmp_path / "control").mkdir()
    (tmp_path / CC.RELPATH).write_text(json.dumps(RULES))
    r = CC.gate_zero(tmp_path, prompt(extra=" Her son waits."), {"logical_key": "keyframe-seg-1-end"})
    assert r["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
    assert CC.gate_zero(tmp_path, prompt(), {"logical_key": "keyframe-seg-1-end"}) is None
