"""Fakes for U21. The runner, bundle.py, deliver.py and the wrapped scripts are the real ones; so are the unit
names, files and needs of every lane, because each lane's own units() is used. Only the work that would call a
provider or a tool this Mac may not have is a stand-in. Nothing is sent, and no real Downloads folder is touched."""
from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import os
import random
import sys
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import bundle, deliver  # noqa: E402
from runner.lanes import copy, extras, page_install, pages, picture_check, pictures, prompts, signature_pages, speech, video  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402


def _other(unit, name="harness"):
    spec = importlib.util.spec_from_file_location("%s_%s" % (unit, name), HERE.parent / unit / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


u18, u20 = _other("U18"), _other("U20")
SEVEN = ("deck", "speech", "workbook", "video", "sales_page", "checkout_page", "vsl_page")
MINUTES = 45


# --- files that look like the real thing ----------------------------------------------------------------------------

def picture(seed) -> bytes:
    from PIL import Image
    noise = random.Random(seed).randbytes(160 * 90 * 3)   # noise, so a PDF of it is as big as a real one
    out = io.BytesIO()
    Image.frombytes("RGB", (160, 90), noise).save(out, "PNG")
    return out.getvalue()


def text_pdf(pages) -> bytes:
    """A small real PDF with these words on its pages."""
    parts = ["<< /Type /Catalog /Pages 2 0 R >>",
             "<< /Type /Pages /Kids [%s] /Count %d >>" % (
                 " ".join("%d 0 R" % (4 + 2 * i) for i in range(len(pages))), len(pages)),
             "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, words in enumerate(pages):
        drawn = "BT /F1 14 Tf 72 700 Td 20 TL %s ET" % " ".join("(%s) Tj T*" % line for line in words.split("\n"))
        parts += ["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                  "/Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * i),
                  "<< /Length %d >>\nstream\n%s\nendstream" % (len(drawn), drawn)]
    out, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += ("%d 0 obj\n%s\nendobj\n" % (number, part)).encode()
    table = "xref\n0 %d\n0000000000 65535 f \n%s" % (len(parts) + 1, "".join("%010d 00000 n \n" % p for p in places))
    return out + ("%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        table, len(parts) + 1, len(out))).encode()


def image_pdf(tmp, count, blank=()) -> bytes:
    made = Path(tmp) / ("workbook-%d.pdf" % threading.get_ident())   # two units may make one at the same moment
    u20.image_pdf(made, count, blank)
    return made.read_bytes()


def media(**facts) -> bytes:
    """What the fake sound and video tools read back: seconds, loudest, plays, width, height."""
    return json.dumps(facts).encode()


# --- programs the wrapped scripts call --------------------------------------------------------------------------------

FFPROBE = r'''
import json, sys
try: facts = json.load(open(sys.argv[-1]))
except ValueError: sys.exit("not a media file")
if "json" not in sys.argv: print(facts["seconds"]); sys.exit()
print(json.dumps({"format": {"duration": facts["seconds"], "size": "10"}, "streams": [
    {"codec_type": "video", "width": facts.get("width", 1920), "height": facts.get("height", 1080)},
    {"codec_type": "audio"}]}))
'''
FFMPEG = r'''
import json, sys
facts = json.load(open(sys.argv[sys.argv.index("-i") + 1]))
if not facts.get("plays", True): sys.exit("it does not decode")
if "volumedetect" in sys.argv: sys.stderr.write("[fake] max_volume: %s dB\n" % facts.get("loudest", -3.0))
'''
LIBREOFFICE = r'''
import io, re, sys, zipfile
from pathlib import Path
from PIL import Image
source, out = Path(sys.argv[-1]), Path(sys.argv[sys.argv.index("--outdir") + 1])
with zipfile.ZipFile(source) as deck:
    names = sorted((n for n in deck.namelist() if n.startswith("ppt/media/")), key=lambda n: int(re.findall(r"\d+", n)[0]))
    pages = [Image.open(io.BytesIO(deck.read(n))).convert("RGB") for n in names]
pages[0].save(out / (source.stem + ".pdf"), save_all=True, append_images=pages[1:])
'''
OPENCLAW = r'''
import json, os, sys
with open(os.environ["U21_CHAT_LOG"], "a") as log: log.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ.get("U21_CHAT_DOWN"): sys.exit("the gateway is down")
print(json.dumps({"payload": {"message_id": "msg-77"}}))
'''
PPTX = r'''
"""A stand-in for python-pptx: the few calls build_deck.assemble_pptx makes, saved in the real file layout."""
import zipfile
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'
class Frame: text = ""
class Slide:
    def __init__(self):
        self.files, self.shapes = [], self
        self.notes_slide = self
        self.notes_text_frame = Frame()
    def add_picture(self, file, *a, **k): self.files.append(file)
class Presentation:
    def __init__(self): self.made, self.slide_layouts, self.slides = [], [None] * 7, self
    def add_slide(self, layout): self.made.append(Slide()); return self.made[-1]
    def save(self, path):
        ids = range(1, len(self.made) + 1)
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("ppt/presentation.xml", '<p:presentation xmlns:p="%s" xmlns:r="%s"><p:sldIdLst>%s</p:sldIdLst>'
                         '</p:presentation>' % (P, R, "".join('<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, i) for i in ids)))
            out.writestr("ppt/_rels/presentation.xml.rels", RELS % "".join(
                '<Relationship Id="rId%d" Type="%s/slide" Target="slides/slide%d.xml"/>' % (i, R, i) for i in ids))
            for i, slide in zip(ids, self.made):
                out.writestr("ppt/slides/slide%d.xml" % i, '<p:sld xmlns:p="%s"/>' % P)
                out.writestr("ppt/slides/_rels/slide%d.xml.rels" % i, RELS % (
                    '<Relationship Id="rId1" Type="%s/image" Target="../media/image%d.png"/>' % (R, i)))
                out.writestr("ppt/media/image%d.png" % i, open(slide.files[0], "rb").read())
                out.writestr("notes%d.txt" % i, slide.notes_text_frame.text)
'''


def install_tools(tmp, monkeypatch):
    tools, modules = Path(tmp) / "tools", Path(tmp) / "modules" / "pptx"
    tools.mkdir()
    modules.mkdir(parents=True)
    for name, body in (("ffprobe", FFPROBE), ("ffmpeg", FFMPEG), ("libreoffice", LIBREOFFICE), ("openclaw", OPENCLAW)):
        (tools / name).write_text("#!/usr/bin/env python3\n" + body)
        (tools / name).chmod(0o755)
    (modules / "__init__.py").write_text(PPTX)
    (modules / "util.py").write_text("def Inches(n): return n\n")
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PYTHONPATH", str(modules.parent))
    monkeypatch.setenv("HOME", str(Path(tmp) / "home"))
    monkeypatch.setenv("U21_CHAT_LOG", str(Path(tmp) / "chat.log"))
    for name in ("PRESENTATION_CHAT_TARGET", "COMMAND_CENTER_URL", "MISSION_CONTROL_URL", "INTAKE_ADMIN_TOKEN",
                 "GOHIGHLEVEL_API_KEY", "GHL_API_KEY", "GOHIGHLEVEL_LOCATION_ID", "GHL_LOCATION_ID"):
        monkeypatch.delenv(name, raising=False)


# --- the outside ------------------------------------------------------------------------------------------------------

class Outside:
    """A pretend chat, media library, Downloads folder and progress page."""

    def __init__(self, tmp, monkeypatch, *, chat=True, token=True, mac=True):
        self.chat_is_up, self.chat, self.library, self.pages = chat, [], {}, []
        self.downloads = Path(tmp) / "home" / "Downloads"
        self.library_address = "https://files.test"
        self.lock = threading.Lock()
        for name, fake in (("send_to_chat", self.send_to_chat), ("send_to_library", self.send_to_library),
                           ("library_is_connected", lambda: token), ("this_is_a_mac", lambda: mac),
                           ("downloads_folder", lambda: self.downloads), ("send_to_page", self.send_to_page)):
            monkeypatch.setattr(deliver, name, fake)

    def send_to_chat(self, given, path, words):
        if not self.chat_is_up:
            raise RuntimeError("chat is down")
        with self.lock:
            self.chat.append(path.name)
            return "msg-%d" % len(self.chat)

    def send_to_library(self, given, path, words):
        with self.lock:
            number = len(self.library) + 1
            self.library["file-%d" % number] = (path.name, path.read_bytes())
        return "file-%d" % number, "%s/file-%d" % (self.library_address, number)

    def send_to_page(self, given, view):
        self.pages.append(view)


# --- one run ----------------------------------------------------------------------------------------------------------

class Room:
    def room(self, in_flight):
        return 100

    def heavy_fits(self, kind, in_flight):
        return True


class Run:
    """One run folder, the real runner, and a stand-in for the work of each lane."""

    def __init__(self, tmp, asked, minutes=MINUTES):
        self.tmp, self.asked, self.made, self.broken = Path(tmp), tuple(asked), {}, {}
        self.dir = Path(tmp) / "run"
        self.lock = threading.Lock()
        RunFolder.create(self.dir, run="run-1", title=u20.TITLE, asked=list(asked))
        self.outline = dict(u20.outline(steps=3), minutes=minutes, motion_slides=[1, 4])
        intake = {"deck_slug": u18.SLUG, "title": u20.TITLE, "audience": u18.AUDIENCE, "goal": "Buy my offer",
                  "offer_name": u18.OFFER, "final_price": u18.PRICE, "duration_min": minutes,
                  "cta_action": "Get the course", "brand_primary": "#1a2b6d", "company": u18.COMPANY,
                  "client_name": "Test Client"}
        self.plan = {"outline": self.outline, "offer": dict(u20.offer(), call_to_action="Get the course")}
        (self.dir / "plan" / "intake.json").write_text(json.dumps(intake))

    # the runner side
    def modules(self):
        plan = types.SimpleNamespace(__name__="plan", AFTER=(), units=lambda run_dir, asked: [
            Unit("plan/" + name, "plan", "local", "plan/%s.json" % name, self.work) for name in self.plan])
        lanes = [copy, extras, page_install, pages, picture_check, pictures, prompts, signature_pages, speech, video, bundle, deliver]
        return [plan] + [types.SimpleNamespace(__name__=lane.__name__, AFTER=getattr(lane, "AFTER", ()),
                                               units=lambda run_dir, asked, lane=lane: [
                                                   dataclasses.replace(u, work=self.wrap(u), at_once=None)
                                                   for u in lane.units(run_dir, asked)]) for lane in lanes]

    REAL = ("powerpoint", "pdf/deck", "teleprompter", "page/", "receipt")

    def wrap(self, unit):
        real = unit.work if unit.name.startswith(self.REAL) else None
        return lambda given: self.work(given, real)

    def work(self, given, real=None):
        """Make the unit's file. `broken[name]` is a list of bad files to hand over first, one for each try."""
        name = given.unit.name
        with self.lock:
            self.made[name] = self.made.get(name, 0) + 1
            bad = self.broken[name].pop(0) if self.broken.get(name) else None
        if bad is not None:
            return given.save(bad(self) if callable(bad) else bad)
        return real(given) if real else given.save(self.good(name, given))

    def start(self):
        self.runner = Runner(self.dir, modules=self.modules(), provider_limit=100, safe_width=Room(),
                             money=MoneyGuard(500.0), tick_seconds=0.005, idle_seconds=0.02)
        self.box = {}

        def go():
            try:
                self.box["summary"] = self.runner.run()
            except BaseException as exc:  # noqa: BLE001 -- shown by finish()
                self.box["error"] = exc
        self.thread = threading.Thread(target=go, daemon=True)
        self.thread.start()
        return self

    def finish(self, timeout=90.0):
        self.thread.join(timeout)
        if self.thread.is_alive():
            self.stop()
            raise AssertionError("the run did not finish: %s" % self.tail())
        assert "error" not in self.box, self.box["error"]
        assert self.box["summary"]["state"] == "done", self.tail()
        return self

    def stop(self):
        self.runner.stop()
        self.thread.join(20)
        assert not self.thread.is_alive()

    def wait(self, check, timeout=60.0):
        end = time.monotonic() + timeout
        while not check():
            assert "error" not in self.box, self.box["error"]
            if time.monotonic() > end:
                tail = self.tail()
                self.stop()
                raise AssertionError("waited too long: %s" % tail)
            time.sleep(0.01)

    # what the run folder says
    def tail(self):
        return [line for line in self.lines() if line["event"] in ("failed", "decision_opened")][-6:]

    def lines(self, event=None, unit=None):
        return [line for line in read_lines(self.dir / "ledger.jsonl")
                if event in (None, line["event"]) and unit in (None, line.get("unit"))]

    def units(self):
        return json.loads((self.dir / "units.json").read_text())["units"]

    def state(self):
        return json.loads((self.dir / "RUN.json").read_text())["state"]

    def receipt(self, lane):
        return json.loads((self.dir / "delivery" / ("%s-receipt.json" % lane)).read_text())

    def log(self, lane):
        """What was sent, file by file. The receipt keeps to the contract's three fields; this has the file too."""
        return json.loads((self.dir / "delivery" / (".sent-%s.json" % lane)).read_text())["sent"]

    def redos(self):
        return [line["redo"] for line in self.lines("failed") if line.get("redo")]

    # the stand-ins
    def talk(self, leave_out=(), empty=()):
        plan = speech._plan(self.dir)
        plan = dataclasses.replace(plan, slides=tuple(s for s in plan.slides if s.number not in leave_out))
        return speech._render_speech(plan, {s.number: "" if s.number in empty else
                                            "Here is what I say on slide %d today." % s.number for s in plan.slides})

    def seconds(self, number, share=1.0):
        plan = speech._plan(self.dir)
        words = sum(s.budget for s in plan.slides)
        return share * plan.minutes * 60.0 * next(s.budget for s in plan.slides if s.number == number) / words

    def film(self, **changes):
        """The joined video, as long as the voice files, with the timing track the real join writes."""
        total = sum(json.loads(p.read_text())["seconds"] for p in sorted((self.dir / "audio").glob("*.mp3")))
        (self.dir / "clips" / "video-timing.json").write_text(json.dumps({"total_audio_sec": total}))
        return media(**dict({"seconds": total}, **changes))

    def good(self, name, given):
        step, what = name.split("/")
        number = int(what[-3:]) if what[-3:].isdigit() else 0
        attempt = self.made[name]
        numbers = [s["slide"] for s in self.outline["slides"]]
        spoken = ["Slide %d\nWords for this one" % n for n in numbers]
        if step == "plan":
            return json.dumps(self.plan[what])
        if step == "picture":
            return picture("%s try %d" % (name, attempt))
        if step == "page_copy":
            return json.dumps(dict(u18.PAGE_REPLIES[what], page=what))
        if step == "page_design":
            return u18.PNG
        if step == "install":
            return json.dumps({"status": "draft_installed", "every_page_not_live": True, "page": what, "notes": []})
        if step == "publish":
            return json.dumps({"status": "drafts", "notes": []})
        if step in ("stitch", "tag"):
            return self.talk()
        if step in ("pdf", "guide"):
            return text_pdf(spoken)
        if step == "voice":
            return media(seconds=self.seconds(number))
        if step == "join":
            return self.film()
        if step == "upload":
            return json.dumps({"lane": "video", "files": [], "notes": ["Your video is in your media library."],
                               "sent": [{"to": "media_library", "t": "2026-12-24T09:00:00-05:00", "id": "vid-1"}],
                               "ghl_url": "https://files.test/vid-1"})
        if step == "motion":
            return media(seconds=4.0)
        if name in ("workbook/pdf", "workbook/fillable"):
            return image_pdf(self.tmp, extras.workbook_outline(self.dir)["page_count"])
        if step in ("workbook", "infographic"):
            return u20.png_bytes()
        if step == "infographic_check":
            return json.dumps({"pass": True, "sha256": bundle._sha(self.dir / "extras" / "infographic.png")})
        if step == "email":
            return json.dumps({"subject": "Email %d" % number, "body": "Hello from email %d." % number})
        return json.dumps({"made": name, "passed": True})
