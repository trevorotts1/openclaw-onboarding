#!/usr/bin/env python3
"""U22: the progress block - one block, the same in all four places.

Free: every test runs on the fake clock and the fake KIE on this computer; nothing is spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u22.py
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
import json
import re
import sys
import urllib.request
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import ledger, planner, progress                          # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                # noqa: E402
from choice_card.intake_card import delivery_outbox as DO             # noqa: E402

#: The worked example in the spec (03, section 2): 60 s music video, 2 people, 2 places, 1 product.
MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
PROMPTS = ["prompt-face-01", "prompt-body-01", "prompt-face-02", "prompt-body-02",
           "prompt-place-01", "prompt-place-02", "prompt-product-01", "prompt-style-01",
           "prompt-clip-01", "prompt-clip-02"]
TEXTS = ["bible", "lyrics-01", "lyrics-02", "lyrics-03", "reference-plan"] + PROMPTS
LABELS = ("What went wrong:", "What to do:", "Getting back on track:")
#: A flat run: one text part and two clips, all counted parts.
FLAT = [{"id": "bible", "kind": "text", "note": "The story", "waits_for": []},
        {"id": "clip-01", "kind": "clip", "note": "Video piece 1", "waits_for": []},
        {"id": "clip-02", "kind": "clip", "note": "Video piece 2", "waits_for": []}]


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A scratch run root on this computer; HOME never looked at."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    return tmp_path / "openclaw" / "drama-runs"


def state_of(run_dir):
    return json.loads((Path(run_dir) / "STATE.json").read_text(encoding="utf-8"))


def items_of(run_dir):
    return {i["id"]: i for i in state_of(run_dir)["items"]}


def land_text(run, *names):
    """Write a text item and its look, as a writer wave and its checker would."""
    for name in names:
        run.move(name, "writing")
        run.land(name)
        run.beat([])
        run.land("check-" + name)
        run.beat([])
        run.beat([])


def finish(run, name):
    """Walk one item to done by the table's own moves, planting a task id where one is needed."""
    while run.items[name]["status"] != "done":
        item, status = run.items[name], run.items[name]["status"]
        if status == "todo":
            run.move(name, "writing")
        elif status in ("writing", "retry", "waiting_client"):
            run.move(name, "ready")
        elif status == "ready":
            if item["kind"] in ledger.KIE_KINDS:
                run.move(name, "sending")
                run.move(name, "sent", job={"task_id": "p-" + name, "twin": False, "sent_at": 0})
            else:
                run.move(name, "sending", "sent")
        elif status == "sent":
            run.move(name, "landed")
        elif status == "landed":
            run.move(name, "checked", "done")
        elif status == "checked":
            run.move(name, "done")
        elif status == "check_failed":
            run.move(name, "retry")
        else:
            raise AssertionError((name, status))


def kie_worker(kie):
    """Ready clips go to the fake KIE and stay there; nothing is ever landed."""
    def call(path, body=None):
        req = urllib.request.Request(kie.url + path,
                                     None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=10) as got:
            return json.loads(got.read())

    def work(run):
        for name, item in list(run.items.items()):
            if item["kind"] in ledger.KIE_KINDS:
                if item["status"] == "ready":
                    def post(n=name):
                        got = call("/api/v1/jobs/createTask", {"model": "fake", "input": {"item": n}})
                        return (got.get("data") or {}).get("taskId")
                    run.send(name, post)
                elif item["status"] == "sent":
                    for job in item["jobs"]:
                        call("/api/v1/jobs/recordInfo?taskId=" + job["task_id"])
        return False
    return work


def kie_state(kie, task_id):
    req = urllib.request.Request(kie.url + "/api/v1/jobs/recordInfo?taskId=" + task_id)
    with urllib.request.urlopen(req, timeout=10) as got:
        return (json.loads(got.read()).get("data") or {}).get("state")


def four_places(run_dir, now):
    """The block plus what all four places show at this one moment."""
    block = progress.read(run_dir, now=now)
    views = {p: progress.for_place(p, block) for p in progress.PLACES}
    assert views["mini_app"] == views["command_center"] == block
    for p in ("telegram", "terminal"):
        assert views[p] == progress.text(block)
        lines = views[p].splitlines()
        head = re.fullmatch(r"Your video: (\d+) of (\d+) parts done   (\[[#-]+\])", lines[0])
        assert head and (int(head.group(1)), int(head.group(2)), head.group(3)) == (
            block["done"], block["total"], block["bar"])
        assert len(head.group(3)) == progress.BAR_WIDTH + 2
        assert lines[-4 if block["stalled"] else -1] == block["next"]
        for step in block["steps"]:
            assert re.search(r"^%s\s+%s$" % (re.escape(step["name"]),
                                             re.escape(step["text"])), views[p], re.M), step
        for label in LABELS:
            assert (label in views[p]) == bool(block["stalled"]), (p, label)
    return block, views


def stall_fixture(root, monkeypatch, name="run"):
    """A flat run whose two clips are sent to a fake KIE that never answers; returns
    (clock, run_dir, fake KIE) with the engine already gone and the clips `sent`."""
    clock = FakeClock()
    run_dir = root / name
    run = ledger.start(run_dir, {"video": "music"}, FLAT, clock=clock.time)
    run.beat([])
    assert [run.items[n]["status"] for n in ("clip-01", "clip-02")] == ["ready", "ready"]
    kie = FakeKie(clock.time)
    kie.on("clip-", never=True)
    monkeypatch.setattr(ledger, "_workers", lambda: [kie_worker(kie)])
    told = ledger.engine(clock.time, clock.sleep)
    assert told[str(run_dir.resolve())]["total"] == 3
    assert [items_of(run_dir)[n]["status"] for n in ("clip-01", "clip-02")] == ["sent", "sent"]
    return clock, run_dir, kie


# ── R-PROG-1: one progress block, the same in every place ───────────────────

def test_r_prog_1_one_block_same_counts_in_all_four_places(root):
    clock = FakeClock()
    run_dir = root / "r1"
    run = planner.plan(run_dir, MUSIC, clock=clock.time)
    land_text(run, *TEXTS)
    block, _ = four_places(run_dir, clock.time())
    assert (block["done"], block["total"]) == (15, 44)
    assert block["title"] == "Your video: 15 of 44 parts done   [#######-------------]"
    assert {s["name"]: s["text"] for s in block["steps"]} == {
        "Story and words": "done", "Song": "waiting", "Pictures": "waiting",
        "Video": "waiting", "Lip sync check": "waiting on video",
        "Putting it together": "waiting"}
    assert block["next"] == "Nothing is needed from you right now."
    assert block["stalled"] is False and block["stall"] is None
    body = progress.text(block)
    assert "Story and words     done" in body                   # the step lines line up
    assert "Putting it together waiting" in body
    assert not any(label in body for label in LABELS)

    # Claude Code: printed when it changes; a client asking "status" always gets it
    assert progress.terminal_update(run_dir, now=clock.time()) == body
    assert progress.terminal_update(run_dir, now=clock.time()) == ""
    assert progress.terminal_update(run_dir, now=clock.time(), if_changed=False) == body

    # the run moves on: one picture and its look are done. Every place moves together.
    clock.sleep(10)
    finish(run, "face-01")
    finish(run, "check-face-01")
    block2, _ = four_places(run_dir, clock.time())
    assert (block2["done"], block2["total"]) == (17, 44)
    assert {s["name"]: s["text"] for s in block2["steps"]}["Pictures"] == "2 of 16"
    changed = progress.terminal_update(run_dir, now=clock.time())
    assert changed == progress.text(block2) and changed != body
    assert "Your video: 17 of 44 parts done   [########------------]" in changed

    # a song picked names the pick on its line (the spec's own wording)
    run.decision("song-choice", kind="approval", ask="Three songs. Which one?",
                 status="answered", answer="2")
    for name in ("song-01", "song-02", "timing-01", "timing-02", "timing-03", "voice-split",
                 "check-take-01", "check-take-02", "check-take-03"):
        finish(run, name)
    picked = progress.read(run_dir, now=clock.time())
    song = {s["name"]: s["text"] for s in picked["steps"]}["Song"]
    assert song == "done - you picked song 2"
    four_places(run_dir, clock.time())
    with pytest.raises(ValueError):
        progress.for_place("somewhere-else", picked)
    assert progress.for_place("mini-app", picked)["done"] == picked["done"]
    assert progress.for_place("command-center", picked)["done"] == picked["done"]


# ── R-PROG-2: after 5 quiet minutes the block says why, in three plain parts ─

def test_r_prog_2_a_six_minute_kie_stall_shows_the_three_plain_parts(root, monkeypatch):
    clock, run_dir, kie = stall_fixture(root, monkeypatch, "stalled")
    t_sent = clock.time()
    jobs = [items_of(run_dir)[n]["jobs"][0]["task_id"] for n in ("clip-01", "clip-02")]
    assert [kie_state(kie, j) for j in jobs] == ["generating", "generating"]

    before, _ = four_places(run_dir, t_sent)
    assert (before["done"], before["total"]) == (0, 3)
    assert before["stalled"] is False
    clock.sleep(299)                                            # 4 min 59 s: not yet
    waiting = progress.read(run_dir, now=clock.time())
    assert waiting["stalled"] is False
    assert not any(label in progress.text(waiting) for label in LABELS)

    clock.sleep(61)                                             # 6 minutes: the block changes
    after, views = four_places(run_dir, clock.time())
    assert after["stalled"] is True
    assert after["stall"] == {
        "what_went_wrong": "The video maker is busy, so 2 clips are taking longer.",
        "what_to_do": "You do not need to do anything.",
        "getting_back_on_track": "We keep checking, and your video carries on by itself."}
    body = progress.text(after)
    assert body != progress.text(before)
    assert "What went wrong: The video maker is busy, so 2 clips are taking longer." in body
    assert "What to do: You do not need to do anything." in body
    assert "Getting back on track: We keep checking, and your video carries on by itself." in body
    assert views["mini_app"]["stall"] == views["command_center"]["stall"] == after["stall"]
    assert [kie_state(kie, j) for j in jobs] == ["generating", "generating"]
    kie.close()

    # a finished run is never called stalled, however long it has been quiet
    clock.sleep(600)
    run = ledger.Ledger(run_dir, clock.time)
    for name in list(run.items):
        finish(run, name)
    done = progress.read(run_dir, now=clock.time())
    assert (done["done"], done["total"]) == (3, 3)
    assert done["stalled"] is False and done["stall"] is None
    assert not any(label in progress.text(done) for label in LABELS)


def test_stall_says_waiting_for_the_client_when_a_question_is_open(root):
    clock = FakeClock()
    run_dir = root / "asked"
    run = ledger.start(run_dir, {"video": "music"}, FLAT[:1], clock=clock.time)
    run.decision("song-choice", kind="approval", ask="Three songs. Which one?", status="open")
    clock.sleep(301)
    block, views = four_places(run_dir, clock.time())
    assert block["stalled"] is True
    assert block["stall"]["what_went_wrong"] == "We are waiting for your answer: Three songs. Which one?"
    assert block["stall"]["what_to_do"] and block["stall"]["getting_back_on_track"]
    assert "video maker" not in progress.text(block).lower()
    assert views["telegram"].count("What went wrong:") == 1


# ── T04-25: four places, Telegram once a minute, three parts after 5 stalled minutes ─

def test_t04_25_same_counts_telegram_edit_cap_and_stalled_labels(root, monkeypatch):
    clock, run_dir, kie = stall_fixture(root, monkeypatch, "t04")
    T = clock.time()
    DO.save_origin(run_dir, DO.origin_record(channel="telegram", conversation_id="4242",
                                             account_id="acct-1", thread_id=""))
    calls = []

    def fake(argv):
        calls.append((clock.time(), list(argv)))
        return {"ok": True, "message_id": "m-1"}

    def at(delta):
        clock.now = T + delta

    def message_of(argv):
        return argv[argv.index("--message") + 1]

    # T: the first message goes out; all four places show 0 of 3
    b0, _ = four_places(run_dir, clock.time())
    assert (b0["done"], b0["total"]) == (0, 3) and b0["stalled"] is False
    assert progress.telegram_update(run_dir, now=clock.time(), runner=fake)["action"] == "sent"
    assert len(calls) == 1 and calls[0][1][:3] == ["openclaw", "message", "send"]
    assert "--message-id" not in calls[0][1]
    assert message_of(calls[0][1]) == progress.text(b0)

    # T+10: one part finishes. The block changes; the message is not edited yet.
    at(10)
    run = ledger.Ledger(run_dir, clock.time)
    run.move("bible", "writing")
    run.land("bible")
    run.move("bible", "checked", "done")
    b1, _ = four_places(run_dir, T + 10)
    assert (b1["done"], b1["total"]) == (1, 3)
    assert progress.telegram_update(run_dir, now=T + 10, runner=fake)["action"] == "throttled"
    assert len(calls) == 1

    # T+59: still inside the minute. T+60: the same message is edited in place.
    at(59)
    assert progress.telegram_update(run_dir, now=T + 59, runner=fake)["action"] == "throttled"
    assert len(calls) == 1
    at(60)
    assert progress.telegram_update(run_dir, now=T + 60, runner=fake)["action"] == "edited"
    assert len(calls) == 2
    assert calls[1][1][:3] == ["openclaw", "message", "edit"]
    assert calls[1][1][calls[1][1].index("--message-id") + 1] == "m-1"
    assert message_of(calls[1][1]) == progress.text(b1)
    assert calls[1][0] - calls[0][0] == 60

    # T+309: 4 min 59 s since the last move (T+10). No stall; nothing to edit.
    at(309)
    b2, _ = four_places(run_dir, T + 309)
    assert (b2["done"], b2["total"]) == (1, 3) and b2["stalled"] is False
    assert progress.telegram_update(run_dir, now=T + 309, runner=fake)["action"] == "unchanged"
    assert len(calls) == 2

    # T+310: 5 quiet minutes. The block changes and shows all three labelled parts everywhere.
    at(310)
    b3, views3 = four_places(run_dir, T + 310)
    assert b3["stalled"] is True
    body3 = progress.text(b3)
    for label in LABELS:
        assert label in body3
        assert label in views3["telegram"] and label in views3["terminal"]
    assert views3["mini_app"]["stalled"] and views3["command_center"]["stalled"]
    assert progress.telegram_update(run_dir, now=T + 310, runner=fake)["action"] == "edited"
    assert len(calls) == 3
    assert calls[2][1][:3] == ["openclaw", "message", "edit"]
    assert calls[2][1][calls[2][1].index("--message-id") + 1] == "m-1"
    assert message_of(calls[2][1]) == body3

    # T+370: 6 minutes stalled on the fake KIE; same block, same message, no new edit.
    at(370)
    b4, _ = four_places(run_dir, T + 370)
    assert b4["stalled"] is True and progress.text(b4) == body3
    assert progress.telegram_update(run_dir, now=T + 370, runner=fake)["action"] == "unchanged"
    assert len(calls) == 3
    assert [c[1][:3] for c in calls].count(["openclaw", "message", "edit"]) == 2
    assert calls[2][0] - calls[1][0] == 250 >= progress.EDIT_EVERY_S
    kie.close()

    # a run that is not on Telegram is skipped, never sent on a guessed channel
    other = root / "studio"
    run2 = ledger.start(other, {"video": "music"}, FLAT[:1], clock=clock.time)
    assert run2.items["bible"]["status"] == "todo"
    assert progress.telegram_update(other, now=clock.time(), runner=fake)["action"] == "skipped"
    assert len(calls) == 3


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
