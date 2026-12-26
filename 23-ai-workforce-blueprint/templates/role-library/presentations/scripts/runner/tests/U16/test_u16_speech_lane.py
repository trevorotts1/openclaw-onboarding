"""U16 speech and voice lane: script units, stitch pass, Fish tags, voice requests and failure paths,
speech PDF, teleprompter and presenter guide wrapped from the existing department scripts."""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

from harness import (FakeFish, FakeProgram, SCRIPTS, StrongWriter, BulkWriter, flag,  # noqa: E402
                     fishless_env, make_given, make_run, plain, real_program, run_unit,
                     speech, unit_named)
from runner import unit_api  # noqa: E402
from runner.unit_api import Done, Failed  # noqa: E402

import build_teleprompter  # noqa: E402
import speech_fish_tag  # noqa: E402


def slide_inputs(run_dir, words=60):
    """Write one plain script file per slide and return the runner's `given.inputs`."""
    plan = speech._plan(run_dir)
    inputs, texts = {}, {}
    for slide in plan.slides:
        text = ("slide%d " % slide.number) + " ".join(["steady"] * (words - 1)) + "."
        path = run_dir / "speech" / ("slide-%03d.txt" % slide.number)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        inputs["script/slide-%03d" % slide.number] = path
        texts[slide.number] = text
    return inputs, texts


def stitch_markdown(run_dir, words=60):
    inputs, texts = slide_inputs(run_dir, words=words)
    plan = speech._plan(run_dir)
    md = speech._render_speech(plan, texts)
    path = run_dir / "speech" / "presenters-speech.md"
    path.write_text(md, encoding="utf-8")
    return path, md, inputs, plan


def tagged_markdown(count=3):
    lines = ["# PRESENTER'S SPEECH -- The Quiet Habit",
             "DURATION_MIN: 20 | SPOKEN_RATE_WPM: 130", ""]
    for n in range(1, count + 1):
        lines += ["## Slide %d -- Talk point %d  (TEACH)" % (n, n),
                  "> STAGE: TEACH  KIND: normal  BUDGET: 10w  ACTUAL: 4w  SECONDS: 2s", "",
                  "[warm and credible] Slide %d words. [pause]" % n, "", "---", ""]
    return "\n".join(lines)


# ---- the lane's units ----------------------------------------------------------------------------

def test_units_declare_the_lane_contract_for_speech_and_video(tmp_path):
    run_dir = make_run(tmp_path, count=12, asked=["speech"])
    units = speech.units(run_dir, ["speech"])
    names = [u.name for u in units]
    assert names == (
        ["script/slide-%03d" % n for n in range(1, 13)]
        + ["stitch/speech", "tag/speech"]
        + ["voice/slide-%03d" % n for n in range(1, 13)]
        + ["teleprompter/speech", "pdf/speech", "guide/speech"])
    by_name = {u.name: u for u in units}
    assert all(u.lane == "speech" for u in units)
    assert by_name["script/slide-001"].kind == "bulk"
    assert by_name["stitch/speech"].kind == "strong"
    assert by_name["tag/speech"].kind == "local"
    assert by_name["voice/slide-001"].kind == "voice"
    assert by_name["teleprompter/speech"].kind == "local"
    assert by_name["pdf/speech"].kind == "local"
    assert by_name["guide/speech"].kind == "local"
    assert by_name["stitch/speech"].needs == tuple("script/slide-%03d" % n for n in range(1, 13))
    assert by_name["tag/speech"].needs == ("stitch/speech",)
    assert by_name["voice/slide-004"].needs == ("script/slide-004", "tag/speech")
    assert callable(by_name["voice/slide-004"].at_once)
    assert by_name["voice/slide-004"].makes == "audio/slide-004.mp3"
    assert by_name["teleprompter/speech"].makes == "delivery/teleprompter.html"
    assert by_name["pdf/speech"].makes == "delivery/speech.pdf"
    assert by_name["guide/speech"].makes == "delivery/presenter-guide.pdf"
    assert by_name["voice/slide-004"].at_once() == 5
    # The same units come back for a video-only run (video needs the spoken script and its voice).
    assert [u.name for u in speech.units(run_dir, ["video"])] == names


# ---- script/slide-NNN ----------------------------------------------------------------------------

def test_script_unit_asks_for_one_small_pack_and_saves_the_spoken_words(tmp_path):
    run_dir = make_run(tmp_path, count=30, asked=["speech"])
    unit = unit_named("script/slide-002", run_dir)
    writer = BulkWriter()
    result, _ = run_unit(unit, run_dir, writer=writer,
                         inputs={"plan/outline": run_dir / "plan" / "outline.json"})
    assert result == Done("speech/slide-002.txt")
    text = (run_dir / "speech" / "slide-002.txt").read_text(encoding="utf-8")
    assert text.endswith("\n") and text.strip()
    words = len(text.split())
    budget = speech._plan(run_dir).slides[1].budget
    assert int(budget * 0.8) <= words <= int(budget * 1.5) + 25
    call = writer.calls[0]
    assert call["shared"] == speech.SHARED_SCRIPT
    own = call["own"]
    assert "Slide 2 of 30: Talk point 2" in own
    assert "Slide before this one: Talk point 1" in own and "Slide after this one: Talk point 3" in own
    assert "Write about %d words" % budget in own
    assert "Small steps keep the promise you made to yourself." in own
    assert "The last try did not work" not in own
    assert len(own) < 15000, "one slide's own pack stays small"
    assert "[square bracket] voice tags" in call["shared"]
    assert "[" not in own

    again, _ = run_unit(unit, run_dir, writer=BulkWriter(),
                        inputs={"plan/outline": run_dir / "plan" / "outline.json"})
    assert again == Done("speech/slide-002.txt")
    assert (run_dir / "speech" / "slide-002.txt").read_text(encoding="utf-8") == text

    _, _ = run_unit(unit, run_dir, writer=writer, last_reason="it came back too short",
                    inputs={"plan/outline": run_dir / "plan" / "outline.json"})
    assert "The last try did not work: it came back too short" in writer.calls[-1]["own"]


def test_script_unit_failures_are_plain_and_keep_codes_in_detail(tmp_path):
    run_dir = make_run(tmp_path, count=24, asked=["speech"])
    unit = unit_named("script/slide-001", run_dir)
    inputs = {"plan/outline": run_dir / "plan" / "outline.json"}

    for words, expect in ((lambda own, want: "", "came back empty"),
                          (lambda own, want: "too few words", "came back too short"),
                          (lambda own, want: " ".join(["word"] * (want * 3 + 50)), "came back too long")):
        result, _ = run_unit(unit, run_dir, writer=BulkWriter(words=words), inputs=inputs)
        assert isinstance(result, Failed)
        assert expect in plain(result.reason)
        assert result.detail
        assert not (run_dir / "speech" / "slide-001.txt").exists()

    result, _ = run_unit(unit, run_dir, writer=None, inputs=inputs)
    assert isinstance(result, Failed) and "writing service is not ready" in plain(result.reason)

    fenced = BulkWriter(words=lambda own, want: "```text\n" + " ".join(["word"] * want) + "\n```")
    result, _ = run_unit(unit, run_dir, writer=fenced, inputs=inputs)
    assert result == Done("speech/slide-001.txt")
    assert not (run_dir / "speech" / "slide-001.txt").read_text().startswith("```")


# ---- stitch/speech --------------------------------------------------------------------------------

def test_stitch_writes_the_canonical_speech_and_applies_one_smoothing_pass(tmp_path):
    run_dir = make_run(tmp_path, count=30, asked=["speech"])
    inputs, texts = slide_inputs(run_dir, words=240)
    plan = speech._plan(run_dir)
    smoothed = "Smoothed opening words " + " ".join(["flow"] * 237) + "."
    strong = StrongWriter(changes=[{"slide": 2, "text": smoothed}])
    unit = unit_named("stitch/speech", run_dir)
    result, _ = run_unit(unit, run_dir, writer=strong, inputs=inputs)
    assert result == Done("speech/presenters-speech.md")
    md = (run_dir / "speech" / "presenters-speech.md").read_text(encoding="utf-8")
    assert md.startswith("# PRESENTER'S SPEECH -- The Quiet Habit\n")
    assert "DURATION_MIN: 45 | SPOKEN_RATE_WPM: 130" in md
    assert "WITHIN_10PCT_BAND: true" in md
    assert "BUILD_AT" not in md, "the same unit must make the same bytes every time"
    headers = re.findall(r"^## Slide (\d+) -- (.+?)  \((\w+)\)$", md, re.M)
    assert [int(n) for n, _, _ in headers] == list(range(1, 31))
    assert [(title, stage) for _, title, stage in headers] == [(s.title, s.stage) for s in plan.slides]
    assert len(re.findall(r"^> STAGE: \w+  KIND: \w+  BUDGET: \d+w  ACTUAL: \d+w  SECONDS: \d+s$",
                          md, re.M)) == 30
    assert smoothed in md and texts[1] in md
    parsed = build_teleprompter.parse_speech(md)
    assert parsed["deck_title"] == "The Quiet Habit" and len(parsed["slides"]) == 30
    assert "Smoothed opening words" in " ".join(b["text"] for b in parsed["slides"][1]["blocks"])

    call = strong.calls[0]
    assert call["shared"] == speech.SHARED_STITCH
    assert "Slide 1" in call["own"] and "Slide 30" in call["own"] and texts[1] in call["own"]
    assert "Answer with one JSON object only" in call["own"]
    assert "The last try did not work" not in call["own"]

    first = md
    again, _ = run_unit(unit, run_dir, writer=StrongWriter(
        changes=[{"slide": 2, "text": smoothed}]), inputs=inputs)
    assert again == Done("speech/presenters-speech.md")
    assert (run_dir / "speech" / "presenters-speech.md").read_text(encoding="utf-8") == first

    strong2 = StrongWriter(changes=[])
    _, _ = run_unit(unit, run_dir, writer=strong2, inputs=inputs,
                    last_reason="a join was changed wrongly")
    assert "The last try did not work: a join was changed wrongly" in strong2.calls[0]["own"]


@pytest.mark.parametrize("writer", [
    StrongWriter(raw="not json at all"),
    StrongWriter(raw='{"other": []}'),
    StrongWriter(changes={"slide": 1}),
    StrongWriter(changes=[{"slide": 99, "text": "x"}]),
    StrongWriter(changes=[{"slide": 1, "text": "   "}]),
    StrongWriter(changes=[{"slide": 1, "text": "a"}, {"slide": 1, "text": "b"}]),
    StrongWriter(changes="nope"),
])
def test_stitch_refuses_an_answer_it_cannot_use_plainly(tmp_path, writer):
    run_dir = make_run(tmp_path, count=12, asked=["speech"])
    inputs, _ = slide_inputs(run_dir, words=30)
    unit = unit_named("stitch/speech", run_dir)
    result, _ = run_unit(unit, run_dir, writer=writer, inputs=inputs)
    assert isinstance(result, Failed)
    plain(result.reason)
    assert result.detail
    assert not (run_dir / "speech" / "presenters-speech.md").exists()


def test_stitch_fails_plainly_with_no_writer_or_a_missing_script(tmp_path):
    run_dir = make_run(tmp_path, count=12, asked=["speech"])
    inputs, _ = slide_inputs(run_dir, words=30)
    unit = unit_named("stitch/speech", run_dir)
    result, _ = run_unit(unit, run_dir, writer=None, inputs=inputs)
    assert isinstance(result, Failed) and "writing service is not ready" in plain(result.reason)
    missing = dict(inputs)
    missing.pop("script/slide-004")
    result, _ = run_unit(unit, run_dir, writer=StrongWriter(), inputs=missing)
    assert isinstance(result, Failed) and "missing its words" in plain(result.reason)


# ---- tag/speech -----------------------------------------------------------------------------------

def test_tag_unit_runs_the_existing_fish_tag_script_and_keeps_every_word(tmp_path):
    run_dir = make_run(tmp_path, count=30, asked=["speech"])
    speech_path, md, _, _ = stitch_markdown(run_dir, words=60)
    unit = unit_named("tag/speech", run_dir)
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path})
    assert result == Done("speech/presenters-speech-tagged.md")
    tagged = (run_dir / "speech" / "presenters-speech-tagged.md").read_text(encoding="utf-8")
    assert len(tagged) > len(md)
    assert re.search(r"\[[a-z][^\]]*\]", tagged), "Fish bracket tags were added"
    assert tagged.count("## Slide ") == 30
    assert speech_fish_tag.verify_strip_equals_source(tagged, md), "tags never change the words"
    assert not [p for p in (run_dir / "speech").iterdir() if p.name.startswith(".tag-")]


def test_tag_unit_failure_is_plain_and_cleans_up(tmp_path):
    run_dir = make_run(tmp_path, count=12, asked=["speech"])
    speech_path, _, _, _ = stitch_markdown(run_dir, words=40)
    unit = unit_named("tag/speech", run_dir)
    fake = FakeProgram(code=3, stderr="tagged output below the 2,048-byte floor")
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=fake)
    assert isinstance(result, Failed)
    assert "voice expression marks" in plain(result.reason)
    assert "exit 3" in result.detail and "floor" in result.detail
    assert len(fake.calls) == 1 and str(speech.SPEECH_TAG_SCRIPT) in fake.calls[0]
    assert not (run_dir / "speech" / "presenters-speech-tagged.md").exists()
    assert not [p for p in (run_dir / "speech").iterdir() if p.name.startswith(".tag-")]

    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": run_dir / "speech" / "absent.md"})
    assert isinstance(result, Failed) and "voice marks" in plain(result.reason)


# ---- teleprompter, speech PDF and presenter guide -------------------------------------------------

def test_teleprompter_unit_runs_the_real_builder(tmp_path):
    run_dir = make_run(tmp_path, count=30, intake_extra={"company_name": "Quiet Co"})
    speech_path, _, _, _ = stitch_markdown(run_dir, words=60)
    unit = unit_named("teleprompter/speech", run_dir)
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path})
    assert result == Done("delivery/teleprompter.html")
    html = (run_dir / "delivery" / "teleprompter.html").read_text(encoding="utf-8")
    assert len(html.encode("utf-8")) >= 20000
    assert build_teleprompter.verify_teleprompter_html(html) == []
    assert '"deck_title": "The Quiet Habit"' in html and "Quiet Co" in html
    assert "steady" in html
    assert not [p for p in (run_dir / "speech").iterdir() if p.name.startswith(".teleprompter-")]
    assert not list((run_dir / "delivery").glob(".part-*"))

    broken = FakeProgram(code=2, stderr="no slides could be parsed")
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=broken)
    assert isinstance(result, Failed)
    assert "could not make the teleprompter" in plain(result.reason)
    assert "exit 2" in result.detail
    assert not list((run_dir / "delivery").glob(".part-*"))


def test_speech_pdf_unit_wraps_the_chain_and_cleans_up_its_staging(tmp_path):
    run_dir = make_run(tmp_path, count=30)
    speech_path, _, _, _ = stitch_markdown(run_dir, words=60)
    seen = {}

    def program(argv):
        args = [str(a) for a in argv]
        seen["argv"] = args
        seen["intake"] = json.loads(Path(flag(args, "--intake")).read_text(encoding="utf-8"))
        seen["arc"] = json.loads(Path(flag(args, "--arc")).read_text(encoding="utf-8"))
        seen["staging"] = str(Path(flag(args, "--out")).parent)
        Path(flag(args, "--out")).write_text("{}", encoding="utf-8")
        Path(flag(args, "--pdf-out")).write_bytes(b"%PDF-1.4 fake speech")
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    unit = unit_named("pdf/speech", run_dir)
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=program)
    assert result == Done("delivery/speech.pdf")
    assert (run_dir / "delivery" / "speech.pdf").read_bytes() == b"%PDF-1.4 fake speech"
    args = seen["argv"]
    assert args[0] == sys.executable and args[1] == str(speech.SPEECH_PDF_SCRIPT)
    assert args[args.index("--speech") + 1] == str(speech_path)
    assert seen["intake"]["title"] == "The Quiet Habit"
    assert seen["arc"]["stage_labels"]["OFFER"] == "The Offer & Value Stack"
    assert seen["staging"].startswith(str(run_dir / "speech"))
    assert not Path(seen["staging"]).exists(), "staging is removed after the unit"
    assert not list((run_dir / "delivery").glob(".part-*"))

    (run_dir / "delivery" / "speech.pdf").unlink()
    broken = FakeProgram(code=1, stderr="ModuleNotFoundError: reportlab")
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=broken)
    assert isinstance(result, Failed)
    reason = plain(result.reason)
    assert "could not make the speech PDF" in reason
    assert "missing" in reason and "ReportLab" in reason
    assert "exit 1" in result.detail and "reportlab" in result.detail
    assert not (run_dir / "delivery" / "speech.pdf").exists()
    assert not list((run_dir / "delivery").glob(".part-*"))


def test_presenter_guide_unit_stages_the_working_tree_and_saves_the_pdf(tmp_path):
    run_dir = make_run(tmp_path, count=30)
    speech_path, md, _, _ = stitch_markdown(run_dir, words=60)
    seen = {}

    def program(argv):
        args = [str(a) for a in argv]
        stage = Path(flag(args, "--run-dir"))
        seen["script"] = args[1]
        seen["stage"] = str(stage)
        seen["speech"] = (stage / "working" / "deliverables" / "PRESENTERS-SPEECH.md").read_text(
            encoding="utf-8")
        seen["intake"] = json.loads((stage / "working" / "copy" / "intake.json").read_text(
            encoding="utf-8"))
        made = stage / "working" / "deliverables" / "PRESENTER-GUIDE.pdf"
        made.write_bytes(b"%PDF-1.4 fake guide")
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    unit = unit_named("guide/speech", run_dir)
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=program)
    assert result == Done("delivery/presenter-guide.pdf")
    assert (run_dir / "delivery" / "presenter-guide.pdf").read_bytes() == b"%PDF-1.4 fake guide"
    assert seen["script"] == str(speech.PRESENTER_GUIDE_SCRIPT)
    assert seen["speech"] == md and seen["intake"]["title"] == "The Quiet Habit"
    assert not Path(seen["stage"]).exists()
    assert not list((run_dir / "delivery").glob(".part-*"))

    (run_dir / "delivery" / "presenter-guide.pdf").unlink()
    broken = FakeProgram(code=1, stderr="ModuleNotFoundError: reportlab")
    result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=broken)
    assert isinstance(result, Failed)
    reason = plain(result.reason)
    assert "could not make the presenter guide" in reason
    assert "missing" in reason and "ReportLab" in reason
    assert "exit 1" in result.detail
    assert not (run_dir / "delivery" / "presenter-guide.pdf").exists()


def test_missing_reportlab_names_what_is_missing_in_plain_words(tmp_path):
    """The real Python error when ReportLab is absent: both PDF units say what is missing."""
    run_dir = make_run(tmp_path, count=30)
    speech_path, _, _, _ = stitch_markdown(run_dir, words=60)
    real_error = "ModuleNotFoundError: No module named 'reportlab'"
    for unit_name, words in (("pdf/speech", "speech PDF"), ("guide/speech", "presenter guide")):
        broken = FakeProgram(code=1, stderr=real_error)
        unit = unit_named(unit_name, run_dir)
        result, _ = run_unit(unit, run_dir, inputs={"stitch/speech": speech_path}, run_program=broken)
        assert isinstance(result, Failed)
        reason = plain(result.reason)
        assert "could not make the %s" % words in reason
        assert "missing" in reason and "ReportLab" in reason
        assert real_error in result.detail


# ---- voice/slide-NNN ------------------------------------------------------------------------------

def voice_run(tmp_path, monkeypatch, fake, *, intake=None, unit_name="voice/slide-001",
              tagged=None, open_tag=None, write_line_hook=None):
    run_dir = make_run(tmp_path, count=30, asked=["speech"], intake=intake or {
        "voice": "studio", "studio_voice_id": "studio-voice-7",
        "speech_speed_preference": "fast", "deliverables": ["script", "voice"]})
    path = run_dir / "speech" / "presenters-speech-tagged.md"
    path.write_text(tagged if tagged is not None else tagged_markdown(3), encoding="utf-8")
    fishless_env(monkeypatch, base_url=fake.url, key="fake-fish-key-not-real", voice="own-voice-1")
    unit = unit_named(unit_name, run_dir)
    lines = []

    def write_line(line):
        if write_line_hook is not None:
            write_line_hook(line)
        lines.append(dict(line))

    given = make_given(unit, run_dir, inputs={"tag/speech": path}, lines=lines,
                       open_tag=open_tag, write_line=write_line)
    result = unit_api.run_once(given)
    return result, lines, run_dir, unit


def test_voice_unit_sends_the_chosen_voice_pace_model_and_tagged_words(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        seen_at_submit = []

        def hook(line):
            if line["event"] == "submitting":
                seen_at_submit.append(fake.seen)
        result, lines, run_dir, unit = voice_run(tmp_path, monkeypatch, fake,
                                                 write_line_hook=hook)
        assert isinstance(result, Done) and result.file == "audio/slide-001.mp3"
        assert seen_at_submit == [0], "the intent is on the ledger before the paid call"
        assert [line["event"] for line in lines] == ["submitting"]
        tag = lines[0]["tag"]
        assert isinstance(tag, str) and len(tag) >= 16 and lines[0]["rung"] == 1
        assert lines[0]["lane"] == "speech" and lines[0]["unit"] == "voice/slide-001"
        assert fake.seen == 1 and len(fake.calls) == 1
        call = fake.calls[0]
        assert call["model"] == speech._fish_model()
        assert call["body"]["text"] == "[warm and credible] Slide 1 words. [pause]"
        assert call["body"]["reference_id"] == "studio-voice-7"
        assert call["body"]["format"] == "mp3" and call["body"]["mp3_bitrate"] == 192
        assert call["body"]["prosody"]["speed"] == 1.33, "pace 'fast' from the plan screen"
        audio = (run_dir / "audio" / "slide-001.mp3").read_bytes()
        assert audio.startswith(b"ID3") and len(audio) > 1000
        # The voice cost is counted in dollars for the money guard, priced from providers.yaml.
        from runner.writer_client import load_providers
        rate = load_providers(speech.PROVIDERS_PATH)["fish"]["price_per_million_bytes"]
        text = call["body"]["text"]
        assert result.dollars == pytest.approx(len(text.encode("utf-8")) * rate / 1000000.0)
    finally:
        fake.close()


def test_voice_unit_uses_the_own_voice_and_normal_pace_when_picked(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        intake = {"voice": "own", "speech_speed_preference": "default",
                  "deliverables": ["script", "voice"]}
        result, _, _, _ = voice_run(tmp_path, monkeypatch, fake, intake=intake,
                                    unit_name="voice/slide-002")
        assert isinstance(result, Done) and result.file == "audio/slide-002.mp3"
        call = fake.calls[0]
        assert call["body"]["reference_id"] == "own-voice-1"
        assert call["body"]["prosody"]["speed"] == 1.25
        assert call["body"]["text"] == "[warm and credible] Slide 2 words. [pause]"
    finally:
        fake.close()


def test_voice_unit_writes_intent_first_and_never_calls_when_the_ledger_fails(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        def broken(line):
            raise OSError("disk is full")
        result, lines, run_dir, _ = voice_run(tmp_path, monkeypatch, fake, write_line_hook=broken)
        assert isinstance(result, Failed)
        assert "disk is full" in result.detail
        assert fake.seen == 0, "no paid call after the intent could not be written"
        assert not (run_dir / "audio" / "slide-001.mp3").exists()
    finally:
        fake.close()


def test_voice_unit_counts_a_start_nobody_answered_before_sending_again(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        result, lines, run_dir, _ = voice_run(tmp_path, monkeypatch, fake, open_tag="lost-open-tag")
        assert isinstance(result, Done) and result.file == "audio/slide-001.mp3"
        assert [(line["event"], line.get("tag")) for line in lines][0] == (
            "possible_double_pay", "lost-open-tag")
        assert lines[1]["event"] == "submitting" and lines[1]["tag"] != "lost-open-tag"
        assert fake.seen == 1 and (run_dir / "audio" / "slide-001.mp3").is_file()
    finally:
        fake.close()


def test_voice_unit_without_a_key_asks_the_person_and_makes_no_call(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        result, lines, _, _ = voice_run(tmp_path, monkeypatch, fake)
        # second run with no key
        lines.clear()
        fishless_env(monkeypatch, base_url=fake.url, key=None, voice="own-voice-1")
        run_dir = make_run(tmp_path / "nokey", count=12, asked=["speech"])
        path = run_dir / "speech" / "presenters-speech-tagged.md"
        path.write_text(tagged_markdown(2), encoding="utf-8")
        unit = unit_named("voice/slide-001", run_dir)
        out = []
        given = make_given(unit, run_dir, inputs={"tag/speech": path}, lines=out)
        result = unit_api.run_once(given)
        assert isinstance(result, Failed)
        assert result.ask == "key_refused" and result.tag is None
        assert "voice service would not let me in" in plain(result.reason)
        assert fake.seen == 1  # only the earlier good call; the keyless run sent nothing
        assert out == []
    finally:
        fake.close()


@pytest.mark.parametrize("status, ask, expect", [
    (401, "key_refused", "voice service would not let me in"),
    (403, "key_refused", "voice service would not let me in"),
    (402, "credits_out", "voice service would not let me in"),
    (422, None, "could not use"),
    (500, None, "could not use"),
])
def test_voice_unit_refusals_open_the_right_question_or_climb_the_ladder(tmp_path, monkeypatch,
                                                                         status, ask, expect):
    fake = FakeFish(allow=5, delay=0.0, first_statuses=[status]).start()
    try:
        result, lines, run_dir, _ = voice_run(tmp_path, monkeypatch, fake)
        assert isinstance(result, Failed)
        assert result.ask == ask and result.hold is None
        assert expect in plain(result.reason)
        assert result.tag == lines[0]["tag"]
        assert f"HTTP {status}" in result.detail
        assert not (run_dir / "audio" / "slide-001.mp3").exists()
    finally:
        fake.close()


def test_voice_unit_429_is_a_slow_down_hold_and_never_a_failure(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0, busy_first=1).start()
    try:
        result, lines, run_dir, _ = voice_run(tmp_path, monkeypatch, fake)
        assert isinstance(result, Failed)
        assert result.hold == "fish" and result.ask is None and result.redo is None
        assert result.wait_seconds == 0.03, "the time the service gave"
        assert result.tag == lines[0]["tag"]
        assert "busy right now" in plain(result.reason)
        assert "HTTP 429" in result.detail
        assert fake.seen == 1 and not (run_dir / "audio" / "slide-001.mp3").exists()
    finally:
        fake.close()


def test_voice_unit_unreachable_service_is_a_wait_not_a_failure(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0).start()
    url = fake.url
    fake.close()  # nothing is listening on that port now
    result, lines, _, _ = voice_run(tmp_path, monkeypatch, fake)
    assert isinstance(result, Failed)
    assert result.hold == "fish" and result.ask is None
    assert result.wait_seconds == 60.0
    assert "not answering right now" in plain(result.reason)
    assert result.tag == lines[0]["tag"]


def test_voice_unit_refuses_a_reply_that_is_not_audio(tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.0, bad_content_type=True).start()
    try:
        result, lines, run_dir, _ = voice_run(tmp_path, monkeypatch, fake)
        assert isinstance(result, Failed) and result.ask is None and result.hold is None
        assert "not audio" in plain(result.reason)
        assert "content-type='application/json'" in result.detail
        assert result.tag == lines[0]["tag"]
        assert not (run_dir / "audio" / "slide-001.mp3").exists()
    finally:
        fake.close()


# ---- R61: nothing typed, everything read at run time ---------------------------------------------

def test_speech_lane_types_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner" / "lanes" / "speech.py").read_text(encoding="utf-8")
    home_markers = (("/" + "Users" + "/"), ("/" + "Volumes" + "/"), ("~" + "/.openclaw"))
    for bad in ("s2.1-pro", "s2-pro", "s2.1-pro-free", "s3-pro", "drama-3",
                "gpt-image-2-6", "nano-banana-3", "happywan", "deepseek-flash",
                "deepseek-v4.1-flash", "deepseek/deepseek-v4.1-flash-1214", *home_markers):
        assert bad not in source, bad
    assert "MAIN_MODEL_DEFAULT" in source
    assert "load_providers" in source


def test_the_fish_model_is_read_from_the_departments_own_speech_script(tmp_path, monkeypatch):
    tree = ast.parse((SCRIPTS / "synthesize_full_speech.py").read_text(encoding="utf-8"))
    expected = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "MAIN_MODEL_DEFAULT" for t in node.targets):
            expected = ast.literal_eval(node.value)
    assert isinstance(expected, str) and expected
    monkeypatch.delenv("FISH_AUDIO_MODEL", raising=False)
    assert speech._fish_model() == expected
    monkeypatch.setenv("FISH_AUDIO_MODEL", "custom-voice-model-from-box")
    assert speech._fish_model() == "custom-voice-model-from-box"
