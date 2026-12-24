"""Test rig for F22: a scripted Skill 71 child and host, and the frozen contracts' stand-ins.

Nothing here reaches a provider, starts a browser or reads a credential. The scripted child writes
the files Skill 71's design system 2 build writes (D11 to D16) into a throwaway run folder, as
described in `ufa/adapters/skill71/skill71.py`.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL_ROOT))

from ufa.adapters.skill71 import Skill71Adapter  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
PNG_390 = b"\x89PNG\r\n\x1a\nphone-preview"
PNG_1440 = b"\x89PNG\r\n\x1a\ndesktop-preview"

DESIGN_RECORD = {"layout": "cover-story", "direction": "bold-stage", "token_version": "1.0.0",
                 "sections": ["hero", "close"]}
FONT_MAP = b'{"fonts": {"display": "Test Serif", "body": "Test Sans", "accent": "Test Script"}}\n'
INTAKE = b'{"design_style": "A", "design_style_source": "client_choice", "brand_file": "private/brand.json"}\n'

FIXTURE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Evening class</title>
<style>
:root {
  --sl-color-accent: #112233;
  --sl-color-ground-light: #ffffff;
  --sl-color-ground-dark: #0b1a2a;
  --sl-color-on-accent: #ffffff;
  --sl-color-on-ground-light: #0b1a2a;
  --sl-color-on-ground-dark: #ffffff;
  --sl-font-body: "Example Sans";
  --sl-font-accent: "Example Serif";
  --sl-text-lead: 1.125rem;
  --sl-leading-lead: 1.5;
  --sl-space-1: 0.25rem;
  --sl-space-3: 0.75rem;
  --sl-space-4: 1rem;
  --sl-radius-md: 8px;
}
.sl-opening { font-family: var(--sl-font-body); }
.sl-opening-inner { display: grid; gap: var(--sl-space-3); }
.sl-opening-hero { padding-bottom: var(--sl-space-3); }
.sl-opening-words { display: grid; gap: var(--sl-space-3); }
.sl-opening-headline { font-size: var(--sl-text-lead); }
.sl-opening-button { display: inline-block; }
.sl-cta { background: var(--sl-color-accent); color: var(--sl-color-on-accent); }
</style>
</head>
<body>
<section class="sl-opening" data-block="hero-type-led" data-section="1" data-ground="ground_light">
  <div class="sl-opening-inner sl-opening-hero">
    <div class="sl-opening-words">
      <p class="sl-opening-eyebrow">Free evening class</p>
      <h1 class="sl-opening-headline">Outline your book in one evening.</h1>
      <p class="sl-opening-support">Start today</p>
      <a class="sl-cta sl-opening-button" href="#signup">Register</a>
      <p class="sl-opening-microcopy">Free to join.</p>
    </div>
  </div>
  <figure class="sl-opening-photo"><img src="https://media.example.com/ad-1.png" alt="Class picture" data-image-slot="photo" data-treatment="caption-over-photo"></figure>
</section>
<section class="sl-opening" data-block="close-footer" data-section="2" data-ground="ground_light">
  <div class="sl-opening-inner">
    <div class="sl-opening-words">
      <h2 class="sl-opening-headline">Save your seat</h2>
      <form id="signup" action="#"><input type="text" name="first_name"><input type="email" name="email"><button class="sl-cta sl-opening-button" type="submit">Save my seat</button></form>
    </div>
  </div>
</section>
</body>
</html>
"""

HELP_OUTPUT = ("usage: write_intake.py [-h] [--page-version PAGE_VERSION] [--page-kind {sales,opt_in}]\n"
               "  --design-system {1,2} --traffic-temperature cold|warm|hot --ad-match FILE\n")


def look_failing(items):
    out = []
    for item in items or ():
        name, reason = item if isinstance(item, tuple) else (item, "section 1 needs work")
        out.append({"line": name, "score": 7, "reason": reason})
    return out


def look_doc(status, *, average=None, failing_lines=(), automatic_fails=()):
    doc = {"schema": "skill71-look-result/v1", "stage": "responsive-html", "checked_at": "2026-12-22T14:30:00Z",
           "status": status, "failing_lines": look_failing(failing_lines),
           "automatic_fails": [{"look": 1, "fail": f} for f in automatic_fails]}
    if status == "passed":
        value = 8.8 if average is None else average
        doc["average"] = value
        doc["averages"] = {"1": value, "2": value}
        doc["counted"] = [1]
    elif average is not None:
        doc["average"] = average
    return doc


class ScriptedSkill71Host(stand_ins.OpenClawHostStandIn):
    """An OpenClaw host stand-in whose child process is a script that plays Skill 71's part.

    world: "works", "refuses" (every child exits 1) or "no_answer" (every child times out).
    look_plan: one look result per round (see look_doc); the default is one passing round.
    """

    def __init__(self, folder, *, world="works", look_plan=None, draft_changes=None, html=None,
                 paste=None, design_record=None, check_failures=None, help_output=None, run_events=None,
                 **more):
        if "skills" not in more:
            more["skills"] = {71: str(Path(folder) / "skill71")}
        super().__init__(folder, **more)
        self.world, self.look_plan = world, list(look_plan) if look_plan is not None else [look_doc("passed")]
        self.draft_changes = draft_changes if draft_changes is not None else [
            {"old_text": "Start today", "new_text": "Save my seat"}]
        self.html, self.paste, self.design_record = html, paste, design_record or dict(DESIGN_RECORD)
        self.check_failures = dict(check_failures or {})
        self.help_output = help_output if help_output is not None else HELP_OUTPUT
        self.run_events = list(run_events or [])
        self.child = self._child

    # the host's worker seam for change-by-asking's drafted words
    def start_skill71_worker(self, client_id, run_id, role, instructions):
        if self.world == "refuses":
            raise stand_ins.NotAvailable("the Skill 71 worker was refused")
        self.workers.append({"client_id": client_id, "run_id": run_id, "role": role, "instructions": instructions})
        if self.world == "works":
            match = re.search(r"draft_file=(\S+)", instructions)
            if not match:
                raise AssertionError("the instructions name no draft_file")
            run_dir = Path(self.run_folder(client_id, run_id))
            target = run_dir / match.group(1)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"changes": self.draft_changes}), encoding="utf-8")
        return records.check_shape("worker", {"session_id": f"skill71-{role}-{len(self.workers)}", "state": "started",
                                              "line": "The Skill 71 worker has started."})

    # ---- the scripted child ------------------------------------------------------------------------

    def _answer(self, exit_code, output="", error_output=""):
        return {"exit_code": exit_code, "output": output, "error_output": error_output, "timed_out": False}

    def _write_page(self, run_dir):
        html = self.html if self.html is not None else FIXTURE_HTML
        (run_dir / "responsive-html").mkdir(parents=True, exist_ok=True)
        (run_dir / "responsive-html" / "index.html").write_text(html, encoding="utf-8")
        (run_dir / "responsive-html" / "page.txt").write_text(self.paste if self.paste is not None else html, encoding="utf-8")
        (run_dir / "design-record.json").write_text(json.dumps(self.design_record), encoding="utf-8")
        self._write_run_events(run_dir)

    def _write_run_events(self, run_dir):
        if self.run_events:
            (run_dir / "private").mkdir(parents=True, exist_ok=True)
            (run_dir / "private" / "run-events.jsonl").write_text(
                "\n".join(json.dumps(e) for e in self.run_events) + "\n", encoding="utf-8")

    def _write_look(self, run_dir, look_only):
        stage = "look-only" if look_only else "responsive-html"
        folder = run_dir / "private" / "visual-check" / stage
        folder.mkdir(parents=True, exist_ok=True)
        plan = self.look_plan or [look_doc("passed")]
        if look_only:  # as visual_check.py does, the result names each picture that was looked at by its hash
            plan = [{**doc, "pictures": self.pictures} for doc in plan]
        for number, doc in enumerate(plan, 1):
            (folder / f"round-{number}.json").write_text(json.dumps(doc), encoding="utf-8")
        (folder / "result.json").write_text(json.dumps(plan[-1]), encoding="utf-8")
        for name, raw in (("full-390", PNG_390), ("full-1440", PNG_1440)):
            (folder / "render" / name).mkdir(parents=True, exist_ok=True)
            (folder / "render" / name / ("390.png" if name == "full-390" else "1440.png")).write_bytes(raw)
        last = plan[-1].get("status")
        return self._answer(0 if last == "passed" else 1, "PASS" if last == "passed" else "FAIL: the look did not pass")

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        name = Path(argv[1]).name if len(argv) > 1 else ""
        args = list(argv[2:])
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return self._answer(1, "REFUSED: Skill 71 refused the step")
        run_dir = Path(folder) if folder else Path(self.folder) / "runs" / CLIENT / RUN
        if name == "write_intake.py" and "--help" in args:
            return self._answer(0, self.help_output)
        if name == "write_intake.py":
            def flag(key):
                return args[args.index(key) + 1] if key in args else None
            intake = {"page_version": flag("--page-version"), "copy_version": flag("--copy-version"),
                      "page_kind": flag("--page-kind"), "design_system": int(flag("--design-system") or 0),
                      "traffic_temperature": flag("--traffic-temperature"),
                      "brand_file": flag("--brand-file") or ("brand/client-brand.json" if flag("--answers-file")
                                                             else "assets/brand/blackceo-brand.json"),
                      "image_cap": int(flag("--image-cap") or 0)}
            if flag("--design-style"):
                intake.update(design_style=flag("--design-style"), design_style_source=flag("--design-style-source"))
            if flag("--answers-file"):
                intake["answers_file"] = flag("--answers-file")
            if flag("--ad-match"):
                intake["ad_match"] = json.loads(Path(flag("--ad-match")).read_text(encoding="utf-8"))
            if flag("--handoff-form-id"):
                intake["funnel_handoff"] = {"form": {"name": flag("--handoff-form-name"), "form_id": flag("--handoff-form-id")},
                                            "behavior": "form_pop"}
            elif flag("--handoff-missing-reason"):
                intake["funnel_handoff"] = {"status": "missing_input", "reason": flag("--handoff-missing-reason")}
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
            self._write_run_events(run_dir)
            return self._answer(0, "wrote intake.json")
        if name == "assemble_page.py":
            if "assemble_page.py" in self.check_failures:
                code, output = self.check_failures["assemble_page.py"]
                return self._answer(code, output)
            self._write_page(run_dir)
            return self._answer(0, "assembled responsive-html/index.html")
        if name == "build_version_b.py":
            if "build_version_b.py" in self.check_failures:
                code, output = self.check_failures["build_version_b.py"]
                return self._answer(code, output)
            def flag(key):
                return args[args.index(key) + 1] if key in args else None
            self._write_page(run_dir)
            (run_dir / "version-b.json").write_text(json.dumps({
                "idea": flag("--idea"), "reason": flag("--reason"), "number_to_move": flag("--number-to-move"),
                "unchanged": ["the look", "the form", "every picture"]}), encoding="utf-8")
            return self._answer(0, "built version B")
        if name in ("validate_page.py", "validate_design.py", "conversion_check.py"):
            if name in self.check_failures:
                code, output = self.check_failures[name]
                return self._answer(code, output)
            return self._answer(0, "PASS")
        if name == "pictures.py":
            for role, raw in (("full-390", PNG_390), ("full-1440", PNG_1440)):
                target = Path(args[1]) / "render" / role / f"{role[5:]}.png"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            return self._answer(0, "RENDER OK")
        if name == "visual_repair.py":
            given = [a.partition("=") for flag, a in zip(args, args[1:]) if flag == "--picture"]
            self.pictures = [{"role": role, "sha256": hashlib.sha256((run_dir / path).read_bytes()).hexdigest()}
                             for role, _, path in given]
            return self._write_look(run_dir, "--look-only" in args)
        raise AssertionError(f"the scripted Skill 71 was asked for an unknown script: {argv!r}")


class RecordingReporter(stand_ins.StageReporterStandIn):
    """Records every raw step event the store's emitter hands to K03, before K03 adds its fields."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def add_stage(self, event, campaign, earlier_events):
        self.seen.append(dict(event))
        return super().add_stage(event, campaign, earlier_events)


def destination_record(default_page_key="solo"):
    dest = copy.deepcopy(tables.examples()["contracts"]["destination"])
    dest["default_page_key"] = default_page_key
    dest["pages"] = [
        {"page_key": "main", "address": "https://www.example.com/class", "rules": {}, "state": "published",
         "versions": [{"version": "A", "revision": 1, "page_id": "page-0"}]},
        {"page_key": "solo", "address": "https://www.example.com/solo", "rules": {}, "state": "published",
         "versions": [{"version": "A", "revision": 1, "page_id": "page-1"}, {"version": "B", "revision": 1, "page_id": "page-2"}]},
        {"page_key": "creators", "address": None, "rules": {"audience_tag": "creators"}, "state": "draft",
         "versions": [{"version": "A", "revision": 1, "page_id": None}]},
    ]
    return dest


def offer_record(colours=(("#112233", "confirmed"),), extra_facts=(), primary_action="Register", terms=None):
    facts = [{"name": "brand_colour", "value": value, "source": "https://www.example.com/class", "state": state}
             for value, state in colours]
    facts += list(extra_facts)
    body = {"name": "Evening class", "facts": facts, "primary_action": primary_action, "quality_outcome": "Attended",
            "terms": terms, "restricted_category": None, "confirmed": True}
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN,
                       kind="offer", record_id="offer-1", revision=1, body=body)


def page_body(html_file, paste_file, pictures, design_record, look_receipt, **over):
    body = {"page_key": "solo", "version": "A", "page_kind": "opt_in", "visitor_temperature": "cold",
            "promise_id": "promise-1", "html_file": html_file, "paste_ready_file": paste_file, "pictures": pictures,
            "copy_revision": 1, "creative_ids": ["creative-1"], "form_id": None, "scripts": [],
            "destination_id": "destination-1", "design_system": 2, "design_record": design_record,
            "look_receipt": look_receipt, "version_b": None, "undo_point": None, "needs_look": False}
    body.update(over)
    return body


def seed_page(case, host, store, *, html=None, paste=None, page_key="solo", version="A", revision=1, **over):
    """A stored page revision with its files already kept under the workspace folder."""
    html = html if html is not None else FIXTURE_HTML
    html_file = host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}.html", html.encode("utf-8"))
    paste_file = host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-paste.html",
                                (paste if paste is not None else html).encode("utf-8"))
    pictures = [
        {"view": "phone", "file": host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-390.png", PNG_390)},
        {"view": "desktop", "file": host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-1440.png", PNG_1440)},
    ]
    design_raw = records.canonical(DESIGN_RECORD).encode("utf-8")
    design = records.check_shape("design_record", {
        "layout": "cover-story", "direction": "bold-stage", "token_version": "1.0.0",
        "sections": list(DESIGN_RECORD["sections"]),
        "file": host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-design-record.json", design_raw),
        "sha256": hashlib.sha256(design_raw).hexdigest()})
    look_raw = records.canonical(look_doc("passed")).encode("utf-8")
    look = records.check_shape("look_receipt", {
        "status": "passed", "round": 1, "average": 8.8, "failing_lines": [], "automatic_fails": [],
        "file": host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-look.json", look_raw),
        "sha256": hashlib.sha256(look_raw).hexdigest()})
    body = page_body(html_file, paste_file, pictures, design, look, page_key=page_key, version=version, **over)
    record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN,
                         kind="page_revision", record_id=f"{RUN}:{page_key}:{version}", revision=revision, body=body)
    store.put("page_revision", record)
    return record


class Rig:
    def __init__(self, case, *, world="works", seed=True, skills=True, store_seed=True, reporter=None,
                 host_class=None, html=None, look_plan=None, font_map=True, intake=True, **host_kw):
        self.workspace = tempfile.mkdtemp(prefix="ufa-f22-")
        case.addCleanup(lambda: shutil.rmtree(self.workspace, ignore_errors=True))
        skill_dir = Path(self.workspace) / "skill71"
        skill_dir.mkdir(parents=True, exist_ok=True)
        self.skill_dir = skill_dir
        if skills is False:
            host_kw["skills"] = {}
        if look_plan is not None:
            host_kw["look_plan"] = look_plan
        if html is not None:
            host_kw["html"] = html
        self.clock = stand_ins.Clock()
        self.host = (host_class or ScriptedSkill71Host)(self.workspace, world=world, **host_kw)
        if font_map:  # what Skill 71's font-action-plan stage leaves in the run before a page is assembled
            self.host.keep_file(CLIENT, RUN, "font-action-plan/font-map.json", FONT_MAP)
        if intake:  # what the client chose at Skill 71's intake
            self.host.keep_file(CLIENT, RUN, "intake.json", INTAKE)
        self.reporter = reporter if reporter is not None else stand_ins.StageReporterStandIn()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock, stage_reporter=self.reporter)
        self.adapter = Skill71Adapter(self.host, self.store, now=self.clock)
        if store_seed:
            self.store.put("campaign", copy.deepcopy(tables.examples()["contracts"]["campaign"]))
            self.store.put("destination", destination_record())
            self.store.put("offer", offer_record())
        if seed:
            seed_page(case, self.host, self.store, html=html)

    # -- inspection helpers --
    def argvs(self):
        return [call["argv"] for call in self.host.children]

    def called(self, script_name, include_help=False):
        runs = [argv for argv in self.argvs() if len(argv) > 1 and Path(argv[1]).name == script_name]
        return runs if include_help else [argv for argv in runs if "--help" not in argv]

    def step_events(self):
        return [e for e in self.store.events(CLIENT, RUN) if e["event_type"] == "step"]

    def card_events(self):
        return [e for e in self.store.events(CLIENT, RUN) if e["event_type"] == "card"]

    def revisions(self, record_id=None):
        found = self.store.find(CLIENT, "page_revision", run_id=RUN)
        return [r for r in found if record_id in (None, r["record_id"])]


def fresh_command(action, **changes):
    return contract_tests.command(action, **changes)


def page_revision_commands(inputs=None):
    ask = contract_tests.command("page.build")
    if inputs:
        ask["inputs"] = {**ask["inputs"], **inputs}
    return ask
