"""Pure rules of F61: audiences from confirmed facts, tags, links, copy guards and the label table.

Nothing here reads, writes or sends. An audience is a group the owner chooses to speak to, described by
role, goal, stage of business or interest; it is built only from the confirmed facts of the intake (F06)
and the owner's own keep / change / drop decision. No visitor, click, cookie or device is an input here.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from ufa.core.contracts import validate

HERE = Path(__file__).resolve().parent
LABELS_FILE = HERE / "labels.json"

AD_PLATFORMS = ("meta", "google_search", "youtube", "tiktok")
PLACES = ("meta", "google_search", "youtube", "tiktok", "email", "text")
LABEL_SECTIONS = ("campaign", "ad_group", "ad", "keyword")
EXPECTED_LABEL_ROWS = (
    ("meta", "campaign"), ("meta", "ad_group"), ("meta", "ad"),
    ("google_search", "campaign"), ("google_search", "ad_group"), ("google_search", "ad"), ("google_search", "keyword"),
    ("youtube", "campaign"), ("youtube", "ad_group"), ("youtube", "ad"),
    ("tiktok", "campaign"), ("tiktok", "ad_group"), ("tiktok", "ad"),
)
ROW_KEYS = {"platform", "rule_section", "label", "value", "source", "confirmed_on", "confirmed"}
MAX_AUDIENCES = 6
DEFAULT_PAGE_KEY = "main"
QUESTION_TEXT = "Which sounds most like you?"
VISIT_FIELD = "visit_ref"
TAG = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
DATE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
HOST = re.compile(r"^[a-z0-9.-]+$")
RESTRICTED = ("housing", "employment", "financial", "other")
RESTRICTED_WHY = ("This offer is marked as a restricted category ({category}). Housing, employment and financial "
                  "offers get no age or gender split, and the ad platforms do not allow targeting on age or "
                  "gender for them.")

# Copy says who a page is for; it never tells a visitor what they are.
VISITOR_TELLING = (
    (re.compile(r"\byou are\b", re.I), "tells a visitor what they are"),
    (re.compile(r"\byou're\b", re.I), "tells a visitor what they are"),
    (re.compile(r"\byou seem\b", re.I), "tells a visitor what they are"),
    (re.compile(r"\byou look\b", re.I), "tells a visitor what they are"),
    (re.compile(r"\byou appear\b", re.I), "tells a visitor what they are"),
    (re.compile(r"\bwe know\b", re.I), "claims to know a visitor"),
    (re.compile(r"\bwe can tell\b", re.I), "claims to know a visitor"),
    (re.compile(r"\bwe detected\b", re.I), "claims to detect a visitor"),
    (re.compile(r"\bwe guessed\b", re.I), "claims to guess a visitor"),
    (re.compile(r"\bfingerprint", re.I), "speaks of fingerprinting a visitor"),
)
# Age or gender words: never a split for an offer marked housing, employment or financial.
AGE_WORDS = (
    re.compile(r"\b(?:1[0-9]|[2-9][0-9])\s*(?:-|to|–)\s*(?:1[0-9]|[2-9][0-9])\b", re.I),
    re.compile(r"\baged?\b", re.I), re.compile(r"\bages\b", re.I),
    re.compile(r"\bteens?\b", re.I), re.compile(r"\bteenagers?\b", re.I),
    re.compile(r"\btwenties\b|\bthirties\b|\bforties\b|\bfifties\b|\bsixties\b", re.I),
    re.compile(r"\bseniors?\b", re.I), re.compile(r"\b(?:1[0-9]|[2-9][0-9])\s*\+", re.I),
    re.compile(r"\bunder\s+\d+\b", re.I), re.compile(r"\bover\s+\d+\b", re.I),
)
GENDER_WORDS = (
    re.compile(r"\bwom[ae]n\b", re.I), re.compile(r"\bmen\b", re.I), re.compile(r"\bman\b", re.I),
    re.compile(r"\bmales?\b", re.I), re.compile(r"\bfemales?\b", re.I), re.compile(r"\bgenders?\b", re.I),
    re.compile(r"\bmothers?\b", re.I), re.compile(r"\bmoms?\b", re.I), re.compile(r"\bfathers?\b", re.I),
    re.compile(r"\bdads?\b", re.I), re.compile(r"\bgirls?\b", re.I), re.compile(r"\bboys?\b", re.I),
)

AUDIENCE_FACT = re.compile(r"^audience[_.](?P<tag>[A-Za-z0-9][A-Za-z0-9_.-]{0,39})$", re.I)


class RuleError(ValueError):
    """A rule of this feature refused the value; the caller turns it into a Refusal."""


# ---- small checks -------------------------------------------------------------------------------------
def line_problem(value):
    """Why `value` is not one plain line of at most 300 characters, or None."""
    found = validate.problems(value, {"$ref": "#/$defs/line"}, "common.json")
    return "; ".join(str(p.message) for p in found) if found else None


def _reason(text):
    return " ".join(str(text).split())[:300]


def tag_problem(tag):
    """Why `tag` cannot be an audience tag, or None. The default page's own key is never a tag."""
    if not isinstance(tag, str) or not TAG.match(tag):
        return f"{tag!r} is not an audience tag: a short lower-case word such as solo or creators"
    if tag == DEFAULT_PAGE_KEY:
        return f"{DEFAULT_PAGE_KEY!r} is the default page's key, not an audience tag"
    return None


def slug_tag(text, limit=40):
    """A lower-case audience tag from a group name, or None when the name gives no letters."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:limit].strip("-")
    return slug if TAG.match(slug) else None


def page_key_for(tag):
    """The page key of an audience page: its tag with underscores for hyphens."""
    return str(tag).replace("-", "_")


def slug_angle(text):
    """A short id-safe form of the angle, written on the visit reference."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:32].strip("-")
    return slug or "angle"


def visit_reference(tag, angle):
    """The opaque visit reference: the audience tag and the angle are written on it."""
    return {"field": VISIT_FIELD, "value": f"visit:{tag}:{slug_angle(angle)}", "audience_tag": tag, "angle": angle}


def page_address(host, page_key):
    """The page's own Convert & Flow address on the client's bound domain, or None when no domain is known."""
    if not host:
        return None
    if page_key == DEFAULT_PAGE_KEY:
        return f"https://{host}/"
    return f"https://{host}/{page_key}"


def tagged_address(base, tag, visit_ref, confirmed_rows=()):
    """The page address with its approved tag, the confirmed platform labels, and the visit reference."""
    pairs = [("aud", tag)]
    for row in confirmed_rows:
        pairs.append((row["label"], row["value"]))
    pairs.append((VISIT_FIELD, visit_ref))
    query = "&".join(f"{quote(str(k), safe='')}={quote(str(v), safe='{}')}" for k, v in pairs)
    head, mark, fragment = str(base).partition("#")
    return f"{head}{'&' if '?' in head else '?'}{query}{mark}{fragment}"


def question_address(base, tag):
    """The plain own-answer link for one audience: its page address with the tag and pick=1, no script."""
    return f"{base}?aud={tag}&pick=1"


# ---- confirmed intake facts -> proposed audiences ------------------------------------------------------
def _clean(text):
    if text is None:
        return ""
    return " ".join(str(text).split()).strip()


def _segments(value):
    """The groups a confirmed audience profile names: one per line, semicolon or comma."""
    found = []
    for part in re.split(r"[\n;]+", str(value)):
        for piece in part.split(","):
            text = re.sub(r"^[\s\-–—•*]+", "", _clean(piece))
            text = re.sub(r"^(?:and|or)\s+", "", text, flags=re.I)
            text = re.sub(r"^for\s+", "", text, flags=re.I).strip(" .")
            if text:
                found.append(text)
    return found


def _name_angle(text):
    """(name, angle) when the words are written Name — angle, else (text, None)."""
    parts = re.split(r"\s+[—–|]\s+|\s+-\s+", text, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(" ."), parts[1].strip(" .")
    return text.strip(" ."), None


def restricted_category(offer_body, rules=None):
    """The offer's restricted category: from the offer record, or from F10's playbook rules."""
    from_offer = (offer_body or {}).get("restricted_category")
    from_rules = (rules or {}).get("restricted_category")
    for value in (from_offer, from_rules):
        if value in RESTRICTED:
            return value
    return None


def audience_candidates(offer_body):
    """(candidates, left_out) proposed from the offer's confirmed facts only.

    A confirmed fact named `audience_profile` lists groups (one per line, semicolon or comma; an optional
    angle follows an em dash, pipe or hyphen). A confirmed fact named `audience_<tag>` or `audience.<tag>`
    names one audience. Every other fact state (unconfirmed, old, not_found) is never used.
    """
    facts = (offer_body or {}).get("facts") or []
    found, seen, left_out = [], set(), []

    def add(name, angle, reason, sources, tag_hint=None):
        display = _clean(name).strip(" .")
        if not display:
            return
        tag = tag_hint if tag_hint is not None else slug_tag(display)
        if tag_hint is not None and not TAG.match(tag_hint):
            left_out.append({"name": display, "why": "the fact name does not give a valid audience tag"})
            return
        if tag is None or tag_problem(tag):
            left_out.append({"name": display, "why": "the group name gives no valid audience tag"})
            return
        if tag in seen:
            return
        seen.add(tag)
        if len(found) >= MAX_AUDIENCES:
            left_out.append({"name": display, "why": f"beyond the small set of {MAX_AUDIENCES} audiences"})
            return
        found.append({"tag": tag, "name": display, "angle": _clean(angle) or display, "button": display,
                      "for_whom": f"For {display}.", "reason": _reason(reason), "sources": list(sources)})

    for fact in facts:
        if not isinstance(fact, dict) or fact.get("state") != "confirmed":
            continue
        value = fact.get("value")
        if not isinstance(value, str) or not value.strip():
            continue
        name, source = str(fact.get("name") or ""), str(fact.get("source") or "")
        if name.lower() == "audience_profile" or name.lower().startswith("audience_profile_"):
            for text in _segments(value):
                display, angle = _name_angle(text)
                add(display, angle, f"The confirmed audience profile names {display} (from {source}).",
                    [{"fact": name, "source": source}])
            continue
        match = AUDIENCE_FACT.match(name)
        if match and match.group("tag").lower() != "profile":
            suffix = re.sub(r"_", "-", match.group("tag").lower())
            suffix = re.sub(r"[^a-z0-9-]", "", suffix)
            display, angle = _name_angle(_clean(value).strip(" ."))
            add(display, angle, f"The confirmed fact {name} names {display} (from {source}).",
                [{"fact": name, "source": source}], tag_hint=suffix)
    return found, left_out


def audience_problems(audience, restricted_category=None):
    """Why this audience cannot be proposed or kept, in plain words; empty when it can."""
    problems = []
    if not isinstance(audience, dict):
        return ["an audience must be an object"]
    tag_bad = tag_problem(audience.get("tag"))
    if tag_bad:
        problems.append(tag_bad)
    for field in ("name", "angle", "button", "for_whom"):
        text = audience.get(field)
        bad = line_problem(text) if isinstance(text, str) else "must be plain words"
        if bad:
            problems.append(f"{field}: {bad}")
            continue
        for pattern, why in VISITOR_TELLING:
            if pattern.search(text):
                problems.append(f"{field} {why}; a page says who it is for and never tells a visitor what they are")
                break
    if restricted_category:
        for field in ("name", "angle", "button", "for_whom"):
            text = audience.get(field)
            if isinstance(text, str) and any(p.search(text) for p in AGE_WORDS + GENDER_WORDS):
                problems.append(f"{field} names age or gender, and an offer marked {restricted_category} gets no age or gender split")
        tag = audience.get("tag")
        if isinstance(tag, str):
            for text in (tag, page_key_for(tag)):
                if any(p.search(text.replace("_", " ")) for p in AGE_WORDS + GENDER_WORDS):
                    problems.append(f"tag names age or gender, and an offer marked {restricted_category} gets no age or gender split")
                    break
    return problems


# ---- the platform label table --------------------------------------------------------------------------
def load_label_rows():
    """The rows of the one small label table in this feature's folder."""
    return json.loads(LABELS_FILE.read_text(encoding="utf-8"))["rows"]


def label_table_problems(rows):
    """Every way the label table breaks its own rules; empty when it is whole."""
    if not isinstance(rows, list):
        return ["the label table rows must be a list"]
    problems, seen = [], {}
    for number, row in enumerate(rows, 1):
        where = f"row {number}"
        if not isinstance(row, dict):
            problems.append(f"{where}: must be an object")
            continue
        extra, missing = set(row) - ROW_KEYS, ROW_KEYS - set(row)
        if extra:
            problems.append(f"{where}: unknown fields {sorted(extra)}")
        if missing:
            problems.append(f"{where}: missing fields {sorted(missing)}")
        if extra or missing:
            continue
        platform, section = row["platform"], row["rule_section"]
        if platform not in AD_PLATFORMS:
            problems.append(f"{where}: {platform!r} is not one of {', '.join(AD_PLATFORMS)}")
        if section not in LABEL_SECTIONS:
            problems.append(f"{where}: {section!r} is not one of {', '.join(LABEL_SECTIONS)}")
        if validate.problems(row["source"], {"$ref": "#/$defs/https_url"}, "common.json"):
            problems.append(f"{where}: source must be the platform's own https help address")
        if not isinstance(row["confirmed"], bool):
            problems.append(f"{where}: confirmed must be true or false")
        elif row["confirmed"]:
            if not isinstance(row["label"], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", row["label"] or ""):
                problems.append(f"{where}: a confirmed row names its label")
            if not isinstance(row["value"], str) or not row["value"].strip():
                problems.append(f"{where}: a confirmed row names the fill-in value the platform puts in that label")
            if not isinstance(row["confirmed_on"], str) or not DATE.match(row["confirmed_on"]):
                problems.append(f"{where}: a confirmed row carries the date it was confirmed as YYYY-MM-DD")
        else:
            for field in ("label", "value", "confirmed_on"):
                if row[field] is not None:
                    problems.append(f"{where}: an unconfirmed row keeps {field} null and is left off the link")
        key = (platform, section)
        if key in seen:
            problems.append(f"{where}: {platform}/{section} is listed twice")
        seen[key] = row
    for key in EXPECTED_LABEL_ROWS:
        if key not in seen:
            problems.append(f"the label table has no row for {key[0]}/{key[1]}")
    return problems


def label_rows_for(rows, platform):
    """The rows of one ad platform, in table order."""
    return [row for row in rows if row["platform"] == platform]


def platform_labels(rows):
    """The plan's view of the label table: every row, what was left off, and what is not working."""
    left_off = [{"platform": r["platform"], "rule_section": r["rule_section"], "label": r["label"],
                 "source": r["source"], "confirmed_on": r["confirmed_on"]} for r in rows if not r["confirmed"]]
    not_working = [{"platform": r["platform"], "rule_section": r["rule_section"],
                    "reason": "No confirmed label for this platform carries this section, so it cannot read a "
                              "click and is not used."} for r in rows if not r["confirmed"]]
    return {"rows": [dict(r) for r in rows], "left_off": left_off, "not_working": not_working}


def link_labels(rows, place):
    """(carried, left_off): the confirmed platform labels a link at `place` carries, and the rows left off."""
    if place not in AD_PLATFORMS:
        return [], []
    carried = [{"rule_section": r["rule_section"], "label": r["label"], "value": r["value"],
                "source": r["source"], "confirmed_on": r["confirmed_on"]}
               for r in label_rows_for(rows, place) if r["confirmed"]]
    left = [{"rule_section": r["rule_section"], "label": r["label"], "source": r["source"],
             "confirmed_on": r["confirmed_on"], "why": "unconfirmed label left off the link"}
            for r in label_rows_for(rows, place) if not r["confirmed"]]
    return carried, left


# ---- the first test changes words only (F61-A6) ---------------------------------------------------------
def changed_beyond_the_words(a_body, b_body):
    """What the two stored revisions of a first test (idea B0) differ in although they may not, read from
    the records: the look, the section list, the form, the scripts, the ads behind it and the offer.
    Which words changed is compared by words_beyond_the_idea on the stored pages."""
    def parts(body):
        design = body.get("design_record") or {}
        return {"the layout": design.get("layout"), "the art direction": design.get("direction"),
                "the design tokens": design.get("token_version"), "the sections": design.get("sections"),
                "the form": body.get("form_id"), "the scripts": body.get("scripts"),
                "the ads behind it": body.get("creative_ids"), "the kind of page": body.get("page_kind"),
                "the promise": body.get("promise_id"), "the offer revision": body.get("copy_revision")}
    a, b = parts(a_body), parts(b_body)
    return [name for name in a if a[name] != b[name]]


# ---- the visible words of a stored page, and which parts a version B idea may change (F61-A6) ----------
# D15's one idea fixes the part of the page whose words may differ between version A and version B.
IDEA_WORD_SCOPES = {
    "B0": "the words of the hero, one statement band and the form headline",
    "B1": "no words (a different hero section)",
    "B2": "no words (a different hero picture)",
    "B3": "the opening claim's words",
    "B4": "button words",
    "B5": "the offer strip's words",
    "B6": "the stay-on-screen phone button's words",
    "B7": "no words (a different layout)",
    "B8": "the proof strip's words and place",
}


class _WordScope(HTMLParser):
    """The visible words of one stored page, grouped by the part of the page each word sits in."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
            "track", "wbr"}
    SILENT = {"script", "style", "template", "noscript", "head", "title", "textarea", "option", "select", "svg"}
    HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    EMPTY = {"hidden": False, "section": None, "block": "", "classes": "", "in_form": False,
             "in_heading": False, "in_button": False}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.parts, self.count = [], {}, 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs = {name.lower(): (value or "") for name, value in attrs}
        parent = self.stack[-1] if self.stack else self.EMPTY
        style = attrs.get("style", "").replace(" ", "").lower()
        hidden = (parent["hidden"] or tag in self.SILENT or "hidden" in attrs or "inert" in attrs
                  or attrs.get("aria-hidden", "").strip().lower() == "true"
                  or "display:none" in style or "visibility:hidden" in style)
        section, block = parent["section"], parent["block"]
        classes = attrs.get("class", "")
        if tag == "section" or "data-section" in attrs:
            self.count += 1
            section = attrs.get("data-section") or attrs.get("id") or f"section {self.count}"
            block = attrs.get("data-block", "")
        elif attrs.get("data-block"):
            block = attrs["data-block"]
        entry = {"tag": tag, "hidden": hidden, "section": section, "block": block, "classes": classes,
                 "in_form": parent["in_form"] or tag == "form",
                 "in_heading": parent["in_heading"] or tag in self.HEADINGS,
                 "in_button": parent["in_button"] or tag == "button" or attrs.get("role", "").lower() == "button"
                 or (tag == "a" and ("cta" in classes.lower() or "button" in classes.lower()))}
        if tag not in self.VOID:
            self.stack.append(entry)

    def handle_startendtag(self, tag, attrs):
        return

    def handle_endtag(self, tag):
        tag = tag.lower()
        for number in range(len(self.stack) - 1, -1, -1):
            if self.stack[number]["tag"] == tag:
                del self.stack[number:]
                break

    def handle_data(self, data):
        if not self.stack or self.stack[-1]["hidden"] or not data.strip():
            return
        part = _part_key(self.stack[-1])
        if part:
            self.parts.setdefault(part, []).append(data)


def _part_key(entry):
    """The page part a visible word sits in: hero, form headline, form body, a band, a support strip or a
    button of one of them."""
    section = entry["section"]
    marker = " ".join((entry["block"], entry["classes"], section or "")).lower()
    suffix = ":button" if entry["in_button"] else ""
    if "hero" in marker:
        return "hero" + suffix
    if "offer-strip" in marker or "offer_strip" in marker:
        return "offer_strip" + suffix
    if "sticky-phone-button" in marker or "phone-button" in marker or "phone_button" in marker:
        return "phone_button"
    if "proof-strip" in marker or "proof_strip" in marker:
        return "proof_strip" + suffix
    if any(word in marker for word in ("footer", "logo-bar", "logo_bar", "logo")):
        return "footer" + suffix
    if any(word in marker for word in ("closing", "close", "form", "registration", "checkout", "levels",
                                       "signup", "sign-up")):
        if entry["in_heading"]:
            return "form_headline"
        return "form_button" if entry["in_button"] else "form_body"
    if section is None:
        return "outside" + suffix
    role = _clean(entry["block"]).lower().split("-", 1)[0]
    return f"band:{role or _clean(section)}" + suffix


def page_word_parts(html):
    """{part: its visible words} for one stored page HTML. Standard library only; no browser and no DOM."""
    reader = _WordScope()
    reader.feed(str(html if html is not None else ""))
    reader.close()
    return {key: " ".join(" ".join(chunks).split()) for key, chunks in reader.parts.items()}


def _part_name(key):
    name = key
    if name.startswith("band:"):
        name = "section " + name[5:]
    if name.endswith(":button"):
        name = name[:-7] + " button"
    return name.replace("form_body", "form fields and labels").replace("_", " ").replace(":", " ")


def words_beyond_the_idea(idea, a_html, b_html):
    """The page parts whose visible words differ between the stored A and B pages beyond the part the one
    named idea may change; empty when the pair stays inside that part."""
    if idea not in IDEA_WORD_SCOPES:
        return [f"idea {idea!r}"]
    a, b = page_word_parts(a_html), page_word_parts(b_html)
    changed = sorted(key for key in set(a) | set(b) if a.get(key, "") != b.get(key, ""))
    beyond, bands = [], 0
    for key in changed:
        if idea == "B0" and key in ("hero", "hero:button", "form_headline"):
            continue
        if idea == "B0" and key.startswith("band:"):
            bands += 1
            if bands <= 1:
                continue
        if idea == "B3" and key == "hero":
            continue
        if idea == "B4" and (key == "form_button" or key.endswith(":button")):
            continue
        prefix = {"B5": "offer_strip", "B6": "phone_button", "B8": "proof_strip"}.get(idea)
        if prefix and key.startswith(prefix):
            continue
        beyond.append(_part_name(key))
    return beyond
