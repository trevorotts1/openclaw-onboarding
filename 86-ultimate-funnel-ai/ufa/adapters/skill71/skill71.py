"""What the engine asks of Skill 71 and how it reads back what Skill 71 wrote (F22).

Skill 71 is never imported or called in-process. Every deterministic step runs as a child process
through the host (`host.run_child`), inside the run's working folder (`host.run_folder`), and a
draft of new words starts a Skill 71 builder worker session (`host.start_skill71_worker`).

The design system 2 build of one page, as Skill 71 writes it into the run folder (D11 to D16):

    intake.json                                   write_intake.py with --design-system 2,
                                                  --traffic-temperature and --ad-match (D16)
    responsive-html/index.html                    assemble_page.py (D13)
    responsive-html/page.txt                      assemble_page.py (D13), the paste-ready text; build_version_b.py
                                                  (D15) writes it too, and once more as paste-ready.html
    responsive-html/design-record.json            assemble_page.py (D13)
    conversion-plan.json                          conversion_plan.py (D08)
    private/run-events.jsonl                      Skill 71 run events (frozen v1.0 schema)
    private/visual-check/<stage>/round-1..3.json  one file per look round (D11 result, D16 loop)
    private/visual-check/<stage>/result.json      the look result, when no round files were kept
    private/visual-check/<stage>/render/full-390/390.png, full-1440/1440.png   phone, desktop
    version-b.json                                build_version_b.py (D15), version B only

<stage> is `responsive-html` for a page Skill 71 built. A page it did not build is looked at in a folder of its own,
`<page_key>/<version>/r<revision>-look-only/`, which holds an intake.json, the pictures pictures.py makes of that
revision (`render/full-390/390.png`, ...) and the look's private/visual-check/look-only/.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from ufa.core.contracts import records

# The 15 stage ids of Skill 71's frozen stage contract, each mapped to the one engine step that
# reports it. Every step is a page step, so K03 places all of them on the Pages card.
STAGE_STEPS = {
    "intake": "page.brief",
    "copy": "page.words",
    "font-action-plan": "page.design",
    "desktop-wireframe": "page.design",
    "mobile-tablet": "page.design",
    "visual-mockup": "page.design",
    "image-inventory-prompts": "page.design",
    "image-generation-qc": "page.design",
    "image-map-upload": "page.design",
    "design-board": "page.approve",
    "final-mockups": "page.design",
    "responsive-html": "page.assemble",
    "ghl-install-test": "page.install",
    "publish-verify": "page.publish",
    "automation-wiring": "page.install",
}

LOOK_STATUSES = ("passed", "failed", "blocked", "no_sight", "third_look_needed", "refused")


class NoAnswer(Exception):
    """The child was started (or asked) and no answer came back."""

    def __init__(self, what):
        super().__init__(what)
        self.what = what


class SkillRefused(Exception):
    """Skill 71 refused the step, or one of its checks refused the page."""

    def __init__(self, what, lines, exit_code=1, *, code="provider_refused", remarks=None, plain=None):
        super().__init__("; ".join(lines) or what)
        self.what, self.lines, self.exit_code, self.code = what, list(lines), exit_code, code
        self.remarks = remarks  # what the reviewer of the words said, as it wrote it, when that is what stopped the page
        self.plain = plain  # what the owner reads where the lines are a program's own


def line_text(text):
    """One plain line for a record or event: no line breaks, at most 300 characters, and never cut in the middle of a word."""
    flat = " ".join(str(text).split())
    if len(flat) > 300:
        whole = flat.rfind(". ", 0, 300) + 1  # the last whole sentence that fits, when it says most of it
        flat = flat[:whole] if whole > 150 else flat[:297].rpartition(" ")[0].rstrip(",;:") + "..."
    return flat or "-"


def at_sentence(text, limit=300):
    """One plain line of at most `limit` characters: a note too long ends at its last whole sentence, however early,
    and with "..." only when it holds no whole sentence at all."""
    flat = " ".join(str(text).split())
    if len(flat) > limit:
        whole = flat.rfind(". ", 0, limit) + 1
        flat = flat[:whole] if whole else flat[:limit - 3].rpartition(" ")[0].rstrip(",;:") + "..."
    return flat or "-"


_A_PATH = re.compile(r"(?<![\w/:.])/?(?!\d+/\d+/\d+\b)(?:(?:[\w.+:-]+/){2,}[\w.+-]*|[\w.+:-]+/[\w.+-]+\.(?:html|json|md|png|py|txt|log)\b)")


def without_paths(text):
    """A script's words as the owner may read them: no folder path. What the script said stands whole in the result's details."""
    return _A_PATH.sub("a file of the page", str(text))


# what a reviewer's remark is filed under: "2) benefit_distinctness / section_flow: ", "3) voice: ", "promise scored 6: "
_NAMES = r"[a-z0-9]+(?:_[a-z0-9]+)*(?:\s*[/,&]\s*[a-z0-9]+(?:_[a-z0-9]+)*)*"
_FILED_UNDER = re.compile(rf"(?:^|(?<=[\s;]))(?:\d+[).]\s+{_NAMES}|{_NAMES}\s+scored\s+[\d.]+(?:\s*/\s*10)?|(?=[a-z0-9]+_){_NAMES})(?:\s*\([^()]*\))?\s*:\s+")
_OURS = re.compile(r"\w_\w|\w/\w+[./]|\.(?:json|md)\b|\b(?:manifest|manuscript|public copy|criteri\w+|rubric|verdict)\b", re.I)


def _open_quotation(text):
    """A quotation that begins here and does not end here; an apostrophe inside a word is neither."""
    return len(re.findall(r"(?<![^\s(\[])[\"'\u201c\u2018](?=\w)", text)) > len(re.findall(r"(?<=[^\s(\[])[\"'\u201d\u2019](?!\w)", text))


def _quotations_whole(parts):
    """The sentences again, with one that a quotation runs on from joined to the ones it ends in; a quotation that never ends joins nothing."""
    whole, at = [], 0
    while at < len(parts):
        end = at + 1
        if _open_quotation(parts[at]):
            end = next((to for to in range(at + 2, len(parts) + 1) if not _open_quotation(" ".join(parts[at:to]))), end)
        whole.append(" ".join(parts[at:end]))
        at = end
    return whole


def remarks_in_words(said):
    """A reviewer's remarks as whole sentences an owner can read: without what they are filed under, and without those about our own files."""
    try:
        told = json.loads(said)  # the page worker hands them over as a list
    except ValueError:
        told = None
    said = " ".join(map(str, told)) if isinstance(told, list) else said
    parts = re.split(r"\n+|(?:(?<=[.!?])|(?<=[.!?][\"'\u201d\u2019]))[\s;]+(?:\d+[).]\s+)?(?=[\"'\u201c\u2018]?[A-Z0-9])", re.sub(r"^\d+[).]\s+", "", _FILED_UNDER.sub("\n", said)))
    parts = _quotations_whole([part.strip(" ;\t") for part in parts])
    return list(dict.fromkeys(part[0].upper() + part[1:] + ("" if re.search(r"[.!?][\"'\u201d\u2019]?$", part) else ".")
                              for part in parts if re.search(r"\w", part) and not _OURS.search(part)))


def review_message(sentences):
    """The one line an owner reads when the words did not pass: as many of the reviewer's sentences as fit, each of them whole."""
    before, after = "No page was made: its words did not pass our own review.", "Ask for the page again and the writer starts from these remarks."
    told = []
    for one in sentences:
        if len(" ".join([before, *told, one, after])) <= 300:
            told.append(one)
    return " ".join([before, *(told or ["What the reviewer said is kept with the page."]), after])


def event_id(*parts):
    """A stable event id, bounded in length, for one Skill 71 report."""
    return "ev:" + hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:40]


def sha256_hex(raw):
    return hashlib.sha256(raw).hexdigest()


def script(folder, *parts):
    return str(Path(folder).joinpath(*parts))


def conversion_check(folder):
    """D08's conversion check, in the shared design folder beside Skill 71."""
    return str(Path(folder).parent / "shared-utils" / "signature_launch" / "design" / "conversion" / "conversion_check.py")


def skill71_kind(landing_kind):
    """(Skill 71 page kind, copy form) for a landing kind of the action schema.

    Skill 71 knows two landing page kinds: `sales` (checkout form) and `opt_in` (long-form). A
    webinar, booking or challenge page earns a registration, so it is the opt-in kind.
    """
    if landing_kind == "sales":
        return "sales", "standard"
    return "opt_in", "long-form"


def problem(state, failure_code, message, recovery):
    return {"state": state, "failure_code": failure_code, "message": line_text(message),
            "recovery_action": line_text(recovery)}


def call(host, argv, *, folder=None, timeout=600, **more):
    """One child process through the host. A question that never came back raises NoAnswer."""
    answer = host.run_child([str(a) for a in argv], folder=folder, timeout_seconds=int(timeout), **more)
    if answer.get("timed_out") or answer.get("exit_code") in (-1, -9, 124, 137):
        raise NoAnswer(Path(str(argv[1])).name if len(argv) > 1 else "the child process")
    return answer


def output_lines(answer):
    """The child's own named failure lines: its stdout lines that start with a failure word."""
    lines = []
    for raw in (answer.get("output") or "").splitlines():
        text = raw.strip()
        if not text or text.startswith(("PREVIEW", "NOTE", "NEXT", "MODE=", "wrote ", "PASS")):
            continue
        lines.append(line_text(text))
    if not lines and (answer.get("error_output") or "").strip():
        lines = [line_text((answer.get("error_output") or "").strip().splitlines()[-1])]
    return lines[:12]


def probe(host, timeout=60):
    """(skill folder, None) when Skill 71 knows design system 2, else (None, problem).

    A Skill 71 that does not know design system 2 is a missing prerequisite: the page is never
    quietly built the old way. The probe asks write_intake.py's own help, so a stale copy is seen
    as it is. NoAnswer propagates when the child never answers.
    """
    folder = host.skill_folder(71)
    if not folder:
        return None, problem(
            "failed", "missing_prerequisite",
            "Skill 71 (blackceo-signature-page) is not on this machine: missing prerequisite (host.skill_folder(71) is None).",
            "Install Skill 71 on this machine, then ask again.")
    argv = [sys.executable, script(folder, "scripts", "write_intake.py"), "--help"]
    answer = call(host, argv, timeout=min(timeout, 60))
    if answer.get("exit_code") != 0:
        return None, problem(
            "failed", "unavailable",
            f"Skill 71's write_intake.py --help exited {answer.get('exit_code')}: the install could not be read.",
            "Check the Skill 71 install on this machine, then ask again.")
    text = answer.get("output") or ""
    missing = [flag for flag in ("--design-system", "--traffic-temperature", "--ad-match") if flag not in text]
    if missing:
        return None, problem(
            "failed", "missing_prerequisite",
            "Skill 71 on this machine does not know design system 2: missing prerequisite (" + ", ".join(missing)
            + " is not offered by write_intake.py).",
            "Update Skill 71 to the build that knows design system 2 (D16), then ask again.")
    return str(folder), None


# ---- what Skill 71 left in the run folder -----------------------------------------------------------

def read_bytes(host, client_id, run_id, rel):
    """The file's bytes, or None when Skill 71 did not write it."""
    try:
        return host.fetch_file(client_id, run_id, rel)
    except Exception:  # NotAvailable or a path the host refuses: the file is not there
        return None


def read_json(host, client_id, run_id, *candidates):
    """(relative path, raw bytes, parsed object) of the first candidate that exists, else (None, None, None)."""
    for rel in candidates:
        raw = read_bytes(host, client_id, run_id, rel)
        if raw is None:
            continue
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            doc = None
        return rel, raw, doc
    return None, None, None


def read_run_events(host, client_id, run_id):
    """Skill 71's own events, in the order written; [] when it reported nothing."""
    raw = read_bytes(host, client_id, run_id, "private/run-events.jsonl")
    if raw is None:
        return []
    found = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            found.append(doc)
    return found


def look_picture(role):
    """Where pictures.py leaves the picture `full-390` (and so on), inside the look's own folder."""
    return f"render/{role}/{role.rpartition('-')[2]}.png"


def picture_problems(answer):
    """Why pictures.py made no picture, in its own words and render_page.py's."""
    told = ((answer.get("output") or "") + "\n" + (answer.get("error_output") or "")).strip().splitlines()
    return [line for line in told if line.startswith(("FAIL", "IMG NEVER LOADED", "ERROR"))] or told[-1:]


def read_look_reports(host, client_id, run_id, stage, *, own=""):
    """Skill 71's look reports for one stage, oldest round first; `own` is the look's own folder, when it has one.

    Each item is {"round": n, "rel": run-folder path, "raw": bytes, "doc": parsed dict}. Round
    files `round-1.json` .. `round-3.json` are read when any exists; otherwise `result.json` is the
    one report. A report that is not readable JSON stops the build: nothing is invented.
    """
    folder = f"{own}private/visual-check/{stage}"
    reports = []
    for number in (1, 2, 3):
        rel = f"{folder}/round-{number}.json"
        raw = read_bytes(host, client_id, run_id, rel)
        if raw is None:
            continue
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise SkillRefused("the look report", [f"{rel} is not readable JSON: {exc}"], 1, code="check_failed")
        reports.append({"round": number, "rel": rel, "raw": raw, "doc": doc})
    if reports:
        return reports
    rel = f"{folder}/result.json"
    raw = read_bytes(host, client_id, run_id, rel)
    if raw is None:
        return []
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SkillRefused("the look report", [f"{rel} is not readable JSON: {exc}"], 1, code="check_failed")
    number = doc.get("round") if isinstance(doc, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= 3:
        number = 1
    return [{"round": number, "rel": rel, "raw": raw, "doc": doc}]


def look_status(doc, round_no):
    """The look's status as the frozen look_receipt shape spells it.

    A round the third time failed is blocked: a page never passes by running out of rounds (D16).
    """
    status = doc.get("status") if isinstance(doc, dict) else None
    if status not in LOOK_STATUSES:
        raise SkillRefused("the look report", [f"the look report says status {status!r}, not one of {', '.join(LOOK_STATUSES)}"],
                           1, code="check_failed")
    if status == "failed" and round_no >= 3:
        return "blocked"
    return status


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def look_average(doc):
    """The scored average Skill 71 reported, or None when it reported none."""
    if _number(doc.get("average")):
        return round(float(doc["average"]), 4)
    averages, counted = doc.get("averages"), doc.get("counted")
    if isinstance(averages, dict) and counted:
        vals = [averages.get(str(k), averages.get(k)) for k in counted]
        vals = [v for v in vals if _number(v)]
        if vals:
            return round(sum(vals) / len(vals), 4)
    if isinstance(averages, dict) and len(averages) == 1:
        only = next(iter(averages.values()))
        if _number(only):
            return round(float(only), 4)
    return None


def look_failing_lines(doc):
    """The lines Skill 71 said are still failing, one plain line each, and nothing it did not say."""
    out = []
    for item in doc.get("failing_lines") or []:
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict):
            name = item.get("line") or item.get("criterion") or "line"
            score = item.get("score")
            reason = item.get("reason") or item.get("note") or ""
            text = str(name) + (f" is {score:g}" if _number(score) else "") + (f": {reason}" if reason else "")
        else:
            continue
        out.append(at_sentence(text))
    return out


def look_automatic_fails(doc):
    out = []
    for item in doc.get("automatic_fails") or []:
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict):
            fail = item.get("fail") or item.get("name") or item
            look = item.get("look")
            text = (f"look {look}: {fail}" if look is not None else str(fail))
        else:
            continue
        out.append(line_text(text))
    return out


def look_receipt(doc, round_no, file_path, raw):
    """The frozen look_receipt shape for one look report. A passing status must carry its proof."""
    return records.check_shape("look_receipt", {
        "status": look_status(doc, round_no),
        "round": max(1, min(3, int(round_no))),
        "average": look_average(doc),
        "failing_lines": look_failing_lines(doc),
        "automatic_fails": look_automatic_fails(doc),
        "file": file_path,
        "sha256": sha256_hex(raw),
    })
