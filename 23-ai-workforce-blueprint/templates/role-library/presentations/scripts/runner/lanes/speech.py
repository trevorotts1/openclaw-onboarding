"""The speech and voice lane (U16): per-slide script, stitch, Fish tags, voice, PDF, teleprompter, guide.

The lane follows RUN/CONTRACT.md. A run that asks for the speech lane or the video lane gets:

    script/slide-NNN  -> speech/slide-NNN.txt             one bulk writer call per slide, all at once (R34)
    stitch/speech     -> speech/presenters-speech.md      one strong writer pass smooths the joins (R34)
    tag/speech        -> speech/presenters-speech-tagged.md  wraps PRES/scripts/speech_fish_tag.py (Fish tags)
    voice/slide-NNN   -> audio/slide-NNN.mp3              Fish Audio /v1/tts at the Fish width: start 5, ramp (R55)
    teleprompter/speech -> delivery/teleprompter.html     wraps PRES/scripts/build_teleprompter.py
    pdf/speech        -> delivery/speech.pdf              wraps PRES/scripts/speech_pdf_chain.py
    guide/speech      -> delivery/presenter-guide.pdf     wraps PRES/scripts/presenter_guide.py

The plan screen's Voice line and the voice the lane uses come from `voice_line()` and `pick_voice()`:
"My own voice" when a voice for the person is already set up on the box (FISH_AUDIO_VOICE_ID), else
"A studio voice" with 3 samples to tap; pace from `speech_speed_preference` ("Normal" by default).

No model id, provider limit or price is typed here (R61): the Fish model is read from the department's
own `synthesize_full_speech.py` (`MAIN_MODEL_DEFAULT`), and the Fish width, ramp, brake and timeout are
read from the `fish:` block of `presentation_job/providers.yaml` at run time.
"""
from __future__ import annotations

import ast
import functools
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from runner.unit_api import Failed, Unit, UnitFailed
    from runner.writer_client import _open_keyed, load_providers
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed  # type: ignore
    from writer_client import _open_keyed, load_providers  # type: ignore

AFTER = ("plan/outline",)
SPEECH_LANES = ("speech", "video")

SCRIPTS = Path(__file__).resolve().parents[2]
PROVIDERS_PATH = SCRIPTS / "presentation_job" / "providers.yaml"
SYNTH_SCRIPT = SCRIPTS / "synthesize_full_speech.py"
SPEECH_TAG_SCRIPT = SCRIPTS / "speech_fish_tag.py"
TELEPROMPTER_SCRIPT = SCRIPTS / "build_teleprompter.py"
SPEECH_PDF_SCRIPT = SCRIPTS / "speech_pdf_chain.py"
PRESENTER_GUIDE_SCRIPT = SCRIPTS / "presenter_guide.py"

DEFAULT_WPM = 130                      # speech_build_harness.DEFAULT_WPM
DEFAULT_MINUTES = 45.0
PACE_LABELS = {"default": "Normal", "medium": "A little faster", "fast": "Fast"}
# The same paced presets synthesize_full_speech.py uses for prosody.speed (a speaking rate, never a
# provider limit).
PACE_SPEEDS = {"default": 1.25, "medium": 1.3, "fast": 1.33}
KEY_ENV = "FISH_AUDIO_API_KEY"
VOICE_ENV = "FISH_AUDIO_VOICE_ID"
BASE_ENV = "FISH_AUDIO_BASE_URL"
MODEL_ENV = "FISH_AUDIO_MODEL"
FISH = "fish"

STAGE_LABELS = {
    "WELCOME": "Welcome & Housekeeping",
    "PAIN": "Who This Is For",
    "STORY": "My Story",
    "HOOK": "The Hook",
    "TEACH": "Teach the Framework",
    "PROOF": "Proof & Case Studies",
    "OFFER": "The Offer & Value Stack",
    "SCARCITY": "Scarcity & Urgency",
    "CLOSE": "The Close",
}

SHARED_SCRIPT = (
    "You write the spoken words one presenter says on one slide of a presentation. "
    "Write in plain English a fifth grader can follow. Write the way a person talks out loud: "
    "short sentences, direct address ('you', 'we'), no markdown, no headings, no bullet points, "
    "no emoji. Do not put any [square bracket] voice tags or (parenthesis) director notes in your "
    "answer; a later pass adds those. Use only the facts and answers you are given. Never invent "
    "a price, a guarantee, a number or a result. Return only the spoken words for this one slide."
)

SHARED_STITCH = (
    "You smooth the hand-offs in a talk that was written one slide at a time. Write in plain "
    "English a fifth grader can follow. Change only a join that sounds abrupt, and keep every "
    "fact, number, name and promise exactly as written. Add or remove no slides. Do not add any "
    "[square bracket] voice tags or markdown. Answer with one JSON object only: no notes before "
    "it or after it."
)


# --------------------------------------------------------------------------------------------------
# what the run asks for and the slides it plans
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Slide:
    number: int
    title: str
    stage: str
    kind: str
    purpose: str
    body: str
    image: str
    budget: int


@dataclass(frozen=True)
class SpeechPlan:
    title: str
    minutes: float
    wpm: int
    tone: str
    central_hook: str
    slides: Tuple[Slide, ...]


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _intake(run_dir) -> Dict[str, Any]:
    return _read_json(Path(run_dir) / "plan" / "intake.json")


def _clean(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _number(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    if isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value)
        if match and float(match.group(0)) > 0:
            return float(match.group(0))
    return 0.0


def _outline_path(run_dir, outline_path=None) -> Path:
    return Path(outline_path) if outline_path is not None else Path(run_dir) / "plan" / "outline.json"


def _plan(run_dir, outline_path=None) -> SpeechPlan:
    """The talk's slides and word targets, from the plan's outline and the pinned intake."""
    outline_path = _outline_path(run_dir, outline_path)
    try:
        outline = json.loads(outline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("the plan outline could not be read for the talk") from exc
    if not isinstance(outline, Mapping):
        raise ValueError("the plan outline is not in the shape I know")
    raw_slides = outline.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise ValueError("the plan outline names no slides for the talk")
    intake = _intake(run_dir)
    title = _clean(outline.get("title")) or _clean(intake.get("title")) or "Your presentation"
    minutes = _number(outline.get("minutes")) or _number(
        intake.get("target_talk_minutes") or intake.get("duration_min") or intake.get("minutes")) \
        or DEFAULT_MINUTES
    wpm = int(_number(intake.get("spoken_rate_wpm") or intake.get("SPOKEN_RATE_WPM")) or DEFAULT_WPM)
    # The voice speaks at wpm x the chosen pace speed (pick_voice hands that speed to Fish), so
    # the word plan scales with the pace: more words at a faster pace, same asked minutes (R53).
    pace = str(intake.get("speech_speed_preference") or "default").strip().lower()
    pace_speed = PACE_SPEEDS.get(pace, PACE_SPEEDS["default"])
    tone = _clean(intake.get("tone") or intake.get("TONE")) or "warm and direct"
    hook_package = outline.get("hook_package") if isinstance(outline.get("hook_package"), Mapping) else {}
    central_hook = _clean(hook_package.get("central_hook"))

    numbered: List[Tuple[int, Mapping[str, Any]]] = []
    seen = set()
    for index, raw in enumerate(raw_slides, start=1):
        if not isinstance(raw, Mapping):
            continue
        number = raw.get("slide")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            number = index
        if number in seen:
            raise ValueError("two slides in the plan have the same number")
        seen.add(number)
        numbered.append((number, raw))
    numbered.sort(key=lambda pair: pair[0])
    if not numbered:
        raise ValueError("the plan outline names no slides for the talk")

    total = len(numbered)
    provisional = []
    for index, (number, raw) in enumerate(numbered):
        stage, kind = _stage_kind(raw, index, total)
        provisional.append((number, raw, stage, kind))
    weights = [_weight(kind) for _, _, _, kind in provisional]
    target_words = max(1, int(round(minutes * wpm * pace_speed)))
    weight_sum = sum(weights) or float(total)
    slides: List[Slide] = []
    for (number, raw, stage, kind), weight in zip(provisional, weights):
        budget = max(20, int(round(target_words * weight / weight_sum)))
        slides.append(Slide(
            number=number,
            title=_clean(raw.get("title")) or "Slide %d" % number,
            stage=stage,
            kind=kind,
            purpose=_clean(raw.get("purpose")) or _clean(raw.get("body")),
            body=_clean(raw.get("body")) or _clean(raw.get("purpose")),
            image=_clean(raw.get("suggested_image")) or _clean(raw.get("image")),
            budget=budget,
        ))
    return SpeechPlan(title=title, minutes=minutes, wpm=wpm, tone=tone,
                      central_hook=central_hook, slides=tuple(slides))


def _weight(kind: str) -> float:
    if kind == "hook":
        return 1.3
    if kind == "cta":
        return 1.2
    return 1.0


def _stage_kind(raw: Mapping[str, Any], index: int, total: int) -> Tuple[str, str]:
    """The stage and kind a slide speaks in, from the plan's own phase and tags."""
    tags = {str(tag).upper() for tag in (raw.get("tags") or [])}
    phase = str(raw.get("phase") or "").strip().lower()
    is_hook = bool(tags & {"HOOK", "CENTRAL-HOOK", "SECTION-HOOK"})
    if is_hook:
        stage = "HOOK"
    elif phase == "avatar":
        stage = "PAIN"
    elif phase == "story":
        stage = "STORY"
    elif phase == "teaching":
        stage = "TEACH"
    elif phase == "pitch":
        stage = "OFFER"
    elif phase == "opening":
        stage = "WELCOME"
    elif phase == "body":
        stage = "TEACH"
    elif phase == "close":
        stage = "CLOSE"
    elif index == 0:
        stage = "WELCOME"
    else:
        stage = "TEACH"
    if index == total - 1 and stage not in ("OFFER", "SCARCITY"):
        stage = "CLOSE"
    if is_hook:
        kind = "hook"
    elif index == total - 1:
        kind = "cta"
    else:
        kind = "normal"
    return stage, kind


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """The speech lane's units, or none when the run asks for neither speech nor video.

    The paid voice recording (and the Fish marks it reads) is there only when the person
    ticked "voice" or "video"; a run with no deliverables answer recorded keeps today's
    behaviour (the lane name alone carries the voice).
    """
    asked = tuple(asked or ())
    if not any(lane in SPEECH_LANES for lane in asked):
        return []
    plan = _plan(run_dir)
    wants_voice = _wants_voice(run_dir, asked)
    gate = _FishGate(_fish_config()) if wants_voice else None
    out: List[Unit] = []
    script_names: List[str] = []
    for slide in plan.slides:
        name = "script/slide-%03d" % slide.number
        script_names.append(name)
        out.append(Unit(name, "speech", "bulk", "speech/slide-%03d.txt" % slide.number,
                        _script_work(slide, plan), needs=("plan/outline",)))
    stitch_name = "stitch/speech"
    out.append(Unit(stitch_name, "speech", "strong", "speech/presenters-speech.md",
                    _stitch_work(plan), needs=tuple(script_names)))
    if wants_voice:
        out.append(Unit("tag/speech", "speech", "local", "speech/presenters-speech-tagged.md",
                        _tag_work(), needs=(stitch_name,)))
        for slide in plan.slides:
            out.append(Unit("voice/slide-%03d" % slide.number, "speech", "voice",
                            "audio/slide-%03d.mp3" % slide.number, _voice_work(slide.number, gate),
                            needs=("script/slide-%03d" % slide.number, "tag/speech"),
                            at_once=gate.limit))
    out.append(Unit("teleprompter/speech", "speech", "local", "delivery/teleprompter.html",
                    _teleprompter_work(), needs=(stitch_name,)))
    out.append(Unit("pdf/speech", "speech", "local", "delivery/speech.pdf",
                    _speech_pdf_work(plan), needs=(stitch_name,)))
    out.append(Unit("guide/speech", "speech", "local", "delivery/presenter-guide.pdf",
                    _guide_work(), needs=(stitch_name,)))
    return out


def _fail(reason: str, detail: str = "", **fields: Any):
    raise UnitFailed(Failed(reason, detail=detail, **fields))


# --------------------------------------------------------------------------------------------------
# script/slide-NNN: one bulk writer call per slide, all at once
# --------------------------------------------------------------------------------------------------

def _script_work(slide: Slide, plan: SpeechPlan):
    before = next((s.title for s in plan.slides if s.number == slide.number - 1), "")
    after = next((s.title for s in plan.slides if s.number == slide.number + 1), "")
    total = len(plan.slides)

    def work(given):
        if given.writer is None:
            _fail("The writing service is not ready for the talk. I will try again.")
        own = _script_prompt(slide, plan, total, before, after, given.last_reason)
        answer = given.writer.write(SHARED_SCRIPT, own)
        text = _clean_answer(getattr(answer, "text", "") or "")
        if not text:
            _fail("This part of the talk came back empty. I will write it again.",
                  detail="slide %d: empty answer" % slide.number)
        words = len(text.split())
        low = max(10, int(slide.budget * 0.8))
        high = int(slide.budget * 1.5) + 25
        if words < low:
            _fail("This part of the talk came back too short for the time you picked. "
                  "I will write it again.", detail="slide %d: %d words, budget %d" % (
                      slide.number, words, slide.budget))
        if words > high:
            _fail("This part of the talk came back too long for the time you picked. "
                  "I will write it again.", detail="slide %d: %d words, budget %d" % (
                      slide.number, words, slide.budget))
        return given.save(text + "\n")

    return work


def _script_prompt(slide: Slide, plan: SpeechPlan, total: int, before: str, after: str,
                   last_reason: str) -> str:
    lines = [
        "Write the spoken words for this slide of the talk.",
        "Talk: %s" % plan.title,
        "Talk length: %s minutes, about %d slides" % (_short_number(plan.minutes), total),
        "Tone: %s" % plan.tone,
        "Slide %d of %d: %s" % (slide.number, total, slide.title),
        "Kind of slide: %s" % slide.kind,
        "What this slide does in the talk: %s" % (slide.purpose or slide.body or slide.title),
    ]
    if slide.body and slide.body != slide.purpose:
        lines.append("Words on the slide: %s" % slide.body)
    if slide.image:
        lines.append("Picture behind you: %s" % slide.image)
    if plan.central_hook:
        lines.append("Main line the talk keeps coming back to: %s" % plan.central_hook)
    if before:
        lines.append("Slide before this one: %s" % before)
    if after:
        lines.append("Slide after this one: %s" % after)
    lines.append("Write about %d words (a little more or less is fine). "
                 "Start a new sentence where a person would pause." % slide.budget)
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this answer." % last_reason)
    return "\n".join(lines)


def _short_number(value: float):
    number = float(value)
    return int(number) if number.is_integer() else number


def _clean_answer(text: str) -> str:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


# --------------------------------------------------------------------------------------------------
# stitch/speech: one strong writer pass smooths the joins
# --------------------------------------------------------------------------------------------------

def _stitch_work(plan: SpeechPlan):
    def work(given):
        if given.writer is None:
            _fail("The writing service is not ready for the talk. I will try again.")
        texts: Dict[int, str] = {}
        for slide in plan.slides:
            name = "script/slide-%03d" % slide.number
            path = given.inputs.get(name)
            try:
                text = Path(path).read_text(encoding="utf-8").strip()
            except (OSError, TypeError) as exc:
                _fail("One part of the talk is missing its words. I will write it again.",
                      detail="%s: %s" % (name, type(exc).__name__))
            if not text:
                _fail("One part of the talk is missing its words. I will write it again.",
                      detail=name)
            texts[slide.number] = text
        _render_speech(plan, texts)  # the draft must be whole before the smoothing pass
        answer = given.writer.write(SHARED_STITCH, _stitch_prompt(plan, texts, given.last_reason))
        changes = _parse_changes(getattr(answer, "text", "") or "",
                                 {slide.number for slide in plan.slides})
        final = dict(texts)
        final.update(changes)
        return given.save(_render_speech(plan, final))

    return work


def _stitch_prompt(plan: SpeechPlan, texts: Mapping[int, str], last_reason: str) -> str:
    lines = [
        "This talk was written one slide at a time. Read it once and smooth the hand-offs between slides.",
        "Change only a join that sounds abrupt: you may rewrite the last sentence of one slide or the "
        "first sentence of the next so the words flow. Keep every fact, number, name and promise the "
        "same. Add or remove no slides, and do not add [square bracket] tags or markdown.",
        "Talk: %s (%d slides)" % (plan.title, len(plan.slides)),
        "",
    ]
    for slide in plan.slides:
        lines += ["Slide %d (%s) -- %s" % (slide.number, slide.stage, slide.title),
                  texts[slide.number], ""]
    lines.append('Answer with one JSON object only: {"changes": [{"slide": N, "text": "the slide\'s '
                 'full new words"}]}. Use {"changes": []} when every join already sounds natural. '
                 'Return a slide only when you changed it.')
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this answer." % last_reason)
    return "\n".join(lines)


def _parse_changes(raw: str, numbers) -> Dict[int, str]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        _fail("The smoothing answer came back in a shape I could not read. I will try again.",
              detail=(raw or "")[:160])
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as exc:
        _fail("The smoothing answer came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, (raw or "")[:120]))
    if not isinstance(data, dict) or not isinstance(data.get("changes"), list):
        _fail("The smoothing answer came back without its list of changes. I will try again.",
              detail=(raw or "")[:160])
    changes: Dict[int, str] = {}
    for item in data["changes"]:
        if not isinstance(item, Mapping):
            _fail("The smoothing answer came back in a shape I could not read. I will try again.",
                  detail="a change is not an object")
        number = item.get("slide")
        if not isinstance(number, int) or isinstance(number, bool) or number not in numbers:
            _fail("The smoothing answer named a slide this talk does not have. I will try again.",
                  detail="slide=%r" % (number,))
        if number in changes:
            _fail("The smoothing answer changed the same slide twice. I will try again.",
                  detail="slide=%r" % (number,))
        text_part = item.get("text")
        if not isinstance(text_part, str) or not text_part.strip():
            _fail("The smoothing answer came back with an empty slide. I will try again.",
                  detail="slide=%r" % (number,))
        changes[number] = text_part.strip()
    return changes


def _render_speech(plan: SpeechPlan, texts: Mapping[int, str]) -> str:
    """The canonical PRESENTERS-SPEECH.md markdown (the old scripts parse this shape)."""
    total = sum(len(texts[slide.number].split()) for slide in plan.slides)
    target = sum(slide.budget for slide in plan.slides) or 1
    ratio = total / target
    within = "true" if 0.90 <= ratio <= 1.10 else "false"
    lines = [
        "# PRESENTER'S SPEECH -- %s" % plan.title,
        "DURATION_MIN: %s | SPOKEN_RATE_WPM: %d" % (_short_number(plan.minutes), plan.wpm),
        "TARGET_WORDS: %d | ACTUAL_WORDS: %d | RATIO: %.1f%%" % (target, total, ratio * 100.0),
        "WITHIN_10PCT_BAND: %s" % within,
        "",
    ]
    for slide in plan.slides:
        text = texts[slide.number]
        words = len(text.split())
        seconds = int(round(words / (plan.wpm / 60.0))) if plan.wpm else 0
        lines += [
            "## Slide %d -- %s  (%s)" % (slide.number, slide.title, slide.stage),
            "> STAGE: %s  KIND: %s  BUDGET: %dw  ACTUAL: %dw  SECONDS: %ds" % (
                slide.stage, slide.kind, slide.budget, words, seconds),
            "",
            text,
            "",
            "---",
            "",
        ]
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------------
# tag/speech: Fish Audio expression tags, wrapped from PRES/scripts/speech_fish_tag.py
# --------------------------------------------------------------------------------------------------

def _speech_dir(run_dir) -> Path:
    path = Path(run_dir) / "speech"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stage_intake(run_dir, stage: Path) -> Path:
    """Copy the pinned intake beside a staged script; an empty one when the run has none."""
    target = stage / "intake.json"
    source = Path(run_dir) / "plan" / "intake.json"
    try:
        if source.is_file():
            shutil.copy2(source, target)
        else:
            target.write_text("{}", encoding="utf-8")
    except OSError as exc:
        raise ValueError("the pinned intake could not be read") from exc
    return target


def _output_tail(result: Any) -> str:
    return ((getattr(result, "stdout", "") or "") + "\n" +
            (getattr(result, "stderr", "") or "")).strip()[-700:]


def _missing_reportlab(result: Any) -> bool:
    """True when a PDF script stopped because the free PDF helper ReportLab is not on this computer."""
    tail = _output_tail(result)
    return "ModuleNotFoundError" in tail and "reportlab" in tail.lower()


def _tag_work():
    def work(given):
        source = given.inputs.get("stitch/speech")
        try:
            speech_text = Path(source).read_text(encoding="utf-8")
        except (OSError, TypeError) as exc:
            _fail("The talk is not ready for its voice marks yet. I will try again.",
                  detail="%s: %s" % (type(exc).__name__, exc))
        if not speech_text.strip():
            _fail("The talk is empty, so I cannot add its voice marks. I will write it again.")
        if not SPEECH_TAG_SCRIPT.is_file():
            _fail("I could not find the script that adds voice marks to the talk. I will try again.",
                  detail="missing %s" % SPEECH_TAG_SCRIPT.name)
        stage = Path(tempfile.mkdtemp(prefix=".tag-", dir=str(_speech_dir(given.run_dir))))
        try:
            deliver = stage / "working" / "deliverables"
            copy = stage / "working" / "copy"
            deliver.mkdir(parents=True, exist_ok=True)
            copy.mkdir(parents=True, exist_ok=True)
            (deliver / "PRESENTERS-SPEECH.md").write_text(speech_text, encoding="utf-8")
            intake_src = Path(given.run_dir) / "plan" / "intake.json"
            if intake_src.is_file():
                shutil.copy2(intake_src, copy / "intake.json")
            result = given.run_program([sys.executable, str(SPEECH_TAG_SCRIPT), "--run-dir", str(stage)])
            code = getattr(result, "returncode", result)
            if code != 0:
                _fail("I could not add the voice expression marks to the talk. I will try again.",
                      detail="speech_fish_tag exit %s: %s" % (code, _output_tail(result)))
            tagged_path = deliver / "PRESENTERS-SPEECH-FISH-TAGGED.md"
            try:
                tagged = tagged_path.read_text(encoding="utf-8")
            except OSError as exc:
                _fail("I could not add the voice expression marks to the talk. I will try again.",
                      detail="tagged file missing: %s" % type(exc).__name__)
            if not tagged.strip():
                _fail("The marked-up talk came back empty. I will try it again.")
            return given.save(tagged)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    return work


# --------------------------------------------------------------------------------------------------
# voice/slide-NNN: Fish Audio at the plan's width, start 5 and ramp (R55, R9)
# --------------------------------------------------------------------------------------------------

def _fish_config() -> Dict[str, Any]:
    """The Fish width, ramp, brake, timeout and address, read from providers.yaml at run time."""
    providers = load_providers(PROVIDERS_PATH)
    fish = providers.get(FISH) if isinstance(providers, Mapping) else None
    writer = providers.get("writer") if isinstance(providers, Mapping) else None
    if not isinstance(fish, Mapping):
        raise ValueError("providers.yaml has no fish block")
    try:
        config = {
            "start": int(fish["max_inflight"]),
            "ceiling": int(fish.get("ceiling_inflight", fish["max_inflight"])),
            "ramp_clean": int(fish["ramp_clean_answers"]),
            "brake_cut": float(fish["brake_cut"]),
            "brake_wait": float(fish["brake_wait_seconds"]),
            "grow_back": float(fish["grow_back"]),
            "grow_every": int(fish["grow_every_clean_answers"]),
            "timeout": float(fish["request_timeout_seconds"]),
            "base_url": str(fish["base_url"]).rstrip("/"),
            "price_per_million_bytes": float(fish["price_per_million_bytes"]),
        }
        config["unreachable_wait"] = float((writer or {}).get("unreachable_wait_seconds") or 60.0)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("the fish block in providers.yaml is missing a value: %s" % exc) from exc
    if config["start"] < 1 or config["ceiling"] < config["start"]:
        raise ValueError("the fish width in providers.yaml is not usable")
    return config


class _FishGate:
    """The voice lane's width for one run: start at 5, double after clean answers, brake on a 429."""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self._lock = threading.Lock()
        self._ceiling = max(int(config["start"]), int(config["ceiling"]))
        self._ramp_clean = int(config["ramp_clean"])
        self._brake_cut = float(config["brake_cut"])
        self._brake_wait = float(config["brake_wait"])
        self._grow_back = float(config["grow_back"])
        self._grow_every = int(config["grow_every"])
        self._width = int(config["start"])
        self._clean_streak = 0
        self._brake_clean = 0
        self._braking = False
        self._restore_to: Optional[int] = None

    def limit(self) -> int:
        """How many voice units may run together right now (Runner calls this through at_once)."""
        with self._lock:
            return self._width

    def clean(self) -> None:
        """One clean answer came back."""
        with self._lock:
            if self._braking:
                self._brake_clean += 1
                if self._brake_clean >= self._grow_every:
                    self._brake_clean = 0
                    grown = max(self._width + 1, int(self._width * self._grow_back))
                    target = self._restore_to if self._restore_to is not None else grown
                    self._width = self._clamp(min(grown, target))
                    if self._width >= target:
                        self._braking = False
                        self._restore_to = None
                        self._clean_streak = 0
                return
            self._clean_streak += 1
            if self._clean_streak >= self._ramp_clean:
                self._clean_streak = 0
                self._width = self._clamp(self._width * 2)

    def not_clean(self) -> None:
        with self._lock:
            self._clean_streak = 0

    def brake(self) -> float:
        """A 429: cut the width in half now; return how long to wait."""
        with self._lock:
            before = self._width
            after = max(1, int(before * self._brake_cut))
            if before > 1 and after >= before:
                after = before - 1
            self._width = self._clamp(after)
            self._restore_to = max(before, self._restore_to or before)
            self._braking = True
            self._clean_streak = 0
            self._brake_clean = 0
            return self._brake_wait

    def _clamp(self, value: int) -> int:
        return min(self._ceiling, max(1, int(value)))


# shortcut: the width is kept for one run only; a restarted run starts again at the safe starting
# value. Save it beside the shared counter if U34 asks for a remembered Fish width.

class _FishBusy(Exception):
    def __init__(self, detail: str, retry_after: Optional[float]) -> None:
        super().__init__(detail)
        self.detail, self.retry_after = detail, retry_after


class _FishRefused(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = int(status), detail


class _FishUnreachable(Exception):
    pass


def _retry_after(headers: Any) -> Optional[float]:
    try:
        raw = headers.get("Retry-After") if headers is not None and hasattr(headers, "get") else None
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _error_body(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read()[:300].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


def _fish_tts(config: Mapping[str, Any], api_key: str, model: str, pick: Mapping[str, Any],
              text: str) -> Tuple[bytes, str]:
    """One synchronous Fish Audio /v1/tts call. Returns (audio bytes, content type)."""
    body: Dict[str, Any] = {
        "text": text,
        "format": "mp3",
        "mp3_bitrate": 192,
        "chunk_length": 300,
        "normalize": True,
        "latency": "normal",
        "temperature": 0.9,
        "top_p": 0.8,
        "repetition_penalty": 1.2,
        "prosody": {"speed": pick["prosody_speed"], "volume": 0.0, "normalize_loudness": True},
    }
    if pick.get("reference_id"):
        body["reference_id"] = pick["reference_id"]
    base = (os.environ.get(BASE_ENV) or config["base_url"]).rstrip("/")
    request = urllib.request.Request(
        base + "/v1/tts", data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json",
                 "model": model})
    try:
        with _open_keyed(request, timeout=config["timeout"]) as response:
            audio = response.read()
            return audio, response.headers.get("Content-Type", "") or ""
    except urllib.error.HTTPError as exc:
        detail = "HTTP %d: %s" % (exc.code, _error_body(exc))
        if exc.code == 429:
            raise _FishBusy(detail, _retry_after(getattr(exc, "headers", None))) from exc
        raise _FishRefused(exc.code, detail) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _FishUnreachable(str(exc)[:240]) from exc


@functools.lru_cache(maxsize=8)
def _model_from_script(path_text: str) -> str:
    """Read MAIN_MODEL_DEFAULT from the department's synthesize_full_speech.py without running it."""
    try:
        tree = ast.parse(Path(path_text).read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as exc:
        raise ValueError("could not read the department voice model script") from exc
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "MAIN_MODEL_DEFAULT":
                    try:
                        value = ast.literal_eval(node.value)
                    except ValueError:
                        break
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    raise ValueError("the department voice model was not found in its speech script")


def _fish_model() -> str:
    """Which Fish model the department uses today, read at run time (R61)."""
    override = os.environ.get(MODEL_ENV, "").strip()
    if override:
        return override
    return _model_from_script(str(SYNTH_SCRIPT))


def _slide_voice_text(markdown: str, number: int) -> str:
    """The tagged words for one slide, pulled from the marked-up speech markdown."""
    header = re.compile(r"^##\s+Slide\s+(\d+)\s+--")
    lines, found, out = markdown.replace("\r\n", "\n").split("\n"), False, []
    for line in lines:
        match = header.match(line.strip())
        if match:
            if found:
                break
            found = int(match.group(1)) == number
            continue
        if not found:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith(">"):
            continue
        if stripped == "---":
            break
        out.append(stripped)
    return "\n".join(out).strip()


def _voice_work(number: int, gate: _FishGate):
    def work(given):
        try:
            tagged = Path(given.inputs.get("tag/speech")).read_text(encoding="utf-8")
        except (OSError, TypeError) as exc:
            _fail("The talk's voice marks are not ready yet. I will try again.",
                  detail="%s: %s" % (type(exc).__name__, exc))
        text = _slide_voice_text(tagged, number)
        if not text:
            _fail("This part of the talk has no words to voice yet. I will try again.",
                  detail="slide %d not found in the marked-up speech" % number)
        try:
            config = _fish_config()
            pick = pick_voice(given.run_dir)
            model = _fish_model()
        except ValueError as exc:
            _fail("The voice service is not set up right. I will try again.", detail=str(exc))
        key = os.environ.get(KEY_ENV, "").strip()
        if not key:
            _fail("Your voice service would not let me in. Check your voice key or add credits. "
                  "Then pick Try again.", detail="the voice key is not set", ask="key_refused")
        if given.open_tag:
            # Fish answers audio in the same call: there is no task id to look up, so a start left
            # open by a crash is counted once here and the slide is sent once more (R5, R6).
            given.send("possible_double_pay", tag=given.open_tag)
        tag = given.new_tag()
        given.send("submitting", tag=tag)
        try:
            audio, content_type = _fish_tts(config, key, model, pick, text)
        except _FishBusy as busy:
            wait = gate.brake()
            if busy.retry_after is not None:
                wait = busy.retry_after
            _fail("The voice service is busy right now. I am slowing down and will try again.",
                  detail=busy.detail, tag=tag, hold=FISH, wait_seconds=max(0.0, float(wait)))
        except _FishRefused as refused:
            gate.not_clean()
            if refused.status in (401, 403):
                _fail("Your voice service would not let me in. Check your voice key or add "
                      "credits. Then pick Try again.", detail=refused.detail, tag=tag,
                      ask="key_refused")
            if refused.status == 402:
                _fail("Your voice service would not let me in. Check your voice key or add "
                      "credits. Then pick Try again.", detail=refused.detail, tag=tag,
                      ask="credits_out")
            _fail("The voice service gave an answer it could not use. I will try it again.",
                  detail=refused.detail, tag=tag)
        except _FishUnreachable as exc:
            gate.not_clean()
            _fail("The voice service is not answering right now. I will try again shortly.",
                  detail=str(exc), tag=tag, hold=FISH, wait_seconds=config["unreachable_wait"])
        if not audio or not content_type.lower().startswith("audio/"):
            gate.not_clean()
            _fail("The voice service sent back something that is not audio. I will try it again.",
                  detail="content-type=%r bytes=%d" % (content_type[:60], len(audio or b"")),
                  tag=tag)
        # 05 §7 prices Fish Audio by UTF-8 bytes of text; the rate comes from providers.yaml.
        dollars = round(len(text.encode("utf-8")) * config["price_per_million_bytes"] / 1000000.0, 6)
        done = given.save(audio, dollars=dollars)
        gate.clean()
        return done

    return work


# --------------------------------------------------------------------------------------------------
# the Voice line's pick (R55)
# --------------------------------------------------------------------------------------------------

def _env(environ: Optional[Mapping[str, str]] = None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def own_voice_ready(environ: Optional[Mapping[str, str]] = None) -> bool:
    """A voice model for the person is already set up on the box."""
    return bool(str(_env(environ).get(VOICE_ENV, "")).strip())


def _tick_items(raw: Any) -> Optional[List[str]]:
    if isinstance(raw, (list, tuple)):
        return [str(item).strip().lower() for item in raw if str(item).strip()]
    if isinstance(raw, str) and raw.strip():
        return [item.strip().lower() for item in raw.split(",") if item.strip()]
    return None


def _voice_ticks(run_dir, intake: Optional[Mapping[str, Any]] = None) -> Optional[List[str]]:
    """The deliverable ticks recorded for this run, or None when nobody recorded any.

    RUN.json's own `deliverables` (written when the start made the run from the interview)
    wins, then the pinned intake's answer, then a pinned Signature record (the 8 Questions
    ask for no pieces, so its ticks are none). None means a run some other caller made
    with no ticks recorded at all.
    """
    run = _read_json(Path(run_dir) / "RUN.json")
    if "deliverables" in run:
        ticks = _tick_items(run.get("deliverables"))
        if ticks is not None:
            return ticks
        if isinstance(run.get("deliverables"), (list, tuple)):
            return []
    intake = intake if intake is not None else _intake(run_dir)
    if isinstance(intake, Mapping) and "deliverables" in intake:
        ticks = _tick_items(intake.get("deliverables"))
        if ticks is not None:
            return ticks
        if isinstance(intake.get("deliverables"), (list, tuple)):
            return []
    sp_path = Path(run_dir) / "plan" / "sp_intake.json"
    if sp_path.is_file():
        sp = _read_json(sp_path)
        answers = sp.get("answers") if isinstance(sp.get("answers"), Mapping) else {}
        for source in (answers, sp):
            if "deliverables" in source:
                ticks = _tick_items(source.get("deliverables"))
                if ticks is not None:
                    return ticks
        return []
    return None


def _wants_voice(run_dir, asked=(), intake: Optional[Mapping[str, Any]] = None) -> bool:
    """A paid voice recording only when the person ticked "voice" or "video" (video needs
    the voice). With ticks recorded, the speech lane name alone no longer buys it; with
    no ticks recorded at all, the lane name carries it as before."""
    ticks = _voice_ticks(run_dir, intake)
    if ticks is not None:
        return ("voice" in ticks or "video" in ticks
                or "video" in {str(lane).strip().lower() for lane in (asked or ())})
    return any(lane in ("speech", "video") for lane in (asked or ()))


def pick_voice(run_dir, environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """The voice the lane uses: own voice when one is set up on the box, else a studio voice."""
    env = _env(environ)
    intake = _intake(run_dir)
    own = own_voice_ready(env)
    chosen = str(intake.get("voice") or "").strip().lower()
    if chosen == "studio":
        mode = "studio"
    elif chosen == "own" and own:
        mode = "own"
    else:
        mode = "own" if own else "studio"
    pace = str(intake.get("speech_speed_preference") or "default").strip().lower()
    if pace not in PACE_LABELS:
        pace = "default"
    reference_id = ""
    if mode == "own":
        reference_id = str(env.get(VOICE_ENV, "")).strip()
    else:
        for key in ("studio_voice_id", "voice_id", "fish_voice_id", "reference_id"):
            value = intake.get(key)
            if isinstance(value, str) and value.strip():
                reference_id = value.strip()
                break
    return {
        "mode": mode,
        "label": "My own voice" if mode == "own" else "A studio voice",
        "reference_id": reference_id,
        "pace": pace,
        "pace_label": PACE_LABELS[pace],
        "prosody_speed": PACE_SPEEDS[pace],
        "samples": 0 if mode == "own" else 3,
    }


def voice_line(run_dir, asked=(), environ: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The plan screen's Voice line (R55), or None when neither voice recording nor video is picked."""
    intake = _intake(run_dir)
    if not _wants_voice(run_dir, asked, intake):
        return None
    pick = pick_voice(run_dir, environ)
    return {
        "label": "Voice",
        "value": pick["label"],
        "pace": pick["pace_label"],
        "samples": pick["samples"],
        "mode": pick["mode"],
        "text": "Voice: %s   pace: %s" % (pick["label"], pick["pace_label"]),
    }


# --------------------------------------------------------------------------------------------------
# teleprompter, speech PDF and presenter guide: wrapped existing scripts
# --------------------------------------------------------------------------------------------------

def _teleprompter_work():
    def work(given):
        speech = given.inputs.get("stitch/speech")
        if not speech or not Path(speech).is_file():
            _fail("The talk is not ready for its teleprompter yet. I will try again.")
        if not TELEPROMPTER_SCRIPT.is_file():
            _fail("I could not find the script that makes the teleprompter. I will try again.",
                  detail="missing %s" % TELEPROMPTER_SCRIPT.name)
        stage = Path(tempfile.mkdtemp(prefix=".teleprompter-", dir=str(_speech_dir(given.run_dir))))
        part = given.new_part()
        try:
            intake = _stage_intake(given.run_dir, stage)
            result = given.run_program([sys.executable, str(TELEPROMPTER_SCRIPT), "--speech", str(speech),
                                        "--intake", str(intake), "--out", str(part)])
            code = getattr(result, "returncode", result)
            if code != 0:
                _fail("I could not make the teleprompter for the talk. I will try again.",
                      detail="build_teleprompter exit %s: %s" % (code, _output_tail(result)))
            if not part.is_file() or part.stat().st_size == 0:
                _fail("The teleprompter came back empty. I will try it again.")
            return given.save(part)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            if part.exists():
                part.unlink()

    return work


def _speech_pdf_work(plan: SpeechPlan):
    def work(given):
        speech = given.inputs.get("stitch/speech")
        if not speech or not Path(speech).is_file():
            _fail("The talk is not ready for its speech PDF yet. I will try again.")
        if not SPEECH_PDF_SCRIPT.is_file():
            _fail("I could not find the script that makes the speech PDF. I will try again.",
                  detail="missing %s" % SPEECH_PDF_SCRIPT.name)
        stage = Path(tempfile.mkdtemp(prefix=".speechpdf-", dir=str(_speech_dir(given.run_dir))))
        part = given.new_part()
        try:
            intake = _stage_intake(given.run_dir, stage)
            arc = stage / "arc_allocation.json"
            labels = {slide.stage: STAGE_LABELS.get(slide.stage, "Main Content") for slide in plan.slides}
            arc.write_text(json.dumps({"stage_labels": labels}, indent=1, sort_keys=True),
                           encoding="utf-8")
            spec = stage / "speech_spec.json"
            result = given.run_program([sys.executable, str(SPEECH_PDF_SCRIPT), "--speech", str(speech),
                                        "--intake", str(intake), "--arc", str(arc),
                                        "--out", str(spec), "--pdf-out", str(part)])
            code = getattr(result, "returncode", result)
            if code != 0:
                if _missing_reportlab(result):
                    _fail("I could not make the speech PDF for the talk. This computer is missing the free "
                          "PDF helper called ReportLab. Set it up, then try again.",
                          detail="speech_pdf_chain exit %s: %s" % (code, _output_tail(result)))
                _fail("I could not make the speech PDF for the talk. I will try again.",
                      detail="speech_pdf_chain exit %s: %s" % (code, _output_tail(result)))
            if not part.is_file() or part.stat().st_size == 0:
                _fail("The speech PDF came back empty. I will try it again.")
            return given.save(part)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            if part.exists():
                part.unlink()

    return work


def _guide_work():
    def work(given):
        speech = given.inputs.get("stitch/speech")
        if not speech or not Path(speech).is_file():
            _fail("The talk is not ready for its presenter guide yet. I will try again.")
        if not PRESENTER_GUIDE_SCRIPT.is_file():
            _fail("I could not find the script that makes the presenter guide. I will try again.",
                  detail="missing %s" % PRESENTER_GUIDE_SCRIPT.name)
        stage = Path(tempfile.mkdtemp(prefix=".guide-", dir=str(_speech_dir(given.run_dir))))
        part = given.new_part()
        try:
            deliver = stage / "working" / "deliverables"
            copy = stage / "working" / "copy"
            deliver.mkdir(parents=True, exist_ok=True)
            copy.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(speech), str(deliver / "PRESENTERS-SPEECH.md"))
            intake_src = Path(given.run_dir) / "plan" / "intake.json"
            if intake_src.is_file():
                shutil.copy2(str(intake_src), str(copy / "intake.json"))
            else:
                (copy / "intake.json").write_text("{}", encoding="utf-8")
            result = given.run_program([sys.executable, str(PRESENTER_GUIDE_SCRIPT), "--run-dir", str(stage)])
            code = getattr(result, "returncode", result)
            if code != 0:
                if _missing_reportlab(result):
                    _fail("I could not make the presenter guide for the talk. This computer is missing the "
                          "free PDF helper called ReportLab. Set it up, then try again.",
                          detail="presenter_guide exit %s: %s" % (code, _output_tail(result)))
                _fail("I could not make the presenter guide for the talk. I will try again.",
                      detail="presenter_guide exit %s: %s" % (code, _output_tail(result)))
            made = deliver / "PRESENTER-GUIDE.pdf"
            if not made.is_file() or made.stat().st_size == 0:
                _fail("The presenter guide came back empty. I will try it again.")
            shutil.copy2(str(made), str(part))
            return given.save(part)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            if part.exists():
                part.unlink()

    return work
