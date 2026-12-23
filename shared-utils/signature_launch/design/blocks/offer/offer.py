"""Section library, offer group: who, what you get, benefits and how-to steps.

Owner: S71, design system 2. One call:

    render_section(block, section, copy, pictures, slots, ground) -> HTML text

- block     a design id of this group, from blocks.json
- section   the page's own section id, for example "7"
- copy      {copy block: words}, as blocks.json declares it for that design:
            text        one string
            paragraphs  a list of strings
            items       a list of {field: string}
            button      {label, microcopy} and where it leads: href (the
                        client's checkout) or popup (the id_prefix of the
                        interest popup it opens)
- pictures  {picture slot: [image-map id]}; a per_entry slot takes one picture
            for the section or one for each entry
- slots     what image_slots.build_slots() made of the run's image map
- ground    ground_light or ground_dark; None is the design's own

The designs of one role take the same copy, so a layout can swap them. Every
word on the page comes from copy, a step's own number ("1.") included. A design
refuses, by name, with SectionError (or image_slots.ImageSlotError for a picture
the map does not hold), and then nothing is returned or written.

The page needs tokens.page_css(resolve_tokens(brand, foundation=True, ...)) and
then offer.css. Entries and paragraphs are siblings of one shape: name
ul.sl-offer-list, ol.sl-offer-list, div.sl-offer-words and
div.sl-offer-panel.sl-offer-words in the brand file's
layout_thresholds.card_grid_allowlist.

Deterministic, standard library only.
"""

import html
import importlib.util
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
_TARGETS = {"href": r"(?:https?://|/(?!/)|#)\S*", "popup": r"[A-Za-z][\w-]*"}
_SENTENCE = re.compile(r"((?:\S+\s+){2,}?\S*[.!?][\"'”’)]*)\s+(\S.*)", re.S)  # three words or more
_PART = re.compile(r"\{\{>(\w+)\}\}")
_MARK = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}|\{\{(&?)(\w+|\.)\}\}", re.S)


class SectionError(ValueError):
    """A section was given something it does not declare, or not given what it needs."""


def _load(name, *relpath):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "..", "..", *relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read(*parts):
    with open(os.path.join(HERE, *parts), encoding="utf-8") as handle:
        return handle.read()


image_slots = _load("sl_image_slots", "image_slots.py")
_LIBRARY = json.loads(_read("blocks.json"))
BLOCKS = {entry["id"]: entry for entry in _LIBRARY["blocks"]}
ICONS = _LIBRARY["icons"]


def _refuse(block, why, *values):
    raise SectionError("offer section %s %s" % (block, why % values))


def _names(block, kind, given, declared):
    """`given` holds every required name and no undeclared one."""
    if not isinstance(given, dict):
        _refuse(block, "needs its %ss as an object of name to value", kind)
    for name in given:
        if name not in declared:
            _refuse(block, "does not declare the %s %r", kind, name)
    for name, rule in declared.items():
        if rule["required"] and not given.get(name):
            _refuse(block, "needs the %s %r", kind, name)


def _words(block, name, value):
    if not isinstance(value, str) or not value.strip():
        _refuse(block, "has something that is not words in %r: %r", name, value)


def _fields(block, name, given, rules):
    _names(block, name + " field", given, rules)
    for field, value in given.items():
        if value is None:
            continue
        _words(block, name + "." + field, value)
        if field in _TARGETS and not re.fullmatch(_TARGETS[field], value):
            _refuse(block, "refuses %r as %r", value, name + "." + field)


def _check_copy(block, declared, copy):
    _names(block, "copy block", copy, declared)
    for name, rule in declared.items():
        value = copy.get(name)
        if not value:
            continue
        if rule["kind"] == "text":
            _words(block, name, value)
        elif rule["kind"] == "button":
            _fields(block, name, value, rule["fields"])
            if bool(value.get("href")) == bool(value.get("popup")):
                _refuse(block, "needs one of href and popup in %r", name)
        elif not isinstance(value, list):
            _refuse(block, "needs the copy block %r as a list", name)
        elif rule["kind"] == "paragraphs":
            for one in value:
                _words(block, name, one)
        else:
            if not rule["min"] <= len(value) <= rule["max"]:
                _refuse(block, "takes %d to %d entries in %r, not %d", rule["min"], rule["max"], name, len(value))
            for count, one in enumerate(value, 1):
                _fields(block, name, one, rule["fields"])
                if "number" in rule["fields"] and one["number"].strip().rstrip(".)") != str(count):
                    _refuse(block, "has the number %r where %r needs %d", one["number"], name, count)


def _icon(entry):
    """The drawn icon the entry's own words ask for, its title first; else the check mark, the last one."""
    for words in (entry.get("title"), entry["text"]):
        said = set(re.findall("[a-z]+", (words or "").lower()))
        for icon in ICONS:
            if said & set(icon["words"]):
                return icon["path"]
    return ICONS[-1]["path"]


def _fill(template, values):
    """{{#name}}..{{/name}}: once per entry of a list, once for any other value, not at all without one.
    {{name}}: the value, escaped. {{&name}}: markup made here, as it is."""
    def put(match):
        name, inner, made_here, single = match.groups()
        if single:
            value = str(values.get(single) or "")
            return value if made_here else html.escape(value)
        found = values.get(name)
        if isinstance(found, list):
            return "".join(_fill(inner, one if isinstance(one, dict) else {".": one}) for one in found)
        return _fill(inner, found if isinstance(found, dict) else values) if found else ""
    return _MARK.sub(put, template)


def _pictures(block, spec, pictures, slots, entries, values):
    """Put each picture's markup into values, or into the entries when there is one for each."""
    _names(block, "picture slot", pictures, spec["pictures"])
    for name, ids in pictures.items():
        if not ids:
            continue
        rule = spec["pictures"][name]
        allowed = {1, len(entries)} if rule.get("per_entry") else {1}
        if not isinstance(ids, list) or len(ids) not in allowed:
            _refuse(block, "takes %s picture(s) in the picture slot %r", " or ".join(map(str, sorted(allowed))), name)
        if name == "field" and not (values["head"] and values["ground"] == "ground_light"):
            _refuse(block, "shows the picture slot 'field' only behind a headline or an intro on ground_light")
        tags = [image_slots.render_img(slots or {}, one, css_class="sl-offer-" + name).replace(
            "<img ", '<img data-treatment="%s" ' % rule["treatment"], 1) for one in ids]
        if len(tags) == 1:
            values[name] = tags[0]
        else:
            for entry, tag in zip(entries, tags):
                entry[name] = tag


def render_section(block, section, copy, pictures=None, slots=None, ground=None):
    """Return one section of the page as HTML, or raise naming what is wrong."""
    if block not in BLOCKS:
        raise SectionError("the offer group has no section %r" % (block,))
    spec = BLOCKS[block]
    ground = ground or spec["grounds"][0]
    if ground not in spec["grounds"]:
        _refuse(block, "does not stand on the ground %r", ground)
    if not str(section or "").strip():
        _refuse(block, "needs the page's section id")
    _check_copy(block, spec["copy"], copy)

    values = dict(copy, block=block, section=section, ground=ground,
                  head=bool(copy.get("headline") or copy.get("intro")),
                  end=bool(copy.get("closing") or copy.get("cta")))
    listed = next((name for name, rule in spec["copy"].items() if rule["kind"] == "items"), None)
    entries = [dict(entry, icon=_icon(entry)) for entry in copy[listed]] if listed else []
    if listed:
        half = len(entries) // 2
        other = next(one for one in ("ground_dark", "ground_light") if one != ground)
        values.update({listed: entries, "columns": 3 if len(entries) % 3 == 0 else 2,
                       "groups": [{listed: entries[:half], "start": 1, "ground": other},
                                  {listed: entries[half:], "start": half + 1, "ground": ground}]})
    else:  # the words on a photo: the headline, or else the body's opening sentence
        opening = _SENTENCE.fullmatch(copy["body"][0].strip())
        first, rest = opening.groups() if opening else (copy["body"][0], None)
        headline = copy.get("headline")
        values["caption"] = {"tag": "h2" if headline else "p", "words": headline or first}
        values["after"] = copy["body"] if headline else ([rest] if rest else []) + copy["body"][1:]
        values["foot"] = values["end"] or bool(values["after"])
    _pictures(block, spec, pictures or {}, slots, entries, values)
    values.setdefault("foot", values["end"] or "photo" in values)

    template = _PART.sub(lambda part: _read("templates", "part-%s.html" % part.group(1)),
                         _read("templates", block + ".html"))
    return "".join(line.strip() + "\n" for line in _fill(template, values).splitlines() if line.strip())
