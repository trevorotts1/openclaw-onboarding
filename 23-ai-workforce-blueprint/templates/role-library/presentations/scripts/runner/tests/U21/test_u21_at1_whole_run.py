"""U21-AT1: a run is done only when every chosen lane has every unit done and a delivery receipt."""
import collections
import json
import threading

import pytest

from u21_harness import SEVEN, Outside, Run, RunFolder, deliver, install_tools


@pytest.fixture
def world(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    run = Run(tmp_path, SEVEN)
    run.outside = Outside(tmp_path, monkeypatch)
    run.at_done = []
    real = RunFolder.update

    def update(folder, **changes):
        if changes.get("state") == "done":   # what the ledger and the folder say at the very moment of "done"
            run.at_done.append(({n: u["state"] for n, u in folder.ledger.units.items()},
                                {p.name for p in (run.dir / "delivery").glob("*-receipt.json")}))
        real(folder, **changes)
    monkeypatch.setattr(RunFolder, "update", update)
    return run


def assert_all_done(run):
    assert run.state() == "done" and len(run.at_done) == 1
    states, receipts = run.at_done[0]
    assert set(states.values()) == {"done"}
    assert receipts == {"%s-receipt.json" % lane for lane in SEVEN}
    assert {unit["lane"] for unit in run.units().values()} == set(SEVEN) | {"plan", "bundle"}
    for lane in SEVEN:
        assert {name for name in run.units() if name == "receipt/" + lane}
        receipt = run.receipt(lane)
        assert receipt["lane"] == lane and receipt["files"]
        for item in receipt["files"]:
            assert (run.dir / item["file"]).stat().st_size == item["bytes"] > 0
            assert [s for s in receipt["sent"] if s["file"] == item["file"] and s["to"] == "chat"]


def test_u21_at1_seven_lanes_end_done_with_a_receipt_each(world):
    world.start().finish()
    assert_all_done(world)
    assert world.redos() == []
    files = [item["file"] for lane in SEVEN for item in world.receipt(lane)["files"]]
    assert len(world.outside.chat) == len(files) == len(set(files))   # each file went to chat once
    assert "deck-WEBINAR.mp4" not in [name for name, _data in world.outside.library.values()]
    assert [s["id"] for s in world.receipt("video")["sent"] if s["to"] == "media_library"] == ["vid-1"]


@pytest.mark.parametrize("unit, file", [
    ("clip/slide-002", "clips/slide-002.mp4"),            # a middle piece of the last lane
    ("workbook/pdf", "extras/workbook.pdf"),              # a file whose lane was already handed over
    ("pdf/deck", "delivery/deck.pdf"),
])
def test_u21_at1_a_file_removed_by_hand_is_built_again_before_done(world, unit, file):
    """The join is held, so the run is one step from the end. One finished file is removed by hand."""
    join, rebuild = threading.Event(), threading.Event()
    made = world.good

    def held(name, given):
        if name == "join/deck":
            assert join.wait(60)
        if name == unit and world.made[name] == 2:
            assert rebuild.wait(60)
        return made(name, given)
    world.good = held
    if unit == "pdf/deck":   # this one is made by the real unit, so it is held in front of it
        real_work = world.work

        def work(given, real=None):
            if given.unit.name == unit and world.made.get(unit) == 1:
                assert rebuild.wait(60)
            return real_work(given, real)
        world.work = work
    world.start()
    world.wait(lambda: unit in world.units() and all(
        u["state"] == "done" for name, u in world.units().items()
        if name not in ("join/deck", "upload/video", "receipt/video")))
    (world.dir / file).unlink()
    world.wait(lambda: world.units()[unit]["state"] == "started")
    join.set()                                            # everything else may finish now
    world.wait(lambda: all(u["state"] == "done" for name, u in world.units().items()
                           if name != unit and not (unit.startswith("clip/") and name in (
                               "join/deck", "upload/video", "receipt/video"))))
    assert world.state() == "working" and world.at_done == []
    rebuild.set()
    world.finish()
    assert_all_done(world)
    assert (world.dir / file).stat().st_size > 0
    assert len(world.lines("done", unit)) == 2
    assert "its file is gone" in [line.get("reason") for line in world.lines("ready", unit)]


def test_u21_nothing_is_sent_twice_after_a_restart(world, monkeypatch):
    """The runner stops half way through the hand-over, twice, and starts again on the same folder."""
    sent = collections.Counter()
    for stop_after in (2, 5):
        real = world.outside.send_to_chat

        def send(given, path, words, real=real, stop_after=stop_after):
            if sum(sent.values()) >= stop_after:
                world.runner.stop()
                raise RuntimeError("the runner is stopping")
            sent[path.name] += 1
            return real(given, path, words)
        monkeypatch.setattr(deliver, "send_to_chat", send)
        world.start().thread.join(60)
        assert not world.thread.is_alive() and world.state() != "done"
    monkeypatch.setattr(deliver, "send_to_chat", lambda given, path, words: sent.update([path.name]) or "msg-9")
    world.start().finish()
    assert set(sent.values()) == {1}
    names = collections.Counter(name for name, _data in world.outside.library.values())
    assert set(names.values()) == {1}


def test_u21_a_receipt_that_was_saved_but_not_written_down_sends_nothing(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("infographic",)).start().finish()
    assert outside.chat == ["infographic.png"]
    ledger = run.dir / "ledger.jsonl"                     # the stop came after the receipt and before its line
    kept = [line for line in ledger.read_text().splitlines()
            if not ('"receipt/infographic"' in line and '"done"' in line)]
    ledger.write_text("\n".join(kept) + "\n")
    data = json.loads((run.dir / "RUN.json").read_text())
    (run.dir / "RUN.json").write_text(json.dumps(dict(data, state="working")))
    run.start().finish()
    assert outside.chat == ["infographic.png"] and len(outside.library) == 1
