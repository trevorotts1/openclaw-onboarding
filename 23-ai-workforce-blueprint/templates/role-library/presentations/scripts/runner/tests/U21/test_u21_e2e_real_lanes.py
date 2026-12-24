"""W2-D1: the real runner on the real lane files, one small run through every lane to done.

Runner(modules=discover_lanes()) on a 2-slide finished-plan run asking for every lane.
The plan units are already done (the plan lane cannot make a 2-slide talk); every other
unit's work function is the lane file's own. Only the outside is faked: a scripted writer
per unit kind, a fake KIE transport, a fake Fish service on loopback, and fake
ffmpeg/ffprobe/libreoffice/tag/pdf programs. Asserts: done with a receipt per lane,
each paid start written down (submitting) before the paid call, one failed picture
repaired by the redo ladder, and a finished file removed by hand built again before done.
"""
from __future__ import annotations

import io
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build_deck as bd  # noqa: E402
import build_infographic as bi  # noqa: E402
import kie_generate  # noqa: E402
import prompt_gate  # noqa: E402
import workbook_builder as wb  # noqa: E402
from presentation_job import governor  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner, discover_lanes  # noqa: E402
from runner.unit_api import LANES, Answer  # noqa: E402
from u21_harness import install_tools, text_pdf  # noqa: E402

KEY = "not-a-real-key-e2e"
TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
RECEIPT_LANES = tuple(l for l in LANES if l not in ("plan", "bundle"))
REAL_URLOPEN = urllib.request.urlopen

PAGE_REPLIES = {
    "sales": {"headline": "Build a habit that stays", "subhead": "The Quiet Habit Course for busy people.",
              "proof": "One reader kept the habit for a year.", "cta": "Get the course"},
    "checkout": {"headline": "Complete Your Order", "subhead": OFFER, "order_line": OFFER + " - $497",
                 "reassurance": "Your details are safe with us.", "cta": "Complete Order"},
    "vsl": {"headline": "Watch the Quiet Habit training", "subhead": "A calm plan for busy people.",
            "cta": "Watch the free training"},
}
COPY_ANSWERS = {
    1: {"headline": "You Keep The Habit In Ten Minutes", "subhead": "One small cue makes the first step easy.",
        "supporting": ["5 short lessons"], "presenter_note": "Most people start big and stop by Friday. Today you pick one cue that fits your morning."},
    2: {"headline": "Start Small And Keep Going", "subhead": "A steady rhythm beats a big plan.",
        "supporting": ["Daily prompts"], "presenter_note": "Start with the smallest step you can keep. That small step is the whole trick."},
}
SCENE_SENTENCES = (
    "Warm window light settles across a quiet empty room with a wooden table and soft clean space on the wall. ",
    "A notebook and a plain cup rest on the table beside one small object in the warm palette. ",
    "The tall window lets in gentle daylight that leaves generous open space for the slide typography. ",
    "Soft shadows fall across the calm wall behind the table, keeping the background quiet and uncluttered. ",
    "The room reads as a simple honest workspace with believable depth and natural texture throughout. ",
    "Every object sits to scale for a normal living space, keeping the scene grounded and true in every detail. ",
    "The light falls from one clear direction, carrying warmth across the table and leaving the edges calm. ",
    "Fine texture stays visible in the wood, the paper, and the fabric, keeping the whole frame natural and rich. ",
)
SCENE_WORDS = ("fine", "detail", "warm", "shadow", "calm", "focus", "quiet", "depth", "steady", "gentle", "texture", "real")


def make_scene(chars):
    want = max(2, int(chars))
    parts, total, index = [], 0, 0
    while True:
        sentence = SCENE_SENTENCES[index % len(SCENE_SENTENCES)].strip()
        index += 1
        if total + len(sentence) + 1 > want:
            break
        parts.append(sentence)
        total += len(sentence) + 1
    text = " ".join(parts).strip()
    word_index = 0
    while True:
        candidate = (text + " " + SCENE_WORDS[word_index % len(SCENE_WORDS)]).strip()
        word_index += 1
        if len(candidate) + 1 > want:
            break
        text = candidate
    return text.rstrip(" .,;:") + "."


def portrait_png(width=1440, height=2560, floor=110_000):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    pad = chunk(b"tEXt", b"pad\x00" + b"x" * max(0, floor))
    return b"\x89PNG\r\n\x1a\n" + ihdr + pad + chunk(b"IEND", b"")


def deck_png(seed):
    from PIL import Image
    color = (60 + seed * 37 % 120, 80 + seed * 53 % 100, 130)
    out = io.BytesIO()
    Image.new("RGB", (2560, 1440), color).save(out, "PNG")
    return out.getvalue()


def image_pdf_bytes(path, count):
    from PIL import Image
    imgs = [Image.new("RGB", (120, 156), (40, 60 * (i % 3), 120)) for i in range(count)]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(path, save_all=True, append_images=imgs[1:])


def ledger_snapshot(run_dir):
    lines = read_lines(Path(run_dir) / "ledger.jsonl")
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].get("event") == "submitting":
            return len(lines), lines[index].get("tag"), lines[index].get("unit")
    return len(lines), None, None


class Pick:
    def __init__(self, role, provider, model, family):
        self.role, self.provider, self.model, self.family = role, provider, model, family


class BoundWriter:
    def __init__(self, client, unit, rung):
        self.client, self.unit, self.rung = client, unit, rung

    def write(self, shared, own, pictures=()):
        name = self.unit.name
        self.client.calls.append(name)
        if name.startswith("picture_check/"):
            slide = int(name[-3:])
            with self.client.lock:
                seen = self.client.picture_checks.get(slide, 0)
                self.client.picture_checks[slide] = seen + 1
            if slide == 2 and seen == 0:
                return Answer(json.dumps({"passed": False, "problems": ["The headline words are cut off at the edge."]}))
            return Answer(json.dumps({"passed": True, "problems": []}))
        if name.startswith("copy_check/"):
            return Answer(json.dumps({"passed": True, "problems": []}))
        if name.startswith("infographic_check/"):
            return Answer(json.dumps({"pass": True, "reason": "The words read cleanly."}))
        if name.startswith("copy/slide-"):
            slide = int(re.search(r"slide (\d+) of", own).group(1))
            return Answer(json.dumps(COPY_ANSWERS[slide]))
        if name.startswith("script/slide-"):
            want = int(re.search(r"Write about (\d+) words", own).group(1))
            words = (["clear", "words", "land", "with", "warmth", "and", "care"] * (want // 7 + 2))[:want]
            return Answer(" ".join(words) + ".")
        if name == "stitch/speech":
            return Answer(json.dumps({"changes": []}))
        if name.startswith("page_copy/"):
            return Answer(json.dumps(PAGE_REPLIES[name.split("/")[1]]))
        if name.startswith("email/"):
            number = re.search(r"Write email (\d+) of", own).group(1)
            return Answer(json.dumps({"subject": "Email %s subject" % number, "body": "Hello from email %s." % number}))
        if name.startswith("prompt/"):
            wanted = re.search(r"(?:in exactly|Add exactly) (\d+) (?:more )?characters", own)
            return Answer(make_scene(int(wanted.group(1)) if wanted else 4000))
        raise AssertionError("unexpected writer unit %s" % name)


class FakeWriters:
    def __init__(self):
        self.calls = []
        self.picture_checks = {}
        self.lock = threading.Lock()
        self.bulk = Pick("bulk", "deepseek", "deepseek-flash", "deepseek")
        self.strong = Pick("strong", "deepseek", "deepseek-flash", "deepseek")
        self.next = Pick("next", "openrouter", "deepseek-flash", "deepseek")
        self.checker = Pick("checker", "openrouter", "google/gemini-2.5-flash", "gemini")

    def picks(self):
        return {"bulk": self.bulk, "next": self.next, "strong": self.strong, "checker": self.checker}

    def checker_exception(self):
        return None

    def writer_for(self, unit, rung=1):
        return BoundWriter(self, unit, rung)


class Room:
    def room(self, in_flight):
        return 100

    def heavy_fits(self, kind, in_flight):
        return True


class FakeKie:
    """Fake KIE behind urlopen for the deck-picture lane (build_deck's own calls)."""

    def __init__(self, run_dir, ops, fish_url):
        self.run_dir, self.ops, self.fish_url = Path(run_dir), ops, fish_url
        self.jobs, self.next_id, self.lock = {}, 0, threading.Lock()

    def urlopen(self, req, timeout=None):
        url = req.full_url
        if self.fish_url and url.startswith(self.fish_url):
            return REAL_URLOPEN(req, timeout=timeout)
        assert req.get_header("Authorization") == "Bearer " + KEY, url
        if url == bd.CREATE_URL:
            return self._create(json.loads(req.data))
        if url.startswith(bd.POLL_URL):
            task_id = re.search(r"taskId=([^&]+)", url).group(1)
            return io.BytesIO(json.dumps({"code": 200, "data": {"state": "success", "creditsConsumed": 1,
                "resultJson": json.dumps({"resultUrls": ["https://cdn.example/%s.png" % task_id]})}}).encode())
        if url.startswith("https://cdn.example/"):
            task_id = Path(url).stem
            with self.lock:
                seed = int(task_id.split("-")[1])
            return io.BytesIO(deck_png(seed))
        raise AssertionError("a call to somewhere else: %s" % url)

    def _create(self, body):
        with self.lock:
            self.next_id += 1
            task_id = "task-%d" % self.next_id
            self.jobs[task_id] = body
            self.ops.append(("kie_create",) + ledger_snapshot(self.run_dir) + (body["input"]["prompt"],))
        return io.BytesIO(json.dumps({"code": 200, "data": {"taskId": task_id}}).encode())


class FakeFish:
    def __init__(self, run_dir, ops):
        self.run_dir, self.ops, self.calls = Path(run_dir), ops, []
        self.server = None

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                fake.calls.append(body)
                fake.ops.append(("fish",) + ledger_snapshot(fake.run_dir) + ("",))
                audio = b"ID3\x04\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"fish-audio-frame" * 900
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(audio)))
                self.end_headers()
                self.wfile.write(audio)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


FFPROBE = r'''
import json, sys
args = sys.argv[1:]
path = args[-1]
if path.endswith(".mp3"):
    print("60.0"); sys.exit(0)
if "select_streams" in args:
    print(json.dumps({"streams": [{"codec_type": "video", "width": 1920, "height": 1080}],
                      "format": {"duration": "4.0", "size": "2048"}})); sys.exit(0)
print(json.dumps({"streams": [{"codec_type": "video", "width": 1920, "height": 1080},
                              {"codec_type": "audio"}],
                  "format": {"duration": "120.0", "size": "2048"}}))
'''
FFMPEG = r'''
import os, sys, time
from pathlib import Path
args = sys.argv[1:]
if "volumedetect" in args:
    sys.stderr.write("[fake] max_volume: -3.0 dB\n"); sys.exit(0)
if "-filter_complex" in args:
    release = os.environ.get("E2E_RELEASE_JOIN")
    if release:
        for _ in range(12000):
            if Path(release).exists(): break
            time.sleep(0.05)
    Path(args[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42joined-video-bytes"); sys.exit(0)
if "null" in args and "-f" in args:
    sys.exit(0)
Path(args[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42clip-bytes")
'''
PDF_HELPER = r'''
import re
def slide_texts(md):
    out = {}
    parts = re.split(r"^## Slide (\d+) --.*$", md, flags=re.M)
    for i in range(1, len(parts), 2):
        body = parts[i + 1]
        body = body.split("\n---")[0]
        lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith(">")]
        out[int(parts[i])] = "\n".join(lines)
    return out
def text_pdf(pages):
    parts = ["<< /Type /Catalog /Pages 2 0 R >>",
             "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % (4 + 2 * i) for i in range(len(pages))), len(pages)),
             "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, words in enumerate(pages):
        drawn = "BT /F1 14 Tf 72 700 Td 20 TL %s ET" % " ".join("(%s) Tj T*" % line.replace("(", "").replace(")", "") for line in words.split("\n"))
        parts += ["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources << /Font << /F1 3 0 R >> >> >>" % (5 + 2 * i),
                  "<< /Length %d >>\nstream\n%s\nendstream" % (len(drawn), drawn)]
    out, places = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out)); out += ("%d 0 obj\n%s\nendobj\n" % (number, part)).encode()
    table = "xref\n0 %d\n0000000000 65535 f \n%s" % (len(parts) + 1, "".join("%010d 00000 n \n" % p for p in places))
    return out + ("%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (table, len(parts) + 1, len(out))).encode()
def pdf_pages(md):
    texts = slide_texts(md)
    return text_pdf(["Slide %d\n%s" % (n, texts[n][:200]) for n in sorted(texts)])
'''
TAG_SCRIPT = r'''
import sys
from pathlib import Path
stage = Path(sys.argv[sys.argv.index("--run-dir") + 1])
src = stage / "working" / "deliverables" / "PRESENTERS-SPEECH.md"
(stage / "working" / "deliverables" / "PRESENTERS-SPEECH-FISH-TAGGED.md").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
'''
TELEPROMPTER_SCRIPT = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from _e2e_pdf import slide_texts
args = sys.argv[1:]
speech = Path(args[args.index("--speech") + 1]).read_text(encoding="utf-8")
out = Path(args[args.index("--out") + 1])
slides = [{"no": n, "blocks": [{"type": "body", "text": t}]} for n, t in sorted(slide_texts(speech).items())]
out.write_text('<html><body><script id="speech-data" type="application/json">%s</script></body></html>' % json.dumps({"slides": slides}), encoding="utf-8")
'''
SPEECH_PDF_SCRIPT = r'''
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from _e2e_pdf import pdf_pages
args = sys.argv[1:]
Path(args[args.index("--out") + 1]).write_text("{}", encoding="utf-8")
Path(args[args.index("--pdf-out") + 1]).write_bytes(pdf_pages(Path(args[args.index("--speech") + 1]).read_text(encoding="utf-8")))
'''
GUIDE_SCRIPT = r'''
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from _e2e_pdf import pdf_pages
stage = Path(sys.argv[sys.argv.index("--run-dir") + 1])
md = (stage / "working" / "deliverables" / "PRESENTERS-SPEECH.md").read_text(encoding="utf-8")
(stage / "working" / "deliverables" / "PRESENTER-GUIDE.pdf").write_bytes(pdf_pages(md))
'''


def fast_makers(run_dir, kind="slide"):
    quality = "high" if kind == "slide" else "medium"
    pair = [("sunburst", "gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image"),
            ("flare", "gpt-image-2-6/flare-text-to-image", "gpt-image-2-6/flare-image-to-image")]
    makers = [{"name": n, "text_to_image": t, "image_to_image": i, "photo_field": "input_urls",
               "most_photos": 16, "quality": quality, "output_format": None, "longest_prompt": 20000,
               "price": {"credits": 1.0, "usd_per_credit": 0.005}} for n, t, i in pair]
    return {"model": makers[0]["text_to_image"], "first": makers[0], "second": makers[1], "note": ""}


def make_run(tmp_path):
    run_dir = Path(tmp_path) / "run"
    RunFolder.create(run_dir, run="run-1", title=TITLE, asked=list(LANES))
    outline = {
        "deck_type": "presentation", "title": TITLE, "slide_count": 2, "minutes": 2,
        "teaching_steps": 1, "motion_slides": [1],
        "hook_package": {"central_hook": "Small steps keep the promise you made to yourself.",
                         "section_hooks": ["One small cue"]},
        "research": {"key_points": ["One small habit beats a big plan."],
                     "audience_pains": ["They stop after a week."],
                     "proof": ["A reader kept it for a year."]},
        "arc": {"promise": "A steady rhythm in ten minutes a day.", "turning_point": "The first week they kept it small.",
                "phases": {"opening": "Their story", "body": "The steps"}},
        "phases": [{"id": "opening", "name": "Opening", "order": 1, "start": 1, "end": 1, "count": 1}],
        "slides": [
            {"slide": 1, "phase": "opening", "label_slide": True, "title": "A cue you can keep",
             "body": "One small cue starts the habit.", "purpose": "Open with the ache and the cue.",
             "suggested_image": "A calm desk with a notebook in warm light.", "tags": []},
            {"slide": 2, "phase": "body", "label_slide": False, "title": "Start with one small step",
             "body": "The smallest step is the one to keep.", "purpose": "Teach the first small step.",
             "suggested_image": "A simple calendar page on a calm desk.", "tags": []},
        ],
    }
    offer = {"title": TITLE, "deck_type": "presentation", "minutes": 2,
             "offer": {"name": OFFER, "price": "$497", "promise": "A steady rhythm in ten minutes a day.",
                       "what_you_get": ["Five short lessons", "A one-page tracker", "Daily prompts"],
                       "proof": ["One reader kept it a year."], "guarantee": "Try it for two weeks.",
                       "honest_scarcity": "The group starts once this season.", "close": "Start with one small step today."},
             "research": {"key_points": ["Small cues win."], "audience_pains": ["Starting strong then stopping."], "sources": []},
             "call_to_action": "Get the course", "offer_tokens": [OFFER]}
    intake = {"deck_slug": "quiet-habit", "title": TITLE, "topic": "A calm way to build one small habit.",
              "client_name": "Test Client", "audience": "busy people who start strong and stop",
              "goal": "Buy my offer", "offer_name": OFFER, "final_price": "$497", "duration_min": 2,
              "cta_action": "Get the course", "tone": "warm and direct", "company": "Quiet Habit Studio",
              "brand_primary": "#1a2b6d", "voice": "studio", "speech_speed_preference": "default",
              "brand": {"palette": {"primary": "#3D2B1F", "secondary": "#C0653C", "accent": "#C9A227",
                                    "base": "#F5EDE3", "ink": "#3D2B1F"}}}
    (run_dir / "plan").mkdir(parents=True, exist_ok=True)
    (run_dir / "plan" / "outline.json").write_text(json.dumps(outline))
    (run_dir / "plan" / "offer.json").write_text(json.dumps(offer))
    (run_dir / "plan" / "intake.json").write_text(json.dumps(intake))
    with RunFolder(run_dir) as folder:
        folder.resume([("plan", "plan/outline"), ("plan", "plan/offer")])
        for name, rel in (("plan/outline", "plan/outline.json"), ("plan/offer", "plan/offer.json")):
            folder.ledger.send("done", "plan", name, rung=1, file=rel, credits=0.0, dollars=0.0).result()
        folder.tick()
    return run_dir


def answer_open(run_dir, decision_id, answer_key):
    path = Path(run_dir) / "decisions.jsonl"
    if not path.is_file():
        return False
    last = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("id") == decision_id:
            last = rec
    if last is None or last.get("state") != "open":
        return False
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(dict(last, state="answered", answer=answer_key,
                                  answered_by="person", answered_from="test")) + "\n")
    return True


def tail(run_dir, count=14):
    lines = read_lines(Path(run_dir) / "ledger.jsonl")
    return [line for line in lines if line["event"] in ("failed", "decision_opened")][-count:]


def test_real_lanes_run_to_done(tmp_path, monkeypatch):
    install_tools(tmp_path, monkeypatch)
    tools = Path(tmp_path) / "tools"
    for name, body in (("ffprobe", FFPROBE), ("ffmpeg", FFMPEG)):
        (tools / name).write_text("#!/usr/bin/env python3\n" + body)
        (tools / name).chmod(0o755)
    scripts_dir = Path(tmp_path) / "fake_scripts"
    scripts_dir.mkdir()
    (scripts_dir / "_e2e_pdf.py").write_text(PDF_HELPER)
    for name, body in (("tag_fish.py", TAG_SCRIPT), ("teleprompter.py", TELEPROMPTER_SCRIPT),
                       ("speech_pdf.py", SPEECH_PDF_SCRIPT), ("guide.py", GUIDE_SCRIPT)):
        (scripts_dir / name).write_text(body)

    run_dir = make_run(tmp_path)
    ops = []
    fish = FakeFish(run_dir, ops)
    fish_url = fish.start()
    kie = FakeKie(run_dir, ops, fish_url)
    modules = discover_lanes()
    by_file = {Path(m.__file__).name: m for m in modules}
    pictures_m, pages_m, speech_m = by_file["pictures.py"], by_file["pages.py"], by_file["speech.py"]
    extras_m, install_m = by_file["extras.py"], by_file["page_install.py"]
    deliver_m, video_m = by_file["deliver.py"], by_file["video.py"]

    monkeypatch.setenv("KIE_API_KEY", KEY)
    monkeypatch.setenv("FISH_AUDIO_BASE_URL", fish_url)
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "fake-fish-key")
    monkeypatch.setenv("FISH_AUDIO_VOICE_ID", "studio-voice-1")
    monkeypatch.delenv("FISH_AUDIO_MODEL", raising=False)
    monkeypatch.setenv("E2E_RELEASE_JOIN", str(Path(tmp_path) / "release-join"))
    monkeypatch.setattr(prompt_gate, "ocr_engine_diagnostic", lambda: {
        "available": False, "engine": None, "reason": "pytesseract-import-failed", "detail": "offline"})
    monkeypatch.setattr(urllib.request, "urlopen", kie.urlopen)

    # deck pictures lane (real work, fake makers/key/transport edges)
    monkeypatch.setattr(pictures_m, "choose_makers", fast_makers)
    monkeypatch.setattr(pictures_m, "_kie_key", lambda: KEY)
    monkeypatch.setattr(pictures_m, "_photos", lambda run_dir, number: [])
    monkeypatch.setattr(bd, "_ensure_english_pin", lambda text: text)
    monkeypatch.setattr(governor, "acquire", lambda *a, **k: object())
    monkeypatch.setattr(governor, "release", lambda lease: None)
    monkeypatch.setattr(governor, "kie_answer", lambda *a, **k: None)

    # page designs lane (real work, fake KIE helper edges)
    page_ids = {"next": 0}
    page_lock = threading.Lock()

    def page_submit(entry, api_key):
        with page_lock:
            page_ids["next"] += 1
            task_id = "task-page-%d" % page_ids["next"]
        ops.append(("page_submit",) + ledger_snapshot(run_dir) + (entry.get("slide", ""),))
        return task_id

    monkeypatch.setattr(pages_m, "_acquire_kie_turn", lambda key: ("lease", key))
    monkeypatch.setattr(pages_m, "_release_kie_turn", lambda lease: None)
    monkeypatch.setattr(pages_m, "_report_kie_answer", lambda code, key: None)
    monkeypatch.setattr(pages_m, "_wait", lambda: None)
    monkeypatch.setattr(kie_generate, "_submit_slide", page_submit)
    monkeypatch.setattr(kie_generate, "poll_task_once",
                        lambda task_id, api_key: {"state": "success", "result_url": "https://fake.test/%s.png" % task_id})
    monkeypatch.setattr(kie_generate, "_download",
                        lambda url, dest, api_key: Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 48))

    # extras lane (real work, fake KIE helpers + fake assembly/motion programs)
    wb_state = {"n": 0}
    bi_state = {"n": 0}
    xlock = threading.Lock()

    def wb_submit(payload, api_key, turn_taken=False):
        with xlock:
            wb_state["n"] += 1
            task_id = "task-wb-%d" % wb_state["n"]
        ops.append(("wb_submit",) + ledger_snapshot(run_dir) + (str(payload.get("id", "")),))
        return task_id

    def bi_submit(prompt, api_key, logo_url=None, model_t2i=None, model_i2i=None, aspect_ratio=None, turn_taken=False):
        with xlock:
            bi_state["n"] += 1
            task_id = "task-bi-%d" % bi_state["n"]
        ops.append(("bi_submit",) + ledger_snapshot(run_dir) + ("infographic",))
        return task_id

    def kie_poll_ok(method, url, api_key, body=None, timeout=None):
        return {"code": 200, "data": {"state": "success",
                "resultJson": json.dumps({"resultUrls": ["https://cdn.example/img.png"]})}}

    def wb_download(url, dest):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(portrait_png())
        return Path(dest).stat().st_size

    def bi_download(url, dest, api_key):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(portrait_png())
        return Path(dest).stat().st_size

    def fake_run(given, argv):
        args = [str(a) for a in argv]
        if any("workbook_builder.py" in a for a in args):
            manifest_path = Path(args[5])
            out_path = Path(args[7])
            count = json.loads(manifest_path.read_text())["page_count"]
            image_pdf_bytes(out_path, count)
            return subprocess.CompletedProcess(args, 0, "", "")
        if any(a.endswith("motion_contracts.py") for a in args):
            return subprocess.run(args, capture_output=True, text=True)
        if any(a.endswith("build_standalone.py") for a in args):
            final = Path(args[args.index("--stage") + 1]) / "job" / "renders" / "final.mp4"
            final.parent.mkdir(parents=True, exist_ok=True)
            final.write_bytes(b"\x00\x00\x00\x18ftypmp42 fake clip bytes")
            return subprocess.CompletedProcess(args, 0, "", "")
        if any(a.endswith("powerpoint_package.py") for a in args):
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "unexpected program")

    monkeypatch.setattr(extras_m, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras_m, "_release_turn", lambda lease: None)
    monkeypatch.setattr(extras_m, "_run", fake_run)
    monkeypatch.setattr(wb, "_load_api_key", lambda: KEY)
    monkeypatch.setattr(wb, "submit_page", wb_submit)
    monkeypatch.setattr(wb, "_http_json", kie_poll_ok)
    monkeypatch.setattr(wb, "download", wb_download)
    monkeypatch.setattr(wb, "POLL_INTERVAL_S", 0.01, raising=False)
    monkeypatch.setattr(bi, "load_api_key", lambda: KEY)
    monkeypatch.setattr(bi, "submit_task", bi_submit)
    monkeypatch.setattr(bi, "_http_json", kie_poll_ok)
    monkeypatch.setattr(bi, "download_image", bi_download)
    monkeypatch.setattr(bi, "POLL_FAST_S", 0.01, raising=False)

    # speech lane wrapped scripts: fake tag/teleprompter/pdf/guide programs
    monkeypatch.setattr(speech_m, "SPEECH_TAG_SCRIPT", scripts_dir / "tag_fish.py")
    monkeypatch.setattr(speech_m, "TELEPROMPTER_SCRIPT", scripts_dir / "teleprompter.py")
    monkeypatch.setattr(speech_m, "SPEECH_PDF_SCRIPT", scripts_dir / "speech_pdf.py")
    monkeypatch.setattr(speech_m, "PRESENTER_GUIDE_SCRIPT", scripts_dir / "guide.py")

    # page install: this box is not connected, so pages go as zip files (real lane path)
    monkeypatch.setattr(install_m, "_connected_location", lambda: "")
    monkeypatch.setattr(install_m, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(video_m, "_media_connected", lambda: False)

    # delivery outside
    chat = []
    library = {}

    def send_to_library(given, path, words):
        number = len(library) + 1
        library["file-%d" % number] = (path.name, path.read_bytes())
        return "file-%d" % number, "https://files.test/file-%d" % number

    monkeypatch.setattr(deliver_m, "send_to_chat",
                        lambda given, path, words: chat.append(path.name) or "msg-%d" % len(chat))
    monkeypatch.setattr(deliver_m, "send_to_library", send_to_library)
    monkeypatch.setattr(deliver_m, "library_is_connected", lambda: False)
    monkeypatch.setattr(deliver_m, "this_is_a_mac", lambda: True)
    monkeypatch.setattr(deliver_m, "downloads_folder", lambda: Path(tmp_path) / "home" / "Downloads")
    monkeypatch.setattr(deliver_m, "send_to_page", lambda given, view: None)

    writers = FakeWriters()
    runner = Runner(run_dir, modules=modules, writers=writers, provider_limit=100, safe_width=Room(),
                    money=MoneyGuard(500.0), tick_seconds=0.005, idle_seconds=0.02, warn=lambda line: None)
    box = {}

    def go():
        try:
            box["summary"] = runner.run()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    deleted = released = False
    deadline = time.monotonic() + 300
    try:
        while thread.is_alive():
            assert time.monotonic() < deadline, "run did not finish: %s" % tail(run_dir)
            assert "error" not in box, box.get("error")
            answer_open(run_dir, "connect_pages", "B")
            lines = read_lines(run_dir / "ledger.jsonl")
            dones = [l for l in lines if l.get("unit") == "workbook/pdf" and l["event"] == "done"]
            if not deleted and dones:
                (run_dir / "extras" / "workbook.pdf").unlink()
                deleted = True
            elif deleted and not released and len(dones) >= 2:
                (Path(tmp_path) / "release-join").write_text("go")
                released = True
            time.sleep(0.02)
    finally:
        if not released:
            (Path(tmp_path) / "release-join").write_text("go")
        if thread.is_alive():
            runner.stop()
            thread.join(20)
        fish.close()
    assert "error" not in box, box.get("error")
    summary = box.get("summary") or {}
    assert summary.get("state") == "done", (summary, tail(run_dir))
    assert deleted and released, "the removed workbook.pdf was not rebuilt before the join was released"

    lines = read_lines(run_dir / "ledger.jsonl")
    units = json.loads((run_dir / "units.json").read_text())["units"]
    assert all(u["state"] == "done" for u in units.values()), [n for n, u in units.items() if u["state"] != "done"]
    for lane in RECEIPT_LANES:
        receipt = json.loads((run_dir / "delivery" / ("%s-receipt.json" % lane)).read_text())
        assert receipt["lane"] == lane and receipt["files"], lane
        for item in receipt["files"]:
            path = run_dir / item["file"]
            assert path.stat().st_size == item["bytes"] > 0, (lane, item)

    # one failed picture repaired by the redo ladder, not dropped
    back = [l for l in lines if l["event"] == "failed" and l.get("unit") == "picture_check/slide-002"
            and l.get("redo") == "picture/slide-002"]
    assert len(back) == 1, back
    assert len([l for l in lines if l.get("unit") == "picture/slide-002" and l["event"] == "done"]) == 2
    assert len([l for l in lines if l.get("unit") == "picture/slide-002" and l["event"] == "submitted"]) == 2
    assert json.loads((run_dir / "checks" / "picture-slide-002.json").read_text())["passed"] is True

    # every paid start was written down (submitting) before the paid call
    submitting_at, submitted_at = {}, {}
    for index, line in enumerate(lines):
        if line["event"] == "submitting" and line.get("tag"):
            submitting_at[line["tag"]] = index
        if line["event"] in ("submitted", "resent") and line.get("tag"):
            submitted_at[line["tag"]] = index
    for tag, index in submitted_at.items():
        assert tag in submitting_at and submitting_at[tag] < index, tag
    kinds = {}
    for op in ops:
        kind, at_call, tag, unit = op[0], op[1], op[2], op[3]
        kinds[kind] = kinds.get(kind, 0) + 1
        assert tag is not None and tag in submitting_at, (op, tail(run_dir))
        assert submitting_at[tag] < at_call, op
    assert kinds.get("kie_create", 0) >= 3, kinds
    assert kinds.get("page_submit", 0) == 3, kinds
    assert kinds.get("wb_submit", 0) >= 2, kinds
    assert kinds.get("bi_submit", 0) == 1, kinds
    assert kinds.get("fish", 0) == 2, kinds
    assert len(fish.calls) == 2

    # the removed finished file was built again before done
    assert len([l for l in lines if l.get("unit") == "workbook/pdf" and l["event"] == "done"]) == 2
    assert (run_dir / "extras" / "workbook.pdf").stat().st_size > 0
