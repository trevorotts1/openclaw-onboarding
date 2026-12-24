"""U21-AT55: a file that exists but breaks its rule (R53). The lane is not done and the unit is built again."""
import json
import re
import shutil
import subprocess
import types
import zipfile
from datetime import timedelta

import pytest

from runner.decisions import Decisions
from runner.ledger import now
from u21_harness import (Outside, Run, bundle, deliver, extras, image_pdf, install_tools, media, pages, picture,
                         text_pdf)

EIGHT = ["Slide %d\nWords" % n for n in range(1, 9)]


def too_few_slides(run):
    deck = [{"slide": n, "file": str(run.dir / "renders" / ("slide-%03d.png" % n))} for n in range(1, 4)]
    code = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import build_deck; "
            "build_deck.assemble_pptx(json.loads(sys.argv[2]), Path(sys.argv[3]))")
    out = run.tmp / "three.pptx"
    subprocess.run(["python3", "-c", code, str(bundle.SCRIPTS), json.dumps(deck), str(out)], check=True)
    return out.read_bytes()


def wrong_picture(run):
    target = run.dir / "renders" / "slide-002.png"
    kept = target.read_bytes()
    target.write_bytes(picture("some other slide"))
    try:
        bundle.assemble(run.dir, run.tmp / "wrong.pptx")
    finally:
        target.write_bytes(kept)
    return (run.tmp / "wrong.pptx").read_bytes()


def empty_teleprompter(run):
    import build_teleprompter
    return build_teleprompter.build_html(build_teleprompter.parse_speech(run.talk(leave_out=(5,))), "Us", 130)


def bad_infographic_check(run):
    return json.dumps({"pass": True, "sha256": "of another picture"})


# (what is wrong, the lane, the unit that must be built again, the bad file)
ROWS = [
    ("PowerPoint does not open", "deck", "powerpoint/deck", b"PK not a deck"),
    ("PowerPoint with 3 slides for 8", "deck", "powerpoint/deck", too_few_slides),
    ("PDF with 3 pages for 8 slides", "deck", "pdf/deck", text_pdf(EIGHT[:3])),
    ("script with an empty part", "speech", "stitch/speech", lambda run: run.talk(empty=(3,))),
    ("script that skips a slide", "speech", "stitch/speech", lambda run: run.talk(leave_out=(3,))),
    ("teleprompter that skips a slide", "speech", "teleprompter/speech", empty_teleprompter),
    ("speech PDF with no pages", "speech", "pdf/speech", b"%PDF-1.4 nothing here"),
    ("presenter guide that skips a slide", "speech", "guide/speech", text_pdf(EIGHT[:7])),
    ("voice that is silent", "speech", "voice/slide-003", lambda run: media(seconds=run.seconds(3), loudest=-91.0)),
    ("voice shorter than a second", "speech", "voice/slide-003", media(seconds=0.9)),
    ("voice that makes the talk far too long", "speech", "voice/slide-003",
     lambda run: media(seconds=run.seconds(3, share=4.0))),
    ("video of the wrong length", "video", "join/deck", lambda run: run.film(seconds=61.0)),
    ("video of the wrong shape", "video", "join/deck", lambda run: run.film(width=640, height=360)),
    ("video that does not play", "video", "join/deck", lambda run: run.film(plays=False)),
    ("3-page workbook for a 12-page outline", "workbook", "workbook/pdf", lambda run: image_pdf(run.tmp, 3)),
    ("workbook page with no picture", "workbook", "workbook/fillable", lambda run: image_pdf(run.tmp, 12, (5,))),
    ("infographic that was never checked", "infographic", "infographic_check/main", bad_infographic_check),
    ("infographic that is only a stub", "infographic", "infographic/main", b"\x89PNG\r\n\x1a\nstub"),
    ("empty email", "emails", "email/email-002", json.dumps({"subject": "Hello", "body": "  "})),
    ("email with no subject", "emails", "email/email-002", json.dumps({"subject": "", "body": "Hi"})),
    ("moving graphic that does not play", "motion", "motion/slide-004", media(seconds=4.0, plays=False)),
    ("page that was never put in", "sales_page", "install/sales",
     json.dumps({"status": "pending_external_execution", "every_page_not_live": True})),
    ("page that lost its words", "checkout_page", "page/checkout", "<html><body>Hello</body></html>"),
    ("page whose button goes nowhere", "sales_page", "page/sales", None),
]


def page_with_a_dead_button(run):
    """The real page, with its button's address taken out."""
    unit = next(u for u in pages.units(run.dir, ["sales_page"]) if u.name == "page/sales")
    given = types.SimpleNamespace(run_dir=run.dir, save=lambda html: html, inputs={
        "page_copy/sales": run.dir / "copy" / "page-sales.json",
        "page_design/sales": run.dir / "renders" / "page-sales.png"})
    return re.sub(r'href="[^"]*"', 'href="#"', unit.work(given))


@pytest.mark.parametrize("what, lane, unit, bad", ROWS, ids=[row[0].replace(" ", "-") for row in ROWS])
def test_u21_at55_a_broken_file_is_not_done_and_is_built_again(tmp_path, monkeypatch, what, lane, unit, bad):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    # A video needs the slide pictures, so its runs ask for the deck as well.
    run = Run(tmp_path, ("deck", "video") if lane == "video" else (lane,))
    run.broken[unit] = [page_with_a_dead_button if bad is None else bad]
    seen = []
    real = deliver.send_to_chat

    def send(given, path, words):   # nothing of this lane may leave before the piece was made again
        seen.append((given.unit.name, len(run.lines("done", unit))))
        return real(given, path, words)
    monkeypatch.setattr(deliver, "send_to_chat", send)
    run.start().finish()
    assert unit in run.redos(), run.tail()
    assert len(run.lines("done", unit)) == 2
    assert {count for name, count in seen if name == "receipt/" + lane} == {2}
    assert outside.chat and run.receipt(lane)["files"]
    reason = next(line["reason"] for line in run.lines("failed") if line.get("redo") == unit)
    assert reason.endswith("I will make it again.")
    assert "/" not in reason and "_" not in reason, reason


def test_u21_a_silent_voice_also_remakes_the_video_that_used_it(tmp_path, monkeypatch):
    """The clip, the join and the upload were made from the bad voice, so each is made again, once."""
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck", "speech", "video"))
    run.broken["voice/slide-003"] = [lambda run: media(seconds=run.seconds(3), loudest=-91.0)]
    run.start().finish()
    made = {name: len(run.lines("done", name)) for name in run.units()}
    again = {"voice/slide-003", "clip/slide-003", "join/deck", "upload/video"}
    assert {name: count for name, count in made.items() if count != 1} == dict.fromkeys(again, 2)


def test_u21_a_new_picture_makes_a_new_powerpoint_and_pdf(tmp_path, monkeypatch):
    """A picture removed by hand comes back different. The deck must show the new one."""
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck",))
    real = run.work

    def work(given, unit_work=None):
        if given.unit.name == "receipt/deck" and run.made.get("picture/slide-002") == 1:
            (run.dir / "renders" / "slide-002.png").write_bytes(b"")   # gone, as far as the runner can see
            (run.dir / "renders" / "slide-002.png").unlink()
            run.made["picture/slide-002"] = 1
            from runner.unit_api import Failed
            return Failed("The picture for slide 2 is gone. I will wait for it.", redo="picture/slide-002")
        return real(given, unit_work)
    run.work = work
    run.start().finish()
    assert bundle.verify(run.dir, "deck") == []
    assert len(run.lines("done", "powerpoint/deck")) == len(run.lines("done", "pdf/deck")) == 2


def test_u21_the_video_page_is_made_again_once_the_video_is_ready(tmp_path, monkeypatch):
    """The page's own words are fine, but its player points at nothing until the video has a link."""
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck", "video", "vsl_page")).start().finish()
    link = "https://files.test/vid-1"
    page = run.dir / "pages" / "vsl.html"
    assert link in page.read_text() and bundle.verify(run.dir, "vsl_page") == []
    done = {name: len(run.lines("done")) - run.lines("done").index(run.lines("done", name)[-1])
            for name in ("upload/video", "page/vsl", "install/vsl", "receipt/vsl_page")}
    assert sorted(done, key=done.get, reverse=True) == ["upload/video", "page/vsl", "install/vsl", "receipt/vsl_page"]
    page.write_text(page.read_text().replace(link, "deck-WEBINAR.mp4"))
    assert [p["unit"] for p in bundle.verify(run.dir, "vsl_page")][-1] == "page/vsl"


def test_u21_a_lane_that_cannot_start_does_not_hold_the_other_lanes_back(tmp_path, monkeypatch):
    """The email helper is missing. The deck still goes out, the person is told, and the run is not done."""
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    here, real = [], extras.units

    def units(run_dir, asked):
        if "emails" in asked and not here:
            raise RuntimeError("the helper is not on this computer")
        return real(run_dir, asked)
    monkeypatch.setattr(extras, "units", units)
    monkeypatch.setattr("runner.runner.LANE_RETRY_SECONDS", 0.05)
    run = Run(tmp_path, ("deck", "emails")).start()
    run.wait(lambda: run.lines("done", "receipt/deck") and run.lines("decision_opened", "receipt/emails"))
    run.wait(lambda: run.state() == "working_and_waiting_on_you")   # said one turn of the loop after the line
    assert outside.chat == ["deck.pptx", "deck.pdf"]
    question = Decisions(run.dir).get("unit_fix", "receipt/emails")
    assert "I am not done making your follow-up emails." in question["question"]
    here.append("it is set up now")
    run.wait(lambda: any(n.startswith("email/") for n in run.units()) and all(
        u["state"] == "done" for n, u in run.units().items() if n.startswith("email/")))
    Decisions(run.dir).answer("unit_fix", "receipt/emails", "A", answered_from="chat")
    run.finish()
    assert run.receipt("emails")["files"] and outside.chat[-1] == "follow-up-emails.txt"


# --- the loop has an end ------------------------------------------------------------------------------------------------

def test_u21_a_piece_that_stays_broken_is_made_again_twice_and_then_the_person_decides(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    monkeypatch.setattr(deliver, "POLL_SECONDS", 0.01)
    run = Run(tmp_path, ("speech",))
    silent = media(seconds=run_seconds(run), loudest=-91.0)
    run.broken["voice/slide-003"] = [silent] * 50
    run.start()
    book = Decisions(run.dir, clock=lambda: now() + timedelta(days=30))
    me = ("unit_fix", "receipt/speech")
    run.wait(lambda: (book.get(*me) or {}).get("state") == "open")
    question = book.get(*me)
    assert run.redos() == ["voice/slide-003"] * 2 and outside.chat == []
    assert question["person_only"] and question["auto_pick_after_seconds"] is None
    assert question["question"] == ("One piece of your speech is not right: the voice for slide 3 is silent. "
                                    "I made it again and it is still not right. What should I do?")
    assert [c["label"] for c in question["choices"]] == ["Make it again", "Send it as it is"]
    book.tick()                                                          # a month later the timer still may not say yes
    assert book.get(*me)["state"] == "open" and run.state() != "done"
    book.answer(*me, "A", answered_from="chat")
    run.wait(lambda: len(run.redos()) == 4 and book.get(*me)["state"] == "open")   # two more, then it asks again
    assert outside.chat == []
    book.answer(*me, "B", answered_from="page")
    run.finish()
    assert run.redos() == ["voice/slide-003"] * 4
    assert run.receipt("speech")["notes"][0] == (
        "You said to send this as it is. One piece of your speech is not right: the voice for slide 3 is silent.")


def test_u21_two_short_voices_are_each_made_again_and_nobody_is_asked(tmp_path, monkeypatch):
    """The talk is too short because three files were cut off. Each one is made again, one after the other."""
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("speech",))
    for number in (2, 4, 6):
        run.broken["voice/slide-%03d" % number] = [lambda run, n=number: media(seconds=run.seconds(n, share=0.1))]
    run.start().finish()
    assert 2 <= len(run.redos()) == len(set(run.redos())) <= 3
    assert set(run.redos()) <= {"voice/slide-002", "voice/slide-004", "voice/slide-006"}
    assert not run.lines("decision_opened") and bundle.verify(run.dir, "speech") == []


def test_u21_a_speaking_pace_that_is_off_never_pays_for_slide_after_slide(tmp_path, monkeypatch):
    """Every file is too short by the same share, so making one again cannot help: two tries, then the person."""
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    monkeypatch.setattr(deliver, "POLL_SECONDS", 0.01)
    run = Run(tmp_path, ("speech",))
    made = run.good

    def quick(name, given):
        if not name.startswith("voice/"):
            return made(name, given)
        number = int(name[-3:])   # a remake is a little different each time, so another file is now the worst one
        return media(seconds=run.seconds(number, share=0.6 + 0.02 * run.made[name] + 0.001 * number))
    run.good = quick
    run.start()
    book, me = Decisions(run.dir), ("unit_fix", "receipt/speech")
    run.wait(lambda: (book.get(*me) or {}).get("state") == "open")
    assert len(run.redos()) == 2 and len(set(run.redos())) == 1 and outside.chat == []
    question = book.get(*me)
    assert "the voice recording is about 28 minutes long and you asked for about 45." in question["question"]
    assert question["recommended"] == "B" and question["person_only"]   # good to use as it is; still the person's call
    book.answer(*me, "B", answered_from="chat")
    run.finish()
    assert len(run.redos()) == 2 and run.receipt("speech")["notes"][0].startswith("You said to send this as it is.")


def run_seconds(run):
    (run.dir / "plan" / "outline.json").write_text(json.dumps(run.outline))
    return run.seconds(3)


def test_u21_a_question_that_was_open_when_the_runner_stopped_is_answered_after_the_restart(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    monkeypatch.setattr(deliver, "POLL_SECONDS", 0.01)
    run = Run(tmp_path, ("emails",))
    run.broken["email/email-001"] = [json.dumps({"subject": "Hi", "body": ""})] * 50
    run.start()
    book, me = Decisions(run.dir), ("unit_fix", "receipt/emails")
    run.wait(lambda: (book.get(*me) or {}).get("state") == "open")
    run.stop()
    run.start()
    run.wait(lambda: run.runner._open_decisions)
    book.answer(*me, "B", answered_from="page")
    run.finish()
    assert run.redos() == ["email/email-001"] * 2 and outside.chat == ["follow-up-emails.txt"]


# --- the rule itself, with the real tools --------------------------------------------------------------------------------

def test_u21_a_real_silent_sound_file_is_told_from_a_real_voice(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("this computer has no FFmpeg: not proven here")
    for name, source in (("quiet", "anullsrc=r=22050:cl=mono"), ("loud", "sine=frequency=300:sample_rate=22050")):
        made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-t", "2", "-b:a", "64k",
                               str(tmp_path / (name + ".mp3"))])
        if made.returncode:
            pytest.skip("this FFmpeg cannot make an mp3: not proven here")
    assert bundle._loudest_db(tmp_path / "quiet.mp3") < bundle.SILENT_DB < bundle._loudest_db(tmp_path / "loud.mp3")


def test_u21_the_real_powerpoint_maker_and_the_rule_agree(tmp_path):
    pytest.importorskip("pptx", reason="python-pptx is not on this computer: not proven here")
    import build_deck
    files = []
    for n in (1, 2, 3):
        (tmp_path / ("%d.png" % n)).write_bytes(picture(n))
        files.append({"slide": n, "file": str(tmp_path / ("%d.png" % n))})
    build_deck.assemble_pptx(files, tmp_path / "deck.pptx", speech_chunks={1: "Hello"})
    assert bundle._pictures_in(tmp_path / "deck.pptx") == [{bundle._sha(tmp_path / ("%d.png" % n))} for n in (1, 2, 3)]


def test_u21_the_wrong_picture_on_a_slide_is_found(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck",)).start().finish()
    monkeypatch.syspath_prepend(str(tmp_path / "modules"))
    (run.dir / "delivery" / "deck.pptx").write_bytes(wrong_picture(run))
    problems = bundle.verify(run.dir, "deck")
    assert {"lane": "deck", "unit": "powerpoint/deck", "reason": "slide 2 does not show its own picture"} in problems


def test_u21_the_powerpoint_carries_clean_spoken_words_as_notes(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck", "speech")).start().finish()
    with zipfile.ZipFile(run.dir / "delivery" / "deck.pptx") as deck:
        assert deck.read("notes3.txt").decode() == "Here is what I say on slide 3 today."
