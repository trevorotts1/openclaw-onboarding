#!/usr/bin/env python3
"""Write the conversion plan of one design system 2 page: <run_dir>/conversion-plan.json.

  python3 conversion_plan.py <run_dir> [--offer-line TEXT]... [--reassurance TEXT]
                             [--proof FILE] [--proof-strip] [--form-field NAME]...

The plan says what a visitor of this temperature gets on top of Trevor's page (rules.json), and
never touches the order of the sections: that is the copy spec's own sequence. It reads

  intake.json                 design_system (2, or this prints "not applicable"), page_kind,
                              copy_version, traffic_temperature (cold | warm | hot; nothing
                              recorded means cold), ad_match (the ad match brief, as an object or
                              a file in the run: its `promise` is the ad's promise) and the
                              handoff scripts/validate_handoff.py reads
  copy/internal-manuscript.md the buttons, their sections and their microcopy
  copy/public-copy.md         the approved words: a strip or a reassurance line holding anything
                              else is refused, and so is a line under a button that speaks about
                              the page itself or is two scraps joined by a mark
  copy/copy-manifest.json     offer_name, the headlines and step lines (a headline or a step
                              line that is two scraps joined by a mark is refused, and nothing
                              else is: never body text), and `parts.popup` (the form popup's
                              heading and its line, approved sentences or refused)

--offer-line     one approved sentence for the offer strip (default: the first approved sentence
                 after the opening section that names the offer)
--reassurance    the approved sentence under each button that has no microcopy of its own
--proof          the supplied proof record (the trust block's form); the proof strip is planned
                 only with a substantiated record AND --proof-strip, the launch asking for it
--form-field     a field the offer needs (default: the interest popup's own four)

What the plan could not settle is in its `needs` list and printed as NEEDS. The caller sets
`brand_flags` in the run's brand file: one button treatment is meant here, and the page check's
sameness rule must not punish it.

Exit 0 written or not applicable, 1 refused (nothing is written).
"""
import argparse
import importlib.util
import json
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
PLAN_FILE = "conversion-plan.json"
NOT_APPLICABLE = "not applicable: the run is design system 1"

# Skill 71 beside shared-utils: the repository, an installed skills folder, 999, or this folder
# vendored inside the skill.
_BASE = HERE.parents[3]
_PLACES = [_BASE / rel for rel in ("71-blackceo-signature-page", "blackceo-signature-page",
                                   ".claude/skills/blackceo-signature-page", ".")]
SKILL = next((p for p in _PLACES if (p / "scripts" / "page_kinds.py").is_file()), None)
if SKILL is None:
    raise ImportError("Skill 71 (71-blackceo-signature-page) is not installed beside shared-utils")
sys.path.insert(0, str(SKILL / "scripts"))
import page_kinds  # noqa: E402
import validate_copy_structure  # noqa: E402
import validate_handoff  # noqa: E402
import validate_page  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "sl_trust_block", HERE.parent / "trust_block" / "trust_block.py")
trust_block = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trust_block)

QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', " ": " "})


# How the page is built or works is an order to its builder, never a line for its visitor. Only what no
# offer's own words say is named here: "opens the checkout page", not "open your page every Monday".
ABOUT_THE_PAGE = re.compile(
    r"\b(?:no|zero|without(?: an?| any)?) (?:[\w-]+ ){0,2}forms?\b|\bforms? (?:here|on this page)\b"
    r"|\b(?:no|without(?: an?| any)?) (?:sign[- ]?ups?(?! (?:fee|cost|charge))|opt[- ]?ins?)\b"
    r"|\b(?:this|the|each|every) (?:button|pop-?up)\b|\b(?:checkout(?: page)?|forms?|pop-?up) opens\b"
    r"|\b(?:opens|(?:leads|goes|links|takes you|sends you|brings you) (?:\w+ )?to) (?:up )?(?:in )?"
    r"(?:(?:the|a|an|our) )?(?:(?:new|next|short|secure|sign-?up|registration|order|booking|payment) ){0,2}(?:checkout|forms?|page|pop-?up|window|tab|link)\b", re.I)
# A test or placeholder address (example.com, a .test name, localhost) is never a real checkout or button address.
TEST_ADDRESS = re.compile(r"^(?:www\.)?example\.(?:com|org|net)$|(?:^|\.)(?:test|example|invalid)$|^localhost$|^127\.0\.0\.1$", re.I)
JOINED_SCRAPS = re.compile(r"[;\u2014]|:(?!\d)|\s[-\u2013]\s")

def is_test_address(url):
    """True when url is empty, '#', or a test or placeholder address (example.com, .test, localhost). A fragment link
    to something on the same page ("#sign-up") is a real target, not a test address."""
    url = str(url or "").strip()
    if not url or url == "#":
        return True
    if url.startswith("#"):
        return False
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return not host or bool(TEST_ADDRESS.search(host))

# A line that only names our checkout page or the next page: with the page and the way there taken out of it, nothing is left.
NEXT_PAGE = re.compile(r"\b(?:checkout|(?:next|payment|order|booking) (?:page|step|screen))\b", re.I)
ON_THE_WAY = frozenset("a all an and at be booking by checkout click come comes complete continue do enter finish first for from go goes happens here in is it "
                       "just made make next now of on one only order our page paid pay paying payment pays press safely screen secure securely see simply step "
                       "take takes tap that the then there this to up we will with you your".split())


class PlanError(Exception):
    """A named refusal; nothing is written."""


def read_json(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanError(f"cannot read {Path(path).name}: {exc}")
    if not isinstance(doc, dict):
        raise PlanError(f"{Path(path).name} is not a JSON object")
    return doc


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise PlanError(f"cannot read {Path(path).name}: {exc}")


def is_design_system_2(intake):
    value = intake.get("design_system")
    if value not in (None, 1, "1", 2, "2"):
        raise PlanError(f"design_system is {value!r}; it is 1 or 2")
    return str(value) == "2"


def canonical_sections(kind, form):
    """Trevor's order: the copy spec's own sequence for this page kind and copy form."""
    try:
        return page_kinds.sequence(kind, form)
    except page_kinds.KindError as exc:
        raise PlanError(str(exc))


# ---- words ---------------------------------------------------------------------------------------
def norm(text):
    """The same words and punctuation with plain quotes and single spaces."""
    return " ".join(str(text).translate(QUOTES).split())


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+|(?<=[.!?][\"')])\s+", norm(text)) if s]


def approved_text(run_dir):
    """Every whole sentence of the approved copy, and every run of sentences that stand together."""
    lines = validate_page.copy_candidates(read_text(Path(run_dir) / "copy" / "public-copy.md"))
    lines = [sentences(validate_copy_structure.strip_formatting(line)) for line in lines]
    return {" ".join(line[start:end]) for line in lines
            for start in range(len(line)) for end in range(start + 1, len(line) + 1)}


def refuse_unapproved(what, lines, approved):
    for line in lines:
        if norm(line) not in approved:
            raise PlanError(f"{what}: {line!r} is not a sentence of the approved copy "
                            "(copy/public-copy.md); only approved sentences may be used, whole")


def refuse_unfit_small_print(lines):
    """The small print under a button is true words for the visitor, in finished English, or it is refused."""
    lines = list(dict.fromkeys(lines))
    built = [repr(line) for line in lines if ABOUT_THE_PAGE.search(line)]
    named = [repr(line) for line in lines if NEXT_PAGE.search(line) and not ABOUT_THE_PAGE.search(line)
             and set(re.findall(r"[^\W_]+", line.casefold())) <= ON_THE_WAY]
    joined = [repr(line) for line in lines if JOINED_SCRAPS.search(line)]
    wrong = []
    if built:
        wrong.append(f"{', '.join(built)} says how the page is built or works. Say what the visitor gets, "
                     "does or pays next, in words a visitor would use")
    if named:
        wrong.append(f"{', '.join(named)} only names our checkout page or the next page. Say what the visitor gets, "
                     "like 'Pay next, and your place is yours.'")
    if joined:
        wrong.append(f"{', '.join(joined)} is two scraps joined by a mark. Write one finished sentence "
                     "about one thing, with no semicolon, colon or dash")
    if wrong:
        raise PlanError("the line under a button: " + ". And ".join(wrong))


def refuse_half_sentences(lines, what):
    """A headline or a step line is one finished sentence, as a line under a button is: never two scraps joined by a mark."""
    joined = [repr(line) for line in lines if JOINED_SCRAPS.search(line)]
    if joined:
        raise PlanError(f"{what}: {', '.join(joined)} is two scraps joined by a mark. Write one finished sentence "
                        "about one thing, with no semicolon, colon or dash")


def manifest_words(manifest, approved):
    """The form popup's heading and its one line from `parts.popup`: approved sentences, whole or refused."""
    part = (manifest.get("parts") or {}).get("popup") if isinstance(manifest.get("parts"), dict) else None
    if not isinstance(part, dict):
        return {}
    kept = {}
    for name, what in (("heading", "the popup's heading"), ("line", "the popup's line")):
        value = part.get(name)
        if value is None:
            continue
        if not isinstance(value, str) or not norm(value):
            raise PlanError(f"{what} in copy/copy-manifest.json is not one sentence of the approved copy")
        kept[name] = norm(value)
        refuse_unapproved(what, [kept[name]], approved)
    return kept


def manifest_headlines(manifest):
    lines = [block["headline"] for block in (manifest.get("copy") or {}).values()
             if isinstance(block, dict) and isinstance(block.get("headline"), str)]
    parts = manifest.get("parts") if isinstance(manifest.get("parts"), dict) else {}
    closing = (parts.get("closing") or {}).get("headline") if isinstance(parts.get("closing"), dict) else None
    if isinstance(closing, str):
        lines.append(closing)
    popup = parts.get("popup") if isinstance(parts.get("popup"), dict) else {}
    if isinstance(popup.get("heading"), str):
        lines.append(popup["heading"])
    return lines


def manifest_steps(manifest):
    return [item["text"] for block in (manifest.get("copy") or {}).values() if isinstance(block, dict)
            for value in block.values() if isinstance(value, list) for item in value
            if isinstance(item, dict) and "number" in item and isinstance(item.get("text"), str)]


def words(text):
    return re.findall(r"[^\W_]+(?:['.,:][^\W_]+)*|[$€£%&+#]", norm(text).casefold())


def holds_promise(promise, blocks):
    """True when the promise stands in the text blocks word for word. Its sentences may sit in
    neighbouring blocks (headline, then the line under it); a sentence is never split over two."""
    page = " | ".join(" ".join(words(block)) for block in blocks)
    parts = [re.escape(" ".join(words(s))) for s in sentences(promise) if words(s)]
    return bool(parts) and re.search(
        r"(?<!\S)" + r"(?: \|)? ".join(parts) + r"(?!\S)", page) is not None


# ---- the parts of the plan -----------------------------------------------------------------------
def temperature_of(intake):
    value = str(intake.get("traffic_temperature") or "").strip().lower()
    if value in ("", "unknown"):
        return RULES["default_temperature"]
    if value not in RULES["temperatures"]:
        raise PlanError(f"traffic_temperature {value!r} is not one of "
                        f"{', '.join(RULES['temperatures'])}")
    return value


def ad_promise(run_dir, intake):
    """The ad's promise from the run's ad match brief; None when the run has no brief."""
    brief = intake.get("ad_match")
    if not brief:
        return None
    if isinstance(brief, str):
        brief = read_json(Path(run_dir) / brief)
    promise = brief.get("promise") if isinstance(brief, dict) else None
    if not (isinstance(promise, str) and words(promise)):
        raise PlanError("the ad match brief names no promise: the ad's own words are asked for, "
                        "never invented")
    return norm(promise)


def main_action(intake):
    """The page's one action. `target` is the checkout address or the form's object id; None when
    intake recorded it as missing, or when folded levels give each level its own checkout."""
    route = validate_handoff.handoff_route(intake)
    if route.get("error"):
        raise PlanError(route["error"])
    handoff = intake.get("funnel_handoff")
    handoff = handoff if isinstance(handoff, dict) else {}
    if route["action"] == validate_handoff.FORM_ROUTE:
        form = handoff.get("form") if isinstance(handoff.get("form"), dict) else {}
        return {"type": "form", "target": form.get("form_id") or None, "name": form.get("name")}
    if (intake.get("launch") or {}).get("journey_mode") == "folded_levels":
        return {"type": "checkout", "target": None}

    def record(key):
        found = validate_handoff.recorded(intake, handoff, key)
        return found if isinstance(found, dict) else {}
    result = record("checkout_result")
    return {"type": "checkout",
            "target": (result.get("read_back_url") or result.get("native_page_url")
                       or validate_handoff.declared_checkout(intake, handoff)
                       or record("checkout_attestation").get("url") or None)}


def field_name(text):
    return re.sub(r"\W+", "_", str(text).strip()).lower()


def manuscript_buttons(units):
    buttons = []
    for unit in units:
        if unit.kind == "cta_button":
            buttons.append({"section": unit.section, "label": norm(unit.text), "reassurance": None})
        elif (unit.kind == "cta_microcopy" and buttons
              and buttons[-1]["section"] == unit.section and not buttons[-1]["reassurance"]):
            buttons[-1]["reassurance"] = norm(unit.text)
    return buttons


def default_offer_lines(units, offer_name, first, approved):
    for unit in units:
        if unit.section == first or unit.kind.startswith("cta_") or not offer_name:
            continue
        for line in sentences(unit.text):
            if offer_name.casefold() in line.casefold() and line[-1] in ".!?" and line in approved:
                return [line]
    raise PlanError("the offer strip has no words: name approved sentences with --offer-line")


def proof_strip(proof, asked):
    """(the proof strip or None, why)."""
    if not proof or trust_block.render_trust_block(proof)["state"] != "present":
        return None, "no substantiated proof record was supplied"
    if not asked:
        return None, "the launch did not ask for a proof strip"
    kept = {kind: [item for item in proof.get(kind) or [] if item.get("source_ref")]
            for kind in ("testimonials", "credentials", "counts")}
    return dict(RULES["proof_strip"], proof=kept), "supplied proof, asked for by the launch"


def build_plan(run_dir, offer_lines=(), reassurance=None, proof=None, proof_asked=False,
               form_fields=()):
    run_dir = Path(run_dir)
    intake = read_json(run_dir / "intake.json")
    if not is_design_system_2(intake):
        raise PlanError(NOT_APPLICABLE)
    kind, form = page_kinds.normalize(intake.get("page_kind")), intake.get("copy_version")
    sections = canonical_sections(kind, form)
    spec = read_json(page_kinds.SPEC_DIR / f"{form}-v6.json")
    temperature = temperature_of(intake)
    approved = approved_text(run_dir)
    units, _, _ = validate_copy_structure.parse_manuscript(
        read_text(run_dir / "copy" / "internal-manuscript.md"))
    manifest_file = run_dir / "copy" / "copy-manifest.json"
    manifest = read_json(manifest_file) if manifest_file.is_file() else {}
    refuse_half_sentences(manifest_headlines(manifest), "the headline")
    refuse_half_sentences(manifest_steps(manifest), "the step line")

    buttons = manuscript_buttons(units)
    if [b["section"] for b in buttons] != spec["cta_map"]["required_in_sections"]:
        raise PlanError(f"the manuscript's buttons sit in sections {[b['section'] for b in buttons]}; "
                        f"the copy spec puts them in {spec['cta_map']['required_in_sections']}")
    shared = norm(reassurance) if reassurance else next(
        (b["reassurance"] for b in buttons if b["reassurance"]), None)
    for button in buttons:
        button["reassurance"] = button["reassurance"] or shared
    refuse_unfit_small_print(b["reassurance"] for b in buttons if b["reassurance"])
    refuse_unapproved("reassurance line", {b["reassurance"] for b in buttons} - {None}, approved)
    needs = [] if buttons[0]["reassurance"] else [
        "no approved reassurance line for the buttons: name one approved sentence with --reassurance"]

    added = {name: dict(part) for name, part in RULES["additions"][kind][temperature].items()}
    if "offer_strip" in added:
        lines = [norm(line) for line in offer_lines]
        if not lines:
            lines = default_offer_lines(units, manifest.get("offer_name"), sections[0], approved)
        refuse_unapproved("offer strip", lines, approved)
        added["offer_strip"]["lines"] = lines
    if "registration_strip" in added:  # the page's own closing strip, once more
        added["registration_strip"].update(label=buttons[-1]["label"],
                                           reassurance=buttons[-1]["reassurance"])
    if "sticky_button" in added:
        added["sticky_button"]["label"] = buttons[0]["label"]
    strip, proof_reason = proof_strip(proof, proof_asked)

    promise = ad_promise(run_dir, intake)
    opening = [u.text for u in units if u.section == sections[0]]
    if promise and not holds_promise(promise, opening):
        needs.append(f"the opening section of the approved copy does not hold the ad's promise "
                     f"word for word: {promise!r}")
    action = main_action(intake)
    popup = run_dir / "launch" / "popup-config.json"
    popup = read_json(popup) if popup.is_file() else {}
    fields = list(form_fields) or popup.get("fields") or RULES["form"]["fields"]
    fields = [field_name(field) for field in fields]
    form_plan = None
    if action["type"] == "form":
        form_plan = {"fields": fields, **({"consent": popup["consent"]} if popup.get("consent") else {})}
        popup_words = manifest_words(manifest, approved)
        if popup_words.get("heading"):
            form_plan["heading"] = popup_words["heading"]
        if popup_words.get("line"):
            form_plan["intro"] = popup_words["line"]
    return {
        "schema": "skill71-conversion-plan/v1",
        "page_kind": kind,
        "copy_version": form,
        "temperature": temperature,
        "sections": sections,
        "section_children": {parent: child["ids"] for parent, child in
                             spec["containment"]["child_sections"].items()},
        "action": action,
        "buttons": buttons,
        "first_phone_screen": ["headline", "button"] + (
            ["offer_strip"] if added.get("offer_strip", {}).pop("on_first_screen", False) else []),
        "offer_strip": added.get("offer_strip"),
        "registration_strip": added.get("registration_strip"),
        "sticky_button": added.get("sticky_button"),
        "proof_strip": strip,
        "proof_strip_reason": proof_reason,
        "ad_promise": promise,
        "form": form_plan,
        "look_pictures": ["open_form"] if action["type"] == "form" else [],
        "brand_flags": {"layout_thresholds": {"single_cta_design": True}},
        "needs": needs,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--offer-line", action="append", default=[])
    parser.add_argument("--reassurance")
    parser.add_argument("--proof", type=Path)
    parser.add_argument("--proof-strip", action="store_true")
    parser.add_argument("--form-field", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        if not is_design_system_2(read_json(args.run_dir / "intake.json")):
            print(NOT_APPLICABLE)
            return 0
        plan = build_plan(args.run_dir, args.offer_line, args.reassurance,
                          read_json(args.proof) if args.proof else None, args.proof_strip,
                          args.form_field)
    except PlanError as exc:
        print(f"REFUSED: {exc}")
        return 1
    (args.run_dir / PLAN_FILE).write_text(
        json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    parts = [name for name in RULES["part_blocks"] if plan[name]]
    print(f"wrote {PLAN_FILE}: {plan['page_kind']} page, {plan['temperature']} visitor, "
          f"added: {', '.join(parts) or 'nothing'}")
    print(f"proof strip: {'planned' if plan['proof_strip'] else 'none'}, {plan['proof_strip_reason']}")
    for need in plan["needs"]:
        print(f"NEEDS: {need}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
