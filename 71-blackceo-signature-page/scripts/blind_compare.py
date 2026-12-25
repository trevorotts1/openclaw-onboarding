#!/usr/bin/env python3
"""Blind comparison kit: pages of design system 1 against pages of design system 2.

  blind_compare.py prepare <proof_dir> --brief ID OLD_RUN NEW_RUN (once per brief, three in all)
                                       [--proof-run] [--builder-session ID]
  blind_compare.py vote    <proof_dir> PAIR --name left|right --click left|right --voter NAME
  blind_compare.py report  <proof_dir>

prepare  takes the two finished runs of each frozen brief (tests/fixtures/blind_briefs), refuses them
         unless both were built from that brief's copy, brand file and pictures, runs the measured
         checks on all six pages, pictures them at phone and desktop width, and writes a new
         <proof_dir>: pairs/pair-1 to pair-6 (left.png, right.png), look/page-1 to page-6 (one
         visual_check.py --look-only packet each), the sealed answer key and record.json, which holds
         the key's fingerprint. When it refuses there is no <proof_dir>; validate_page.py still leaves its
         own report in the run it checked.
vote     records one pair: which page the voter would put their name on, and which they would click.
report   says what is still open. When every vote and every look is in, and not before, it opens the
         key, judges the four conditions and writes report.md and outcome.json, once.

--proof-run says this is Trevor's own test of real pages. It is decided before the votes; without it
the comparison is a rehearsal, and a rehearsal proves nothing. The rules are in
references/blind-compare-protocol.md.

This script calls no model, spends nothing and never prints which page is which before the report.
Exit codes: 0 done (report: the claim is proven), 1 refused or not proven, 2 usage error.
"""
import argparse
import base64
import contextlib
import html
import io
import json
import os
import re
import secrets
import statistics
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brand_colors  # noqa: E402
import launch_context  # noqa: E402
import validate_design  # noqa: E402
import validate_page  # noqa: E402
import validate_public_copy  # noqa: E402
import visual_check  # noqa: E402
import write_review  # noqa: E402
from visual_check import Refusal  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
BRIEFS = SKILL_ROOT / "tests" / "fixtures" / "blind_briefs"
CONVERSION_CHECK = "shared-utils/signature_launch/design/conversion/conversion_check.py"
COPY_FILES = ("copy/public-copy.md", "copy/internal-manuscript.md")
OLD, NEW = "old", "new"
SYSTEM = {OLD: 1, NEW: 2}
DEVICE = {390: "phone", 1440: "desktop"}
STAGE = "look-only"
VOTER = "Trevor"
KEY, RECORD, VOTES, OUTCOME = "answer-key.sealed", "record.json", "votes.json", "outcome.json"
NOT_PROVEN = "not yet proven"
LIMIT = ("A blind vote shows that a page looks and reads better. It does not show more sign-ups: only a "
         "real split test does.")
# Words a visitor never needs and that would say which page is which.
TELLS = re.compile(r"(?i)\b(?:design system|skill ?71|mock-?up|(?:old|new) (?:design|page|version)"
                   r"|(?:version|variant|option) ?[ab12]\b)")
CONDITIONS = (
    "Trevor picks the new page in at least five of the six pairs",
    "the model prefers the new page on all three briefs",
    "the new pages average 8.5 or more and at least 1.5 points above the old ones",
    "the new pages pass every measured check",
)


def save(path, data):
    """Write whole or not at all: a vote is never half lost."""
    part = path.with_name(path.name + ".part")
    visual_check.write_json(part, data)
    os.replace(part, path)


# ---------------------------------------------------------------- the inputs of one run

def pictures(run_dir):
    """({slot id: slot}, {id of a brand picture}); every hash is that of the file on disk now."""
    contract = validate_page.load_image_slots()
    path = next((p for p in (run_dir / "image-map-upload" / "image-map.json", run_dir / "image-map.json")
                 if p.is_file()), None)
    if path is None:
        raise Refusal("there is no image map (image-map-upload/image-map.json)")
    document = visual_check.load_json(path)
    try:
        noted = contract.build_slots(document)
        slots = contract.build_slots([{k: v for k, v in slot["entry"].items() if k != contract.HASH_KEY}
                                      for slot in noted.values()], (path.parent, run_dir))
    except contract.ImageSlotError as exc:
        raise Refusal(str(exc))
    for name, slot in slots.items():
        if not slot["sha256"]:
            raise Refusal(f"picture {name}: its file is not in the run, so its bytes cannot be compared")
        if noted[name]["sha256"] not in (None, slot["sha256"]):
            raise Refusal(f"picture {name}: its file is not the one the image map recorded")
    logos = document.get("brand_assets") if isinstance(document, dict) else None
    return slots, {str(entry["id"]).strip() for entry in logos or []}


def letters(text):
    return re.sub(r"\W+", "", text).casefold()


def check_page(page, copy, brand, slots):
    """The page itself shows the frozen words and pictures, and no word that says who made it."""
    source = page.read_text(encoding="utf-8", errors="replace")
    words = html.unescape(validate_public_copy.strip_tags(validate_public_copy.strip_comments(source)))
    shown = letters(words)
    for line in validate_page.copy_candidates(copy):
        if letters(re.sub(r"^\d+[.)]\s*", "", line)) not in shown:
            raise Refusal(f"the page does not show this line of the frozen copy: {line!r}")
    tells = {t.casefold() for t in TELLS.findall(words)} - {t.casefold() for t in TELLS.findall(copy)}
    if tells:
        raise Refusal(f"the page shows words that say which page it is: {', '.join(sorted(tells))}")
    matches = validate_page.load_image_slots().src_matches
    logo = (brand.get("logo") or {}).get("files") or []
    logo = [logo] if isinstance(logo, str) else logo
    # shortcut: a picture drawn by the stylesheet is not followed to its slot; read the computed
    # backgrounds in the browser if a page is ever built that way.
    for picture in validate_design.PageReader(source).pictures:
        src, name = picture.get("src", ""), picture.get("data-image-slot")
        if name:
            known = name in slots and matches(slots[name], src)
        else:
            known = (src.startswith("data:image/svg") or any(matches(s, src) for s in slots.values())
                     or any(src.endswith(file) for file in logo))
        if not known:
            raise Refusal(f"the page shows a picture that is not one of the frozen ones: {name or src!r}")


def read_run(run_dir, version, brief, folder):
    """The hashes one run was built from; refuses a run that is not this frozen brief's."""
    if not run_dir.is_dir():
        raise Refusal("there is no such run folder")
    found = visual_check.design_system(run_dir)
    if found != SYSTEM[version]:
        raise Refusal(f"it is design system {found}; the {version} page is built by design system {SYSTEM[version]}")
    intake = visual_check.intake(run_dir)
    for field in ("page_kind", "copy_version", "design_style", "traffic_temperature"):
        value, wanted = intake.get(field), brief["intake"][field]
        if value != wanted and not (value is None and version == OLD):  # design system 1 may leave it out
            raise Refusal(f"intake.json {field} is {value!r}; the frozen brief says {wanted!r}")

    def sha(path, frozen, what):
        if not path.is_file():
            raise Refusal(f"{what} is missing")
        value = write_review.sha256_file(path)
        if value != write_review.sha256_file(frozen):
            raise Refusal(f"{what} is not the frozen one")
        return value

    brand_file = brand_colors.brand_path(run_dir)
    page = run_dir / "responsive-html" / "index.html"
    inputs = {"copy": {name: sha(run_dir / name, folder / name, name) for name in COPY_FILES},
              "brand": sha(brand_file, folder / "brand.json", "the brand file")}
    slots, logos = pictures(run_dir)
    inputs["pictures"] = {name: slot["sha256"] for name, slot in slots.items() if name not in logos}
    wanted = {entry["id"] for entry in brief["pictures"]}
    if set(inputs["pictures"]) != wanted:
        raise Refusal("its pictures are not the brief's twelve; missing: "
                      + (", ".join(sorted(wanted - set(inputs["pictures"]))) or "none") + "; not in the brief: "
                      + (", ".join(sorted(set(inputs["pictures"]) - wanted)) or "none"))
    if not page.is_file():
        raise Refusal("responsive-html/index.html is missing: there is no built page")
    check_page(page, (folder / COPY_FILES[0]).read_text(encoding="utf-8"),
               visual_check.load_json(brand_file), slots)
    return {"run": run_dir, "page": page, "brand": brand_file, "inputs": inputs,
            "logo": {slots[name]["sha256"] for name in logos}}


def read_brief(name, old, new):
    """{old, new: run}, both built from the same frozen copy, brand file and pictures."""
    folder = BRIEFS / name
    brief, runs = visual_check.load_json(folder / "brief.json"), {}
    for version, run_dir in ((OLD, old), (NEW, new)):
        try:
            runs[version] = read_run(Path(run_dir).resolve(), version, brief, folder)
        except Refusal as exc:
            raise Refusal(f"{name}, {version} run: {exc}")
    # The copy and the brand file were each held to the frozen ones; the pictures are held to each other.
    a, b = runs[OLD]["inputs"]["pictures"], runs[NEW]["inputs"]["pictures"]
    changed = sorted(slot for slot in a if a[slot] != b[slot])
    if changed:
        raise Refusal(f"{name}: the old and the new run hold different pictures: {', '.join(changed)}")
    if runs[OLD]["logo"] and runs[NEW]["logo"] and runs[OLD]["logo"] != runs[NEW]["logo"]:
        raise Refusal(f"{name}: the old and the new run hold different logos")
    return runs


# ---------------------------------------------------------------- the measured checks and the pictures

def measured(run):
    """{check: [what it failed]}; a page a check could not measure stops the comparison."""
    found = {}
    for command in ([SKILL_ROOT / "scripts" / "validate_page.py", run["page"], "--brand", run["brand"],
                     "--mode", "page", "--run-dir", run["run"]],
                    [launch_context.shared_component_path(SKILL_ROOT, CONVERSION_CHECK), run["run"]]):
        done = subprocess.run([sys.executable, *map(str, command)], capture_output=True, text=True)
        said, name = (done.stdout + done.stderr).splitlines(), Path(command[0]).name
        if done.returncode not in (0, 1):
            raise Refusal(f"{name} could not check the page: {said[-1] if said else 'it said nothing'}")
        found[name] = [line[6:] for line in said if line.startswith("FAIL: ")]
        if done.returncode and not found[name]:
            found[name] = ["it failed and named no line"]
    report = validate_design.check(run["page"], validate_page.load_brand(run["brand"]))
    if report["not_measured"]:
        raise Refusal(f"validate_design.py: {report['not_measured']}")
    found["validate_design.py"] = report["failures"]
    return found


def plain(source, target):
    """The dots of a picture and nothing else: no text, profile or date a picture file can carry."""
    from PIL import Image
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as im:
        dots = im.convert("RGB")
    Image.frombytes("RGB", dots.size, dots.tobytes()).save(target, "PNG")
    os.utime(target, (0, 0))


def shoot(runs, work):
    """{old, new: {role: picture}}. The open form is pictured for both pages or for neither."""
    shots, forms = {}, {}
    for version, run in runs.items():
        folder = work / version
        folder.mkdir(parents=True)
        shots[version] = {f"full-{w}": p for w, p in visual_check.render(folder, "full", run["page"]).items()}
        forms[version] = visual_check.open_form_page(folder, run["page"])
    if all(forms.values()):
        for version, page in forms.items():
            shots[version].update({f"form-{w}": p for w, p in
                                   visual_check.render(work / version, "form", page).items()})
    return shots


# ---------------------------------------------------------------- prepare

def cmd_prepare(args):
    proof = args.proof_dir.resolve()
    if proof.exists():
        raise Refusal(f"{proof.name} is already there; a comparison always starts in a new folder")
    wanted, given = sorted(p.parent.name for p in BRIEFS.glob("*/brief.json")), [b[0] for b in args.brief]
    if sorted(given) != wanted:
        raise Refusal(f"name each frozen brief once: {', '.join(wanted)}")
    session = args.builder_session or write_review.reviewer_session_from_env()
    if visual_check.unknown(session):
        raise Refusal("the session that prepares the comparison is unknown; name it with --builder-session")

    runs = {name: read_brief(name, old, new) for name, old, new in args.brief}
    built_by = {session} | {write_review.receipt_author_session(run["run"], "responsive-html")
                            for pair in runs.values() for run in pair.values()} - {None}
    key = {"nonce": secrets.token_hex(32),  # without it the fingerprint could be matched by trying every answer
           "pairs": {}, "pages": {},
           "measured": {name: {v: measured(run) for v, run in pair.items()} for name, pair in runs.items()}}
    shuffle = secrets.SystemRandom().shuffle
    proof.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".blind-", dir=proof.parent) as tmp:
        kit = Path(tmp) / "kit"
        shots = {name: shoot(pair, Path(tmp) / name) for name, pair in runs.items()}
        pairs = [(name, width) for name in runs for width in DEVICE]
        shuffle(pairs)
        for number, (name, width) in enumerate(pairs, 1):
            sides = [OLD, NEW]
            shuffle(sides)
            for side, version in zip(("left", "right"), sides):
                plain(shots[name][version][f"full-{width}"], kit / "pairs" / f"pair-{number}" / f"{side}.png")
            key["pairs"][str(number)] = {"brief": name, "device": DEVICE[width],
                                         "new": ("left", "right")[sides.index(NEW)]}
        pages = [(name, version) for name in runs for version in (OLD, NEW)]
        shuffle(pages)
        for number, (name, version) in enumerate(pages, 1):
            page = kit / "look" / f"page-{number}"
            for role, shot in shots[name][version].items():
                plain(shot, page / f"{role}.png")
            # One session name for all six: the name of each builder would say which page is which.
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                code = visual_check.main(["packet", str(page), "--look-only", "--builder-session", session] + [
                    part for role in shots[name][version] for part in ("--picture", f"{role}={page / role}.png")])
            if code:
                raise Refusal(f"the look packet was not made: {said.getvalue().strip()}")
            key["pages"][str(number)] = {"brief": name, "version": version}
        # shortcut: the seal stops a look by mistake, not a break-in; lock it with a password only
        # Trevor holds if the voters are ever strangers.
        (kit / KEY).write_bytes(base64.b64encode(zlib.compress(json.dumps(key).encode("utf-8"))))
        (kit / KEY).chmod(0o400)
        record = {"schema": "skill71-blind-compare/v1", "kind": "proof" if args.proof_run else "rehearsal",
                  "key_sha256": write_review.sha256_file(kit / KEY), "key_recorded_at": visual_check.now(),
                  "built_by": sorted(built_by),
                  "built_from": {name: pair[NEW]["inputs"] for name, pair in runs.items()},
                  "pictures": {p.relative_to(kit).as_posix(): write_review.sha256_file(p) for p in
                               sorted([*kit.glob("pairs/*/*.png"), *kit.glob("look/*/*.png")])}}
        save(kit / RECORD, record)
        kit.rename(proof)
    print(f"SEALED: the answer key's fingerprint is {record['key_sha256']}")
    print("Write that fingerprint down away from this folder before the first vote.")
    print(f"This is a {'proof run' if args.proof_run else 'rehearsal'}: {len(pairs)} pairs to vote on, "
          f"{len(pages)} pages to look at. Status: {NOT_PROVEN}.")
    return 0


# ---------------------------------------------------------------- vote

def read_record(proof):
    """record.json, once the sealed key and every shuffled picture are proved untouched."""
    record = visual_check.load_json(proof / RECORD)
    if not (record.get("key_sha256") and record.get("key_recorded_at")):
        raise Refusal("the answer key's fingerprint is not recorded, so no vote is taken; prepare again")
    for name, sha in {KEY: record["key_sha256"], **record["pictures"]}.items():
        if not (proof / name).is_file() or write_review.sha256_file(proof / name) != sha:
            raise Refusal(f"{name} is not the file that was recorded; prepare a new comparison")
    return record


def read_votes(proof):
    return visual_check.load_json(proof / VOTES) if (proof / VOTES).exists() else {}


def cmd_vote(args):
    proof = args.proof_dir.resolve()
    record, votes, voter = read_record(proof), read_votes(proof), args.voter.strip()
    if not voter:
        raise Refusal("name the voter with --voter")
    if record["kind"] == "proof" and voter != VOTER:
        raise Refusal(f"this is the proof run: only {VOTER} votes")
    if str(args.pair) in votes:
        raise Refusal(f"pair {args.pair} already has its vote; a vote is never changed. After a mistake, "
                      "prepare a new comparison from the same runs: it costs nothing")
    votes[str(args.pair)] = {"name": args.name, "click": args.click, "voter": voter, "at": visual_check.now(),
                             "key_sha256": record["key_sha256"]}
    save(proof / VOTES, votes)
    print(f"RECORDED: pair {args.pair} ({len(votes)} of 6)")
    return 0


# ---------------------------------------------------------------- the key and the verdict

def read_look(proof, record, number):
    """(the finished look of one page, None), or (None, why it does not count yet)."""
    page = proof / "look" / f"page-{number}"
    folder = visual_check.packet_folder(page, STAGE)
    try:
        look = visual_check.look(page, STAGE, folder)
        if look["status"] not in ("passed", "failed"):  # a low score is an answer, a missing one is not
            return None, "; ".join(look["reasons"])
        reviewers = set(visual_check.load_json(folder / "sight-test.json")["passed"])
    except Refusal as exc:
        return None, str(exc)
    seen = {picture["role"]: picture.get("cut_from") or picture["sha256"] for picture in look["pictures"]}
    own = {Path(name).stem: sha for name, sha in record["pictures"].items()
           if name.startswith(f"look/page-{number}/")}
    if own != {role: sha for role, sha in seen.items() if role in own}:
        return None, "it was scored from other pictures than the shuffled ones"
    if reviewers & set(record["built_by"]):
        return None, "a session that built or prepared the pages scored it"
    return look, None


def gather(proof):
    """(record, votes, looks, what is still open): everything the key waits for."""
    record, votes = read_record(proof), read_votes(proof)
    looks = {str(n): read_look(proof, record, n) for n in range(1, 7)}
    waiting = ([f"pair {n} has no vote" for n in range(1, 7) if str(n) not in votes]
               + [f"pair {n} was voted on under another key" for n, vote in sorted(votes.items())
                  if vote["key_sha256"] != record["key_sha256"]]
               + [f"look/page-{n} is not scored: {why}" for n, (look, why) in looks.items() if look is None])
    return record, votes, {n: look for n, (look, _) in looks.items()}, waiting


def open_key(proof):
    """The one place that reads the sealed key, and only when nothing is left to vote on or score."""
    if gather(proof)[3]:
        raise Refusal("the answer key stays sealed until every vote and every look is recorded")
    return json.loads(zlib.decompress(base64.b64decode((proof / KEY).read_bytes())))


def average(look):
    return statistics.fmean(look["averages"][n] for n in look["counted"])


def conditions(key, votes, looks):
    """[(condition, [why it failed])] for the four conditions; an empty list means it holds."""
    page = {(p["brief"], p["version"]): looks[n] for n, p in key["pages"].items()}
    score = {who: average(look) for who, look in page.items()}
    briefs = sorted(key["measured"])

    def scored(names):
        """Both averages of each brief, and the new page's lines under the bar: what to change next."""
        out = []
        for name in names:
            look = page[name, NEW]
            out.append(f"{name}: new {score[name, NEW]:.2f}, old {score[name, OLD]:.2f}")
            out += [f"{name}: {x['line']} scored {x['score']:g}: {x['reason']}" for x in look["failing_lines"]]
            out += [f"{name}: automatic fail: {x['fail']}" for x in look["automatic_fails"]]
        return out

    # A pair counts for the new page only when both answers name it.
    lost = []
    for number, pair in sorted(key["pairs"].items()):
        vote = {ask: NEW if votes[number][ask] == pair["new"] else OLD for ask in ("name", "click")}
        if set(vote.values()) != {NEW}:
            lost.append(f"pair {number}, {pair['brief']} on {pair['device']}: name on the {vote['name']} page, "
                        f"click on the {vote['click']} page")
    lead = {name: round(score[name, NEW] - score[name, OLD], 4) for name in briefs}
    old, new = (statistics.fmean(score[name, version] for name in briefs) for version in (OLD, NEW))
    level = []
    if round(new, 4) < 8.5:
        level.append(f"the new pages average {new:.2f}; 8.5 is needed")
    if round(new - old, 4) < 1.5:
        level.append(f"the new pages are {new - old:.2f} points above the old ones ({old:.2f}); 1.5 is needed")
    if level:
        level += scored(name for name in briefs if round(score[name, NEW], 4) < 8.5 or lead[name] < 1.5)
    failed = [
        lost if len(key["pairs"]) - len(lost) < 5 else [],
        scored(name for name in briefs if lead[name] <= 0),  # level is not a preference
        level,
        [f"{name}: {check}: {line}" for name in briefs for check, lines in key["measured"][name][NEW].items()
         for line in lines]]
    return list(zip(CONDITIONS, failed))


def write_up(record, key, votes, looks):
    """(the report's words, whether the claim is proven)."""
    judged = conditions(key, votes, looks)
    failed = [n for n, (_, why) in enumerate(judged, 1) if why]
    proof = record["kind"] == "proof"
    if proof and not failed:
        verdict = "PROVEN in this blind comparison: the new pages are drastically better than the old ones."
    elif failed:
        verdict = (f"{NOT_PROVEN}. The claim is not made: condition {' and '.join(map(str, failed))} failed.")
    else:
        verdict = f"{NOT_PROVEN}. All four conditions held, but this is a rehearsal, not Trevor's proof run."
    lines = ["# Blind comparison", "", f"Verdict: {verdict}", "", "## The four conditions", ""]
    for number, (name, why) in enumerate(judged, 1):
        lines += [f"{number}. {'FAILED' if why else 'HOLDS'}: {name}."] + [f"   - {line}" for line in why]
    lines += ["", "## The votes", ""]
    for number, pair in sorted(key["pairs"].items()):
        vote = votes[number]
        lines.append(f"- Pair {number}: {pair['brief']} on {pair['device']}, new page on the {pair['new']}. "
                     f"{vote['voter']}: name on the {vote['name']}, click on the {vote['click']}.")
    lines += ["", "## The look and the measured checks", ""]
    for number, page in sorted(key["pages"].items(), key=lambda item: (item[1]["brief"], item[1]["version"])):
        missed = sum(map(len, key["measured"][page["brief"]][page["version"]].values()))
        lines.append(f"- {page['brief']}, {page['version']} page (look/page-{number}): average "
                     f"{average(looks[number]):.2f}, look {looks[number]['status']}, measured checks "
                     + (f"failed ({missed})" if missed else "passed"))
    lines += ["", f"Key fingerprint, recorded {record['key_recorded_at']}: {record['key_sha256']}", "", LIMIT]
    return "\n".join(lines) + "\n", proof and not failed


def cmd_report(args):
    proof = args.proof_dir.resolve()
    if not (proof / OUTCOME).exists():
        record, votes, looks, waiting = gather(proof)
        if waiting:
            print(f"Status: {NOT_PROVEN}. The answer key is still sealed; its fingerprint is {record['key_sha256']}")
            print("\n".join(f"- {line}" for line in waiting))
            return 1
        key = open_key(proof)
        words, proven = write_up(record, key, votes, looks)
        # Judged once: with the key open, a later look could no longer be blind.
        save(proof / OUTCOME, {"proven": proven, "judged_at": visual_check.now(), "report": words, "key": key})
        (proof / "report.md").write_text(words, encoding="utf-8")
    outcome = visual_check.load_json(proof / OUTCOME)
    print(outcome["report"], end="")
    return 0 if outcome["proven"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, run in (("prepare", cmd_prepare), ("vote", cmd_vote), ("report", cmd_report)):
        p = commands.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("proof_dir", type=Path)
        if name == "prepare":
            p.add_argument("--brief", nargs=3, action="append", required=True, metavar=("ID", "OLD_RUN", "NEW_RUN"))
            p.add_argument("--proof-run", action="store_true")
            p.add_argument("--builder-session")
        elif name == "vote":
            p.add_argument("pair", type=int, choices=range(1, 7))
            for ask in ("--name", "--click"):
                p.add_argument(ask, required=True, choices=("left", "right"))
            p.add_argument("--voter", required=True)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (Refusal, validate_design.CannotCheck, OSError) as exc:
        print(f"REFUSED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
