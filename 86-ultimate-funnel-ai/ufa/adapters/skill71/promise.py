"""F22-A1: check that a page's CTA, terms, image, form, voice alternatives and proof match its promise.

Every check compares the built page and its stored revision with what the engine already holds: the
ad match brief (F62), the confirmed offer record (F06), the Destination (F21) and, when Skill 71
wrote one, the run's conversion plan (D08). A page the check refuses is never reported finished.

* voice alternatives: the page's alternative ways of answering - the plain choice links of the
  question block (F61). Each must be an https link carrying the approved audience tag (aud) and the
  own-answer mark (pick=1); a page without a question block has none to check.
"""
from __future__ import annotations

import re
from html import unescape
from urllib.parse import parse_qs, urlparse

from .asking import visible_text
from .writing import NO_PROOF, _design

PLAIN_QUOTES = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")
TAG_RE = re.compile(r"<[^>]+>")
CTA_RE = re.compile(
    r"<(a|button)\b([^>]*\bclass\s*=\s*[\"'][^\"']*\bsl-cta\b[^\"']*[\"'][^>]*)>(.*?)</\1\s*>", re.I | re.S)
FIRST_SECTION_RE = re.compile(r"<section\b[^>]*\bdata-section\s*=\s*[\"'](\d[^\"']*)[\"'][^>]*>", re.I)
QUESTION_RE = re.compile(
    r"<section\b[^>]*\bdata-block\s*=\s*[\"']question-block[\"'][^>]*>(.*?)</section>", re.I | re.S)
ANCHOR_RE = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.I | re.S)
HREF_RE = re.compile(r"\bhref\s*=\s*[\"']([^\"']*)[\"']", re.I)
PROOF_STRIP_RE = re.compile(r"\bdata-block\s*=\s*[\"']proof-strip[\"']", re.I)


def _fold(text):
    return " ".join(str(text or "").replace("’", "'").replace("‘", "'").split()).casefold()


def ad_promise(brief):
    """The ad's promise as Skill 71's conversion_plan.py spells it: plain quotes, single spaces. None without one."""
    said = (brief or {}).get("promise")
    return (" ".join(said.translate(PLAIN_QUOTES).split()) or None) if isinstance(said, str) else None


def words(text):
    return re.findall(r"[^\W_]+", _fold(text))


def contains_words(haystack, needle):
    """True when every word of `needle` stands in `haystack`, in order, word for word."""
    wanted = words(needle)
    if not wanted:
        return False
    return (" " + " ".join(wanted) + " ") in (" " + " ".join(words(haystack)) + " ")


def cta_labels(html):
    return [" ".join(TAG_RE.sub(" ", m.group(3)).split()) for m in CTA_RE.finditer(html)]


def first_section_text(html):
    """The visible words of the page's first numbered section, or None when there is none."""
    first = FIRST_SECTION_RE.search(html)
    if first is None:
        return None
    depth = 1
    for tag in re.finditer(r"<(/?)section\b[^>]*>", html[first.end():], re.I):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            end = first.end() + tag.end()
            return visible_text(html[first.start():end])
    return None


def has_form(html):
    return bool(re.search(r"<form\b", html, re.I)) or "data-sl-popup-open" in html


def question_links(html):
    """(label, href) of every choice link of the page's question block, [] when it has none."""
    block = QUESTION_RE.search(html)
    if block is None:
        return []
    links = []
    for anchor in ANCHOR_RE.finditer(block.group(1)):
        href = HREF_RE.search(anchor.group(1))
        label = " ".join(TAG_RE.sub(" ", anchor.group(2)).split())
        links.append((label, unescape(href.group(1)) if href else ""))
    return links


def offer_terms(brief, offer):
    # The offer record holds None when the owner said there are none; its facts keep the owner's word "none".
    terms = (brief or {}).get("terms") or (offer or {}).get("terms")
    return terms if isinstance(terms, str) and terms.strip() else None


def confirmed_proof(offer):
    """The confirmed proof facts a stored offer holds. "None yet", which the question itself offers, is no proof."""
    return [f for f in ((offer or {}).get("facts") or []) if isinstance(f, dict) and f.get("state") == "confirmed"
            and re.search(r"proof|testimonial|credential", str(f.get("name", "")), re.I)
            and " ".join(words(f.get("value"))) not in NO_PROOF]


def check(html, body, brief=None, offer=None, destination=None, plan=None, proof_confirmed=False):
    """Every way the page fails to match its promise, by name; [] means it matches.

    proof_confirmed tells the check that the run holds confirmed proof without handing over the offer's
    words; a page that is not the landing page is told only this (F22FU5-A1)."""
    brief, offer, plan = brief or {}, offer or {}, plan or {}
    problems = []
    text = visible_text(html)

    # -- the promise itself: word for word in the first section --
    promise = brief.get("promise")
    if isinstance(promise, str) and promise.strip():
        opening = first_section_text(html)
        where = opening if opening is not None else text
        if not contains_words(where, promise):
            problems.append(f"promise: the ad's promise {promise!r} is not in the page's first section word for word")

    # -- CTA --
    labels = cta_labels(html)
    planned = plan.get("buttons") if isinstance(plan.get("buttons"), list) else []
    expected = [b.get("label") for b in planned if isinstance(b, dict) and b.get("label")]
    if not expected and offer.get("primary_action"):
        expected = [offer["primary_action"]]
    if not labels:
        problems.append("CTA: the page carries no call to action (no sl-cta element)")
    else:
        for want in expected:
            if not any(_fold(label) == _fold(want) for label in labels):
                problems.append(f"CTA: no button reads {want!r}, the promise's action; the page's buttons read "
                                + ", ".join(repr(label) for label in labels))
        design = _design()
        check_address = getattr(getattr(design, "cp", None), "is_test_address", None)
        for anchor in CTA_RE.finditer(html):
            if anchor.group(1).lower() != "a":
                continue
            found = HREF_RE.search(anchor.group(2))
            href = unescape(found.group(1)).strip() if found else ""
            bad = check_address(href) if check_address else (not href or href == "#")
            if bad:
                label = " ".join(TAG_RE.sub(" ", anchor.group(3)).split())
                problems.append(f"CTA: the button {label!r} points at a test or empty address ({href!r}); a finished page needs its real address")

    # -- terms --
    terms = offer_terms(brief, offer)
    if terms and not contains_words(text, terms):
        problems.append(f"terms: the offer's terms {terms!r} are not on the page")

    # -- image --
    picture = brief.get("image")
    if isinstance(picture, dict) and picture:
        address, file_name = picture.get("address"), picture.get("file")
        if not ((address and address in html) or (file_name and file_name in html)):
            problems.append(f"image: the ad's picture {address or file_name!r} is not on the page")

    # -- form --
    form_id = body.get("form_id")
    if form_id and form_id not in html:
        problems.append(f"form: the page does not carry the form {form_id!r} the build was given")
    if brief.get("destination_kind") == "lead_form" and not has_form(html):
        problems.append("form: the ad leads to a lead form and the page carries no form")
    action = plan.get("action") if isinstance(plan.get("action"), dict) else {}
    if action.get("type") == "form" and action.get("target") and action["target"] not in html:
        problems.append(f"form: the page does not carry the form {action['target']!r} the plan names")
    needed = (plan.get("form") or {}).get("fields") if isinstance(plan.get("form"), dict) else None
    for field in needed or []:
        if not re.search(r"\b(?:name|id)\s*=\s*[\"']?" + re.escape(str(field)) + r"\b", html, re.I):
            problems.append(f"form: the form does not carry the field {field!r} the plan needs")

    # -- voice alternatives: the plain choice links of the question block --
    links = question_links(html)
    if links or QUESTION_RE.search(html):
        approved = set(destination.get("approved_tags") or []) if isinstance(destination, dict) else None
        if not links:
            problems.append("voice alternatives: the question block carries no choice link")
        for label, href in links:
            parts = urlparse(href)
            query = parse_qs(parts.query)
            aud, pick = (query.get("aud") or [None])[0], (query.get("pick") or [None])[0]
            if parts.scheme != "https" or not parts.netloc or not label.strip() or not aud or pick != "1":
                problems.append(f"voice alternatives: the choice {label!r} does not carry an aud tag and pick=1 on an https link")
            elif approved is not None and aud not in approved:
                problems.append(f"voice alternatives: the choice {label!r} sends to the tag {aud!r}, which the campaign did not approve")

    # -- proof: only real, supplied proof --
    facts = confirmed_proof(offer)
    if PROOF_STRIP_RE.search(html) and not (plan.get("proof_strip") or facts or proof_confirmed):
        problems.append("proof: the page shows a proof strip with no supplied proof record")
    for fact in facts:
        value = fact.get("value")
        if value and not contains_words(text, value):
            problems.append(f"proof: the confirmed proof {value!r} is not on the page")
    return problems
