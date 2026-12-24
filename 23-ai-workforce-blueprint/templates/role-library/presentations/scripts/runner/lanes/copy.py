"""The copy lane (U12): one unit per slide, a small pack, checks by a different model family, repair of one slide.

Units:
  copy/slide-014        -> copy/slide-014.json          the words that go on slide 14 (bulk writer, thinking on)
  copy_check/slide-014  -> checks/copy-slide-014.json   a different-family model judges those words

Each copy unit gets the shared style block (the same text for every slide, passed first so the
provider's cache can reuse it), only its own slide's plan, one line each for the slide before and
after, and the recipe. It never gets the whole deck. A failed check sends back only that one slide
with its reason; the check reads the rewritten copy and runs again. After two rewrites of the same
slide the check stops sending it back and climbs the ladder so a person decides. If the person keeps
the copy as it is, the check writes its file and passes. On a box whose only writer key is one model
family the receipt carries the named exception line (U8's writer client); any other same-family
check is refused before it makes a paid call.

The pack is clipped from the run's pinned plan only, so a very long plan can never make one request
large. No model id, limit or price is typed here (R61); the writer client picks every model.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

try:
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed

AFTER = ("plan/outline", "plan/offer")
MAX_REWRITES = 2
_BRIEF_CHARS = 3600
_PACK_CHARS = 2300

COPY_RULES = (
    "You write the words for ONE slide of a presentation. You write for the person watching, not for the "
    "person giving the talk. Write in plain English a fifth grader can follow. Use the second person and the "
    "present tense: talk to one person, right now. Use only the facts, numbers, proof, names and offer details "
    "given here. Never invent a price, a guarantee, a result, a statistic, a study, a name, a story or an award.\n\n"
    "HOW TO WRITE ONE SLIDE\n"
    "- One slide carries one big idea. Never put two ideas on one slide.\n"
    "- The slide is never the script. The headline, subhead and supporting lines are what the audience reads. "
    "The presenter note is what the speaker says out loud, so it adds to the slide face and never repeats it.\n"
    "- Numbers beat adjectives. A concrete number the facts give you is stronger than a vague word.\n"
    "- Short, clear sentences. Periods make the pace. Do not run a line on.\n"
    "- Say the outcome the person gets. Do not announce what the slide is doing and never talk about the talk itself.\n"
    "- Do not describe the picture on the slide. The picture is made separately.\n"
    "- Never leave a blank, a bracket or a placeholder. If the facts do not give a number or a proof item, write "
    "the point without one.\n"
    "- Do not put the speaker's spoken words, selling tips, how-to notes or the word webinar on the slide face.\n"
    "- Never use an em dash. Use a comma, a colon or parentheses. A plain hyphen is fine inside a word.\n\n"
    "THE HEADLINE\n"
    "The headline is the one big idea, 9 words at most; aim for 4 to 7. Active voice. Lead with the promise or "
    "the concrete result. Strong: \"You Keep The Habit In Ten Minutes\". Weak: \"Unlock Your Full Potential\".\n\n"
    "THE SUBHEAD AND SUPPORTING LINES\n"
    "A subhead is one line of 18 words at most and supports the headline; leave it as an empty string when the "
    "headline stands alone. A supporting line is a short stat chip, a label, a short call to action, or one short "
    "line of a list. An ordinary slide shows at most three text blocks: headline, subhead and one supporting line, "
    "and all the words on its face together are 30 words or fewer.\n\n"
    "STACK SLIDES\n"
    "Only a slide whose job is the offer stack or a value stack may carry a longer list: up to six supporting "
    "items of 7 words or fewer each, headline 9 words or fewer, subhead 18 words or fewer, and all the words on "
    "its face together 62 words or fewer. Write each item as a short name and, when the facts give one, its "
    "value. Never make up a value. Plain lists on other slides stay at five short lines at most, seven words "
    "per line, and only when the slide is truly a list.\n\n"
    "WORDS TO AVOID\n"
    "Never use these in the headline or subhead: unlock, elevate, empower, transform, journey, thrive, level "
    "up, game-changer, revolutionary, cutting-edge, seamless, robust. Say the concrete thing instead.\n\n"
    "HOOK SLIDES\n"
    "When this slide carries the main line or a part line, the hook line must appear exactly as given, once, "
    "with no word changed. Do not reword it, shorten it, lengthen it or print it twice. On every other slide "
    "leave the hook line off.\n\n"
    "PRESENTER NOTE\n"
    "Write 2 to 4 short sentences the speaker says aloud while this slide shows. It explains, warms up or turns "
    "the idea. It is not a copy of the slide face. Plain spoken English.\n\n"
    "WHAT NEVER GOES ON THE SLIDE FACE\n"
    "- The speaker's spoken words. Save those for the presenter note.\n"
    "- Notes about the talk itself: \"In this slide I will\", \"This is not a webinar\", \"One last proof before you decide\".\n"
    "- A description of the picture or scene. The picture shows it; the words say the idea.\n"
    "- Selling tips, sales techniques, internal notes, or labels like \"open loop\" or \"call to action chip\".\n"
    "- The word webinar.\n"
    "- Titles, awards, credentials or a resume list. If a person is quoted, give the name only, when the facts give it.\n"
    "- Two versions of the same idea, a question as a hook, or a pile of exclamation marks.\n\n"
    "PROOF AND NUMBERS\n"
    "- Use a number or a proof item only when the facts give it. Never round, stretch or invent one.\n"
    "- If a slide's job needs proof and the facts give none, write the promise or the point without a number. "
    "Never leave a bracket.\n"
    "- A testimonial or result belongs on the slide it was planned for. Do not move it to a neighbour.\n"
    "- If a price is given, use it exactly. Never write a different price, a struck-through price or a payment "
    "plan that was not given.\n\n"
    "TEACHING SLIDES AND THE OFFER\n"
    "- When the slide plan's Part is teaching, teach only. Never name the offer, a product, a price or a call to "
    "action on that slide.\n"
    "- On a pitch or offer slide, say the promise before the price, and use only the offer details in the facts.\n"
    "- Never put the same offer or price on a teaching slide just to warm it up.\n\n"
    "STYLE DETAILS\n"
    "- Use active verbs and name the actor: \"You pick one cue\", not \"A cue is picked\".\n"
    "- Cut filler and hedge words: really, very, just, basically, simply, actually, truly.\n"
    "- Avoid stock sales words and any phrase that could fit any speaker. Use the speaker's own words and facts "
    "when given.\n"
    "- Keep the same plain, warm voice across every slide so the deck sounds like one person.\n"
    "- Digits are fine for numbers. Write the number the way the facts write it.\n"
    "- Do not end every headline the same way and do not start every slide with the same word.\n\n"
    "EXAMPLES OF GOOD AND BAD\n"
    "Headline good: \"You Keep The Habit In Ten Minutes\". Headline bad: \"Unlock Your Full Potential Today\".\n"
    "Subhead good: \"One small cue makes the first step easy.\" Subhead bad: \"This slide will show you why a habit "
    "matters\".\n"
    "Supporting good: \"5 short lessons\". Supporting bad: \"Click here to learn more about our amazing program\".\n"
    "Value stack item good: \"Weekly coaching calls, 200 dollars value\". Value stack item bad: \"Loads of bonuses "
    "and more\".\n"
    "Presenter note good: \"Most people start big and stop by Friday. Today you pick one cue that fits your "
    "morning. That is the whole trick.\"\n\n"
    "HOW TO COUNT WORDS\n"
    "A word is anything with a letter or digit between spaces. Count articles and short words too. \"You can do "
    "it\" is four words. Count the headline, the subhead and every supporting line together for the slide's face total.\n\n"
    "CHECK BEFORE YOU ANSWER\n"
    "- The headline is 9 words or fewer and carries the one big idea.\n"
    "- The subhead is 18 words or fewer and on one line, or empty.\n"
    "- The face meets the word ceiling for its kind of slide and has no em dash and no banned word.\n"
    "- No invented price, number, proof, name or promise; no bracket or blank.\n"
    "- The presenter note is 2 to 4 sentences and does not repeat the face.\n"
    "- A hook line, if this slide carries one, is exact and appears once.\n\n"
    "WHAT TO ANSWER\n"
    "Answer with one JSON object only, with no notes before it or after it:\n"
    "{\"headline\": \"...\", \"subhead\": \"...\", \"supporting\": [\"...\"], \"presenter_note\": \"...\"}\n"
    "- headline: a string, required.\n"
    "- subhead: a string, empty when not used.\n"
    "- supporting: a list of short strings, empty when not used.\n"
    "- presenter_note: a string, required.\n"
    "- Escape any quote inside the text so the JSON stays valid.\n"
    "Write the slide asked for and nothing else. The slides before and after are given only so your slide "
    "connects to them."
)

CHECK_RULES = (
    "You check the words of ONE slide for a presentation. You did not write them. Judge only what is in front "
    "of you and answer in plain English a fifth grader can follow. Never use rule codes, file paths or model names.\n\n"
    "CHECK ALL OF THESE\n"
    "1. One big idea that does the slide plan's job.\n"
    "2. Headline is 9 words or fewer, active voice, and does not use a banned word: unlock, elevate, empower, "
    "transform, journey, thrive, level up, game-changer, revolutionary, cutting-edge, seamless, robust.\n"
    "3. Subhead, when present, is 18 words or fewer and on one line.\n"
    "4. An ordinary slide has at most three text blocks: headline, subhead and one supporting line. All the "
    "words on its face together are 30 or fewer.\n"
    "5. A value-stack or offer-stack slide may list up to six supporting items of 7 words or fewer each, with "
    "headline 9 or fewer and subhead 18 or fewer, and all the words on its face together 62 or fewer.\n"
    "6. No em dash anywhere.\n"
    "7. No blank, bracket or placeholder; no invented price, guarantee, proof, statistic, study, name or result.\n"
    "8. The face never carries the speaker's spoken words, selling tips, how-to notes, a picture description, or "
    "the word webinar. The presenter note is what the speaker says, is 2 to 4 sentences, and is not a copy of the face.\n"
    "9. On a hook slide the exact hook line appears once and is not reworded.\n"
    "10. The words fit the deck facts and the slide plan. Only a price or offer name given in the facts may appear.\n\n"
    "ANSWER SHAPE\n"
    "Answer with one JSON object only: {\"passed\": true, \"problems\": []} when the slide passes. When it fails, set "
    "passed to false and put one plain sentence for each problem in problems. Each sentence says what is wrong and "
    "what to change. No notes before or after the JSON."
)


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """One copy unit and one check unit per slide in the plan. Nothing to copy when the deck is not asked."""
    if "deck" not in (asked or ()):
        return []
    outline_path = Path(run_dir) / "plan" / "outline.json"
    try:
        outline = json.loads(outline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("the plan outline is not readable yet") from exc
    if not isinstance(outline, Mapping):
        raise ValueError("the plan outline is not in the shape the copy lane knows")
    numbers = sorted(_slides_by_number(outline))
    out: List[Unit] = []
    for number in numbers:
        out.append(Unit("copy/slide-%03d" % number, "deck", "bulk",
                        "copy/slide-%03d.json" % number, write_copy,
                        needs=("plan/outline", "plan/offer")))
    for number in numbers:
        out.append(Unit("copy_check/slide-%03d" % number, "deck", "check",
                        "checks/copy-slide-%03d.json" % number, check_copy,
                        needs=("copy/slide-%03d" % number,)))
    return out


def write_copy(given):
    """Bulk writer: write the words for this one slide from its small pack."""
    root = Path(given.run_dir)
    number = _slide_number(given.unit.name)
    outline = _load_outline(_outline_path(given))
    slides = _slides_by_number(outline)
    slide = slides.get(number)
    if slide is None:
        _fail("I could not find this slide in the plan. I will try again.")
    if given.writer is None:
        _fail("The writing service is not ready for the slide words. I will try again.")
    offer = _read_json_obj(root / "plan" / "offer.json")
    facts = _run_facts(root, outline)
    shared = _shared_style(outline, offer, facts)
    own = _slide_task(outline, slide, slides, given.last_reason, number)
    answer = given.writer.write(shared, own)
    text = getattr(answer, "text", "") or ""
    try:
        data = _parse_json_object(text)
    except (TypeError, ValueError) as exc:
        _fail("The slide words came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, text[:160]))
    revision = _next_revision(root, given.unit.makes, given.last_reason)
    doc = _build_copy_doc(number, slide, data, revision)
    return given.save(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def check_copy(given):
    """Check unit: a different-family model judges the slide's words and sends back only that slide if they fail."""
    root = Path(given.run_dir)
    number = _slide_number(given.unit.name)
    copy_path = _copy_path(given, number)
    copy_doc = _read_json_obj(copy_path)
    if not copy_doc:
        _fail("I could not read this slide's words to check them. I will try again.")
    if copy_doc.get("slide") != number:
        _fail("The slide words do not match this slide number. I will try again.")
    info = _family_info(given)
    if info["same_family"] and not info["receipt_line"]:
        _fail("The checker and the writer came from the same model family, so this check cannot count. "
              "I will try again.", detail="checker=%s writer=%s" % (info["checker_family"], info["writer_family"]))
    if _accepted_by_person(given.answer):
        return _save_check(given, number, [], info, accepted=True)
    if given.writer is None:
        _fail("The writing service is not ready for the check. I will try again.")
    outline = _load_outline(root / "plan" / "outline.json")
    slides = _slides_by_number(outline)
    slide = slides.get(number, {})
    offer = _read_json_obj(root / "plan" / "offer.json")
    facts = _run_facts(root, outline)
    shared = _check_shared(outline, offer, facts)
    own = _check_task(outline, slide, slides, copy_doc, number)
    answer = given.writer.write(shared, own)
    text = getattr(answer, "text", "") or ""
    try:
        data = _parse_json_object(text)
    except (TypeError, ValueError) as exc:
        _fail("The check answer came back in a shape I could not read. I will try again.",
              detail="%s: %s" % (type(exc).__name__, text[:160]))
    passed = data.get("passed")
    problems = _problem_list(data.get("problems"))
    if passed is True:
        return _save_check(given, number, [], info)
    if passed is not False:
        _fail("The check answer did not say whether the slide passed. I will try again.")
    reason = _problem_reason(problems)
    detail = "; ".join(problems)[:700]
    revision = copy_doc.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool):
        revision = 0
    if revision < MAX_REWRITES:
        raise UnitFailed(Failed(reason, detail=detail or "check failed", redo="copy/slide-%03d" % number))
    _fail(reason, detail=detail or "check failed")


# --------------------------------------------------------------------------------------------------
# the small pack: shared style block first, then only this slide and its two neighbours
# --------------------------------------------------------------------------------------------------

def _shared_style(outline, offer, facts):
    return COPY_RULES + "\n\n" + _deck_facts(outline, offer, facts)


def _check_shared(outline, offer, facts):
    return CHECK_RULES + "\n\n" + _deck_facts(outline, offer, facts)


def _slide_task(outline, slide, slides, last_reason, number):
    lines = [
        "Write the words for slide %d of %d." % (number, len(slides)),
        "THE JOB OF THIS SLIDE",
        "- Number: %d" % number,
        "- Title: %s" % (_clip(slide.get("title"), 140) or "Slide %d" % number),
        "- Part: %s" % (_clip(slide.get("phase"), 60) or "main"),
        "- Purpose: %s" % (_clip(slide.get("purpose") or slide.get("body"), 360) or "Teach this slide's one idea."),
    ]
    tags = _clean_list(slide.get("tags"))
    if tags:
        lines.append("- Marks: %s" % _clip(", ".join(tags), 180))
    hook = _hook_for(slide, outline)
    if hook:
        lines.append("- Hook line for this slide (exact words, once): %s" % hook)
    if last_reason:
        lines.append("- A check sent this slide back. Fix this in your answer: %s" % _clip(last_reason, 500))
    prev_slide, next_slide = slides.get(number - 1), slides.get(number + 1)
    lines.append("- Previous slide, for connection only: %s" % _neighbour_line(prev_slide, "none, this is the first slide"))
    lines.append("- Next slide, for connection only: %s" % _neighbour_line(next_slide, "none, this is the last slide"))
    content = _clip_block("\n".join(lines), _PACK_CHARS)
    return content + (
        "\nAnswer with one JSON object only, keys headline, subhead, supporting, presenter_note. "
        "Write this slide's words and nothing else."
    )


def _check_task(outline, slide, slides, copy_doc, number):
    lines = [
        "Check the words for slide %d of %d." % (number, len(slides)),
        "THE JOB OF THIS SLIDE",
        "- Number: %d" % number,
        "- Title: %s" % (_clip(slide.get("title"), 140) or "Slide %d" % number),
        "- Part: %s" % (_clip(slide.get("phase"), 60) or "main"),
        "- Purpose: %s" % (_clip(slide.get("purpose") or slide.get("body"), 360) or "Teach this slide's one idea."),
    ]
    tags = _clean_list(slide.get("tags"))
    if tags:
        lines.append("- Marks: %s" % _clip(", ".join(tags), 180))
    hook = _hook_for(slide, outline) if slide else ""
    if hook:
        lines.append("- Hook line for this slide (must appear exact, once): %s" % hook)
    lines.append("THE WORDS TO CHECK")
    lines.append(json.dumps(copy_doc, ensure_ascii=False, sort_keys=True))
    prev_slide, next_slide = slides.get(number - 1), slides.get(number + 1)
    lines.append("- Previous slide, for connection only: %s" % _neighbour_line(prev_slide, "none"))
    lines.append("- Next slide, for connection only: %s" % _neighbour_line(next_slide, "none"))
    content = _clip_block("\n".join(lines), _PACK_CHARS)
    return content + (
        "\nAnswer with one JSON object only: {\"passed\": true, \"problems\": []} or "
        "{\"passed\": false, \"problems\": [\"plain sentence\"]}."
    )


def _neighbour_line(slide, empty_text):
    if not isinstance(slide, Mapping):
        return empty_text
    title = _clip(slide.get("title"), 110) or "untitled"
    purpose = _clip(slide.get("purpose") or slide.get("body"), 80)
    line = "slide %s, %s" % (_int_slide(slide), title)
    return line + (" - " + purpose if purpose else "")


def _deck_facts(outline, offer, facts):
    lines = ["DECK FACTS AND STYLE"]

    def add(label, value, limit=300):
        text = _clip(value, limit)
        if text:
            lines.append("%s: %s" % (label, text))

    add("Title", outline.get("title") or facts.get("title"), 160)
    add("Kind", outline.get("deck_type"), 80)
    add("Frame", outline.get("signature_frame"), 40)
    add("Audience", facts.get("audience"), 240)
    add("Goal", facts.get("goal"), 200)
    add("Tone and style", facts.get("tone"), 180)
    hooks = outline.get("hook_package") if isinstance(outline.get("hook_package"), Mapping) else {}
    add("Main line, exact on hook slides", hooks.get("central_hook"), 240)
    phases = outline.get("phases") if isinstance(outline.get("phases"), list) else []
    section_hooks = hooks.get("section_hooks") if isinstance(hooks.get("section_hooks"), list) else []
    if section_hooks:
        parts = []
        for index, line in enumerate(section_hooks[:8]):
            phase = phases[index] if index < len(phases) and isinstance(phases[index], Mapping) else {}
            name = _clip(phase.get("name") or phase.get("id") or ("Part %d" % (index + 1)), 60)
            parts.append("%s: %s" % (name, _clip(line, 180)))
        add("Part lines, exact on hook slides", " | ".join(parts), 1900)
    offer_map = offer.get("offer") if isinstance(offer.get("offer"), Mapping) else (offer if isinstance(offer, Mapping) else {})
    if offer_map:
        add("Offer name", offer_map.get("name"), 120)
        add("Offer price, use this exact price or none", offer_map.get("price"), 40)
        add("Offer promise", offer_map.get("promise"), 200)
        add("What the buyer gets", _join_list(offer_map.get("what_you_get"), 4, 80), 340)
        add("Proof you may use", _join_list(offer_map.get("proof"), 4, 100), 420)
        add("Guarantee", offer_map.get("guarantee"), 150)
        add("True scarcity", offer_map.get("honest_scarcity"), 120)
        add("Close", offer_map.get("close"), 150)
        add("Call to action", offer.get("call_to_action") if isinstance(offer, Mapping) else "", 120)
    steps = outline.get("teaching_steps")
    if isinstance(steps, list) and steps:
        add("Teaching steps", " | ".join(_clip(step, 60) for step in steps[:8]), 520)
    research = outline.get("research") if isinstance(outline.get("research"), Mapping) else {}
    add("Research points", _join_list(research.get("key_points"), 3, 90), 290)
    add("Audience pains", _join_list(research.get("audience_pains"), 2, 90), 200)
    add("Proof from research", _join_list(research.get("proof"), 3, 90), 300)
    return _clip_block("\n".join(lines), _BRIEF_CHARS)


def _run_facts(root, outline):
    intake = _read_json_obj(root / "plan" / "intake.json")
    sp_intake = _read_json_obj(root / "plan" / "sp_intake.json")
    answers = sp_intake.get("answers") if isinstance(sp_intake.get("answers"), Mapping) else {}

    def first(*keys):
        for source in (intake, answers, outline):
            if isinstance(source, Mapping):
                for key in keys:
                    value = source.get(key)
                    if value not in (None, "", []):
                        return value
        return None

    return {
        "title": _clean(first("title")) or "Your presentation",
        "audience": _text_for_prompt(first("audience", "who_for", "target_audience") or answers.get("q3")),
        "goal": _text_for_prompt(first("goal", "cta_action", "objective")),
        "tone": _text_for_prompt(first("tone", "brand_tone", "voice", "style") or answers.get("q8")),
    }


# --------------------------------------------------------------------------------------------------
# the checker's family rule (02 R24): a different family checks than wrote, with one named exception
# --------------------------------------------------------------------------------------------------

def _family_info(given):
    """Who wrote and who checks, from the writer client when there is one. Never prints a key."""
    info = {"checker_family": "", "writer_family": "", "receipt_line": "", "same_family": False}
    client = _writer_client(given.writer)
    if client is None:
        return info
    try:
        picks = client.picks()
    except Exception:  # noqa: BLE001 -- a writer call below reports the model-list trouble in its own words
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
    """The writer client behind `given.writer`, unwrapping the runner's sign-of-life wrapper when present."""
    seen = set()
    obj = writer
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        client = getattr(obj, "client", None)
        if client is not None and callable(getattr(client, "picks", None)):
            return client
        obj = getattr(obj, "_inner", None)
    return None


def _accepted_by_person(answer):
    """True only when the person kept the slide as it is (Use this version). The timer's pick is not a yes to spend."""
    if answer is None:
        return False
    raw = answer
    if isinstance(answer, Mapping):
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
    if not isinstance(raw, str):
        return False
    return raw.strip().lower() in ("use this version", "use this one")


def _save_check(given, number, problems, info, accepted=False):
    doc = {
        "slide": number,
        "passed": True,
        "problems": list(problems),
        "checker_family": info["checker_family"],
        "writer_family": info["writer_family"],
        "receipt_line": info["receipt_line"],
    }
    if accepted:
        doc["accepted_by_person"] = True
    return given.save(json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _problem_reason(problems):
    cleaned = [text for text in (_plain_words(problem) for problem in problems[:3]) if text]
    if not cleaned:
        return "The words on this slide need one more pass. I will try again."
    text = _clip("; ".join(cleaned), 480)
    if not text.endswith((".", "!", "?")):
        text += "."
    return "The words on this slide need one more pass. %s I will try again." % text


def _plain_words(value):
    """Keep the checker's words plain: no links, rule codes or paths reach the person."""
    text = _clean(value)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\b(?:AF|SP|AT|P\d|R\d|U\d)[A-Za-z0-9-]*\b", " ", text)
    text = re.sub(r"\S*(?:/|\\)\S*", " ", text)
    return " ".join(text.split())


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

def _fail(reason, detail=""):
    raise UnitFailed(Failed(reason, detail=detail))


def _slide_number(name):
    match = re.search(r"^(?:copy_check|copy)/slide-(\d+)$", str(name))
    if not match:
        _fail("I could not tell which slide this work is for. I will try again.")
    return int(match.group(1))


def _outline_path(given):
    inputs = getattr(given, "inputs", None) or {}
    path = inputs.get("plan/outline") if isinstance(inputs, Mapping) else None
    return Path(path) if path is not None else Path(given.run_dir) / "plan" / "outline.json"


def _copy_path(given, number):
    inputs = getattr(given, "inputs", None) or {}
    path = inputs.get("copy/slide-%03d" % number) if isinstance(inputs, Mapping) else None
    return Path(path) if path is not None else Path(given.run_dir) / "copy" / ("slide-%03d.json" % number)


def _load_outline(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _fail("I could not read the plan for this presentation. I will try again.", detail=type(exc).__name__)
    if not isinstance(data, Mapping) or not isinstance(data.get("slides"), list) or not data["slides"]:
        _fail("The plan does not list any slides. I will try again.")
    return data


def _slides_by_number(outline):
    out: Dict[int, Mapping[str, Any]] = {}
    for index, item in enumerate(outline.get("slides") or (), start=1):
        if not isinstance(item, Mapping):
            continue
        out.setdefault(_int_slide(item, index), item)
    return out


def _int_slide(item, default=0):
    raw = item.get("slide") if isinstance(item, Mapping) else None
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return default


def _hook_for(slide, outline):
    tags = set(_clean_list(slide.get("tags")))
    hooks = outline.get("hook_package") if isinstance(outline.get("hook_package"), Mapping) else {}
    if "CENTRAL-HOOK" in tags:
        return _clip(hooks.get("central_hook"), 260)
    if "SECTION-HOOK" in tags:
        phases = outline.get("phases") if isinstance(outline.get("phases"), list) else []
        lines = hooks.get("section_hooks") if isinstance(hooks.get("section_hooks"), list) else []
        for index, phase in enumerate(phases):
            if isinstance(phase, Mapping) and phase.get("id") == slide.get("phase") and index < len(lines):
                return _clip(lines[index], 260)
        return ""
    if "HOOK" in tags:
        return _clip(hooks.get("central_hook"), 260)
    return ""


def _build_copy_doc(number, slide, data, revision):
    headline = _clean(data.get("headline"))
    if not headline:
        _fail("The slide words came back without a headline. I will try again.")
    note = _clean(data.get("presenter_note") or data.get("presenterNote"))
    if not note:
        _fail("The slide words came back without a presenter note. I will try again.")
    subhead = _clean(data.get("subhead"))
    supporting = _supporting(data.get("supporting"))
    on_slide = [headline]
    if subhead:
        on_slide.append(subhead)
    on_slide.extend(supporting)
    return {
        "slide": number,
        "phase": _clip(slide.get("phase"), 60),
        "title": _clip(slide.get("title"), 200),
        "headline": headline,
        "subhead": subhead,
        "supporting": supporting,
        "presenter_note": note,
        "on_slide_words": on_slide,
        "revision": revision,
    }


def _supporting(value):
    if isinstance(value, str):
        text = _clean(value)
        return [] if text.lower() in ("", "none", "n/a", "no") else [text]
    if isinstance(value, (list, tuple)):
        return [text for text in (_clean(item) for item in value) if text]
    return []


def _next_revision(root, makes, last_reason):
    if not last_reason:
        return 0
    old = _read_json_obj(Path(root) / makes)
    old_revision = old.get("revision")
    if isinstance(old_revision, int) and not isinstance(old_revision, bool) and old_revision >= 0:
        return old_revision + 1
    return 1


def _problem_list(value):
    if isinstance(value, str):
        return [_clip(value, 300)] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [text for text in (_clip(item, 300) for item in value) if text][:6]
    return []


def _read_json_obj(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _parse_json_object(text):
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


def _clean(value):
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(part for part in (_clean(item) for item in value) if part).strip()
    return ""


def _clean_list(value):
    if isinstance(value, str):
        return [part for part in (_clean(piece) for piece in value.split(",")) if part]
    if isinstance(value, (list, tuple)):
        return [text for text in (_clean(item) for item in value) if text]
    return []


def _join_list(value, count, size):
    items = _clean_list(value)[:count]
    return " | ".join(_clip(item, size) for item in items)


def _text_for_prompt(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(part for part in (_clean(item) for item in value) if part)
    if isinstance(value, Mapping):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return _clean(value)


def _clip(value, chars):
    text = _clean(value)
    return text[:chars] if len(text) > chars else text


def _clip_block(text, chars):
    return text[:chars] if len(text) > chars else text
