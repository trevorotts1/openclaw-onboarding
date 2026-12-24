"""U16-AT34: a 100-slide speech has 100 units in flight together, and the old workers: 1 setting is gone."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

from harness import (SCRIPTS, BulkWriter, FakeWriters, Room, make_run, read_ledger,  # noqa: E402
                     script_only_lane, seed_outline_done, speech)
from runner import unit_api  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.writer_client import load_providers  # noqa: E402


def test_at34_100_slide_speech_has_100_units_in_flight_together(tmp_path):
    run_dir = make_run(tmp_path, count=100, asked=["speech"], minutes=90)
    seed_outline_done(run_dir)
    barrier = threading.Barrier(100, timeout=25)
    bulk = BulkWriter(bar=barrier)
    runner = Runner(run_dir, modules=[script_only_lane()], writers=FakeWriters(bulk=bulk),
                    provider_limit=500, safe_width=Room(200), money=0.0,
                    tick_seconds=0.01, idle_seconds=0.01, warn=lambda line: None)
    summary = runner.run()

    assert summary["state"] == "done"
    assert summary["units"] == 100 and summary["done"] == 100
    assert bulk.most_active == 100, "all 100 script units must be open at the same moment"
    assert len(bulk.calls) == 100
    files = sorted((run_dir / "speech").glob("slide-*.txt"))
    assert len(files) == 100 and all(f.stat().st_size > 0 for f in files)

    lines = read_ledger(run_dir)
    started = [i for i, line in enumerate(lines)
               if line["event"] == "started" and line["unit"].startswith("script/slide-")]
    done = [i for i, line in enumerate(lines)
            if line["event"] == "done" and line["unit"].startswith("script/slide-")]
    assert len(started) == 100 and len(done) == 100
    assert max(started) < min(done), "all 100 units were started before the first one finished"
    for line in lines:
        if line["event"] in ("started", "done") and line["unit"].startswith("script/"):
            assert line["unit"].startswith("script/slide-") and line["lane"] == "speech"
    assert json_units(run_dir)["script/slide-100"]["state"] == "done"


def json_units(run_dir):
    import json
    return json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]


def test_at34_the_old_workers_one_setting_is_gone(tmp_path):
    source = (SCRIPTS / "runner" / "lanes" / "speech.py").read_text(encoding="utf-8")
    assert "workers" not in source.lower(), "the lane must carry no workers: 1 width setting"
    run_dir = make_run(tmp_path, count=100, asked=["speech"], minutes=90)
    units = speech.units(run_dir, ["speech"])
    script_units = [u for u in units if u.name.startswith("script/")]
    assert len(script_units) == 100
    assert all(u.kind == "bulk" and u.lane == "speech" and u.at_once is None for u in script_units)
    assert [u.name for u in script_units] == ["script/slide-%03d" % n for n in range(1, 101)]
    assert all(u.makes == "speech/slide-%03d.txt" % n for n, u in enumerate(script_units, start=1))
    assert all(u.needs == ("plan/outline",) for u in script_units)
    voice_units = [u for u in units if u.name.startswith("voice/")]
    assert len(voice_units) == 100 and all(callable(u.at_once) for u in voice_units)

    bars = unit_api.bars({u.name: {"state": "done"} for u in script_units})
    assert bars == [{"label": "Speech", "done": 100, "total": 100}]

    providers = load_providers(SCRIPTS / "presentation_job" / "providers.yaml")
    assert providers["writer"]["start_width"] == 100
    assert providers["fish"]["max_inflight"] == 5
    assert providers["fish"]["max_inflight"] != 1


def test_at34_the_lane_is_not_asked_when_neither_speech_nor_video_is_chosen(tmp_path):
    run_dir = make_run(tmp_path, count=12, asked=["deck"])
    assert speech.units(run_dir, ["deck"]) == []
    assert speech.units(run_dir, []) == []
    video = speech.units(run_dir, ["deck", "video"])
    assert any(u.name == "script/slide-001" for u in video)
    assert any(u.name == "voice/slide-012" for u in video)
