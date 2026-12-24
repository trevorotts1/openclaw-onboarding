"""Section library, story group: pain, solution and why.

Owner: S71, design system 2. One call:

    render_section(block, section, copy, pictures, slots, ground) -> HTML text

- block     a design id of this group, from blocks.json
- section   the page's own section id, for example "2A"
- copy      {copy block: words}, as blocks.json declares it for that design:
            text        one string
            paragraphs  a list of strings
            button      {label, microcopy} and where it leads: href (a web
                        address or a place on the page) or popup (the id_prefix
                        of the interest popup it opens)
- pictures  {picture slot: [image-map id]}
- slots     what image_slots.build_slots() made of the run's image map
- ground    ground_light or ground_dark; None is the design's own

Every word on the page comes from copy. A design refuses, by name, with
SectionError, and then nothing is returned or written.

A section without a headline shows its first paragraph as the heading. In the
designs with words on a photo the heading sits on the photo, and the rest of the
words join it only while they are 60 or fewer together; a longer text runs under
the photo on the section's own ground.

The page needs tokens.page_css(resolve_tokens(brand, foundation=True, ...)) and
then story.css. Paragraphs and the three passages of the Why are siblings of one
shape: name div.sl-story-body and div.sl-story-inner.sl-story-beneath in the
brand file's layout_thresholds.card_grid_allowlist.

Deterministic, standard library only.
"""

import html
import importlib.util
import json
import os
import re
import string

HERE = os.path.dirname(os.path.abspath(__file__))

# Legibility rule 5 of Skill 71's references/composition-patterns.md.
MAX_WORDS_ON_PHOTO = 60
OVER_PHOTO = {"caption-over-photo", "overlay-dark-scrim", "band-over-texture"}
_HREF = re.compile(r"(?:https?://|/(?!/)|#)\S*")


class SectionError(ValueError):
    """A section was given something it does not declare, or not given what it needs."""


def _read(*parts):
    with open(os.path.join(HERE, *parts), encoding="utf-8") as handle:
        return handle.read()


def _load_image_slots():
    path = os.path.join(HERE, "..", "..", "image_slots.py")
    spec = importlib.util.spec_from_file_location("sl_image_slots", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


image_slots = _load_image_slots()
BLOCKS = {entry["id"]: entry for entry in json.loads(_read("blocks.json"))["blocks"]}


def _names(kind, given, declared):
    if not isinstance(given, dict):
        return ["needs its %ss as an object of name to value" % kind]
    return (["does not declare the %s %r" % (kind, name) for name in given if name not in declared]
            + ["needs the %s %r" % (kind, name) for name, rule in declared.items()
               if rule["required"] and not given.get(name)])


def _wrong_value(name, rule, value):
    """What is wrong with the value of one declared copy block."""
    words = [value]
    if rule["kind"] == "paragraphs":
        words = value if isinstance(value, list) else [None]
    elif rule["kind"] == "button":
        wrong = _names(name + " field", value, rule["fields"])
        if wrong:
            return wrong
        words = [one for one in value.values() if one is not None]
        if bool(value.get("href")) == bool(value.get("popup")):
            return ["needs one of href or popup in the copy block %r" % name]
        if value.get("href") and not _HREF.fullmatch(str(value["href"])):
            return ["refuses %r as the href of the copy block %r" % (value["href"], name)]
    return ["has something that is not words in the copy block %r: %r" % (name, one)
            for one in words if not isinstance(one, str) or not one.strip()]


def _button(cta):
    if cta.get("href"):
        tag, target = "a", 'href="%s"' % html.escape(cta["href"])
    else:
        tag, target = "button", 'type="button" data-sl-popup-open="%s"' % html.escape(cta["popup"])
    return '<%s class="sl-cta" %s>%s</%s>' % (tag, target, html.escape(cta["label"]), tag)


def render_section(block, section, copy, pictures=None, slots=None, ground=None):
    """Return one section of the page as HTML, or raise naming everything that is wrong."""
    if block not in BLOCKS:
        raise SectionError("the story group has no section %r" % (block,))
    spec, pictures = BLOCKS[block], pictures or {}
    ground = ground or spec["grounds"][0]
    wrong = _names("copy block", copy, spec["copy"]) + _names("picture slot", pictures, spec["pictures"])
    if ground not in spec["grounds"]:
        wrong.append("does not stand on the ground %r" % (ground,))
    if not str(section or "").strip():
        wrong.append("needs the page's section id")
    if not wrong:
        copy = {name: value for name, value in copy.items() if value}
        for name, value in copy.items():
            wrong += _wrong_value(name, spec["copy"][name], value)
        wrong += ["takes one picture in the picture slot %r" % name for name, ids in pictures.items()
                  if not isinstance(ids, list) or len(ids) != 1]
    if wrong:
        raise SectionError("story section %s %s" % (block, "; ".join(wrong)))

    # The section's text is one group of paragraphs, or three: 5A, 5B and 5C.
    texts = [name for name, rule in spec["copy"].items() if rule["kind"] == "paragraphs" and rule["required"]]
    groups = [list(copy[name]) for name in texts]
    source, look, heading = "headline", "headline", copy.get("headline")
    if not heading:
        source, look, heading = texts[0], "statement", groups[0].pop(0)
    closing, cta = copy.get("closing", []), copy.get("cta", {})
    rest = sum(groups, []) + closing + [cta[name] for name in ("label", "microcopy") if cta.get(name)]
    treatments = {rule["treatment"] for rule in spec["pictures"].values()}
    if treatments & OVER_PHOTO and len(heading.split()) > MAX_WORDS_ON_PHOTO:
        raise SectionError("story section %s has %d words for the photo in the copy block %r; at most %d may sit on it"
                           % (block, len(heading.split()), source, MAX_WORDS_ON_PHOTO))

    text = '<p class="sl-story-text">%s</p>'
    body = "\n".join('<div class="sl-story-%s">\n%s\n</div>' % (
        "body" if len(groups) == 1 else "beat", "\n".join(text % html.escape(one) for one in group))
        for group in groups if group)
    action = ['<p class="sl-story-closing">%s</p>' % html.escape(one) for one in closing]
    if cta:
        action.append(_button(cta))
    if cta.get("microcopy"):
        action.append('<p class="sl-story-microcopy" data-microcopy>%s</p>' % html.escape(cta["microcopy"]))
    action = '<div class="sl-story-action">\n%s\n</div>' % "\n".join(action) if action else ""
    fits = len(" ".join([heading] + rest).split()) <= MAX_WORDS_ON_PHOTO
    parts = {
        "section": html.escape(str(section)),
        "ground": ground,
        "opening": '<h2 class="sl-story-%s">%s</h2>' % (look, html.escape(heading)),
        "body": body,
        "action": action,
        "on_photo": body + "\n" + action if fits else "",
        "beneath": "" if fits else '<div class="sl-story-inner sl-story-beneath">\n%s\n%s\n</div>' % (body, action),
    }
    try:
        for name, ids in pictures.items():
            parts[name] = image_slots.render_img(slots or {}, ids[0], css_class="sl-story-photo").replace(
                "<img ", '<img data-treatment="%s" ' % spec["pictures"][name]["treatment"], 1)
    except image_slots.ImageSlotError as exc:
        raise SectionError("story section %s: %s" % (block, exc))
    filled = string.Template(_read("templates", block + ".html")).substitute(parts)
    return "".join(line + "\n" for line in filled.splitlines() if line.strip())
