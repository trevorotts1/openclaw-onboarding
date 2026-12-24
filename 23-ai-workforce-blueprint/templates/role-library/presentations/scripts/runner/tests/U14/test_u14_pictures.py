"""U14 pictures: AT17, AT18, AT19, AT20, AT63, AT71, AT73, and the pay-once, price and plain-words rules.

The pacing rows run in real time (about 70 and 50 seconds). The long waits run on a fast clock.
"""
import ast
import json
import re
import subprocess
import sys
import time
import types
import urllib.error
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import u14_fakes as f  # noqa: E402
from u14_fakes import BANANA, FLARE, SUNBURST, bd, governor, pictures  # noqa: E402
from runner import money  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402

S75 = f.REPO / "75-drama-song-ad-factory" / "scripts" / "core" / "load_governor"
APP = f.SCRIPTS.parent / "intake" / "interview-app"
SLIDE_1 = "picture/slide-001"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """An isolated computer with a live model list. `box(kie, times)` plugs in the fake KIE and the clock."""
    f.isolate(monkeypatch, tmp_path)
    f.live_list(monkeypatch, tmp_path)

    def plug(kie, times=60):
        pictures.choose_makers(tmp_path)    # the first read starts Skill 74 programs; do it before the fast clock
        f.fast_clock(monkeypatch, times)
        return f.plug_in(monkeypatch, kie)
    return plug


# --- AT17 and AT19: the pace and the looks, in real time ----------------------------------------------

@pytest.fixture(scope="module")
def hundred(tmp_path_factory):
    """One real-time run of 100 slides against a KIE that needs 20 seconds for each picture."""
    tmp_path = tmp_path_factory.mktemp("hundred")
    with pytest.MonkeyPatch.context() as patch:
        f.isolate(patch, tmp_path)
        f.live_list(patch, tmp_path)
        kie = f.plug_in(patch, f.FakeKie(finish=20.0))
        run = f.make_deck(tmp_path / "run", 100)
        f.run_deck(run)
    return run, kie


def test_at17_100_starts_take_40_to_55_seconds_and_never_pass_20_in_10_seconds(hundred):
    run, kie = hundred
    times = sorted(job.t for job in kie.starts())
    assert len(times) == 100
    assert 40.0 <= times[-1] - times[0] <= 55.0, times[-1] - times[0]
    assert f.worst_window(times) <= 20
    assert len(f.ledger(run, event="done")) == 202    # outline, maker, 100 prompts and 100 pictures


def test_at19_every_picture_is_on_disk_within_30_seconds_of_its_start(hundred):
    run, kie = hundred
    looks = {}
    for t, task in kie.looks:
        looks.setdefault(task, []).append(t)
    for job in kie.starts():
        saved = (run / "renders" / ("slide-%03d.png" % job.slide)).stat().st_ctime    # the moment of the rename
        assert saved - job.t <= 30.0, (job.slide, saved - job.t)
        assert 4.5 <= looks[job.id][0] - job.t <= 7.0, "the first look is 5 seconds after the start"
        assert max(b - a for a, b in zip(looks[job.id], looks[job.id][1:])) <= 7.0, "then every 5 seconds"


OTHER_PROGRAM = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
import load_governor as LG
sent = []
def send():
    sent.append(time.time())
    time.sleep(0.4)
    return {"code": 200}
for _ in range(int(sys.argv[3])):
    LG.kie_request(send, "a Skill 75 picture", generation=True)
open(sys.argv[2], "w").write(json.dumps(sent))
"""


def test_at17_this_department_and_skill_75_share_the_20_and_both_get_pictures_out(tmp_path, monkeypatch):
    """A second real program, on Skill 75's own code, starts KIE jobs on the same key at the same time."""
    f.isolate(monkeypatch, tmp_path)
    f.live_list(monkeypatch, tmp_path)
    kie = f.plug_in(monkeypatch, f.FakeKie())
    run = f.make_deck(tmp_path / "run", 60)
    pictures.choose_makers(run)
    program, out = tmp_path / "other.py", tmp_path / "sent.json"
    program.write_text(OTHER_PROGRAM)
    other = subprocess.Popen([sys.executable, str(program), str(S75), str(out), "35"])
    try:
        f.run_deck(run)
        assert other.wait(60) == 0
    finally:
        other.kill()
    ours, theirs = [job.t for job in kie.starts()], json.loads(out.read_text())
    assert (len(ours), len(theirs)) == (60, 35)
    assert f.worst_window(sorted(ours + theirs)) <= 20
    first, last = max(min(ours), min(theirs)), min(max(ours), max(theirs))
    windows = int((last - first) // 10.25)
    assert windows >= 2
    for i in range(windows):
        start = first + 10.25 * i
        for name, times in (("this department", ours), ("Skill 75", theirs)):
            assert any(start <= t < start + 10.25 for t in times), "%s got nothing out in window %d" % (name, i)


# --- AT18: too many requests --------------------------------------------------------------------------

def test_at18_a_429_to_40_percent_of_starts_and_all_100_slides_end_done(tmp_path, box):
    kie = box(f.FakeKie(start=lambda n, job: (None, None, None, 429, {"body": 429})[n % 5]), times=50)
    run = f.make_deck(tmp_path / "run", 100)
    f.run_deck(run)
    refused = [job for job in kie.asked if not job.id]
    assert len(refused) >= 0.39 * len(kie.asked)
    assert sorted(job.slide for job in kie.starts()) == list(range(1, 101)), "each slide was taken once"
    assert not f.ledger(run, event="failed") and not f.questions(run)
    assert not f.ledger(run, event="possible_double_pay"), "a start KIE turned away closes its tag"
    assert len(f.ledger(run, event="provider_slow_down")) == len(refused)


# --- AT20 and AT71: which maker, which id, which fields -----------------------------------------------

PHOTO, LOGO, ME = "https://pics.example/product.jpg", "https://pics.example/logo.png", "https://pics.example/me.jpg"


@pytest.mark.parametrize("setting", [{"run": {"picture_model": BANANA}}, {"intake": {"picture_model": "banana"}},
                                     {"intake": {"intake": {"picture_model": "banana"}}}])
def test_at20_nano_banana_3_sends_its_id_and_image_input_and_no_prompt_passes_the_limit(tmp_path, box, setting):
    kie = box(f.FakeKie())
    run = f.make_deck(tmp_path / "run", 4, rows={2: {"reference_urls": [PHOTO]}}, long_slides=(4,), **setting)
    with f.running(run):
        f.wait_for(lambda: f.questions(run) and len(f.ledger(run, event="done")) == 9)
    assert sorted(job.slide for job in kie.starts()) == [1, 2, 3], "slide 4 is too long, so it was never sent"
    for job in kie.starts():
        assert job.model == BANANA
        assert len(job.body["input"]["prompt"]) <= 20000
        assert set(job.body["input"]) == {"prompt", "aspect_ratio", "resolution", "output_format"} | (
            {"image_input"} if job.slide == 2 else set())
        assert (job.body["input"]["aspect_ratio"], job.body["input"]["resolution"]) == ("16:9", "2K")
        assert job.body["input"]["output_format"] == "png"
    assert kie.starts(2)[0].body["input"]["image_input"] == [PHOTO]
    assert "too long" in f.questions(run)[0]["question"]


@pytest.mark.parametrize("pick, ids", [(None, SUNBURST), ("sunburst", SUNBURST), ("flare", FLARE)])
def test_at71_slides_are_high_2k_16_9_and_a_photo_picks_image_to_image(tmp_path, box, pick, ids):
    kie = box(f.FakeKie())
    run = f.make_deck(
        tmp_path / "run", 4, rows={2: {"reference_urls": [PHOTO]}},
        copies={3: {"cast": [{"role": "Host", "descriptor": "the speaker"}]}, 4: {"cast": []}},
        intake={"picture_model": pick, "people_in_pictures": "me", "deck_brief": {"IMAGE_LINKS": [ME]}})
    f.run_deck(run)
    sent = {job.slide: job for job in kie.starts()}
    for job in sent.values():
        fields = job.body["input"]
        assert (fields["quality"], fields["resolution"], fields["aspect_ratio"]) == ("high", "2K", "16:9")
    assert {n: job.model for n, job in sent.items()} == {1: ids[0], 2: ids[1], 3: ids[1], 4: ids[0]}
    assert sent[2].body["input"]["input_urls"] == [PHOTO]
    assert sent[3].body["input"]["input_urls"] == [ME]
    assert "input_urls" not in sent[1].body["input"] and "input_urls" not in sent[4].body["input"]


def test_at71_a_logo_goes_first_and_the_photos_stop_at_the_makers_limit(tmp_path, box):
    kie = box(f.FakeKie())
    photos = ["https://pics.example/%d.jpg" % n for n in range(15)]
    run = f.make_deck(tmp_path / "run", 2, rows={2: {"reference_urls": photos}},
                      run={"picture_model": BANANA}, intake={"brand": {"logo_image_path": LOGO}})
    f.run_deck(run)
    assert kie.starts(1)[0].body["input"]["image_input"] == [LOGO]
    assert kie.starts(2)[0].body["input"]["image_input"] == ([LOGO] + photos)[:14]


def test_at71_look_samples_are_medium_on_the_usual_maker_and_first_in_the_line(tmp_path, box, monkeypatch):
    kie = box(f.FakeKie())
    kinds, real = [], governor.acquire
    monkeypatch.setattr(governor, "acquire", lambda *a, **k: (kinds.append(k["kind"]), real(*a, **k))[1])
    run = f.make_deck(tmp_path / "run", 1, intake={"picture_model": "flare", "brand": {"logo_image_path": LOGO}})
    for n in (1, 2, 3):
        (run / "prompts" / ("look-%02d.txt" % n)).write_text(f.prompt("look", n, 3000))
    looks = types.SimpleNamespace(__name__="looks", units=lambda run_dir, asked: pictures.look_units(run_dir))
    f.run_deck(run, modules=[looks])
    assert sorted(job.slide for job in kie.starts()) == [1, 2, 3]
    assert {(job.model, job.body["input"]["quality"]) for job in kie.starts()} == {(SUNBURST[0], "medium")}
    assert kinds == ["look_sample"] * 3
    assert {line["lane"] for line in f.ledger(run)} == {"plan"}
    assert len(list((run / "renders").glob("look-*.png"))) == 3
    f.run_deck(run)
    assert kie.starts()[-1].model == FLARE[1], "the pick for the slides is not touched by the looks"


# --- AT63: a picture that never finishes --------------------------------------------------------------

def test_at63_a_silent_picture_is_sent_once_more_then_the_other_maker_makes_it(tmp_path, box):
    kie = box(f.FakeKie(credits=20, finish=lambda job: None if job.slide == 2 and job.model in SUNBURST else 20.0),
              times=100)
    run = f.make_deck(tmp_path / "run", 5)
    f.run_deck(run)
    stuck = kie.starts(2)
    assert [job.model for job in stuck] == [SUNBURST[0], SUNBURST[0], FLARE[0]]
    assert 600 <= stuck[1].t - stuck[0].t <= 660 and 600 <= stuck[2].t - stuck[1].t <= 660
    mine = f.ledger(run, "picture/slide-002")
    assert [line["task_id"] for line in mine if line["event"] in ("submitted", "resent")] == [job.id for job in stuck]
    assert [line["event"] for line in mine if line["event"] in ("submitted", "resent", "lost", "rung_up", "done")] == [
        "submitted", "resent", "lost", "rung_up", "submitted", "done"]
    assert f.picture(run, 2) == stuck[2].id
    assert all(len(kie.starts(n)) == 1 for n in (1, 3, 4, 5))
    price = pictures.choose_makers(run)["second"]["price"]
    assert price is None and mine[-1]["credits"] == 20, "no price for that maker is published, so KIE's own count is it"


def test_at63_when_the_second_start_finishes_first_its_picture_is_used_and_the_first_is_thrown_away(tmp_path, box):
    waits = {(2, 1): 700.0, (2, 2): 20.0, (1, 1): 1100.0, (1, 2): None}      # slide 1 keeps the run going past 700
    order = {}
    kie = box(f.FakeKie(finish=lambda job: waits[order[job.id]]), times=100)
    create = kie._create

    def numbered(body):
        reply = create(body)
        job = kie.starts()[-1]
        order.setdefault(job.id, (job.slide, len(kie.starts(job.slide))))
        return reply
    kie._create = numbered
    run = f.make_deck(tmp_path / "run", 2)
    f.run_deck(run)
    first, second = kie.starts(2)
    assert f.picture(run, 2) == second.id and first.id not in kie.fetched
    assert max(t for t, _ in kie.looks) > first.t + 700, "the first task did land while the run was still going"
    done = f.ledger(run, "picture/slide-002", "done")[0]
    assert done["credits"] == pytest.approx(2 * 19.27), "both starts are counted"


def test_at63_a_picture_no_maker_returns_asks_the_person_and_a_timer_never_pays_for_more(tmp_path, box):
    kie = box(f.FakeKie(finish=None), times=200)
    run = f.make_deck(tmp_path / "run", 1)
    with f.running(run):
        f.wait_for(lambda: f.questions(run))
        assert [job.model for job in kie.starts()] == [SUNBURST[0]] * 2 + [FLARE[0]] * 2
        question = f.questions(run)[0]
        assert (question["id"], question["recommended"]) == ("picture_fix", "A")
        f.answer(run, question, "picked_for_you", "A")
        f.wait_for(lambda: len(f.ledger(run, SLIDE_1, "decision_opened")) == 2)
        assert len(kie.starts()) == 4, "the timer's answer started nothing"
        f.answer(run, f.questions(run)[0], "answered", "A")
        f.wait_for(lambda: len(kie.starts()) == 5)
    assert f.ledger(run, SLIDE_1, "picked_for_you")


# --- AT73: no HappyWan --------------------------------------------------------------------------------

def test_at73_nothing_in_the_runner_names_happywan_and_the_plan_screen_does_not_offer_it():
    for path in sorted((f.SCRIPTS / "runner").rglob("*.py")):
        if "tests" not in path.parts:
            assert "happywan" not in path.read_text(encoding="utf-8").lower(), path.name
    screen = (APP / "pages" / "questions.json").read_text(encoding="utf-8")
    assert "happywan" not in screen.lower()
    assert "happywan" not in (APP / "pages" / "index.html").read_text(encoding="utf-8").lower()
    pick = [q for q in _dicts(json.loads(screen)) if q.get("id") == "picture_model"]
    assert [q["allowed_values"] for q in pick] == [["sunburst", "flare", "banana"]]
    assert set(pick[0]["allowed_values"]) == set(pictures.OTHER_MAKER), "every choice is one this lane can make"


def _dicts(node):
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    for item in node if isinstance(node, list) else ():
        yield from _dicts(item)


def test_the_pin_file_is_what_the_prompt_lane_reads_for_the_chosen_maker(tmp_path, box):
    from runner.lanes import prompts
    kie = box(f.FakeKie())
    run = f.make_deck(tmp_path / "run", 1, intake={"picture_model": "banana"})
    f.run_deck(run)
    pin = json.loads((run / "plan" / "picture_model.json").read_text())
    assert pin["first"]["text_to_image"] == BANANA and prompts.chosen_model(run) == BANANA
    assert [job.model for job in kie.starts()] == [BANANA]


def test_at73_a_run_that_names_happywan_uses_the_usual_maker_and_says_so(tmp_path, box):
    kie = box(f.FakeKie())
    run = f.make_deck(tmp_path / "run", 1, run={"picture_model": "happywan/video"})
    f.run_deck(run)
    assert [job.model for job in kie.asked] == [SUNBURST[0]]
    assert "not on offer" in json.loads((run / "plan" / "picture_model.json").read_text())["note"]


# --- pay once -----------------------------------------------------------------------------------------

def _left_behind(run, *lines):
    """What a runner that died leaves in the ledger for slide 1."""
    with RunFolder(run) as folder:
        for event, fields in lines:
            folder.ledger.send(event, "deck", SLIDE_1, rung=1, **fields)


def test_a_saved_task_id_is_asked_about_after_a_restart_and_nothing_is_paid_again(tmp_path, box):
    kie = box(f.FakeKie())
    kie.jobs["task-old"] = types.SimpleNamespace(id="task-old", t=time.time(), slide=1)
    run = f.make_deck(tmp_path / "run", 1)
    _left_behind(run, ("started", {}), ("submitting", {"tag": "a"}), ("submitted", {"tag": "a", "task_id": "task-old"}))
    f.run_deck(run)
    assert kie.asked == [] and f.picture(run, 1) == "task-old"


def test_a_start_that_was_never_answered_is_sent_once_more_and_written_down(tmp_path, box):
    kie = box(f.FakeKie())
    run = f.make_deck(tmp_path / "run", 1)
    _left_behind(run, ("started", {}), ("submitting", {"tag": "a"}))
    f.run_deck(run)
    assert len(kie.asked) == 1
    assert [line["tag"] for line in f.ledger(run, SLIDE_1, "possible_double_pay")] == ["a"]
    assert f.ledger(run, SLIDE_1, "done")[0]["credits"] == pytest.approx(2 * 19.27), "the lost start is counted"


def test_the_tag_is_on_disk_before_the_start_and_the_id_before_the_first_look(tmp_path, box):
    run = f.make_deck(tmp_path / "run", 1)
    seen = []
    kie = box(f.FakeKie(start=lambda n, job: seen.append(f.ledger(run, SLIDE_1)[-1]["event"])))
    real = kie._look
    kie._look = lambda task: (seen.append((f.ledger(run, SLIDE_1)[-1]["event"], task)), real(task))[1]
    f.run_deck(run)
    assert seen[:2] == ["submitting", ("submitted", "task-1")]


def test_a_service_that_cannot_be_reached_is_a_wait_and_not_a_failure(tmp_path, box):
    down = urllib.error.URLError(ConnectionRefusedError(61, "refused"))
    kie = box(f.FakeKie(start=lambda n, job: down if n <= 6 else None))
    run = f.make_deck(tmp_path / "run", 1)
    f.run_deck(run)
    assert [b.t - a.t >= 59 for a, b in zip(kie.asked, kie.asked[1:])] == [True] * 6, "once a minute"
    assert not f.ledger(run, SLIDE_1, "failed") and not f.ledger(run, SLIDE_1, "possible_double_pay")


def test_starts_kie_never_answers_are_written_as_maybe_paid_and_end_at_the_person(tmp_path, box):
    kie = box(f.FakeKie(start=lambda n, job: TimeoutError("timed out")), times=200)
    run = f.make_deck(tmp_path / "run", 1)
    with f.running(run):
        f.wait_for(lambda: f.questions(run))
    assert len(kie.asked) == 5, "one free wait, then the ladder's own tries"
    assert len(f.ledger(run, SLIDE_1, "possible_double_pay")) == 4


@pytest.mark.parametrize("code, name", [(402, "credits_out"), ({"body": 402}, "credits_out"), (401, "key_refused"),
                                        ({"body": 403}, "key_refused")])
def test_no_credits_or_a_refused_key_asks_the_person_and_the_other_slides_go_on(tmp_path, box, code, name):
    said = []
    kie = box(f.FakeKie(start=lambda n, job: code if job.slide == 2 and len(said) == 0 else None))
    run = f.make_deck(tmp_path / "run", 4)
    with f.running(run) as r:
        f.wait_for(lambda: f.questions(run) and len(f.ledger(run, event="done")) == 9)
        assert [q["id"] for q in f.questions(run)] == [name]
        said.append(1)
        f.answer(run, f.questions(run)[0], "answered", "A")
        f.wait_for(lambda: len(f.ledger(run, event="done")) == 10)
    assert len(kie.starts(2)) == 1 and not f.ledger(run, event="possible_double_pay")
    assert r.warnings == []


def test_no_key_on_the_computer_asks_for_one_and_sends_nothing(tmp_path, box, monkeypatch, capsys):
    kie = box(f.FakeKie())
    monkeypatch.delenv("KIE_API_KEY")
    run = f.make_deck(tmp_path / "run", 1)
    with f.running(run):
        f.wait_for(lambda: f.questions(run))
    assert f.questions(run)[0]["id"] == "key_refused" and kie.asked == []


def test_a_picture_kie_cannot_finish_or_that_has_the_wrong_shape_is_asked_for_again(tmp_path, box):
    order = {}
    kie = box(f.FakeKie(credits=7, finish=lambda job: "fail" if order.setdefault(job.id, len(order)) == 0 else 5.0,
                        size=lambda job: (1024, 1024) if order[job.id] == 1 else (2560, 1440)))
    run = f.make_deck(tmp_path / "run", 1)
    f.run_deck(run)
    assert f.picture(run, 1) == kie.starts()[2].id and len(kie.starts()) == 3
    assert [line["credits"] for line in f.ledger(run, SLIDE_1) if line["event"] in ("failed", "done")] == [7, 7, 7]


def test_a_download_that_does_not_get_through_is_fetched_again_and_never_paid_again(tmp_path, box):
    kie = box(f.FakeKie(download=lambda n, job: urllib.error.URLError("reset") if n < 4 else None))
    run = f.make_deck(tmp_path / "run", 1)
    f.run_deck(run)
    assert len(kie.asked) == 1 and len(kie.fetched) == 4
    assert [p.name for p in (run / "renders").iterdir()] == ["slide-001.png"], "no half pictures are left"


# --- a check sends a picture back (the seam for U15) --------------------------------------------------

def test_a_picture_sent_back_gets_the_reason_two_times_and_the_other_maker_the_third(tmp_path, box):
    kie = box(f.FakeKie())
    left = ["the headline is cut off", "the headline is too small", "two people have six fingers"]

    def check(given):
        if left:
            return Failed(left.pop(0), redo=SLIDE_1)
        return given.save("{}")
    lane = types.SimpleNamespace(__name__="check", AFTER=("plan/outline",), units=lambda run_dir, asked: [
        Unit("picture_check/slide-001", "deck", "local", "checks/picture-slide-001.json", check, needs=(SLIDE_1,))])
    run = f.make_deck(tmp_path / "run", 1, chars=19650)
    f.run_deck(run, lane)
    assert [job.model for job in kie.starts()] == [SUNBURST[0]] * 3 + [FLARE[0]]
    prompts = [job.body["input"]["prompt"] for job in kie.starts()]
    assert "PUT THIS RIGHT" not in prompts[0]
    assert prompts[1].endswith("PUT THIS RIGHT: the headline is cut off")
    assert prompts[2].endswith("PUT THIS RIGHT: the headline is too small")
    assert prompts[3].endswith("PUT THIS RIGHT: two people have six fingers")
    assert max(map(len, prompts)) <= 20000


# --- the list, the limits and the price are read, not typed -------------------------------------------

def test_the_live_price_of_one_picture_reaches_the_money_guards_reader(tmp_path, monkeypatch):
    f.isolate(monkeypatch, tmp_path)
    f.live_list(monkeypatch, tmp_path)
    last = tmp_path / "last.json"

    def price(kind="slide", **run):
        path = f.make_deck(tmp_path / ("run-%d" % len(list(tmp_path.glob("run-*")))), 1, run=run)
        return money.read_picture_price(pictures.price_reader(path, kind), last_path=last)
    assert price().per_picture == pytest.approx(19.27 * 0.005) and price().live
    assert price("look_sample").per_picture == pytest.approx(15.9 * 0.005)
    assert price(picture_model=BANANA).per_picture == pytest.approx(6 * 0.005), "from KIE's own text, at 2K"
    gone = price(picture_model=FLARE[0])
    assert not gone.live and gone.per_picture == pytest.approx(6 * 0.005), "no price today: the last one seen"
    per_picture = "GPT Image 2.6: 6 credits ($0.03) for 1 K, 10 credits ($0.05) for 2 K, and 16 credits ($0.08) for 4 K."
    f.live_list(monkeypatch, tmp_path, prices={FLARE[0]: per_picture, SUNBURST[0]: "11 credits per image"})
    assert price(picture_model=FLARE[0]).per_picture == pytest.approx(10 * 0.005)
    assert price().per_picture == pytest.approx(11 * 0.005)


def test_a_newer_id_on_the_live_list_is_used_and_a_pick_that_is_gone_falls_back_in_plain_words(tmp_path, monkeypatch):
    f.isolate(monkeypatch, tmp_path)
    new = "nano-banana-9"
    skill = f.live_list(monkeypatch, tmp_path, drop=(BANANA,), add=[{"model": new, "taskType": ["Text to Image"]}])
    assert skill.version_of(new) == [9]
    run = f.make_deck(tmp_path / "run", 1, intake={"picture_model": "banana"})
    chosen = pictures.choose_makers(run)
    assert chosen["first"]["text_to_image"] == SUNBURST[0], "an id that cannot take photos is not used"
    assert "usual one" in chosen["note"] and chosen["second"]["text_to_image"] == FLARE[0]
    both = {"model": new, "taskType": ["Text to Image", "Image to Image"]}
    form = {"paths": {"/api/v1/jobs/createTask": {"post": {"requestBody": {"content": {"application/json": {"schema": {
        "properties": {"input": {"properties": {
            "prompt": {"type": "string", "maxLength": 20000},
            "image_input": {"type": "array", "maxItems": 3, "items": {"type": "string"}}}}}}}}}}}}}
    f.live_list(monkeypatch, tmp_path, drop=(BANANA,), add=[both], schemas={new: form})
    monkeypatch.setattr(bd.KPE, "check", lambda model, text: {"max": 20000})
    chosen = pictures.choose_makers(run)
    assert (chosen["first"]["text_to_image"], chosen["first"]["most_photos"], chosen["note"]) == (new, 3, "")


def test_with_no_live_list_the_run_still_starts_on_the_list_skill_74_ships_with(tmp_path, monkeypatch):
    """The real Skill 74, unpatched, with no key and no network."""
    f.isolate(monkeypatch, tmp_path)
    monkeypatch.delenv("KIE_API_KEY")
    chosen = pictures.choose_makers(f.make_deck(tmp_path / "run", 1))
    assert (chosen["first"]["text_to_image"], chosen["first"]["image_to_image"]) == SUNBURST
    assert (chosen["first"]["photo_field"], chosen["first"]["most_photos"]) == ("input_urls", 16)
    assert (chosen["first"]["quality"], chosen["first"]["longest_prompt"]) == ("high", 20000)
    assert chosen["second"]["text_to_image"] == FLARE[0]


def test_a_photo_link_that_is_not_https_is_asked_about_once_before_any_picture(tmp_path, box):
    kie = box(f.FakeKie())
    run = f.make_deck(tmp_path / "run", 3, copies={n: {"cast": [{"role": "Host"}]} for n in (1, 2, 3)}, intake={
        "people_in_pictures": "me_and_audience", "deck_brief": {"IMAGE_LINKS": "http://pics.example/me.jpg"}})
    with f.running(run):
        f.wait_for(lambda: f.questions(run))
    assert len(f.questions(run)) == 1 and "https" in f.questions(run)[0]["question"] and kie.asked == []


# --- the lane's shape and its words -------------------------------------------------------------------

def test_the_lane_gives_one_picture_unit_per_slide_and_nothing_when_the_deck_is_not_asked_for(tmp_path):
    run = f.make_deck(tmp_path / "run", 12)
    units = pictures.units(run, ["deck", "speech"])
    assert [u.name for u in units] == [u.name for u in pictures.units(run, ["deck", "speech"])]
    slide = {u.name: u for u in units}["picture/slide-012"]
    assert (slide.lane, slide.kind, slide.makes) == ("deck", "picture", "renders/slide-012.png")
    assert slide.needs == ("prompt/slide-012", "picture_model/deck")
    assert len(units) == 13 and pictures.units(run, ["speech"]) == []


def test_every_line_a_person_reads_is_plain_and_ends_on_a_next_step():
    source = (f.SCRIPTS / "runner" / "lanes" / "pictures.py").read_text(encoding="utf-8")
    said = [node.args[0].value for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_fail"]
    assert len(said) >= 12
    for line in said:
        assert not re.search(r"[0-9_/\\{}%]|\bKIE\b|\bAPI\b|\bmodel\b|\bunit\b|\btask\b", line), line
        assert re.search(r"I will|[Tt]ry again", re.split(r"(?<=\.)\s", line)[-1]), line


def test_the_old_engines_request_and_errors_are_unchanged(monkeypatch):
    """submit_task still sends exactly what it sent, with no quality, and a failed task is still a RuntimeError."""
    kie = f.FakeKie(start=lambda n, job: {"body": 422} if n == 3 else None, finish="fail")
    f.plug_in(monkeypatch, kie)
    monkeypatch.setattr(bd, "_governor", None)
    text = "[slide 1] words"
    bd.submit_task(text, f.KEY)
    task = bd.submit_task(text, f.KEY, logo_url=LOGO, reference_urls=[PHOTO])
    pinned = bd._ensure_english_pin(text)
    assert [json.dumps(job.body) for job in kie.asked] == [
        json.dumps({"model": SUNBURST[0], "input": {"prompt": pinned, "aspect_ratio": "16:9", "resolution": "2K"}}),
        json.dumps({"model": SUNBURST[1], "input": {"prompt": pinned, "input_urls": [LOGO, PHOTO],
                                                    "aspect_ratio": "16:9", "resolution": "2K"}})]
    with pytest.raises(RuntimeError, match="createTask non-200 code"):
        bd.submit_task(text, f.KEY)
    with pytest.raises(RuntimeError, match="terminal state 'fail'"):
        bd.poll_task_once(task, f.KEY)
