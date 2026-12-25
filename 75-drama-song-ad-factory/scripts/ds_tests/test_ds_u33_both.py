#!/usr/bin/env python3
"""U33, question 11 answered with Both: two finished videos, a tall one and a wide one.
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
import functools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILL / "scripts" / "core"), str(Path(__file__).resolve().parent)]

import test_ds_u33 as u33                                                       # noqa: E402
import test_ds_u39 as u39                                                       # noqa: E402
from engine import decisions, eyes, planner                                     # noqa: E402
from test_ds_u38 import needs_ffmpeg                                            # noqa: E402

TALL, WIDE = "9:16", "16:9"
SIZES = {TALL: (72, 128), WIDE: (128, 72)}


@functools.lru_cache(maxsize=None)
def shaped_clip(length, shape):
    """A real clip with sound of this length and shape: the tall ones are red, the wide ones blue."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "clip.mp4"
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=24" % (
                {TALL: "red", WIDE: "blue"}[shape], *SIZES[shape]),
            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "%g" % length, "-pix_fmt", "yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(file)], check=True)
        return file.read_bytes()


class ShapeKie(u39.WholeKie):
    """The whole-engine fake provider, whose clips have the shape and the length they were asked for."""

    def answer(self, method, path, body):
        if path.startswith("/files/") and path.endswith(".mp4"):
            asks = self.jobs[path.split("/")[2]]["input"]
            return 200, shaped_clip(float(asks["duration"]), asks["aspect_ratio"])
        return super().answer(method, path, body)


def size(file):
    seen = eyes._probe(file)
    return seen["width"], seen["height"]


@pytest.fixture
def whole(tmp_path, monkeypatch):
    """Whole runs on ledger.engine() with every real part; only KIE and the writing model are fakes."""
    made, plan = [], planner.plan
    monkeypatch.setattr(u39, "WholeKie", ShapeKie)

    def build(tv=False, **order):
        folder = tmp_path / ("whole-%d" % len(made))
        folder.mkdir()
        with monkeypatch.context() as patch:
            patch.setattr(planner, "plan", lambda where, asked, clock: plan(where, dict(asked, **order), clock))
            made.append(u39.WholeRun(folder, monkeypatch, tv))
        return made[-1]

    yield build
    for one in made:
        one.close()


def finish(run):
    end = run.engine()
    if end.decisions.get("song-choice", {}).get("status") == "open":
        assert decisions.answer(run.folder, "song-choice", "Song 1", "chat", run.clock.time)["saved"]
        end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    return end


def clips_sent(run):
    return [s["input"] for s in run.kie.sends if s["model"] in (u33.STANDARD, u33.PRIME)]


@needs_ffmpeg
@pytest.mark.parametrize("tv", [False, True], ids=["song video", "tv drama"])
def test_both_1_an_order_with_both_is_a_tall_and_a_wide_finished_video(whole, tv):
    run = whole(tv, shape="both", deliverables=["The video", "A copy with captions"])
    end = finish(run)
    there = {p.name: size(p) for p in (run.folder / "delivery").iterdir()}
    print(there, [(a["aspect_ratio"], a["duration"]) for a in clips_sent(run)])
    assert sorted(there.values()) == sorted([SIZES[TALL], SIZES[WIDE]] * 2)
