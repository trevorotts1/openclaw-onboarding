"""The picture check and fix lane (U15): one checker per slide, the word read-back, and the 2 + 1 fix ladder.

    picture_check/slide-014 -> checks/picture-slide-014.json   needs picture/slide-014

What one check unit does:
  * refuses to run when the checker family equals a writer family (02 R24), except the one named
    one-key test box, whose check file carries the exception line;
  * keeps the existing word read-back from build_deck (prompt_gate.ocr_readback) for every picture;
  * asks the picture-reading model the five questions of 02 R21 (words, readable, look, cast, broken);
  * a bad picture is sent back with the reason for two re-renders on the same maker and one on the
    other maker (U14's pictures lane reads the `redo` lines; the two of three turns are same-maker);
  * after 2 + 1 re-renders the `picture_fix` decision opens with "Use this one" recommended and the
    best try's picture. "Try again" adds one more pass of 3 renders, at most twice; the third
    decision has no "Try again" and the 15 minute timer does not answer it.
  * the picture-reading model is the writer client's checker pick, in the 02 R21 family order and
    from a different family than the writer. No model id, limit or price is typed here (R61); its
    id, limit and price are read at run time and recorded in the check result file under
    `picture_reader`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

try:
    from runner.decisions import Decisions, note as _picked_note
    from runner.ladder import MAX_TRY_AGAIN
    from runner.lanes import pictures, prompts
    from runner.ledger import LEDGER_FILE, read_lines
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from decisions import Decisions, note as _picked_note  # type: ignore
    from ladder import MAX_TRY_AGAIN  # type: ignore
    from lanes import pictures, prompts  # type: ignore
    from ledger import LEDGER_FILE, read_lines  # type: ignore
    from unit_api import Failed, Unit, UnitFailed  # type: ignore

import build_deck as bd  # noqa: E402  (the existing word read-back lives here)

AFTER = ("plan/outline",)
DECISION_ID = "picture_fix"
LABEL_USE = "Use this one"
LABEL_TRY = "Try again"
LABEL_WORDS = "Let me change the words on this slide"
POLL_SECONDS = 0.2
RENDERS_PER_PASS = pictures.RENDERS_PER_PASS  # 2 on the same maker, then 1 on the other
WORDS_ONLY_LINE = "pictures were checked for words only."

CHECK_RULES = (
    "You check one picture for a presentation slide. You did not make the picture. Judge only what you can "
    "see in the picture and the facts given here. Use plain English a fifth grader can follow. Never use "
    "rule codes, file paths or model names.\n\n"
    "CHECK ALL OF THESE\n"
    "1. Words. The slide must show exactly the words asked for, spelled right. Every word must be there. "
    "No extra word, no missing word and no wrong number.\n"
    "2. Easy to read. The words must be big enough and clear enough to read at a glance. No fading into the "
    "background, no cut-off words, no cramming.\n"
    "3. The look. The colors, mood and style must match the chosen look and brand colors given here.\n"
    "4. The people. Anyone in the picture must match the cast list: the right number of people and the right "
    "look. When the cast list is empty, nobody should be in the picture.\n"
    "5. Anything broken. No extra or missing fingers, no warped faces or hands, no glitch, no missing part, "
    "no black bar and no stretched or squashed image.\n\n"
    "ANSWER SHAPE\n"
    "Answer with one JSON object only: {\"passed\": true, \"problems\": []} when the picture passes. When it "
    "fails, set passed to false and put one plain sentence for each problem in problems. Each sentence says "
    "what is wrong and what to change. No notes before or after the JSON."
)


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """One picture-check unit per slide when the deck is asked for; the same list every time for the same plan."""
    if not any(str(lane) == "deck" for lane in (asked or ())):
        return []
    outline = prompts._read_json(Path(run_dir) / "plan" / "outline.json")
    numbers = prompts._slide_numbers(outline)
    if numbers is None:
        raise RuntimeError("the plan outline is not ready yet, so the picture check list cannot be built")
    return [
        Unit(
            "picture_check/slide-%03d" % number, "deck", "check",
            "checks/picture-slide-%03d.json" % number, _work_for(number),
            needs=("picture/slide-%03d" % number,),
        )
        for number in numbers
    ]


def _work_for(number: int):
    def work(given):
        return check_picture(given, number)
    return work


def check_picture(given, number: int):
    """Check one picture; send it back, or ask the person, or save the passed check file."""
    root = Path(given.run_dir)
    target = "picture/slide-%03d" % number
    relpath = "renders/slide-%03d.png" % number
    picture = Path(given.inputs.get(target) or (root / relpath))
    if not picture.is_file() or picture.stat().st_size == 0:
        _fail("This slide's picture is not here yet. I will try again.")
    info = _family_info(given)
    if info["same_family"] and not info["receipt_line"]:
        _fail("The checker and the writer came from the same model family, so this check cannot count. "
              "I will try again.", detail="checker=%s writer=%s" % (info["checker_family"], info["writer_family"]))

    book = _decisions(root)
    history = _history(root, target)
    latest = history[-1] if history else None
    try_agains = _try_again_count(history)
    redos = _redo_count(root, target)

    if latest is not None and latest.get("state") == "open":
        record = _wait_for_decision(given, book, target)
        return _after_answer(given, number, target, relpath, record, info, history, redos, [], "")
    if latest is not None and latest.get("state") in ("answered", "picked_for_you"):
        label = _label_of(latest)
        if label in _ACCEPT_LABELS:
            return _save_check(given, number, target, relpath, info, [], latest, [], accepted=True)
        if label == LABEL_TRY.lower() and redos == RENDERS_PER_PASS * try_agains:
            # The person said Try again; the next re-render has not been asked for yet.
            return _send_back(given, target, relpath, _last_reason(root, target))

    slide, copy_doc, outline, total = _slide_docs(root, number)
    words = prompts._on_slide_words(copy_doc)
    if not words:
        _fail("I could not find the words this slide should show. I will try again.")
    cast = prompts._cast_for(root, number, copy_doc, slide)
    look = _look_text(root, outline)

    readback, trouble = _word_readback(picture, number, words)
    if trouble is not None:
        reason, detail = trouble
        return _failed_picture(given, root, book, number, target, relpath, info, history, redos,
                               [reason], readback, detail)
    if given.writer is None:
        if readback.get("checked") is True and readback.get("matched") is True:
            # 02 R21: on a box with no picture-reading model the run still goes; the word read-back
            # checked the words and the look and people checks are skipped.
            return _save_check(given, number, target, relpath, info, [], None, readback,
                               accepted=False, words_only=True)
        _fail("The picture check is not ready yet. I will try again.")
    shared = CHECK_RULES
    own = _check_task(slide, copy_doc, words, cast, look, number, total)
    answer = given.writer.write(shared, own, pictures=(picture,))
    text = getattr(answer, "text", "") or ""
    try:
        data = _parse_json_object(text)
    except (TypeError, ValueError) as exc:
        _fail("The check answer came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, text[:160]))
    passed = data.get("passed")
    problems = _problem_list(data.get("problems"))
    if passed is True:
        return _save_check(given, number, target, relpath, info, [], None, readback, accepted=False)
    if passed is not False:
        _fail("The check answer did not say whether this picture passed. I will try again.")
    return _failed_picture(given, root, book, number, target, relpath, info, history, redos,
                           problems, readback, "")


# --------------------------------------------------------------------------------------------------
# failure path: 2 + 1 renders, then the picture_fix decision
# --------------------------------------------------------------------------------------------------

def _failed_picture(given, root, book, number, target, relpath, info, history, redos,
                    problems, readback, detail):
    """Send the picture back for its 2 + 1 turns, or open the picture_fix decision for the person."""
    try_agains = _try_again_count(history)
    target_redos = RENDERS_PER_PASS * (try_agains + 1)
    if redos < target_redos:
        return _send_back(given, target, relpath, _problem_reason(problems), detail)
    record = _ask_person(given, book, number, target, relpath, try_agains, problems, detail)
    return _after_answer(given, number, target, relpath, record, info, history, redos,
                         problems, readback)


def _send_back(given, target, relpath, reason, detail=""):
    raise UnitFailed(Failed(reason, detail=detail or "the picture did not pass its check",
                            redo=target, best=relpath))


def _ask_person(given, book, number, target, relpath, try_agains, problems, detail):
    """Open picture_fix (or pick up the one already open) and wait for the person's answer."""
    reason = _problems_sentence(problems)
    third = try_agains >= MAX_TRY_AGAIN
    question = "Slide %d still has a problem. %s What should I do?" % (number, reason)
    choices = [{"key": "A", "label": LABEL_USE, "image": relpath}]
    if not third:
        choices.append({"key": "B", "label": LABEL_TRY})
    choices.append({"key": "C" if not third else "B", "label": LABEL_WORDS})
    # shortcut: this waits inside work and ticks the timer itself, because Failed(ask=...) cannot carry
    # these words, the picture and the recommended "Use this one" (same ceiling as U19's page ask).
    # Return Failed(ask="picture_fix") once the runner can carry a lane's own question and choices.
    latest = book.get(DECISION_ID, target)
    if latest is None or latest.get("state") != "open":
        try:
            book.open(DECISION_ID, target, question, choices, recommended="A", blocks=[target],
                      person_only=third)
        except ValueError:
            if book.get(DECISION_ID, target) is None:
                raise
    return _wait_for_decision(given, book, target)


def _wait_for_decision(given, book, target):
    while True:
        given.alive()
        book.tick(only=(DECISION_ID,))
        record = book.get(DECISION_ID, target)
        if record is not None and record.get("state") != "open":
            return record
        time.sleep(POLL_SECONDS)


def _after_answer(given, number, target, relpath, record, info, history, redos, problems, readback):
    """Act on the answers to picture_fix: keep, try again, or ask to change the slide's words."""
    label = _label_of(record)
    if label in _ACCEPT_LABELS:
        return _save_check(given, number, target, relpath, info, problems, record, readback, accepted=True)
    if label == LABEL_TRY.lower():
        reason = _problem_reason(problems) if problems else _last_reason(
            Path(given.run_dir), target)
        return _send_back(given, target, relpath, reason)
    # shortcut: there is no in-run copy edit path yet (U25/U47); record the person's wish and close this
    # check. Hook redo="copy/slide-NNN" here when the copy-edit path exists.
    return _save_check(given, number, target, relpath, info, problems, record, readback,
                       accepted=True, words_change=True)


def _save_check(given, number, target, relpath, info, problems, record, readback, accepted=False,
                words_change=False, words_only=False):
    accepted_by_person = False
    picked = False
    note = ""
    if accepted and record is not None:
        picked = record.get("state") == "picked_for_you"
        accepted_by_person = not picked
        note = _picked_note(record) or ""
    doc = {
        "slide": number,
        "picture": relpath,
        "passed": True,
        "problems": list(problems),
        "accepted_by_person": bool(accepted_by_person),
        "picked_for_you": bool(picked),
        "note": note,
        "checked_words_only": bool(words_only),
        "receipt_note": WORDS_ONLY_LINE if words_only else "",
        "words_change_requested": bool(words_change),
        "checker_family": info["checker_family"],
        "writer_family": info["writer_family"],
        "family_exception": bool(info["receipt_line"]),
        "receipt_line": info["receipt_line"],
        "picture_reader": _reader_record(given),
        "ocr_readback": readback,
    }
    if record is not None:
        doc["answer"] = record.get("answer")
    return given.save(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------------------------------
# the word read-back (build_deck's existing check) and the aspect / 2K gate
# --------------------------------------------------------------------------------------------------

def _word_readback(picture, number, words):
    """Run build_deck's word read-back and shape check. Returns (provenance record, trouble or None)."""
    sidecar = picture.with_suffix(".ocr.json")
    try:
        bd._verify_aspect_and_readback(picture, {"copy": list(words)}, number)
    except Exception as exc:  # noqa: BLE001 -- word read-back or shape failed: a re-render fixes it
        record = _read_sidecar(sidecar)
        if record.get("checked") and record.get("matched") is False:
            reason = "The words on this slide did not come out clear enough to read. I will try again."
        else:
            reason = "This picture is not the right shape or size. I will rewrite the request and try again."
        return record, (reason, str(exc)[:300])
    return _read_sidecar(sidecar), None


def _read_sidecar(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"engine": None, "available": False, "checked": False, "matched": None,
                "expected": [], "misses": [], "ocr_text": ""}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------------------------------
# the checker's family rule (02 R24) and the picture-reading model record (02 R21, R61)
# --------------------------------------------------------------------------------------------------

def _family_info(given):
    """Who checks and who wrote, from the writer client. Never prints a key."""
    info = {"checker_family": "", "writer_family": "", "receipt_line": "", "same_family": False}
    client = _writer_client(given.writer)
    if client is None:
        return info
    try:
        picks = client.picks()
    except Exception:  # noqa: BLE001 -- the writer call below reports model-list trouble in its own words
        return info
    if not isinstance(picks, Mapping):
        return info
    checker = picks.get("checker")
    checker_family = str(getattr(checker, "family", "") or "") if checker is not None else ""
    if not checker_family:
        return info
    writer_families = set()
    for role in ("bulk", "next", "strong"):
        pick = picks.get(role)
        family = str(getattr(pick, "family", "") or "") if pick is not None else ""
        if family:
            writer_families.add(family)
    bulk = picks.get("bulk")
    info["checker_family"] = checker_family
    info["writer_family"] = str(getattr(bulk, "family", "") or "") if bulk is not None else ""
    info["same_family"] = checker_family in writer_families
    if info["same_family"]:
        try:
            exception = client.checker_exception()
        except Exception:  # noqa: BLE001
            exception = None
        if isinstance(exception, Mapping) and exception.get("same_family") is True and exception.get("receipt_line"):
            info["receipt_line"] = str(exception["receipt_line"])
    return info


def _writer_client(writer):
    seen = set()
    obj = writer
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        client = getattr(obj, "client", None)
        if client is not None and callable(getattr(client, "picks", None)):
            return client
        obj = getattr(obj, "_inner", None)
    return None


def _reader_record(given):
    client = _writer_client(given.writer)
    if client is None:
        return {}
    try:
        return picture_reader_record(client)
    except Exception as exc:  # noqa: BLE001 -- a record that cannot be read never stops the check
        return {"error": type(exc).__name__}


def picture_reader_record(client) -> Dict[str, Any]:
    """The picture-reading model picked by 02 R21, with its limit and price read at run time."""
    out: Dict[str, Any] = {
        "model": "", "provider": "", "family": "", "bulk_writer_family": "",
        "calls_at_once_limit": None, "context_limit": None, "output_limit": None,
        "price": None, "price_unit": "", "read_from": "not read",
        "limit_note": "a provider with no published number is ramped at run time",
    }
    picks = client.picks()
    checker = picks.get("checker") if isinstance(picks, Mapping) else None
    bulk = picks.get("bulk") if isinstance(picks, Mapping) else None
    if checker is None:
        return out
    model = str(getattr(checker, "model", "") or "")
    provider = str(getattr(checker, "provider", "") or "")
    out["model"] = model
    out["provider"] = provider
    out["family"] = str(getattr(checker, "family", "") or "")
    out["bulk_writer_family"] = str(getattr(bulk, "family", "") or "") if bulk is not None else ""
    published = getattr(client, "_published_limit", None)
    if callable(published):
        try:
            limit = published(checker)
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                out["calls_at_once_limit"] = limit
        except Exception:  # noqa: BLE001
            pass
    lister = getattr(client, "_models", None)
    entry = None
    if callable(lister):
        try:
            entries = lister(provider)
            entry = next((item for item in entries if isinstance(item, Mapping)
                          and str(item.get("id") or item.get("name") or "") == model), None)
        except Exception:  # noqa: BLE001
            entry = None
    if isinstance(entry, Mapping):
        out["read_from"] = "live model list"
        out["context_limit"] = _first_number(entry, ("context_length", "context_window",
                                                     "max_context_length", "max_input_tokens"))
        nested = entry.get("top_provider") if isinstance(entry.get("top_provider"), Mapping) else {}
        out["output_limit"] = (_first_number(entry, ("max_completion_tokens", "max_output_tokens",
                                                     "output_token_limit"))
                               or _first_number(nested, ("max_completion_tokens", "max_output_tokens")))
        price, unit = _price_from_entry(entry)
        out["price"] = price
        out["price_unit"] = unit
    return out


def _first_number(doc: Mapping[str, Any], keys: Tuple[str, ...]) -> Optional[int]:
    for key in keys:
        value = doc.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
    return None


def _price_from_entry(entry: Mapping[str, Any]) -> Tuple[Optional[Dict[str, float]], str]:
    pricing = entry.get("pricing") if isinstance(entry.get("pricing"), Mapping) else {}
    try:
        prompt = float(pricing.get("prompt"))
        completion = float(pricing.get("completion"))
    except (TypeError, ValueError):
        prompt = completion = None
    if prompt is None or completion is None:
        return None, ""
    # Model lists quote per-token prices as small decimals; show dollars per million tokens.
    if abs(prompt) < 1 and abs(completion) < 1:
        return ({"prompt_per_million": round(prompt * 1_000_000, 6),
                 "completion_per_million": round(completion * 1_000_000, 6)}, "USD per million tokens")
    return ({"prompt_per_million": prompt, "completion_per_million": completion}, "USD per million tokens")


# --------------------------------------------------------------------------------------------------
# reading the picture and the prompts
# --------------------------------------------------------------------------------------------------

def _slide_docs(root: Path, number: int) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], int]:
    outline = prompts._read_json(root / "plan" / "outline.json")
    slide = prompts._outline_slide(outline, number)
    copy_doc = prompts._read_json(root / "copy" / ("slide-%03d.json" % number))
    numbers = prompts._slide_numbers(outline) or []
    total = len(numbers) if numbers else number
    return slide, copy_doc, outline, total


def _look_text(root: Path, outline: Mapping[str, Any]) -> str:
    parts: List[str] = []
    style = prompts._read_json(root / "plan" / "style.json") or prompts._read_json(root / "plan" / "style_block.json")
    if isinstance(style, Mapping):
        for key in ("look", "style", "description", "family", "typeface"):
            value = style.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
        palette = style.get("palette") or style.get("colors")
        if isinstance(palette, Mapping):
            colors = ["%s %s" % (key, value) for key, value in sorted(palette.items())
                      if isinstance(value, str) and value.strip().startswith("#")]
            if colors:
                parts.append("colors: " + ", ".join(colors))
    intake = prompts._read_json(root / "plan" / "intake.json")
    for source in (intake, intake.get("intake") if isinstance(intake.get("intake"), Mapping) else {}):
        if isinstance(source, Mapping):
            for key in ("look", "chosen_look", "look_choice", "style", "brand_tone", "tone"):
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    parts.append(value.strip())
    if isinstance(outline, Mapping):
        for key in ("look", "style", "design_brief"):
            value = outline.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
    return _clip("; ".join(dict.fromkeys(parts)), 700) or "the look chosen on the plan screen"


def _cast_text(cast: List[Mapping[str, Any]]) -> str:
    if not cast:
        return "No people. Nobody should be in the picture."
    lines = []
    for person in cast[:8]:
        bits = [str(value).strip() for key, value in person.items()
                if key not in ("slide", "slide_number", "ordinal") and isinstance(value, str) and value.strip()]
        if bits:
            lines.append("- " + ", ".join(bits))
    return "\n".join(lines) or "No people. Nobody should be in the picture."


def _check_task(slide, copy_doc, words, cast, look, number, total) -> str:
    title = _clip(str(slide.get("title") or "").strip(), 140)
    lines = ["Check the picture for slide %d of %d." % (number, total)]
    if title:
        lines.append("Slide title: %s" % title)
    lines.append("THE WORDS THAT MUST APPEAR ON THE SLIDE, EXACTLY:")
    for word in words[:20]:
        lines.append("- " + _clip(word, 240))
    lines.append("THE CAST FOR THIS PICTURE:")
    lines.append(_cast_text(cast))
    lines.append("THE CHOSEN LOOK AND BRAND COLORS:")
    lines.append(look)
    lines.append("THE PICTURE:")
    lines.append("- The attached picture is the one to check against everything above.")
    lines.append("Answer with one JSON object only: {\"passed\": true, \"problems\": []} or "
                 "{\"passed\": false, \"problems\": [\"plain sentence\"]}.")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

_ACCEPT_LABELS = ("use this one", "use this one, it is close enough", "use this version")


def _decisions(run_dir):
    return Decisions(run_dir)


def _history(root: Path, unit: str) -> List[Dict[str, Any]]:
    path = root / "decisions.jsonl"
    try:
        raw = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in raw:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("id") == DECISION_ID and rec.get("unit") == unit:
            out.append(rec)
    return out


def _try_again_count(history: List[Dict[str, Any]]) -> int:
    count = sum(1 for rec in history if rec.get("state") in ("answered", "picked_for_you")
                and _label_of(rec) == LABEL_TRY.lower())
    return min(count, MAX_TRY_AGAIN)


def _label_of(record: Mapping[str, Any]) -> str:
    raw = record.get("answer")
    choices = record.get("choices") or []
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw < len(choices):
        raw = choices[raw]
    if isinstance(raw, str):
        for choice in choices:
            if isinstance(choice, Mapping) and str(choice.get("key", "")).lower() == raw.strip().lower():
                return str(choice.get("label", "")).strip().lower()
        for choice in choices:
            if isinstance(choice, Mapping) and str(choice.get("label", "")).strip().lower() == raw.strip().lower():
                return str(choice.get("label", "")).strip().lower()
        return raw.strip().lower()
    if isinstance(raw, Mapping):
        return str(raw.get("label") or raw.get("answer") or "").strip().lower()
    return ""


def _redo_count(root: Path, target: str) -> int:
    try:
        lines = read_lines(root / LEDGER_FILE)
    except OSError:
        return 0
    return sum(1 for line in lines if line["event"] == "failed" and line.get("redo") == target)


def _last_reason(root: Path, target: str) -> str:
    try:
        lines = read_lines(root / LEDGER_FILE)
    except OSError:
        lines = []
    for line in reversed(lines):
        if line["event"] == "failed" and line.get("redo") == target and line.get("reason"):
            return str(line["reason"])
    return "This slide's picture still has a problem. I will try again."


def _problem_list(value) -> List[str]:
    if isinstance(value, str):
        return [_clip(value, 300)] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [text for text in (_clip(item, 300) for item in value) if text][:6]
    return []


def _problems_sentence(problems: List[str]) -> str:
    cleaned = [text for text in (_plain_words(problem) for problem in problems[:3]) if text]
    if not cleaned:
        return "The picture needs one more pass."
    text = _clip(" ".join(cleaned), 420)
    if not text.endswith((".", "!", "?")):
        text += "."
    return text


def _problem_reason(problems: List[str]) -> str:
    return "This slide's picture still has a problem. %s I will fix this and try again." % _problems_sentence(problems)


def _plain_words(value) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\b(?:AF|SP|AT|P\d|R\d|U\d)[A-Za-z0-9-]*\b", " ", text)
    text = re.sub(r"\S*(?:/|\\)\S*", " ", text)
    return " ".join(text.split())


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
        raise ValueError("the JSON answer is not an object")
    return data


def _clip(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _fail(reason: str, **fields: Any):
    raise UnitFailed(Failed(reason, **fields))
