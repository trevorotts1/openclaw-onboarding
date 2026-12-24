"""U27: the OpenClaw door. Fake gateway, fake providers, no network; the run folder is the only record.

Rows: U27-AT29 (decisions in chat), U27-AT36 (start here, finish from another door),
U27-AT48 (plain errors through chat), U27-AT53 (3 minute rule and same numbers everywhere).
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUNNER = SCRIPTS / "runner"
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import decisions as d  # noqa: E402
from runner import errors as e  # noqa: E402
from runner import ledger as ledger_module  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.doors import openclaw  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

MESSAGES_PATH = RUNNER / "messages.json"
ROWS = json.loads(MESSAGES_PATH.read_text(encoding="utf-8"))["messages"]
SOURCE_PATH = RUNNER / "doors" / "openclaw.py"
BASE = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
LABELS = ["What happened: ", "What to do: ", "Back on track: ", "Next step: "]
RULE_CODE = re.compile(r"\b(?:AF|P4)-[A-Za-z0-9-]+", re.I)
STEP_ID = re.compile(r"\bP\d+(?:\.\d+)?-[A-Za-z0-9-]+\b")
NUMBER_CODE = re.compile(r"(?<![A-Za-z0-9])(?:401|402|403|429)(?![A-Za-z0-9])")
FILE_PATH = re.compile(r"[/\\]|[A-Za-z]:\\|\.(?:py|json|jsonl|md|txt|log|html|js|ts|png|jpg|mp3|mp4|pptx|pdf)\b", re.I)
PROGRESS_PATH = re.compile(r"(?<![A-Za-z0-9])\.{0,2}/|\b[\w-]+\.(?:py|json|jsonl|md|txt|log|html|js|ts|png|jpg|mp3|mp4|pptx|pdf)\b")
UNIT_NAME = re.compile(r"\b(?=[a-z0-9_]*[a-z])[a-z0-9_]+/[a-z0-9][a-z0-9_-]*\b")
MODEL_ID = re.compile(r"\b(?:deepseek|openrouter|ollama|gpt-?\d*|claude|gemini|haiku|sonnet|opus|sunburst|flare|"
                      r"nano\s*banana)\b", re.I)

# textstat is not in the offline helper's Python 3.11 today (same note as U40). Use it when present;
# until then the same Flesch-Kincaid formula with a simple English syllable count.
try:
    import textstat as _textstat
except ImportError:
    _textstat = None


def _syllables(word):
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 0
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", word)
    word = re.sub(r"^y", "", word)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", word)))


def _fallback_grade(text):
    sentences = [part for part in re.split(r"[.!?]+", text) if re.search(r"[A-Za-z0-9]", part)]
    words = re.findall(r"[A-Za-z0-9]+", text)
    if not sentences or not words:
        return 0.0
    syllables = sum(_syllables(word) for word in words)
    return 0.39 * (len(words) / len(sentences)) + 11.8 * (syllables / len(words)) - 15.59


def grade(text):
    if _textstat is not None:
        return _textstat.flesch_kincaid_grade(text)
    return _fallback_grade(text)


class FakeGateway:
    """Stands in for the OpenClaw gateway. Never runs a command and never reaches the network."""

    def __init__(self, fail=None):
        self.fail = fail
        self.messages = []
        self.calls = []
        self._count = 0

    def send(self, text, **kwargs):
        if self.fail is not None:
            raise self.fail
        self._count += 1
        self.messages.append(text)
        self.calls.append({"text": text, **kwargs})
        return openclaw.Sent(text=text, message_id=f"msg-{self._count}")


def wait_for(check, seconds=20, every=0.01):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(every)


def make_run(root, title="Signature talk", asked=("deck",)):
    root = Path(root)
    RunFolder.create(root, run="run-u27", title=title, asked=list(asked))
    return root


def picture_fix_choices():
    return [
        {"key": "A", "label": "Use this one, it is close enough", "image": "renders/slide-014-try3.png"},
        {"key": "B", "label": "Try again"},
        {"key": "C", "label": "Let me change the words on this slide"},
    ]


def open_picture_fix(root, folder=None):
    book = d.Decisions(root, folder.ledger if folder is not None else None)
    opened = book.open("picture_fix", "picture/slide-014",
                       "Slide 14 still has a problem: a word is spelled wrong. What should I do?",
                       picture_fix_choices(), recommended="A", blocks=["picture/slide-014"])
    return book, opened


def run_state(root):
    return json.loads((Path(root) / "RUN.json").read_text(encoding="utf-8"))["state"]


# ---- U27-AT29: decisions in chat, first answer wins, others say Already answered -------------


def test_u27_at29_decision_appears_in_chat_and_first_answer_wins(tmp_path):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", "picture/slide-014")])
        folder.update(state="working")
        book, opened = open_picture_fix(root, folder)
        gateway = FakeGateway()

        sent = openclaw.announce_decision(gateway, opened.decision, opened.token,
                                          base_url="https://pages.example.test/p")
        assert len(gateway.messages) == 1
        text = sent.text
        assert gateway.calls[0].keys() == {"text"}, "fallback is text only until album/buttons is known"
        assert openclaw.ALBUM_WITH_BUTTONS is None
        assert "openclaw message send" in openclaw.GATEWAY_HELP_SOURCE
        assert "Slide 14 still has a problem" in text
        assert "A. Use this one, it is close enough (recommended)" in text
        assert "B. Try again" in text
        assert "C. Let me change the words on this slide" in text
        assert "Reply A, B or C." in text
        assert f"https://pages.example.test/p/d/{opened.token}" in text
        assert "renders/slide-014-try3.png" not in text, "pictures stay on the decision page"
        for line in text.splitlines():
            if not line.startswith("See the pictures and answer here: "):
                assert not FILE_PATH.search(line), line
            assert not RULE_CODE.search(line) and not NUMBER_CODE.search(line), line

        reply = openclaw.handle_reply(root, "B", decision_id="picture_fix", unit="picture/slide-014",
                                      now=BASE)
        assert "Saved your answer: B." in reply and "Thank you." in reply
        saved = book.get("picture_fix", "picture/slide-014")
        assert (saved["state"], saved["answer"], saved["answered_from"], saved["answered_by"]) == (
            "answered", "B", "chat", "person")
        folder.tick()
        lines = ledger_module.read_lines(root / "ledger.jsonl")
        assert any(line["event"] == "decision_opened" and line.get("id") == "picture_fix" for line in lines)
        records = [json.loads(raw) for raw in (root / d.DECISIONS_FILE).read_text(encoding="utf-8").splitlines()]
        assert records[-1]["state"] == "answered" and records[-1]["answered_from"] == "chat"
        assert records[-1]["answer"] == "B"

        # The other connected places all show the same line and cannot change the answer.
        with pytest.raises(d.AlreadyAnswered) as page:
            book.answer_by_token(opened.token, "A")
        assert str(page.value) == "Already answered: B."
        for place in ("card", "terminal"):
            with pytest.raises(d.AlreadyAnswered) as other:
                book.answer("picture_fix", "picture/slide-014", "A", answered_from=place)
            assert str(other.value) == "Already answered: B."
        assert book.resolve_token(opened.token)["answer"] == "B"
        assert openclaw.handle_reply(root, "A", decision_id="picture_fix",
                                     unit="picture/slide-014") == "Already answered: B."
        assert book.get("picture_fix", "picture/slide-014")["answer"] == "B"


def test_u27_at29_page_takes_the_answer_with_no_session_and_blocked_unit_goes_on(tmp_path):
    root = make_run(tmp_path / "run")
    unit = "copy/slide-001"
    # A question is open and the unit waits for its answer. No interactive session is open; the
    # decision page answers through its link and the run carries on.
    opened = d.Decisions(root).open(
        "picture_fix", unit, "Slide 1 still has a problem: a word is spelled wrong. What should I do?",
        picture_fix_choices(), recommended="A", blocks=[unit])

    def work(given):
        return given.save("the slide is written")

    class Room:
        def room(self, in_flight):
            return max(0, 10 - in_flight)

        def heavy_fits(self, kind, in_flight):
            return True

    lane = types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: [
        Unit(unit, "deck", "local", "copy/slide-001.txt", work)])
    runner = Runner(root, modules=[lane], provider_limit=10, safe_width=Room(), money=0.0,
                    tick_seconds=0.01, idle_seconds=0.02)
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        wait_for(lambda: run_state(root) == "working_and_waiting_on_you", 10)
        assert not (root / "copy" / "slide-001.txt").exists(), "the blocked unit waits for the answer"
        answered = d.Decisions(root).answer_by_token(opened.token, "B", answered_from="page", now=BASE)
        assert (answered["state"], answered["answer"], answered["answered_from"]) == ("answered", "B", "page")
        assert d.waiting_units(d.Decisions(root).current(open_only=True)) == set()
        assert openclaw.handle_reply(root, "A", decision_id="picture_fix", unit=unit) == "Already answered: B."
        wait_for(lambda: (root / "copy" / "slide-001.txt").is_file(), 20)
        thread.join(timeout=10)
        assert not thread.is_alive() and runner._summary()["state"] == "done"
    finally:
        runner.stop()
        thread.join(timeout=5)
    lines = ledger_module.read_lines(root / "ledger.jsonl")
    assert any(line["event"] == "decision_answered" and line.get("answer") == "B" for line in lines)
    assert any(line["event"] == "done" and line.get("unit") == unit for line in lines)


def test_progress_state_and_decision_tokens_are_scoped_to_one_run(tmp_path):
    first, second = make_run(tmp_path / "one"), make_run(tmp_path / "two")
    gate_one, gate_two = FakeGateway(), FakeGateway()
    one = openclaw.progress_tick(first, gate_one, now=BASE)
    two = openclaw.progress_tick(second, gate_two, now=BASE + timedelta(seconds=10))
    assert len(one) == 1 and len(two) == 1, "one run's clock never holds back another run"
    assert gate_one.messages[0].startswith("Signature talk")
    assert gate_two.messages[0].startswith("Signature talk")
    assert (first / openclaw.STATE_FILE).is_file() and (second / openclaw.STATE_FILE).is_file()
    opened = d.Decisions(first).open("picture_fix", "picture/slide-014", "What should I do?",
                                     picture_fix_choices(), recommended="A", blocks=["picture/slide-014"])
    with pytest.raises(d.TokenInvalid):
        d.Decisions(second).answer_by_token(opened.token, "B")


# ---- U27-AT36: start in OpenClaw, kill it, finish from another door ---------------------------


FAKE_LANE = '''"""A tiny local lane for the door test. No provider, no network."""
import json
import time

from runner.unit_api import Unit


def _work(given):
    number = given.unit.name.split("-")[-1]
    if number == "001":
        time.sleep(0.02)
    else:
        time.sleep(3.0)
    return given.save(json.dumps({"slide": number}), 0.0, 0.0)


def units(run_dir, asked):
    if "deck" not in asked:
        return []
    return [Unit(f"copy/slide-{i:03d}", "deck", "local", f"copy/slide-{i:03d}.json", _work)
            for i in range(1, 7)]
'''


class DoorBox:
    """A scripts folder with the new runner and our door copied in, a fake lane, and an empty home."""

    def __init__(self, folder):
        self.scripts = folder / "the scripts"
        self.home = folder / "home"
        self.home.mkdir(parents=True)
        self.runner = self.scripts / "runner"
        shutil.copytree(RUNNER, self.runner, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))
        # Self-contained lanes: the copied tree's real lanes (e.g. plan) need a writer this CLI run lacks.
        lanes = self.runner / "lanes"
        shutil.rmtree(lanes, ignore_errors=True)
        lanes.mkdir(parents=True)
        for extra in ("bundle.py", "deliver.py"):
            (self.runner / extra).unlink(missing_ok=True)
        (lanes / "fake_lane.py").write_text(FAKE_LANE)
        job = self.scripts / "presentation_job"
        job.mkdir(parents=True)
        shutil.copy(SCRIPTS / "presentation_job" / "__init__.py", job / "__init__.py")
        shutil.copy(SCRIPTS / "presentation_job" / "hardware_budget.py", job / "hardware_budget.py")

    def env(self):
        return {"PATH": os.environ["PATH"], "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1",
                "PRESENTATION_HARDWARE_BUDGET": "0"}

    def start_from_openclaw(self, run_dir):
        code = ("from runner.doors import openclaw\n"
                f"print(openclaw.start({str(run_dir)!r}))\n")
        done = subprocess.run([sys.executable, "-c", code], cwd=self.scripts, env=self.env(),
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stdout + done.stderr
        return int(done.stdout.strip().splitlines()[-1])

    def finish_from_another_door(self, run_dir, timeout=90):
        return subprocess.run([sys.executable, "-m", "runner.runner", "--run-dir", str(run_dir)],
                              cwd=self.scripts, env=self.env(), capture_output=True, text=True,
                              timeout=timeout)


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_ledger(path):
    try:
        return ledger_module.read_lines(path)
    except OSError:
        return []


def test_u27_at36_start_in_openclaw_kill_and_finish_from_another_door(tmp_path):
    box = DoorBox(tmp_path)
    run_dir = tmp_path / "runs" / "pres-one"
    run_dir.mkdir(parents=True)
    RunFolder.create(run_dir, run="run-at36", title="Started in chat", asked=["deck"])

    pid = box.start_from_openclaw(run_dir)
    assert pid > 0
    assert (run_dir / ".engine.pid").read_text(encoding="utf-8").strip() == str(pid)
    assert os.getpgid(pid) == pid, "the runner is its own program, not a child of the chat"
    wait_for(lambda: any(line["event"] == "done" and line.get("unit") == "copy/slide-001"
                         for line in _read_ledger(run_dir / "ledger.jsonl")), 30)

    assert box.start_from_openclaw(run_dir) == pid, "a live runner is not started twice"
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: not _alive(pid), 10)
    assert run_state(run_dir) != "done"
    done_before = [line["unit"] for line in _read_ledger(run_dir / "ledger.jsonl") if line["event"] == "done"]
    assert done_before == ["copy/slide-001"]

    finished = box.finish_from_another_door(run_dir)
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert run_state(run_dir) == "done"
    lines = _read_ledger(run_dir / "ledger.jsonl")
    done = [line["unit"] for line in lines if line["event"] == "done"]
    assert sorted(done) == [f"copy/slide-{i:03d}" for i in range(1, 7)]
    assert done.count("copy/slide-001") == 1, "finished work is not done twice"
    for i in range(1, 7):
        path = run_dir / f"copy/slide-{i:03d}.json"
        assert path.is_file() and path.stat().st_size > 0
    skipped = [line["unit"] for line in lines if line["event"] == "skipped_done"]
    assert "copy/slide-001" in skipped


# ---- U27-AT48: errors in plain words through the gateway -------------------------------------


def _cases():
    for row in ROWS:
        yield row, None
        for variant in sorted((row.get("variants") or {}).keys()):
            yield row, variant


def test_u27_at48a_every_message_has_three_parts_and_a_next_step(tmp_path):
    raw = json.loads(MESSAGES_PATH.read_text(encoding="utf-8"))
    assert len(ROWS) == 25 and set(raw) == {"about", "messages"}
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        lines = shown.text.splitlines()
        assert len(lines) == 4
        assert [line.split(": ", 1)[0] + ": " for line in lines] == LABELS
        assert all(part.strip() for part in (shown.what_happened, shown.what_to_do,
                                             shown.back_on_track, shown.next_step))
        assert shown.text.endswith(shown.next_step)
        assert shown.next_step.strip().lower() not in {"nothing", "nothing.", "done", "ok"}
        assert "{" not in shown.text and "}" not in shown.text


def test_u27_at48b_every_message_scores_grade_5_9_or_lower(tmp_path):
    last = None
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        last = shown
        score = grade(shown.text)
        assert score <= 5.9, f"{row['code']} {variant} scored grade {score:.2f}"
    if _textstat is not None and last is not None:
        assert _textstat.flesch_kincaid_grade(last.text) == grade(last.text) <= 5.9
    assert grade("The aforementioned methodological framework demonstrates considerable interdisciplinary "
                 "complexity throughout organizational infrastructures and necessitates rigorous systematic "
                 "evaluation.") > 5.9


def test_u27_at48c_lines_a_person_reads_have_no_codes_paths_or_model_ids(tmp_path):
    for row, variant in _cases():
        shown = e.show_error(row["code"], run_dir=tmp_path, variant=variant)
        for line in shown.text.splitlines():
            assert not RULE_CODE.search(line) and not NUMBER_CODE.search(line), line
            assert not FILE_PATH.search(line) and not MODEL_ID.search(line), line
            assert row["code"] not in line and row["key"] not in line and row["name"] not in line
    # The door's own visible lines: replies, progress and a decision message.
    root = make_run(tmp_path / "run")
    root_dec = make_run(tmp_path / "run-dec")
    opened = d.Decisions(root_dec).open("picture_fix", "picture/slide-014", "What should I do?",
                                        picture_fix_choices(), recommended="A",
                                        blocks=["picture/slide-014"], allow_typed_answer=False)
    decision = openclaw.format_decision(opened.decision, opened.token, base_url="https://pages.example.test")
    visible = [openclaw.progress_line(root),
               openclaw.lane_finished_message("deck", "Signature talk (100 slides)   Copy 100/100"),
               openclaw.handle_reply(root_dec, "maybe", decision_id="picture_fix", unit="picture/slide-014"),
               openclaw.handle_reply(root_dec, "B", decision_id="picture_fix", unit="picture/slide-014"),
               openclaw.handle_reply(root_dec, "A", decision_id="picture_fix", unit="picture/slide-014"),
               openclaw.handle_reply(root, "A", decision_id="picture_fix", unit="no/such")]
    for line in decision.splitlines():
        if not line.startswith("See the pictures and answer here: "):
            visible.append(line)
    for text in visible:
        for line in text.splitlines():
            assert not RULE_CODE.search(line) and not STEP_ID.search(line), line
            assert not NUMBER_CODE.search(line) and not MODEL_ID.search(line), line
            assert not PROGRESS_PATH.search(line), line
            assert not UNIT_NAME.search(line), line


def test_u27_at48d_forcing_each_of_the_25_errors_shows_it_in_chat_and_run_lives(tmp_path):
    root = tmp_path / "run"
    names = [f"copy/slide-{i:03d}" for i in range(1, 26)]
    RunFolder.create(root, run="run-u48", title="Plain words")
    with RunFolder(root) as folder:
        folder.resume([("deck", name) for name in names])
        folder.update(state="working")
        gateway = FakeGateway()
        for i, (row, name) in enumerate(zip(ROWS, names), 1):
            detail = f"forced failure {row['key']}: raw service reply and stack detail"
            result = openclaw.send_error(root, row["code"], gateway, detail=detail, place="chat")
            assert result.sent and result.text == gateway.messages[-1]
            assert result.shown.logged
            lines = result.text.splitlines()
            assert [line.split(": ", 1)[0] + ": " for line in lines] == LABELS
            assert all(line.split(": ", 1)[1].strip() for line in lines)
            assert detail not in result.text and row["code"] not in result.text and row["key"] not in result.text
            assert run_state(root) == "working"
            makes = f"copy/slide-{i:03d}.json"
            folder.ledger.send("started", "deck", name)
            folder.write(makes, json.dumps({"slide": i}))
            folder.ledger.send("done", "deck", name, file=makes)
            folder.tick()
            assert folder.ledger.is_done(name)
        assert len(gateway.messages) == 25
        folder.update(state="done")
        assert run_state(root) == "done"


def test_u27_at48e_each_forced_error_logs_code_and_full_detail_beside_message(tmp_path):
    root = make_run(tmp_path / "run")
    gateway = FakeGateway()
    log = root / e.LOG_FILE
    for row in ROWS:
        detail = f"full detail for {row['key']}\ngiven by the fake service for code {row['code']}"
        result = openclaw.send_error(root, row["code"], gateway, detail=detail, place="chat")
        raw_lines = log.read_text(encoding="utf-8").splitlines()
        line = json.loads(raw_lines[-1])
        assert line["code"] == row["code"] and line["key"] == row["key"]
        assert line["called_with"] == row["code"]
        assert line["detail"] == detail
        assert line["message"] == result.text
        assert line["place"] == "chat"
        assert row["code"] in raw_lines[-1] and "full detail for" in raw_lines[-1]
        assert result.text.startswith("What happened: ")
    assert len(log.read_text(encoding="utf-8").splitlines()) == 25 == len(gateway.messages)


def test_u27_at48_when_the_gateway_is_down_the_error_is_logged_and_the_run_lives(tmp_path):
    root = make_run(tmp_path / "run")
    with RunFolder(root) as folder:
        folder.resume([("deck", "copy/slide-001")])
        folder.update(state="working")
        gateway = FakeGateway(fail=openclaw.GatewayError("the gateway did not run: fake"))
        result = openclaw.send_error(root, "E01", gateway, detail="raw picture credits reply", place="chat")
        assert result.sent is False
        assert result.text.startswith("What happened: You are out of picture credits.")
        assert "raw picture credits reply" not in result.text
        lines = [json.loads(raw) for raw in (root / e.LOG_FILE).read_text(encoding="utf-8").splitlines()]
        assert [line["code"] for line in lines] == ["E01", "E19"]
        assert lines[0]["detail"] == "raw picture credits reply" and lines[0]["message"] == result.text
        assert "chat_unreachable" == lines[1]["key"] and "GatewayError" in lines[1]["detail"]
        assert run_state(root) == "working"
        folder.write("copy/slide-001.json", "{}")
        folder.ledger.send("done", "deck", "copy/slide-001", file="copy/slide-001.json")
        folder.tick()
        assert folder.ledger.is_done("copy/slide-001")


# ---- U27-AT53: fake 100-slide run, the 3 minute rule, and the same numbers everywhere -------


def _parse_progress(text):
    line = text.splitlines()[-1]
    match = re.match(r"^Signature talk \(100 slides\)\s{3}(.*)$", line)
    assert match, line
    parsed = {}
    for part in re.split(r"\s{3}", match.group(1)):
        label, fraction = part.rsplit(" ", 1)
        done, total = fraction.split("/")
        parsed[label] = (int(done), int(total))
    return parsed


def _ledger_numbers(declared, lines):
    states = {name: "waiting" for name in declared}
    for line in lines:
        unit = line.get("unit")
        if unit in states:
            states[unit] = ledger_module.STATE_AFTER.get(line["event"], states[unit])
    return unit_api.bars({name: {"state": state} for name, state in states.items()})


def _bars_dict(bars):
    return {bar["label"]: (bar["done"], bar["total"]) for bar in bars}


def _canonical_line(bars):
    return "Signature talk (100 slides)   " + "   ".join(
        f"{bar['label']} {bar['done']}/{bar['total']}" for bar in bars)


def test_u27_at53_fake_100_slide_run_three_minute_rule_and_same_numbers(tmp_path):
    root = tmp_path / "run"
    RunFolder.create(root, run="run-u53", title="Signature talk",
                     asked=["deck", "speech", "video", "sales_page", "checkout_page", "vsl_page"])
    declared, by_step = [], {}
    for step, lane, makes in (
            ("copy", "deck", "copy/slide-{:03d}.json"),
            ("prompt", "deck", "prompts/slide-{:03d}.txt"),
            ("picture", "deck", "renders/slide-{:03d}.png"),
            ("script", "speech", "speech/slide-{:03d}.txt"),
            ("clip", "video", "clips/slide-{:03d}.mp4")):
        for i in range(1, 101):
            name = f"{step}/slide-{i:03d}"
            declared.append(name)
            by_step.setdefault(step, []).append((lane, name, makes.format(i)))
    for page, lane in (("sales", "sales_page"), ("checkout", "checkout_page"), ("vsl", "vsl_page")):
        name = f"install/{page}"
        declared.append(name)
        by_step.setdefault("install", []).append((lane, name, f"pages/{page}-install.json"))
    units_total = len(declared)
    gateway = FakeGateway()
    events = []
    with RunFolder(root) as folder:
        folder.write("plan/outline.json", json.dumps({"slides": 100}))
        folder.resume([(lane, name) for group in by_step.values() for lane, name, _ in group])
        folder.update(state="working")
        folder.tick()

        def finish(step):
            for lane, name, makes in by_step[step]:
                path = root / makes
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}")
                folder.ledger.send("done", lane, name, file=makes)
            folder.tick()

        steps = [
            (0, None, "update"),
            (30, "copy", None),
            (90, "script", "lane_finished"),
            (180, "prompt", None),
            (180, "picture", None),
            (240, "clip", None),
            (300, "install", None),
            (400, None, "update"),
            (450, None, "none"),
        ]
        last_update = None
        for seconds, step, _expected in steps:
            if step:
                finish(step)
            when = BASE + timedelta(seconds=seconds)
            sent = openclaw.progress_tick(root, gateway, now=when)
            events.extend(sent)
            if sent:
                assert gateway.messages[-len(sent):] == [item.text for item in sent]
            else:
                assert gateway.messages == [item.text for item in events]
            lines = ledger_module.read_lines(root / "ledger.jsonl")
            expected_bars = _ledger_numbers(declared, lines)
            expected = _bars_dict(expected_bars)
            units_json = json.loads((root / "units.json").read_text(encoding="utf-8"))["units"]
            card_bars = _bars_dict(unit_api.bars(units_json))
            page_bars = _bars_dict(unit_api.bars(units_json))
            terminal = openclaw.progress_line(root)
            assert terminal == _canonical_line(expected_bars)
            assert card_bars == page_bars == _parse_progress(terminal) == expected
            for item in sent:
                assert item.text.splitlines()[-1] == terminal
                assert _parse_progress(item.text) == expected
            for item in sent:
                for line in item.text.splitlines():
                    assert not RULE_CODE.search(line) and not STEP_ID.search(line), line
                    assert not NUMBER_CODE.search(line) and not MODEL_ID.search(line), line
                    assert not UNIT_NAME.search(line), line
                    assert not PROGRESS_PATH.search(line), line
            for item in sent:
                if item.kind == "update":
                    if last_update is not None:
                        assert (datetime.fromisoformat(item.at) - last_update).total_seconds() >= 180
                    last_update = datetime.fromisoformat(item.at)
            if _expected == "update":
                assert [item.kind for item in sent] == ["update"]
            elif _expected == "lane_finished":
                assert sent and all(item.kind == "lane_finished" for item in sent)
            elif _expected == "none":
                assert sent == []

    updates = [item for item in events if item.kind == "update"]
    assert [int((datetime.fromisoformat(item.at) - BASE).total_seconds()) for item in updates] == [0, 180, 400]
    for before, after in zip(updates, updates[1:]):
        assert (datetime.fromisoformat(after.at) - datetime.fromisoformat(before.at)).total_seconds() >= 180
    lanes = [item.lane for item in events if item.kind == "lane_finished"]
    assert sorted(lanes) == sorted(["speech", "deck", "video", "sales_page", "checkout_page", "vsl_page"])
    speech = next(item for item in events if item.kind == "lane_finished" and item.lane == "speech")
    assert int((datetime.fromisoformat(speech.at) - BASE).total_seconds()) == 90
    assert speech.text.startswith("Your speech is finished.\n")
    assert units_total == 503
    for message in gateway.messages:
        assert not RULE_CODE.search(message) and not STEP_ID.search(message)
        assert not NUMBER_CODE.search(message) and not MODEL_ID.search(message)
        assert not UNIT_NAME.search(message)
        for line in message.splitlines():
            assert not PROGRESS_PATH.search(line), line


# ---- the gateway command and the module's own limits ------------------------------------------


def _fake_openclaw(tmp_path, exit_code=0):
    tmp_path.mkdir(parents=True, exist_ok=True)
    record = tmp_path / "gateway-args.json"
    helper = tmp_path / "fake_gateway.py"
    helper.write_text(
        "import json, pathlib, sys\n"
        f"pathlib.Path({str(record)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"if {exit_code!r}:\n"
        "    print('the fake gateway refused', file=sys.stderr)\n"
        "    raise SystemExit(" + str(exit_code) + ")\n"
        "print(json.dumps({'id': 'msg-7'}))\n", encoding="utf-8")
    wrapper = tmp_path / "openclaw"
    wrapper.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{helper}' \"$@\"\n", encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper, record


def test_command_gateway_uses_openclaw_message_send_only(tmp_path):
    wrapper, record = _fake_openclaw(tmp_path)
    gateway = openclaw.CommandGateway(target="chat-target", channel="demo-channel",
                                      account="acct", command=str(wrapper))
    sent = gateway.send("Hello there\nsecond line")
    args = json.loads(record.read_text(encoding="utf-8"))
    assert args[:2] == ["message", "send"] and "message" in args and args[args.index("--message") + 1] == (
        "Hello there\nsecond line")
    assert args[args.index("--target") + 1] == "chat-target"
    assert args[args.index("--channel") + 1] == "demo-channel"
    assert args[args.index("--account") + 1] == "acct"
    assert "--json" in args
    assert sent.message_id == "msg-7" and sent.text == "Hello there\nsecond line"

    bad, _ = _fake_openclaw(tmp_path / "bad", exit_code=3)
    with pytest.raises(openclaw.GatewayError):
        openclaw.CommandGateway(command=str(bad)).send("not delivered")


def test_the_module_parses_on_python_3_9_and_never_calls_a_chat_service_directly():
    source = SOURCE_PATH.read_text(encoding="utf-8")
    assert ast.parse(source, feature_version=(3, 9)) is not None
    assert "match " not in source
    lowered = source.lower()
    for forbidden in ("api.telegram", "telegram", "t.me/", "requests", "urllib", "http.client", "httpx", "socket"):
        assert forbidden not in lowered, forbidden
    assert not MODEL_ID.search(source)
    assert "def start" in source and "def progress_line" in source and "def progress_tick" in source
    assert "def format_decision" in source and "def handle_reply" in source and "def send_error" in source
