"""The extras lane (U20): workbook, infographic, emails (Skill 50), motion (Skill 72).

Every deliverable in this lane is a set of units, and every unit's done rule comes from
spec 02 R53: a file that merely exists is not done.

  workbook/page-NNN -> extras/workbook-page-NNN.png   one picture per workbook outline page
  workbook/pdf      -> extras/workbook.pdf            page count = outline; every page has its picture
  workbook/fillable -> extras/workbook-fillable.pdf   the same rule on the fillable copy
  infographic/main  -> extras/infographic.png         one picture, checked by infographic_check/main
  infographic_check/main -> checks/infographic-check.json  the picture check (a different model)
  email/email-NNN   -> extras/email-NNN.json          the count Skill 50's own sequences ask for;
                                                      each has a subject and a body
  motion/slide-NNN  -> extras/motion-slide-NNN.mp4    one clip per chosen slide; plays

`verify(run_dir, asked)` is the bundle step: it hands back the unit that must be made again
for every file that exists but breaks its rule (empty list means the lane is done).

R61: no model id, limit or price is typed here. Counts, prompt bands and clip limits are
read from Skill 50, the shared prompt gate and presentation_job/motion.py at run time.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed

AFTER = ("plan/outline",)

_SHARED_EMAIL = (
    "You write one follow-up email for a presentation. Use only the facts you are given. "
    "Never invent a price, a guarantee or a result. Write in plain English a fifth grader can follow. "
    'Answer with one JSON object only: {"subject": "one short subject line", "body": "the email body"}.'
)
_SHARED_PICTURE_CHECK = (
    "You check one finished picture for a presentation. Answer with one JSON object only: "
    '{"pass": true or false, "reason": "one short sentence in plain words"}. '
    "Check: are the words spelled right and easy to read, does it match the brand, is anything broken?"
)

_ZONE_NAME = {"x": 1080, "y": 240, "w": 760, "h": 90}
_ZONE_DATE = {"x": 1080, "y": 380, "w": 500, "h": 90}
_ZONE_COACH = {"x": 1080, "y": 520, "w": 500, "h": 90}
_ZONE_LINE = {"x": 220, "y": 560, "w": 1576, "h": 110}
_ZONE_NOTES = {"x": 220, "y": 1400, "w": 720, "h": 420}

# --- the lane ---------------------------------------------------------------------------------------

def units(run_dir, asked):
    """Every extras unit for the lanes this run asked for."""
    lanes = set(asked or ())
    built: List[Unit] = []
    if "workbook" in lanes:
        manifest = workbook_outline(run_dir)
        count = manifest["page_count"]
        names = ["workbook/page-%03d" % i for i in range(1, count + 1)]
        for i in range(1, count + 1):
            needs = ("plan/outline", "plan/offer") if i == 1 else (
                "plan/outline", "plan/offer", "workbook/page-001")
            built.append(Unit("workbook/page-%03d" % i, "workbook", "picture",
                              "extras/workbook-page-%03d.png" % i, _page_work(i), needs=needs))
        pdf_needs = ("plan/outline", "plan/offer") + tuple(names)
        built.append(Unit("workbook/pdf", "workbook", "local", "extras/workbook.pdf",
                          _pdf_work("regular"), needs=pdf_needs, heavy="workbook"))
        built.append(Unit("workbook/fillable", "workbook", "local", "extras/workbook-fillable.pdf",
                          _pdf_work("fillable"), needs=pdf_needs, heavy="workbook"))
    if "infographic" in lanes:
        built.append(Unit("infographic/main", "infographic", "picture", "extras/infographic.png",
                          _infographic_work, needs=("plan/outline", "plan/offer")))
        built.append(Unit("infographic_check/main", "infographic", "check",
                          "checks/infographic-check.json", _infographic_check,
                          needs=("plan/outline", "plan/offer", "infographic/main")))
    if "emails" in lanes:
        for item in email_plan(run_dir, asked):
            built.append(Unit("email/email-%03d" % item["number"], "emails", "bulk",
                              "extras/email-%03d.json" % item["number"], _email_work(item),
                              needs=("plan/outline", "plan/offer")))
    if "motion" in lanes:
        for number in motion_slides(run_dir):
            built.append(Unit("motion/slide-%03d" % number, "motion", "local",
                              "extras/motion-slide-%03d.mp4" % number, _motion_work(number),
                              needs=("plan/outline",), heavy="clip"))
    return built


def verify(run_dir, asked=None):
    """The bundle step: check each extras deliverable against its R53 done rule.

    Returns [{"lane", "unit", "reason"}] for every unit whose file exists but breaks its rule
    (or is missing); an empty list means the lane is done.
    """
    root = Path(run_dir)
    lanes = tuple(_asked(root) if asked is None else asked)
    out: List[Dict[str, str]] = []
    if "workbook" in lanes:
        out += _verify_workbook(root)
    if "infographic" in lanes:
        out += _verify_infographic(root)
    if "emails" in lanes:
        out += _verify_emails(root, lanes)
    if "motion" in lanes:
        out += _verify_motion(root)
    return out


# --- the run's facts --------------------------------------------------------------------------------

def _scripts_dir() -> Path:
    scripts = Path(__file__).resolve().parents[2]
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return scripts


def _read_json(path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%d.part" % (path.name, id(data)))
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _clean(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split()).strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(p for p in (_clean(x) for x in value) if p).strip()
    return ""


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [s for s in (_clean(v) for v in value) if s]
    return []


def _fail(reason: str, detail: str = "", **fields: Any):
    raise UnitFailed(Failed(reason, detail=detail, **fields))


def _run_json(run_dir) -> Dict[str, Any]:
    data = _read_json(Path(run_dir) / "RUN.json")
    return data if isinstance(data, dict) else {}


def _intake(run_dir) -> Dict[str, Any]:
    data = _read_json(Path(run_dir) / "plan" / "intake.json")
    return data if isinstance(data, dict) else {}


def _outline(run_dir) -> Dict[str, Any]:
    data = _read_json(Path(run_dir) / "plan" / "outline.json")
    if not isinstance(data, dict):
        _fail("The plan outline could not be read. I will try again.")
    return data


def _offer(run_dir) -> Dict[str, Any]:
    data = _read_json(Path(run_dir) / "plan" / "offer.json")
    if not isinstance(data, dict):
        return {}
    inner = data.get("offer")
    return inner if isinstance(inner, dict) else {}


def _asked(run_dir) -> Tuple[str, ...]:
    asked = _run_json(run_dir).get("asked") or ()
    return tuple(str(x) for x in asked)


def _brand(run_dir) -> Dict[str, str]:
    intake = _intake(run_dir)
    brand = intake.get("brand") if isinstance(intake.get("brand"), dict) else {}
    palette = brand.get("palette") if isinstance(brand.get("palette"), dict) else {}
    out: Dict[str, str] = {}
    for key in ("primary", "secondary", "accent", "base", "ink"):
        value = _clean(palette.get(key)).lower()
        out[key] = value if re.fullmatch(r"#[0-9a-f]{6}", value) else ""
    if not all(out.values()):
        import workbook_builder as wb
        defaults = {"primary": wb.DEFAULT_PRIMARY, "secondary": wb.DEFAULT_SECONDARY,
                    "accent": wb.DEFAULT_ACCENT, "base": wb.DEFAULT_BASE, "ink": wb.DEFAULT_INK}
        for key, value in defaults.items():
            out[key] = out[key] or value
    return out


def _step_names(outline: Mapping[str, Any]) -> List[str]:
    """Short names for the teaching steps, in order (STEP-n tags, else teaching slides)."""
    names: Dict[int, str] = {}
    for slide in outline.get("slides") or []:
        if not isinstance(slide, dict):
            continue
        for tag in slide.get("tags") or []:
            match = re.fullmatch(r"STEP-(\d+)", str(tag))
            if match:
                names.setdefault(int(match.group(1)), _clean(slide.get("title")) or "Step %d" % int(match.group(1)))
    if not names:
        raw = outline.get("teaching_steps")
        if isinstance(raw, list):
            names = {i: _clean(x) or "Step %d" % i for i, x in enumerate(raw, 1)}
        elif isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            names = {i: "Step %d" % i for i in range(1, raw + 1)}
    return [names[k] for k in sorted(names)]


def _slide_blob(slide: Mapping[str, Any]) -> str:
    parts = [str(slide.get("phase") or "")]
    parts += [str(t) for t in slide.get("tags") or []]
    if slide.get("label_slide"):
        parts.append("section-banner")
    return " ".join(parts)


def _slide_copy_lines(slide: Mapping[str, Any]) -> List[str]:
    return [s for s in (_clean(slide.get("title")), _clean(slide.get("body"))) if s]


# --- workbook: the outline (manifest) -----------------------------------------------------------------

def workbook_outline(run_dir) -> Dict[str, Any]:
    """The workbook outline: deterministic from plan/outline.json and plan/offer.json.

    Page count = 4 fixed opening pages + one page per teaching step + 5 fixed closing pages.
    """
    outline = _outline(run_dir)
    offer = _offer(run_dir)
    intake = _intake(run_dir)
    run = _run_json(run_dir)
    slides = [s for s in (outline.get("slides") or []) if isinstance(s, dict)]
    title = _clean(outline.get("title")) or _clean(run.get("title")) or "Your presentation"
    hook_package = outline.get("hook_package") if isinstance(outline.get("hook_package"), dict) else {}
    hook = _clean(hook_package.get("central_hook"))
    research = outline.get("research") if isinstance(outline.get("research"), dict) else {}
    pains = _strings(research.get("audience_pains"))
    points = _strings(research.get("key_points"))
    promise = _clean(offer.get("promise")) or hook or title
    offer_name = _clean(offer.get("name")) or _clean(intake.get("offer_name")) or title
    price = _clean(offer.get("price"))
    what = _strings(offer.get("what_you_get"))
    close = _clean(offer.get("close"))
    audience = _clean(intake.get("audience")) or (pains[0] if pains else "")
    steps = _step_names(outline)

    def titles(phase: str) -> List[str]:
        return [_clean(s.get("title")) or _clean(s.get("purpose")) or _clean(s.get("body"))
                for s in slides if str(s.get("phase") or "") == phase][:4]

    def bullets_for(items: List[str], fallback: List[str]) -> List[str]:
        out = [x for x in items if len(x) >= 3]
        if not out:
            out = [x for x in fallback if len(x) >= 3]
        return out or [title]

    pages: List[Dict[str, Any]] = []
    motif = ["top-right", "bottom-left", "above-footer"]

    def add(pid, role, mode, content, fields, slide_range="the companion deck"):
        pages.append({"id": pid, "page_role": role, "mode": mode,
                      "motif_position": motif[(len(pages)) % len(motif)],
                      "slide_range": slide_range, "content": content, "fields": fields})

    add("page-01-cover", "Cover", "t2i",
        {"headline": title, "subhead": promise,
         "bullets": bullets_for([promise, offer_name], [title]),
         "affirmation": "My offer: %s" % offer_name},
        [dict(_ZONE_NAME, name="ClientName", type="text", label="Client Name"),
         dict(_ZONE_DATE, name="SessionDate", type="text", label="Date"),
         dict(_ZONE_COACH, name="CoachName", type="text", label="Coach")], "slides 1-2")

    phases = outline.get("phases") if isinstance(outline.get("phases"), list) else []
    roadmap = []
    for phase in phases:
        if isinstance(phase, dict) and phase.get("name"):
            roadmap.append("%s (slides %s to %s)" % (
                _clean(phase.get("name")), phase.get("start", "?"), phase.get("end", "?")))
    roadmap += _strings(hook_package.get("section_hooks"))
    add("page-02-roadmap", "Your Roadmap", "i2i",
        {"headline": "Your Roadmap", "subhead": hook or promise,
         "bullets": bullets_for(roadmap[:4], [hook, promise]),
         "follow_along": " | ".join(_strings(hook_package.get("section_hooks"))[:4]) or promise},
        [dict(_ZONE_NOTES, name="RoadmapNote", type="textarea", flags="multiline",
              label="Your roadmap note")], "whole deck")

    avatar = titles("avatar") or pains
    add("page-03-avatar", "See Yourself", "i2i",
        {"headline": "See Yourself", "subhead": "The ache I feel most is:",
         "bullets": bullets_for(avatar, [promise, title]),
         "question": pains[0] if pains and pains[0].endswith("?") else "What is the one moment I got passed over?",
         "affirmation": "My offer removes the friction that stopped me."},
        [dict(_ZONE_NOTES, name="Ache", type="textarea", flags="multiline", label="The ache I feel most"),
         dict(_ZONE_LINE, name="PassedOver", type="text", label="A moment I got passed over")], "the avatar slides")

    story = titles("story")
    arc = outline.get("arc") if isinstance(outline.get("arc"), dict) else {}
    add("page-04-story", "Why This Story", "i2i",
        {"headline": "Why This Story", "subhead": _clean(arc.get("promise")) or hook or promise,
         "bullets": bullets_for(story, [_clean(arc.get("turning_point")), promise]),
         "question": "What changed for me when the pattern became clear?",
         "affirmation": "My offer is not the problem. The friction is."},
        [dict(_ZONE_NOTES, name="Reframe", type="textarea", flags="multiline",
              label="The reframe that landed"),
         dict(_ZONE_LINE, name="StoryLine", type="text", label="My story in one line")], "the story slides")

    for index, name in enumerate(steps, 1):
        teaching = [_clean(s.get("title")) or _clean(s.get("purpose"))
                    for s in slides if "STEP-%d" % index in [str(t) for t in s.get("tags") or []]]
        add("page-%02d-teach-%d" % (4 + index, index), "Teaching %d" % index, "i2i",
            {"headline": name, "subhead": (teaching[1] if len(teaching) > 1 else promise),
             "bullets": bullets_for(teaching[:3], [name, promise]),
             "affirmation": "My %s in action:" % name,
             "follow_along": "Do this one for step %d." % index},
            [dict(_ZONE_LINE, name="Action%d" % index, type="text", label="Action for step %d" % index),
             dict(_ZONE_NOTES, name="Commit%d" % index, type="textarea", flags="multiline",
                  label="Commitment step %d" % index)], "step %d" % index)

    n = len(pages) + 1
    quotes = _strings(hook_package.get("section_hooks")) + points + pains
    add("page-%02d-quotes" % n, "Powerful Quotes", "i2i",
        {"headline": "Powerful Quotes", "subhead": "Lines worth holding on to.",
         "bullets": bullets_for(quotes[:5], [hook, promise])},
        [dict(_ZONE_NOTES, name="MyQuote", type="textarea", flags="multiline",
              label="My favorite line")], "the hook lines")
    n += 1
    add("page-%02d-questions" % n, "Questions to Sit With", "i2i",
        {"headline": "Questions to Sit With", "subhead": "Take these into the week.",
         "bullets": bullets_for((pains or story or [hook])[:5], [promise, title]),
         "answer_line_count": 2},
        [dict(_ZONE_LINE, name="Q1", type="text", label="Answer 1"),
         dict(_ZONE_LINE, name="Q2", type="text", label="Answer 2")], "the reflective slides")
    n += 1
    names = steps or ["Step 1"]
    options = names[:4]
    for pad in [promise, title, hook] + _strings(hook_package.get("section_hooks")):
        if len(options) >= 4:
            break
        if pad and pad not in options:
            options.append(pad)
    while len(options) < 4:
        options.append(options[-1])
    quiz = [{"q": "Which step comes first?", "options": {k: options[i] for i, k in enumerate("ABCD")}}]
    add("page-%02d-quiz" % n, "Your Quiz", "i2i",
        {"headline": "Your Quiz", "subhead": "Check what stuck.", "quiz": quiz},
        [dict(_ZONE_LINE, name="Quiz1", type="radio", label="Which step comes first?",
              flags="", options=options)], "the teaching steps")
    n += 1
    add("page-%02d-action" % n, "My Action Plan", "i2i",
        {"headline": "My Action Plan", "subhead": close or promise,
         "bullets": bullets_for(what[:3], [close, promise]),
         "question": "What is my first step?", "affirmation": "My commitment is:"},
        [dict(_ZONE_LINE, name="Action1", type="text", label="Action 1"),
         dict(_ZONE_NOTES, name="Commitment", type="textarea", flags="multiline",
              label="My commitment")], "the closing slides")
    n += 1
    contact_bullets = [x for x in (close, price, audience) if x] or [promise, title]
    add("page-%02d-contact" % n, "Your Next Step", "i2i",
        {"headline": "Your Next Step", "subhead": offer_name,
         "bullets": bullets_for(contact_bullets[:3], [offer_name]), "question": "The next step is:"},
        [dict(_ZONE_LINE, name="Name", type="text", label="Name"),
         dict(_ZONE_LINE, name="Email", type="text", label="Email"),
         dict(_ZONE_NOTES, name="NextStep", type="textarea", flags="multiline",
              label="My next step")], "closing slides")

    client_name = _clean(intake.get("client_name")) or title
    return {"client_name": client_name, "brand": _brand(run_dir),
            "page_count": len(pages), "pages": pages}


# --- workbook: page pictures and the two PDFs ---------------------------------------------------------

def _take_turn(key, kind="workbook"):
    """One turn from the one shared KIE counter before a KIE start."""
    from presentation_job import governor
    return governor.acquire("kie", kind=kind, key=key)


def _release_turn(lease):
    from presentation_job import governor
    governor.release(lease)


def _acquire_or_fail(key):
    try:
        return _take_turn(key)
    except Exception as exc:
        _fail("The picture service is not ready right now. I will try again.", detail=type(exc).__name__)


def _run(given, argv):
    return given.run_program(argv)


def _png_ok(path) -> bool:
    p = Path(path)
    try:
        return p.is_file() and p.stat().st_size > 4 and p.read_bytes()[:4] == b"\x89PNG"
    except OSError:
        return False


def _sha256(path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _logo_url(run_dir) -> Optional[str]:
    intake = _intake(run_dir)
    brand = intake.get("brand") if isinstance(intake.get("brand"), dict) else {}
    raw = _clean(brand.get("logo_image_path"))
    if raw.startswith(("http://", "https://")):
        return raw
    manifest = _read_json(Path(run_dir) / "plan" / "assets_manifest.json")
    if isinstance(manifest, dict):
        for asset in manifest.get("assets") or []:
            if isinstance(asset, dict) and "logo" in str(asset.get("kind") or "").lower():
                url = _clean(asset.get("public_url"))
                if url.startswith(("http://", "https://")):
                    return url
    return None


def _wb_key() -> str:
    import workbook_builder as wb
    try:
        return wb._load_api_key()
    except Exception as exc:
        _fail("The picture service key is not set up for the workbook. I will try again.",
              detail=type(exc).__name__)


def _kie_failure(exc: BaseException, what: str, tag: Optional[str] = None):
    """Turn one KIE reply into a Failed with a plain reason (no codes, no paths)."""
    text = str(exc)
    detail = text[-500:]
    low = text.lower()
    if type(exc).__name__ == "AuthError" or "401" in text or "403" in text:
        return Failed("The picture service refused the key for the %s. I will try again." % what,
                      detail=detail, tag=tag, ask="key_refused")
    if "402" in text:
        return Failed("The picture service says there is no money left for pictures. I will try again.",
                      detail=detail, tag=tag, ask="credits_out")
    if "429" in text or "rate" in low:
        return Failed("The picture service is busy right now. I will try again in a moment.",
                      detail=detail, tag=tag, hold="kie")
    return Failed("The picture service did not take the %s. I will try again." % what, detail=detail)


def _workbook_ref(run_dir) -> Optional[str]:
    data = _read_json(Path(run_dir) / "extras" / "workbook-ref.json")
    url = _clean(data.get("result_url")) if isinstance(data, dict) else ""
    return url or None


def _page_work(index):
    def work(given):
        manifest = workbook_outline(given.run_dir)
        if index > manifest["page_count"]:
            _fail("The workbook outline is shorter than this page. I will try again.")
        key = _wb_key()
        task_ids = list(given.task_ids)
        if not task_ids:
            if given.open_tag:
                given.send("possible_double_pay", tag=given.open_tag)
            task_ids.append(_wb_start(given, manifest, index, key, given.new_tag(), "submitted"))
        return _wb_collect(given, manifest, index, key, task_ids)
    return work


def _wb_start(given, manifest, index, key, tag, event):
    import workbook_builder as wb
    page = manifest["pages"][index - 1]
    try:
        prompt = wb.build_page_prompt(
            page_role=page["page_role"], motif_position=page["motif_position"],
            brand=manifest["brand"], client_name=manifest["client_name"],
            is_i2i=(page["mode"] == "i2i"), page_index=index,
            page_count_total=manifest["page_count"], content=page["content"])
        wb._assert_content_in_prompt(page, prompt)
        wb._assert_prompt_band(prompt, page["id"])
    except Exception as exc:
        _fail("The workbook page words did not pass their check. I will try again.", detail=str(exc)[-400:])
    payload = dict(page, prompt=prompt)
    urls = []
    if page["mode"] == "i2i":
        ref = _workbook_ref(given.run_dir)
        if not ref:
            _fail("The first workbook page is not ready to match the others against. I will try again.")
        urls.append(ref)
    logo = _logo_url(given.run_dir)
    if logo and logo not in urls:
        urls.append(logo)
    if urls:
        payload["input_urls"] = urls
    lease = _acquire_or_fail(key)
    try:
        given.send("submitting", tag=tag)
        try:
            task_id = wb.submit_page(payload, key, turn_taken=True)
        except Exception as exc:
            raise UnitFailed(_kie_failure(exc, "workbook picture", tag))
    finally:
        _release_turn(lease)
    given.send(event, tag=tag, task_id=str(task_id))
    return str(task_id)


def _wb_poll(task_id, key):
    import workbook_builder as wb
    try:
        resp = wb._http_json("GET", "%s?taskId=%s" % (wb.POLL_URL, task_id), key)
    except Exception:
        return "pending", ""
    data = resp.get("data") or {}
    state = str(data.get("state", "")).lower()
    if state == "success":
        try:
            urls = (json.loads(data.get("resultJson") or "{}") or {}).get("resultUrls", [])
        except (TypeError, ValueError):
            urls = []
        return ("done", urls[0]) if urls else ("failed", "the picture address was empty")
    if state in ("fail", "failed", "error", "cancelled"):
        return "failed", str(data.get("failMsg") or state)
    return "pending", ""


def _wb_collect(given, manifest, index, key, task_ids):
    import workbook_builder as wb
    pause = float(getattr(wb, "POLL_INTERVAL_S", 10))
    while True:
        states = [(tid, _wb_poll(tid, key)) for tid in task_ids]
        for _tid, (state, payload) in states:
            if state != "done":
                continue
            part = given.new_part()
            try:
                wb.download(payload, part)
            except Exception as exc:
                part.unlink(missing_ok=True)
                _fail("The workbook picture could not be saved this time. I will try again.",
                      detail=str(exc)[-300:])
            if not _png_ok(part):
                part.unlink(missing_ok=True)
                _fail("The workbook picture came back in a shape I cannot use. I will try again.")
            if index == 1:
                _write_json(Path(given.run_dir) / "extras" / "workbook-ref.json",
                            {"page": 1, "result_url": payload, "sha256": _sha256(part)})
            return given.save(part)
        if states and all(state == "failed" for _, (state, _) in states):
            _fail("The workbook picture did not finish this time. I will try again.",
                  detail="; ".join(str(p) for _, (_, p) in states)[-400:])
        if given.overdue():
            task_ids.append(_wb_start(given, manifest, index, key, given.new_tag(), "resent"))
        time.sleep(pause)


_ASSEMBLE_PROGRAM = (
    "import importlib.util, json, sys\n"
    "from pathlib import Path\n"
    "wb_path, manifest_path, pages_path, out_path, mode, brand_path = sys.argv[1:7]\n"
    "spec = importlib.util.spec_from_file_location('workbook_builder', wb_path)\n"
    "wb = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(wb)\n"
    "manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))\n"
    "pages = json.loads(Path(pages_path).read_text(encoding='utf-8'))\n"
    "out = Path(out_path)\n"
    "if mode == 'regular':\n"
    "    wb.assemble_regular(manifest, pages, out)\n"
    "else:\n"
    "    brand = json.loads(Path(brand_path).read_text(encoding='utf-8'))\n"
    "    wb.assemble_workbook(manifest, pages, out, brand)\n"
)


def _pdf_page_has_picture(page) -> bool:
    try:
        if len(page.images) > 0:
            return True
    except Exception:
        pass
    try:
        resources = page.get("/Resources") or {}
        objects = resources.get("/XObject") or {}
        for ref in objects.values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image":
                return True
    except Exception:
        pass
    return False


def workbook_pdf_problems(pdf_path, expected_pages) -> List[str]:
    """R53 workbook rule: page count equals the outline; every page has its picture."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return ["the workbook file could not be read"]
    pages = list(reader.pages)
    issues: List[str] = []
    if len(pages) != int(expected_pages):
        issues.append("the workbook has %d pages but the outline asks for %d" % (len(pages), expected_pages))
    for number, page in enumerate(pages, 1):
        if not _pdf_page_has_picture(page):
            issues.append("page %d has no picture" % number)
    return issues


def _pdf_work(mode):
    def work(given):
        manifest = workbook_outline(given.run_dir)
        expected = manifest["page_count"]
        page_paths = []
        for i in range(1, expected + 1):
            path = Path(given.run_dir) / "extras" / ("workbook-page-%03d.png" % i)
            if not _png_ok(path):
                _fail("The picture for workbook page %d is missing. I will build the workbook again." % i)
            page_paths.append(str(path))
        work_dir = Path(given.run_dir) / "extras" / "workbook-work"
        manifest_path = work_dir / "manifest.json"
        pages_path = work_dir / "pages.json"
        brand_path = work_dir / "brand.json"
        _write_json(manifest_path, manifest)
        _write_json(pages_path, page_paths)
        _write_json(brand_path, manifest["brand"])
        part = given.new_part()
        argv = [sys.executable, "-I", "-c", _ASSEMBLE_PROGRAM,
                str(_scripts_dir() / "workbook_builder.py"), str(manifest_path),
                str(pages_path), str(part), mode, str(brand_path)]
        result = _run(given, argv)
        code = getattr(result, "returncode", result)
        if code != 0:
            part.unlink(missing_ok=True)
            output = ((getattr(result, "stdout", "") or "") + "\n" +
                      (getattr(result, "stderr", "") or "")).strip()
            _fail("The workbook could not be put together this time. I will build it again.",
                  detail="exit %s: %s" % (code, output[-500:]))
        issues = workbook_pdf_problems(part, expected)
        if issues:
            part.unlink(missing_ok=True)
            _fail("The workbook does not match the outline: %s. I will build it again." % "; ".join(issues))
        return given.save(part)
    return work


def _verify_workbook(run_dir: Path) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    manifest = workbook_outline(run_dir)
    expected = manifest["page_count"]
    for i in range(1, expected + 1):
        path = run_dir / "extras" / ("workbook-page-%03d.png" % i)
        if not _png_ok(path):
            out.append({"lane": "workbook", "unit": "workbook/page-%03d" % i,
                        "reason": "its page picture is missing or unreadable"})
    for unit_name, rel in (("workbook/pdf", "extras/workbook.pdf"),
                           ("workbook/fillable", "extras/workbook-fillable.pdf")):
        pdf = run_dir / rel
        if not pdf.is_file() or pdf.stat().st_size == 0:
            out.append({"lane": "workbook", "unit": unit_name, "reason": "the workbook file is missing"})
            continue
        issues = workbook_pdf_problems(pdf, expected)
        if issues:
            out.append({"lane": "workbook", "unit": unit_name, "reason": "; ".join(issues)})
    return out


# --- infographic ----------------------------------------------------------------------------------------

def _infographic_facts(run_dir) -> Dict[str, Any]:
    outline = _outline(run_dir)
    offer = _offer(run_dir)
    intake = _intake(run_dir)
    run = _run_json(run_dir)
    title = _clean(outline.get("title")) or _clean(run.get("title")) or "Your presentation"
    hook_package = outline.get("hook_package") if isinstance(outline.get("hook_package"), dict) else {}
    hook = _clean(hook_package.get("central_hook"))
    offer_name = _clean(offer.get("name")) or _clean(intake.get("offer_name")) or title
    promise = _clean(offer.get("promise")) or hook or title
    items = _strings(offer.get("what_you_get"))
    for name in _step_names(outline):
        if name and name not in items:
            items.append(name)
    if len(items) < 2:
        items += [promise, offer_name]
    items = list(dict.fromkeys(items))[:5]
    price = _clean(offer.get("price")) or offer_name
    research = outline.get("research") if isinstance(outline.get("research"), dict) else {}
    pains = _strings(research.get("audience_pains"))
    audience = _clean(intake.get("audience")) or (pains[0] if pains else "") or "your audience"
    return {"title": title, "client": _clean(intake.get("client_name")) or title,
            "offer_name": offer_name, "promise": promise, "items": items, "price": price,
            "audience": audience, "brand": _brand(run_dir)}


def _infographic_template() -> str:
    return (
        "[ARCHETYPE A4] [SECTION: ONE-PAGE INFOGRAPHIC] [LADDER: TYPE-DOMINANT PUNCH + EMBEDDED STRUCTURED LIST]\n"
        "ONE BIG IDEA: {promise}. One vertical page the audience keeps.\n\n"
        "=== 1. FORMAT ===\n"
        "Create a 9:16 portrait image at 2K resolution (1440x2560 pixels). This is a one-page infographic, "
        "NOT a presentation slide. Full-bleed vertical poster. The page reads top to bottom in one pass: "
        "promise headline, the checklist framework, the price chip, the footer.\n\n"
        "=== 2. BACKGROUND ===\n"
        "White base background. {accent} used only as accent elements (no more than 20% of the visual area): "
        "section rules, check badges, the price chip. {base} for the quiet content panels. No dark background, "
        "no navy, black or charcoal fill (DARK_OK=false on the infographic).\n\n"
        "=== 3. HEADLINE VERBATIM (SPELLING-LOCK) ===\n"
        'The headline reads exactly: "{promise}". This text is the primary typographic element. Place it in '
        "the upper third per the thirds grid.\n"
        'Render this exact string, letter-for-letter, correctly spelled, with no added, dropped, doubled, or '
        'substituted characters: "{promise}". Do not alter, misspell, duplicate, abbreviate, translate, or '
        "garble any character of it.\n"
        "The ONLY baked text is the verbatim copy below (headline, checklist items, price line, one footer "
        "line) plus the {client} wordmark and the logo chip. NEVER bake a scene or image description as the "
        'headline, and no bracketed token, no "owner to confirm", no "TBD" as rendered copy.\n'
        'The price chip reads exactly: "{price}". Render this exact string, letter-for-letter, correctly '
        "spelled, with no added, dropped, doubled, or substituted characters. Do not alter, misspell, "
        "duplicate, abbreviate, translate, or garble any character of it.\n\n"
        "=== 4. TYPOGRAPHY LAW (designed type, never basic) ===\n"
        "One typeface family: {font}. Hierarchy by WEIGHT, never by mixing typefaces. Headline and giant "
        "numbers in {font} Black; checklist items in ExtraBold; kicker and price labels in Bold, "
        "letter-spaced; footer line in Regular. Every text line declares its exact weight AND a large pt "
        "size relative to the 2560px height: hero headline 62-86pt, checklist items 24-28pt, price chip "
        "34-42pt, kicker label 13pt, footer 11-13pt. The typography is designed INTO the image as part of "
        "the composition (text baked into the pixels as rendered designed type), not a basic font dropped "
        "on top. Basic or default fonts (Calibri, Arial, Times, system default) are forbidden.\n\n"
        "=== 5. FONT PLACEMENT (type-dominant punch) ===\n"
        "Type-dominant: the headline dominates the upper third; the checklist occupies the middle band on a "
        "quiet {base} panel; the price chip sits in the lower third; the logo chip is bottom-right. The page "
        "is one designed vertical poster, never a slide cropped to portrait. No text within 5% of every edge.\n\n"
        "=== 6. THIRDS GRID ===\n"
        "Using the rule of thirds: the vertical thirds divide the poster into the promise zone (upper third), "
        "the checklist zone (middle third), and the close zone (lower third: price chip and footer). Text and "
        "badges align to the grid; no element crosses a third boundary mid-line. Focal point is the headline; "
        "generous negative space frames every zone.\n\n"
        "=== 7. OBJECT PLACEMENT ===\n"
        "Check and step badges: a gold check-mark or numbered badge to the LEFT of each checklist row, in "
        "{accent}, aligned to the grid. Price chip: a {secondary} bordered panel in the lower third. Logo: "
        "the LOCKED reference logo at {logo_placement}. Objects never overlap the headline or any checklist "
        "row text.\n\n"
        "=== 8. OVERLAYS ===\n"
        "No text overlays on this page beyond the verbatim copy and the {client} wordmark. No hook footer "
        'band, no translucent strip, no "checklist" label drawn over the artwork.\n\n'
        "=== 9. BRAND PALETTE ===\n"
        "Primary accent: {primary} for the header band and footer rule. Secondary: {secondary} for section "
        "rules, badge borders, the price chip panel. Accent: {accent} for one geometric motif, the check "
        "badges, and the emphasis words in the checklist. Base: {base} for the content panel behind the "
        "checklist. Ink: {ink} for all text ink. White base background throughout. No dark or navy "
        "backgrounds.\n\n"
        "=== 10. LOGO (ONE locked mark) ===\n"
        "The first reference image is the company logo (Mode B, image-to-image, LOGO_URL as the first entry "
        "of input_urls): place it {logo_placement}; do not redraw, recolor, restyle, reinterpret, or invent "
        "it; reproduce the supplied mark pixel-for-pixel. The only mark on the page is the supplied "
        "reference logo. NEVER describe the logo in words for a text-to-image generation.\n\n"
        "=== 11. PEOPLE (no people, this is a type-dominant poster) ===\n"
        "No people are in frame and none may appear: no faces, no anatomical forms, no fused hands, no "
        "malformed anatomy, no distorted facial features, no mismatched eyes. The page communicates through "
        "the designed type and the checklist structure, not through a person.\n\n"
        "=== 12. BULLETS / CHECKLIST BODY ===\n"
        "Each checklist item is a numbered or checked row in {font} ExtraBold, 24-28pt, with a gold "
        "check-mark or numbered badge to the left. Items are max 5 words each; no full sentences. "
        "SPELLING-LOCK EACH ITEM VERBATIM, in this exact form, immediately after the item:\n{locks}\n\n"
        "=== 13. MOOD (one felt beat) ===\n"
        "Clarifying and confident. This one-page infographic carries the deck's core promise as a single "
        "felt beat: READABLE IN 2 SECONDS without narration. The visual energy feels calm and premium to "
        "{audience}. The page is a takeaway the audience keeps: clear, designed, premium.\n\n"
        "=== 14. PROFESSIONALISM (the standalone-art gate) ===\n"
        "Production quality: this page must read as a finished, gallery-grade STANDALONE PIECE OF ART, "
        "complete on its own with no other slide for context. Intentional art direction (focal hierarchy, "
        "negative space, depth of field in the type hierarchy), premium editorial design (never stock, "
        "clipart, or cartoon), the large creative typography composed INTO the image as part of the "
        "composition (not pasted on top). Magazine-grade. No watermarks. No blur. No \"just a background "
        "with text\". This image is one you could frame and hang.\n\n"
        "=== 15. CLOSING CONSTRAINTS (the MANDATORY PAIRED NEGATIVE-PROMPT BLOCK) ===\n"
        "DO-NOT BLOCK (the 8 defect classes, named, one imperative sentence each; every critical negative "
        "has its positive twin stated earlier in this prompt):\n"
        "1. GARBLED/MISSPELLED TEXT: Do not misspell, garble, phonetically drift, or truncate any quoted "
        "string; render every quoted string letter-for-letter, exactly as written (positive twin: element "
        "3 + the per-item spelling-locks).\n"
        "2. LOGO MUTATION: Do not invent, redesign, or substitute any logo, monogram, icon, leaf, sprout, "
        "tree, mountain, badge, roundel, or tagline lockup; the only mark on the page is the supplied "
        "reference logo (positive twin: element 10, Mode B).\n"
        "3. PLACEHOLDER/BRACKET TOKENS: Do not render any bracketed token, \"owner to confirm\", \"insert\", "
        "\"TBD\", \"placeholder\", \"client win\", \"endorsement\", \"real result\", \"to supply\", or "
        "\"pending\" as copy; every string is the client's approved verbatim copy (positive twin: element 3).\n"
        "4. IMAGE NARRATION/PRESENTER/META: Do not render a narrator line, a stage direction, a \"describe "
        "the picture\" caption, or any meta text about the infographic itself; the page carries only the "
        "approved copy (positive twin: elements 3 and 8).\n"
        "5. ANATOMICAL ARTIFACTS: Do not render any person, face, fused hand, malformed anatomy, distorted "
        "facial feature, mismatched eye, or distorted teeth; no anatomy appears on this type-dominant poster "
        "(positive twin: element 11).\n"
        "6. BACKGROUND COMPETING WITH TEXT: Do not use a busy, cluttered, or high-detail background, and do "
        "not place pattern or texture under any text zone; keep generous negative space and a soft {base} "
        "scrim behind the checklist so every quoted line reads at full contrast (positive twin: elements 2 "
        "and 7).\n"
        "7. DEMOGRAPHIC/SKIN-TONE FIDELITY: Do not bake a demographic default, a guessed demographic, or "
        "any skin-tone drift directive into this page; this poster depicts no people, so no demographic "
        "assignment applies (positive twin: element 11).\n"
        "8. CARRIED-FORWARD UNIVERSAL BASELINE: Do not use a watermark, emoji, clipart, Calibri, Arial, "
        "Times New Roman, a system default font, a UI artifact, an em dash, or a pure-black fill anywhere; "
        "all text is in the {font} family at the TYPE SPEC sizes (positive twin: elements 4 and 9).\n"
        "Do not substitute, omit, reorder, or shorten any verbatim string. Do not letterbox, crop, or "
        "upscale-compress the page. Do not add a second page, a fold line, or a QR placeholder.\n"
    )


_INF_DEPTH = (
    "Poster reading order: the eye enters at the top promise headline, drops to the checklist panel, then travels to the price chip and the footer; every element sits on that single path so the page reads in two seconds.",
    "Panel surface: the checklist rests on one calm flat {base} panel with even inner padding, so every row sits clear of the panel edge and no text crowds the corner.",
    "Badge rhythm: every checklist row carries the same badge size, the same left alignment, and the same vertical gap, so the rows read as one steady rhythm from top to bottom.",
    "Headline balance: the promise headline spans the full content width in the upper third with comfortable air above it and one clean edge below, holding the whole page as its anchor.",
    "Colour restraint: the accent appears only on the badges and one motif, the secondary only on rules and the price chip border, and the text stays in the ink color for full contrast.",
    "Footer calm: the footer rule is a hairline in the secondary color with the footer line and wordmark spaced apart, never competing with the price chip above it.",
    "Contrast discipline: every checklist row reads dark ink on the quiet panel, the price chip reads clearly against its light fill, and the headline holds full contrast against the white ground.",
    "Print behaviour: the poster stays crisp when shrunk to thumbnail size, the headline still reads at a glance, and no fine rule disappears when printed in grayscale.",
    "Edge safety: nothing sits within five percent of any edge, and the logo chip keeps its own quiet corner with breathing room around it.",
    "Whitespace budget: roughly a third of the page stays open ground, spread between the thirds so each zone feels deliberate rather than crowded.",
    "Typography weight ladder: the black headline, the extrabold checklist rows, the bold chip label, and the regular footer form a clear four-step hierarchy with no extra face.",
    "Row legibility: each checklist row uses a short phrase with a hanging indent, a generous line height, and a single badge that never touches the text.",
    "Price chip focus: the chip sits alone in the lower third, framed by one clean border with its label above the figure and ample padding inside.",
    "Page identity: the footer carries one short line in small regular type, aligned to the safe margin, with the wordmark on the opposite side.",
    "Motif restraint: one small geometric motif in the accent color sits in a quiet corner, hairline weight, well away from the checklist and the chip.",
    "Alignment spine: the headline, the checklist badges, the chip border, and the footer rule share one left spine, giving the poster a calm vertical structure.",
    "Calm finish: nothing is tilted, warped, shadowed, or glowing; every shape sits square to the page with flat clean print edges throughout.",
    "Zone separation: the promise zone, the checklist band, and the close zone are separated by even vertical gaps so the thirds grid reads at a glance.",
    "Type sizes in print: the hero headline at 62-86pt and the checklist rows at 24-28pt stay plain and machine-readable, set larger rather than fancier whenever a word is long.",
    "Final composition check: the headline, the rows, the chip, and the footer never overlap, and the full page reads as one finished editorial poster from across a room.",
    "Header anchor: the top band carries the promise headline alone in the heaviest weight on the page, centred on the safe margin so the first glance lands there without effort.",
    "Checklist grid: the checklist rows form one column inside the middle third, each row starting with the same accent badge and ending before the right safe margin.",
    "Footer line: one short verbatim line sits at the bottom in the regular weight, spaced away from the rule so the close of the page stays calm and readable.",
    "Price clarity: the chip label sits directly above the price figure, both inside one clean secondary border, and the figure is the largest number on the page.",
    "Logo corner: the reference logo sits in the lower-right corner at its declared placement, clear of every text zone and never repeated elsewhere on the poster.",
    "Vertical rhythm: the gaps between the three zones follow one steady measure, with extra air above the headline and below the footer so the poster breathes.",
    "Colour roles: the primary color anchors the top band and footer rule, the secondary handles rules and the chip border, and the accent saves its strength for badges and one motif.",
    "Wordmark spacing: the client wordmark sits apart from the footer line, small and quiet, so it signs the page without pulling attention from the checklist.",
    "Reading speed: the headline and the checklist badges must be readable in two seconds at arm length, with every row short enough to scan in one sweep.",
    "Icon language: only the numbered or checked badges and the single geometric motif appear as graphics; no photographs, no illustrations, no stock shapes anywhere on the poster.",
    "Type texture: the headline stays tight and solid, the checklist rows stay open and airy, and the chip label uses letter spacing so the small label still reads clearly.",
    "Panel contrast: the checklist panel tone differs gently from the white ground and the ink stays dark on it, giving the rows a soft edge without heavy frames.",
    "Safe margins: every line of type, every rule, every badge, and the logo chip respect the same safe margin box on all four sides of the poster.",
    "Rule weights: the header band edge, the section rules, and the footer hairline step down in weight so the page hierarchy reads through line thickness alone.",
    "Number treatment: every digit, currency mark, and percent sign in the price figure and checklist copy is set exactly as written, with the same spacing around it.",
    "Casing discipline: every quoted string keeps the casing given in the verbatim copy; no heading is shouted to capitals or lowercased to fit the layout.",
    "Poster silhouette: the page reads as one tall poster with clear top, middle, and bottom tiers, never as a slide cropped to portrait or a stack of loose boxes.",
    "Motif placement: the small accent motif sits in a free corner with hairline weight and generous distance from the checklist rows and the price chip.",
    "Surface finish: the ground is flat, even, and matte throughout, with no gradient, grain, vignette, gloss, or glassy screen effect anywhere on the page.",
    "Legibility after print: every checklist row and the footer line stay sharp at small printed sizes, and the rule weights never thin out in grayscale printing.",
    "Word spacing: the footer and chip labels use relaxed tracking, and the checklist rows use normal tracking, so small text reads comfortably from a printed sheet.",
    "Composition balance: the weighty headline in the upper third is balanced by the chip and footer in the lower third, with the checklist anchoring the middle band.",
    "Background purity: the white ground stays clean and open around the three zones, leaving the accent and ink colors to carry every meaningful mark on the poster.",
    "Callout clarity: the checklist rows use one badge per row with a clear gap between badge and text, so each row reads as its own step without extra divider boxes.",
    "Ending beat: the page finishes on the price chip and one short footer line, giving the reader a clear place to stop and a reason to keep the poster.",
)


def infographic_prompt(run_dir) -> str:
    """Build the infographic prompt from the run's outline and offer and clear the shared gate."""
    import prompt_gate as pg
    facts = _infographic_facts(run_dir)
    brand = facts["brand"]
    locks = "\n".join(
        'Render this exact string, letter-for-letter, correctly spelled, with no added, dropped, doubled, '
        'or substituted characters: "%s". Do not alter, misspell, duplicate, abbreviate, translate, or '
        "garble any character of it." % item for item in facts["items"])
    text = _infographic_template().format(
        promise=facts["promise"], client=facts["client"], accent=brand["accent"], base=brand["base"],
        font="Montserrat geometric editorial sans",
        logo_placement="lower-right, about 9 percent of the page width, at least 5 percent from every edge",
        secondary=brand["secondary"], primary=brand["primary"], ink=brand["ink"], locks=locks,
        audience=facts["audience"], price=facts["price"])
    try:
        text = pg.deepen_to_band(text, blocks=_INF_DEPTH, ctx={"base": brand["base"]})
    except Exception as exc:
        _fail("The infographic words could not be made long enough for the picture service. I will try again.",
              detail=str(exc)[-300:])
    problems = pg.prompt_problems(text.strip())
    if problems:
        _fail("The infographic words did not pass their check. I will try again.",
              detail="; ".join(problems)[-400:])
    return text


def _inf_key() -> str:
    import build_infographic as bi
    try:
        return bi.load_api_key()
    except BaseException as exc:
        _fail("The picture service key is not set up for the infographic. I will try again.",
              detail=type(exc).__name__)


def _parse_json_object(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found")
    data = json.loads(raw[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("the answer was not a JSON object")
    return data


def _infographic_work(given):
    prompt = infographic_prompt(given.run_dir)
    key = _inf_key()
    task_ids = list(given.task_ids)
    if not task_ids:
        if given.open_tag:
            given.send("possible_double_pay", tag=given.open_tag)
        task_ids.append(_inf_start(given, prompt, key, given.new_tag(), "submitted"))
    return _inf_collect(given, key, task_ids, prompt)


def _inf_start(given, prompt, key, tag, event):
    import build_infographic as bi
    logo = _logo_url(given.run_dir)
    lease = _acquire_or_fail(key)
    try:
        given.send("submitting", tag=tag)
        try:
            task_id = bi.submit_task(prompt, key, logo_url=logo, turn_taken=True)
        except Exception as exc:
            raise UnitFailed(_kie_failure(exc, "infographic", tag))
    finally:
        _release_turn(lease)
    given.send(event, tag=tag, task_id=str(task_id))
    return str(task_id)


def _inf_poll(task_id, key):
    import build_infographic as bi
    try:
        resp = bi._http_json("GET", "%s?taskId=%s" % (bi.POLL_URL, task_id), key)
    except Exception:
        return "pending", ""
    data = resp.get("data") or {}
    state = str(data.get("state", "")).lower()
    if state == "success":
        try:
            urls = (json.loads(data.get("resultJson") or "{}") or {}).get("resultUrls", [])
        except (TypeError, ValueError):
            urls = []
        return ("done", urls[0]) if urls else ("failed", "the picture address was empty")
    if state in ("fail", "failed", "error", "cancelled"):
        return "failed", str(data.get("failMsg") or state)
    return "pending", ""


def _inf_collect(given, key, task_ids, prompt):
    import build_infographic as bi
    pause = float(getattr(bi, "POLL_FAST_S", 10))
    while True:
        states = [(tid, _inf_poll(tid, key)) for tid in task_ids]
        for _tid, (state, payload) in states:
            if state != "done":
                continue
            part = given.new_part()
            try:
                bi.download_image(payload, part, key)
                bi.verify_png(part)
            except Exception as exc:
                part.unlink(missing_ok=True)
                _fail("The infographic picture came back too small or broken. I will draw it again.",
                      detail=str(exc)[-300:])
            shape = bi.verify_infographic_shape(part)
            if shape.get("dims_read") and not shape.get("ratio_ok"):
                part.unlink(missing_ok=True)
                _fail("The infographic came back in the wrong shape. I will draw it again.",
                      detail=str(shape.get("warn") or "")[-300:])
            return given.save(part)
        if states and all(state == "failed" for _, (state, _) in states):
            _fail("The infographic did not finish this time. I will draw it again.",
                  detail="; ".join(str(p) for _, (_, p) in states)[-400:])
        if given.overdue():
            task_ids.append(_inf_start(given, prompt, key, given.new_tag(), "resent"))
        time.sleep(pause)


def _accepted_use(answer):
    """True when the answer kept the work as it is (Use this one). Mirrors copy.py."""
    if not isinstance(answer, Mapping):
        return False
    raw = answer.get("answer")
    choices = answer.get("choices")
    if isinstance(choices, (list, tuple)) and raw is not None:
        if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw < len(choices):
            raw = choices[raw]
        elif isinstance(raw, str):
            for choice in choices:
                if isinstance(choice, Mapping) and (
                        str(choice.get("key", "")).lower() == raw.strip().lower()
                        or str(choice.get("label", "")).strip().lower() == raw.strip().lower()):
                    raw = choice
                    break
    if isinstance(raw, Mapping):
        raw = raw.get("label") or raw.get("answer") or ""
    return isinstance(raw, str) and raw.strip().lower() in ("use this one", "use this version")


def _infographic_check(given):
    import build_infographic as bi
    png = given.inputs.get("infographic/main")
    if png is None or not _png_ok(png):
        _fail("The infographic picture is missing. I will make it again.", redo="infographic/main")
    shape = bi.verify_infographic_shape(png)
    if shape.get("dims_read") and not shape.get("ratio_ok"):
        _fail("The infographic picture is the wrong shape. I will make it again.", redo="infographic/main")
    if _accepted_use(given.answer):
        result = {"pass": True, "sha256": _sha256(png), "notes": "the person kept this picture as it is"}
        return given.save(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    if given.writer is None:
        _fail("The picture checker is not ready for the infographic. I will try again.")
    facts = _infographic_facts(given.run_dir)
    own = "\n".join([
        "Deliverable: the one-page infographic for this presentation.",
        "Title: %s" % facts["title"],
        "Main line: %s" % facts["promise"],
        "Offer: %s" % facts["offer_name"],
        "Checklist items: %s" % "; ".join(facts["items"]),
        "Price line: %s" % facts["price"],
        "Look at the attached picture and say if it passes the picture check.",
    ])
    answer = given.writer.write(_SHARED_PICTURE_CHECK, own, pictures=[png])
    text = getattr(answer, "text", "") or ""
    try:
        verdict = _parse_json_object(text)
    except (TypeError, ValueError):
        _fail("The picture check came back in a shape I could not read. I will try again.",
              detail=text[:200])
    if verdict.get("pass") is not True:
        _fail("The infographic did not pass its picture check. I will make it again.",
              detail=str(verdict.get("reason") or "")[:300], redo="infographic/main")
    result = {"pass": True, "sha256": _sha256(png), "notes": _clean(verdict.get("reason"))[:240]}
    return given.save(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _infographic_picture_problem(png: Path) -> Optional[str]:
    import build_infographic as bi
    if not _png_ok(png):
        return "its picture is missing or unreadable"
    try:
        bi.verify_png(png)
    except Exception:
        return "its picture is too small to be a real render"
    shape = bi.verify_infographic_shape(png)
    if shape.get("dims_read") and not shape.get("ratio_ok"):
        return "its picture is the wrong shape"
    return None


def _verify_infographic(run_dir: Path) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    png = run_dir / "extras" / "infographic.png"
    bad = _infographic_picture_problem(png)
    if bad:
        out.append({"lane": "infographic", "unit": "infographic/main", "reason": bad})
    check = _read_json(run_dir / "checks" / "infographic-check.json")
    ok = isinstance(check, dict) and check.get("pass") is True
    if ok and png.is_file():
        ok = check.get("sha256") == _sha256(png)
    if not ok:
        out.append({"lane": "infographic", "unit": "infographic_check/main",
                    "reason": "the picture check has not passed on this picture"})
    return out


# --- emails (Skill 50) ----------------------------------------------------------------------------------

def _find_skill_dir(name: str) -> Path:
    here = Path(__file__).resolve()
    for folder in (here.parent, *here.parents):
        candidate = folder / name
        if (candidate / "SKILL.md").is_file():
            return candidate
    _fail("The helper this deliverable needs is not set up on this computer. I will try again.")


def email_plan(run_dir, asked=None) -> List[Dict[str, Any]]:
    """The emails Skill 50's own sequences ask for, read from Skill 50's sequence files.

    The one election covers the high-ticket appointment follow-up and, when the run also
    elected a sales or checkout page, the landing-page promo sequence.
    """
    root = Path(run_dir)
    lanes = tuple(_asked(root) if asked is None else asked)
    skill = _find_skill_dir("50-email-engine")
    wanted = ["high-ticket-appointment"]
    if any(lane in lanes for lane in ("sales_page", "checkout_page")):
        wanted.append("landing-page-10-promo")
    plan: List[Dict[str, Any]] = []
    for sequence_id in wanted:
        path = skill / "email-library" / "sequences" / ("sequence-%s.json" % sequence_id)
        data = _read_json(path)
        if not isinstance(data, dict):
            _fail("The email helper is missing one of its sequence rules. I will try again.",
                  detail="%s unreadable" % sequence_id)
        rules = data.get("rules") if isinstance(data.get("rules"), dict) else {}
        count = rules.get("length")
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            _fail("The email helper's sequence rules do not say how many emails to write. I will try again.",
                  detail="%s has no length" % sequence_id)
        frameworks = rules.get("framework_map") if isinstance(rules.get("framework_map"), dict) else {}
        sid = _clean(data.get("id")) or sequence_id
        if sid.startswith("sequence-"):
            sid = sid[len("sequence-"):]
        for slot in range(1, count + 1):
            plan.append({
                "number": len(plan) + 1,
                "sequence_id": sid,
                "sequence_name": _clean(data.get("name")) or sequence_id,
                "slot": slot,
                "framework": _clean(frameworks.get(str(slot))),
                "word_band": _clean(data.get("length")),
                "count": count,
            })
    return plan


def _email_work(item):
    def work(given):
        if given.writer is None:
            _fail("The writing service is not ready for the emails. I will try again.")
        outline = _outline(given.run_dir)
        offer = _offer(given.run_dir)
        run = _run_json(given.run_dir)
        offer_name = _clean(offer.get("name")) or _clean(outline.get("title")) or _clean(run.get("title"))
        promise = _clean(offer.get("promise")) or _clean(outline.get("title"))
        lines = [
            "Write email %d of %d in the sequence \"%s\"." % (item["slot"], item["count"], item["sequence_name"]),
            "Presentation title: %s" % (_clean(outline.get("title")) or _clean(run.get("title")) or ""),
            "Offer: %s" % offer_name,
            "Promise: %s" % promise,
            "Email framework: %s" % (item["framework"] or "plain"),
        ]
        if item.get("word_band"):
            lines.append("Length: about %s." % item["word_band"])
        what = _strings(offer.get("what_you_get"))
        if what:
            lines.append("What the buyer gets: %s" % "; ".join(what[:5]))
        price = _clean(offer.get("price"))
        if price:
            lines.append("Price: %s" % price)
        lines.append("Give it one subject line and one plain body. Do not invent any fact that is not above.")
        if given.last_reason:
            lines.append("The last try did not work: %s Fix that in this answer." % given.last_reason)
        answer = given.writer.write(_SHARED_EMAIL, "\n".join(lines))
        text = getattr(answer, "text", "") or ""
        try:
            data = _parse_json_object(text)
        except (TypeError, ValueError):
            _fail("The email came back in a shape I could not read. I will try again.", detail=text[:160])
        subject = _clean(data.get("subject"))
        if not subject:
            subjects = data.get("subjects")
            subject = _clean(subjects[0]) if isinstance(subjects, list) and subjects else ""
        body = _clean(data.get("body"))
        if not subject:
            _fail("The email came back without a subject. I will try again.", detail=text[:160])
        if not body:
            _fail("The email came back without a body. I will try again.", detail=text[:160])
        saved = {"subject": subject, "body": data.get("body") if isinstance(data.get("body"), str) else body,
                 "sequence": item["sequence_id"], "slot": item["slot"], "number": item["number"],
                 "framework": item["framework"]}
        return given.save(json.dumps(saved, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return work


def _verify_emails(run_dir: Path, lanes: Sequence[str]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    plan = email_plan(run_dir, lanes)
    expected = set()
    for item in plan:
        rel = "extras/email-%03d.json" % item["number"]
        expected.add(rel)
        data = _read_json(run_dir / rel)
        if not isinstance(data, dict):
            out.append({"lane": "emails", "unit": "email/email-%03d" % item["number"],
                        "reason": "its email file is missing or unreadable"})
            continue
        if not _clean(data.get("subject")):
            out.append({"lane": "emails", "unit": "email/email-%03d" % item["number"],
                        "reason": "its subject is empty"})
        elif not _clean(data.get("body")):
            out.append({"lane": "emails", "unit": "email/email-%03d" % item["number"],
                        "reason": "its body is empty"})
    extras_dir = run_dir / "extras"
    if extras_dir.is_dir():
        for path in sorted(extras_dir.glob("email-*.json")):
            if ("extras/" + path.name) in expected:
                continue
            match = re.match(r"email-(\d+)\.json$", path.name)
            unit = "email/email-%03d" % int(match.group(1)) if match else "email/email-999"
            out.append({"lane": "emails", "unit": unit,
                        "reason": "there are more emails than the email plan asks for"})
    return out


# --- motion (Skill 72, wrapping presentation_job/motion.py) ---------------------------------------------

def _motion_intake(run_dir) -> Dict[str, Any]:
    intake = dict(_intake(run_dir))
    pre = dict(intake.get("pre_presentation_capture") or {}) if isinstance(
        intake.get("pre_presentation_capture"), dict) else {}
    if "motion" in _asked(run_dir):
        pre.setdefault("WANT_MOTION_GRAPHICS", "yes")
    intake["pre_presentation_capture"] = pre
    return intake


def motion_slides(run_dir) -> List[int]:
    """The chosen slides for moving graphics, in slide order.

    An explicit list in RUN.json or the outline wins; otherwise the Skill 72 slot rules
    (presentation_job/motion.py): slide 1 and a section divider, minus excluded slides,
    capped at the Skill 72 per-deck cap.
    """
    from presentation_job import motion as pm
    root = Path(run_dir)
    outline = _outline(root)
    slides = [s for s in (outline.get("slides") or []) if isinstance(s, dict)]
    numbers = [s["slide"] for s in slides if isinstance(s.get("slide"), int)]
    cap = int(pm.MOTION_MAX_PIECES_PER_DECK)
    explicit = _run_json(root).get("motion_slides") or outline.get("motion_slides")
    if isinstance(explicit, list):
        chosen = []
        for raw in explicit:
            value = raw if isinstance(raw, int) and not isinstance(raw, bool) else (
                int(raw) if isinstance(raw, str) and raw.strip().isdigit() else None)
            if value in numbers and value not in chosen:
                chosen.append(value)
        return chosen[:cap]
    if not numbers:
        return []
    election = pm.election_for_run(root, intake=_motion_intake(root))
    if not election.get("elected") and "motion" not in _asked(root):
        return []
    by_number = {s["slide"]: s for s in slides if isinstance(s.get("slide"), int)}
    candidates = [1] + [n for n in numbers if n != 1 and by_number[n].get("label_slide")]
    chosen: List[int] = []
    for number in candidates:
        slide = by_number.get(number)
        if slide is None:
            continue
        blob = _slide_blob(slide)
        if pm.slot_for_slide(number, blob) is None:
            continue
        if pm.slot_exclusion(number, blob, _slide_copy_lines(slide)) is not None:
            continue
        chosen.append(number)
        if len(chosen) >= cap:
            break
    return chosen


def _motion_package_files(run_dir, slide_no: int, slide: Mapping[str, Any]) -> Dict[str, Any]:
    """The Skill 72 V2 powerpoint_graphic job package for one chosen slide.

    shortcut: the template is Skill 72's shipped C05 illustrative bar chart; swap in a real
    authored scene when the motion authoring step lands.
    """
    from presentation_job import motion as pm
    run = _run_json(run_dir)
    run_id = re.sub(r"[^a-z0-9-]+", "-", (_clean(run.get("run")) or "run").lower()).strip("-") or "run"
    job_id = "%s-slide-%03d" % (run_id, slide_no)
    frames = int((pm.MOTION_CLIP_MIN_SECONDS + pm.MOTION_CLIP_MAX_SECONDS) / 2 * pm.MOTION_CLIP_FPS)
    poster = int(frames - pm.MOTION_CLIP_FPS)
    headline = (_clean(slide.get("title")) or "Slide %d" % slide_no)[:70]
    disclosure = "Illustrative example"
    canvas = {"width": int(pm.MOTION_CLIP_WIDTH), "height": int(pm.MOTION_CLIP_HEIGHT),
              "fps": int(pm.MOTION_CLIP_FPS)}
    labels = ["Group A", "Group B", "Group C"]
    values = [12, 18, 30]
    essential = [headline, *labels, *[str(v) for v in values], disclosure]
    manifest = {
        "schema_version": "2.0", "job_id": job_id, "company_id": run_id,
        "execution_context": "production", "parent": None, "mode": "powerpoint_graphic",
        "content_scope": "insert", "canvas": canvas, "duration_frames": frames,
        "authoring": {"selection": "inherit_config", "provider": None, "model": None, "harness": None},
        "rendering": {"default_engine": "remotion", "allow_legacy_fallback": False,
                      "runtime_lock": "runtime-lock.json"},
        "storyboard": "storyboard.json", "assets": "assets.json", "design": "design.json",
        "timeline": "timeline.json",
        "audio": {"mode": "none", "parent_audio_ref": None, "create_voiceover": False,
                  "create_music": False, "source_assets": []},
        "approval_policy": "owner_or_existing_authorized_reviewer",
        "variants": [], "scenes": [{"id": job_id, "spec": "scenes/bar-01.json"}],
        "delivery": {"video_profile": "h264_opaque", "poster_frame": poster,
                     "placement": "full_frame",
                     "playback": {"start": "on_click", "repeat": "once", "end": "hold_final"},
                     "required": ["mp4", "poster", "source_package", "placement_metadata"]},
    }
    storyboard = {
        "schema_version": "2.0", "id": "story-%s" % job_id,
        "beats": [{
            "id": "beat-%s" % job_id, "scene_id": job_id, "job": headline,
            "viewer_question": "How do the three groups compare?",
            "intended_understanding": "The third group is largest and the other lengths remain proportional.",
            "visual_verb": "compare", "subject_ids": ["bar-a", "bar-b", "bar-c"],
            "representation": "chart", "explanatory": True,
            "initial_state": "Labeled marks begin at zero on a shared scale.",
            "transformation": "The three bar widths increase together on one linear progress clock.",
            "proof_state": "Widths equal 12:18:30 on the same zero-based domain.",
            "final_state": "Marks, values and labels hold still for reading.",
            "asset_ids": [], "data_ids": ["bars-illustrative"], "essential_text": essential,
            "proof_frames": [15, 45, 75, frames - 1], "typography_only_exception": None,
        }],
    }
    scene = {
        "schema_version": "2.0", "id": job_id, "component_id": "C05", "component_version": "1.0.0",
        "engine": "remotion", "layout_variant": "landscape", "duration_frames": frames,
        "asset_ids": [], "data_path": "data/bars.json", "design_path": "design.json",
        "copy": {"headline": headline, "disclosure": disclosure},
        "motion": {"kind": "linear_bar_reveal", "start_frame": 15, "end_frame_exclusive": 75,
                   "hold_to_frame_exclusive": frames, "overshoot_data": False},
        "semantic_motion_assertions": [
            {"id": "half-reveal", "kind": "bar_widths", "subject_ids": ["bar-a", "bar-b", "bar-c"],
             "frame": 45, "expected_values": [240.0, 360.0, 600.0], "tolerance": 1, "unit": "source_px",
             "evidence": ["geometry", "decoded_frame", "full_fps_clip"]},
            {"id": "final-ratios", "kind": "bar_widths", "subject_ids": ["bar-a", "bar-b", "bar-c"],
             "frame": 75, "expected_values": [480.0, 720.0, 1200], "tolerance": 1, "unit": "source_px",
             "evidence": ["geometry", "decoded_frame"]},
        ],
    }
    timeline = {
        "schema_version": "2.0", "job_id": job_id, "fps": int(pm.MOTION_CLIP_FPS),
        "total_frames": frames,
        "scenes": [{"id": job_id, "start_frame": 0, "end_frame_exclusive": frames,
                    "source_start_frame": 0, "transition_in_frames": 0, "transition_out_frames": 0}],
        "events": [
            {"id": "reveal-start", "scene_id": job_id, "frame": 15, "type": "reveal_start"},
            {"id": "final-proof", "scene_id": job_id, "frame": 75, "type": "proof"},
            {"id": "final-hold", "scene_id": job_id, "frame": 75, "type": "hold_start"},
        ],
        "parent_slot": None, "audio_owner": "none",
    }
    design = {
        "schema_version": "2.0", "id": "fixture-editorial",
        "calibration_status": "engineering_fixture_not_owner_approved",
        "font_ref": "font-fixture-sans",
        "colors": {"background": "#F7F4EE", "ink": "#192A38", "accent": "#C04A26"},
        "layouts": {
            "landscape": {"headline_px": 112, "label_px": 64, "value_px": 72, "disclosure_px": 48,
                          "plot": {"x": 420, "y": 360, "width": 1200, "height": 440},
                          "bar_height": 90, "row_y": [360, 520, 680],
                          "headline_box": {"x": 120, "y": 90, "width": 1680, "height": 170}},
            "portrait": {"headline_px": 112, "label_px": 60, "value_px": 64, "disclosure_px": 48,
                         "plot": {"x": 200, "y": 520, "width": 740, "height": 760},
                         "bar_height": 100, "row_y": [520, 820, 1120],
                         "headline_box": {"x": 80, "y": 120, "width": 920, "height": 280}},
        },
        "essential_text_shrink": False, "artifact_policy": "fixture_not_visual_gold_standard",
    }
    assets = {"schema_version": "2.0", "assets": [], "font_requirements": [
        {"id": "font-fixture-sans", "source": "runtime_registry", "family_alias": "fixture-sans",
         "weights": [400, 700], "substitution": "forbidden"}]}
    bars = {"schema_version": "2.0", "id": "bars-illustrative", "kind": "illustrative",
            "source_note": "Illustrative example values; not client or business-performance evidence.",
            "units": "items", "domain": [0, 30],
            "rows": [{"id": "a", "label": labels[0], "value": values[0]},
                     {"id": "b", "label": labels[1], "value": values[1]},
                     {"id": "c", "label": labels[2], "value": values[2]}]}
    build_plan = {
        "schema_version": "1.0", "item": "MG-039", "kind": "standalone_build_plan", "job_id": job_id,
        "scenes": [{"id": job_id, "role": "ending", "shot_scale": "medium"}], "transitions": [],
        "poster": {"frame": poster,
                   "rule": "The poster frame lands inside the ending scene's designed hold and outside transitions."},
        "audio": None,
    }
    case = {
        "checkpoints": [{"frame": 0, "role": "initial"}, {"frame": 25, "role": "proof"},
                        {"frame": 40, "role": "final"}, {"frame": 119, "role": "hold"}],
        "component_id": "C05", "evidence_required": ["geometry", "decoded_frame", "full_fps_clip"],
        "id": "%s-final-state" % job_id, "job_id": job_id, "judgment": {"mode": "automated"},
        "kind": "motion_proof_case", "scene_id": job_id, "schema_version": "1.0",
        "subject_appearance": {"color": "#C04A26"},
        "subjects": [{"id": "bar-%s" % row["id"],
                      "region": {"height": 90, "width": 1200, "x": 420, "y": route},
                      "role": "data_mark"} for row, route in zip(bars["rows"], [360, 520, 680])],
        "tolerances": {"decoded_px": 2, "geometry_px": 1},
        "transformation": {"claims_depth": False, "interval": {"end_frame_exclusive": 40, "start_frame": 10},
                           "kind": "linear_reveal"},
    }
    subject_svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160" viewBox="0 0 160 160">'
                   '<rect x="8" y="8" width="144" height="144" rx="18" fill="#C04A26"/>'
                   '<circle cx="80" cy="80" r="36" fill="#F7F4EE"/></svg>\n')
    return {
        "manifest.json": manifest, "storyboard.json": storyboard, "scenes/bar-01.json": scene,
        "timeline.json": timeline, "design.json": design, "assets.json": assets,
        "data/bars.json": bars, "build-plan.json": build_plan,
        "proof-cases/%s.case.json" % job_id: case, "assets/subject.svg": subject_svg,
    }


def _write_motion_package(package_dir: Path, run_dir, slide_no: int, slide: Mapping[str, Any]) -> Path:
    package_dir = Path(package_dir)
    for rel, data in _motion_package_files(run_dir, slide_no, slide).items():
        path = package_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return package_dir


def probe_clip(path) -> Tuple[bool, str]:
    """R53 motion rule: does this clip play? A video stream, a real length, one clean decode."""
    ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        return False, "the video tool is not set up"
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path)],
        capture_output=True, text=True)
    if probe.returncode != 0:
        return False, "the clip could not be read: %s" % (probe.stderr or "").strip()[-200:]
    try:
        info = json.loads(probe.stdout or "{}")
    except ValueError:
        return False, "the clip check gave back no answer"
    if not (info.get("streams") or []):
        return False, "the clip has no picture stream"
    try:
        duration = float((info.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        return False, "the clip has no length"
    decode = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "null", "-"],
                            capture_output=True, text=True)
    if decode.returncode != 0 or (decode.stderr or "").strip():
        return False, "the clip does not decode cleanly: %s" % (decode.stderr or "").strip()[-200:]
    return True, "ok"


def _motion_work(slide_no):
    def work(given):
        from presentation_job import motion as pm
        outline = _outline(given.run_dir)
        slides = {s["slide"]: s for s in (outline.get("slides") or [])
                  if isinstance(s, dict) and isinstance(s.get("slide"), int)}
        slide = slides.get(slide_no)
        if slide is None:
            _fail("Slide %d is not in the outline. I will try again." % slide_no)
        if pm.slot_for_slide(slide_no, _slide_blob(slide)) is None:
            _fail("Slide %d cannot have a moving picture under the moving graphics rules. "
                  "I will try again." % slide_no)
        skill = _find_skill_dir("72-motion-video-plus")
        work_root = Path(given.run_dir) / "extras" / "motion-work" / ("slide-%03d" % slide_no)
        package = _write_motion_package(work_root / "package-src", given.run_dir, slide_no, slide)
        stage = work_root / "stage"
        out = work_root / "package"
        steps = (
            ("check", [sys.executable, "-I", str(skill / "scripts" / "motion_contracts.py"),
                       "validate", str(package)]),
            ("build", [sys.executable, "-I", str(skill / "scripts" / "build_standalone.py"),
                       "build", "--package", str(package), "--stage", str(stage)]),
            ("pack", [sys.executable, "-I", str(skill / "scripts" / "powerpoint_package.py"),
                      "package", "--job-dir", str(stage / "job"), "--out", str(out)]),
        )
        for what, argv in steps:
            result = _run(given, argv)
            code = getattr(result, "returncode", result)
            if code != 0:
                output = ((getattr(result, "stdout", "") or "") + "\n" +
                          (getattr(result, "stderr", "") or "")).strip()
                _fail("The moving picture for slide %d could not be made this time. I will try again." % slide_no,
                      detail="%s exit %s: %s" % (what, code, output[-500:]))
        clip = out / "package" / "component.mp4"
        if not clip.is_file() or clip.stat().st_size == 0:
            clip = stage / "job" / "renders" / "final.mp4"
        if not clip.is_file() or clip.stat().st_size == 0:
            _fail("The moving picture for slide %d was not produced. I will make it again." % slide_no)
        part = given.new_part()
        shutil.copyfile(clip, part)
        plays, detail = probe_clip(part)
        if not plays:
            part.unlink(missing_ok=True)
            _fail("The moving picture for slide %d does not play. I will make it again." % slide_no,
                  detail=detail)
        return given.save(part)
    return work


def _verify_motion(run_dir: Path) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    chosen = motion_slides(run_dir)
    for number in chosen:
        clip = run_dir / "extras" / ("motion-slide-%03d.mp4" % number)
        unit = "motion/slide-%03d" % number
        if not clip.is_file() or clip.stat().st_size == 0:
            out.append({"lane": "motion", "unit": unit, "reason": "its moving picture is missing"})
            continue
        plays, _detail = probe_clip(clip)
        if not plays:
            out.append({"lane": "motion", "unit": unit, "reason": "its moving picture does not play"})
    return out
