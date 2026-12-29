#!/usr/bin/env python3
"""U35: Ultra, two takes of every piece on HappyWan Prime (scripts/core/engine/video_happywan.py).

Since 2026-12-29 Ultra is on the old quality card alone: a new client is never offered it, and an order that
was approved with it is made as it was approved.
R-VID-6  no Prime price in the list: Ultra is not on the card and nothing fails. A 1080P price and no 4K
         price: an Ultra run is made at 1080P and one line says so. With both, 4 pieces are 8 requests in
         one window. Of two takes the one with more passed checks is in the film; on a tie the one that
         landed first
and      a take that never comes does not hold up its piece for ever, each take has its own way down the
         ladder, both takes are in the price before anything is sent, a long scene goes on from the take
         that is in the film, and a kill at any moment never sends a take twice

Free: U33's studio (test_ds_u33.py): the real ledger, planner, clip prompts, cut plan, reference planner,
ladder, pauses, sender and Skill 74 on the fake KIE, with FFmpeg and a planted clock. The price of Prime is
planted in a copy of the model list. The film is what the real join (join.py) would put together.

What this cannot prove: that a real take with more passed checks looks better, how long Prime takes at 4K,
or that the mouth check (U36) writes the count this part reads.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u35.py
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
import itertools
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ds_u33 as u33                                                       # noqa: E402

from choice_card.intake_card import questionnaire                               # noqa: E402
from engine import eyes, join, ladder, ledger, reference_planner, video_happywan   # noqa: E402
from engine.testing.fake_writer import FakeWriter                               # noqa: E402
from intake_preflight import factory                                            # noqa: E402

PRIME, STANDARD, MINUTE = u33.PRIME, u33.STANDARD, 60
ONE, TWO = "clip-01", "clip-01-take-2"
BOTH_SIZES = {"4K": 0.5, "1080P": 0.3, "720P": 0.1}


def plant_price(tmp_path, monkeypatch, usd, link="https://kie.example/prime", row=True):
    """The model list with this price of Prime a second, by size."""
    doc = json.loads(Path(LISTED).read_text(encoding="utf-8"))
    prime = next(m for m in doc["models"] if m["canonical_model_id"] == PRIME)
    prime["pricing"] = usd and {"usd_per_second": usd, "source_url": link,
                                "credits_per_second": {size: each / 0.005 for size, each in usd.items()}}
    if not row:
        doc["models"].remove(prime)
    path = tmp_path / "video.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", path)
    return path


LISTED = ladder.LISTS["video"]


class Run(u33.Run):
    """An Ultra run. Every request says in its prompt which take it is of, so a rule of the fake KIE can be
    for one of the two."""

    def __init__(self, folder, monkeypatch, length, script=None, **order):
        super().__init__(folder, monkeypatch, length, script, **dict(
            {"quality": "ultra", "takes_per_clip": 2, "quality_card_version": 2}, **order))
        self.before_beat = self.plant

    def plant(self, run):
        for item in list(run.items.values()):
            words = ((item.get("request") or {}).get("input") or {}).get("prompt") or ""
            if item["kind"] == "clip" and item["status"] == "ready" and words and "[clip-" not in words:
                run.note(item["id"], request=dict(item["request"], input=dict(
                    item["request"]["input"], prompt=words.replace(
                        "Camera and look:", "Camera and look: [%s]" % item["id"]))))

    def say(self, checks):
        """What the looks at these clips say (the engine has not started yet), and the mouth count."""
        for name, (look, count) in checks.items():
            self.book.note("check-" + name, look=look)
            self.book.note(name, **{video_happywan.MOUTHS: count})

    def jobs(self, name):
        """What KIE took for this item, in order."""
        return [self.kie.jobs[job["task_id"]] for job in self.book.items[name]["jobs"]]

    def film(self):
        """The clip items whose files the join puts in the film, in order."""
        return [Path(file).parent.name for _, file in join.clips(self.book, self.book.items["join"])]

    def money(self):
        return [d for d in self.book.decisions.values() if d.get("kind") == "money"]

    def for_minutes(self, minutes, *front):
        until = self.clock.now + minutes * MINUTE
        return self.engine(*front, dead=lambda: self.clock.now >= until)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(length=20, script=None, **order):
        folder = tmp_path / ("run-%d" % len(made))
        folder.mkdir()
        made.append(Run(folder, monkeypatch, length, script, **order))
        return made[-1] if script else made[-1].song(length, u33.sung(length, *range(45, length, 45)))

    yield build
    for one in made:
        one.kie.close()


def unfinished(book):
    return [(i["id"], i["status"], i.get("error")) for i in book.items.values() if i["status"] != "done"]


# ── U35-A1  the card ────────────────────────────────────────────────────────

def on_the_card(path):
    card = questionnaire.Questionnaire(questionnaire.load_questions(), {"models_list": str(path)})
    return "Ultra" in [option["text"] for option in card.options_for(card.by_id["quality"], {})]


@pytest.mark.parametrize("usd, more", [
    (None, {}), ({}, {}), ({"720P": 0.1}, {}), ({"4K": 0}, {}), (BOTH_SIZES, {"link": None}),
    (BOTH_SIZES, {"link": "to be read"}), (BOTH_SIZES, {"row": False})])
def test_u35_a1_with_no_real_price_ultra_is_not_on_the_card(tmp_path, monkeypatch, usd, more):
    monkeypatch.setattr(video_happywan, "TODAY", u33.OLD_CARD)       # the rule of the card that has Ultra
    path = plant_price(tmp_path, monkeypatch, usd, **more)
    assert video_happywan.ultra(60) is None
    if usd != {"4K": 0}:                                   # shortcut: the card's own look lets a zero pass
        assert not on_the_card(path)


def test_u35_a1_todays_card_has_no_ultra_whatever_is_priced(tmp_path, monkeypatch):
    path = plant_price(tmp_path, monkeypatch, BOTH_SIZES)
    assert video_happywan.ultra(60) is None and not on_the_card(path)
    monkeypatch.setattr(video_happywan, "TODAY", u33.OLD_CARD)       # and this check can go red
    assert video_happywan.ultra(60) and on_the_card(path)


def test_u35_a1_the_price_line_is_of_two_takes_and_one_line_says_1080p(tmp_path, monkeypatch):
    monkeypatch.setattr(video_happywan, "TODAY", u33.OLD_CARD)       # the rule of the card that has Ultra
    path = plant_price(tmp_path, monkeypatch, {"1080P": 0.3})
    told = video_happywan.ultra(60)
    assert told == {"size": "1080P", "usd": 36.0, "price_line":
                    "About $36.00 for the clips: two tries at every scene.",
                    "size_line": "HappyWan Prime at 1080P. Two takes of every scene."}
    assert on_the_card(path)
    plant_price(tmp_path, monkeypatch, BOTH_SIZES)
    assert video_happywan.ultra(60) == dict(told, size="4K", usd=60.0, size_line=None, price_line=(
        "About $60.00 for the clips: two tries at every scene."))
    doc = factory.client_messages_doc()                    # the line is the message file's, not the code's
    doc["messages"]["ultra-price"]["what_went_wrong"] = "Theirs: {price}."
    monkeypatch.setattr(factory, "client_messages_doc", lambda: doc)
    assert video_happywan.ultra(60)["price_line"] == "Theirs: $60.00."
    monkeypatch.setitem(ladder.LISTS, "video", LISTED)     # the list as it is shipped
    row = ladder._row(ladder._catalogs(), "video", PRIME)
    told = video_happywan.ultra(10)
    assert told is None or told["usd"] == round(20 * row["pricing"]["usd_per_second"][told["size"]], 2)


def test_u35_a1_a_client_who_has_picked_ultra_is_never_told_it_is_not_available(
        studio, tmp_path, monkeypatch):
    plant_price(tmp_path, monkeypatch, None)               # the price has gone since
    run = studio()
    assert run.engine().finished() and not run.book.decisions.get("money-price")
    assert [run.jobs(name)[0]["input"]["resolution"] for name in (ONE, TWO)] == ["4K", "4K"]
    held = studio(spend_limit_usd=100)                     # with a limit it is asked about first
    held.for_minutes(5)
    assert held.kie.sends == [] and len(held.money()) == 1


# ── U35-A1  the size of the run ─────────────────────────────────────────────

@pytest.mark.parametrize("usd, order, size", [
    ({"1080P": 0.3}, {}, "1080P"), ({"1080P": 0.3}, {"resolution": "4K"}, "1080P"),
    (BOTH_SIZES, {}, "4K"), (BOTH_SIZES, {"resolution": "1080p"}, "1080P")])
def test_u35_a1_an_ultra_run_is_made_at_a_size_that_has_a_price(
        studio, tmp_path, monkeypatch, usd, order, size):
    plant_price(tmp_path, monkeypatch, usd)
    run = studio(spend_limit_usd=1000, **order)
    end = run.engine()
    assert end.finished() and run.money() == []            # the price of that size is known: no question
    sent = [s["input"] for s in run.kie.sends if s["model"] == PRIME]
    assert [asks["resolution"] for asks in sent] == [size, size] and end.order["resolution"] == size
    assert u33.list_problems(PRIME, sent[0], tmp_path, old_approved=True) == []   # an old-card Ultra order
    # both takes are in the price that was looked at before the first picture
    clips = 2 * 20 * usd[size]
    others = end.items["library"]["run_price_usd"] / 1.15 - clips
    assert 0 < others < 5


# ── U35-A1  two takes of every piece at once ────────────────────────────────

def window(run):
    at = [s["at"] for s in run.kie.sends if s["model"] == PRIME]
    return len(at), max(at) - min(at)


def test_u35_a1_four_pieces_are_eight_requests_in_one_window(studio, tmp_path, monkeypatch):
    plant_price(tmp_path, monkeypatch, BOTH_SIZES)
    run = studio(180)
    end = run.engine()
    assert end.finished(), unfinished(end)
    count, seconds = window(run)
    assert count == 8 and seconds <= 10
    for n in range(1, 5):
        one, two = (run.jobs("clip-%02d%s" % (n, take))[0]["input"] for take in ("", "-take-2"))
        assert one["prompt"] == two["prompt"].replace("-take-2]", "]") and one["resolution"] == "4K"
        for key in set(one) - {"prompt"}:
            assert u33.names(one[key]) == u33.names(two[key]) if isinstance(one[key], list) else (
                one[key] == two[key]), (key, one[key], two[key])
    assert len(run.film()) == 4

    def second_later(book):                                # planted: the second take waits for the first
        clip = book.items[TWO]
        if clip["status"] == "todo" and ONE not in clip["waits_for"]:
            book.note(TWO, waits_for=clip["waits_for"] + [ONE])
        return False

    slow = studio(180)
    slow.engine(second_later)
    count, seconds = window(slow)
    assert count == 8 and seconds > 10                     # and this test can go red


# ── U35-A1  the better take ─────────────────────────────────────────────────

FINE = {"pass": True, "failed": [], "mouth": []}
NO_PLACE, BAD_MOUTH = dict(FINE, failed=["place"]), dict(FINE, mouth=[{"line": 1}])
TIE = [(FINE, 3), (FINE, 3)]


@pytest.mark.parametrize("one, two, slow, kept", [
    ((NO_PLACE, None), (FINE, None), TWO, TWO), ((FINE, None), (NO_PLACE, None), ONE, ONE),
    ((BAD_MOUTH, None), (FINE, None), TWO, TWO), ((FINE, 2), (FINE, 3), TWO, TWO),
    ((FINE, 3), (FINE, None), ONE, ONE),                   # a count that is not there counts as none
    ((NO_PLACE, 4), (FINE, 1), TWO, ONE),                  # all passes together, not one kind first
    (*TIE, ONE, TWO), (*TIE, TWO, ONE), ((None, None), (None, None), ONE, TWO)])
def test_u35_a1_the_take_with_more_passes_is_kept_and_on_a_tie_the_first(studio, one, two, slow, kept):
    run = studio()
    run.say({ONE: one, TWO: two})
    run.kie.on("[%s]" % slow, seconds=200)
    end = run.engine()
    assert end.finished(), unfinished(end)
    assert run.film() == [kept] and end.items[ONE]["kept"] == kept
    assert end.items["join"]["waits_for"] == [ONE]
    # the first take was there and passed long before: the film waited for the other one
    first = min(run.when(name, "done")[0] for name in (ONE, TWO))
    assert run.when("join", "ready")[0] - first > 100
    told, = [line for line in run.lines() if line["event"] == "takes"]
    assert (told["piece"], told["kept"]) == (1, kept) and set(told["passed"]) == {ONE, TWO}


def test_u35_a1_this_test_goes_red_when_nobody_counts(studio, monkeypatch):
    monkeypatch.setattr(video_happywan, "_passed", lambda run, names: 0)
    run = studio()
    run.say({ONE: (NO_PLACE, None), TWO: (FINE, None)})
    run.kie.on("[%s]" % TWO, seconds=200)
    run.engine()
    assert run.film() == [ONE]                             # the worse one


def test_u35_a1_two_takes_that_land_in_the_same_second(studio):
    run = studio()
    run.engine()
    landed = [line["item"] for line in run.lines() if line.get("to") == "landed" and line["item"] in (ONE, TWO)]
    assert len(landed) == 2 and run.film() == landed[:1]


GOOD, MOVES = ('{"people": "yes", "place": "yes", "broken": "no"}', '{"moving": "yes", "still": "yes"}')


def test_u35_a1_the_real_eyes_judge_both_takes_and_only_the_better_one_is_repaired(studio, monkeypatch):
    """eyes.py on real clips with a fake checker: 2 of 3 mouths are bad in the first take, 1 in the other."""
    monkeypatch.setattr(u33, "LOOK_S", 10 ** 9)            # the stand-in leaves the clips to eyes.py
    with FakeWriter() as checker:
        for line in ("%s line 1" % ONE, "%s line 2" % ONE, "%s line 3" % TWO):
            checker.on("MOUTH: %s" % line, text='{"moving": "no", "still": "yes"}')
        checker.on("MOUTH: ", text=MOVES)
        checker.on("LOOK: ", text=GOOD)
        run = studio(vision={"url": checker.url + "/v1", "model": "fake-checker"})
        clip, looking, calls = u33.video(20, 20, "red"), eyes.Eyes(), run.clock.all_calls_over
        run.kie.on("[%s]" % TWO, data=clip, ext=".mp4", seconds=200)
        run.kie.on(PRIME, data=clip, ext=".mp4")

        def all_over():                                    # time stands still while eyes.py looks, too
            calls()
            while looking.busy:
                pass

        def lines(book):
            for name in (ONE, TWO):
                if not book.items[name].get("lines"):
                    book.note(name, lines=[{"name": "MAYA", "start_s": 6 * n, "end_s": 6 * n + 1}
                                           for n in range(3)])
            return False

        run.clock.all_calls_over = all_over
        end = run.engine(lines, looking.work)
    assert end.finished(), unfinished(end)
    assert len(end.items["check-" + ONE]["look"]["mouth"]) == 2 and run.film() == [TWO]
    repairs = {i["id"]: i for i in end.items.values() if i["kind"] == "repair"}
    assert sorted(repairs) == ["repair-%s-%02d" % (ONE, n) for n in (1, 2)] + ["repair-%s-03" % TWO]
    assert repairs["repair-%s-03" % TWO]["status"] == "done" and repairs["repair-%s-03" % TWO]["counted"]
    assert [(repairs["repair-%s-%02d" % (ONE, n)]["status"], repairs[
        "repair-%s-%02d" % (ONE, n)]["counted"], repairs["repair-%s-%02d" % (ONE, n)]["jobs"])
        for n in (1, 2)] == [("done", False, [])] * 2


# ── each take on its own, and one that never comes ──────────────────────────

def names_only_what_is_sent(job):
    asks = job["input"]
    outside = re.sub(r'"[^"]*"', "", asks["prompt"])
    return {int(n) for n in re.findall(r"Image(\d+)", outside)} <= set(
        range(1, len(asks["reference_image_urls"]) + 1)) and asks["prompt"].startswith("Image1 = ")


@pytest.mark.parametrize("bad, fine", [(ONE, TWO), (TWO, ONE)])
def test_each_take_has_its_own_way_down_the_ladder(studio, bad, fine):
    run = studio()
    run.kie.on("[%s]" % bad, fail=True, times=4)           # it lands with fewer pictures, at step 3
    run.say({bad: (FINE, 5), fine: (FINE, 4)})
    end = run.engine()
    assert end.finished(), unfinished(end)
    assert (len(run.jobs(bad)), len(run.jobs(fine))) == (5, 1) and run.film() == [bad]
    pictures = [len(job["input"]["reference_image_urls"]) for job in run.jobs(bad)]
    assert pictures[-1] < pictures[0] and all(map(names_only_what_is_sent, run.jobs(bad) + run.jobs(fine)))


def test_a_look_that_fails_makes_that_take_again_and_not_the_other(studio):
    run = studio()
    run.bad_looks = ["check-" + TWO]
    end = run.engine()
    assert end.finished() and (len(run.jobs(ONE)), len(run.jobs(TWO))) == (1, 2) and run.film() == [ONE]


@pytest.mark.parametrize("cut, whole", [(ONE, TWO), (TWO, ONE)])
@pytest.mark.parametrize("cut_is_better", [True, False])
def test_a_take_the_ladder_cut_in_two_is_in_the_film_whole_or_not_at_all(studio, cut, whole, cut_is_better):
    run = studio()
    run.kie.on("[%s]" % cut, fail=True, times=5)           # then it is made in two shorter clips
    run.say({cut: (FINE, 9 * cut_is_better), whole: (FINE, 1)})
    end = run.engine()
    assert end.finished(), unfinished(end)
    assert run.film() == ([cut, cut + "-2"] if cut_is_better else [whole])
    starts = [at for at, _ in join.clips(end, end.items["join"])]
    assert starts == ([0, 20 - end.items[cut + "-2"]["duration_s"]] if cut_is_better else [0])


@pytest.mark.parametrize("lost, there", [(ONE, TWO), (TWO, ONE)])
def test_a_take_that_never_lands_does_not_hold_up_the_piece_for_ever(studio, tmp_path, monkeypatch, lost, there):
    plant_price(tmp_path, monkeypatch, BOTH_SIZES)
    run = studio(spend_limit_usd=1000)
    run.kie.on("[%s]" % lost, never=True)
    end = run.engine()
    assert end.finished(), unfinished(end)
    waited = run.when("join", "ready")[0] - run.when(there, "done")[0]
    assert run.film() == [there] and 15 * MINUTE <= waited <= 21 * MINUTE
    assert len(run.jobs(lost)) == 1 and end.items[lost]["counted"] is False
    # KIE may finish it after all, and bill it: it still counts against the limit
    assert end.items[lost]["price_usd"] == 20 * 0.5
    assert ladder.spent_usd(end) >= 20 * 0.5


def test_a_computer_that_slept_still_fetches_the_other_take(studio):
    run = studio()
    run.say({ONE: (FINE, 1), TWO: (FINE, 2)})
    run.kie.on("[%s]" % TWO, seconds=600)
    run.engine(dead=lambda: bool(run.when(ONE, "done")))   # killed when the first take was done
    assert not run.when(TWO, "landed")
    run.clock.now += 8 * 3600
    end = run.engine()
    assert end.finished() and run.film() == [TWO] and len(run.jobs(TWO)) == 1


def test_a_take_with_nothing_left_to_try_asks_nobody_while_the_other_is_there(studio):
    run = studio()
    run.kie.on("[%s]" % TWO, fail=True)
    end = run.engine()
    assert end.finished() and run.film() == [ONE]
    assert [d["status"] for d in end.decisions.values() if d["id"].startswith("ladder5")] == ["closed"]
    assert run.when("join", "ready")[0] - run.when(ONE, "done")[0] < 15 * MINUTE


def test_a_piece_with_two_takes_that_both_fail_is_one_question(studio):
    run = studio()
    run.kie.on(PRIME, fail=True)
    seen = set()

    def watch(book):                                       # after the ladder's turn and before the chat's
        seen.add(tuple(d["id"] for d in book.decisions.values()
                       if d["status"] == "open" and d["id"].startswith("ladder5")))
        return False

    run.for_minutes(5, watch)
    assert seen == {(), ("ladder5-" + ONE,)}
    run.replies = {"ladder5-" + ONE: "Yes"}                # the standard one makes it, once
    end = run.engine()
    assert end.finished(), unfinished(end)
    made = [job for job in run.kie.jobs.values() if job["model"] == STANDARD]
    assert run.film() == [ONE, ONE + "-2"] and len(made) == 2      # both halves of the one take
    assert {job["input"]["resolution"] for job in made} == {"1080P"}


# ── one long scene across a cut goes on from the take in the film ───────────

@pytest.mark.parametrize("kept, seen", [(ONE, "red"), (TWO, "lime")])
def test_a_tv_scene_goes_on_from_the_take_that_is_in_the_film(studio, kept, seen):
    seconds = [40, 40]
    run = studio(sum(seconds) + 2, u33.drama(seconds))
    for n in (1, 2):
        run.kie.on("line%02d is said here\"" % n, data=u33.sound(40, n), ext=".wav", seconds=5)
    run.kie.on("[%s]" % ONE, data=u33.video(41, 40.25, "red"), ext=".mp4")
    run.kie.on("[%s]" % TWO, data=u33.video(41, 40.25, "lime"), ext=".mp4", seconds=100)
    run.say({kept: (FINE, 2), ({ONE, TWO} - {kept}).pop(): (FINE, 1)})
    end = run.engine()
    assert end.finished(), unfinished(end)
    assert run.film()[0] == kept and run.plan()[1]["continuous"]
    for name in ("clip-02", "clip-02-take-2"):
        job, = run.jobs(name)
        assert job["at"] >= max(run.when(one, "done")[0] for one in (ONE, TWO))
        assert u33.names(job["input"]["reference_image_urls"])[-1] == "last-frame.jpg"
        assert names_only_what_is_sent(job) and u33.names(job["input"]["reference_audio_urls"]) == [
            "voice-piece-02.wav"]
    assert u33.colour(Path(end.items[ONE]["file"]).with_name("last-frame.jpg")) == seen


# ── money ───────────────────────────────────────────────────────────────────

def test_both_takes_are_in_the_money_question_before_anything_is_sent(studio, tmp_path, monkeypatch):
    plant_price(tmp_path, monkeypatch, BOTH_SIZES)
    run = studio(spend_limit_usd=15)                       # one take is $10, two are $20
    end = run.for_minutes(5)
    asked, = run.money()
    price = float(re.findall(r"\$([\d.]+)", asked["ask"])[0].rstrip("."))
    assert run.kie.sends == [] and price > 1.15 * 20
    run.replies = {asked["id"]: "Yes"}
    assert run.engine().finished()
    assert len([s for s in run.kie.sends if s["model"] == PRIME]) == 2 and len(run.money()) == 1

    single = studio(spend_limit_usd=15, takes_per_clip=1)  # and with one take nobody is asked
    assert single.engine().finished() and single.money() == []
    assert end is not None


# ── a kill at any moment ────────────────────────────────────────────────────

class Death:
    """Kills the engine at the `moment`-th line this is about: an even moment is just before that line is on
    the disk, an odd one just after. Nothing of a dead engine writes again."""

    def __init__(self, monkeypatch, moment, about):
        self.armed, self.died, count, write = True, False, itertools.count(), ledger.Ledger._write

        def one_line(book, lines, show=True):
            if self.is_dead():
                raise u33.Killed
            if self.armed and any(map(about, lines)) and next(count) == moment // 2:
                self.died = True
                if moment % 2:
                    write(book, lines, show)
                raise u33.Killed
            write(book, lines, show)

        monkeypatch.setattr(ledger.Ledger, "_write", one_line)

    def is_dead(self):
        return self.armed and self.died


def at_every_line(studio, monkeypatch, about, prepare, kept):
    for moment in itertools.count():
        run = studio()
        prepare(run)
        with monkeypatch.context() as patch:
            death = Death(patch, moment, about)
            run.engine(dead=death.is_dead)
            death.armed = False                            # the next engine lives
            end = run.engine()
        assert end.finished(), (moment, unfinished(end))
        # R-ENG-3: only a send whose own answer got lost with the engine may go out twice, marked
        for name in (ONE, TWO):
            again = bool(end.items[name].get("possible_double_send"))
            sent = [s for s in run.kie.sends if "[%s]" % name in s["input"]["prompt"]]
            assert len(sent) <= 1 + again, (moment, name)
        assert run.film() == [kept] and end.items["join"]["waits_for"] == [ONE], moment
        run.kie.close()
        if not death.died:
            return moment


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_kill_at_any_moment_never_sends_a_take_twice(studio, monkeypatch):
    def about(line):
        return (line.get("item") == TWO and line["event"] != "add" and "legend" not in line
                or line["event"] == "takes" or line.get("item") == "join"
                or any(i.get("kept") for i in line.get("items") or ()))

    def prepare(run):
        run.say({ONE: (FINE, 1), TWO: (FINE, 2)})

    assert at_every_line(studio, monkeypatch, about, prepare, TWO) > 20


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_kill_while_a_take_is_given_up_leaves_a_whole_film(studio, monkeypatch):
    def about(line):
        return "last_call" in line or any(i.get("kept") for i in line.get("items") or ())

    assert at_every_line(studio, monkeypatch, about, lambda run: run.kie.on("[%s]" % ONE, never=True), TWO) == 4


# ── the Best road has one take and nothing of this ──────────────────────────

def test_the_best_road_is_left_as_it_is(studio):
    run = studio(quality="best", takes_per_clip=1)
    end = run.engine()
    assert end.finished() and run.film() == [ONE] and "kept" not in end.items[ONE]
    assert "ultra_size" not in end.order and not [line for line in run.lines() if line["event"] == "takes"
                                                  or video_happywan.HOLD in (line.get("waits_for") or ())]
    assert reference_planner.video_model(end) == STANDARD and len(run.jobs(ONE)) == 1


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
