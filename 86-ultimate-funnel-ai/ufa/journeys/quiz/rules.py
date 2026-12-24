"""Pure rules of F63 - the quiz that picks the page.

An answer adds to one audience the owner confirmed in F61 (the campaign's page plan); the highest
total decides. A tie for the highest total, or no answer at all, takes the default page. Every
answer maps to one approved audience tag, and every result has a reachable link on that page's own
Convert & Flow address: aud=<tag>&pick=1 for an audience, the default page's own address for the
default (F21 rule 7). An unmapped answer, a question about a protected trait, a question that asks
for contact details, or a result with no reachable page address refuses the build.

Nothing here reads, writes or sends; the page's own script follows the same adding-up and tie rule.
"""
from __future__ import annotations

import hashlib
import itertools
import re
from urllib.parse import urlsplit, urlunsplit

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

QUIZ_PAGE_KEY = "quiz-page"  # a hyphen: no audience page key made by F61 (underscores only) can be it
VERSION = "A"
TIE_RULE = "highest_total_else_default"
DEFAULT_KEY = "default"
DEFAULT_TITLE = "Which page is right for you?"
RESULT_BUTTON = "Continue"
OPTIONAL_SKIP_LABEL = "Skip this question"
MAX_QUESTIONS = 300
MAX_OPTIONS = 8
MAX_PATHS = 4096
CONTACT_FIELD = {"key": "aud", "label": "Audience tag", "type": "hidden"}

# A question or an answer about a person's protected trait is refused: an answer chooses a page
# and is kept for the owner's own record, nothing more.
PROTECTED_TRAITS = (
    ("age", r"\b(?:how old|your age|what is your age|age|aged|years old|under \d+|over \d+|teen\w*|seniors?)\b"),
    ("gender or sex", r"\b(?:gender|sex|male|female|woman|women|man|men|non-?binary|transgender)\b"),
    ("race or ethnicity",
     r"\b(?:race|racial|ethnicity|ethnic|hispanic|latino|latinx|asian|indigenous|native american|pacific islander)\b"),
    ("religion", r"\b(?:religion|religious|christian|muslim|jewish|catholic|hindu|buddhist|atheist)\b"),
    ("disability or health",
     r"\b(?:disability|disabled|handicap\w*|medical condition|health condition|mental health|chronic illness|"
     r"diagnosis|pregnan\w*)\b"),
    ("sexual orientation", r"\b(?:sexual orientation|lgbtq?|gay|lesbian|bisexual|heterosexual)\b"),
    ("national origin", r"\b(?:nationality|national origin|citizenship|country of origin|immigrant)\b"),
    ("marital or family status",
     r"\b(?:(?:un)?married|marital status|divorced|widowed|single parent|do you have (?:any )?(?:children|kids)|"
     r"have children)\b"),
    ("military status", r"\b(?:veteran|military service|armed forces)\b"),
    ("genetic information", r"\b(?:genetic information|genetic test|dna)\b"),
)
CONTACT_ASK = re.compile(
    r"\b(?:e-?mail|phone|telephone|mobile number|whatsapp|home address|mailing address|postal address|"
    r"your (?:first|last|full|real)?\s?name|first name|last name|full name|contact (?:details|info|information|number))\b",
    re.I)
_LETTERS = "abcdefgh"


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def line_problem(value):
    """Why `value` is not one plain line of at most 300 characters, or None."""
    found = validate.problems(value, {"$ref": "#/$defs/line"}, "common.json")
    return "; ".join(str(p.message) for p in found) if found else None


def line(text, limit=300):
    return " ".join(str(text).split())[:limit]


def protected_trait_hit(text):
    """The protected trait a question or an answer names, or None."""
    if not isinstance(text, str):
        return None
    for name, pattern in PROTECTED_TRAITS:
        if re.search(pattern, text, re.I):
            return name
    return None


def contact_ask_hit(text):
    """True when the words ask for contact details, which belong in the form step alone."""
    return isinstance(text, str) and bool(CONTACT_ASK.search(text))


def _option_id(number, place):
    suffix = _LETTERS[place - 1] if 1 <= place <= len(_LETTERS) else str(place)
    return f"q{number}{suffix}"


def question_problems(questions, approved_tags):
    """(normalized_questions, problems): check and name every question and answer, or say why not."""
    if not isinstance(questions, (list, tuple)) or not questions:
        return None, ["a quiz needs at least one question"]
    if len(questions) > MAX_QUESTIONS:
        return None, [f"a quiz carries at most {MAX_QUESTIONS} questions, not {len(questions)}"]
    approved = set(approved_tags) if isinstance(approved_tags, (list, tuple, set)) else set()
    normalized, problems = [], []
    for number, raw in enumerate(questions, 1):
        if not isinstance(raw, dict):
            problems.append(f"question {number} must be an object")
            continue
        extra = sorted(set(raw) - {"question", "required", "options"})
        if extra:
            problems.append(f"question {number} carries fields this feature does not take: {', '.join(extra)}")
        text = raw.get("question")
        bad = line_problem(text)
        if bad:
            problems.append(f"question {number} text: {bad}")
        text = line(text) if isinstance(text, str) else ""
        trait = protected_trait_hit(text)
        if trait:
            problems.append(f"question {number} asks about a protected trait ({trait}); a quiz never asks about one")
        if contact_ask_hit(text):
            problems.append(f"question {number} asks for contact details; contact details are asked once, in the form step")
        required = raw.get("required", True)
        if not isinstance(required, bool):
            problems.append(f"question {number}: required must be true or false")
            required = True
        options = raw.get("options")
        if not isinstance(options, list) or not options:
            problems.append(f"question {number} needs at least one answer")
            normalized.append({"id": f"q{number}", "question": text, "required": required, "options": []})
            continue
        if len(options) > MAX_OPTIONS:
            problems.append(f"question {number} offers {len(options)} answers; at most {MAX_OPTIONS} are taken")
        clean = []
        for place, option in enumerate(options, 1):
            if not isinstance(option, dict):
                problems.append(f"answer {place} of question {number} must be an object")
                continue
            extra = sorted(set(option) - {"label", "tag"})
            if extra:
                problems.append(f"answer {place} of question {number} carries fields this feature does not take: "
                                + ", ".join(extra))
            label = option.get("label")
            bad = line_problem(label)
            if bad:
                problems.append(f"answer {place} of question {number} label: {bad}")
            label = line(label) if isinstance(label, str) else ""
            trait = protected_trait_hit(label)
            if trait:
                problems.append(f"answer {place} of question {number} is about a protected trait ({trait}); "
                                "a quiz never asks about one")
            if contact_ask_hit(label):
                problems.append(f"answer {place} of question {number} carries contact details; "
                                "contact details are asked once, in the form step")
            tag = option.get("tag")
            if not isinstance(tag, str) or not tag.strip():
                problems.append(f"answer {place} of question {number} is not mapped to an audience")
                tag = None
            elif tag not in approved:
                problems.append(f"answer {place} of question {number} names the tag {tag!r}, "
                                "which is not an approved audience of this campaign")
            clean.append({"id": _option_id(number, place), "label": label, "tag": tag})
        normalized.append({"id": f"q{number}", "question": text, "required": required, "options": clean})
    return normalized, problems


def path_count(questions):
    """How many answer paths the quiz has: one option per required question, an optional skip too."""
    total = 1
    for question in questions:
        total *= len(question["options"]) + (0 if question["required"] else 1)
    return total


def answer_paths(questions):
    """Every answer path, each a list of option ids (None where an optional question is skipped)."""
    choices = []
    for question in questions:
        ids = [option["id"] for option in question["options"]]
        choices.append(ids if question["required"] else [None] + ids)
    return [list(path) for path in itertools.product(*choices)]


def _clean_base(address, what):
    if not isinstance(address, str) or validate.problems(address, {"$ref": "#/$defs/https_url"}, "common.json"):
        raise Refusal(f"{what} is unreachable: it has no plain https page address")
    parts = urlsplit(address)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise Refusal(f"{what} carries a personal detail in its address")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def _tagged(base, tag):
    return f"{base}?aud={tag}&pick=1"


def build_links(plan):
    """(audience rows, default row, {key: link}, approved tags in the owner's order) from F61's plan.

    Every approved audience and the default page must have their own reachable https address, or the
    build is refused: a result that leads nowhere is not built.
    """
    if not isinstance(plan, dict):
        raise Refusal("the page plan is not readable")
    audiences = plan.get("audiences")
    if not isinstance(audiences, list) or not audiences:
        raise Refusal("the page plan keeps no audience, so there is nothing for the quiz to choose between")
    destination = plan.get("destination") if isinstance(plan.get("destination"), dict) else {}
    approved = destination.get("approved_tags")
    if not isinstance(approved, list) or not approved:
        raise Refusal("the page plan names no approved audience tag")
    if any(not isinstance(tag, str) or validate.problems(tag, {"$ref": "#/$defs/tag"}, "common.json")
           for tag in approved):
        raise Refusal("the page plan's approved audience tags are not valid tags")
    tags = [audience.get("tag") if isinstance(audience, dict) else None for audience in audiences]
    if any(not isinstance(tag, str) for tag in tags) or len(set(tags)) != len(tags) or set(tags) != set(approved):
        raise Refusal("the page plan's audiences and approved tags disagree; the quiz is refused")
    audience_rows, links = [], {}
    for audience in audiences:
        tag = audience["tag"]
        name = line(audience.get("name") or audience.get("page_key") or tag)
        base = _clean_base(audience.get("page_address"), f"the result for {tag!r}")
        link = _tagged(base, tag)
        links[tag] = link
        audience_rows.append({"tag": tag, "name": name, "page_key": audience.get("page_key"), "link": link})
    default_page = plan.get("default_page") if isinstance(plan.get("default_page"), dict) else {}
    default_link = _clean_base(default_page.get("address"), "the default result")
    default_row = {"page_key": default_page.get("page_key") or "main", "link": default_link}
    links[DEFAULT_KEY] = default_link
    return {"audiences": audience_rows, "default": default_row, "links": links, "order": list(tags)}


def data_table(questions, links_info):
    """The plain answer-to-audience table the page's own script reads beside its adding-up script."""
    links = {key: links_info["links"][key] for key in [*links_info["order"], DEFAULT_KEY]}
    return {
        "schema": "ufa-quiz-data/v1", "tie_rule": TIE_RULE, "default_key": DEFAULT_KEY,
        "order": list(links_info["order"]), "links": links,
        "questions": [{"id": q["id"], "required": q["required"],
                       "options": [{"id": o["id"], "tag": o["tag"]} for o in q["options"]]}
                      for q in questions],
    }


def resolve_result(table, answers):
    """The one result key for one answer path: an approved audience tag, or the default.

    The same adding-up and tie rule as the page's own script: the highest total wins; a tie for the
    highest total, or no answer at all, takes the default page.
    """
    if (not isinstance(table, dict) or not isinstance(table.get("questions"), list)
            or not isinstance(table.get("order"), list) or not isinstance(table.get("links"), dict)):
        raise Refusal("the quiz answer table is not readable")
    questions, order = table["questions"], table["order"]
    default_key = table.get("default_key") or DEFAULT_KEY
    if not isinstance(answers, (list, tuple)) or len(answers) != len(questions):
        given = len(answers) if isinstance(answers, (list, tuple)) else "no"
        raise Refusal(f"this answer path has {given} answers for {len(questions)} questions")
    totals = {}
    for number, (question, answer) in enumerate(zip(questions, answers), 1):
        if answer is None:
            if question.get("required", True):
                raise Refusal(f"question {number} needs an answer and none was given")
            continue
        option = next((item for item in question.get("options") or []
                       if isinstance(item, dict) and item.get("id") == answer), None)
        if option is None:
            raise Refusal(f"the answer {answer!r} is not an answer of question {number}")
        tag = option.get("tag")
        if tag not in order:
            raise Refusal(f"the answer {answer!r} is not mapped to an approved audience")
        totals[tag] = totals.get(tag, 0) + 1
    best = max([totals.get(tag, 0) for tag in order] or [0])
    winners = [tag for tag in order if totals.get(tag, 0) == best and best > 0]
    return winners[0] if len(winners) == 1 else default_key


def resolve_link(table, answers):
    """(result key, result link) for one answer path; the link must exist."""
    key = resolve_result(table, answers)
    links = table.get("links") if isinstance(table, dict) else None
    if not isinstance(links, dict) or key not in links:
        raise Refusal(f"the quiz result {key!r} has no reachable link")
    return key, links[key]


def path_table(questions, table):
    """The owner's own record of the quiz: every answer path and the one result it ends at."""
    rows = []
    for path in answer_paths(questions):
        rows.append({"answers": list(path), "result": resolve_result(table, path)})
    return rows


def request_digest(client_id, run_id, plan_record, table, questions, title, intro, brand):
    """One digest for one quiz request: the same request returns the record already built."""
    plan_body = plan_record.get("body") if isinstance(plan_record, dict) else {}
    payload = {
        "client_id": client_id, "run_id": run_id,
        "plan_record": {"record_id": plan_record.get("record_id"), "revision": plan_record.get("revision")},
        "plan_destination": plan_body.get("destination"),
        "title": title, "intro": intro, "questions": questions, "table": table, "brand": brand,
    }
    return hashlib.sha256(records.canonical(payload).encode("utf-8")).hexdigest()


def contact_step():
    """The form step that asks contact details once, on the page the person lands on (F27/F24)."""
    return {
        "asked_once": True, "step": "form", "owner": "F27", "fields_through": "F24",
        "where": "the form on the page the person lands on",
        "form_fields": [dict(CONTACT_FIELD)],
        "tag_field": {"key": "aud", "custom_field": "zhc_aud", "type": "hidden", "query_key": "aud",
                      "scope": "contact"},
        "note": ("The quiz asks no contact details. The landing page's own Convert & Flow form asks once, and "
                 "the chosen tag is saved on the contact in one custom field (zhc_aud) through F24 so later "
                 "email and text links can carry it."),
    }
