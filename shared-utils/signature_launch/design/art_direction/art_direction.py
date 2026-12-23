"""Art direction profiles: pick one of eight named looks for a client.

Owner: S71, design system 2. Two calls:

- choose(brand, intake) returns (direction, reason): one entry of
  directions.json and one sentence saying why.
- fonts_for(brand, direction) returns the font fields of the page visual
  bible: the client's own fonts, or the direction's where the client gave
  none and the brand file's font_policy says derive-document.

A direction is a recipe for feeling. It never holds, picks or changes a
color, and it never replaces a font the client supplied.

Deterministic, standard library only. No model, no network, no file but the
two beside this module and the tokens component.
"""

import importlib.util
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROLES = ("display", "body", "accent")
LOOK_KEYS = ("creative_direction", "visual_direction")
AUDIENCE_KEYS = ("audience", "offer_name", "offer_description", "offer_transformation")
# A look or a page rule often says what a brand is NOT ("never playful, cozy or warm"),
# so the rest of such a sentence points to nothing.
_NEGATED = re.compile(r"\b(?:no|not|never|nothing|without|avoid|don.t)\b[^.;:!?]*", re.I)


def _load_tokens_module():
    path = os.path.join(HERE, "..", "tokens", "tokens.py")
    spec = importlib.util.spec_from_file_location("sl_design_tokens", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tokens = _load_tokens_module()


def load_directions():
    """The eight directions, in file order."""
    with open(os.path.join(HERE, "directions.json"), encoding="utf-8") as handle:
        return json.load(handle)["directions"]


def _text(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return "; ".join(_text(item) for item in value)
    return value if isinstance(value, str) else ""


def _answers(intake, keys):
    """The client's own words for these questions, as one text.

    Reads intake.json's own fields, then the intake answers file's `answers`
    block. A default or an open proposal there is not the client's answer.
    """
    found = []
    for key in keys:
        entry = (intake.get("answers") or {}).get(key) or {}
        given = entry.get("value") if entry.get("status") == "provided" else None
        found.append(_text(intake.get(key) or given))
    return "; ".join(found)


def _hits(words, text):
    # shortcut: whole-word matching, so an answer that names a group it does NOT serve
    # still counts; add a reviewed phrase list if real intakes show it.
    text = re.sub(r"[\s_-]+", " ", text)
    return [w for w in words if re.search(r"\b%s(?:e?s)?\b" % re.escape(w), text, re.I)]


def choose(brand, intake):
    """Return (direction, reason) for a client.

    The client's A, B or C style is a filter first: a direction that does not
    suit it is never returned. Then, in this order, each source keeps the
    directions it points to most: the client's own fonts and look reference,
    the audience and offer answers, the brand's page design rules, and last
    how well the direction suits the style. File order breaks a full tie.

    Raises TypeError when brand is not a parsed brand file and ValueError
    when the recorded design style is one no direction knows.
    """
    own = tokens.resolve_tokens(brand)["typography"]
    own_fonts = {own[role].strip().lower() for role in ROLES if own[role]}
    look = _NEGATED.sub("", _answers(intake, LOOK_KEYS))
    asked = _answers(intake, AUDIENCE_KEYS)
    rules = _NEGATED.sub("", _text(brand.get("page_design_rules")))
    style = intake.get("design_style") or (
        (intake.get("answers") or {}).get("design_style") or {}).get("value")

    left = [d for d in load_directions() if not style or style in d["suits_styles"]]
    if not left:
        raise ValueError("no art direction suits design style %r; expected A, B or C" % (style,))

    sources = (
        ("the client's own fonts and look reference mention",
         lambda d: [f for r in ROLES for f in d["fonts"][r] if f.lower() in own_fonts]
         + _hits(d["look_words"], look)),
        ("the audience and offer answers mention", lambda d: _hits(d["audience_words"], asked)),
        ("the brand's page design rules mention", lambda d: _hits(d["look_words"], rules)),
    )
    decided = []
    for source, hits in sources:
        most = max(len(hits(d)) for d in left)
        kept = [d for d in left if len(hits(d)) == most]
        if len(kept) < len(left):
            decided.append((source, hits))
        left = kept
    tie = len(left) > 1
    if style:
        left.sort(key=lambda d: d["suits_styles"].index(style))
    chosen = left[0]
    because = ["%s %s" % (source, ", ".join('"%s"' % w for w in hits(chosen)))
               for source, hits in decided]
    if tie:
        because.append("it comes first among the looks still level")
    because.append("it suits the client's style %s" % style if style
                   else "no design style is recorded yet")
    return chosen, "%s, because %s." % (chosen["name"], " and ".join(because))


def fonts_for(brand, direction):
    """Return {fonts, fonts_source, font_rationale, font_reviewer}.

    A supplied font is kept under every direction. A missing one is taken
    from the direction only when the brand file's font_policy says
    derive-document, and the first choice the brand does not ban is used.
    font_reviewer is always None here: the reviewer who approves derived
    fonts is named by the review, never by this module. A role stays None
    when nothing may fill it (policy not derive-document, both choices
    banned, or a supplied font the brand file itself bans).
    """
    own = tokens.resolve_tokens(brand)["typography"]
    fonts = {role: own[role] for role in ROLES}
    policy = brand.get("font_policy") or {}
    derived = []
    if policy.get("when_brand_fonts_missing") == "derive-document":
        for role in ROLES:
            if not tokens.is_missing((brand.get("fonts") or {}).get(role)):
                continue
            fonts[role] = next((f for f in direction["fonts"][role]
                                if not tokens.is_banned_font(brand, f)), None)
            if fonts[role]:
                derived.append("%s %s" % (role, fonts[role]))
    rationale = None
    if derived:
        rationale = "%s: taken from the %s art direction, because the client supplied none. %s" % (
            ", ".join(derived), direction["name"], direction["feeling"])
    return {"fonts": fonts, "fonts_source": "derived" if derived else "brand",
            "font_rationale": rationale, "font_reviewer": None}
