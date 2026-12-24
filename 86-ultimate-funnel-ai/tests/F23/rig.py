"""Test rig for F23: a scripted Skill 49 / Skill 56 / Skill 71 child and host, and the frozen stand-ins.

Nothing here reaches a provider, starts a browser or reads a credential. The scripted child plays
the Skill 49 consumer wrappers, Skill 56's front door, pictures.py and visual_check.py the way
the real scripts answer; the reviewer worker writes the sight test and the Review Receipt v2 files
a real reviewer writes.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]          # 86-ultimate-funnel-ai
REPO_ROOT = SKILL_ROOT.parent
sys.path.insert(0, str(SKILL_ROOT))

from ufa.adapters.skill49 import Skill49Adapter  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
PNG_390 = b"\x89PNG\r\n\x1a\nphone-look"
PNG_1440 = b"\x89PNG\r\n\x1a\ndesktop-look"
NO_SIGHT = "no model here can see pictures"
WRAPPER_SCRIPTS = ("landing_bridge.py", "checkout_wrapper.py", "upsell_wrapper.py", "downsell_wrapper.py",
                   "translate_thank_you_result.py")
ROLE_OF_SCRIPT = {"landing_bridge.py": "landing", "checkout_wrapper.py": "checkout",
                  "translate_thank_you_result.py": "thank_you"}


def sha256_hex(raw):
    return hashlib.sha256(raw).hexdigest()


def page_html(role_key, marker="TEST-ONLY"):
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{marker} {role_key}</title></head><body><main><h1>{marker} {role_key} page</h1>"
            "<p>Start today.</p><a href=\"#form\">Save my seat</a></main></body></html>\n")


def _offer(offer_id, slot, name, amount, *, entitlements, requires=(), excludes=(), billing="one_time",
           interval=None, schedule=None, approval="approved", currency="USD"):
    price = {"price_choice_id": f"{offer_id}-USD", "currency": currency, "amount_minor": amount,
             "billing_type": billing, "native_price_id": None, "schedule": list(schedule or []),
             "terms_source": None, "approval_status": approval}
    if interval is not None:
        price["recurring_interval"] = interval
    return {"offer_id": offer_id, "slot": slot, "display_name": name, "deliverables": [f"TEST ONLY {offer_id}"],
            "exclusions": [], "entitlement_ids": list(entitlements), "requires": list(requires),
            "excludes": list(excludes), "native_product_id": None, "prices": [price],
            "source_kind": "test_fixture", "source_ref": "tests/F23", "test_only": True}


def launch_record(**over):
    doc = {
        "schema_version": "1.0", "tenant_id": "tenant-a", "location_id": LOCATION, "launch_id": "launch-a",
        "revision": 1, "journey_mode": "multiple_options", "status": "approved", "brand_ref": "TEST-ONLY-BRAND",
        "brand_hash": "TEST-ONLY-NOT-A-REAL-ASSET-HASH", "route_graph_ref": "route-graph.json",
        "route_graph_hash": "TEST-ONLY-GRAPH-HASH", "plan_approval_ref": "TEST-APPROVAL",
        "offers": [
            _offer("MAIN-A", "main", "TEST ONLY Main", 9700, entitlements=["base-a"]),
            _offer("BUMP", "bump", "TEST ONLY Bump", 2700, entitlements=["workbook"]),
            _offer("U1", "upsell_1", "TEST ONLY U1", 6700, entitlements=["extra-full"], excludes=["D1"]),
            _offer("D1", "downsell_1", "TEST ONLY D1", 3700, entitlements=["extra-lite"], excludes=["U1"]),
            _offer("U2", "upsell_2", "TEST ONLY U2", 4700, entitlements=["implementation"]),
        ],
        "extras": {"upsell_1": True, "downsell_1": True, "upsell_2": True},
        "bump_enabled": True, "image_provider": "stub", "test_only": True,
    }
    doc.update(over)
    return doc


def default_adapters(scripts_dir=None):
    """Skill 49's consumer-adapter config (dispatch_launch's shape) for all seven lanes."""
    scripts = Path(scripts_dir) if scripts_dir else (REPO_ROOT / "49-signature-funnel" / "scripts")

    def command(script, extra=()):
        return ["python3", str(scripts / script), "--request", "{request}", "--result", "{result}",
                "--work_dir", "{work_dir}", *extra]

    return {"adapters": {
        "landing": {"command": command("landing_bridge.py", ["--landing-pages", "{landing_pages}"])},
        "checkout": {"command": command("checkout_wrapper.py")},
        "upsell_1": {"command": command("upsell_wrapper.py", ["--slot", "upsell_1"])},
        "upsell_2": {"command": command("upsell_wrapper.py", ["--slot", "upsell_2"])},
        "downsell_1": {"command": command("downsell_wrapper.py")},
        "downsell_2": {"command": command("downsell_wrapper.py", ["--role-instance", "downsell_2"])},
        "thank_you": {"command": command("translate_thank_you_result.py")},
    }}


ROLE_KEY = {"main": "landing", "checkout": "checkout", "upsell": "upsell_1", "downsell": "downsell_1",
            "upsell_2": "upsell_2", "downsell_2": "downsell_2", "thank_you": "thank_you"}


def _passed_doc():
    return {"schema": "skill71-look-result/v1", "status": "passed", "averages": {"1": 8.8, "2": 8.6},
            "counted": [1], "failing_lines": [], "automatic_fails": [], "reasons": []}


def _failed_doc(three=False):
    return {"schema": "skill71-look-result/v1", "status": "failed",
            "averages": {"1": 7.5, "2": 7.6, "3": 7.7} if three else {"1": 7.9, "2": 8.1},
            "counted": [2] if three else [1],
            "failing_lines": [{"look": 1, "line": "polish", "score": 7, "reason": "section 2 is cramped and the button sits off the edge"}],
            "automatic_fails": [], "reasons": ["look 1: polish is 7, needs 8"]}


def _third_doc():
    return {"schema": "skill71-look-result/v1", "status": "third_look_needed", "averages": {"1": 9.6, "2": 8.0},
            "counted": [1, 2], "failing_lines": [], "automatic_fails": [],
            "reasons": ["the two averages are 9.6 and 8, more than 1.5 apart: take a third look and write visual-check-3; the middle one will count"]}


class ScriptedHost(stand_ins.OpenClawHostStandIn):
    """An OpenClaw host stand-in whose children play the Skill 49 wrappers, Skill 56's front door
    and Skill 71's look scripts.

    world: "works", "refuses" (a wrapper exits 1) or "no_answer" (a wrapper times out).
    look_plan: page_key (or "*") -> passed | failed | no_sight | refused | render_fails |
               third_look_then_passed | third_look_then_failed, or a dict: the fields to change in
               a result file that claims a pass.
    help_design_system: wrapper script names whose --help offers --design-system.
    """

    def __init__(self, folder, *, world="works", look_plan=None, help_design_system=(), html_overrides=None,
                 result_world=None, reviewer_unavailable=False, dr_refuses=False, **more):
        skills = more.pop("skills", None)
        if skills is None:
            skills = {49: str(REPO_ROOT / "49-signature-funnel"),
                      56: str(REPO_ROOT / "56-sales-page-assets"),
                      71: str(REPO_ROOT / "71-blackceo-signature-page")}
        more["skills"] = skills
        super().__init__(folder, **more)
        self.world = world
        self.look_plan = dict(look_plan or {})
        self.help_design_system = set(help_design_system)
        self.html_overrides = dict(html_overrides or {})
        self.result_world = dict(result_world or {})
        self.reviewer_unavailable = reviewer_unavailable
        self.dr_refuses = dr_refuses
        self.child = self._child
        self.look_calls = []       # (page_key, argv)
        self.verify_count = {}     # page_key -> times verify ran
        self.reviewer_calls = []   # (page_key, session)
        self.built = []            # role keys the wrappers built
        self.entry_calls = []      # Skill 56 front-door argv

    @staticmethod
    def _answer(exit_code, output="", error_output="", timed_out=False):
        return {"exit_code": exit_code, "output": output, "error_output": error_output, "timed_out": timed_out}

    @staticmethod
    def _arg(args, flag):
        return args[args.index(flag) + 1] if flag in args else None

    def _plan_for(self, page_key):
        return self.look_plan.get(page_key, self.look_plan.get("*", "passed"))

    # ---- the scripted child ------------------------------------------------------------------------

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        argv = [str(a) for a in argv]
        script = Path(argv[1]).name if len(argv) > 1 and argv[1].endswith((".py", ".sh")) else ""
        args = argv[2:] if script else argv[1:]
        if script == "sales-page-assets-entry.sh":
            self.entry_calls.append(argv)
            if self.dr_refuses or self.world == "refuses":
                return self._answer(1, "", "FAIL-CLOSED: the direct-response stack refused")
            if self.world == "no_answer":
                return self._answer(-1, "", "", True)
            return self._answer(0, "CERTIFIED")
        if "--help" in args:
            if self.world == "refuses":
                return self._answer(1, "", "usage: not read")
            text = f"usage: {script} [--request FILE] [--result FILE]"
            if script in self.help_design_system:
                text += " [--design-system {1,2}]"
            return self._answer(0, text + "\n")
        if script == "pictures.py":
            look_dir = Path(args[1])
            if self._plan_for(look_dir.name) == "render_fails":
                return self._answer(1, "ERROR: Chromium launch failed\n"
                                       "FAIL: render_page.py could not picture the page at 390 px")
            for name in ("full", "form") if b"sl-popup-overlay" in Path(args[2]).read_bytes() else ("full",):
                for width, raw in (("390", PNG_390), ("1440", PNG_1440)):
                    out = look_dir / "render" / f"{name}-{width}"
                    out.mkdir(parents=True, exist_ok=True)
                    (out / f"{width}.png").write_bytes(raw)
            return self._answer(0, "RENDER OK")
        if script == "visual_check.py":
            command, look_dir = args[0], Path(args[1])
            page_key = look_dir.name
            if command == "packet":
                self.look_calls.append((page_key, argv))
                folder_pkt = look_dir / "private" / "visual-check" / "look-only"
                folder_pkt.mkdir(parents=True, exist_ok=True)
                (folder_pkt / "packet.json").write_text(json.dumps({
                    "schema": "skill71-look-packet/v1", "stage": "look-only",
                    "builder_session": self._arg(args, "--builder-session"),
                    "steps": ["Open every picture in pictures, the parts of the full page included.",
                              "python3 scripts/visual_check.py sight-test <run_dir> --look-only --word <the word>.",
                              "Write visual-check-1 and visual-check-2 with write_review.py."],
                    "lines_to_score": ["first_impression", "polish"],
                    "pictures": [{"role": "full-390", "path": "render/full-390/390.png"}]}), encoding="utf-8")
                return self._answer(0, "PACKET: private/visual-check/look-only/packet.json")
            if command == "verify":
                count = self.verify_count.get(page_key, 0) + 1
                self.verify_count[page_key] = count
                plan = self._plan_for(page_key)
                if plan == "no_sight":
                    doc, code = {"status": "no_sight", "averages": {}, "counted": [], "failing_lines": [],
                                 "automatic_fails": [], "reasons": [NO_SIGHT]}, 1
                elif plan == "refused":
                    doc, code = {"status": "refused", "averages": {}, "counted": [], "failing_lines": [],
                                 "automatic_fails": [], "reasons": ["visual-check-1 is missing: the page is looked at twice"]}, 1
                elif plan == "failed":
                    doc, code = _failed_doc(), 1
                elif plan == "third_look_then_passed":
                    doc, code = (_third_doc(), 1) if count == 1 else (_passed_doc(), 0)
                elif plan == "third_look_then_failed":
                    doc, code = (_third_doc(), 1) if count == 1 else (_failed_doc(three=True), 1)
                elif isinstance(plan, dict):
                    doc, code = {**_passed_doc(), **plan}, 0
                else:
                    doc, code = _passed_doc(), 0
                folder_res = look_dir / "private" / "visual-check" / "look-only"
                folder_res.mkdir(parents=True, exist_ok=True)
                (folder_res / "result.json").write_text(json.dumps(doc), encoding="utf-8")
                return self._answer(code, "PASS" if code == 0 else "FAIL: the look did not pass")
            raise AssertionError(f"the scripted visual_check was asked for an unknown command: {argv!r}")
        if script in WRAPPER_SCRIPTS:
            role_key = ROLE_OF_SCRIPT.get(script)
            if script == "upsell_wrapper.py":
                role_key = self._arg(args, "--slot") or "upsell_1"
            if script == "downsell_wrapper.py":
                role_key = "downsell_2" if "--role-instance" in args else "downsell_1"
            if self.world == "no_answer":
                return self._answer(-1, "", "", True)
            if self.world == "refuses" or self.result_world.get(role_key) == "refuse":
                return self._answer(1, "", "FAIL-CLOSED: the wrapper refused the page")
            if self.result_world.get(role_key) == "no_result":
                return self._answer(0, "wrote nothing")
            result_path = Path(self._arg(args, "--result"))
            work_dir = result_path.parent
            self.built.append(role_key)
            artifacts = []
            if self.result_world.get(role_key) != "no_html":
                html = self.html_overrides.get(role_key, page_html(role_key))
                html_path = work_dir / f"{role_key}.html"
                html_path.write_text(html, encoding="utf-8")
                artifacts.append({"path": str(html_path), "sha256": sha256_hex(html.encode("utf-8"))})
            else:
                other = work_dir / f"{role_key}.json"
                other.write_text("{}", encoding="utf-8")
                artifacts.append({"path": str(other), "sha256": sha256_hex(b"{}")})
            result_path.write_text(json.dumps({"schema_version": "1.0", "status": "authored",
                                              "artifacts": artifacts, "blockers": []}), encoding="utf-8")
            return self._answer(0, f"wrote {result_path}")
        raise AssertionError(f"the scripted child was asked for an unknown script: {argv!r}")

    # ---- the host's reviewer seam ------------------------------------------------------------------

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        if self.reviewer_unavailable and role == "reviewer":
            raise NotAvailable("no reviewer session is available on this machine")
        self.workers.append({"client_id": client_id, "run_id": run_id, "role": role, "instructions": instructions})
        match = re.search(r"look_dir=(.+)$", instructions, re.M)
        look_dir = Path(match.group(1)) if match else None
        session = f"ufa-reviewer-{len(self.workers)}"
        if role == "reviewer" and look_dir is not None:
            page_key = look_dir.name
            self.reviewer_calls.append((page_key, session))
            sight = look_dir / "private" / "visual-check" / "look-only"
            sight.mkdir(parents=True, exist_ok=True)
            (sight / "sight-test.json").write_text(
                json.dumps({"passed": {session: "2026-12-22T14:30:00+00:00"}, "failed": None}), encoding="utf-8")
            reviews = look_dir / "private" / "reviews" / "look-only"
            reviews.mkdir(parents=True, exist_ok=True)
            third = "visual-check-3" in instructions or "third look" in instructions.lower()
            for number in ((3,) if third else (1, 2)):
                (reviews / f"visual-check-{number}.review.json").write_text(
                    json.dumps({"reviewer_session": session, "number": number}), encoding="utf-8")
        return records.check_shape("worker", {"session_id": session, "state": "started",
                                              "line": "The reviewer session has started."})


DR_MANIFEST_STEPS = [
    ("main", "a", "pages/main-a.fragment.html", "A main"),
    ("main", "b", "pages/main-b.fragment.html", "B main"),
    ("upsell-1", "a", "pages/upsell-1-a.fragment.html", "A upsell"),
    ("downsell-1", "", "pages/downsell-1.fragment.html", "D1"),
    ("thank-you", "", "pages/thank-you.fragment.html", "TY"),
]


def stage_direct_response(work_dir):
    """Skill 56's funnel manifest and page fragments, staged as the direct-response run's inputs."""
    work_dir = Path(work_dir)
    (work_dir / "pages").mkdir(parents=True, exist_ok=True)
    rows = []
    for number, (stage, variant, rel, marker) in enumerate(DR_MANIFEST_STEPS, 1):
        (work_dir / rel).write_text(page_html(f"{stage}-{marker}", marker=marker), encoding="utf-8")
        rows.append({"order": number, "stage": stage, "variant": variant, "fragment_path": rel,
                     "asset_key": f"client__funnel__{stage}__page__v01{variant}"})
    (work_dir / "funnel-manifest.json").write_text(
        json.dumps({"funnel_manifest": "sales-page-assets", "steps": rows}, indent=2), encoding="utf-8")
    return work_dir / "funnel-manifest.json"


class Rig:
    def __init__(self, case, *, world="works", steps=("main", "thank_you"), style="signature", set_key="class",
                 launch=None, adapters=None, look_plan=None, host_kw=None, seed_campaign=True, seed_work=True,
                 gate_answer=None, routes=None, skip_skills=(), skill_dirs=None, write_requests=True,
                 write_manifest=True, host_class=ScriptedHost):
        self.workspace = tempfile.mkdtemp(prefix="ufa-f23-")
        case.addCleanup(lambda: shutil.rmtree(self.workspace, ignore_errors=True))
        host_kw = dict(host_kw or {})
        host_kw.setdefault("look_plan", look_plan or {})
        skills = {49: str(REPO_ROOT / "49-signature-funnel"),
                  56: str(REPO_ROOT / "56-sales-page-assets"),
                  71: str(REPO_ROOT / "71-blackceo-signature-page")}
        for number in skip_skills:
            skills.pop(number, None)
        if skill_dirs is not None:
            skills = dict(skill_dirs)
        host_kw["skills"] = skills
        self.clock = stand_ins.Clock()
        self.host = host_class(self.workspace, world=world, **host_kw)
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock,
                                            stage_reporter=stand_ins.StageReporterStandIn())
        if gate_answer is None:
            gate_answer = (lambda client_id, run_id, step:
                           {"allowed": True, "missing": []} if client_id == CLIENT else None)
        self.gate = stand_ins.ModuleStandIn("full_funnel_gate", answers={"may_start": gate_answer})
        self.routes = routes if routes is not None else stand_ins.RoutesStandIn()
        self.adapter = Skill49Adapter(self.host, self.store, full_funnel_gate=self.gate, routes=self.routes,
                                      now=self.clock)
        if seed_campaign:
            self.store.put("campaign", copy.deepcopy(tables.examples()["contracts"]["campaign"]))
        self.set_key, self.steps, self.style = set_key, list(steps), style
        self.run_dir = Path(self.host.run_folder(CLIENT, RUN))
        self.work_dir = self.run_dir / "page-set" / set_key / "work"
        if seed_work:
            self.stage(steps=steps, style=style, launch=launch, adapters=adapters, write_requests=write_requests,
                       write_manifest=write_manifest)
        self.case = case

    def stage(self, *, steps=None, style="signature", launch=None, adapters=None, write_requests=True,
              write_manifest=True):
        steps = list(steps or self.steps)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.write_json("launch.json", launch if launch is not None else launch_record())
        self.write_json("route-graph.json", {"funnel_type": "signature_funnel", "funnel_size": 3})
        if style == "signature":
            self.write_json("adapters.json", adapters if adapters is not None else default_adapters())
            if write_requests:
                for step in steps:
                    role_key = ROLE_KEY[step]
                    path = self.work_dir / f"request-{role_key}.json"
                    if not path.exists():
                        path.write_text(json.dumps({"page_role": role_key, "request_id": f"req-{role_key}"}),
                                        encoding="utf-8")
        elif write_manifest:
            stage_direct_response(self.work_dir)

    def write_json(self, name, doc):
        self.work_dir.mkdir(parents=True, exist_ok=True)
        (self.work_dir / name).write_text(json.dumps(doc) + "\n", encoding="utf-8")

    def ask(self, **changes):
        inputs = changes.pop("inputs", {"set_key": self.set_key, "style": self.style,
                                        "offer_revision": 1, "steps": list(self.steps)})
        command = contract_tests.command("page_set.build", **changes)
        command["inputs"] = copy.deepcopy(inputs)
        return command

    def handle(self, **changes):
        return self.adapter.handle(self.ask(**changes))

    def page_sets(self):
        return [r for r in (self.store.find(CLIENT, "page_set", run_id=RUN) or [])
                if r.get("record_id") == f"{RUN}:{self.set_key}"]

    def page_revisions(self):
        return self.store.find(CLIENT, "page_revision", run_id=RUN) or []

    def paper_revision(self, page_key, revision=None):
        return self.store.get(CLIENT, "page_revision", f"{RUN}:{page_key}:A", revision=revision)

    def look_dir(self, page_key):
        return self.run_dir / "page-set" / self.set_key / "looks" / page_key
