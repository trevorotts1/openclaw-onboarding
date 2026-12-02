#!/usr/bin/env python3
"""S75-018 (audit row X06 via U-R02 R2): the reason a take was WITHHELD for a
pending bounded review must reach the client-facing message.

The review block ``run_takes`` builds is the only record of why a take was not
delivered. Until this unit it died at the ``one_variant`` wrapper -- zero
production reads. This test stubs ``run_takes`` to withhold a take on a review
requirement with a KNOWN reason and proves the client message names it. It
FAILS pre-fix, when the key never leaves the wrapper.

Run: python3 -m pytest -q 75-drama-song-ad-factory/scripts/core/song_choices/test_s75_018_review_reason.py
No provider, no ffmpeg, no spend: run_takes is stubbed and nothing is written.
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
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for sub in ("", "intake_preflight"):
    sys.path.insert(0, os.path.join(CORE, sub))
from song_choices import song_choices as SC     # noqa: E402
from song_dispatch import song_dispatch as _SD  # noqa: E402

REASON = ("sung/spoken classifier confidence 0.400 is below 0.550: classifier "
          "uncertainty triggers remeasurement or ONE bounded independent "
          "review -- never a definite creative failure (spec 6.5)")
REVIEW = {"required": True, "satisfied": False, "kind": "independent_media_review",
          "check_id": "sung_spoken_classification", "confidence": 0.4,
          "source": "detector", "reason": REASON}


def _rcpt():
    return {"verdict": "FAIL",
            "gates": {"hook_placement": _SD._gate("FAIL", "hook lands late")},
            "required_gates": ["hook_placement"]}


def _withheld(reason=REASON, review_required=None):
    rv = dict(REVIEW)
    if reason is None:
        rv.pop("reason", None)
    else:
        rv["reason"] = reason
    return {"delivered": None, "verdict": "FAIL", "receipts": [_rcpt()],
            "spent_cents": 0, "duration": 0, "submitted_digest": "digest",
            "review_required": review_required if review_required is not None else rv}


def _drive(monkeypatch, stub):
    monkeypatch.setattr(_SD, "run_takes", lambda *a, **k: stub)
    variant = {"id": "v1", "label": "WW-001 - A", "description": "faithful"}
    return SC.one_variant(1, variant, {"_style_id": None}, {},
                          lambda v, rq: {"take": {"audio_path": "x", "duration_s": 1.0}},
                          lambda t: {}, lambda v, t, rc: None, {}, "")


def test_withheld_take_reason_reaches_client_message(monkeypatch):
    result = _drive(monkeypatch, _withheld())
    # the reason leaves the wrapper ...
    assert result["review_required"]["reason"] == REASON
    # ... and reaches the client-facing text
    msg = SC.failure_fork_message([result])
    # U1: the client reads one plain sentence, never the review's internal reason
    assert "I held this one back for a closer look" in msg
    assert REASON not in msg and "bounded review" not in msg


def test_missing_reason_uses_module_fallback(monkeypatch):
    result = _drive(monkeypatch, _withheld(reason=None))
    msg = SC.failure_fork_message([result])
    assert "I held this one back for a closer look" in msg
    assert "low-confidence" not in msg


def test_satisfied_review_names_no_reason(monkeypatch):
    result = _drive(monkeypatch, _withheld(review_required=dict(REVIEW, satisfied=True)))
    msg = SC.failure_fork_message([result])
    assert REASON not in msg


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
