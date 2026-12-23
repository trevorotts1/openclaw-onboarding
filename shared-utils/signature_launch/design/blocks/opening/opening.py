"""Section library, opening group: six heroes, the logo bar, the offer strip, the
reassurance line and the stay-on-screen phone button.

Owner: S71, design system 2. One call:

    render_section(block, section, copy, pictures, slots, ground) -> HTML text

- block     a design id of this group, from blocks.json
- section   the page's own section id, for example "1"
- copy      {copy block: words}, as blocks.json declares it for that design:
            text        one string
            paragraphs  a list of strings
            button      {label, microcopy, and one of href or popup}; popup is
                        the id_prefix of the interest popup the button opens
- pictures  {picture slot: [image-map id]}
- slots     what image_slots.build_slots() made of the run's image map
- ground    ground_light or ground_dark; without one the design stands on its own

A section that is given something it does not declare, or not given something it
requires, is refused: a SectionError names each one (an image_slots.ImageSlotError
names a picture the map cannot give). The text is returned only when nothing is
wrong, so a caller never holds half a section.

The page needs tokens.page_css(resolve_tokens(brand, foundation=True, ...)) and
then opening.css. The reassurance line goes straight under a button; the
stay-on-screen button goes last on the page.

In a template a line that holds a copy block or a picture slot is written once
for each value, and not at all without one.

Deterministic, standard library only.
"""

import html
import importlib.util
import json
import re
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent


class SectionError(ValueError):
    """A section was given something it does not declare, or not given what it needs."""


def _load_image_slots():
    spec = importlib.util.spec_from_file_location("sl_image_slots", HERE.parents[1] / "image_slots.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


image_slots = _load_image_slots()
BLOCKS = {entry["id"]: entry
          for entry in json.loads((HERE / "blocks.json").read_text(encoding="utf-8"))["blocks"]}


def _blank(value):
    return value is None or value == [] or (isinstance(value, str) and not value.strip())


def _refuse(block, reasons):
    if reasons:
        raise SectionError("opening section %s %s" % (block, "; ".join(reasons)))


def _names(kind, given, declared):
    """What is given without being declared, and what is required without being given."""
    if not isinstance(given, dict):
        return ["the %ss are not an object of name to value" % kind]
    return (["does not declare the %s %r" % (kind, name) for name in given if name not in declared]
            + ["needs the %s %r" % (kind, name) for name, rule in declared.items()
               if rule["required"] and _blank(given.get(name))])


def _words(name, rule, value):
    """(the strings of a text or paragraphs copy block, what is wrong with them)"""
    words = value if rule["kind"] == "paragraphs" else [value]
    if not isinstance(words, list) or any(_blank(w) or not isinstance(w, str) for w in words):
        return [], ["needs the copy block %r as %s" % (
            name, "a list of strings" if rule["kind"] == "paragraphs" else "one string")]
    return [html.escape(w.strip()) for w in words], []


def _button(name, rule, value):
    """(the button and the line under it, what is wrong with them)"""
    wrong = _names("%s field" % name, value, rule["fields"])
    if wrong:
        return {}, wrong
    if any(v is not None and not isinstance(v, str) for v in value.values()):
        return {}, ["needs every field of the copy block %r as one string" % name]
    given = {key: html.escape(v.strip()) for key, v in value.items() if not _blank(v)}
    if ("href" in given) == ("popup" in given):
        return {}, ["needs one of href or popup in the copy block %r" % name]
    if "href" in given and not re.fullmatch(r"https?://[^\s/]\S*|#[^\s#]+", given["href"]):
        return {}, ["refuses the %s href %r: not a web address or an anchor" % (name, value["href"])]
    if "href" in given:
        made = '<a class="sl-cta sl-opening-button" href="%(href)s">%(label)s</a>' % given
    else:
        made = ('<button type="button" class="sl-cta sl-opening-button" '
                'data-sl-popup-open="%(popup)s">%(label)s</button>' % given)
    lines = {name: [made]}
    if "microcopy" in given:
        lines["microcopy"] = [given["microcopy"]]
    return lines, []


def render_section(block, section, copy=None, pictures=None, slots=None, ground=None):
    """One section of the page as HTML, or a refusal that names what is wrong."""
    if block not in BLOCKS:
        raise SectionError("the opening group has no section %r" % (block,))
    spec, copy, pictures = BLOCKS[block], copy or {}, pictures or {}
    grounds = spec["grounds"] or [""]
    ground = ground or grounds[0]
    wrong = _names("copy block", copy, spec["copy"]) + _names("picture slot", pictures, spec["pictures"])
    if ground not in grounds:
        wrong.append("does not stand on the ground %r" % (ground,))
    if _blank(section):
        wrong.append("needs the page's section id")
    _refuse(block, wrong)

    lines = {}
    for name, value in copy.items():
        rule = spec["copy"][name]
        if _blank(value):
            continue
        if rule["kind"] == "button":
            made, bad = _button(name, rule, value)
            lines.update(made)
        else:
            lines[name], bad = _words(name, rule, value)
        wrong += bad
    for name, ids in pictures.items():
        if not isinstance(ids, list) or len(ids) != 1:
            wrong.append("takes one picture, in a list, in the picture slot %r" % name)
    _refuse(block, wrong)
    for name, (one,) in pictures.items():
        lines[name] = [image_slots.render_img(slots or {}, one, css_class="sl-opening-image").replace(
            "<img ", '<img data-treatment="%s" ' % spec["pictures"][name]["treatment"], 1)]

    page = {"block": block, "section": html.escape(str(section)), "ground": ground}
    out = []
    for line in (HERE / "templates" / (block + ".html")).read_text(encoding="utf-8").splitlines():
        name = next((n for n in re.findall(r"\$([a-z]+)", line) if n not in page), None)
        if name is None:
            out.append(Template(line).substitute(page))
        for value in lines.get(name, []):
            out.append(Template(line).substitute(page, **{name: value}))
    return "\n".join(out) + "\n"
