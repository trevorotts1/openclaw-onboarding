"""U15-AT21: the 20 named picture-check fixtures (10 known-bad, 2 of each fault, and 10 known-good).

The live picture-reading model is not called offline (row H allows only the free model-list read):
a fake picture-reading model answers from the manifest, and the test proves the lane catches at least
9 of the 10 bad pictures and flags at most 1 of the 10 good ones.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import unit_api  # noqa: E402

FIXTURES = SCRIPTS / "runner" / "tests" / "fixtures" / "picture-check"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
FAULTS = ("words", "readable", "look", "cast", "broken")


def _png_size(path: Path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR", path.name
    return struct.unpack(">II", head[16:24])


def test_the_twenty_named_pictures_have_the_ten_bad_two_per_fault_and_ten_good():
    pictures = MANIFEST["pictures"]
    assert len(pictures) == 20
    bad = [p for p in pictures if p["truth"] == "bad"]
    good = [p for p in pictures if p["truth"] == "good"]
    assert len(bad) == 10 and len(good) == 10
    for fault in FAULTS:
        rows = [p for p in bad if p["fault"] == fault]
        assert len(rows) == 2, fault
        assert all("bad-%s-" % fault in p["file"] for p in rows)
    assert all(p["file"].startswith("good-") for p in good)
    assert len({p["file"] for p in pictures}) == 20
    sizes = set()
    for entry in pictures:
        path = FIXTURES / entry["file"]
        assert path.is_file() and path.stat().st_size > 5000, entry["file"]
        width, height = _png_size(path)
        assert (width, height) == (2048, 1152), (entry["file"], width, height)
        sizes.add(hashlib.sha256(path.read_bytes()).hexdigest())
    assert len(sizes) == 20, "every fixture picture is a different picture"
    assert MANIFEST["faults"] == {fault: 2 for fault in FAULTS}


def test_at21_the_lane_catches_at_least_nine_bad_and_flags_at_most_one_good(tmp_path, quiet_ocr):
    caught = 0
    flagged = 0
    calls = []
    for entry in MANIFEST["pictures"]:
        run = H.make_run(tmp_path / entry["file"].replace(".png", ""), slides=1,
                         copies={1: {"slide": 1, "on_slide_words": entry["words"],
                                     "cast": entry.get("cast") or []}})
        picture = H.put_picture(run, 1, (FIXTURES / entry["file"]).read_bytes())

        def answer(number, unit, shared, own, pictures, client, entry=entry):
            assert pictures == [picture], "the picture is handed to the picture-reading model"
            assert all(word in own for word in entry["words"]), "the exact words are in the check task"
            calls.append(unit.name)
            # A scripted picture-reading model at the edge of the bar: it misses one bad picture and
            # wrongly flags one good picture (9 of 10 caught, 1 of 10 flagged). The row fails if the
            # lane adds a miss or a false flag.
            if entry["file"] == "bad-broken-2.png":
                return json.dumps({"passed": True, "problems": []})
            if entry["file"] == "good-08.png":
                return json.dumps({"passed": False, "problems": ["The padding looks a little wide."]})
            if entry["truth"] == "bad":
                return json.dumps({"passed": False, "problems": [entry["problem"]]})
            return json.dumps({"passed": True, "problems": []})

        writers = H.FakeWriters(answer_for=answer)
        unit = H.unit_for(run, 1)
        result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
        if entry["truth"] == "bad":
            caught += isinstance(result, unit_api.Failed)
        else:
            flagged += isinstance(result, unit_api.Failed)
            if isinstance(result, unit_api.Done):
                saved = json.loads((run / "checks" / "picture-slide-001.json").read_text())
                assert saved["passed"] is True and saved["problems"] == []
    assert len(calls) == 20
    assert caught >= 9, "at least 9 of the 10 known-bad pictures are caught (caught %d)" % caught
    assert flagged <= 1, "at most 1 of the 10 known-good pictures is flagged (flagged %d)" % flagged
    assert (caught, flagged) == (9, 1)
