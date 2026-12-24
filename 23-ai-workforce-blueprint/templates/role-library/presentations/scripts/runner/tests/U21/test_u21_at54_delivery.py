"""U21-AT54: where the files go, the receipt, and what the person sees when chat cannot be reached."""
import http.server
import importlib.util
import json
import re
import subprocess
import threading
import urllib.request
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest

from runner.decisions import Decisions
from runner.ledger import now
from runner.unit_api import Given
from u21_harness import HERE, Outside, Run, bundle, deliver, install_tools

LANES = ("infographic", "emails", "sales_page")


def u25():
    """The real mini app worker, run by its own test driver. No network, no browser."""
    spec = importlib.util.spec_from_file_location("u25_page", HERE.parent / "U25" / "test_u25_page.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def progress_page(view):
    page = u25()
    results = page.run_ops([{"op": "mint_and_complete", "as": "me"},
                            page.push_progress("{{me}}", **view), page.call("GET", "/s/{{me}}")])
    assert results[1]["status"] == 200, results[1]
    return page, results[2]["text"]


# --- chat is up -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("token", [True, False], ids=["with-a-library", "no-library"])
def test_u21_at54_chat_up_every_file_has_a_receipt(tmp_path, monkeypatch, token):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, token=token)
    run = Run(tmp_path, LANES + ("deck",)).start().finish()
    for lane in LANES + ("deck",):
        receipt = run.receipt(lane)
        assert set(receipt) == {"lane", "files", "sent", "notes"} and receipt["files"]   # as in the contract
        assert all(set(s) == {"to", "t", "id"} for s in receipt["sent"])
        assert receipt["sent"] == [{key: s[key] for key in ("to", "t", "id")} for s in run.log(lane)]
        for item in receipt["files"]:
            sent = {s["to"]: s for s in run.log(lane) if s["file"] == item["file"]}
            assert set(sent) == ({"chat", "media_library"} if token else {"chat"})
            assert re.fullmatch(r"msg-\d+", sent["chat"]["id"]) and sent["chat"]["t"]
            if token:   # the id is the one the library gave for exactly this file
                name, data = outside.library[sent["media_library"]["id"]]
                assert name == Path(item["file"]).name and len(data) == item["bytes"]
    assert not outside.downloads.exists()
    assert outside.pages[-1]["state"] == "done" and "error" not in outside.pages[-1]


def test_u21_at54_a_library_that_says_no_does_not_hold_the_files_back(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)

    def refuse(given, path, words):
        raise RuntimeError("no room")
    monkeypatch.setattr(deliver, "send_to_library", refuse)
    run = Run(tmp_path, ("infographic",)).start().finish()
    assert [s["to"] for s in run.receipt("infographic")["sent"]] == ["chat"] and outside.chat
    assert run.receipt("infographic")["notes"] == ["I could not put this in your media library: Infographic."]
    assert "media_library_failed" in (run.dir / "errors.log").read_text()


# --- chat is down ------------------------------------------------------------------------------------------------------------

def test_u21_at54_chat_down_on_a_mac(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, chat=False, token=False, mac=True)
    outside.downloads.mkdir(parents=True)
    (outside.downloads / "infographic.png").write_bytes(b"the person's own file")
    run = Run(tmp_path, LANES).start().finish()
    folder = outside.downloads / "The Quiet Habit (run-1)"
    for lane in LANES:
        for item in run.receipt(lane)["files"]:
            assert (folder / Path(item["file"]).name).read_bytes() == (run.dir / item["file"]).read_bytes()
        assert [s["to"] for s in run.receipt(lane)["sent"]] == ["downloads"]
        assert ("I could not send to your chat. Your files are in your Downloads folder, in the folder named "
                "The Quiet Habit (run-1).") in run.receipt(lane)["notes"]
    assert (outside.downloads / "infographic.png").read_bytes() == b"the person's own file"
    page, html = progress_page(outside.pages[-1])
    lines = page.visible_lines(html)
    assert "Your files are there." in " ".join(lines) and "Open your Downloads folder." in " ".join(lines)
    assert {"Infographic", "Follow-up emails", "Sales page"} <= set(lines) and "Ready now" in lines
    page.assert_clean_visible(html, "the progress page")


class Files:
    """A pretend media library that really hands its files back over a link."""

    def __init__(self, outside):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                _name, data = outside.library[self.path.strip("/")]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        outside.library_address = "http://127.0.0.1:%d" % self.server.server_port

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def test_u21_at54_chat_down_on_a_linux_box(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, chat=False, token=True, mac=False)
    with Files(outside):
        run = Run(tmp_path, LANES).start().finish()
        page, html = progress_page(outside.pages[-1])
        links = dict(re.findall(r'<li><a href="([^"]+)">([^<]+)</a></li>', html))
        files = {item["what"]: item["file"] for lane in LANES for item in run.receipt(lane)["files"]}
        assert sorted(links.values()) == sorted(files) == ["Follow-up emails", "Infographic", "Sales page"]
        for address, what in links.items():               # the link really gives the file back
            with urllib.request.urlopen(address, timeout=10) as answer:
                assert answer.read() == (run.dir / files[what]).read_bytes()
    assert "Tap this link to get your files." in " ".join(page.visible_lines(html))
    page.assert_clean_visible(html, "the progress page")
    assert not outside.downloads.exists()
    assert {s["to"] for lane in LANES for s in run.receipt(lane)["sent"]} == {"media_library", "link"}


def test_u21_no_chat_and_no_link_is_never_called_delivered(tmp_path, monkeypatch):
    """A Linux box with no chat, no library and no address: the run says so and is not done. Chat back: it is."""
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, chat=False, token=False, mac=False)
    run = Run(tmp_path, ("infographic",)).start()
    run.wait(lambda: run.lines("decision_opened", "receipt/infographic"))
    run.wait(lambda: run.state() == "working_and_waiting_on_you")   # said one turn of the loop after the line
    assert not (run.dir / "delivery" / "infographic-receipt.json").exists()
    question = json.loads((run.dir / "decisions.jsonl").read_text().splitlines()[-1])
    assert ("I could not reach your chat, and I have no other way yet to give you: Infographic. Your files are "
            "safe here.") in question["question"]
    outside.chat_is_up = True
    with open(run.dir / "decisions.jsonl", "a") as book:
        book.write(json.dumps(dict(question, state="answered", answer="A")) + "\n")
    run.finish()
    assert outside.chat == ["infographic.png"]


def test_u21_a_downloads_folder_that_will_not_open_is_never_called_delivered(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, chat=False, token=False, mac=True)
    (tmp_path / "a-file").write_text("not a folder")
    outside.downloads = tmp_path / "a-file"
    run = Run(tmp_path, ("infographic",)).start()
    run.wait(lambda: run.lines("decision_opened", "receipt/infographic"))
    assert "no other way yet to give you: Infographic." in run.lines("failed", "receipt/infographic")[-1]["reason"]
    assert not (run.dir / "delivery" / "infographic-receipt.json").exists() and run.state() != "done"
    run.stop()


def test_u21_the_command_center_link_is_only_for_an_address_a_person_can_open(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    card = tmp_path / "working" / "checkpoints"
    card.mkdir(parents=True)
    (card / "process_manifest.json").write_text(json.dumps({"cc_task_id": "task 7"}))
    assert deliver.link_to(tmp_path, "delivery/deck.pdf") == ""
    monkeypatch.setenv("COMMAND_CENTER_URL", "http://127.0.0.1:4000")
    assert deliver.link_to(tmp_path, "delivery/deck.pdf") == ""
    monkeypatch.setenv("COMMAND_CENTER_URL", "https://board.test/")
    assert deliver.link_to(tmp_path, "delivery/deck.pdf") == \
        "https://board.test/api/presentations/task%207/stage-timings?file=delivery/deck.pdf"


# --- the real senders, up to the door -------------------------------------------------------------------------------------------

def given_for(tmp_path):
    return Given(unit=None, run_dir=tmp_path, inputs={}, writer=None, write_line=lambda line: None,
                 run_program=lambda argv: subprocess.run([str(a) for a in argv], capture_output=True, text=True),
                 alive=lambda: None, overdue=lambda: False)


def test_u21_the_chat_sender_uses_the_persons_own_chat_and_no_other(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    file = tmp_path / "deck.pdf"
    file.write_bytes(b"%PDF")
    monkeypatch.setenv("OWNER_CHAT_ID", "111")            # the operator's own chat is never a stand-in
    with pytest.raises(RuntimeError, match="no chat is set up"):
        deliver.send_to_chat(given_for(tmp_path), file, "The Quiet Habit: PDF")
    assert not (tmp_path / "chat.log").exists()
    monkeypatch.setenv("PRESENTATION_CHAT_TARGET", "222")
    monkeypatch.setenv("PRESENTATION_CHAT_CHANNEL", "slack")
    assert deliver.send_to_chat(given_for(tmp_path), file, "The Quiet Habit: PDF") == "msg-77"
    said = json.loads((tmp_path / "chat.log").read_text())
    pairs = dict(zip(said, said[1:]))
    assert said[:2] == ["message", "send"]
    assert (pairs["--target"], pairs["--channel"], pairs["--media"]) == ("222", "slack", str(file))
    monkeypatch.setenv("U21_CHAT_DOWN", "1")
    with pytest.raises(bundle.ChildFailed):
        deliver.send_to_chat(given_for(tmp_path), file, "The Quiet Habit: PDF")


def connect(monkeypatch, ghl_media):
    monkeypatch.setattr(ghl_media, "resolve_location_pit", lambda: "a pretend token")
    monkeypatch.setattr(ghl_media, "resolve_location_id", lambda: "place-1")


def test_u21_the_library_sender_hands_back_the_id_and_link(tmp_path, monkeypatch):
    import ghl_media
    seen = {}
    connect(monkeypatch, ghl_media)
    monkeypatch.setattr(ghl_media._canon, "upload_media", lambda path, place, name, pit, **k: seen.update(
        path=path, place=place, name=name) or {"fileId": "file-9", "url": "https://files.test/9"})
    file = tmp_path / "speech.pdf"
    file.write_bytes(b"%PDF")
    assert deliver._upload(str(tmp_path), str(file), "The Quiet Habit: Speech.pdf") == ["file-9", "https://files.test/9"]
    assert seen == {"path": str(file), "place": "place-1", "name": "The Quiet Habit: Speech.pdf"}


def test_u21_the_old_library_gate_still_refuses_a_powerpoint(tmp_path, monkeypatch):
    """Known gap, kept honest: ghl_media wants the old engine's papers for a .pptx, and we do not go around it."""
    import delivery_gate
    import ghl_media
    connect(monkeypatch, ghl_media)
    monkeypatch.setattr(ghl_media._canon, "upload_media", lambda *a, **k: pytest.fail("it was sent"))
    (tmp_path / "deck.pptx").write_bytes(b"PK")
    with pytest.raises(delivery_gate.DeliveryGateRejected):
        deliver._upload(str(tmp_path), str(tmp_path / "deck.pptx"), "deck.pptx")


def test_u21_the_page_post_goes_to_this_runs_own_link(tmp_path, monkeypatch):
    got = []

    class Worker(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path, self.headers["Authorization"], json.loads(body)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "stored"}')

        def log_message(self, *args):
            pass
    install_tools(tmp_path, monkeypatch)
    server = http.server.HTTPServer(("127.0.0.1", 0), Worker)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        run = tmp_path / "run"
        (run / "plan").mkdir(parents=True)
        (run / "delivery").mkdir()
        (run / "plan" / "intake.json").write_text(json.dumps({"intake_session_id": "mine"}))
        for name, session in (("mine", "mine"), ("other", "someone-else")):
            (tmp_path / name).mkdir()
            (tmp_path / name / "session.json").write_text(json.dumps({
                "intake_session_id": session, "token": "token-of-" + name,
                "capability_url": "http://127.0.0.1:%d/s/token-of-%s" % (server.server_port, name)}))
        deliver.send_to_page(given_for(run), {"title": "Mine"})
        assert got == []                                  # no box key: nothing is posted, and nothing breaks
        monkeypatch.setenv("INTAKE_ADMIN_TOKEN", "box-key")
        deliver.send_to_page(given_for(run), {"title": "Mine"})
        assert got == [("/api/progress", "Bearer box-key", {"token": "token-of-mine", "title": "Mine"})]
    finally:
        server.shutdown()
        server.server_close()


# --- what is in the receipt and in the box --------------------------------------------------------------------------------------------

def test_u21_the_packed_files_open_and_hold_what_they_say(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("speech", "motion", "sales_page", "emails")).start().finish()
    with zipfile.ZipFile(run.dir / "delivery" / "voice-recording.zip") as box:
        assert box.namelist() == ["slide-%03d.mp3" % n for n in range(1, 9)]
        assert all(info.external_attr >> 16 == 0o644 for info in box.infolist())
    with zipfile.ZipFile(run.dir / "delivery" / "sales-page-files.zip") as box:   # the page still finds its picture
        assert box.namelist() == ["pages/sales.html", "renders/page-sales.png"]
        assert "../renders/page-sales.png" in box.read("pages/sales.html").decode()
    with zipfile.ZipFile(run.dir / "delivery" / "moving-graphics.zip") as box:
        assert box.namelist() == ["motion-slide-001.mp4", "motion-slide-004.mp4"]
    words = (run.dir / "delivery" / "follow-up-emails.txt").read_text()
    assert words.startswith("Email 1\nSubject: Email 1\n\nHello from email 1.\n")
    assert run.receipt("sales_page")["notes"] == [
        "Your sales page is saved as a draft in Convert and Flow. Your files are here too."]


def test_u21_the_receipt_names_what_the_timer_picked(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("deck",))
    clock = [now()]
    book = Decisions(run.dir, clock=lambda: clock[0])
    book.open("picture_fix", "picture/slide-004", "Slide 4 has a problem. What should I do?",
              [{"key": "A", "label": "Use this one"}, {"key": "B", "label": "Try again"}], "A")
    clock[0] += timedelta(minutes=16)
    book.tick()
    run.broken["picture_check/slide-002"] = [json.dumps({"passed": True, "receipt_note": "I checked only the words."})]
    run.start().finish()
    assert run.receipt("deck")["notes"] == ["Slide 4 was picked for you. Tell me if you want it done again.",
                                            "I checked only the words."]


def test_u21_a_lane_with_nothing_to_make_still_gets_its_receipt(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch)
    run = Run(tmp_path, ("motion",))
    run.plan["outline"]["motion_slides"] = []
    run.start().finish()
    assert run.receipt("motion")["files"] == [] and outside.chat == []
    assert run.receipt("motion")["notes"] == ["There was nothing to make for this one."]


def test_u21_every_line_a_person_reads_is_plain(tmp_path, monkeypatch):
    """No path, code, model name or step id in a receipt's words, for every lane, with chat down."""
    install_tools(tmp_path, monkeypatch)
    Outside(tmp_path, monkeypatch, chat=False, token=False)
    run = Run(tmp_path, ("deck", "speech", "video", "sales_page", "checkout_page", "vsl_page", "workbook",
                         "infographic", "emails", "motion")).start().finish()
    page = u25()
    for lane in run.asked:
        receipt = run.receipt(lane)
        for words in [item["what"] for item in receipt["files"]] + receipt["notes"]:
            for rule in (page.RULE_CODE, page.NUMBER_CODE, page.FILE_PATH, page.MODEL_ID):
                assert not rule.search(words), words


def test_u21_a_try_the_runner_gave_up_on_sends_nothing_more(tmp_path, monkeypatch):
    """The runner may give up on a try while a file is on its way. That try must not go on to the next place."""
    install_tools(tmp_path, monkeypatch)
    outside = Outside(tmp_path, monkeypatch, chat=False, token=False)
    run = Run(tmp_path, ("infographic",)).start().finish()
    (run.dir / "delivery" / ".sent-infographic.json").unlink()
    (outside.downloads / "The Quiet Habit (run-1)" / "infographic.png").unlink()
    alive = iter([None])                                  # fine once, then the try is over

    def still_mine():
        if next(alive, "over"):
            raise RuntimeError("this try is over")
    given = given_for(run.dir)
    given.alive = still_mine
    with pytest.raises(RuntimeError, match="this try is over"):
        deliver._send(given, "infographic", [("Infographic", "extras/infographic.png")])
    assert not (outside.downloads / "The Quiet Habit (run-1)" / "infographic.png").exists()
