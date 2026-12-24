"""Fakes and fixtures for the U20 extras lane tests. No network, no real provider, no paid call."""
from __future__ import annotations

import json
import struct
import sys
import threading
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = next(p for p in (SCRIPTS, *SCRIPTS.parents)
            if (p / "50-email-engine" / "SKILL.md").is_file())
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer  # noqa: E402

TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
PROMISE = "A steady habit in ten minutes a day."


def png_bytes(width=1440, height=2560, floor=110_000) -> bytes:
    """A structurally real PNG (signature + IHDR) padded past the picture floor."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    pad = chunk(b"tEXt", b"pad\x00" + b"x" * max(0, floor))
    return b"\x89PNG\r\n\x1a\n" + ihdr + pad + chunk(b"IEND", b"")


def image_pdf(path, page_count: int, blank_pages=()) -> None:
    """A real image-only PDF with `page_count` pages (PIL), optional blank pages (pypdf)."""
    from PIL import Image
    imgs = [Image.new("RGB", (120, 156), (40, 60 * (i % 3), 120)) for i in range(page_count)]
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(out, save_all=True, append_images=imgs[1:])
    if blank_pages:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(str(out))
        writer = PdfWriter()
        for index, page in enumerate(reader.pages, 1):
            if index in blank_pages:
                writer.add_blank_page(width=float(page.mediabox.width), height=float(page.mediabox.height))
            else:
                writer.add_page(page)
        with open(out, "wb") as fh:
            writer.write(fh)


def outline(steps=3, slides=None):
    """A compact outline whose workbook outline is 4 + steps + 5 pages (12 for 3 steps)."""
    if slides is None:
        rows = [
            {"slide": 1, "phase": "avatar", "label_slide": True, "tags": ["PHASE-LABEL"]},
            {"slide": 2, "phase": "avatar", "label_slide": False, "tags": ["CENTRAL-HOOK", "HOOK"]},
            {"slide": 3, "phase": "story", "label_slide": True, "tags": ["PHASE-LABEL"]},
            {"slide": 4, "phase": "teaching", "label_slide": True, "tags": ["PHASE-LABEL", "STEP-1"]},
            {"slide": 5, "phase": "teaching", "label_slide": False, "tags": ["STEP-2"]},
            {"slide": 6, "phase": "teaching", "label_slide": False, "tags": ["STEP-3"]},
            {"slide": 7, "phase": "pitch", "label_slide": True, "tags": ["PHASE-LABEL"]},
            {"slide": 8, "phase": "pitch", "label_slide": False, "tags": []},
        ]
        slides = []
        for row in rows[: max(1, 3 + steps + 2)]:
            number = row["slide"]
            slides.append({
                "slide": number, "phase": row["phase"], "label_slide": row["label_slide"],
                "title": "Habit step %d" % number, "body": "Body for slide %d." % number,
                "purpose": "Purpose for slide %d." % number,
                "suggested_image": "A clear picture for slide %d." % number, "tags": list(row["tags"]),
            })
    return {
        "title": TITLE, "slide_count": len(slides), "minutes": 45, "teaching_steps": steps,
        "hook_package": {"central_hook": "Small steps keep the promise you made to yourself.",
                         "section_hooks": ["One small cue", "One short lesson", "One shared win"]},
        "research": {"key_points": ["One small habit beats a big plan."],
                     "audience_pains": ["They stop after a week."], "proof": ["A reader kept it for a year."]},
        "arc": {"promise": PROMISE, "turning_point": "The first week they kept it small.", "phases": {}},
        "phases": [{"id": "avatar", "name": "Avatar Section", "order": 1, "start": 1, "end": 2, "count": 2}],
        "slides": slides,
    }


def offer():
    return {"offer": {"name": OFFER, "price": "$497", "promise": PROMISE,
                      "what_you_get": ["Five short lessons", "A one-page tracker", "Daily prompts"],
                      "proof": ["One reader kept it a year."], "guarantee": "Try it for two weeks.",
                      "honest_scarcity": "The group starts once this season.", "close": "Start with one small step today."},
            "research": {"key_points": ["Small cues win."], "audience_pains": ["Starting strong then stopping."],
                         "sources": []}}


def make_run(tmp_path, *, asked=("workbook", "infographic", "emails", "motion"), steps=3, extra_run=None):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=TITLE, asked=list(asked))
    (path / "plan" / "outline.json").write_text(json.dumps(outline(steps=steps)), encoding="utf-8")
    (path / "plan" / "offer.json").write_text(json.dumps(offer()), encoding="utf-8")
    (path / "plan" / "intake.json").write_text(json.dumps({
        "client_name": "Test Client", "audience": "busy people who start strong and stop",
        "offer_name": OFFER, "final_price": "$497",
        "brand": {"palette": {"primary": "#3D2B1F", "secondary": "#C0653C", "accent": "#C9A227",
                              "base": "#F5EDE3", "ink": "#3D2B1F"}},
    }), encoding="utf-8")
    if extra_run:
        data = json.loads((path / "RUN.json").read_text(encoding="utf-8"))
        data.update(extra_run)
        (path / "RUN.json").write_text(json.dumps(data), encoding="utf-8")
    return path


class FakeWriter:
    """Answers with fixed texts; a list gives one answer per call."""

    def __init__(self, answers):
        self.answers = list(answers) if isinstance(answers, list) else [answers]
        self.calls = []
        self._lock = threading.Lock()

    def write(self, shared, own, pictures=()):
        with self._lock:
            self.calls.append({"shared": shared, "own": own, "pictures": list(pictures)})
            value = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(value, BaseException):
            raise value
        return Answer(value if isinstance(value, str) else json.dumps(value))


class FakeRoom:
    capacity = 1000

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


def plan_module():
    """A tiny local plan module so the real runner can gate the extras lanes on plan/outline."""
    class _Plan:
        AFTER = ()

        @staticmethod
        def units(run_dir, asked):
            return [
                unit_api.Unit("plan/outline", "plan", "local", "plan/outline.json",
                              lambda given: given.save(json.dumps(outline()) + "\n")),
                unit_api.Unit("plan/offer", "plan", "local", "plan/offer.json",
                              lambda given: given.save(json.dumps(offer()) + "\n")),
            ]
    return _Plan


def plain(reason: str) -> bool:
    """A reason a person reads: plain words, no codes, no paths, ends on a next step."""
    return bool(reason.strip().endswith(".") and "/" not in reason and "\\" not in reason
                and not __import__("re").search(r"AF-[A-Z]", reason)
                and ("try" in reason.lower() or "again" in reason.lower() or "build" in reason.lower()
                     or "make" in reason.lower() or "draw" in reason.lower()))
