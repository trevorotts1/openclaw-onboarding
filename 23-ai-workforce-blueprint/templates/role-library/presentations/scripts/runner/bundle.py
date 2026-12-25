"""The bundle (U21): the deck's PowerPoint and PDF, and the done rule for everything the person chose (R53).

    powerpoint/deck -> delivery/deck.pptx   wraps build_deck.py: one full picture per slide, spoken words as notes
    pdf/deck        -> delivery/deck.pdf    wraps pdf_export.py

`verify(run_dir, lane)` hands back [{"lane", "unit", "reason"}] for every file that is there but breaks its
rule: a file that merely exists is not done. `unit` is the one to make again, and the first in the list comes
first. `fine_as_it_is` marks the one problem a file can have and still be good to use (the talk's length).
Where a lane already holds its rule (extras, video, pages), that rule is called and not written twice.
deliver.py asks for this check right before it sends a lane, and sends nothing that fails it.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import math
import pkgutil
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner.ladder import MAX_TRY_AGAIN  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.unit_api import Failed, Unit, UnitFailed  # noqa: E402

AFTER = ("plan/outline",)
POWERPOINT, PDF = "delivery/deck.pptx", "delivery/deck.pdf"
PAGE_LANES = {"sales_page": "sales", "checkout_page": "checkout", "vsl_page": "vsl"}
TOTAL_LENGTH_SHARE = 0.20   # R53: all the voice together, within 20 percent of the talk length asked for
SHORTEST_VOICE_S = 1.0      # R53: each voice file is longer than 1 second
SILENT_DB = -50.0           # a file whose loudest moment is below this has no voice in it
WRONG_LENGTH = "the voice recording is about %d minutes long and you asked for about %d"
_NOT_A_DECK = (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError)

_CHILD = ("import importlib, json, sys; sys.path.insert(0, sys.argv[1]); "
          "print(json.dumps(getattr(importlib.import_module('runner.' + sys.argv[2]), sys.argv[3])(*sys.argv[4:])))")


def units(run_dir, asked):
    """The PowerPoint and the PDF, when the deck is asked for."""
    if "deck" not in (asked or ()):
        return []
    needs = [step % n for n in slide_numbers(run_dir) for step in ("picture/slide-%03d", "picture_check/slide-%03d")]
    if {"speech", "video"} & set(asked):
        needs.append("stitch/speech")
    return [Unit("powerpoint/deck", "deck", "local", POWERPOINT, _powerpoint, needs=needs, heavy="powerpoint"),
            Unit("pdf/deck", "deck", "local", PDF, _pdf, needs=("powerpoint/deck",), heavy="powerpoint")]


def all_units(run_dir, asked) -> Tuple[List[Unit], List[str]]:
    """Every unit of every lane file, so the names always match what the runner really runs.

    Also the lane files that could not say (a helper they need is missing): one of those never holds the rest."""
    found, silent = list(units(run_dir, asked)), []
    for item in pkgutil.iter_modules([str(Path(__file__).resolve().parent / "lanes")]):
        try:
            found += importlib.import_module("runner.lanes." + item.name).units(run_dir, asked)
        except Exception as exc:  # noqa: BLE001 -- the runner keeps asking that lane; deliver.py says it is not made
            silent.append("%s: %r" % (item.name, exc))
    return found, silent


def in_a_child(given, module: str, name: str, *args: Any) -> Any:
    """Run one function of this folder in its own program, so the runner hears it, measures it and can stop it."""
    result = given.run_program([sys.executable, "-c", _CHILD, str(SCRIPTS), module, name, *map(str, args)])
    if result.returncode != 0:
        raise ChildFailed(result.returncode, (result.stderr or result.stdout or "").strip()[-700:])
    return json.loads(result.stdout.strip().splitlines()[-1])


class ChildFailed(RuntimeError):
    def __init__(self, code: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code


def sent_back(run_dir, me: str, unit: str) -> int:
    """How many times the unit `me` has had `unit` made again. The runner keeps no limit on this, so we do."""
    return sum(1 for line in read_lines(Path(run_dir) / "ledger.jsonl")
               if line["event"] == "failed" and line.get("unit") == me and line.get("redo") == unit)


def slide_numbers(run_dir) -> List[int]:
    from runner.lanes import prompts
    numbers = prompts._slide_numbers(_json(Path(run_dir) / "plan" / "outline.json"))
    if not numbers:
        raise RuntimeError("the plan outline is not ready yet")
    return numbers


# --- the two files ------------------------------------------------------------------------------------------------

def _powerpoint(given):
    part = given.new_part()
    try:
        in_a_child(given, "bundle", "assemble", given.run_dir, part)
    except ChildFailed as stop:
        part.unlink(missing_ok=True)
        _fail("This computer is missing a free helper I need to make PowerPoint files. Set it up, then try again."
              if stop.code == 2 else "I could not put the PowerPoint together. I will try again.", str(stop))
    return given.save(part)


def assemble(run_dir, out) -> str:
    """Runs in a child: every checked picture on its own slide, with the clean spoken words as its notes."""
    import build_deck
    from runner.lanes import speech
    root = Path(run_dir)
    numbers = slide_numbers(root)
    talk = _text(root / "speech" / "presenters-speech.md")
    build_deck.assemble_pptx([{"slide": n, "file": str(root / _picture(n))} for n in numbers], Path(out),
                             speech_chunks={n: speech._slide_voice_text(talk, n) for n in numbers})
    return str(out)


def _pdf(given):
    try:
        _pictures_in(Path(given.inputs["powerpoint/deck"]))
    except _NOT_A_DECK as exc:
        again = sent_back(given.run_dir, given.unit.name, "powerpoint/deck") < MAX_TRY_AGAIN
        raise UnitFailed(Failed("The PowerPoint does not open. I will make it again.", detail=repr(exc),
                                redo="powerpoint/deck" if again else None))
    # pdf_export.py works on the old engine's folder shape, so it gets a small one of its own.
    stage = Path(tempfile.mkdtemp(prefix=".pdf-", dir=str(given.run_dir / "delivery")))
    try:
        folder = stage / "working" / "deliverables"
        folder.mkdir(parents=True)
        shutil.copyfile(str(given.inputs["powerpoint/deck"]), str(folder / "deck-FINAL.pptx"))
        result = given.run_program([sys.executable, str(SCRIPTS / "pdf_export.py"), "--run-dir", str(stage)])
        if result.returncode == 3:
            _fail("To make your PDF I need a free program called LibreOffice on this computer. "
                  "Set it up, then try again.")
        made = folder / "deck-FINAL.pdf"
        if result.returncode != 0 or not made.is_file():
            _fail("I could not make the PDF of your slides. I will try again.",
                  "pdf_export exit %s: %s" % (result.returncode, (result.stderr or "")[-500:]))
        return given.save(made)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# --- the done rule (R53) ------------------------------------------------------------------------------------------

def verify(run_dir, lane: str) -> List[Dict[str, Any]]:
    """What is wrong with one lane's finished files; an empty list means the lane is done."""
    root = Path(run_dir)
    asked = tuple(_json(root / "RUN.json").get("asked") or ())
    problems: List[Dict[str, str]] = []
    if lane in ("speech", "video"):
        from runner.lanes import speech as _speech_lane

        # A written-speech-only run has no voice files to check; check them only when
        # a voice recording was ticked (or no ticks were recorded, as before).
        if _speech_lane._wants_voice(root, asked):
            problems += _voice(root)
    problems += _older_than_its_parts(root, lane, asked)
    if lane == "deck":
        problems += _deck(root)
    elif lane == "speech":
        problems += _talk(root)
    elif lane == "video":
        from runner.lanes import video
        problems += video.verify(root, (lane,))
    elif lane in PAGE_LANES:
        problems += _page(root, lane)
    else:
        from runner.lanes import extras
        problems += extras.verify(root, (lane, *(a for a in asked if a in PAGE_LANES)))  # pages add emails
    return problems


def _bad(lane: str, unit: str, reason: str) -> Dict[str, str]:
    return {"lane": lane, "unit": unit, "reason": reason}


def _older_than_its_parts(root: Path, lane: str, asked) -> List[Dict[str, str]]:
    """A file made here before one of its parts was made again. It still shows the old part."""
    everything, _silent = all_units(root, asked)
    makes = {unit.name: root / unit.makes for unit in everything}
    out = []
    for unit in everything:
        free = unit.kind == "local" or unit.name.startswith("install/")   # never pay twice over a clock
        if unit.lane == lane and free and makes[unit.name].is_file():
            made = makes[unit.name].stat().st_mtime_ns
            if any(makes[n].is_file() and makes[n].stat().st_mtime_ns > made for n in unit.needs if n in makes):
                out.append(_bad(lane, unit.name, "it was made before one of its parts was made again"))
    return out


def _deck(root: Path) -> List[Dict[str, str]]:
    numbers, out = slide_numbers(root), []
    try:
        shown = _pictures_in(root / POWERPOINT)
    except _NOT_A_DECK:
        out.append(_bad("deck", "powerpoint/deck", "the PowerPoint does not open"))
    else:
        if len(shown) != len(numbers):
            out.append(_bad("deck", "powerpoint/deck", "the PowerPoint has %d slides and your plan has %d"
                            % (len(shown), len(numbers))))
        else:
            out += [_bad("deck", "powerpoint/deck", "slide %d does not show its own picture" % n)
                    for n, pictures in zip(numbers, shown) if _sha(root / _picture(n)) not in pictures][:1]
    pages = _pdf_text(root / PDF)
    if pages is None:
        out.append(_bad("deck", "pdf/deck", "the PDF does not open"))
    elif len(pages) != len(numbers):
        out.append(_bad("deck", "pdf/deck", "the PDF has %d pages and your deck has %d slides"
                        % (len(pages), len(numbers))))
    return out


def _pictures_in(pptx: Path) -> List[set]:
    """The fingerprints of the pictures on each slide, in slide order. Raises when the file is not a PowerPoint."""
    link = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    with zipfile.ZipFile(pptx) as deck:
        if deck.testzip():
            raise zipfile.BadZipFile("a part of the file is damaged")

        def parts_of(part):
            folder, name = posixpath.split(part)
            rels = ElementTree.fromstring(deck.read("%s/_rels/%s.rels" % (folder, name)))
            return {rel.get("Id"): (rel.get("Type") or "", posixpath.normpath(
                posixpath.join("/", folder, rel.get("Target") or "")).lstrip("/"))
                for rel in rels if rel.get("TargetMode") != "External"}

        book = "ppt/presentation.xml"
        slides = [parts_of(book)[el.get(link)][1] for el in ElementTree.fromstring(deck.read(book)).iter()
                  if el.tag.endswith("}sldId")]
        return [{hashlib.sha256(deck.read(target)).hexdigest()
                 for kind, target in parts_of(slide).values() if kind.endswith("/image")} for slide in slides]


def _talk(root: Path) -> List[Dict[str, str]]:
    """The script, the teleprompter, the speech PDF and the guide: every slide, in order, with something in it."""
    import build_teleprompter
    numbers, out = slide_numbers(root), []
    parts = build_teleprompter.parse_speech(_text(root / "speech" / "presenters-speech.md"))["slides"]
    wrong = _parts_problem(parts, numbers)
    if wrong:
        return [_bad("speech", "stitch/speech", "the script " + wrong)]   # everything below is made from it
    page = re.search(r'<script id="speech-data" type="application/json">(.*?)</script>',
                     _text(root / "delivery" / "teleprompter.html"), re.S)
    try:
        wrong = _parts_problem(json.loads(page.group(1))["slides"], numbers) if page else "does not open"
    except (ValueError, KeyError, TypeError):
        wrong = "does not open"
    if wrong:
        out.append(_bad("speech", "teleprompter/speech", "the teleprompter " + wrong))
    for unit, file, what in (("pdf/speech", "delivery/speech.pdf", "the speech PDF"),
                             ("guide/speech", "delivery/presenter-guide.pdf", "the presenter guide")):
        pages = _pdf_text(root / file)
        if not pages:
            out.append(_bad("speech", unit, what + " has no pages"))
            continue
        named = {int(n) for n in re.findall(r"\bslide\s+(\d+)", "\n".join(pages), re.I)}
        missing = [n for n in numbers if n not in named]
        if missing:
            out.append(_bad("speech", unit, "%s leaves out slide %d" % (what, missing[0])))
    return out


def _parts_problem(parts, numbers: List[int]) -> str:
    if [part.get("no") for part in parts] != numbers:
        return "does not have one part for each slide, in order"
    for part in parts:
        if not any(b.get("type") == "body" and str(b.get("text") or "").strip() for b in part.get("blocks") or ()):
            return "has nothing to say on slide %d" % part["no"]
    return ""


def _voice(root: Path) -> List[Dict[str, Any]]:
    """One voice file per slide, longer than a second, not silent; and the whole talk about as long as asked."""
    from runner.lanes import speech
    from webinar_timing import TimingError, ffprobe_duration
    if not (shutil.which("ffprobe") and shutil.which("ffmpeg")):
        return [_bad("speech", "", "this computer is missing the free sound tool I need to listen to your voice "
                                   "recording. It is called FFmpeg")]
    plan = speech._plan(root)
    out, seconds = [], {}
    for slide in plan.slides:
        file, unit = root / "audio" / ("slide-%03d.mp3" % slide.number), "voice/slide-%03d" % slide.number
        try:
            seconds[slide.number] = ffprobe_duration(str(file))
        except (TimingError, subprocess.TimeoutExpired):
            out.append(_bad("speech", unit, "the voice for slide %d does not play" % slide.number))
            continue
        if not seconds[slide.number] > SHORTEST_VOICE_S:
            out.append(_bad("speech", unit, "the voice for slide %d is too short" % slide.number))
        elif _loudest_db(file) < SILENT_DB:
            out.append(_bad("speech", unit, "the voice for slide %d is silent" % slide.number))
    if out:
        return out
    asked, total = plan.minutes * 60.0, sum(seconds.values())
    if abs(total - asked) > TOTAL_LENGTH_SHARE * asked:
        # One file at a time is made again: the one furthest from its own share of the talk. One that came back no
        # better means the speaking pace itself is off, and more tries would only cost money. So stay with that one,
        # and the person is asked after its two tries. shortcut: the cure for the pace is in speech.py.
        words = float(sum(slide.budget for slide in plan.slides))
        off = {s.number: abs(seconds[s.number] * words / (asked * s.budget) - 1.0) for s in plan.slides}
        made_again = [int(line["redo"][-3:]) for line in read_lines(root / "ledger.jsonl")
                      if line.get("redo") and WRONG_LENGTH.split("%d")[0] in str(line.get("reason"))]
        pick = next((n for n in made_again if off.get(n, 0.0) > TOTAL_LENGTH_SHARE), None) or max(off, key=off.get)
        out.append(dict(_bad("speech", "voice/slide-%03d" % pick, WRONG_LENGTH % (round(total / 60.0),
                                                                                  round(plan.minutes))),
                        fine_as_it_is=True))
    return out


def _loudest_db(file: Path) -> float:
    """How loud the loudest moment is. Nothing measured counts as silent."""
    heard = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(file), "-af", "volumedetect",
                            "-f", "null", "-"], capture_output=True, text=True)
    found = re.search(r"max_volume:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dB", heard.stderr or "")
    return float(found.group(1)) if found else -math.inf


def _page(root: Path, lane: str) -> List[Dict[str, str]]:
    """The page has its words, a real button (the pages lane's own checks) and its video, and it is in as a draft."""
    from runner.lanes import pages
    role, out = PAGE_LANES[lane], []
    html = _text(root / "pages" / ("%s.html" % role))
    checker = pages.vb if role == "vsl" else pages.scb
    try:
        fields = pages._copy_fields(role, _json(root / "copy" / ("page-%s.json" % role)))
        if not html.strip() or checker._html_content_strings_present(html, fields):
            out.append(_bad(lane, "page/" + role, "some of the words are missing from the page"))
        elif pages.cfb.audit_cta_hrefs(html, page_role="checkout" if role == "checkout" else "sales"):
            out.append(_bad(lane, "page/" + role, "the button on the page does not lead anywhere real"))
    except UnitFailed:
        out.append(_bad(lane, "page_copy/" + role, "the words for the page are not all there"))
    video = _json(root / "delivery" / "video-upload.json").get("ghl_url")
    if role == "vsl" and video and video not in html and not out:   # this page is made long before the video is
        out.append(_bad(lane, "page/vsl", "your video is ready now, and it is not on the page yet"))
    put_in = _json(root / "pages" / ("%s-install.json" % role))
    if put_in.get("status") not in ("draft_installed", "zip_files") or put_in.get("every_page_not_live") is not True:
        out.append(_bad(lane, "install/" + role, "the page is not saved as a draft yet"))
    return out


# --- small parts --------------------------------------------------------------------------------------------------

def _fail(reason: str, detail: str = "") -> None:
    raise UnitFailed(Failed(reason, detail=detail))


def _picture(number: int) -> str:
    return "renders/slide-%03d.png" % number


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def _json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(_text(path))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pdf_text(path: Path) -> Optional[List[str]]:
    """The words on each page, or None when it is not a PDF."""
    from pypdf import PdfReader
    try:
        return [page.extract_text() or "" for page in PdfReader(str(path)).pages]
    except Exception:  # noqa: BLE001 -- pypdf raises many kinds for a broken file; each one means "does not open"
        return None
