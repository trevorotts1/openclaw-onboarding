#!/usr/bin/env python3
"""The look: a page's pictures scored against the written standard.

  visual_check.py packet     <run_dir> [--picture ROLE=PATH ...] [--conversion-plan FILE]
                                       [--ad-match FILE] [--builder-session ID]
  visual_check.py sight-test <run_dir> --word WORD
  visual_check.py verify     <run_dir>

Each command takes one of two switches:
  --look-only   score a page of any design system from pictures the caller names
                (--picture full-390=PATH --picture full-1440=PATH, and the open form as
                form-390 / form-1440); PATH sits inside <run_dir>, which may be any folder, and
                the picture is 390 or 1440 wide, or a whole multiple of it
  --live        score the two live pictures Skill 71 saves at ghl-install-test

Without --look-only a run whose intake.json does not say design_system 2 prints
"not applicable" and exits 0.

packet      gathers the pictures, the standard (references/visual-standard.json), the
            conversion plan and the ad match brief into private/visual-check/<stage>/packet.json,
            and draws a fresh sight-test picture. A new packet clears the last one.
sight-test  checks the word the reviewer read off that picture. One wrong or missing word closes
            the packet: "no model here can see pictures", and no score is accepted for it.
verify      reads the reviewer's receipts (Review Receipt v2, written by write_review.py as
            visual-check-1, -2 and, when asked for, -3, with packet.json as the artifact),
            applies the pass rule and writes private/visual-check/<stage>/result.json. The average
            always covers every line of the page: a line this packet does not ask for keeps its
            score from the last round before it (round-N.json, written by visual_repair.py). Where
            nothing but reasons is refused, result.json names them under notes_to_write_again.

This script calls no model and never invents a score.
Exit codes: 0 passed or not applicable, 1 did not pass, 2 usage error.
"""
import argparse
import hashlib
import json
import math
import re
import secrets
import shutil
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import page_kinds  # noqa: E402
import render_page  # noqa: E402
import stage_gate  # noqa: E402
import write_review  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
STANDARD = SKILL_ROOT / "references" / "visual-standard.json"
LETTERS = SKILL_ROOT / "assets" / "visual-standards" / "sight-test" / "letters.json"
NO_SIGHT = "no model here can see pictures"
SCREENS = {390: 844, 1440: 900}  # page width: height of its first screen
LIVE_PICTURES = {390: "ghl-install-test/evidence/mobile.png",
                 1440: "ghl-install-test/evidence/desktop.png"}
POPUP = re.compile(r'(<[^>]*\bsl-popup-overlay\b[^>]*?)\s+hidden(?:="[^"]*")?(?=[\s>])')
PAGE_START = re.compile(r"(?is)\A(?:\s|<!--.*?-->|<!doctype[^>]*>|<html\b[^>]*>|<head\b[^>]*>)*")
STEPS = [
    "Work in your own session, never the session that built the page.",
    "Open sight_test.picture and read the word on it, then run: python3 scripts/visual_check.py "
    "sight-test <run_dir>{flag} --word <the word>. There is one try: never guess, and never take "
    "the word from anywhere but the picture.",
    "Open every picture in pictures, the parts of the full page included.",
    "Score every line in lines_to_score, and no other, from 0 to 10 against standard.lines. Give each score a "
    "reason of 40 characters or more that says what you saw and where on the page: 'section 4', "
    "'part 2' or one of standard.places.",
    "Write it with: python3 scripts/write_review.py <run_dir> {stage} visual-check-1 --artifact "
    "{packet} --author-session <builder_session> --scores '<json>' --verdict pass|fail "
    "--performed-check '<what you did>' --next-current-artifact '<what this look advances>'. Name "
    "any of standard.automatic_fails you saw in --automatic-failures. The verdict is about the lines "
    "you scored and what you saw; leave the average to verify, which works it out over every line of "
    "the page, those scored in an earlier round included.",
    "Look a second time from the start, without opening the first receipt, and write visual-check-2.",
    "Run: python3 scripts/visual_check.py verify <run_dir>{flag}. Write visual-check-3 only when it "
    "asks for a third look.",
]


class Refusal(Exception):
    """A named reason to stop; nothing passes."""


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal(f"cannot read {path.name}: {exc}")


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def unknown(session):
    return stage_gate._is_placeholder_session(session)


def intake(run_dir):
    path = run_dir / "intake.json"
    data = load_json(path) if path.exists() else {}
    if not isinstance(data, dict):
        raise Refusal("intake.json is not a JSON object")
    return data


def design_system(run_dir):
    value = intake(run_dir).get("design_system")
    if value in (None, 1, "1"):
        return 1
    if value in (2, "2"):
        return 2
    raise Refusal(f"intake.json design_system is {value!r}; it is 1 or 2")


def packet_folder(run_dir, stage):
    return run_dir / "private" / "visual-check" / stage


# ---------------------------------------------------------------- packet

def picture(run_dir, role, path):
    from PIL import Image
    if not path.resolve().is_relative_to(run_dir):
        raise Refusal(f"picture {role}: {path.name} is not inside the run folder")
    try:
        with Image.open(path) as im:
            im.load()
            width, height = im.size
    except (OSError, SyntaxError):  # Pillow raises SyntaxError for some broken PNG files
        raise Refusal(f"picture {role}: {path.name} is missing or is not a picture")
    return {"role": role, "path": path.resolve().relative_to(run_dir).as_posix(),
            "sha256": write_review.sha256_file(path), "width": width, "height": height}


def first_screen(run_dir, folder, role, full):
    """The packet's picture `role`: the first screen of `full`, cut to its own file."""
    from PIL import Image
    entry, width = picture(run_dir, role, full), int(role.rpartition("-")[2])
    with Image.open(full) as im:
        im.crop((0, 0, im.width, min(im.height, round(entry["width"] * SCREENS[width] / width)))).save(folder / f"{role}.png")
    return picture(run_dir, role, folder / f"{role}.png")


def cut(run_dir, folder, width, full):
    """The first screen alone, the full page, and the full page in parts of two screens: a model
    is shown a very tall picture too small to read."""
    entry = picture(run_dir, f"full-{width}", full)
    parts = render_page.split_parts(full, folder / f"full-{width}", 2 * round(entry["width"] * SCREENS[width] / width))
    return ([first_screen(run_dir, folder, f"first-{width}", full), entry]
            + [picture(run_dir, f"full-{width}-{p.stem}", p) for p in parts])


def render(folder, name, html):
    """{width: full-page picture}, one render_page call per width so each page is drawn on a
    screen of its own height."""
    made, usual = {}, render_page.VIEWPORT_HEIGHT
    try:
        for width, height in SCREENS.items():
            render_page.VIEWPORT_HEIGHT = height
            out = folder / "render" / f"{name}-{width}"
            if render_page.main([str(html), "--out", str(out), "--widths", str(width)]) != 0:
                raise Refusal(f"render_page.py could not picture {html.name} at {width} px")
            made[width] = out / f"{width}.png"
    finally:
        render_page.VIEWPORT_HEIGHT = usual
    return made


def open_form_page(folder, page):
    """A copy of the page with the shared popup (interest_popup) open over the first screen, or
    None when the page has no such popup."""
    text, found = POPUP.subn(r"\1", page.read_text(encoding="utf-8"))
    if not found:
        return None
    head = (f'<base href="{page.parent.resolve().as_uri()}/"><style>html,body{{height:100vh'
            "!important;min-height:0!important;overflow:hidden!important}</style>")
    out = folder / "open-form.html"
    out.write_text(PAGE_START.sub(lambda m: m.group(0) + head, text, count=1), encoding="utf-8")
    return out


def draw_word(word, path):
    from PIL import Image, ImageDraw
    letters, cell = load_json(LETTERS), 18
    im = Image.new("RGB", ((6 * len(word) + 3) * cell, 11 * cell), "white")
    draw = ImageDraw.Draw(im)
    for i, letter in enumerate(word):
        for y, row in enumerate(letters[letter]):
            for x, dot in enumerate(row):
                if dot == "1":
                    left, top = (2 + 6 * i + x) * cell, (2 + y) * cell
                    draw.rectangle([left, top, left + cell - 1, top + cell - 1], fill="black")
    im.save(path)


def new_word():
    """Seven letters, never the same one twice in a row, which a model that sees can read as one letter.
    Two tries at such a word are harder to guess than one try at any six letters."""
    letters, word = sorted(load_json(LETTERS)), ""
    while len(word) < 7:
        word += secrets.choice([x for x in letters if x != word[-1:]])
    return word


def word_hash(salt, word):
    return hashlib.sha256((salt + "".join(word.split()).upper()).encode("utf-8")).hexdigest()


def brief(run_dir, given, recorded):
    """The JSON a flag names, else what the run recorded (the object itself or a path in the run)."""
    value = given or recorded
    if not value or isinstance(value, dict):
        return value or None
    return load_json(Path(given) if given and Path(given).exists() else run_dir / value)


def page_lines(standard, ad_match):
    """Every line this page is scored on."""
    return [x["id"] for x in standard["lines"] if ad_match or x.get("only_with") != "ad_match"]


def cmd_packet(args, run_dir, stage):
    folder = packet_folder(run_dir, stage)
    roles = [f"form-{w}" for w in SCREENS] + ([f"full-{w}" for w in SCREENS] if args.look_only else [])
    given = {}
    for item in args.picture:
        role, _, path = item.partition("=")
        if args.live or role not in roles or not path:
            raise Refusal(f"--picture {item!r} is not taken here; this look takes "
                          + ("no --picture" if args.live else "ROLE=PATH with ROLE " + ", ".join(roles)))
        given[role] = Path(path) if Path(path).exists() else run_dir / path
        if given[role].resolve().is_relative_to(folder):
            raise Refusal(f"picture {role} sits in {folder.name}/, which a new packet clears; move it")
        width, wanted = picture(run_dir, role, given[role])["width"], int(role.rpartition("-")[2])
        if width % wanted:
            raise Refusal(f"picture {role} is {width} px wide; it must be {wanted} px or a whole multiple")
    missing = [f"--picture full-{w}=PATH" for w in SCREENS if args.look_only and f"full-{w}" not in given]
    if missing:
        raise Refusal("--look-only needs " + " and ".join(missing))
    builder = (args.builder_session or write_review.reviewer_session_from_env()
               or write_review.receipt_author_session(run_dir, "responsive-html"))
    if unknown(builder):
        raise Refusal("the builder session is unknown; name it with --builder-session")

    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    page, form = None, "shown in the form-390 and form-1440 pictures"
    if args.live:
        full = {w: run_dir / rel for w, rel in LIVE_PICTURES.items()}
        form = "not pictured: the live look has the two live pictures only"
    elif args.look_only:
        full = {w: given[f"full-{w}"] for w in SCREENS}
    else:
        page = run_dir / "responsive-html" / "index.html"
        if not page.is_file():
            raise Refusal("responsive-html/index.html is missing: there is no built page to picture")
        full = render(folder, "full", page)
        opened = open_form_page(folder, page)
        if opened:
            given = {**{f"form-{w}": shot for w, shot in render(folder, "form", opened).items()}, **given}
    pictures = [p for w in SCREENS for p in cut(run_dir, folder, w, full[w])]
    forms = [f"form-{w}" for w in SCREENS if f"form-{w}" in given]
    # The open form stands over the first screen: on a page many screens tall it is too small to read.
    # cut_from: the fingerprint of the picture it was cut from, for a caller that made that picture.
    pictures += [{**first_screen(run_dir, folder, role, given[role]), "cut_from": write_review.sha256_file(given[role])}
                 for role in forms]
    if not args.live and len(forms) < len(SCREENS):
        kind = None if args.look_only else page_kinds.declared(run_dir, {})
        if kind and page_kinds.entry(kind)["action"] == "form":
            raise Refusal("this page's buttons open a form and the open form is not pictured at both "
                          "widths; add --picture form-390=PATH --picture form-1440=PATH")
        form = "not pictured at both widths; if the page has a form, line 16 cannot score above 5"

    plan = brief(run_dir, args.conversion_plan,
                 "conversion-plan.json" if (run_dir / "conversion-plan.json").exists() else None)
    if plan is None and not args.look_only:
        raise Refusal("conversion-plan.json is missing; a design system 2 page is looked at with its "
                      "conversion plan (--conversion-plan FILE)")
    ad_match = brief(run_dir, args.ad_match, intake(run_dir).get("ad_match"))

    word = new_word()
    salt = secrets.token_hex(16)
    draw_word(word, folder / "sight-test.png")
    standard = load_json(STANDARD)
    flag = " --look-only" if args.look_only else " --live" if args.live else ""
    rel = (folder / "packet.json").relative_to(run_dir).as_posix()
    write_json(folder / "packet.json", {
        "schema": "skill71-look-packet/v1", "stage": stage, "made_at": now(),
        "builder_session": builder,
        "steps": [s.format(flag=flag, stage=stage, packet=rel) for s in STEPS],
        "sight_test": {**picture(run_dir, "sight-test", folder / "sight-test.png"),
                       "salt": salt, "word_sha256": word_hash(salt, word)},
        "pictures": pictures, "open_form": form,
        "page": page and {"path": "responsive-html/index.html", "sha256": write_review.sha256_file(page)},
        "conversion_plan": plan, "ad_match": ad_match,
        "lines_to_score": page_lines(standard, ad_match),
        "standard": standard})
    print(f"PACKET: {rel} ({len(pictures)} pictures, builder session {builder})")
    print(f"open form: {form}")
    print("The reviewer, in another session, opens the packet and follows its steps.")
    return 0


# ---------------------------------------------------------------- sight test

def sight_record(folder, packet_sha):
    path = folder / "sight-test.json"
    record = load_json(path) if path.exists() else {}
    if record.get("packet_sha256") != packet_sha:
        record = {"packet_sha256": packet_sha, "failed": None, "passed": {}}
    return record


def cmd_sight_test(args, run_dir, stage):
    folder = packet_folder(run_dir, stage)
    packet = load_json(folder / "packet.json")
    record = sight_record(folder, write_review.sha256_file(folder / "packet.json"))
    session = write_review.reviewer_session_from_env()
    if unknown(session):
        raise Refusal("the reviewer session is unknown; run the sight test from a session that has a name")
    test = packet["sight_test"]
    if not record["failed"] and word_hash(test["salt"], args.word) != test["word_sha256"]:
        record["failed"] = {"session": session, "at": now()}
    if not record["failed"]:
        record["passed"].setdefault(session, now())
    write_json(folder / "sight-test.json", record)
    if record["failed"]:
        print(NO_SIGHT)
        print("- the sight-test word was wrong or missing; no score is accepted for this packet")
        return 1
    print("PASS: the reviewer can see pictures; score the page now")
    return 0


# ---------------------------------------------------------------- verify

def place_words(text):
    """A text as places are compared: "Top-of-page" and "the top of the page" are one place."""
    return " ".join(word for word in re.split(r"[\s_\-\u2010-\u2015]+", text.casefold()) if word not in ("the", "a", "an"))


def reason_problem(note, places):
    note = " ".join(note.split()) if isinstance(note, str) else ""
    if len(note) < write_review.MIN_NOTE_CHARS:
        return f"its reason is {len(note)} characters; {write_review.MIN_NOTE_CHARS} are needed"
    where = r"(?:sections?|parts?) \d+[a-z]?|" + "|".join(re.escape(place_words(p)) for p in places)
    if not re.search(rf"(?<!\w)(?:{where})(?!\w)", place_words(note)):
        return "its reason names no place on the page ('section 4', 'part 2' or one of standard.places)"
    return None


def refused_notes(receipt, packet):
    """{line: why its reason is refused}."""
    criteria = receipt.get("criteria")
    criteria = criteria if isinstance(criteria, dict) else {}
    return {line: problem for line in packet["lines_to_score"] if isinstance(criteria.get(line), dict)
            and (problem := reason_problem(criteria[line].get("note"), packet["standard"]["places"]))}


def receipt_problems(receipt, packet, builders):
    """Why this receipt cannot be used at all."""
    bad = []
    reviewer = receipt.get("reviewer_session")
    if unknown(receipt.get("author_session")):
        bad.append("the builder session is unknown")
    if unknown(reviewer):
        bad.append("the reviewer session is unknown")
    elif reviewer.strip() in builders | {str(receipt.get("author_session")).strip()}:
        bad.append("the reviewer session is the builder session")
    elif receipt.get("independent_review") is not True:
        bad.append("it is not marked an independent review")
    if (receipt.get("verdict") not in ("pass", "fail")
            or not isinstance(receipt.get("reviewed_at"), str)
            or not isinstance(receipt.get("specific_defects"), list)):
        bad.append("it is not a complete Review Receipt v2")
    if not isinstance(receipt.get("automatic_failures"), list):
        bad.append("the model left out its list of automatic failures")
    criteria = receipt.get("criteria")
    criteria = criteria if isinstance(criteria, dict) else {}
    wanted = packet["lines_to_score"]
    if set(criteria) != set(wanted):
        bad.append("it must score exactly the packet's lines; missing: "
                   + (", ".join(x for x in wanted if x not in criteria) or "none") + "; not asked for: "
                   + (", ".join(sorted(set(criteria) - set(wanted))) or "none"))
    for line in wanted:
        entry = criteria.get(line)
        if not isinstance(entry, dict):
            continue
        score = entry.get("score")
        # "0 <= score <= 10" is false for NaN, which json.loads accepts.
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 10:
            bad.append(f"{line}: {score!r} is not a score from 0 to 10")
    return bad + [f"{line}: {problem}" for line, problem in refused_notes(receipt, packet).items()]


def prior_round_file(folder, packet, packet_sha):
    """The last round before this packet, named by the packet's own bound digest when it names one.

    A round file changed after the packet bound it is refused, not trusted."""
    bound = packet.get("prior_round")
    if bound is not None:
        name = bound.get("file") if isinstance(bound, dict) else None
        path = folder / str(name or "")
        if not name or path.parent != folder or not path.is_file():
            raise Refusal("the earlier round this packet names is missing or changed since the packet was made; "
                          "make a new packet and score every line")
        if write_review.sha256_file(path) != bound.get("sha256"):
            raise Refusal("the earlier round this packet names is missing or changed since the packet was made; "
                          "make a new packet and score every line")
        return load_json(path)
    before = [doc for path in sorted(folder.glob("round-*.json"))
              if (doc := load_json(path)).get("packet_sha256") != packet_sha]
    return before[-1] if before else None

def earlier_scores(folder, packet, packet_sha):
    """{look: {line: score}} of the page's lines this packet does not ask for, from the last round before it.

    A look keeps its own scores where that round counted it. One that was not counted, or not taken,
    gets the lowest score a counted look gave, because only counted looks count."""
    kept = [x for x in page_lines(packet["standard"], packet["ad_match"]) if x not in packet["lines_to_score"]]
    if not kept:
        return {1: {}, 2: {}, 3: {}}
    prior = prior_round_file(folder, packet, packet_sha)
    try:
        counted = {n: prior["scores"][str(n)] for n in prior["counted"]}
        lowest = {line: min(sheet[line] for sheet in counted.values()) for line in kept}
        return {n: {line: counted.get(n, lowest)[line] for line in kept} for n in (1, 2, 3)}
    except (IndexError, KeyError, TypeError, ValueError):
        raise Refusal("this packet asks for some lines only and no earlier round holds the scores of the others; "
                      "make a new packet and score every line")


def average(sheet):
    """The look's mean, unrounded: the pass rule compares this number itself."""
    return statistics.fmean(sheet.values())


def shown_average(value, mark):
    """The average as the report shows it: four places, and a failing mean is never rounded up to the mark."""
    if value < mark and round(value, 4) >= mark:
        return math.floor(value * 10000) / 10000
    return round(value, 4)


def changed_files(run_dir, packet):
    """Everything the reviewer saw must still be what is on disk."""
    bad = []
    for item in [packet["sight_test"], *packet["pictures"]] + ([packet["page"]] if packet["page"] else []):
        path = run_dir / item["path"]
        if not path.is_file():
            bad.append(f"{item['path']} is gone; make a new packet and look again")
        elif write_review.sha256_file(path) != item["sha256"]:
            bad.append(f"{item['path']} is not the file that was looked at; make a new packet and look again")
    return bad


def look(run_dir, stage, folder):
    """The result of the look as a dict; status is passed, failed, third_look_needed, no_sight or refused."""
    packet = load_json(folder / "packet.json")
    packet_sha = write_review.sha256_file(folder / "packet.json")
    packet_rel = (folder / "packet.json").relative_to(run_dir).as_posix()
    result = {"schema": "skill71-look-result/v1", "stage": stage, "checked_at": now(),
              "packet": packet_rel, "packet_sha256": packet_sha, "pictures": packet["pictures"],
              "averages": {}, "scores": {}, "counted": [], "failing_lines": [], "automatic_fails": []}
    paper = {}  # the refused reasons of each look

    def done(status, reasons):
        # Only a reader's paper is at fault, never its marks: visual_repair.py asks that reader once more.
        notes = {name: lines for name, lines in paper.items() if lines}
        again = {"notes_to_write_again": notes} if status == "refused" and sum(map(len, notes.values())) == len(reasons) else {}
        return {**result, "status": status, "reasons": reasons, **again}

    sight = sight_record(folder, packet_sha)
    if sight["failed"] or not sight["passed"]:
        return done("no_sight", ["the sight-test word was wrong or missing; no score is accepted for this packet"])
    stale = changed_files(run_dir, packet)
    if packet["standard"] != load_json(STANDARD):
        stale.append("the written standard changed after this packet was made; make a new packet")
    if intake(run_dir).get("ad_match") and not packet["ad_match"]:
        stale.append("the run has an ad match brief this packet does not hold; make a new packet")
    if stale:
        return done("refused", stale)

    builders = {s.strip() for s in (packet["builder_session"],
                                    write_review.receipt_author_session(run_dir, "responsive-html"),
                                    write_review.receipt_author_session(run_dir, stage)) if s}
    rule = packet["standard"]["pass_rule"]

    def read(number):
        """(receipt, reasons it cannot be used)"""
        name = f"visual-check-{number}"
        path = run_dir / "private" / "reviews" / stage / f"{name}.review.json"
        if not path.is_file():
            return None, [f"{name} is missing: the page is looked at twice"]
        receipt = load_json(path)
        if (not isinstance(receipt, dict) or receipt.get("artifact") != packet_rel
                or receipt.get("artifact_sha256") != packet_sha):
            return None, [f"{name} was not written for this packet; look again"]
        bad = receipt_problems(receipt, packet, builders)
        if bad:
            paper[name] = refused_notes(receipt, packet)
        else:
            seen_at = sight["passed"].get(receipt["reviewer_session"].strip())
            if not seen_at:
                bad.append(f"{NO_SIGHT}: its session passed no sight test")
            elif str(receipt.get("reviewed_at")) < seen_at:  # both UTC, to the second
                bad.append("it was written before its session passed the sight test")
        return receipt, [f"{name}: {b}" for b in bad]

    try:
        earlier = earlier_scores(folder, packet, packet_sha)
    except Refusal as exc:
        return done("refused", [str(exc)])

    def given(number):
        """The scores this look gave in this round."""
        return {line: entry["score"] for line, entry in looks[number]["criteria"].items()}

    def sheet(number):
        """The newest score of every line of the page from this look."""
        return {**earlier[number], **given(number)}

    looks, refused = {}, []
    for number in (1, 2):
        looks[number], bad = read(number)
        refused += bad
    if refused:
        return done("refused", refused)
    means, averages, scores = {}, result["averages"], result["scores"]
    scores.update({n: sheet(n) for n in looks})
    means.update({n: average(s) for n, s in scores.items()})
    averages.update({n: shown_average(v, rule["average"]) for n, v in means.items()})
    counted = [1, 2]
    # The twice-then-middle guard of shared-utils/page_qc.py. Not imported: the 999 repository
    # carries this skill without that file. test_visual_check.py holds the two to one rule.
    # Only the lines scored in this round: over the whole page, kept scores would hide any disagreement.
    apart = {n: round(average(given(n)), 4) for n in looks}
    # round(): 9.3 - 7.8 is 1.5000000000000009, and that is a spread of 1.5.
    if round(abs(apart[1] - apart[2]), 4) > rule["spread"]:
        looks[3], bad = read(3)
        if looks[3] is None:
            return done("third_look_needed", [
                f"the two averages of the lines scored in this round are {apart[1]:g} and {apart[2]:g}, "
                f"more than {rule['spread']:g} apart: take a third look and write visual-check-3; the middle one will count"])
        if bad:
            return done("refused", bad)
        scores[3] = sheet(3)
        means[3] = average(scores[3])
        averages[3] = shown_average(means[3], rule["average"])
        apart[3] = round(average(given(3)), 4)
        counted = [sorted(apart, key=apart.get)[1]]
    result["counted"] = counted

    reasons = []
    # An automatic fail is something seen, not a score, so it counts from every look.
    for number, receipt in looks.items():
        for fail in receipt["automatic_failures"]:
            result["automatic_fails"].append({"look": number, "fail": fail})
            reasons.append(f"look {number}: automatic fail: {fail}")
    for number in counted:
        for line, score in scores[number].items():
            entry = looks[number]["criteria"].get(line, {"score": score, "note": "scored in an earlier round"})
            if score < rule["each"]:
                result["failing_lines"].append({"look": number, "line": line, "score": entry["score"],
                                                "reason": entry["note"]})
                reasons.append(f"look {number}: {line} is {entry['score']:g}, needs {rule['each']:g}: "
                               f"{entry['note']}")
        if means[number] < rule["average"]:
            reasons.append(f"look {number}: the average is {averages[number]:g}, needs {rule['average']:g}")
        if looks[number]["verdict"] == "fail":
            reasons.append(f"look {number}: the reviewer's verdict is fail: "
                           + "; ".join(map(str, looks[number]["specific_defects"] or ["no defect named"])))
    return done("failed" if reasons else "passed", reasons)


def cmd_verify(args, run_dir, stage):
    folder = packet_folder(run_dir, stage)
    if not (folder / "packet.json").is_file():
        raise Refusal("there is no packet for this look: run visual_check.py packet first")
    (folder / "result.json").unlink(missing_ok=True)  # an unreadable receipt must not leave an old pass
    result = look(run_dir, stage, folder)
    write_json(folder / "result.json", result)
    if result["status"] == "passed":
        print("PASS: the look passed (average " + " and ".join(
            f"{result['averages'][n]:g}" for n in result["counted"]) + ", no automatic fail)")
        return 0
    print(NO_SIGHT if result["status"] == "no_sight" else f"FAIL: {result['status'].replace('_', ' ')}")
    for reason in result["reasons"]:
        print(f"- {reason}")
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, run in (("packet", cmd_packet), ("sight-test", cmd_sight_test), ("verify", cmd_verify)):
        p = commands.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("run_dir", type=Path)
        which = p.add_mutually_exclusive_group()
        which.add_argument("--look-only", action="store_true")
        which.add_argument("--live", action="store_true")
        if name == "packet":
            p.add_argument("--picture", action="append", default=[], metavar="ROLE=PATH")
            p.add_argument("--conversion-plan")
            p.add_argument("--ad-match")
            p.add_argument("--builder-session")
        elif name == "sight-test":
            p.add_argument("--word", default="")
    args = parser.parse_args(argv)
    run_dir = args.run_dir.resolve()
    if not run_dir.is_dir():
        print(f"ERROR: run_dir does not exist: {args.run_dir}")
        return 2
    stage = "look-only" if args.look_only else "ghl-install-test" if args.live else "responsive-html"
    try:
        if not args.look_only and design_system(run_dir) != 2:
            print("not applicable: this run does not use design system 2")
            return 0
        return args.run(args, run_dir, stage)
    except (Refusal, page_kinds.KindError) as exc:
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
