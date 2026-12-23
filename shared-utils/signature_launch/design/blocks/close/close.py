"""Section library, close group: founder letter, closing band, proof strip, footer.

Owner: S71, design system 2. One call:

    render_section(block, section, copy, pictures, slots, ground) -> HTML text

- block     a design id of this group, from blocks.json
- section   the page's own section id, for example "12"
- copy      {copy block: words}, as blocks.json declares it for that design:
            text        one string
            paragraphs  a list of strings
            items       a list of {field: string}
            button      {label, microcopy} and where it leads: href (the
                        client's checkout) or popup (the id_prefix of the
                        interest popup it opens)
            proof       the supplied proof record, in the trust block's form
- pictures  {picture slot: [image-map id]}
- slots     what image_slots.build_slots() made of the run's image map
- ground    ground_light or ground_dark; None is the design's own

The founder letter takes its six parts and the signature as seven copy blocks,
in the letter's order. Every word on the page comes from copy. A design refuses,
by name, with SectionError (or image_slots.ImageSlotError for a picture the map
does not hold), and then nothing is returned or written.

A Signature page never invents proof: with no substantiated record the proof
strip is an empty text, and the reason is logged. The closing bands hold no price
and no field of any kind; copy that names an amount of money is refused there.

The page needs tokens.page_css(resolve_tokens(brand, foundation=True, ...)),
design.css and then close.css. Letter prose, level cards and proof items are
siblings of one shape: name div.sl-letter-body, ul.sl-levels and section.sl-trust
in the brand file's layout_thresholds.card_grid_allowlist.

Deterministic, standard library only.
"""

import html
import importlib.util
import json
import logging
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("signature_launch.close")

_FIELD = re.compile(r"\$(\w+)(?:\.(\w+))?")
# A button or link may only hold a web address, a page of the same site, a place on the page,
# or the id of a popup; never a script.
_TARGETS = {"href": re.compile(r"https?://[^\s/]\S*|/(?!/)\S*|#\S*"), "popup": re.compile(r"[A-Za-z][\w-]*")}
# shortcut: an amount spelled out ("ninety dollars") passes; add it when a real run shows one.
_MONEY = "[$\u00a2-\u00a5\u20a0-\u20cf]"
_PRICE = re.compile(r"%s\s*\d|\d\s*%s|\b(?:USD|EUR|GBP|CAD|AUD)\s*\d|\d\s*(?:USD|EUR|GBP|CAD|AUD|dollars?|euros?)\b"
                    % (_MONEY, _MONEY), re.I)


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
trust_block = _load("sl_trust_block", "trust_block", "trust_block.py")
BLOCKS = {entry["id"]: entry for entry in json.loads(_read("blocks.json"))["blocks"]}


class _Check:
    """Turns one section's copy into the escaped values its template takes and
    collects, by name, everything that is wrong with it."""

    def __init__(self):
        self.wrong, self.texts = [], []

    def names(self, kind, given, declared):
        """The declared part of `given`; an undeclared or missing name is noted."""
        if not isinstance(given, dict):
            self.wrong.append("needs its %ss as an object of name to value" % kind)
            return {}
        self.wrong += ["does not declare the %s %r" % (kind, name) for name in given if name not in declared]
        self.wrong += ["needs the %s %r" % (kind, name) for name, rule in declared.items()
                       if rule["required"] and not given.get(name)]
        return {name: given[name] for name in declared if given.get(name)}

    def text(self, name, value):
        if not isinstance(value, str) or not value.strip():
            self.wrong.append("has something that is not words in %r: %r" % (name, value))
            return ""
        target = _TARGETS.get(name.rpartition(".")[2])
        if target is None:
            self.texts.append((name, value))
        elif not target.fullmatch(value):
            self.wrong.append("refuses %r as %r" % (value, name))
        return html.escape(value)

    def fields(self, name, value, rules):
        return {field: self.text(name + "." + field, one)
                for field, one in self.names(name + " field", value, rules).items()}

    def value(self, name, rule, value):
        if rule["kind"] == "text":
            return self.text(name, value)
        if rule["kind"] == "button":
            return self.fields(name, value, rule["fields"])
        if not isinstance(value, list) or len(value) < rule.get("min", 1):
            self.wrong.append("needs the copy block %r as a list of at least %d" % (name, rule.get("min", 1)))
            return []
        if rule["kind"] == "paragraphs":
            return [self.text(name, one) for one in value]
        return [self.fields(name, one, rule["fields"]) for one in value]


def _fill(template, values):
    """One template line is one piece of markup: a line that names a list is
    written once per entry, a line that names something not given is left out."""
    out = []
    for line in template.splitlines():
        names = {match.group(1) for match in _FIELD.finditer(line)}
        if not all(values.get(name) for name in names):
            continue
        many = next((name for name in names if isinstance(values[name], list)), None)
        for one in values[many] if many else [None]:
            row = dict(values, **{many: one}) if many else values
            out.append(_FIELD.sub(lambda m: row[m.group(1)][m.group(2)] if m.group(2) else row[m.group(1)], line))
    return "\n".join(out) + "\n"


def _proof(proof):
    """The trust block's markup for the proof strip, or None after saying why there is none."""
    result = trust_block.render_trust_block(proof)
    unsourced = result["excluded_unsubstantiated"]
    if result["state"] == "absent":
        log.warning("proof strip left out: no supplied proof record%s",
                    ", %d item(s) name no source_ref" % unsourced if unsourced else "")
        return None
    if unsourced:
        log.warning("proof strip: %d item(s) left out, they name no source_ref", unsourced)
    return result["html"].strip()


def render_section(block, section, copy, pictures=None, slots=None, ground=None):
    """Return one section of the page as HTML, or raise naming what is wrong."""
    if block not in BLOCKS:
        raise SectionError("the close group has no section %r" % (block,))
    spec, check = BLOCKS[block], _Check()
    ground = ground or spec["grounds"][0]
    if ground not in spec["grounds"]:
        check.wrong.append("does not stand on the ground %r" % (ground,))
    if not str(section or "").strip():
        check.wrong.append("needs the page's section id")
    given = check.names("copy block", copy or {}, spec["copy"])
    shown = check.names("picture slot", pictures or {}, spec["pictures"])
    proof = given.pop("proof", None)
    values = {name: check.value(name, spec["copy"][name], value) for name, value in given.items()}
    if proof is not None and not isinstance(proof, dict):
        check.wrong.append("needs the copy block 'proof' as a proof record")
    check.wrong += ["takes one picture in the picture slot %r" % name for name, ids in shown.items()
                    if not isinstance(ids, list) or len(ids) != 1]
    if block.startswith("closing-"):
        check.wrong += ["shows no price, and %r reads %r" % (name, text)
                        for name, text in check.texts if _PRICE.search(text)]
    if check.wrong:
        raise SectionError("close section %s %s" % (block, "; ".join(check.wrong)))

    if "proof" in spec["copy"]:
        values["proof"] = _proof(proof)
        if values["proof"] is None:
            return ""
    if "message" in values:  # the letter opens in large type; whatever follows its first paragraph is prose
        values["message_first"], values["message_rest"] = values["message"][0], values["message"][1:]
    for name, ids in shown.items():
        values[name] = image_slots.render_img(slots or {}, ids[0], css_class="sl-letter-image").replace(
            "<img ", '<img data-treatment="%s" ' % spec["pictures"][name]["treatment"], 1)
    values.update(block=block, section=html.escape(str(section)), ground=ground)
    return _fill(_read("templates", block + ".html"), values)
