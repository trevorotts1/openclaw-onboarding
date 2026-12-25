"""The Skill 71 adapter (F22): one landing page, built by Skill 71 and recorded by the engine.

`Skill71Adapter` is the real `skill71` module behind the frozen `Module` interface
(`ufa/core/contracts/interfaces.py`). Its five actions are the ones `actions.json` gives this
module:

    page.build            build version A of one page with design system 2
    page.build_version_b  build version B as one named idea (D15)
    page.change_by_asking the owner's instruction in words: text changes for F39, or "needs a rebuild"
    page.add_question     put F61's one question block under the page's first section
    page.check            check a stored page, and look at it when asked

The adapter writes no page copy and no design: it calls Skill 71 through the host
(`ufa/adapters/skill71/skill71.py`), stores the page revision as a `page_revision` stored record,
and reports Skill 71's stage and section reports and its look reports as events through the store's
one emitter. The adapter adds no stage and no stage state itself: K03's stage reporter does, inside
the emitter. Every event about a page points at files kept under the workspace folder through
`host.keep_file`, the one area Command Center's file preview may read.

There is no click path and no global edit: `handle(command)` is the only door, a Command is checked
before anything runs, and no action edits a stored revision in place - every change is a new revision.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import uuid
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NotAvailable, Refusal
from ufa.releases.history.history import write_note

from . import asking, promise, question_block, skill71, writing

VERSION_A, VERSION_B = "A", "B"
WRITE_SECONDS = 7200  # a runner that hangs ends here: its own limits (1800 seconds for the words, 900 for the fonts, 600 a review) come first
WRITTEN = ("copy/internal-manuscript.md", "copy/public-copy.md", "copy/copy-manifest.json",
           "font-action-plan/font-map.json", "font-action-plan/action-plan.md")
REWRITES = 2  # how often a refused look sends the page back to its writer; each time the copy's own checks and a whole new look follow
MOST_LOOKS = 3  # how often one look may be begun: a look a computer's time limit cuts off every time would begin again without end
LOOK_COUNT = "writing/look-count.json"  # the rewrites used and the looks begun, for a page job that goes on in another computer
RETURNED = "The reviewer failed this item. Defects:"  # Skill 71's runner says it so (swarm_runner.py), and the page worker reads it so
REVIEW_FAILED = "review failed after the item's one return: "  # the same runner's, before the points of the review that stopped the writing
LOOK_SECONDS = 9000  # three rounds of at most three reviewer sessions, which visual_repair.py gives 900 seconds each, and the pictures

# the run's words, typefaces, pictures and layout, which build_version_b.py reads as Version A's and writes over with Version B's own
# (its image map is one of the two; the layout is in the design record), and the intake its plan is compared with; the next page
# of the run is written over them too
WORDS_FILES = ("intake.json", "copy/copy-manifest.json", "copy/public-copy.md", "conversion-plan.json",
               "image-map-upload/image-map.json", "image-map.json", "responsive-html/design-record.json",
               "copy/internal-manuscript.md", "font-action-plan/font-map.json", "intake/answers.json")
# Where Skill 71's validate_handoff.py reads a sales page's checkout: under funnel_handoff or at the top of the intake.
CHECKOUT_FIELDS = ("checkout_url", "checkout", "approved_price", "checkout_attestation", "checkout_result")
# What write_intake.py records only when it is given an imported launch plan or a publishing target, which page.build never gives.
LAUNCH_FIELDS = ("launch_profile", "launch", "publish_target", "automation_scope", "automation_scope_dropped",
                 "firebase_backstop_declared", "credentials")
NOT_BUILT = ("This page is not there yet: the work on it was cut off before its files were kept, so it counts as not built.",
             "Build the page again; its words are kept.")
KEPT_WORDS = "private/run-words"  # the run's own, while a page's words stand in their place

# page kinds that are never a run's landing page, in the words the check's Result says (F22FU3-A2)
NOT_LANDING_KINDS = {"checkout": "a checkout page", "upsell": "an upsell page", "downsell": "a downsell page",
                     "thank_you": "a thank-you page", "quiz": "a quiz"}

CHECKS_KIND = "page_checks"  # record_id is '<page record id>:r<revision>'
CHECK_NAMES = {"validate_page.py": "Page check", "validate_design.py": "Measured design check",
               "conversion_check.py": "Conversion check"}


def _strings(value):
    """Every text in one JSON value, in its order."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for one in value.values() if isinstance(value, dict) else value:
            yield from _strings(one)


class Skill71Adapter:
    """The engine's adapter for Skill 71: one landing page at a time (F22)."""

    module = "skill71"

    def __init__(self, host, store, *, now=None, timeout=600):
        self.host, self.store, self.timeout = host, store, timeout
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._handlers = {
            "page.build": self._build_page,
            "page.build_version_b": self._build_version_b,
            "page.change_by_asking": self._change_by_asking,
            "page.add_question": self._add_question,
            "page.check": self._check_page,
        }

    # ---- the Module interface ---------------------------------------------------------------------

    def handle(self, command):
        """The checked Result of one checked Command; raises ContractError only for a broken Command."""
        records.check("command", command)
        action = command.get("action")
        spec = tables.actions().get(action) if isinstance(action, str) else None
        if not spec or spec.get("module") != self.module or action not in self._handlers:
            return self._refused(command, "This is not something this part can do.", "unsupported",
                                 "Ask for it in another way.")
        try:
            return self._handlers[action](command)
        except skill71.NoAnswer as exc:
            return records.result_for(
                command, "unknown", skill71.line_text(f"{exc.what} did not answer."), self._at(),
                recovery_action="Read what Skill 71 says before anything is asked again; nothing was finished.")
        except skill71.SkillRefused as exc:
            self._pass_on_reports(command)
            if exc.remarks is not None:  # the owner reads what the reviewer meant; the full text of it stays in the record
                sentences = skill71.remarks_in_words(exc.remarks)
                return records.result_for(
                    command, "failed", skill71.review_message(sentences), self._at(), failure_code=exc.code,
                    recovery_action="Ask for the page again: the writer starts from the reviewer's remarks, and the new words are reviewed anew.",
                    details={"remarks": sentences, "full_text": "\n".join(exc.lines)})
            said = "; ".join(exc.lines)
            full = f"{exc.what} refused: {said or f'exit code {exc.exit_code}'}"  # which of our steps it was says nothing to an owner
            plain = re.sub(r"^[a-z]+(?= )", lambda word: word[0].capitalize(), skill71.without_paths(exc.plain or said or full))
            return records.result_for(
                command, "failed", skill71.line_text(plain), self._at(), failure_code=exc.code,
                recovery_action="Read what Skill 71 reported, fix it, then ask again.", details={"full_text": full})

    # ---- small helpers ------------------------------------------------------------------------------

    def _at(self):
        return records.time_text(self.now())

    def _refused(self, command, message, code, recovery, *, retry="never", **more):
        return records.result_for(command, "refused", skill71.line_text(message), self._at(),
                                  failure_code=code, retry=retry, recovery_action=skill71.line_text(recovery), **more)

    def _problem(self, command, problem):
        if problem["state"] == "unknown":
            return records.result_for(command, "unknown", problem["message"], self._at(),
                                      recovery_action=problem["recovery_action"])
        return records.result_for(command, problem["state"], problem["message"], self._at(),
                                  failure_code=problem["failure_code"], recovery_action=problem["recovery_action"])

    def _require_skill71(self, command):
        """(skill folder, None), or (None, the Result to hand back). NoAnswer propagates."""
        folder, problem = skill71.probe(self.host, min(self.timeout, 60))
        if problem:
            return None, self._problem(command, problem)
        return folder, None

    def _run_dir(self, client_id, run_id):
        try:
            return Path(self.host.run_folder(client_id, run_id))
        except Refusal as exc:
            raise skill71.SkillRefused("the run folder", [str(exc)], 2, code="unavailable") from None

    def _put_words_back(self, run_dir):
        """Put the run's own words files back, also after a crash, and remove those it did not have. Renamed before it is
        removed: a half set is never put back."""
        kept, done, ended = run_dir / KEPT_WORDS, run_dir / f"{KEPT_WORDS}-done", run_dir / f"{KEPT_WORDS}-ended"
        which = (kept / "which").read_text(encoding="utf-8") if (kept / "which").is_file() else "an earlier engine's"
        # In the cloud the next job gets this folder again, for a job's end takes no file out of the company's store: once back is enough.
        if kept.is_dir() and ended.is_file() and ended.read_text(encoding="utf-8") == which:
            shutil.rmtree(kept, ignore_errors=True)
        if kept.is_dir():
            for rel in WORDS_FILES:
                if (kept / rel).is_file():
                    (run_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(kept / rel, run_dir / rel)
                elif (kept / f"{rel}.absent").is_file():
                    (run_dir / rel).unlink(missing_ok=True)
            if getattr(self.host, "writes_pages", False):  # the cloud's host: only its run folders come from such a store
                ended.write_text(which, encoding="utf-8")
            shutil.rmtree(done, ignore_errors=True)
            kept.rename(done)
            shutil.rmtree(done, ignore_errors=True)

    @contextmanager
    def _words_of(self, client_id, run_id, run_dir, body):
        """The words files and the layout a stored page revision was built from, in their place in the run folder; the run's own
        are back afterwards, whatever happened. The files are shared by every page of the run, so every built page has
        its own kept beside its design record, which stays with a Version B when it is promoted to Version A."""
        self._put_words_back(run_dir)
        fresh = run_dir / f"{KEPT_WORDS}-new"
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        (fresh / "which").write_text(uuid.uuid4().hex, encoding="utf-8")
        for rel in WORDS_FILES:
            (fresh / rel).parent.mkdir(parents=True, exist_ok=True)
            if (run_dir / rel).is_file():
                shutil.copy2(run_dir / rel, fresh / rel)
            else:
                (fresh / f"{rel}.absent").touch()
        fresh.rename(run_dir / KEPT_WORDS)
        try:
            built = (body.get("design_record") or {}).get("file") or ""
            for rel in WORDS_FILES if built.endswith("-design-record.json") else ():
                raw = self._fetch(client_id, run_id, f"{built.removesuffix('design-record.json')}words/{rel}")
                if raw is not None:
                    self.host.keep_file(client_id, run_id, rel, raw)
            yield
        finally:
            self._put_words_back(run_dir)

    def _fetch(self, client_id, run_id, rel):
        try:
            return self.host.fetch_file(client_id, run_id, rel)
        except (Refusal, OSError, ValueError):
            return None

    def _fetch_first(self, client_id, run_id, *candidates):
        for rel in candidates:
            raw = self._fetch(client_id, run_id, rel)
            if raw is not None:
                return rel, raw
        return None, None

    def _json_first(self, client_id, run_id, *candidates):
        rel, raw = self._fetch_first(client_id, run_id, *candidates)
        if raw is None:
            return None, None, None
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            doc = None
        return rel, raw, doc

    def _latest_body(self, client_id, run_id, kind):
        found = self.store.find(client_id, kind, run_id=run_id) or []
        return found[-1].get("body") if found else None

    def _destination(self, client_id, run_id, page_key):
        found = [d for d in (self.store.find(client_id, "destination", run_id=run_id) or [])
                 if any(isinstance(p, dict) and p.get("page_key") == page_key for p in d.get("pages") or [])]
        return found[-1] if found else None

    def _run_plan(self, client_id, run_id):
        doc = self._json_first(client_id, run_id, "conversion-plan.json")[2]
        return doc if isinstance(doc, dict) else None

    def _not_the_landing_page(self, client_id, run_id, body):
        """Plain words for what the run's stored records say this page is, when they say it is not the landing page.

        Read from the stored records only (F22FU3-A2): the revision's own page_kind, or a page_set of this run
        naming the page as a step while the revision carries no design record of Skill 71's (F23 stores its steps
        so, its first step with the kind "sales"). Anything else, or nothing, counts as a landing page."""
        if NOT_LANDING_KINDS.get(body.get("page_kind")):
            return NOT_LANDING_KINDS[body["page_kind"]]
        if body.get("design_record") is None and self._in_a_page_set(client_id, run_id, body.get("page_key")):
            return "a step page of a set"
        return None

    def _in_a_page_set(self, client_id, run_id, page_key):
        if not page_key:
            return False
        for record in self.store.find(client_id, "page_set", run_id=run_id) or []:
            for revision in range(record.get("revision") or 1, 0, -1):  # every revision: a stopped rebuild writes fewer steps
                held = self.store.get(client_id, "page_set", record["record_id"], revision=revision)
                steps = (held or {}).get("body", {}).get("steps") or []
                if any(isinstance(step, dict) and step.get("page_key") == page_key for step in steps):
                    return True
        return False

    def _ad_match_from_run(self, client_id, run_id, page_key):
        """The ad match brief the run folder holds for this page, when one was kept."""
        doc = self._json_first(client_id, run_id, f"page/{page_key}/ad-match.json")[2]
        if isinstance(doc, dict):
            return doc
        intake = self._json_first(client_id, run_id, "intake.json")[2]
        brief = intake.get("ad_match") if isinstance(intake, dict) else None
        if isinstance(brief, dict):
            return brief
        if isinstance(brief, str):
            doc = self._json_first(client_id, run_id, brief)[2]
            if isinstance(doc, dict):
                return doc
        return None

    def _brand_path(self, client_id, run_id, run_dir):
        """The client's own brand file, found where assemble_page.py finds it: in the run folder, never in Skill 71's."""
        intake = self._json_first(client_id, run_id, "intake.json")[2]
        if not isinstance(intake, dict) or not intake.get("brand_file"):
            raise skill71.SkillRefused("the brand file", ["intake.json names no brand_file for this client"], 1,
                                       code="missing_prerequisite")
        return str(run_dir / str(intake["brand_file"]))

    def _validate_page_argv(self, folder, run_dir, html_path, brand_path):
        return [sys.executable, skill71.script(folder, "scripts", "validate_page.py"), html_path,
                "--brand", brand_path, "--mode", "page", "--run-dir", str(run_dir)]

    def _check_children(self, folder, client_id, run_id, run_dir, *, against_plan=True, measured=None):
        """Skill 71's page check and measured design checks on responsive-html/index.html, and its conversion
        check against the run's plan when against_plan: page.check leaves that one out for a page the stored
        records say is not the landing page, and only there (F22FU3-A1). The two measured checks always run.
        Each check that ran is added to `measured` when a list is given."""
        html_path = str(run_dir / "responsive-html" / "index.html")
        steps = (
            ("validate_page.py", self._validate_page_argv(folder, run_dir, html_path,
                                                          self._brand_path(client_id, run_id, run_dir))),
            ("validate_design.py", [sys.executable, skill71.script(folder, "scripts", "validate_design.py"), str(run_dir)]),
        ) + ((("conversion_check.py", [sys.executable, skill71.conversion_check(folder), str(run_dir)]),)
             if against_plan else ())
        failures = []
        for name, argv in steps:
            answer = skill71.call(self.host, argv, folder=str(run_dir), timeout=self.timeout)
            found = []
            if answer.get("exit_code"):
                said = skill71.output_lines(answer)  # what failed is told, not the notes printed before it
                lines = [skill71.line_text(f"{name}: {line}") for line in [one for one in said if one.startswith("FAIL")] or said]
                found = lines or [skill71.line_text(f"{name} refused the page (exit {answer.get('exit_code')}).")]
            if measured is not None:
                measured.append(self._measured(CHECK_NAMES[name], found))
            failures += found
        return failures

    @staticmethod
    def _measured(name, failures):
        return {"check_name": name, "passed": not failures, "detail": skill71.line_text(failures[0]) if failures else None}

    def _keep_checks(self, command, record_id, inputs, measured):
        """The checks of one stored revision, kept where the owner's yes and the editor's checks panel read them
        (Design 8, F80-A7). Checking the revision again replaces what is shown, never the revision."""
        key = f"{record_id}:r{inputs['revision']}"
        body = {"page_key": inputs["page_key"], "version": inputs["version"], "revision": inputs["revision"],
                "measured_checks": measured}
        kept = self.store.get(command["client_id"], CHECKS_KIND, key)
        if kept is None or kept["body"] != body:
            self.store.put(CHECKS_KIND, records.new(
                "stored_record", **{name: command[name] for name in records.SCOPE}, kind=CHECKS_KIND, record_id=key,
                revision=kept["revision"] + 1 if kept else 1, body=body))

    def _look(self, folder, client_id, run_id, run_dir, *, look_only=False, pictures=(), builder=None):
        """Run Skill 71's look (D16's repair loop, at most three rounds). Exit 1 is a look that did not pass."""
        argv = [sys.executable, skill71.script(folder, "scripts", "visual_repair.py"), str(run_dir)]
        if look_only:
            argv += ["--look-only", "--builder-session", builder]
            for role in pictures:
                argv += ["--picture", f"{role}={skill71.look_picture(role)}"]
        elif builder:  # a page Skill 71 built: the look still needs the session that built it named (F22FU3-A4)
            argv += ["--builder-session", builder]
        written = run_dir / "private" / "reviews" / ("look-only" if look_only else "responsive-html")
        for old in written.glob("visual-check-*"):  # an earlier page's review would hide why this one has none
            old.unlink()
        # visual_repair.py itself starts the second reviewer of a round, on a new packet; asking again here would add tries at the code word.
        answer = skill71.call(self.host, argv, folder=str(run_dir), timeout=max(self.timeout, LOOK_SECONDS))
        if answer.get("exit_code") not in (0, 1):
            raise skill71.SkillRefused("visual_repair.py", skill71.output_lines(answer) or [], answer.get("exit_code"))
        return answer

    @staticmethod
    def _reviewer_stopped(answer):
        """The last reviewer's own last words where it ended without finishing, "" where it finished."""
        lines = [line.strip() for line in str(answer.get("output") or "").splitlines()]
        started = [number for number, line in enumerate(lines) if re.match(r"REVIEWER round \d+: exit ", line)]
        if not started or re.match(r"REVIEWER round \d+: exit 0 ", lines[started[-1]]):
            return ""
        said = lines[started[-1] + 1] if started[-1] + 1 < len(lines) else ""
        return "it gave no reason" if said.startswith("FAIL") or not said else said

    @staticmethod
    def _refused_reasons(report):
        """Why a look report was refused, as the owner may read it: no folder path, one plain line each, a missing look first."""
        reasons = [skill71.at_sentence(skill71.without_paths(str(one)))
                   for one in ((report or {}).get("reasons") or []) if str(one).strip()]
        return [one for one in reasons if " is missing" in one] + [one for one in reasons if " is missing" not in one]

    @staticmethod
    def _fit_reasons(reasons, room):
        """As many recorded reasons as fit in `room` characters, the rest counted."""
        shown, used = [], 0
        for one in reasons:
            piece = one if not shown else "; " + one
            if len(piece) <= room - used:
                shown.append(one)
                used += len(piece)
                continue
            if not shown and room > 12:
                shown.append(skill71.at_sentence(one, room))
            break
        more = len(reasons) - len(shown)
        return "; ".join(shown) + (f" and {more} more" if more else "") if shown else ""

    @staticmethod
    def _refused_owner_line(report):
        """The owner's plain sentence for a refused look: the recorded reasons, and a retry only when one is recorded."""
        reasons = Skill71Adapter._refused_reasons(report)
        asked = ", also when its reasons were asked for once more" if (report or {}).get("notes_to_write_again") else ""
        start = f"The page is not offered: a reader's report could not be used{asked}"
        end = " That says nothing against the page. Ask for the page again: it is looked at anew."
        said = Skill71Adapter._fit_reasons(reasons, 300 - len(start) - len(end) - (3 if reasons else 1))
        return start + (f": {said}" if said else "") + "." + end

    @staticmethod
    def _stopped_owner_line(answer, report):
        """The owner's plain sentence for a reviewer that stopped: its last words, never a count or a claim about scores,
        and the look the report records as missing."""
        stopped = Skill71Adapter._reviewer_stopped(answer)
        if not stopped:
            return ""
        reasons = Skill71Adapter._refused_reasons(report)
        head, prefix = " The look recorded: ", "The page is written and laid out, but its reviewer stopped: "
        reserve = len(head) + (len(reasons[0]) if reasons else 0) + 1
        stopped = skill71.at_sentence(stopped, max(300 - len(prefix) - 1 - reserve, 40))
        if not stopped.endswith((".", "!", "?")):
            stopped += "."
        line = prefix + stopped
        if reasons and len(line) + len(head) + 2 < 300:
            said = Skill71Adapter._fit_reasons(reasons, 300 - len(line) - len(head) - 1)
            if said:
                line += head + said + "."
        if len(line) > 300:
            line = prefix + skill71.at_sentence(stopped, 300 - len(prefix))
        return line

    def _look_only(self, command, folder, run_dir, html_file, html_raw, brief):
        """Look at one stored revision of a page Skill 71 did not build, and return the look's reports.

        The look gets a folder of its own, made new each time: Skill 71 keeps one look per folder and its repair
        loop repairs the page it finds there, and the run folder holds the landing page. The pictures are made
        here from the revision's HTML, never taken from its record: a text change or a question block keeps the
        pictures of the revision before it."""
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        own = f"{inputs['page_key']}/{inputs['version']}/r{inputs['revision']}-look-only"
        look_dir, page = run_dir / own, "responsive-html/index.html"  # where page.check has put this revision
        shutil.rmtree(look_dir, ignore_errors=True)
        if look_dir.exists():
            raise skill71.SkillRefused("the look", ["an earlier look at this page revision could not be removed"],
                                       code="unavailable")
        # visual_repair.py looks only where the intake says design system 2; this look takes a page of any.
        intake = {"design_system": 2, **({"ad_match": brief} if brief else {})}
        self.host.keep_file(client_id, run_id, f"{own}/intake.json", records.canonical(intake).encode("utf-8"))
        answer = skill71.call(self.host, [sys.executable, Path(__file__).with_name("pictures.py"),
                                          skill71.script(folder, "scripts"), look_dir, run_dir / page],
                              folder=str(look_dir), timeout=self.timeout)
        made = {role: self._fetch(client_id, run_id, f"{own}/{skill71.look_picture(role)}")
                for role in ("full-390", "full-1440", "form-390", "form-1440")}
        made = {role: skill71.sha256_hex(raw) for role, raw in made.items() if raw is not None}
        if answer.get("exit_code") or not {"full-390", "full-1440"} <= set(made):
            raise skill71.SkillRefused(
                "the look", ["the phone and desktop pictures of this page revision could not be made on this machine, "
                             "so nobody looked at it", *skill71.picture_problems(answer)], code="unavailable")
        self._look(folder, client_id, run_id, look_dir, look_only=True, pictures=made,
                   builder=f"ufa-skill71-{command['command_id']}")
        reports = skill71.read_look_reports(self.host, client_id, run_id, "look-only", own=f"{own}/")
        last = reports[-1]["doc"] if reports else None
        if not isinstance(last, dict) or last.get("status") != "passed":
            return reports
        seen = {p.get("role"): p.get("cut_from") or p.get("sha256") for p in last.get("pictures") or []}
        if (any(seen.get(role) != digest for role, digest in made.items())
                or any(self._fetch(client_id, run_id, rel) != html_raw for rel in (page, html_file))):
            raise skill71.SkillRefused("the look", ["the pictures that were looked at are not pictures of this page "
                                                    "revision as it is now"], code="check_failed")
        # Nothing here can be repaired, so a later round is the same pictures asked again: the first round counts.
        return reports[:1]

    def _next_revision(self, client_id, record_id):
        number = 1
        while self.store.get(client_id, "page_revision", record_id, revision=number) is not None:
            number += 1
        return number

    @staticmethod
    def _scripts(html):
        import re
        return [m.group(1) for m in re.finditer(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", html, re.I)]

    @staticmethod
    def _creative_ids(brief):
        source = brief.get("source") if isinstance(brief, dict) else None
        if isinstance(source, str) and source.startswith("creative:"):
            first = source.split("creative:", 1)[1].split(",")[0].strip()
            if first:
                return [first]
        return []

    # ---- page.build -------------------------------------------------------------------------------

    def _build_page(self, command):
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        if inputs["design_system"] != 2:
            return self._refused(command, "Every page is requested with design system 2.", "invalid_input",
                                 "Ask for the page with design_system 2.")
        if inputs["picture_limit"] > 0 and not inputs["picture_approval_id"]:
            return self._refused(command,
                                 "A paid picture needs the owner's yes first: picture_limit is above 0 and picture_approval_id is null.",
                                 "not_authorized", "Ask the owner to approve the paid pictures, then ask again.",
                                 retry="after_owner")
        asked = self.page_questions(client_id, run_id, inputs["page_kind"])  # before Skill 71 is reached for: also asked where it is not installed
        if asked:
            return self._refused(command, **asked)
        if skill71.skill71_kind(inputs["page_kind"])[0] != "sales" and not inputs["form_id"] and self._writes_here(client_id, run_id):
            return self._refused(command, "This page needs its form first: make the form, then build the page with that form's id.",  # as desk.py says it
                                 "missing_prerequisite",
                                 "Ask the owner which form of the account this page uses, or make the form first. Then send this again with its id as form_id.")
        folder, problem_result = self._require_skill71(command)
        if problem_result:
            return problem_result
        page_key, version = inputs["page_key"], VERSION_A
        record_id = f"{run_id}:{page_key}:{version}"
        run_dir = self._run_dir(client_id, run_id)
        self._put_words_back(run_dir)
        brief = inputs["ad_match_brief"]
        brief_rel = f"page/{page_key}/ad-match.json"
        brief_path = None
        if brief is not None:
            self.host.keep_file(client_id, run_id, brief_rel, records.canonical(brief).encode("utf-8"))
            brief_path = str(run_dir / brief_rel)
        kind71, form = skill71.skill71_kind(inputs["page_kind"])
        # write_intake.py writes intake.json whole, so what the client already chose for this run is handed back to it.
        kept = self._json_first(client_id, run_id, "intake.json")[2]
        kept = kept if isinstance(kept, dict) else {}
        owner = kept.get("brand_owner")  # Skill 71 uses the client's brand only while the intake names its owner
        owner = owner if isinstance(owner, str) and owner.strip() else client_id
        intake = [sys.executable, skill71.script(folder, "scripts", "write_intake.py"), str(run_dir),
                  "--page-version", form, "--copy-version", form, "--page-kind", kind71,
                  "--brand-owner", owner, "--image-cap", str(inputs["picture_limit"]),
                  "--design-system", "2", "--traffic-temperature", inputs["visitor_temperature"]]
        answers, style, brand = kept.get("answers_file"), kept.get("design_style"), kept.get("brand_file")
        writes = self._writes_here(client_id, run_id)
        if writes:
            intake += self._answered(folder, command, run_dir, kind71, form, brief)
        elif isinstance(answers, str) and answers and (run_dir / answers).is_file():
            intake += ["--answers-file", str(run_dir / answers)]
        elif style in ("A", "B", "C") and isinstance(brand, str) and brand:
            intake += ["--design-style", style, "--design-style-source", kept.get("design_style_source") or "client_choice",
                       "--brand-file", brand]
        else:
            return self._refused(
                command, "This run has no page design style and brand file yet: Skill 71's intake has to be answered by the client first.",
                "missing_prerequisite",
                "Run Skill 71's write_intake.py for this run with the client's answers file (design style A, B or C and the client's brand), "
                "then ask again.")
        if brief_path:
            intake += ["--ad-match", brief_path]
        if inputs["form_id"]:
            intake += ["--handoff-form-name", inputs["form_id"], "--handoff-form-id", inputs["form_id"]]
        else:
            intake += ["--handoff-missing-reason", "the form identity comes from F24 and F27 after the page is built"]
        answer = skill71.call(self.host, intake, folder=str(run_dir), timeout=self.timeout)
        self._keep_client_choices(client_id, run_id, kept)
        if answer.get("exit_code"):
            raise skill71.SkillRefused("write_intake.py", skill71.output_lines(answer), answer.get("exit_code"))
        try:
            return self._write_and_look(command, folder, client_id, run_id, run_dir, brief, writes, record_id)
        finally:  # it ended by itself, whatever came of it, so the next ask counts anew; a computer that is cut off never gets here
            if writes:
                with suppress(Refusal, OSError):
                    self.host.keep_file(client_id, run_id, LOOK_COUNT, b"{}")

    def _write_and_look(self, command, folder, client_id, run_id, run_dir, brief, writes, record_id):
        """The words, the layout, the look with its repairs, and the stored revision."""
        inputs = command["inputs"]
        if writes:
            self._write_words(folder, client_id, run_id, run_dir)
        fonts = "font-action-plan/font-map.json"
        if self._fetch(client_id, run_id, fonts) is None:
            # Skill 71 has no script for this stage: a worker session (a model) writes the map and checks the fonts online.
            self._pass_on_reports(command)
            return self._refused(
                command, f"The run has no {fonts}: Skill 71's font-action-plan stage has to run before the page is assembled.",
                "missing_prerequisite",
                "Have Skill 71 run its font-action-plan stage for this run, which writes that file, then ask again.")
        self._lay_out(command, folder, client_id, run_id, run_dir, brief)
        only_owner = self._look_and_repair(command, folder, client_id, run_id, run_dir, brief, writes)
        return self._finish_page(command, folder, client_id, run_id, run_dir, record_id=record_id,
                                 page_key=inputs["page_key"], version=VERSION_A, inputs=inputs, brief=brief,
                                 expect_version_b=False, only_owner=only_owner)

    def _lay_out(self, command, folder, client_id, run_id, run_dir, brief):
        """The page from its approved words, and Skill 71's checks of it; whatever they refuse stops the build."""
        plan, ad_promise = self._run_plan(client_id, run_id), promise.ad_promise(brief)
        if plan is not None and plan.get("ad_promise") != ad_promise:  # the plan is written before the brief is known
            self.host.keep_file(client_id, run_id, "conversion-plan.json", (json.dumps(
                {**plan, "ad_promise": ad_promise}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        assemble = [sys.executable, skill71.script(folder, "scripts", "assemble_page.py"), str(run_dir)]
        answer = skill71.call(self.host, assemble, folder=str(run_dir), timeout=self.timeout)
        if answer.get("exit_code"):
            raise skill71.SkillRefused("assemble_page.py", skill71.output_lines(answer), answer.get("exit_code"))
        failures = self._check_children(folder, client_id, run_id, run_dir)
        if failures:
            raise skill71.SkillRefused("Skill 71's page checks", failures, 1, code="check_failed")

    def _look_and_repair(self, command, folder, client_id, run_id, run_dir, brief, writes):
        """The look, and after a refused one the repair of what it named. Skill 71's own repair rounds only move the design (visual_repair.py
        may not touch a word), so words and choices of picture go back to the page's writer here: the copy's checks and review, the layout, the
        page checks and a whole new look follow. Returns the one sentence for the owner when only the owner can help.
        What is used up is kept with the run before each step, because a job at its time limit goes on in a new computer."""
        count = {"rewrites": 0, "looks": 0, **((self._json_first(client_id, run_id, LOOK_COUNT)[2] or {}) if writes else {})}

        def keep(**now):
            count.update(now)
            if writes:
                self.host.keep_file(client_id, run_id, LOOK_COUNT, json.dumps(count).encode("utf-8"))

        while True:
            turn = count["rewrites"]
            if count["looks"] >= MOST_LOOKS:
                raise skill71.SkillRefused("the look", [f"the page is written and laid out, but the look at it was cut off {MOST_LOOKS} times before it ended"],
                                           code="unavailable")
            keep(looks=count["looks"] + 1)
            answer = self._look(folder, client_id, run_id, run_dir, look_only=False, builder=f"ufa-skill71-{command['command_id']}")
            reports = skill71.read_look_reports(self.host, client_id, run_id, "responsive-html") if writes else []
            if not reports or skill71.look_status(reports[-1]["doc"], reports[-1]["round"]) != "blocked":
                return self._stopped_owner_line(answer, reports[-1]["doc"] if reports else None)
            self._desk("look", folder, run_dir, str(turn))
            asked = json.loads(self._fetch(client_id, run_id, "writing/look-repair.json"))
            if turn >= REWRITES or not asked["defects"]:
                return asked["owner"]
            keep(rewrites=turn + 1, looks=0)
            self._send_back(client_id, run_id, asked["defects"])
            self._write_words(folder, client_id, run_id, run_dir)
            self._lay_out(command, folder, client_id, run_id, run_dir, brief)

    def _send_back(self, client_id, run_id, defects):
        """The written page as a reviewer returned it: its stages are open again and its files stay, so only what is named changes."""
        node = {"status": "pending", "attempts": [], "retry_context": f"\n## The look sent the page back\n\n{RETURNED}\n{defects}\n"}
        self.host.keep_file(client_id, run_id, "private/runner-state.json", json.dumps({"nodes": {"copy:work:stage": node}}).encode("utf-8"))
        self.host.keep_file(client_id, run_id, "private/state.json", b"{}")

    # ---- the words, where this machine writes them itself -----------------------------------------------------

    def _writes_here(self, client_id, run_id):
        """True where the host hands Skill 71's swarm runner a page worker, for a run whose words nobody else wrote."""
        return bool(getattr(self.host, "writes_pages", False)) and (
            self._fetch(client_id, run_id, "writing/facts.json") is not None
            or self._fetch(client_id, run_id, "font-action-plan/font-map.json") is None)

    def page_questions(self, client_id, run_id, page_kind=None):
        """What the owner has not answered yet, as the words of a refusal; None when the page can be written, or is not written here."""
        if not self._writes_here(client_id, run_id):
            return None
        form = skill71.skill71_kind(page_kind)[1]
        known = writing.answers(self._latest_body(client_id, run_id, "offer"))
        asked = writing.missing(known, page_kind, form)
        if not asked:
            return None
        count = sum(1 for one in asked if not one.keys() & {"optional", "only_when"})
        return {"message": f"I need {count} answer{'s' if count > 1 else ''} before this page can be written. The first is: {asked[0]['question']}",
                "code": "missing_prerequisite", "details": {"questions": asked},
                "recovery": "Ask the owner every question in details.questions in one message. Send what the owner answers as one offer.answer with "
                            "answers, and the pictures as one more when all of it is over 2,500 characters. After the owner's yes to those words, "
                            "send this again."}

    def _desk(self, what, folder, run_dir, *rest):
        answer = skill71.call(self.host, [sys.executable, Path(__file__).with_name("desk.py"), what, folder, run_dir, *rest],
                              folder=str(run_dir), timeout=self.timeout,
                              optional_settings=("GOHIGHLEVEL_API_KEY",) if what == "brief" else ())  # it looks the owner's pictures up and keeps light copies
        if answer.get("exit_code"):
            raise skill71.SkillRefused("the page's preparation", skill71.output_lines(answer), code="missing_prerequisite")

    def _answered(self, folder, command, run_dir, kind71, form, brief):
        """The owner's stored answers as Skill 71's own answers file; returns what write_intake.py is told of them."""
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        known = writing.answers(self._latest_body(client_id, run_id, "offer"))
        known.pop("audience_profile", None)  # it chooses which pages are planned; the writer reads `audience`
        facts = {"run_id": run_id, "location_id": command["location_id"], "page_key": inputs["page_key"], "page_kind": kind71, "form": form,
                 "temperature": inputs["visitor_temperature"], "form_id": inputs["form_id"], "ad_promise": promise.ad_promise(brief),
                 "fewest_pictures": writing.FEWEST_PICTURES, "answers": known}
        raw = (json.dumps(facts, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        again = self._fetch(client_id, run_id, "writing/facts.json") == raw
        # Work that was cut off goes on from what is done. Other answers, or another page, are a new page: every old word goes.
        # Emptied and not deleted, because a deleted file would come back from the company's files.
        state = self._json_first(client_id, run_id, "private/runner-state.json")[2] or {}
        nodes = {name: node for name, node in (state.get("nodes") or {}).items() if node.get("status") not in ("running", "blocked")}
        for name, node in (state.get("nodes") or {}).items():
            told = self._sent_back(client_id, run_id, name, node) if node.get("status") == "running" else ""
            if node.get("status") == "blocked" and ":work:" in name:
                # New words are reviewed anew, and the writer reads what was wrong with the ones before.
                nodes.pop(name.replace(":work:", ":review:"), None)
                defects = str(node.get("blocked_reason") or "").partition(REVIEW_FAILED)[2]
                if defects:
                    nodes[name] = {"status": "pending", "attempts": [], "retry_context": f"\n{RETURNED}\n" + re.sub(r"\n\s*\n", "\n", defects.strip()) + "\n"}
            if told:
                nodes[name] = {**node, "status": "pending", "retry_context": told}
        self.host.keep_file(client_id, run_id, "private/runner-state.json",
                            json.dumps({**state, "nodes": nodes} if again else {}).encode("utf-8"))
        if not again:
            self.host.keep_file(client_id, run_id, "private/state.json", b"{}")
            for name in WRITTEN:
                self.host.keep_file(client_id, run_id, name, b"\n")
            self.host.keep_file(client_id, run_id, LOOK_COUNT, b"{}")
            self.host.keep_file(client_id, run_id, "writing/facts.json", raw)
        self._desk("answers", folder, run_dir)
        flags = ["--answers-file", "intake/answers.json"]  # from the run folder, which is in another place at every start
        if kind71 == "sales":
            price = json.loads(self._fetch(client_id, run_id, "writing/attestation.json"))["price"]
            flags += ["--approved-price", f"{price['amount']}:{price['currency']}", "--checkout-attestation-json", "writing/attestation.json"]
        return flags

    def _sent_back(self, client_id, run_id, name, node):
        """What a piece of writing that was cut off had been sent back for: the runner takes it out of its state when the writer starts,
        and the writer's brief still holds it."""
        stage, kind, item = name.split(":")
        brief = self._fetch(client_id, run_id, f"private/briefs/{stage}-{item}-{kind}-attempt{len(node.get('attempts') or []) + 1}.md") or b""
        _, returned, defects = brief.decode("utf-8", errors="replace").partition(RETURNED)
        return returned and f"\n{RETURNED}\n{defects.strip().split(chr(10) * 2)[0]}\n"

    def _write_words(self, folder, client_id, run_id, run_dir):
        """Skill 71's copy and font stages through its own swarm runner, then its conversion plan."""
        self._desk("brief", folder, run_dir)
        answer = skill71.call(self.host, [sys.executable, skill71.script(folder, "scripts", "swarm_runner.py"), run_dir,
                                          "--stages", "copy,font-action-plan", "--runtime", "generic-shell"],
                              folder=str(run_dir), timeout=WRITE_SECONDS)
        if answer.get("exit_code"):
            stopped = [line for line in (answer.get("output") or "").splitlines() if line.strip().startswith("- ")]
            for name, node in self._stopped(client_id, run_id):
                _, by_review, remarks = str(node.get("blocked_reason") or "").partition(REVIEW_FAILED)
                if by_review:
                    raise skill71.SkillRefused("the writing of the page", [f"{name}: {node['blocked_reason']}"], remarks=remarks)
            stopped = self._stopped(client_id, run_id)
            raise skill71.SkillRefused("the writing of the page", self._why_stopped(client_id, run_id) or stopped or skill71.output_lines(answer),
                                       plain=f"No page was made: {self._worker_said(client_id, run_id) or 'its words were not finished.'}" if stopped else None)
        self._desk("primary", folder, run_dir)
        answer = skill71.call(self.host, [sys.executable, Path(folder).parent / "shared-utils/signature_launch/design/conversion/conversion_plan.py",
                                          run_dir], folder=str(run_dir), timeout=self.timeout)
        if answer.get("exit_code"):
            raise skill71.SkillRefused("conversion_plan.py", skill71.output_lines(answer), answer.get("exit_code"))

    def _stopped(self, client_id, run_id):
        nodes = (self._json_first(client_id, run_id, "private/runner-state.json")[2] or {}).get("nodes") or {}
        return [(name, node) for name, node in nodes.items() if node.get("status") == "blocked"]

    def _why_stopped(self, client_id, run_id):
        """What each stopped piece of writing said last: the runner itself keeps only that it stopped."""
        return [skill71.line_text(f"{name}: {str(node.get('retry_context') or node.get('blocked_reason')).split('Stderr tail:')[-1]}")
                for name, node in self._stopped(client_id, run_id)]

    def _worker_said(self, client_id, run_id):
        """The writer's own reason, such as a model that cannot be reached. The runner's other words are for the next writer, not for an owner."""
        said = (str(node.get("retry_context") or "").partition("Stderr tail:")[2].strip() for _, node in self._stopped(client_id, run_id))
        return next(filter(None, said), "")

    def _keep_client_choices(self, client_id, run_id, kept):
        """Put the client's checkout, imported launch plan and publishing target back in the intake Skill 71 wrote anew:
        page.build does not hand them to its writer, and a page planned again later is planned from this file."""
        written = self._json_first(client_id, run_id, "intake.json")[2]
        if not isinstance(written, dict):
            return
        def missing(old, new, fields=CHECKOUT_FIELDS):
            return {key: old[key] for key in fields if old.get(key) is not None and new.get(key) is None}
        old, new = (doc.get("funnel_handoff") if isinstance(doc.get("funnel_handoff"), dict) else {} for doc in (kept, written))
        top, handoff = missing(kept, written, CHECKOUT_FIELDS + LAUNCH_FIELDS), missing(old, new)
        if top or handoff:
            whole = {**written, **top, **({"funnel_handoff": {**new, **handoff}} if handoff else {})}
            self.host.keep_file(client_id, run_id, "intake.json", (json.dumps(whole, indent=2) + "\n").encode("utf-8"))

    # ---- page.build_version_b -----------------------------------------------------------------------

    def _build_version_b(self, command):
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        page_key, version, idea, approval = inputs["page_key"], VERSION_B, inputs["idea"], inputs["picture_approval_id"]
        if idea == "B2" and not approval:
            return self._refused(command,
                                 "Idea B2 makes one paid picture, which needs its own owner approval first (picture_approval_id is null).",
                                 "not_authorized", "Ask the owner to approve the paid picture for idea B2, then ask again.",
                                 retry="after_owner")
        if inputs.get("words") and idea not in ("B0", "B3", "B4"):
            return self._refused(command, f"Idea {idea} puts no new words on the page, so nothing was built.", "invalid_input",
                                 "Leave words out, or ask for idea B0, B3 or B4.")
        folder, problem_result = self._require_skill71(command)
        if problem_result:
            return problem_result
        base_id = f"{run_id}:{page_key}:{VERSION_A}"
        base = self.store.get(client_id, "page_revision", base_id, revision=inputs["from_revision"])
        if base is None:
            return self._refused(
                command, f"There is no stored page revision {base_id} at revision {inputs['from_revision']} to build version B from.",
                "missing_prerequisite", "Build version A of the page first.")
        record_id = f"{run_id}:{page_key}:{version}"
        run_dir = self._run_dir(client_id, run_id)
        argv = [sys.executable, skill71.script(folder, "scripts", "build_version_b.py"), str(run_dir),
                "--page-key", page_key, "--from-revision", str(inputs["from_revision"]), "--idea", idea,
                "--reason", inputs["reason"], "--number-to-move", inputs["number_to_move"], "--design-system", "2"]
        words = f"page/{page_key}/version-b-changes.json"
        approved = f"page/{page_key}/version-b-approved-copy.md"
        if idea in ("B0", "B3", "B4"):  # the builder refuses every other idea when it is handed a words file
            if self._writes_here(client_id, run_id):
                with self._words_of(client_id, run_id, run_dir, base["body"]):
                    self._version_b_words(folder, command, run_dir, words, approved)
            elif self._fetch(client_id, run_id, words) is None:
                return self._refused(
                    command, f"Idea {idea} changes words, and the approved words for this page are not written yet ({words}).",
                    "missing_prerequisite",
                    "Have the words written and reviewed under the page copy rules, save them as that file, then ask again.")
            held = [line.replace("\u00a0", " ") for line in _strings(self._json_first(client_id, run_id, words)[2])]
            if inputs.get("words") and inputs["words"] not in held:
                return self._refused(command, f"The words file of this page does not hold the owner's own new words ({words}).",
                                     "missing_prerequisite", "Put the owner's words into that file exactly, then ask again.")
            argv += ["--changes", str(run_dir / words)]
        if self._fetch(client_id, run_id, approved) is not None:
            argv += ["--approved-copy", str(run_dir / approved)]
        if idea == "B2" and approval:  # only idea B2 (one paid picture) may spend, and only with its approval
            argv += ["--allow-paid", "--picture-approval-id", approval]
        with self._words_of(client_id, run_id, run_dir, base["body"]):
            answer = skill71.call(self.host, argv, folder=str(run_dir), timeout=self.timeout)
            if answer.get("exit_code"):
                raise skill71.SkillRefused("build_version_b.py", skill71.output_lines(answer), answer.get("exit_code"))
            failures = self._check_children(folder, client_id, run_id, run_dir)
            if failures:
                raise skill71.SkillRefused("Skill 71's page checks", failures, 1, code="check_failed")
            self._look(folder, client_id, run_id, run_dir, look_only=False,
                       builder=f"ufa-skill71-{command['command_id']}")
            return self._finish_page(command, folder, client_id, run_id, run_dir, record_id=record_id,
                                     page_key=page_key, version=version, inputs=inputs, brief=None, expect_version_b=True,
                                     base_body=base["body"])

    def _version_b_words(self, folder, command, run_dir, words, approved):
        """Version B's own words, by a writer session and a reviewer session of the page worker; kept until another idea is asked for."""
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        asked = json.dumps({name: inputs[name] for name in ("idea", "from_revision", "reason", "words") if name in inputs}, sort_keys=True).encode("utf-8")
        marker, scores = words.replace("-changes.json", "-asked.json"), "writing/version-b-review.json"
        if self._fetch(client_id, run_id, marker) == asked:
            return
        own = [inputs["words"]] if inputs.get("words") else []  # the owner's own, said yes to: they stand on the page as they are
        self._desk("version_b", folder, run_dir, inputs["idea"], inputs["reason"], *own)
        brief, sent_back = self._fetch(client_id, run_id, "writing/version-b.md").decode("utf-8"), ""

        def session(role, instructions):
            worker = self.host.start_skill71_worker(client_id, run_id, role, instructions)
            if worker.get("state") != "started":
                raise skill71.SkillRefused("the writing of version B", [str(worker.get("line"))], code="unavailable")

        writes = not own or inputs["idea"] == "B0"  # the one place of B3 and B4 is the owner's; B0 has more places
        for _ in range(2 if writes else 1):  # the reviewer may send the words back once, as Skill 71's own runner does
            if writes:
                session("builder", f"{brief}{sent_back}\n\ndraft_file={words}")
            if own:
                self._desk("own_words", folder, run_dir, words, inputs["idea"], *own)
            written = self._json_first(client_id, run_id, words)[2]
            session("reviewer", f"{brief}\n\n## The new words\n\n{json.dumps(written, indent=1, ensure_ascii=False)}\n\nscores_file={scores}")
            said = self._json_first(client_id, run_id, scores)[2] or {}
            low = [name for name, one in (said.get("criteria") or {}).items() if one["score"] < 8]
            if said.get("verdict") == "pass" and said.get("criteria") and not low:
                self._desk("hold", folder, run_dir, words)
                written = self._json_first(client_id, run_id, words)[2]
                lines = [line for line in _strings(written) if line.strip()]
                self.host.keep_file(client_id, run_id, approved, ("\n".join(lines) + "\n").encode("utf-8"))
                self.host.keep_file(client_id, run_id, marker, asked)
                return
            sent_back = "\n\n## What the reviewer sent back\n\n" + (said.get("defects") or "Too low: " + ", ".join(low))
        raise skill71.SkillRefused("the review of version B's words", [sent_back.split("\n\n")[-1]], code="check_failed")

    # ---- the shared finish of a build: store the revision, report it, offer it only when it passed ----

    def _version_b_record(self, client_id, run_id, page_key, revision, inputs):
        rel, raw, doc = self._json_first(client_id, run_id, "version-b.json", "responsive-html/version-b.json")
        if not isinstance(doc, dict):
            raise skill71.SkillRefused("the Version B record", ["Skill 71 wrote no readable version-b.json"], 1, code="check_failed")
        problems = []
        if doc.get("idea") != inputs["idea"]:
            problems.append(f"the Version B record names idea {doc.get('idea')!r}, not the idea {inputs['idea']!r} that was asked for")
        if doc.get("number_to_move") != inputs["number_to_move"]:
            problems.append(f"the Version B record moves {doc.get('number_to_move')!r}, not {inputs['number_to_move']!r}")
        if problems:
            raise skill71.SkillRefused("the Version B record", problems, 1, code="check_failed")
        kept = self.host.keep_file(client_id, run_id, f"{page_key}/{VERSION_B}/r{revision}-version-b.json", raw)
        try:
            return records.check_shape("version_b_record", {
                "idea": doc.get("idea"), "reason": doc.get("reason"), "number_to_move": doc.get("number_to_move"),
                "unchanged": doc.get("unchanged"), "file": kept, "sha256": skill71.sha256_hex(raw)})
        except records.ContractError as exc:
            raise skill71.SkillRefused("the Version B record", [f"not a valid Version B record: {exc}"], 1, code="check_failed") from None

    def _finish_page(self, command, folder, client_id, run_id, run_dir, *, record_id, page_key, version, inputs,
                     brief, expect_version_b, base_body=None, only_owner=""):
        the_base = base_body or {}
        stage = "responsive-html"
        html_raw = self._fetch(client_id, run_id, "responsive-html/index.html")
        if html_raw is None:
            raise skill71.SkillRefused("the built page", ["Skill 71 wrote no responsive-html/index.html"], 1, code="check_failed")
        # page.txt first: both builders write it, and only Version B's writes paste-ready.html, which then stays in the run folder
        _rel, paste_raw = self._fetch_first(client_id, run_id, "responsive-html/page.txt", "responsive-html/paste-ready.html",
                                            "paste-ready.html")
        if paste_raw is None:
            raise skill71.SkillRefused("the built page", ["Skill 71 wrote no paste-ready page (responsive-html/page.txt)"],
                                       1, code="check_failed")
        _drel, design_raw, design_doc = self._json_first(client_id, run_id, "design-record.json", "responsive-html/design-record.json")
        if not isinstance(design_doc, dict):
            raise skill71.SkillRefused("the design record", ["Skill 71 wrote no readable design-record.json"], 1, code="check_failed")
        next_rev = self._next_revision(client_id, record_id)
        html_file = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}.html", html_raw)
        paste_file = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-paste.html", paste_raw)
        try:
            design_record = records.check_shape("design_record", {
                "layout": design_doc.get("layout"), "direction": design_doc.get("direction"),
                "token_version": str(design_doc.get("token_version")), "sections": design_doc.get("sections"),
                "file": self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-design-record.json", design_raw),
                "sha256": skill71.sha256_hex(design_raw)})
        except records.ContractError as exc:
            raise skill71.SkillRefused("the design record", [f"the design record is not valid: {exc}"], 1, code="check_failed") from None
        for name in WORDS_FILES:  # this page's own words and layout, for its Version B and every later check of it (_words_of)
            words = self._fetch(client_id, run_id, name)
            if words is not None:
                self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-words/{name}", words)
        reports = skill71.read_look_reports(self.host, client_id, run_id, stage)
        if not reports:
            raise skill71.SkillRefused("the look", ["Skill 71 reported no look result for the page"], 1, code="check_failed")
        look_events = []
        for item in reports:
            kept = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-look-{item['round']}.json", item["raw"])
            try:
                receipt = skill71.look_receipt(item["doc"], item["round"], kept, item["raw"])
            except records.ContractError as exc:
                raise skill71.SkillRefused("the look result", [f"the look result is not a valid look receipt: {exc}"],
                                           1, code="check_failed") from None
            look_events.append((item["round"], receipt))
        final = look_events[-1][1]
        pictures = []
        for view, tag, rel in (("phone", "390", f"private/visual-check/{stage}/render/full-390/390.png"),
                               ("desktop", "1440", f"private/visual-check/{stage}/render/full-1440/1440.png"),
                               ("form", "form", f"private/visual-check/{stage}/render/form-390/390.png")):
            raw = skill71.read_bytes(self.host, client_id, run_id, rel)
            if raw is None:
                continue
            kept = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-{tag}.png", raw)
            pictures.append({"view": view, "file": kept})
        if not {"phone", "desktop"} <= {p["view"] for p in pictures}:
            raise skill71.SkillRefused("the stored previews", ["Skill 71 stored no phone and desktop preview pictures of the page"],
                                       1, code="check_failed")
        version_b = self._version_b_record(client_id, run_id, page_key, next_rev, inputs) if expect_version_b else None
        destination = self._destination(client_id, run_id, page_key)
        html_text = html_raw.decode("utf-8", errors="replace")
        creative_ids = self._creative_ids(brief) if brief is not None else list(the_base.get("creative_ids") or [])
        form_id = inputs["form_id"] if "form_id" in inputs else the_base.get("form_id")
        destination_id = destination["destination_id"] if destination else the_base.get("destination_id")
        page_kind = inputs.get("page_kind") or the_base.get("page_kind")
        temperature = inputs.get("visitor_temperature") or the_base.get("visitor_temperature")
        promise_id = inputs.get("promise_id") or the_base.get("promise_id")
        copy_revision = inputs.get("offer_revision") or the_base.get("copy_revision")
        try:
            body = records.check_shape("page_revision", {
                "page_key": page_key, "version": version, "page_kind": page_kind,
                "visitor_temperature": temperature, "promise_id": promise_id,
                "html_file": html_file, "paste_ready_file": paste_file, "pictures": pictures,
                "copy_revision": copy_revision, "creative_ids": creative_ids,
                "form_id": form_id, "scripts": self._scripts(html_text),
                "destination_id": destination_id,
                "design_system": 2, "design_record": design_record, "look_receipt": final,
                "version_b": version_b, "undo_point": None, "needs_look": final["status"] != "passed"})
        except records.ContractError as exc:
            raise skill71.SkillRefused("the page revision", [f"the page revision is not valid: {exc}"], 1, code="check_failed") from None
        run_brief = brief if brief is not None else self._ad_match_from_run(client_id, run_id, page_key)
        mismatches = promise.check(html_text, body, run_brief, self._latest_body(client_id, run_id, "offer"),
                                   destination, self._run_plan(client_id, run_id))
        record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                             location_id=command["location_id"], run_id=run_id, kind="page_revision",
                             record_id=record_id, revision=next_rev, body=body)
        with self.store.transaction(client_id):
            self.store.put("page_revision", record)
            write_note(self.store, command, record_id, body, next_rev, self._at(),
                       "Built version B" if expect_version_b else "Built the page")
            self._emit_step_events(command, client_id, run_id, page_key, version, next_rev, design_record["sections"])
            blocked_lines = self._emit_look_events(command, client_id, run_id, record_id, next_rev, look_events)
            if final["status"] == "blocked":
                self.emit_page_card(client_id, run_id, record_id, next_rev,
                                    title=f"The look is blocked for page {page_key}, version {version}",
                                    state="blocked", lines=blocked_lines or ["The look is blocked."],
                                    event_key="look-blocked",
                                    next_actions=[{"action": "page.check", "label": "Look at the page again"}])
            if final["status"] == "passed" and not mismatches:
                self.emit_page_card(client_id, run_id, record_id, next_rev,
                                    title=f"The page for {page_key}, version {version} is ready", state="draft",
                                    lines=[f"Version {version}, revision {next_rev} passed the look and is ready for you to look at."],
                                    event_key="finished",
                                    next_actions=[{"action": "approval.ask", "label": "Ask me to publish it"}])
        ref = {"kind": "page", "id": record_id, "revision": next_rev}
        details = {"page_key": page_key, "version": version, "revision": next_rev, "html_file": html_file,
                   "pictures": [{"view": p["view"], "file": p["file"]} for p in pictures],
                   "design_record": design_record, "look_receipt": final, "version_b": version_b}
        if final["status"] != "passed":
            return records.result_for(
                command, "failed", skill71.line_text(only_owner or self._why_not_offered(folder, reports[-1]["doc"], final)),
                self._at(), failure_code="check_failed",
                recovery_action="Do what the message names, then build the page again." if only_owner else
                                "Build the page again: its words are kept, and it is looked at anew." if final["status"] == "refused" else
                                "Fix the lines still failing, then build the page again.",
                details={"look_receipt": final, "failing_lines": final["failing_lines"]},
                object_refs=[ref], observed_version=next_rev, evidence=final["file"])
        if mismatches:
            return records.result_for(
                command, "failed", skill71.line_text("The page does not match its promise: " + "; ".join(mismatches)),
                self._at(), failure_code="check_failed",
                recovery_action="Fix the lines the check named, then build the page again.",
                details={"mismatches": mismatches}, object_refs=[ref], observed_version=next_rev, evidence=html_file)
        return records.result_for(
            command, "done", skill71.line_text(f"Built page {page_key}, version {version}, revision {next_rev}; the look passed."),
            self._at(), details=details, object_refs=[ref], observed_version=next_rev, evidence=final["file"])

    @staticmethod
    def _why_not_offered(folder, report, final):
        """What the look still marks down, in whole sentences and by the standard's own names; every note stands in the result's details."""
        if final["status"] == "refused":  # a reader's paper, never a mark: the page itself was not found wrong
            return Skill71Adapter._refused_owner_line(report)
        try:
            standard = json.loads(Path(skill71.script(folder, "references", "visual-standard.json")).read_text(encoding="utf-8"))["lines"]
        except (OSError, ValueError, KeyError):
            standard = []
        names = {one["id"]: one["name"].partition(":")[0] for one in standard}
        marked = list(dict.fromkeys(names.get(one.get("line"), str(one.get("line"))) for one in report.get("failing_lines") or [] if isinstance(one, dict)))
        marked += [one.partition(": ")[2] or one for one in final["automatic_fails"]]
        if not marked:
            return f"The page is not offered: the look is {final['status']} at round {final['round']} of 3."
        more = f" and {len(marked) - 4} more" if len(marked) > 4 else ""
        return f"The page is not offered, because the look still marks down: {'; '.join(marked[:4])}{more}. What it saw is kept with the page."

    def _pass_on_reports(self, command):
        """A failed build still passes on every stage and section Skill 71 reported before it stopped."""
        action = command.get("action")
        if action not in ("page.build", "page.build_version_b"):
            return
        inputs = command["inputs"]
        page_key = inputs.get("page_key")
        if not isinstance(page_key, str) or not page_key:
            return
        version = VERSION_A if action == "page.build" else VERSION_B
        client_id, run_id = command["client_id"], command["run_id"]
        record_id = f"{run_id}:{page_key}:{version}"
        design_doc = self._json_first(client_id, run_id, "design-record.json", "responsive-html/design-record.json")[2]
        sections = design_doc.get("sections") if isinstance(design_doc, dict) else None
        sections = [name for name in sections if isinstance(name, str) and name.strip()] if isinstance(sections, list) else []
        self._emit_step_events(command, client_id, run_id, page_key, version,
                               self._next_revision(client_id, record_id), sections)

    def _emit_step_events(self, command, client_id, run_id, page_key, version, revision, sections):
        """One step event per stage Skill 71 reported (its run events) and per section of its design record.
        What an earlier try at this same revision already reported is not reported again."""
        known = {event["event_id"] for event in self.store.events(client_id, run_id)}
        scope = {"client_id": client_id, "workspace_id": command["workspace_id"],
                 "location_id": command["location_id"], "run_id": run_id}
        for number, event in enumerate(skill71.read_run_events(self.host, client_id, run_id)):
            kind, stage = event.get("event_type"), event.get("stage")
            if kind not in ("stage_closed", "stage_blocked") or stage not in skill71.STAGE_STEPS:
                continue
            if kind == "stage_closed":
                state = "done"
                line = f"Skill 71 stage {stage} closed."
                if event.get("receipt_status") == "not_authorized":
                    line += " Not authorized."
            else:
                state = "failed"
                failures = event.get("failures") if isinstance(event.get("failures"), list) else []
                line = f"Skill 71 stage {stage} blocked" + (": " + "; ".join(str(x) for x in failures) if failures else ".")
            event_id = skill71.event_id(run_id, page_key, version, revision, "run-event", event.get("event_id") or number, stage, kind)
            if event_id in known:
                continue
            self.store.emit(records.new(
                "step_event", **scope, event_id=event_id,
                occurred_at=self._at(), event_type="step", step=skill71.STAGE_STEPS[stage], state=state, line=skill71.line_text(line)))
        for number, name in enumerate(sections):
            event_id = skill71.event_id(run_id, page_key, version, revision, "section", number, name)
            if event_id in known:
                continue
            self.store.emit(records.new(
                "step_event", **scope, event_id=event_id,
                occurred_at=self._at(), event_type="step", step="page.section", state="done",
                line=skill71.line_text(f"Section {name} is built.")))

    def _emit_look_events(self, command, client_id, run_id, record_id, revision, look_events):
        """One step event per look report, oldest round first; returns the lines still failing when blocked."""
        scope = {"client_id": client_id, "workspace_id": command["workspace_id"],
                 "location_id": command["location_id"], "run_id": run_id}
        blocked_lines = []
        for round_no, receipt in look_events:
            status, failing = receipt["status"], receipt["failing_lines"]
            if status == "passed":
                state = "done"
                line = f"Looking at the page: round {round_no} of 3 passed" + (
                    f" (average {receipt['average']:g})." if receipt["average"] is not None else ".")
            elif status == "blocked":
                state, blocked_lines = "failed", list(failing)
                line = f"Looking at the page: blocked at round {round_no} of 3." + (
                    f" Still failing: {'; '.join(failing)}." if failing else "")
            else:
                state = "now"
                line = f"Looking at the page: round {round_no} of 3 ({status.replace('_', ' ')})." + (
                    f" Still failing: {'; '.join(failing)}." if failing else "")
            self.store.emit(records.new(
                "step_event", **scope,
                event_id=skill71.event_id(run_id, record_id, revision, "look", round_no, status), occurred_at=self._at(),
                event_type="step", step="page.look", state=state, line=skill71.line_text(line), result_ref=receipt["file"]))
        return blocked_lines

    # ---- a page card event, refused for a record that does not exist --------------------------------

    def emit_page_card(self, client_id, run_id, record_id, revision, *, title=None, state="draft", lines=(),
                       next_actions=None, event_key="finished"):
        """Emit one page card event for a stored page revision. A record that does not exist is refused."""
        record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            raise Refusal(f"a card event for page revision {record_id} at revision {revision} is refused: the record does not exist")
        body = record["body"]
        text_lines = [skill71.line_text(line) for line in lines] or [
            skill71.line_text(f"Revision {revision} of page {body['page_key']} is ready.")]
        actions = [{"action": a["action"], "label": skill71.line_text(a["label"])} for a in (next_actions or [])]
        event = records.new(
            "card_event", client_id=client_id, workspace_id=record["workspace_id"], location_id=record["location_id"],
            run_id=run_id, event_id=skill71.event_id(run_id, record_id, revision, event_key), occurred_at=self._at(),
            event_type="card", card_kind="page", record={"kind": "page", "id": record_id, "revision": revision},
            title=skill71.line_text(title or f"Page {body['page_key']}, version {body['version']}"), state=state,
            html_file=body["html_file"], pictures=[{"view": p["view"], "file": p["file"]} for p in body["pictures"]],
            content={"lines": text_lines}, next_actions=actions)
        return self.store.emit(event)

    # ---- page.change_by_asking -----------------------------------------------------------------------

    def _change_by_asking(self, command):
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        page_key, version, revision = inputs["page_key"], inputs["version"], inputs["revision"]
        folder, problem_result = self._require_skill71(command)
        if problem_result:
            return problem_result
        record_id = f"{run_id}:{page_key}:{version}"
        record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            return self._refused(command, f"There is no stored page revision {record_id} at revision {revision}.",
                                 "missing_prerequisite", "Build the page first.")
        verdict = asking.classify(inputs["instruction"])
        if verdict["kind"] == "colour":
            confirmed = asking.brand_colours(self.store, client_id, run_id)
            outside = [colour for colour in verdict["colours"] if colour not in confirmed]
            if outside:
                known = ", ".join(sorted(confirmed)) if confirmed else "no confirmed brand colour is stored for this client"
                return self._refused(
                    command, f"The colour {outside[0]} is outside the client's confirmed brand ({known}).",
                    "invalid_input", "Ask for a colour in the client's confirmed brand, or ask for a rebuild the owner approves.")
        ref = {"kind": "page", "id": record_id, "revision": revision}
        if verdict["kind"] != "words":
            return records.result_for(command, "done", asking.NEEDS_REBUILD_SAY, self._at(),
                                      details={"answer": "needs_rebuild", "changes": [], "say": asking.NEEDS_REBUILD_SAY},
                                      object_refs=[ref], observed_version=revision)
        body = record["body"]
        html_raw = self._fetch(client_id, run_id, body["html_file"])
        if html_raw is None:
            return self._refused(command, NOT_BUILT[0], "missing_prerequisite", NOT_BUILT[1])
        html_text = html_raw.decode("utf-8", errors="replace")
        rel = asking.draft_file(page_key, version, revision)
        instructions = (f"The words on the page now: {asking.visible_text(html_text)}\n\n"
                        + asking.draft_instructions(page_key, version, revision, rel, inputs["instruction"]))
        try:
            worker = self.host.start_skill71_worker(client_id, run_id, "builder", instructions)
        except NotAvailable as exc:
            return records.result_for(command, "failed", skill71.line_text(f"A Skill 71 worker session could not start: {exc}"),
                                      self._at(), failure_code="unavailable",
                                      recovery_action="Check Skill 71 on this machine, then ask again.")
        if not isinstance(worker, dict) or worker.get("state") != "started":
            why = (worker.get("line") if isinstance(worker, dict) else None) or ""
            return records.result_for(command, "failed", skill71.line_text(f"Skill 71 could not start a worker session to draft the new words. {why}".strip()),
                                      self._at(), failure_code="unavailable",
                                      recovery_action="Check Skill 71 on this machine, then ask again.")
        draft_raw = self._fetch(client_id, run_id, rel)
        if draft_raw is None:
            return records.result_for(command, "unknown", "The Skill 71 worker was started and wrote no draft of the new words.",
                                      self._at(), recovery_action="Read the Skill 71 worker session before anything is asked again.")
        try:
            draft = json.loads(draft_raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            draft = None
        changes, problems = asking.validate_changes(draft, html_text)
        if problems:
            return records.result_for(command, "failed",
                                      skill71.line_text("The drafted words were refused: " + "; ".join(problems)),
                                      self._at(), failure_code="check_failed",
                                      recovery_action="Draft the words again under Skill 71's copy rules; the page was not changed.")
        say = "Here are the new words for F39's text-change command."
        return records.result_for(command, "done", say, self._at(),
                                  details={"answer": "text_changes", "changes": changes, "say": say},
                                  object_refs=[ref], observed_version=revision)

    # ---- page.add_question ---------------------------------------------------------------------------

    def _left_out(self, command, page_key, version, revision, html_file, why):
        why_line = skill71.line_text(f"{why}. The block was left out; the plan offers the quiz link (F63) instead.")
        return records.result_for(
            command, "done", skill71.line_text(f"The question block was left out: {why}. The plan offers the quiz link (F63) instead."),
            self._at(), details={"page_key": page_key, "version": version, "revision": revision, "added": False,
                                 "why_not": why_line, "html_file": html_file},
            object_refs=[{"kind": "page", "id": f"{command['run_id']}:{page_key}:{version}", "revision": revision}],
            observed_version=revision)

    def _add_question(self, command):
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        page_key, version, revision = inputs["page_key"], inputs["version"], inputs["revision"]
        folder, problem_result = self._require_skill71(command)
        if problem_result:
            return problem_result
        record_id = f"{run_id}:{page_key}:{version}"
        record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            return self._refused(command, f"There is no stored page revision {record_id} at revision {revision}.",
                                 "missing_prerequisite", "Build the page first.")
        destination = self._destination(client_id, run_id, page_key)
        if destination is None or destination.get("default_page_key") != page_key:
            return self._refused(
                command, "The question block is added to the default page only; this page is not the default page of the campaign's Destination.",
                "invalid_input", "Add the block to the default page, or save the Destination with this page as its default.")
        body = record["body"]
        html_raw = self._fetch(client_id, run_id, body["html_file"])
        if html_raw is None:
            return self._refused(command, NOT_BUILT[0], "missing_prerequisite", NOT_BUILT[1])
        html_text = html_raw.decode("utf-8", errors="replace")
        block = question_block.render(inputs["question"], inputs["choices"])
        problems = question_block.block_problems(block)
        if problems:
            return self._refused(command, "The question block was not drawn from the page's tokens: " + "; ".join(problems),
                                 "invalid_input", "Ask again with plain https choice links.")
        missing = question_block.missing_page_style(html_text, block)
        if missing:
            return self._left_out(command, page_key, version, revision, body["html_file"],
                                  "the page does not carry the tokens and section styles the block draws with (" + ", ".join(missing) + ")")
        candidate, why = question_block.insert_after_first_section(html_text, block)
        if candidate is None:
            return self._left_out(command, page_key, version, revision, body["html_file"], why)
        paste_raw = self._fetch(client_id, run_id, body["paste_ready_file"])
        new_paste = None
        if paste_raw is not None:
            new_paste, _ = question_block.insert_after_first_section(paste_raw.decode("utf-8", errors="replace"), block)
        candidate_bytes = candidate.encode("utf-8")
        run_dir = self._run_dir(client_id, run_id)
        self._brand_path(client_id, run_id, run_dir)  # refuses here, before the page in the run folder is replaced
        self.host.keep_file(client_id, run_id, "responsive-html/index.html", candidate_bytes)
        with self._words_of(client_id, run_id, run_dir, body):
            failures = self._check_children(folder, client_id, run_id, run_dir)
        if failures or new_paste is None:
            self.host.keep_file(client_id, run_id, "responsive-html/index.html", html_raw)  # put the page back as it was
            why = failures[0] if failures else "the stored paste-ready page was not found"
            return self._left_out(command, page_key, version, revision, body["html_file"], why)
        next_rev = self._next_revision(client_id, record_id)
        html_file = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}.html", candidate_bytes)
        paste_file = self.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{next_rev}-paste.html", new_paste.encode("utf-8"))
        new_body = copy.deepcopy(body)
        new_body.update(html_file=html_file, paste_ready_file=paste_file, undo_point=revision,
                        look_receipt=None, needs_look=True)
        new_record = records.new("stored_record", client_id=client_id, workspace_id=command["workspace_id"],
                                 location_id=command["location_id"], run_id=run_id, kind="page_revision",
                                 record_id=record_id, revision=next_rev, body=new_body)
        with self.store.transaction(client_id):
            self.store.put("page_revision", new_record)
            write_note(self.store, command, record_id, new_body, next_rev, self._at(), "Added a question under the first section")
        return records.result_for(
            command, "done", skill71.line_text(f"Added the question block under the first section as revision {next_rev} of page {page_key}; Skill 71's page check passed."),
            self._at(), details={"page_key": page_key, "version": version, "revision": next_rev, "added": True,
                                 "why_not": None, "html_file": html_file},
            object_refs=[{"kind": "page", "id": record_id, "revision": next_rev}], observed_version=next_rev)

    # ---- page.check ----------------------------------------------------------------------------------

    def _check_page(self, command):
        """Check one stored page revision. The revision's stored HTML is put at Skill 71's page path
        (responsive-html/index.html) so validate_page.py and validate_design.py read that revision, and
        nothing newer. A page the run's stored records say is not the landing page (a step page, a quiz)
        is not compared with what the landing page must carry: conversion_check.py is left out, and no plan,
        offer or ad match brief is handed to the promise check, which is told only whether the run holds
        confirmed proof. The Result says so in plain words (F22FU3-A1, F22FU4-A1, F22FU5-A1)."""
        inputs, client_id, run_id = command["inputs"], command["client_id"], command["run_id"]
        page_key, version, revision = inputs["page_key"], inputs["version"], inputs["revision"]
        with_look, look_only = inputs["with_look"], inputs["look_only"]
        folder, problem_result = self._require_skill71(command)
        if problem_result:
            return problem_result
        record_id = f"{run_id}:{page_key}:{version}"
        record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            return self._refused(command, f"There is no stored page revision {record_id} at revision {revision}.",
                                 "missing_prerequisite", "Build the page first.")
        body = record["body"]
        html_raw = self._fetch(client_id, run_id, body["html_file"])
        if html_raw is None:
            return records.result_for(command, "failed", NOT_BUILT[0], self._at(), failure_code="missing_prerequisite", recovery_action=NOT_BUILT[1])
        run_dir = self._run_dir(client_id, run_id)
        self.host.keep_file(client_id, run_id, "responsive-html/index.html", html_raw)
        not_landing = self._not_the_landing_page(client_id, run_id, body)
        measured = []
        with self._words_of(client_id, run_id, run_dir, body):
            failing = self._check_children(folder, client_id, run_id, run_dir, against_plan=not_landing is None, measured=measured)
            html_text = html_raw.decode("utf-8", errors="replace")
            brief = self._ad_match_from_run(client_id, run_id, page_key)
            offer = self._latest_body(client_id, run_id, "offer")
            broken = promise.check(html_text, body, None if not_landing else brief,
                                  None if not_landing else offer,
                                  self._destination(client_id, run_id, page_key),
                                  None if not_landing else self._run_plan(client_id, run_id),
                                  proof_confirmed=bool(not_landing and promise.confirmed_proof(offer)))
            failing += broken
            self._keep_checks(command, record_id, inputs, [*measured, self._measured("Promise check", broken)])
            receipt = None
            if with_look:
                if look_only:
                    reports = self._look_only(command, folder, run_dir, body["html_file"], html_raw, brief)
                else:
                    self._look(folder, client_id, run_id, run_dir, builder=f"ufa-skill71-{command['command_id']}")
                    reports = skill71.read_look_reports(self.host, client_id, run_id, "responsive-html")
                if reports:
                    item = reports[-1]
                    kept = self.host.keep_file(client_id, run_id, item["rel"], item["raw"])
                    try:
                        receipt = skill71.look_receipt(item["doc"], item["round"], kept, item["raw"])
                    except records.ContractError as exc:
                        failing.append(skill71.line_text(f"the look result is not a valid look receipt: {exc}"))
                    if receipt is not None and receipt["status"] != "passed":
                        failing += receipt["failing_lines"] or (
                            [self._refused_owner_line(item["doc"])] if receipt["status"] == "refused" else
                            [skill71.line_text(f"the look is {receipt['status']} at round {receipt['round']} of 3.")])
                else:
                    failing.append("the look reported no result for the page")
        failing = [skill71.line_text(line) for line in failing if str(line).strip()]
        passed = not failing and (not with_look or (receipt is not None and receipt["status"] == "passed"))
        details = {"page_key": page_key, "version": version, "revision": revision, "passed": passed,
                   "failing_lines": failing, "look_receipt": receipt}
        message = "The page passed the checks." if passed else skill71.line_text(f"The page did not pass: {len(failing)} line(s) failed.")
        if not_landing:
            message = skill71.line_text(
                f"{message} It was not compared with the landing page's plan, and the promise check left out the offer and the ad, "
                f"because it is not the landing page: it is {not_landing}.")
        return records.result_for(command, "done", message, self._at(), details=details,
                                  object_refs=[{"kind": "page", "id": record_id, "revision": revision}], observed_version=revision)
