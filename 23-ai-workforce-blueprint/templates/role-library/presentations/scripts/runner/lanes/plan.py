"""The plan lane (U11): research, arc, offer and the slide list.

Two units, both written by the strong writer with thinking on:
  plan/outline -> plan/outline.json   research, arc and the slide list.
  plan/offer   -> plan/offer.json     the offer the pitch and the pages build on.

A Signature talk's outline is built from S51/structure/sp_structure.json, so phase order, the
slide floor, the label slides, the teaching steps and the teaching no-pitch phase are right by
construction. The three provers (structure, no pitch, claim) then check the built outline; a
failure is a plain Failed so the ladder tries again. The slide count comes from the talk's
minutes and is never under the Signature floor.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed

S51_NAME = "51-signature-presentation"
SIGNATURE = "signature_presentation"
FRAME_VALUES = ("rulebook", "vault", "quest", "original")
PLAN_LANES = ("plan", "deck", "speech", "video", "sales_page", "checkout_page", "vsl_page",
              "workbook", "infographic", "emails", "motion", "bundle")

SHARED_OUTLINE = (
    "You plan one presentation for a speaker. Write in plain English a fifth grader can follow. "
    "Use only the facts and the speaker's answers you are given. Do not invent a price, a guarantee "
    "or a result. Answer with one JSON object only: no notes before it or after it."
)
SHARED_OFFER = (
    "You are the offer planner for one presentation. Write in plain English a fifth grader can "
    "follow. Use only the facts and the speaker's answers you are given. Never invent a price the "
    "speaker did not give. Answer with one JSON object only: no notes before it or after it."
)


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """The plan lane's two units. Nothing to plan when the run asks for no deliverable."""
    if not any(lane in PLAN_LANES for lane in (asked or ())):
        return []
    return [
        Unit("plan/outline", "plan", "strong", "plan/outline.json", write_outline),
        Unit("plan/offer", "plan", "strong", "plan/offer.json", write_offer),
    ]


def write_outline(given):
    """Strong writer: research, arc, slide list. Signature outlines come from the structure file."""
    facts = run_facts(given.run_dir)
    signature = _is_signature(facts)
    structure = None
    structure_path = None
    structure_hash = ""
    s51 = None
    if signature:
        s51 = _s51_dir()
        pinned = _pinned_path(given.run_dir, "sp_structure.json")
        structure_path = pinned if pinned is not None else s51 / "structure" / "sp_structure.json"
        structure_hash = _check_structure_hash(s51, structure_path)
        structure = _load_structure(structure_path)
        try:
            count = slide_count_from_minutes(facts["minutes"], structure, signature=True)
            layout = _phase_layout(structure, count)
        except ValueError as exc:
            _fail("The Signature rules do not fit the slide count for this talk. I will try again.",
                  detail=str(exc))
    else:
        count = slide_count_from_minutes(facts["minutes"], None, signature=False)
        layout = None

    planned = _ask_writer(given, SHARED_OUTLINE,
                          _outline_task(facts, structure, layout, count, signature, given.last_reason))
    try:
        if signature:
            outline = _build_signature(planned, facts, structure, count, structure_hash)
        else:
            outline = _build_plain(planned, facts, count)
    except ValueError as exc:
        _fail("The planning answer did not fit the presentation rules. I will try again.", detail=str(exc))

    if signature:
        _run_checks(given, outline, structure_path, s51, facts)
    return given.save(json.dumps(outline, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def write_offer(given):
    """Strong writer: the offer the pitch and the pages build on."""
    facts = run_facts(given.run_dir)
    planned = _ask_writer(given, SHARED_OFFER, _offer_task(facts, given.last_reason))
    raw = planned.get("offer")
    if not isinstance(raw, Mapping):
        raw = planned if (planned.get("name") or planned.get("promise")) else None
    if not isinstance(raw, Mapping):
        _fail("The offer plan came back without an offer. I will try again.")
    name = _clean(raw.get("name")) or _clean(facts.get("offer_name"))
    promise = _clean(raw.get("promise"))
    if not name:
        _fail("The offer plan came back without an offer name. I will try again.")
    if not promise:
        _fail("The offer plan came back without a promise. I will try again.")
    what = _string_list(raw.get("what_you_get") or raw.get("stack"))
    if not what:
        _fail("The offer plan came back without saying what the buyer gets. I will try again.")
    price = _clean(facts.get("price")) or _clean(raw.get("price"))
    research = planned.get("research")
    if not isinstance(research, (Mapping, list)):
        research = {}
    out = {
        "title": facts["title"],
        "deck_type": facts.get("deck_type") or "",
        "minutes": _number(facts["minutes"]),
        "offer": {
            "name": name,
            "price": price,
            "promise": promise,
            "what_you_get": what,
            "proof": _string_list(raw.get("proof")),
            "guarantee": _clean(raw.get("guarantee")),
            "honest_scarcity": _clean(raw.get("honest_scarcity") or raw.get("scarcity")),
            "close": _clean(raw.get("close")),
        },
        "research": research,
        "call_to_action": _text_for_prompt(facts.get("goal"), 300),
        "offer_tokens": offer_tokens(facts) or [name],
    }
    return given.save(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------------------------------
# the run's facts and the slide count
# --------------------------------------------------------------------------------------------------

def run_facts(run_dir) -> Dict[str, Any]:
    """What the run folder says: RUN.json, the pinned intake and the Signature answers."""
    root = Path(run_dir)
    run = _read_json_obj(root / "RUN.json")
    intake_path = _pinned_path(root, "intake.json")
    intake = _read_json_obj(intake_path) if intake_path is not None else {}
    sp_path = _pinned_path(root, "sp_intake.json")
    sp = _read_json_obj(sp_path) if sp_path is not None else {}
    answers = sp.get("answers") if isinstance(sp.get("answers"), Mapping) else {}

    def first(*keys):
        for src in (intake, run, answers, sp):
            if isinstance(src, Mapping):
                for key in keys:
                    value = src.get(key)
                    if value not in (None, "", []):
                        return value
        return None

    facts: Dict[str, Any] = {
        "run": run, "intake": intake, "sp_intake": sp, "answers": answers,
        "has_sp_intake": sp_path is not None,
        "title": _clean(first("title")) or "Your presentation",
        "topic": _text_for_prompt(first("topic", "topic_answer", "subject") or answers.get("q1"), 600),
        "audience": _text_for_prompt(first("audience", "who_for") or answers.get("q3"), 600),
        "goal": _text_for_prompt(first("goal", "cta_action", "objective"), 400),
        "offer_name": _text_for_prompt(first("offer_name", "offer_title", "offer_product"), 400),
        "price": _text_for_prompt(first("final_price", "price"), 120),
        "buyer_gets": _text_for_prompt(first("what_buyer_gets", "stack", "what_you_get"), 600),
        "teaching": _text_for_prompt(first("named_methodology", "teaching_topic", "q5"), 600),
        "frame": _clean(sp.get("signature_frame") or answers.get("signature_frame")
                        or intake.get("signature_frame") or run.get("signature_frame")).lower(),
        "deck_type": _clean(first("deck_type")),
        "presentation_type": _clean(first("presentation_type")).lower(),
        "raw_minutes": first("target_talk_minutes", "duration_min", "minutes", "talk_minutes"),
    }
    facts["minutes"] = 90.0 if _is_signature(facts) else 45.0
    facts["minutes"] = _minutes(facts["raw_minutes"], facts["minutes"])
    if not facts["offer_name"]:
        tokens = offer_tokens(facts)
        if tokens:
            facts["offer_name"] = tokens[0][:400]
    return facts


def _is_signature(facts: Mapping[str, Any]) -> bool:
    if facts.get("has_sp_intake"):
        return True
    for src in (facts.get("run") or {}, facts.get("intake") or {}):
        if isinstance(src, Mapping):
            if str(src.get("deck_type") or "") == SIGNATURE:
                return True
            if str(src.get("presentation_type") or "").strip().lower() in ("signature", SIGNATURE):
                return True
            if str(src.get("signature_frame") or "").strip().lower() in FRAME_VALUES:
                return True
    answers = facts.get("answers") or {}
    if all(_clean(answers.get("q%d" % i)) for i in range(1, 9)):
        return True
    return False


def offer_tokens(facts: Mapping[str, Any]) -> List[str]:
    """The exact offer name(s) the intake gave, for the no-pitch check."""
    out: List[str] = []
    seen = set()

    def add(value):
        if isinstance(value, str):
            text = " ".join(value.split())
            if text and text not in seen:
                seen.add(text)
                out.append(text)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)

    sp = facts.get("sp_intake") if isinstance(facts.get("sp_intake"), Mapping) else {}
    for key in ("offer_token_ledger", "q7_offer_products"):
        add(sp.get(key))
    add((facts.get("answers") or {}).get("q7"))
    intake = facts.get("intake") if isinstance(facts.get("intake"), Mapping) else {}
    for key in ("offer_token_ledger", "q7_offer_products", "offer_products", "offer_name", "offer"):
        add(intake.get(key))
    add(facts.get("offer_name"))
    return out


def _signature_floor(structure: Mapping[str, Any]) -> int:
    floor = (structure.get("slide_floor") or {}).get("default_minimum")
    if not isinstance(floor, int) or isinstance(floor, bool) or floor <= 0:
        raise ValueError("the structure carries no slide floor")
    floors = [floor]
    for phase in structure.get("phases") or []:
        if isinstance(phase, Mapping):
            floors.append(int(phase.get("min_slides") or 0))
    return max(floors)


def slide_count_from_minutes(minutes, structure=None, signature: bool = True) -> int:
    """Slide count from the talk's minutes (04 Part 3, question 6); never under the Signature floor."""
    talk = _minutes(minutes, 45.0)
    target = int(round(talk * 1.3))
    if talk <= 10:
        count = min(15, max(10, target))
    elif talk <= 20:
        count = min(28, max(20, target))
    elif talk <= 45:
        count = max(45, min(60, target))
    elif talk <= 60:
        count = max(60, min(80, target))
    else:
        count = max(100, target)
    if signature:
        if not isinstance(structure, Mapping):
            raise ValueError("the Signature structure is needed for the slide floor")
        count = max(count, _signature_floor(structure))
    return count


def _phase_layout(structure: Mapping[str, Any], total: int) -> List[Tuple[str, Mapping[str, Any], int, int, int]]:
    """(phase id, spec, start, count, end) in the structure's own order; extra slides go to the last phase."""
    specs = {str(p.get("id")): p for p in structure.get("phases") or []
             if isinstance(p, Mapping) and p.get("id")}
    ordering = structure.get("phase_ordering") or {}
    order = [str(x) for x in ordering.get("must_be_in_order") or [] if str(x) in specs]
    if not order:
        order = [str(p.get("id")) for p in sorted(
            (p for p in structure.get("phases") or [] if isinstance(p, Mapping) and p.get("id")),
            key=lambda p: p.get("order", 0))]
    if not order:
        raise ValueError("the structure lists no phases")
    counts = {pid: int(specs[pid].get("min_slides") or 0) for pid in order}
    extra = int(total) - sum(counts.values())
    if extra < 0:
        raise ValueError("the slide count is under the phase floors")
    counts[order[-1]] += extra
    layout, start = [], 1
    for pid in order:
        count = counts[pid]
        layout.append((pid, specs[pid], start, count, start + count - 1))
        start += count
    return layout


# --------------------------------------------------------------------------------------------------
# building the outline from the structure file
# --------------------------------------------------------------------------------------------------

def _build_signature(planned: Mapping[str, Any], facts: Mapping[str, Any], structure: Mapping[str, Any],
                     count: int, structure_hash: str) -> Dict[str, Any]:
    research = _need_part(planned, "research", "the research I asked for")
    arc = _need_part(planned, "arc", "the story arc I asked for")
    slides = planned.get("slides")
    if not isinstance(slides, list) or not slides:
        _fail("The plan came back without a slide list. I will try again.")
    writer_slides = _index_writer_slides(slides)
    layout = _phase_layout(structure, count)
    title = _clean(planned.get("title")) or _clean(facts.get("title")) or "Your presentation"

    nq = structure.get("neeit_quadrant") or {}
    nq_phases = [str(x) for x in nq.get("required_in_phases") or []]
    markers = [str(x) for x in (structure.get("movement_message_methodology") or {}).get("required_markers") or []]
    phase_marker = {layout[i][0]: markers[i] for i in range(min(len(markers), len(layout)))}

    teach_pid = None
    for pid, spec, _start, _cnt, _end in layout:
        if spec.get("no_pitch") is True:
            teach_pid = pid
            break
    steps = _teaching_steps(planned, structure)
    step_count = len(steps)

    allowed_frames = [str(x) for x in ((structure.get("frames") or {}).get("allowed") or FRAME_VALUES)]
    frame = facts.get("frame") if facts.get("frame") in allowed_frames else (
        "original" if "original" in allowed_frames else allowed_frames[0])

    case_spec = structure.get("case_studies") or {}
    case_tag = str(case_spec.get("tag") or "CASE_STUDY")
    case_floor = int(case_spec.get("floor") or 0)
    case_cap = int(case_spec.get("cap") or 0)
    case_want = max(case_floor, min(case_cap, 1)) if case_cap >= 1 else case_floor
    if case_want > case_cap:
        raise ValueError("the case-study floor is over its cap")
    case_slides = set()
    if case_want > 0:
        pid, spec, start, cnt, end = layout[-1]
        for k in range(case_want):
            case_slides.add(start + min(cnt - 1, (cnt * (k + 1)) // (case_want + 1)))

    first_pid, first_spec, first_start, first_cnt, first_end = layout[0]
    central_slide = first_start + (1 if first_cnt > 1 else 0)
    section_slides = {start + (1 if cnt > 1 else 0) for _pid, _spec, start, cnt, _end in layout[1:]}

    out_slides: List[Dict[str, Any]] = []
    number = 0
    for pid, spec, start, cnt, end in layout:
        phase_name = _clean(spec.get("name")) or pid
        for i in range(cnt):
            number += 1
            w = writer_slides.get(number, {})
            w_title = _clean(w.get("title"))
            w_purpose = _clean(w.get("purpose") or w.get("body"))
            w_image = _clean(w.get("suggested_image") or w.get("image"))
            label = i == 0
            tags: List[str] = []
            if label:
                tags.append("PHASE-LABEL")
                if pid in nq_phases:
                    tags += ["N.E.E.I.T.", "4-Quadrant"]
                if phase_marker.get(pid):
                    tags.append(phase_marker[pid])
            if pid == teach_pid:
                step = _step_for_index(i, cnt, step_count)
                tags.append("STEP-%d" % step)
                default_title = "Step %d" % step
                default_body = "Slide %d." % number
                default_purpose = "Teach step %d." % step
                default_image = "A simple visual for slide %d." % number
            else:
                default_title = "%s: slide %d" % (phase_name, number)
                default_body = "Slide %d of the %s section." % (number, phase_name.lower())
                default_purpose = "Plan slide %d in the %s section." % (number, phase_name.lower())
                default_image = "A clear visual for slide %d in the %s section." % (number, phase_name.lower())
            if number == central_slide:
                tags += ["CENTRAL-HOOK", "HOOK"]
            elif number in section_slides:
                tags += ["SECTION-HOOK", "HOOK"]
            if number in case_slides:
                tags.append(case_tag)
            out_slides.append({
                "slide": number, "phase": pid, "label_slide": label,
                "title": w_title or default_title,
                "body": w_purpose or default_body,
                "purpose": w_purpose or default_purpose,
                "suggested_image": w_image or default_image,
                "tags": tags,
            })

    phases_out = [{"id": pid, "name": _clean(spec.get("name")) or pid, "order": spec.get("order"),
                   "start": start, "end": end, "count": cnt}
                  for pid, spec, start, cnt, end in layout]
    return {
        "deck_type": SIGNATURE,
        "title": title,
        "slide_count": len(out_slides),
        "minutes": _number(facts["minutes"]),
        "signature_frame": frame,
        "client_overrode_slide_floor": False,
        "teaching_steps": step_count,
        "hook_package": _make_hooks(planned, structure, layout, title),
        "research": research,
        "arc": arc,
        "phases": phases_out,
        "structure_sha256": structure_hash,
        "slides": out_slides,
    }


def _build_plain(planned: Mapping[str, Any], facts: Mapping[str, Any], count: int) -> Dict[str, Any]:
    research = _need_part(planned, "research", "the research I asked for")
    arc = _need_part(planned, "arc", "the story arc I asked for")
    slides = planned.get("slides")
    if not isinstance(slides, list) or not slides:
        _fail("The plan came back without a slide list. I will try again.")
    writer_slides = _index_writer_slides(slides)
    title = _clean(planned.get("title")) or _clean(facts.get("title")) or "Your presentation"
    opening = max(1, int(round(count * 0.15))) if count >= 3 else count
    close = max(1, int(round(count * 0.15))) if count >= 3 else 0
    body = max(0, count - opening - close)
    out_slides: List[Dict[str, Any]] = []
    for number in range(1, count + 1):
        if number <= opening:
            phase = "opening"
        elif number > opening + body:
            phase = "close"
        else:
            phase = "body"
        w = writer_slides.get(number, {})
        out_slides.append({
            "slide": number, "phase": phase, "label_slide": number == 1,
            "title": _clean(w.get("title")) or "Slide %d" % number,
            "body": _clean(w.get("purpose") or w.get("body")) or "Slide %d of the %s part." % (number, phase),
            "purpose": _clean(w.get("purpose") or w.get("body")) or "Plan slide %d." % number,
            "suggested_image": _clean(w.get("suggested_image") or w.get("image"))
            or "A clear visual for slide %d." % number,
            "tags": [],
        })
    return {
        "deck_type": facts.get("deck_type") or "presentation",
        "title": title,
        "slide_count": len(out_slides),
        "minutes": _number(facts["minutes"]),
        "research": research,
        "arc": arc,
        "slides": out_slides,
    }


def _need_part(planned: Mapping[str, Any], key: str, plain_name: str):
    value = planned.get(key)
    if not value or not isinstance(value, (Mapping, list, str)):
        _fail("The plan came back without %s. I will try again." % plain_name)
    return value


def _index_writer_slides(items: Sequence[Any]) -> Dict[int, Mapping[str, Any]]:
    out: Dict[int, Mapping[str, Any]] = {}
    for index, item in enumerate(items, start=1):
        if not isinstance(item, Mapping):
            continue
        raw = item.get("slide")
        number = index
        if isinstance(raw, int) and not isinstance(raw, bool):
            number = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            number = int(raw.strip())
        out.setdefault(number, item)
    return out


def _teaching_bounds(structure: Mapping[str, Any]) -> Tuple[int, int]:
    for phase in structure.get("phases") or []:
        if isinstance(phase, Mapping) and phase.get("no_pitch") is True:
            spec = phase.get("teaching_steps") if isinstance(phase.get("teaching_steps"), Mapping) else {}
            lo, hi = int(spec.get("min") or 3), int(spec.get("max") or 7)
            if lo < 1 or hi < lo:
                raise ValueError("the teaching step band is not usable")
            return lo, hi
    return 3, 7


def _teaching_steps(planned: Mapping[str, Any], structure: Mapping[str, Any]) -> List[str]:
    lo, hi = _teaching_bounds(structure)
    raw = planned.get("teaching_steps")
    items = _string_list(raw) if isinstance(raw, (list, str)) else []
    if not items:
        n = lo + (hi - lo) // 2
        items = ["Step %d" % i for i in range(1, n + 1)]
    if len(items) < lo:
        items += ["Step %d" % i for i in range(len(items) + 1, lo + 1)]
    return items[:hi]


def _step_for_index(index: int, total: int, steps: int) -> int:
    return min(steps, (index * steps) // max(1, total) + 1)


def _make_hooks(planned: Mapping[str, Any], structure: Mapping[str, Any],
                layout: Sequence[Tuple[str, Mapping[str, Any], int, int, int]], title: str) -> Dict[str, Any]:
    need = int((structure.get("hooks") or {}).get("section_hooks_count") or len(layout))
    raw = planned.get("hooks") if isinstance(planned.get("hooks"), Mapping) else {}
    central = _clean(raw.get("central")) or _clean(planned.get("central_hook")) or (
        "%s changes the way you see your work." % title)
    source = raw.get("sections") or raw.get("section_hooks") or []
    lines = _string_list(source) if isinstance(source, (list, str)) else []

    def norm(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip().lower()

    seen = {norm(central)}
    out: List[str] = []
    for line in lines:
        if norm(line) not in seen:
            seen.add(norm(line))
            out.append(line)
    index = 0
    while len(out) < need:
        pid, spec, _start, _cnt, _end = layout[index % len(layout)]
        base = "%s: the next turn in the road" % (_clean(spec.get("name")) or pid)
        line, k = base, 2
        while norm(line) in seen:
            line = "%s (%d)" % (base, k)
            k += 1
        seen.add(norm(line))
        out.append(line)
        index += 1
    return {"central_hook": central, "section_hooks": out[:need]}


# --------------------------------------------------------------------------------------------------
# the three provers, run as checks with the repair ladder
# --------------------------------------------------------------------------------------------------

def _run_checks(given, outline: Mapping[str, Any], structure_path: Path, s51: Path, facts: Mapping[str, Any]) -> None:
    run_dir = Path(given.run_dir)
    plan_dir = run_dir / "plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    tokens = offer_tokens(facts)
    if not tokens:
        _fail("I do not know the name of your offer yet, so I cannot check that the teaching slides "
              "leave it out. I will try again.")
    stage = Path(tempfile.mkdtemp(prefix=".plan-check-", dir=str(plan_dir)))
    try:
        ledger = stage / "sp_structure.json"
        ledger.write_text(json.dumps(outline, ensure_ascii=False), encoding="utf-8")
        sp_path = _pinned_path(run_dir, "sp_intake.json")
        sp_doc = _read_json_obj(sp_path) if sp_path is not None else {}
        intake_path = stage / "intake.json"
        if sp_doc:
            intake_path.write_text(json.dumps(sp_doc, ensure_ascii=False), encoding="utf-8")
        else:
            intake_path.write_text(json.dumps({"offer_token_ledger": tokens}, ensure_ascii=False),
                                   encoding="utf-8")

        claim_dir = stage / "claim"
        copy_dir = claim_dir / "working" / "copy"
        copy_dir.mkdir(parents=True, exist_ok=True)
        run_intake_path = _pinned_path(run_dir, "intake.json")
        claim_intake = dict(_read_json_obj(run_intake_path)) if run_intake_path is not None else {}
        claim_intake.setdefault("deck_type", SIGNATURE)
        (copy_dir / "intake.json").write_text(json.dumps(claim_intake, ensure_ascii=False), encoding="utf-8")
        (copy_dir / "sp_intake.json").write_text(
            json.dumps(sp_doc or {"deck_type": SIGNATURE}, ensure_ascii=False), encoding="utf-8")

        checks = [
            ("prove_sp_structure.py",
             ["--deck", str(ledger), "--structure", str(structure_path)],
             "The outline did not pass the Signature structure check. I will fix it and try again."),
            ("prove_sp_no_pitch.py",
             ["--intake", str(intake_path), "--ledger", str(ledger), "--contract", str(structure_path)],
             "The outline put the offer or a sales line in the teaching part. I will take it out and try again."),
            ("prove_sp_routing.py", ["--run-dir", str(claim_dir)],
             "The answers do not say this is a Signature talk, so I could not check the outline. I will try again."),
        ]
        for script, args, reason in checks:
            given.alive()
            script_path = s51 / "scripts" / script
            if not script_path.is_file():
                _fail("I could not find the Signature checkers for this presentation. I will try again.",
                      detail=script)
            result = given.run_program([sys.executable, "-I", str(script_path), *args])
            code = getattr(result, "returncode", result)
            if code != 0:
                output = ((getattr(result, "stdout", "") or "") + "\n" +
                          (getattr(result, "stderr", "") or "")).strip()
                _fail(reason, detail="%s exit %s: %s" % (script, code, output[-700:]))
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _check_structure_hash(s51: Path, structure_path: Path) -> str:
    hashes = _read_json_obj(s51 / "scripts" / "sacred-structure-hashes.json")
    expected = hashes.get("structure/sp_structure.json")
    try:
        actual = hashlib.sha256(Path(structure_path).read_bytes()).hexdigest()
    except OSError as exc:
        _fail("I could not read the Signature structure rules. I will try again.", detail=type(exc).__name__)
    if not isinstance(expected, str) or actual != expected:
        _fail("The Signature rules in this run do not match the ones this build was proved with. "
              "I will try again.", detail="structure sha256 %s" % actual)
    return actual


def _load_structure(path: Path) -> Mapping[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("I could not read the Signature structure rules. I will try again.", detail=type(exc).__name__)
    if not isinstance(data, Mapping) or not isinstance(data.get("phases"), list):
        _fail("The Signature structure rules are not in the shape I know. I will try again.")
    return data


def _s51_dir() -> Path:
    here = Path(__file__)
    for start in (here.resolve(), here.absolute()):
        for folder in (start, *start.parents):
            candidate = folder / S51_NAME
            if (candidate / "scripts" / "sacred-structure-hashes.json").is_file():
                return candidate
    _fail("I could not find the Signature checkers for this presentation. I will try again.")


# --------------------------------------------------------------------------------------------------
# the strong writer's tasks
# --------------------------------------------------------------------------------------------------

def _outline_task(facts: Mapping[str, Any], structure, layout, count: int, signature: bool,
                  last_reason: str) -> str:
    lines = ["Write the research, the story arc and the slide list for this presentation.",
             "Title: %s" % facts["title"],
             "Talk length: %s minutes" % _number(facts["minutes"]),
             "Slide count: %d" % count]
    for label, key in (("Topic", "topic"), ("Audience", "audience"), ("Goal", "goal"),
                       ("Offer name", "offer_name"), ("Offer price", "price"),
                       ("Teaching topic", "teaching")):
        value = facts.get(key)
        if value:
            lines.append("%s: %s" % (label, value))
    if signature and structure is not None and layout:
        lo, hi = _teaching_bounds(structure)
        phases = ", ".join("%s (%s, %d slides)" % (_clean(spec.get("name")) or pid, pid, cnt)
                           for pid, spec, _start, cnt, _end in layout)
        lines.append("Signature talk. Phases in this exact order: %s." % phases)
        lines.append("The teaching phase only teaches. Never name the offer or any product, any price, "
                     "or any call to action on a teaching phase slide.")
        lines.append("Use between %d and %d named teaching steps." % (lo, hi))
        lines.append('Answer JSON keys: "title", "research" (key_points, audience_pains, proof lists), '
                     '"arc" (promise, turning_point, phases), "teaching_steps" (list of short step names), '
                     '"hooks" (central string and sections: one short line for each phase), and "slides": '
                     'a list of {"slide", "title", "purpose", "suggested_image"} with one entry for each '
                     "slide 1 to %d. Every suggested_image must be a non-empty picture idea." % count)
    else:
        lines.append("Standard talk, with no four-phase Signature skeleton.")
        lines.append('Answer JSON keys: "title", "research" (key_points, audience_pains, proof lists), '
                     '"arc" (promise, turning_point, phases), and "slides": a list of {"slide", "title", '
                     '"purpose", "suggested_image"} with one entry for each slide 1 to %d. Every '
                     "suggested_image must be a non-empty picture idea." % count)
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this answer." % last_reason)
    return "\n".join(lines)


def _offer_task(facts: Mapping[str, Any], last_reason: str) -> str:
    lines = ["Write the offer plan for this presentation.",
             "Title: %s" % facts["title"],
             "Talk length: %s minutes" % _number(facts["minutes"])]
    for label, key in (("Topic", "topic"), ("Audience", "audience"), ("Goal", "goal"),
                       ("Offer name", "offer_name"), ("Offer price", "price"),
                       ("What the buyer gets", "buyer_gets")):
        value = facts.get(key)
        if value:
            lines.append("%s: %s" % (label, value))
    lines.append('Answer JSON keys: "offer" (name, price, promise, what_you_get: list, proof: list, '
                 'guarantee, honest_scarcity, close), and "research" (key_points, audience_pains, '
                 "sources lists). Leave the price as an empty string when the speaker did not give one.")
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this answer." % last_reason)
    return "\n".join(lines)


def _ask_writer(given, shared: str, own: str) -> Dict[str, Any]:
    if given.writer is None:
        _fail("The writing service is not ready for the plan. I will try again.")
    answer = given.writer.write(shared, own)
    text = getattr(answer, "text", "") or ""
    try:
        return _parse_json_object(text)
    except (TypeError, ValueError) as exc:
        _fail("The planning answer came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, text[:160]))


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

def _fail(reason: str, detail: str = ""):
    raise UnitFailed(Failed(reason, detail=detail))


def _pinned_path(run_dir, name: str) -> Optional[Path]:
    path = Path(run_dir) / "plan" / name
    return path if path.is_file() else None


def _read_json_obj(path) -> Dict[str, Any]:
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(part for part in (_clean(item) for item in value) if part).strip()
    return ""


def _string_list(value: Any) -> List[str]:
    if isinstance(value, str):
        parts = [part.strip(" -*\t") for part in re.split(r"[\n;]+", value)]
        return [part for part in parts if part]
    if isinstance(value, (list, tuple)):
        return [text for text in (_clean(item) for item in value) if text]
    return []


def _text_for_prompt(value: Any, limit: int = 2000) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        text = "; ".join(part for part in (_clean(item) for item in value) if part)
    elif isinstance(value, Mapping):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = _clean(value)
    return text[:limit]


def _minutes(value: Any, default: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    if isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value)
        if match:
            found = float(match.group(0))
            if found > 0:
                return found
    return float(default)


def _number(value: Any):
    number = float(value)
    return int(number) if number.is_integer() else number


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
