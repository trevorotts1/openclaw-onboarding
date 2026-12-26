"""START-RUN: a finished interview becomes a run at start, through the launcher's own path.

The person's way: the real deck-intake-driver walks every question and
--complete finalizes it (proven answers, signed transcript, complete ledger).
No RUN.json exists after that. Then the real launcher dispatch with
PRESENTATION_ENGINE=new must make the run and reach the first picture
request, with writers and the picture provider replaced by fakes (a
sitecustomize on PYTHONPATH for the runner subprocess: scripted writer,
fake picture makers, fake KIE transport under urlopen). No network beyond
loopback, no key, no paid call.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
DRIVER = SCRIPTS / "deck-intake-driver.py"
CHAT = "test-chat-1"

SCRIPT = {
    "presentation_type": "from_scratch",
    "topic": "How busy founders get their week back",
    "audience": "Busy founders who want calm, clear weeks",
    "goal": "book_call",
    "cta_action": "Book a free planning call",
    "tone": "Inspirational",
    "duration_min": "10",
    "source_kind": "start_fresh",
    "people_in_pictures": "no_people",
    "brand_primary": "none",
    "deliverables": "script",
    "client_notes": "Keep it warm and plain-spoken.",
    "look": "a",
    "title": "Your Calm Week",
    "picture_model": "sunburst",
    "run_mode": "standard",
    "pick_for_me": "no",
    "transformation_promise": "A calmer week in about 2 weeks.",
    "named_methodology": "The Calm Week Method",
}


def _driver_env(home: Path):
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "LANG": "en_US.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PRESENTATION_REQUESTER_CHAT_ID": CHAT,
        "PRESENTATION_RESOURCE_PROFILE_DIR": str(home / "profile"),
        "PRESENTATION_CAPACITY_CONFIG_DIR": str(home / "profile"),
        "PRESENTATION_PROVIDER_PROBES": "0",
        "PRESENTATION_MODEL_FRESHNESS": "0",
    }
    return env


def _call(run_dir: Path, env, *args):
    done = subprocess.run([sys.executable, str(DRIVER), "--run-dir", str(run_dir), *args],
                          env=env, capture_output=True, text=True, timeout=120)
    return done


def _answer(run_dir: Path, env, qid: str, text: str, counter: int, row_text=None) -> None:
    """One answer the proven way: an inbound row plus --owner-msg-id."""
    mid = "msg-%d" % counter
    inbox = run_dir / "working" / "interview" / "inbound_messages.jsonl"
    inbox.parent.mkdir(parents=True, exist_ok=True)
    with inbox.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"msg_id": mid, "id": mid, "chat_id": CHAT,
                             "text": row_text if row_text is not None else text}) + "\n")
    done = _call(run_dir, env, "--answer", qid, text, "--owner-msg-id", mid)
    assert done.returncode == 0, (qid, done.stdout[-600:], done.stderr[-600:])


def finished_interview(tmp_path: Path, script=None) -> Path:
    """Run the real driver to --complete. Returns the finished folder (no RUN.json)."""
    home = tmp_path / "home"
    home.mkdir()
    run_dir = tmp_path / "interview-run"
    run_dir.mkdir()
    env = _driver_env(home)
    answers = dict(SCRIPT)
    answers.update(script or {})
    counter = 0
    for _ in range(60):
        done = _call(run_dir, env, "--next")
        assert done.returncode == 0, done.stdout[-600:] + done.stderr[-600:]
        nxt = json.loads(done.stdout)
        if nxt.get("status") == "complete":
            break
        qid = nxt.get("question_id")
        assert qid, nxt
        if qid in answers:
            text = answers[qid]
        elif nxt.get("allowed_values"):
            text = str(nxt["allowed_values"][0])
        elif nxt.get("kind") == "integer":
            text = "20"
        else:
            text = "Client supplied " + qid
        counter += 1
        # The driver stores cta_action with its goal label in front
        # ("Book a call: ..."); the client's message carries that stored form.
        row_text = ("Book a call: " + text) if qid == "cta_action" else None
        _answer(run_dir, env, qid, text, counter, row_text=row_text)
    else:
        raise AssertionError("interview never reached complete-marker")
    done = _call(run_dir, env, "--complete")
    assert done.returncode == 0, done.stdout[-800:] + done.stderr[-800:]
    out = json.loads(done.stdout)
    assert out.get("status") == "complete", out
    assert (run_dir / "working" / "copy" / "intake.json").is_file()
    ledger = json.loads((run_dir / "working" / "interview" / "intake_ledger.json").read_text())
    assert ledger.get("status") == "complete" and ledger.get("complete") is True, ledger.get("status")
    transcript = json.loads((run_dir / "working" / "interview" / "intake_transcript.json").read_text())
    assert transcript.get("format") == "sp-intake-transcript-v1" and transcript.get("driver_signature"), transcript.keys()
    assert not (run_dir / "RUN.json").exists()
    return run_dir


# --- fakes for the runner subprocess (sitecustomize on PYTHONPATH) -----------------

FAKES = r'''
import io, json, os, re, struct, time, types

def _png(words):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 2560, 1440) + b"\x08\x02\x00\x00\x00" + words.encode()

def _scene(want):
    unit = "Warm window light settles across a quiet room with one clear idea on the desk. "
    return (unit * (want // len(unit) + 1))[:want] if want else unit

class _FakeKie:
    def __init__(self):
        self.n = 0
        self.log = os.environ.get("FAKEKIE_LOG", "")
    def _note(self, row):
        if self.log:
            with open(self.log, "a") as fh:
                fh.write(json.dumps(row) + "\n")
    def urlopen(self, req, timeout=None):
        import build_deck as bd
        url = req.full_url
        if url == bd.CREATE_URL:
            body = json.loads(req.data)
            self.n += 1
            task = "task-%d" % self.n
            self._note({"task": task, "model": body.get("model"), "prompt_len": len(body.get("input", {}).get("prompt", ""))})
            return io.BytesIO(json.dumps({"code": 200, "data": {"taskId": task}}).encode())
        if url.startswith(bd.POLL_URL):
            return io.BytesIO(json.dumps({"code": 200, "data": {"state": "success", "resultJson": json.dumps({"resultUrls": ["https://cdn.example/task-1.png"]})}}).encode())
        if url.startswith("https://cdn.example/"):
            return io.BytesIO(_png("task-1"))
        raise AssertionError("fake kie: unexpected url %s" % url)

class _FakeWriter:
    box = None
    mode = "standard"
    def writer_for(self, unit, rung):
        return self
    def room(self, in_flight):
        return 1000
    def limit(self):
        return 1000
    def write(self, shared, own, pictures=()):
        m = re.search(r"SLIDE (\d+) OF", own)
        if m:
            wanted = re.search(r"(?:in exactly|Add exactly) (\d+) (?:more )?characters", own)
            return types.SimpleNamespace(text=_scene(int(wanted.group(1)) if wanted else 19000))
        m = re.search(r"Check the words for slide (\d+)", own)
        if m:
            return types.SimpleNamespace(text=json.dumps({"passed": True, "problems": []}))
        m = re.search(r"Write the words for slide (\d+)", own)
        if m:
            return types.SimpleNamespace(text=json.dumps({
                "headline": "Clear Steps For Slide %s" % m.group(1),
                "subhead": "One small step you can take today.",
                "supporting": [],
                "presenter_note": "Say why this slide matters and what to do next."}))
        if "slide list" in own:
            slides = [{"slide": n, "title": "Slide %d title" % n, "purpose": "Make point %d clearly." % n,
                       "suggested_image": "A clear visual for slide %d." % n} for n in range(1, 21)]
            return types.SimpleNamespace(text=json.dumps({
                "title": "Your Calm Week",
                "research": {"key_points": ["Small cues win."], "audience_pains": ["They stop after a week."], "proof": ["A reader kept it."]},
                "arc": {"promise": "A steady rhythm.", "turning_point": "The first week.", "phases": {"opening": "Their story", "body": "The steps"}},
                "slides": slides}))
        if "offer planner" in shared or "What the buyer gets" in own:
            return types.SimpleNamespace(text=json.dumps({
                "offer": {"name": "The Calm Week Course", "price": "", "promise": "A calmer week.",
                          "what_you_get": ["Five short lessons"], "proof": [], "guarantee": "", "honest_scarcity": "", "close": "Book a call."},
                "research": {"key_points": ["Small cues win."]}}))
        return types.SimpleNamespace(text=("This is the talk, written plainly and warmly, slide by slide. " * 40))

def _patch():
    import build_deck
    build_deck._open_keyed = build_deck._open_download = _FakeKie().urlopen
    try:
        from runner import writer_client
        writer_client.WriterClient.detect = classmethod(lambda cls, mode=None, **kw: _FakeWriter())
    except Exception:
        pass
    try:
        from runner.lanes import pictures
        def fake_makers(run_dir, kind="slide"):
            pair = [{"model": "gpt-image-2-6/sunburst-text-to-image"},
                    {"model": "gpt-image-2-6/sunburst-image-to-image", "photo_field": "input_urls",
                     "most_photos": 16, "quality": "high", "output_format": None, "longest_prompt": 20000,
                     "text_to_image": "gpt-image-2-6/sunburst-text-to-image",
                     "image_to_image": "gpt-image-2-6/sunburst-image-to-image"}]
            first = dict(pair[1]); first["text_to_image"] = pair[0]["model"]
            return {"model": first["text_to_image"], "first": first, "second": first, "note": ""}
        pictures.choose_makers = fake_makers
    except Exception:
        pass

_patch()
'''


def _kill_groups(run_dir: Path) -> None:
    pids = set()
    for name in (".engine.pid", "runner.lock", "runner.pid"):
        path = run_dir / name
        if path.is_file():
            try:
                pids.add(int(path.read_text().split()[0]))
            except (ValueError, IndexError, OSError):
                pass
    for pid in pids:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    os.kill(pid, sig)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
            time.sleep(0.2)


@pytest.fixture
def fake_env(tmp_path, monkeypatch):
    fake_dir = tmp_path / "fakes"
    fake_dir.mkdir()
    (fake_dir / "sitecustomize.py").write_text(FAKES)
    log = tmp_path / "fakekie.jsonl"
    monkeypatch.setenv("PYTHONPATH", str(fake_dir) + os.pathsep + str(SCRIPTS))
    monkeypatch.setenv("FAKEKIE_LOG", str(log))
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(tmp_path / "counter"))
    monkeypatch.setenv("KIE_API_KEY", "not-a-real-key-start-run")
    monkeypatch.setenv("PRESENTATION_ENGINE", "new")
    return log


def test_finished_interview_start_makes_run_and_reaches_first_picture(tmp_path, fake_env):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_interview(tmp_path)
    from presentation_job.launcher import dispatch_new

    pid = dispatch_new(str(run_dir), "operator", "standard")
    try:
        assert pid > 0, "launcher dispatch_new gave back %r" % pid
        deadline = time.time() + 120
        seen = []
        while time.time() < deadline:
            if fake_env.is_file():
                seen = [json.loads(l) for l in fake_env.read_text().splitlines() if l.strip()]
                if seen:
                    break
            time.sleep(0.5)
        assert seen, (
            "no picture request reached the fake provider; RUN.json exists=%s; pin exists=%s"
            % ((run_dir / "RUN.json").exists(), (run_dir / "plan" / "picture_model.json").exists()))
        assert (run_dir / "plan" / "picture_model.json").is_file(), "picture makers were never pinned"
        run = json.loads((run_dir / "RUN.json").read_text())
        assert run["title"] == "Your Calm Week", run
        assert run["asked"] == ["plan", "deck", "speech"], run["asked"]
        assert run["mode"] == "standard", run
        assert run["pick_for_me"] is False, run
        assert run["models"].get("picture_model") == "sunburst", run["models"]
        pinned = json.loads((run_dir / "plan" / "intake.json").read_text())
        source = json.loads((run_dir / "working" / "copy" / "intake.json").read_text())
        assert pinned == source
    finally:
        _kill_groups(run_dir)


def partial_interview(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    run_dir = tmp_path / "partial-run"
    run_dir.mkdir(exist_ok=True)
    env = _driver_env(home)
    counter = 0
    for _ in range(3):
        nxt = json.loads(_call(run_dir, env, "--next").stdout)
        qid = nxt["question_id"]
        counter += 1
        _answer(run_dir, env, qid, SCRIPT.get(qid, "Client supplied " + qid), counter)
    return run_dir


def test_unfinished_interview_is_refused_and_starts_nothing(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = partial_interview(tmp_path)
    from runner import engine_switch
    from runner.doors import openclaw
    from runner.run_folder import ensure_run_from_interview

    with pytest.raises(FileNotFoundError, match="not a run yet"):
        ensure_run_from_interview(run_dir)
    with pytest.raises(FileNotFoundError, match="not a run yet"):
        openclaw.start(run_dir)
    assert engine_switch.start_new_runner(run_dir, sys.executable) == -1
    assert not (run_dir / "RUN.json").exists()
    assert not (run_dir / ".engine.pid").exists()


def test_two_starts_at_once_make_one_run_and_leave_it_alone(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_interview(tmp_path)
    from concurrent.futures import ThreadPoolExecutor

    from runner.run_folder import ensure_run_from_interview

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: ensure_run_from_interview(run_dir), range(4)))
    assert results == [run_dir.resolve()] * 4
    run = json.loads((run_dir / "RUN.json").read_text())
    assert run["asked"] == ["plan", "deck", "speech"] and run["title"] == "Your Calm Week"
    run["title"] = "Changed By Hand"
    (run_dir / "RUN.json").write_text(json.dumps(run))
    ensure_run_from_interview(run_dir)
    assert json.loads((run_dir / "RUN.json").read_text())["title"] == "Changed By Hand"


SIG_SCRIPT = {
    "sp_mode": "QUICK",
    "q1": "The Signature Talk",
    "q2": "no",
    "q3": "They start strong and stop by Friday.",
    "q4": "The winter everything felt stuck, then one small cue changed the mornings.",
    "q5": "Five small steps that keep a habit alive",
    "q6": "no",
    "q7": "The Quiet Habit Course",
    "q8": "Keep it plain and warm.",
    "signature_frame": "original",
}


def finished_signature_interview(tmp_path: Path) -> Path:
    home = tmp_path / "sig-home"
    home.mkdir()
    keys = home / "sp-keys.json"
    keys.write_text(json.dumps({"current_key": "ab" * 32, "current_key_id": "start-run-test-key",
                                "rotation_started_at": "2000-01-01T00:00:00Z"}))
    env = _driver_env(home)
    env["PRESENTATION_SP_TURN_LEDGER_KEYS_FILE"] = str(keys)
    run_dir = tmp_path / "signature-run"
    run_dir.mkdir()
    counter = 0
    for _ in range(40):
        done = _call(run_dir, env, "--signature", "--sig-next")
        assert done.returncode in (0, 4), done.stdout[-600:] + done.stderr[-600:]
        nxt = json.loads(done.stdout)
        if nxt.get("status") in ("complete", "needs_attention"):
            break
        qid = nxt.get("question_id") or nxt.get("id")
        assert qid, nxt
        text = SIG_SCRIPT.get(qid, "no")
        counter += 1
        mid = "msg-%d" % counter
        inbox = run_dir / "working" / "interview" / "inbound_messages.jsonl"
        inbox.parent.mkdir(parents=True, exist_ok=True)
        with inbox.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"msg_id": mid, "id": mid, "chat_id": CHAT, "text": text}) + "\n")
        done = _call(run_dir, env, "--signature", "--sig-answer", qid, text, "--owner-msg-id", mid)
        assert done.returncode in (0, 4) and '"error"' not in done.stdout, (qid, done.stdout[-600:], done.stderr[-600:])
        payload = json.loads(done.stdout or "{}")
        if payload.get("status") == "complete":
            break
    assert (run_dir / "working" / "copy" / "sp_intake.json").is_file(), "signature record was not written"
    assert not (run_dir / "RUN.json").exists()
    return run_dir


def test_signature_interview_start_makes_run(tmp_path):
    # The spawn side is proven by the main test; here the Signature mapping is the
    # point (a real runner with no writer key would idle on its first question).
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_signature_interview(tmp_path)
    from runner.run_folder import ensure_run_from_interview

    assert ensure_run_from_interview(run_dir) == run_dir.resolve()
    run = json.loads((run_dir / "RUN.json").read_text())
    assert run["title"] == "The Signature Talk", run
    assert run["asked"] == ["plan", "deck", "speech"], run["asked"]
    assert run["mode"] is None and "pick_for_me" not in run and run["models"] == {}, run
    assert json.loads((run_dir / "plan" / "sp_intake.json").read_text()) == \
        json.loads((run_dir / "working" / "copy" / "sp_intake.json").read_text())
    assert (run_dir / "plan" / "sp_structure.json").is_file()
    assert (run_dir / "plan" / "intake.json").is_file()


# --- second round: a tick buys only what it names -------------------------------------

def _seed_outline(run_dir: Path) -> None:
    slides = [{"slide": n, "title": "Slide %d" % n, "body": "Points for slide %d." % n,
               "purpose": "Make point %d land." % n, "suggested_image": "A clear visual.",
               "phase": "body", "tags": []} for n in (1, 2)]
    (run_dir / "plan" / "outline.json").write_text(
        json.dumps({"title": "Seeded Talk", "minutes": 10, "slides": slides}) + "\n")


def _speech_unit_names(run_dir: Path, asked):
    from runner.lanes import speech

    return [unit.name for unit in speech.units(run_dir, asked)]


def _no_fish_needed(run_dir: Path) -> None:
    from runner import preflight

    report = preflight.check(run_dir, probe=lambda tool: tool != "fish_audio_key")
    assert not [m for m in report.missing if m.tool == "fish_audio_key"], report.missing


def test_chat_interview_saves_the_picked_look_and_people_cast(tmp_path):
    """A chat interview keeps the look and people answers: the slides use the picked look."""
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_interview(tmp_path, script={
        "look": "b", "people_in_pictures": "audience", "people_who": "mostly_women"})
    from runner.lanes import prompts
    from runner.run_folder import ensure_run_from_interview

    ensure_run_from_interview(run_dir)
    style = json.loads((run_dir / "plan" / "style.json").read_text(encoding="utf-8"))
    assert style == {"family": "Montserrat",
                     "palette": {"background": "#FFF7F2", "primary": "#C8104E",
                                 "secondary": "#231F20", "ink": "#231F20"},
                     "look": "b", "set": 1, "label": "Bold Crimson"}, style
    assert prompts._style_for(run_dir)["palette"]["primary"] == "#C8104E"
    cast = json.loads((run_dir / "plan" / "cast.json").read_text(encoding="utf-8"))
    expected = [{"role": "a listener", "descriptor": "a woman in her forties"}]
    assert cast["default"] == expected, cast
    assert prompts._cast_for(run_dir, 1, {}, {}) == expected


def test_chat_interview_with_no_people_writes_no_cast_and_keeps_look_a(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_interview(tmp_path, script={"look": "a", "people_in_pictures": "no_people"})
    from runner.run_folder import ensure_run_from_interview

    ensure_run_from_interview(run_dir)
    style = json.loads((run_dir / "plan" / "style.json").read_text(encoding="utf-8"))
    assert style["look"] == "a" and style["label"] == "Warm Ivory"
    assert style["palette"]["primary"] == "#C9A24B"
    assert not (run_dir / "plan" / "cast.json").exists()


def test_second_round_script_only_buys_no_voice(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_interview(tmp_path)  # driver answers: deliverables "script"
    from runner.lanes import speech
    from runner.run_folder import ensure_run_from_interview

    ensure_run_from_interview(run_dir)
    run = json.loads((run_dir / "RUN.json").read_text())
    assert run["asked"] == ["plan", "deck", "speech"], run["asked"]
    _seed_outline(run_dir)
    names = _speech_unit_names(run_dir, run["asked"])
    assert not [n for n in names if n.startswith("voice/")], names
    assert "tag/speech" not in names, names
    for want in ("script/slide-001", "stitch/speech", "teleprompter/speech",
                 "pdf/speech", "guide/speech"):
        assert want in names, names
    assert speech.voice_line(run_dir, run["asked"]) is None
    _no_fish_needed(run_dir)


def test_second_round_signature_without_ticks_buys_no_voice(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_signature_interview(tmp_path)
    from runner.lanes import speech
    from runner.run_folder import ensure_run_from_interview

    ensure_run_from_interview(run_dir)
    run = json.loads((run_dir / "RUN.json").read_text())
    assert run["asked"] == ["plan", "deck", "speech"], run["asked"]
    _seed_outline(run_dir)
    names = _speech_unit_names(run_dir, run["asked"])
    assert not [n for n in names if n.startswith("voice/")], names
    assert "tag/speech" not in names, names
    assert "script/slide-001" in names and "stitch/speech" in names, names
    assert speech.voice_line(run_dir, run["asked"]) is None
    _no_fish_needed(run_dir)


def test_second_round_unsigned_signature_tells_the_true_reason(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    run_dir = finished_signature_interview(tmp_path)
    # Ledger complete and record whole, but the transcript carries no signature:
    # what --sig-complete leaves when this computer cannot sign (it only warns).
    transcript_path = run_dir / "working" / "interview" / "intake_transcript.json"
    transcript = json.loads(transcript_path.read_text())
    assert transcript.get("driver_signature")
    transcript["driver_signature"] = ""
    transcript_path.write_text(json.dumps(transcript))
    from runner.run_folder import ensure_run_from_interview

    with pytest.raises(FileNotFoundError) as raised:
        ensure_run_from_interview(run_dir)
    words = str(raised.value)
    assert "sign" in words.lower(), words
    assert "Finish the questions first" not in words, words
    assert not (run_dir / "RUN.json").exists()


def _manual_run(tmp_path: Path, intake: dict, asked=("speech",)) -> Path:
    from runner.run_folder import RunFolder

    run_dir = tmp_path / "manual-run"
    RunFolder.create(run_dir, run="run-1", title="Manual Talk", asked=list(asked))
    (run_dir / "plan" / "intake.json").write_text(json.dumps(intake) + "\n")
    _seed_outline(run_dir)
    return run_dir


def test_second_round_voice_and_video_ticks_still_buy_voice(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    from runner.lanes import speech

    voiced = _manual_run(tmp_path / "v", {"deliverables": ["script", "voice"]})
    assert [n for n in _speech_unit_names(voiced, ["speech"]) if n.startswith("voice/")]
    assert speech.voice_line(voiced, ["speech"]) is not None
    video = _manual_run(tmp_path / "vd", {"deliverables": ["video"]}, asked=("video",))
    assert [n for n in _speech_unit_names(video, ["video"]) if n.startswith("voice/")]
    assert speech.voice_line(video, ["video"]) is not None


def test_second_round_other_caller_without_deliverables_answer_behaves_as_today(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    # No deliverables answer at all: the lane name alone carries the voice, as today.
    plain = _manual_run(tmp_path, {"title": "No Ticks Recorded"})
    assert [n for n in _speech_unit_names(plain, ["speech"]) if n.startswith("voice/")]

