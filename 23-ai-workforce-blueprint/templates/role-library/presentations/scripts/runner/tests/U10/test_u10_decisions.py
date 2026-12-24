"""U10: the decision module. Fake clock, fake places, no network; the run folder is the only record."""
import ast
import base64
import hashlib
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import decisions as d  # noqa: E402
from runner import ledger as ledger_module  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

BASE = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
BLOCKED = "copy/slide-003"
UNITS = ("copy/slide-001", "copy/slide-002", BLOCKED)
RUN_LEVEL = {"build_it", "slow_provider", "credits_out", "key_refused", "key_cap", "over_budget",
             "publish_pages", "crash_loop", "test_decks_go", "stop"}
NOTHING_BLOCKED = {"slow_provider", "publish_pages", "crash_loop"}
EVERYTHING = {"build_it", "stop"}
RECORD_KEYS = {"id", "unit", "run", "state", "opened_at", "question", "choices", "recommended",
               "auto_pick_after_seconds", "person_only", "allow_typed_answer", "blocks", "answer",
               "answered_at", "answered_by", "answered_from"}
# The 17 ids in 04 Part 4, with the choices the module is opened with in the no-dead-end test.
CATALOGUE = {
    "build_it": ("Here is my plan. Build it?", [("A", "Build it", None)], None),
    "missing_tool": ("To make your video I need the video tool. Set it up now, or build everything else?",
                     [("A", "Build everything else", None), ("B", "Set it up now", None)], "A"),
    "slow_provider": ("This will be slow with your current setup. Add a writer key, or keep going?",
                      [("A", "Keep going", None), ("B", "Add a writer key", None)], "A"),
    "upload_problem": ("I could not use that file. Send another one, or go on without it?",
                       [("A", "Go on without it", None), ("B", "Send another one", None)], "A"),
    "proof_missing": ("You gave no proof. Use your story as the proof, or add some now?",
                      [("A", "Use my story", None), ("B", "Add some now", None)], "A"),
    "credits_out": ("You are out of picture credits. Top up, then tap Continue.",
                    [("A", "Continue after top-up", None)], "A"),
    "key_refused": ("Your key was refused. Tap Continue when done.", [("A", "Continue", None)], "A"),
    "key_cap": ("Your picture key has a limit set on it. Raise the limit, or wait and I will keep trying.",
                [("A", "I will wait", None), ("B", "I raised the limit", None)], "A"),
    "over_budget": ("This is costing more than I guessed. Keep going?",
                    [("A", "Yes", None), ("B", "No", None)], "A"),
    "picture_fix": ("Slide 14 still has a problem: a word is spelled wrong.",
                    [("A", "Use this one, it is close enough", "renders/slide-014-try3.png"),
                     ("B", "Try again", None), ("C", "Let me change the words on this slide", None)], "A"),
    "copy_fix": ("I cannot get slide 14 to fit. Use this version, try again, or tell me what to change?",
                 [("A", "Use this version", None), ("B", "Try again", None),
                  ("C", "Let me tell you what to change", None)], "A"),
    "unit_fix": ("I could not finish the voice for slide 14. Try again, or tell me what to change?",
                 [("A", "Try again", None), ("B", "Let me tell you what to change", None)], "A"),
    "connect_pages": ("Connect Convert and Flow so I can install your pages, or get the page files as a zip?",
                      [("A", "Connect", None), ("B", "Get the page files as a zip", None)], "B"),
    "publish_pages": ("Your pages are ready as drafts. Publish now?",
                      [("A", "Not yet. Look first.", None), ("B", "Publish now", None)], "A"),
    "crash_loop": ("I keep having to restart and I am not getting further. Keep trying, send the report, or stop?",
                   [("A", "Keep trying", None), ("B", "Send the report to support", None), ("C", "Stop", None)], "A"),
    "test_decks_go": ("The six test decks will cost about X. Go?", [("A", "Go", None), ("B", "Not yet", None)], "A"),
    "stop": ("Stop this build? What is done is kept.",
             [("A", "No, keep going", None), ("B", "Yes, stop", None)], "A"),
}


class Clock:
    def __init__(self, at=BASE):
        self.at = at

    def __call__(self):
        return self.at

    def advance(self, **kw):
        self.at += timedelta(**kw)
        return self.at

    def to(self, minutes=0):
        self.at = BASE + timedelta(minutes=minutes)
        return self.at


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(ledger_module, "now", fake)
    return fake


def make_run(root):
    RunFolder.create(root, run="run-1", title="My talk")
    return root


def choices_for(decision_id):
    return [{"key": key, "label": label, **({"image": image} if image else {})}
            for key, label, image in CATALOGUE[decision_id][1]]


def open_from_catalogue(book, decision_id, blocks=None):
    question, _, recommended = CATALOGUE[decision_id]
    unit = "run" if decision_id in RUN_LEVEL else BLOCKED
    return book.open(decision_id, unit, question, choices_for(decision_id), recommended,
                     blocks=blocks or [], person_only=False)


def decision_lines(root):
    return [json.loads(line) for line in (root / d.DECISIONS_FILE).read_bytes().splitlines()]


def mark_done(folder, units):
    for unit in units:
        name = unit.split("/")[-1]
        file = f"copy/{name}.json"
        folder.ledger.send("started", "deck", unit)
        folder.write(file, "{}")
        folder.ledger.send("done", "deck", unit, file=file)


# ---- the shape in 04 Part 4 -----------------------------------------------------------------------------


def test_one_shape_exactly_as_04_part_4_says(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", "picture/slide-014",
                           "Slide 14 keeps spelling 'Blueprint' wrong. What should I do?",
                           [{"key": "A", "label": "Use this one, it is close enough",
                             "image": "renders/slide-014-try3.png"},
                            {"key": "B", "label": "Try again"},
                            {"key": "C", "label": "Let me change the words on this slide"}],
                           recommended="A", blocks=["picture/slide-014"])
    assert set(opened.decision) == RECORD_KEYS
    line = decision_lines(root)[0]
    assert line == opened.decision
    assert {k: line[k] for k in ("id", "unit", "run", "state", "opened_at", "recommended",
                                 "auto_pick_after_seconds", "person_only", "allow_typed_answer",
                                 "blocks", "answer", "answered_at", "answered_by", "answered_from")} == {
        "id": "picture_fix", "unit": "picture/slide-014", "run": "run-1", "state": "open",
        "opened_at": "2026-12-22T21:00:00-05:00", "recommended": "A", "auto_pick_after_seconds": 900,
        "person_only": False, "allow_typed_answer": True, "blocks": ["picture/slide-014"],
        "answer": None, "answered_at": None, "answered_by": None, "answered_from": None}
    assert line["choices"] == [
        {"key": "A", "label": "Use this one, it is close enough", "image": "renders/slide-014-try3.png",
         "recommended": True},
        {"key": "B", "label": "Try again"}, {"key": "C", "label": "Let me change the words on this slide"}]
    assert sum(1 for choice in line["choices"] if choice.get("recommended")) == 1
    assert str(tmp_path) not in (root / d.DECISIONS_FILE).read_text()


def test_seventeen_ids_and_the_seven_person_only_ids_are_the_specs(tmp_path, clock):
    assert d.DECISION_IDS == ("build_it", "missing_tool", "slow_provider", "upload_problem", "proof_missing",
                              "credits_out", "key_refused", "key_cap", "over_budget", "picture_fix", "copy_fix",
                              "unit_fix", "connect_pages", "publish_pages", "crash_loop", "test_decks_go", "stop")
    assert len(d.DECISION_IDS) == 17
    assert d.PERSON_ONLY == {"build_it", "credits_out", "key_refused", "key_cap", "over_budget", "stop",
                             "test_decks_go"} and len(d.PERSON_ONLY) == 7
    assert set(CATALOGUE) == set(d.DECISION_IDS)
    assert all(d.person_only(name) for name in d.PERSON_ONLY)
    assert not any(d.person_only(name) for name in set(d.DECISION_IDS) - d.PERSON_ONLY)


def test_the_module_parses_on_the_oldest_python_boxes_ship():
    source = (SCRIPTS / "runner" / "decisions.py").read_text(encoding="utf-8")
    tree = ast.parse(source, feature_version=(3, 9))
    assert tree is not None and "match " not in source


# ---- U10-AT29 -------------------------------------------------------------------------------------------


def test_u10_at29_first_answer_wins_and_the_blocked_unit_goes_on(tmp_path, clock, monkeypatch):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        folder.update(state="working")
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Slide 3 still has a problem.",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}],
                           recommended="A", blocks=[BLOCKED])
        assert folder.ledger.units[BLOCKED]["state"] == "asking"
        # Every connected place reads the same one shape from the run folder.
        places = {place: d.Decisions(root).current(open_only=True) for place in ("chat", "terminal", "card", "page")}
        assert all(seen == [opened.decision] for seen in places.values())
        assert d.page_path(opened.token).startswith("/d/")
    # Session closed, runner closed: the page link still takes the answer, through the file alone.
    page = d.Decisions(root)
    answered = page.answer_by_token(opened.token, "B", answered_from="page", now=clock.at)
    assert answered["state"] == "answered" and answered["answer"] == "B"
    assert answered["answered_from"] == "page" and answered["answered_at"] == "2026-12-22T21:00:00-05:00"
    assert d.already_answered_text(page.resolve_token(opened.token)) == "Already answered: B."
    assert d.note(answered) is None  # a person answered, so no "picked for you" note
    # The other places are told the first answer won.
    for place in ("chat", "terminal", "card"):
        with pytest.raises(d.AlreadyAnswered) as late:
            d.Decisions(root).answer("picture_fix", BLOCKED, "A", answered_from=place)
        assert str(late.value) == "Already answered: B."
        assert late.value.decision["answer"] == "B"
    assert sum(1 for line in decision_lines(root) if line["state"] == "answered") == 1
    # The runner comes back: the ledger catches up and the blocked unit goes on to done.
    with RunFolder(root) as folder:
        book = d.Decisions(root, folder.ledger)
        book.tick()
        lines = read_lines(root / "ledger.jsonl")
        assert [line["event"] for line in lines if line["event"] == "decision_answered"] == ["decision_answered"]
        assert next(line for line in lines if line["event"] == "decision_answered")["answer"] == "B"
        assert folder.ledger.units[BLOCKED]["state"] == "ready"
        assert d.waiting_units(book.current()) == set()
        folder.write("renders/slide-003.png", "picture")
        folder.ledger.send("done", "deck", BLOCKED, file="renders/slide-003.png")
        folder.tick()
        assert folder.ledger.is_done(BLOCKED)
        assert json.loads((root / "units.json").read_text())["units"][BLOCKED]["state"] == "done"


def test_u10_at29_a_late_tick_never_writes_a_second_answer_line(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("copy_fix", BLOCKED, "Which words?", [{"key": "A", "label": "Use this"},
                                                                 {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        d.Decisions(root).answer_by_token(opened.token, "B", answered_from="page", now=clock.at)
        book.tick()
        book.tick()
        lines = read_lines(root / "ledger.jsonl")
        assert [line["event"] for line in lines].count("decision_answered") == 1


def test_first_answer_wins_when_places_answer_at_the_same_moment(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Which one?",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
    outcomes, guard = [], threading.Lock()

    def attempt(key):
        try:
            d.Decisions(root).answer_by_token(opened.token, key, answered_from="page")
            with guard:
                outcomes.append(("won", key))
        except d.AlreadyAnswered as late:
            with guard:
                outcomes.append(("late", late.decision["answer"]))

    threads = [threading.Thread(target=attempt, args=(key,)) for key in ("A", "B", "A", "B", "A", "B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    winners = [key for outcome, key in outcomes if outcome == "won"]
    assert len(winners) == 1
    assert all(outcome == "won" or seen == winners[0] for outcome, seen in outcomes)
    answered = [line for line in decision_lines(root) if line["state"] == "answered"]
    assert len(answered) == 1 and answered[0]["answer"] == winners[0]


# ---- U10-AT30 -------------------------------------------------------------------------------------------


def test_u10_at30_default_timer_records_recommended_at_15_minutes_with_the_note(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Slide 3 still has a problem.",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        clock.advance(seconds=899)
        assert book.tick() == [] and book.get("picture_fix", BLOCKED)["state"] == "open"
        clock.advance(seconds=1)
        [event] = book.tick()
        assert event["event"] == "picked_for_you" and event["answer"] == "A"
        assert event["note"] == "picked for you"
        rec = book.get("picture_fix", BLOCKED)
        assert rec["state"] == "picked_for_you" and rec["answer"] == "A" == rec["recommended"]
        assert rec["answered_by"] == "timer" and rec["answered_from"] == "timer"
        assert rec["answered_at"] == "2026-12-22T21:15:00-05:00"
        assert d.note(rec) == "picked for you" and d.note(opened.decision) is None
        assert decision_lines(root)[-1] == rec
        picked = [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "picked_for_you"]
        assert len(picked) == 1 and picked[0]["answer"] == "A" and picked[0]["note"] == "picked for you"
        assert book.tick() == []  # one ledger line, not one a turn
        assert len([line for line in read_lines(root / "ledger.jsonl") if line["event"] == "picked_for_you"]) == 1
        clock.advance(minutes=45)  # a picked decision sends no reminders
        assert book.tick() == []
        assert not [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]
        assert book.get("picture_fix", BLOCKED)["state"] == "picked_for_you"


def test_u10_at30_person_only_is_still_open_after_60_minutes_and_other_units_are_done(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", unit) for unit in UNITS])
        folder.update(state="working")
        mark_done(folder, [unit for unit in UNITS if unit != BLOCKED])
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("over_budget", "run", "This is costing more than I guessed. Keep going?",
                           [{"key": "A", "label": "Yes"}, {"key": "B", "label": "No"}], "A",
                           blocks=[BLOCKED])
        assert opened.decision["person_only"] is True and opened.decision["auto_pick_after_seconds"] is None
        for minutes in (15, 30, 45, 60):
            clock.to(minutes)
            events = book.tick()
            assert not [event for event in events if event["event"] == "picked_for_you"]
        assert book.get("over_budget", "run")["state"] == "open"
        assert book.get("over_budget", "run")["answer"] is None
        assert d.waiting_units(book.current()) == {BLOCKED}
        rems = [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]
        assert len(rems) == 4
        folder.tick()
        states = {unit: rec["state"] for unit, rec in json.loads((root / "units.json").read_text())["units"].items()}
        assert states == {"copy/slide-001": "done", "copy/slide-002": "done", BLOCKED: "waiting"}


def test_u10_at30_pick_for_me_off_waits_for_the_person(tmp_path, clock):
    root = make_run(tmp_path / "run")
    run = json.loads((root / "RUN.json").read_text())
    run["pick_for_me"] = False
    (root / "RUN.json").write_text(json.dumps(run))
    assert d.pick_for_me(root) is False
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        assert book._pick is False
        opened = book.open("copy_fix", BLOCKED, "Which words?", [{"key": "A", "label": "Use this"},
                                                                 {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        assert opened.decision["auto_pick_after_seconds"] is None
        clock.to(60)
        assert not [event for event in book.tick() if event["event"] == "picked_for_you"]
        assert book.get("copy_fix", BLOCKED)["state"] == "open"
        assert len([line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]) == 4
        book.answer_by_token(opened.token, "B", answered_from="page", now=clock.at)
        assert book.get("copy_fix", BLOCKED)["answer"] == "B"


def test_u10_at30_pick_for_me_is_on_unless_turned_off(tmp_path, clock):
    root = make_run(tmp_path / "run")
    assert d.pick_for_me(root) is True
    assert d.Decisions(root)._pick is True
    assert d.Decisions(root, pick_for_me=False)._pick is False
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        book.open("picture_fix", BLOCKED, "Which one?", [{"key": "A", "label": "Use this one"}], "A",
                  blocks=[BLOCKED])
        opened = book.open("crash_loop", "run", "Keep trying?", [{"key": "A", "label": "Keep trying"}], "A")
        assert opened.decision["auto_pick_after_seconds"] == 900


# ---- U10-AT65 -------------------------------------------------------------------------------------------


def test_u10_at65_8_reminders_in_2_hours_then_4_more_by_hour_50_then_none(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("key_cap", "run", "Your picture key has a limit set on it.",
                           [{"key": "A", "label": "I will wait"}, {"key": "B", "label": "I raised the limit"}], "A")
        assert opened.decision["person_only"] is True
        sent_at = []
        for minute in range(1, 56 * 60 + 1):  # 56 hours, a minute at a time
            clock.to(minute)
            for event in book.tick():
                if event["event"] == "reminder_sent":
                    sent_at.append(minute)
        assert sent_at == [15, 30, 45, 60, 75, 90, 105, 120, 840, 1560, 2280, 3000]
        assert len([m for m in sent_at if m <= 120]) == 8
        assert len([m for m in sent_at if 120 < m <= 3000]) == 4
        assert not [m for m in sent_at if m > 3000]
        lines = [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]
        assert len(lines) == 12 and [line["n"] for line in lines] == list(range(1, 13))
        assert all(line["id"] == "key_cap" and line["decision_unit"] == "run" for line in lines)
        assert book.get("key_cap", "run")["state"] == "open"


def test_u10_at65_answering_at_minute_20_stops_all_later_reminders(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("key_refused", "run", "Your key was refused. Tap Continue when done.",
                           [{"key": "A", "label": "Continue"}], "A")
        clock.to(15)
        assert len([event for event in book.tick() if event["event"] == "reminder_sent"]) == 1
        clock.to(20)
        book.answer_by_token(opened.token, "A", answered_from="page", now=clock.at)
        later = []
        for minute in list(range(21, 301)) + [840, 1560, 2280, 3000, 3600]:
            clock.to(minute)
            later += [event for event in book.tick() if event["event"] == "reminder_sent"]
        assert later == []
        lines = [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]
        assert len(lines) == 1
        assert book.get("key_refused", "run")["state"] == "answered"
        assert book.get("key_refused", "run")["answered_from"] == "page"


# ---- U10-AT75 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("decision_id", d.DECISION_IDS)
def test_u10_at75_no_decision_id_is_a_dead_end(tmp_path, clock, decision_id):
    root = make_run(tmp_path / "run")
    blocks = list(UNITS) if decision_id in EVERYTHING else ([] if decision_id in NOTHING_BLOCKED else [BLOCKED])
    with RunFolder(root) as folder:
        folder.resume([("deck", unit) for unit in UNITS])
        folder.update(state="working")
        mark_done(folder, [unit for unit in UNITS if unit not in blocks])
        book = d.Decisions(folder.path, folder.ledger)
        opened = open_from_catalogue(book, decision_id, blocks)
        folder.tick()
        assert d.waiting_units(book.current()) == set(blocks)
        assert all(folder.ledger.is_done(unit) for unit in UNITS if unit not in blocks)
        assert all(not folder.ledger.is_done(unit) for unit in blocks)
        is_person = decision_id in d.PERSON_ONLY
        assert opened.decision["person_only"] is is_person
        if is_person:
            for minutes in (15, 30, 45, 60, 75, 90, 105, 120, 840, 1560, 2280, 3000, 3720):
                clock.to(minutes)
                assert not [event for event in book.tick() if event["event"] == "picked_for_you"]
            assert book.get(decision_id, opened.decision["unit"])["state"] == "open"
            assert book.get(decision_id, opened.decision["unit"])["answer"] is None
            rems = [line for line in read_lines(root / "ledger.jsonl") if line["event"] == "reminder_sent"]
            assert len(rems) == 12
            assert all(folder.ledger.is_done(unit) for unit in UNITS if unit not in blocks)
            key = CATALOGUE[decision_id][2] or "A"
            book.answer_by_token(opened.token, key, answered_from="page", now=clock.at)
            book.tick()
            assert book.get(decision_id, opened.decision["unit"])["state"] == "answered"
            mark_done(folder, blocks)
            folder.tick()
            assert all(folder.ledger.is_done(unit) for unit in UNITS)
            folder.update(state="done")
        else:
            clock.to(15)
            events = book.tick()
            picked = [event for event in events if event["event"] == "picked_for_you"]
            assert len(picked) == 1 and picked[0]["id"] == decision_id
            rec = book.get(decision_id, opened.decision["unit"])
            assert rec["state"] == "picked_for_you"
            assert rec["answer"] == rec["recommended"] == picked[0]["answer"]
            assert picked[0]["note"] == "picked for you"
            assert d.waiting_units(book.current()) == set()
            mark_done(folder, blocks)
            folder.tick()
            assert all(folder.ledger.is_done(unit) for unit in UNITS)
            folder.update(state="done")
        assert opened.token


def test_u10_at75_unit_fix_third_time_waits_for_the_person(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        book = d.Decisions(folder.path, folder.ledger)
        first = open_from_catalogue(book, "unit_fix", [BLOCKED])
        assert first.decision["person_only"] is False
        book.answer_by_token(first.token, "A", answered_from="page", now=clock.at)
        second = open_from_catalogue(book, "unit_fix", [BLOCKED])
        book.answer_by_token(second.token, "A", answered_from="page", now=clock.at)
        third = book.open("unit_fix", BLOCKED, CATALOGUE["unit_fix"][0], choices_for("unit_fix"), "A",
                          blocks=[BLOCKED], person_only=True)
        assert third.decision["person_only"] is True and third.decision["auto_pick_after_seconds"] is None
        for minutes in (15, 60):
            clock.to(minutes)
            assert not [event for event in book.tick() if event["event"] == "picked_for_you"]
        assert book.get("unit_fix", BLOCKED)["state"] == "open"
        book.answer_by_token(third.token, "B", answered_from="page", now=clock.at)
        assert book.get("unit_fix", BLOCKED)["answer"] == "B"


# ---- timer guards ---------------------------------------------------------------------------------------


def test_the_timer_never_picks_a_person_only_decision_or_says_yes_to_money(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        for decision_id in sorted(d.PERSON_ONLY):
            if decision_id in ("build_it", "stop"):
                continue  # money guards; build_it and stop are checked in the no-dead-end test
            opened = book.open(decision_id, "run", CATALOGUE[decision_id][0], choices_for(decision_id),
                               CATALOGUE[decision_id][2])
            assert d.timer_may_answer(opened.decision) is False
        clock.to(180)
        book.tick()
        assert all(book.get(name, "run")["state"] == "open" for name in d.PERSON_ONLY - {"build_it", "stop"})


def test_publish_pages_timer_can_only_pick_not_yet(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("publish_pages", "page/sales", "Your pages are ready as drafts. Publish now?",
                           [{"key": "A", "label": "Not yet. Look first."}, {"key": "B", "label": "Publish now"}],
                           recommended="A")
        assert d.timer_may_answer(opened.decision) is True
        clock.to(15)
        book.tick()
        rec = book.get("publish_pages", "page/sales")
        assert rec["state"] == "picked_for_you" and rec["answer"] == "A"
        chosen = next(choice for choice in rec["choices"] if choice["key"] == rec["answer"])
        assert chosen["label"].lower().startswith("not yet")
        # A publish recommendation is refused at the door, and the timer refuses it too.
        with pytest.raises(ValueError):
            book.open("publish_pages", "page/checkout", "Publish now?",
                      [{"key": "A", "label": "Not yet. Look first."}, {"key": "B", "label": "Publish now"}],
                      recommended="B")
        forged = dict(rec, state="open", recommended="B", choices=[
            {"key": "A", "label": "Not yet. Look first."}, {"key": "B", "label": "Publish now"}])
        assert d.timer_may_answer(forged) is False


def test_choices_and_recommended_follow_the_rules():
    with pytest.raises(ValueError):
        d._choices("picture_fix", [], "A")
    with pytest.raises(ValueError):
        d._choices("picture_fix", [{"key": k, "label": f"choice {k}"} for k in "ABCDE"], "A")
    with pytest.raises(ValueError):
        d._choices("picture_fix", [{"key": "A", "label": "one"}, {"key": "A", "label": "two"}], "A")
    with pytest.raises(ValueError):
        d._choices("picture_fix", [{"key": "A", "label": "one"}], "B")
    with pytest.raises(ValueError):
        d._choices("picture_fix", [{"key": "A", "label": "one"}], None)
    with pytest.raises(ValueError):
        d._choices("picture_fix", [{"key": "A", "label": "one", "image": "../outside.png"}], "A")
    with pytest.raises(ValueError):
        d._choices("build_it", [{"key": "A", "label": "Build"}, {"key": "B", "label": "No"}], None)
    options, recommended = d._choices("build_it", [{"key": "A", "label": "Build it"}], None)
    assert recommended is None and options == [{"key": "A", "label": "Build it"}]
    assert d._choices("picture_fix", [{"key": "A", "label": "one"}], "A")[0][0]["recommended"] is True


# ---- the decision page token ----------------------------------------------------------------------------


def test_token_is_32_random_bytes_and_only_its_hash_is_kept(tmp_path, clock):
    token = d.new_token()
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    assert len(raw) == 32 and d.new_token() != token
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        first = book.open("picture_fix", BLOCKED, "Which one?", [{"key": "A", "label": "Use this one"}], "A",
                          blocks=[BLOCKED])
        second = book.open("copy_fix", "copy/slide-001", "Which words?", [{"key": "A", "label": "Use this"}], "A",
                           blocks=["copy/slide-001"])
    assert first.token != second.token and len(base64.urlsafe_b64decode(first.token + "==")) == 32
    for path in root.rglob("*"):
        if path.is_file():
            assert first.token.encode() not in path.read_bytes()
            assert second.token.encode() not in path.read_bytes()
    kept = json.loads((root / d.TOKENS_FILE).read_text())
    assert set(kept) == {hashlib.sha256(first.token.encode()).hexdigest(),
                         hashlib.sha256(second.token.encode()).hexdigest()}
    assert kept[hashlib.sha256(first.token.encode()).hexdigest()]["id"] == "picture_fix"
    assert kept[hashlib.sha256(first.token.encode()).hexdigest()]["run"] == "run-1"


def test_token_stops_working_when_answered_reopened_or_after_7_days(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Which one?",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        later = clock.at + timedelta(days=7)
        assert d.Decisions(root).resolve_token(opened.token, now=later)["id"] == "picture_fix"
        over = later + timedelta(seconds=1)
        assert d.Decisions(root).resolve_token(opened.token, now=over) is None
        with pytest.raises(d.TokenExpired):
            d.Decisions(root).answer_by_token(opened.token, "B", answered_from="page", now=over)
        with pytest.raises(d.TokenInvalid):
            d.Decisions(root).answer_by_token("not-a-real-token", "B", answered_from="page", now=clock.at)
        # one answer wins, and the page can still read the question to show "Already answered: B."
        d.Decisions(root).answer_by_token(opened.token, "B", answered_from="page", now=clock.at)
        assert d.already_answered_text(book.resolve_token(opened.token)) == "Already answered: B."
        with pytest.raises(d.AlreadyAnswered):
            book.answer_by_token(opened.token, "A", answered_from="page", now=clock.at)
        # opening the same question again retires the old link at once
        again = book.open("picture_fix", BLOCKED, "Which one?",
                          [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                          blocks=[BLOCKED])
        assert again.token != opened.token
        assert book.resolve_token(opened.token) is None
        with pytest.raises(d.TokenInvalid):
            book.answer_by_token(opened.token, "A", answered_from="page")
        assert book.answer_by_token(again.token, "A", answered_from="page")["answer"] == "A"


# ---- answers, places, blocks ----------------------------------------------------------------------------


def test_answer_rules_keys_typed_words_and_places(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Which one?",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        with pytest.raises(ValueError):
            book.answer("picture_fix", BLOCKED, "A", answered_from="timer")
        with pytest.raises(ValueError):
            book.answer("picture_fix", BLOCKED, "  ", answered_from="chat")
        with pytest.raises(ValueError):
            book.answer("upsell", BLOCKED, "A", answered_from="chat")
        done = book.answer("picture_fix", BLOCKED, "write my own words on slide 3", answered_from="chat",
                           answered_by="the person")
        assert done["state"] == "answered" and done["answer"] == "write my own words on slide 3"
        assert done["answered_by"] == "the person" and done["answered_from"] == "chat"

    root2 = make_run(tmp_path / "run2")
    with RunFolder(root2) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("copy_fix", BLOCKED, "Which words?",
                           [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}], "A",
                           allow_typed_answer=False, blocks=[BLOCKED])
        with pytest.raises(ValueError):
            book.answer_by_token(opened.token, "something else", answered_from="page")
        assert book.answer_by_token(opened.token, "B", answered_from="card")["answer"] == "B"


def test_blocks_names_only_the_units_that_wait(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        assert book.open("slow_provider", "run", "Keep going?", [{"key": "A", "label": "Keep going"}], "A",
                         blocks=[]).decision["blocks"] == []
        with pytest.raises(ValueError):
            book.open("upload_problem", "run", "Send another?", [{"key": "A", "label": "Go on"}], "A",
                      blocks="copy/slide-003")
        with pytest.raises(ValueError):
            book.open("upload_problem", "run", "Send another?", [{"key": "A", "label": "Go on"}], "A", blocks=[" "])
        with pytest.raises(ValueError):
            book.open("upload_problem", "run", "Send another?", [{"key": "A", "label": "Go on"}], "A", blocks=["deck"])
        one = book.open("upload_problem", "upload/one", "Send another?",
                        [{"key": "A", "label": "Go on without it"}], "A",
                        blocks=["copy/slide-003", "copy/slide-003", "picture/slide-014"])
        assert one.decision["blocks"] == ["copy/slide-003", "picture/slide-014"]
        assert d.waiting_units(book.current()) == {"copy/slide-003", "picture/slide-014"}
        assert "copy/slide-001" not in d.waiting_units(book.current())
        clock.to(15)
        book.tick()
        assert d.waiting_units(book.current()) == set()


def test_open_refuses_bad_input_and_a_second_open_while_open(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        book = d.Decisions(folder.path, folder.ledger)
        with pytest.raises(ValueError):
            book.open("style_pick", "plan/outline", "Which style?", [{"key": "A", "label": "One"}], "A")
        with pytest.raises(ValueError):
            book.open("picture_fix", " ", "Which?", [{"key": "A", "label": "One"}], "A")
        with pytest.raises(ValueError):
            book.open("picture_fix", "picture/slide-014", " ", [{"key": "A", "label": "One"}], "A")
        book.open("picture_fix", "picture/slide-014", "Which?", [{"key": "A", "label": "One"}], "A",
                  blocks=["picture/slide-014"])
        with pytest.raises(ValueError):
            book.open("picture_fix", "picture/slide-014", "Which again?", [{"key": "A", "label": "One"}], "A")


def test_ledger_lines_for_open_answer_timer_and_reminders(tmp_path, clock):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("picture_fix", BLOCKED, "Which one?",
                           [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=[BLOCKED])
        assert folder.ledger.units[BLOCKED]["state"] == "asking"
        opened_line = read_lines(root / "ledger.jsonl")[-1]
        assert opened_line["event"] == "decision_opened" and opened_line["id"] == "picture_fix"
        assert opened_line["unit"] == BLOCKED and opened_line["lane"] == "deck"
        assert opened_line["decision_unit"] == BLOCKED and isinstance(opened_line["open_offset"], int)
        clock.to(15)
        book.tick()
        pick_line = read_lines(root / "ledger.jsonl")[-1]
        assert pick_line["event"] == "picked_for_you" and pick_line["answer"] == "A"
        assert pick_line["note"] == "picked for you" and pick_line["lane"] == "deck"
        assert folder.ledger.units[BLOCKED]["state"] == "ready"

    root2 = make_run(tmp_path / "run2")
    with RunFolder(root2) as folder:
        folder.resume([("deck", "copy/slide-001")])
        book = d.Decisions(folder.path, folder.ledger)
        opened = book.open("copy_fix", "copy/slide-001", "Which words?",
                           [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}], "A",
                           blocks=["copy/slide-001"])
        book.answer_by_token(opened.token, "B", answered_from="terminal", now=clock.at)
        last = read_lines(root2 / "ledger.jsonl")[-1]
        assert last["event"] == "decision_answered" and last["answer"] == "B"
        assert last["unit"] == "copy/slide-001" and last["lane"] == "deck"
        assert folder.ledger.units["copy/slide-001"]["state"] == "ready"


def test_a_decision_in_the_file_is_replayed_into_the_ledger_after_a_restart(tmp_path, clock):
    root = make_run(tmp_path / "run")
    opened = d.Decisions(root).open("copy_fix", BLOCKED, "Which words?",
                                    [{"key": "A", "label": "Use this"}, {"key": "B", "label": "Try again"}],
                                    "A", blocks=[BLOCKED])
    d.Decisions(root).answer_by_token(opened.token, "B", answered_from="page", now=clock.at)
    assert not (root / "ledger.jsonl").exists() or read_lines(root / "ledger.jsonl") == []
    with RunFolder(root) as folder:
        folder.resume([("deck", BLOCKED)])
        book = d.Decisions(root, folder.ledger)
        events = book.tick()
        assert [event["event"] for event in events] == ["decision_opened", "decision_answered"]
        lines = read_lines(root / "ledger.jsonl")
        assert [line["event"] for line in lines] == ["decision_opened", "decision_answered"]
        assert lines[0]["open_offset"] == lines[1]["open_offset"]
        assert folder.ledger.units[BLOCKED]["state"] == "ready"
        assert book.tick() == []


def test_tick_without_a_ledger_still_picks_once(tmp_path, clock):
    root = make_run(tmp_path / "run")
    book = d.Decisions(root)
    book.open("picture_fix", BLOCKED, "Which one?", [{"key": "A", "label": "Use this one"}], "A",
              blocks=[BLOCKED])
    clock.to(15)
    first = book.tick()
    second = book.tick()
    assert [event["event"] for event in first] == ["picked_for_you"]
    assert first[0]["answer"] == "A" and first[0]["note"] == "picked for you"
    assert second == []
    assert d.Decisions(root).get("picture_fix", BLOCKED)["state"] == "picked_for_you"
