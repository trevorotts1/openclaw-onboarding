"""Fixtures for F42: the real split module against F01's stand-ins and a Skill 6 stand-in.

The Skill 6 stand-in answers the frozen `convert_flow.split_step`, `convert_flow.split_read` and
`page.install` actions and checks that every call carries exactly the inputs their contract and
Skill 6's own validators accept (no extra key, no missing one).
"""
from __future__ import annotations

import copy
import hashlib
import tempfile
from types import SimpleNamespace

from ufa.adapters.skill06.bridge import Skill6CallError
from ufa.core.contracts import contract_tests as ct, records, stand_ins
from ufa.core.contracts.interfaces import NotAuthorized

CLIENT, RUN = "client-a", "run-a"
EXPERIMENT = "experiment-1"
DEFAULT_NUMBERS = [{"version": "A", "visits": 700, "sign_ups": 70},
                   {"version": "B", "visits": 700, "sign_ups": 112}]
NO_NUMBERS = [{"version": "A", "visits": None, "sign_ups": None},
              {"version": "B", "visits": None, "sign_ups": None}]
AT = "2026-12-22T14:30:00Z"
PLACE = {"funnel_id": "funnel-1", "funnel_name": "Evening class"}
STEP = {"step_id": "step-1", "page_name": "Solo owners"}
SEO = {"title": "Evening class", "description": "Outline your book in one evening.",
       "keywords": ["book class", "evening class", "outline"], "author": "Example Company", "canonical": "https://www.example.com/solo"}

# Skill 6's own required inputs: split_variant.validate, split_finish/stats validate_split, page.install, intake.
# F25's adapter adds location_id, location_name and plain_names itself; a caller sends the rest,
# start_url included (the step's own overview address, which F25 does not know).
_FILLED = {"location_id", "location_name"}
VARIANT = {"start_url", "funnel_id", "step_id", "funnel_name", "page_name", "step_url", "control_page_id",
           "expected_variant_id", "allow_creation", "expected_control_traffic", "control_traffic", "expected_active",
           "active", "traffic_change_authorized"}
FINISH_STATS = {"start_url", "funnel_id", "step_id", "funnel_name", "page_name", "step_url", "control_page_id",
                "variant_page_id", "capture_file"}
FINISH = FINISH_STATS | {"keep", "loser_stored_sha256"}
INSTALL = {"page_key", "version", "revision", "funnel_id", "funnel_name", "page_id", "page_name", "path", "seo",
           "chooser_file"}
READ = FINISH_STATS


def experiment(**changes):
    return ct.example("experiment", **changes)


def destination(**changes):
    dest = ct.example("destination")
    # A fresh split starts with version A only; version B's page id is made by Skill 6.
    for page in dest["pages"]:
        for version in page["versions"]:
            if version["version"] == "B":
                version["page_id"] = None
    dest.update(changes)
    return dest


def approval_for(action, object_ref, *, approval_id="approval-1", status="approved"):
    shape = ct.shape("approval", approval_id=approval_id, status=status)
    return {**shape, "request": {**shape["request"], "kind": "traffic_routing", "action": action,
                                 "object": copy.deepcopy(object_ref), "amount": None,
                                 "expires_at": "2027-01-01T00:00:00Z"}}


def object_ref(exp):
    return {"kind": "experiment", "id": exp["experiment_id"], "revision": exp["revision"]}


class GrantAll:
    """The work-world authority: approval-1 is a current yes for this experiment."""

    def __init__(self, exp, *, action=None, approvals=None):
        self.exp, self.action, self.approvals = exp, action, approvals
        self.checked = []

    def check(self, command, kind, object_ref, *, amount=None):
        self.checked.append((command["action"], kind, copy.deepcopy(object_ref)))
        if not command["approval_refs"] or "approval-1" not in command["approval_refs"]:
            raise NotAuthorized("the command names no approval")
        return records.check_shape("grant", {
            "grant_id": "grant:approval-1", "approval_id": "approval-1", "client_id": command["client_id"],
            "location_id": command["location_id"], "kind": kind, "actor": "owner-1", "action": command["action"],
            "object": copy.deepcopy(object_ref), "amount": amount, "expires_at": "2027-01-01T00:00:00Z",
            "recovery": "Version A stays stored and goes back in."})


def _exact(inputs, allowed, required):
    given = set(inputs)
    if not required <= given <= allowed:
        raise AssertionError(f"inputs differ from Skill 6's: extra {sorted(given - allowed)}, "
                             f"missing {sorted(required - given)}")


class FakeSkill06:
    """F25's adapter stand-in: replays the frozen convert_flow split actions and page.install without a browser."""

    module = "skill06"

    def __init__(self, world="works", *, variant_id="page-2", stats=None, finish_by_hand=None,
                 blocks=None, fail_on=None, funnel=None):
        self.world, self.variant_id = world, variant_id
        self.stats = dict(stats or {})
        self.finish_by_hand = finish_by_hand
        self.blocks = blocks
        self.fail_on = dict(fail_on or {})
        self.handled = []
        # F25's Skill6Bridge.funnel: the funnel of the page installed here has a domain unless a test says otherwise
        self.funnel = {"domain": True, "pages": []} if funnel is None else funnel
        self.funnels_asked = []
        self.bridge = SimpleNamespace(funnel=self._funnel)

    def _funnel(self, client_id, run_id, location_id, *, funnel_id, funnel_name=None):
        self.funnels_asked.append(funnel_id)
        if isinstance(self.funnel, Exception):
            raise self.funnel
        return copy.deepcopy(self.funnel)

    def _done(self, command, details):
        return records.result_for(command, "done", "Done.", AT, details=details)

    def handle(self, command):
        records.check("command", command)
        self.handled.append(copy.deepcopy(command))
        key = command["action"]
        op = command["inputs"].get("operation")
        op_inputs = command["inputs"].get("operation_inputs") or {}
        if key == "convert_flow.split_step":
            if op == "funnels.split_variant":
                _exact(command["inputs"], {"operation", "operation_inputs"}, {"operation", "operation_inputs"})
                _exact(op_inputs, VARIANT, VARIANT)
                key = op + (":start_even_split" if op_inputs["expected_variant_id"] is not None else ":create_variant")
            else:
                _exact(op_inputs, FINISH, FINISH)
                key = op + ":stop_and_keep"
        elif key == "convert_flow.split_read":
            _exact(op_inputs, READ, READ)
            key = "funnels.split_stats"
        elif key == "page.install":
            _exact(command["inputs"], INSTALL, INSTALL)
            if command["inputs"]["chooser_file"] is not None and command["inputs"]["version"] != "A":
                raise AssertionError("a chooser belongs to version A of the main page only")
        override = self.fail_on.get(key)
        if override is not None:
            answer = override(command) if callable(override) else override
            if answer is not None:
                return answer
        if self.world == "refuses":
            return records.result_for(command, "failed", "The provider refused it.", AT,
                                      failure_code="provider_refused", recovery_action="Read what the provider says.")
        if self.world == "no_answer":
            return records.result_for(command, "unknown", "It was sent and no answer came back.", AT)
        if key == "funnels.split_variant:create_variant":
            return self._done(command, {"objects": [{"kind": "page", "id": self.variant_id}],
                                        "receipt": "runs/run-a/split/create.json", "by_hand": []})
        if key == "funnels.split_variant:start_even_split":
            return self._done(command, {"objects": [{"kind": "page", "id": op_inputs["expected_variant_id"]}],
                                        "receipt": "runs/run-a/split/start.json", "by_hand": []})
        if key == "page.install":
            page_id = command["inputs"]["page_id"]
            blocks = self.blocks
            if callable(blocks):
                blocks = blocks(command)
            if isinstance(blocks, dict):
                return blocks
            if blocks is None:
                blocks = [{"name": "solo-b01", "place": 1, "bytes": 1200,
                           "sha256": hashlib.sha256(b"B:" + str(command["inputs"]["revision"]).encode()).hexdigest(),
                           "receipt": "runs/run-a/solo/b01-receipt.json"}]
            return self._done(command, {"page_key": command["inputs"]["page_key"], "version": command["inputs"]["version"],
                                        "revision": command["inputs"]["revision"],
                                        "funnel_id": command["inputs"]["funnel_id"], "page_id": page_id,
                                        "preview_address": "https://www.example.com/preview/" + page_id,
                                        "blocks": copy.deepcopy(blocks),
                                        "pictures": [{"view": "phone", "file": "runs/run-a/solo/phone.png"},
                                                     {"view": "desktop", "file": "runs/run-a/solo/desktop.png"}],
                                        "published": False})
        if key == "funnels.split_finish:stop_and_keep":
            if self.finish_by_hand:
                return self._done(command, {"objects": [], "receipt": None, "by_hand": list(self.finish_by_hand)})
            return self._done(command, {"objects": [{"kind": "page", "id": op_inputs["control_page_id" if op_inputs["keep"] == "A" else "variant_page_id"]}],
                                        "receipt": "runs/run-a/split/finish.json", "by_hand": []})
        if key == "funnels.split_stats":
            by_hand = self.stats.get("by_hand", [])
            numbers = self.stats.get("numbers", NO_NUMBERS if by_hand else DEFAULT_NUMBERS)
            return self._done(command, {"objects": [], "receipt": "runs/run-a/split/stats.json",
                                        "by_hand": list(by_hand), "numbers": copy.deepcopy(numbers)})
        raise AssertionError("unexpected child command " + str(key))


def _page_revision_body(version, html_file, page_key="solo"):
    return ct.shape("page_revision", page_key=page_key, version=version, html_file=html_file,
                    paste_ready_file=html_file.replace(".html", "-paste.html"))


def stored(kind, record_id, body, revision=1):
    return records.new("stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id="location-a",
                       run_id=RUN, kind=kind, record_id=record_id, revision=revision, body=body)


def build(*, state="planned", html_a="<section>Version A</section>", html_b="<section>Version B</section>",
          revisions=("A", "B"), split_run=None, domain="yes", destination_overrides=None,
          experiment_overrides=None, skill06=None, chooser=None, authorities=None, world="works",
          capture=None, place=True, step_url="https://www.example.com/solo"):
    """A fresh store, host and stand-ins for one test. Returns a SimpleNamespace.

    capture is the workspace path of an approved capture to lay in the run folder, or None.
    place=False leaves the page's funnel step records out, to test what happens without them.
    """
    now = stand_ins.Clock()
    store = stand_ins.StoreStandIn(now=now)
    folder = tempfile.mkdtemp(prefix="f42-")
    host = stand_ins.OpenClawHostStandIn(folder)
    exp = experiment(state=state, **(experiment_overrides or {}))
    store.put("experiment", exp)
    dest = destination(**(destination_overrides or {}))
    store.put("destination", dest)
    kept = {}
    for version, html in (("A", html_a), ("B", html_b)):
        if version not in revisions:
            continue
        path = host.keep_file(CLIENT, RUN, f"solo/{version.lower()}.html", html.encode("utf-8"))
        kept[version] = path
        body = _page_revision_body(version, path, exp["route"]["page_key"])
        store.put("page_revision", stored("page_revision", f"{RUN}:{exp['route']['page_key']}:{version}", body))
    if split_run is not None:
        store.put("split_run", stored("split_run", f"{RUN}:{EXPERIMENT}", split_run))
    if place:
        key = exp["route"]["page_key"]
        store.put("funnel_step", stored("funnel_step", f"{RUN}:{key}", {**STEP, "step_url": step_url}))
        store.put("skill06_current", stored("skill06_current", f"{RUN}:{key}:A",
                                            {**PLACE, "page_id": "page-1", "seo": dict(SEO)}))
    if capture is not None:
        host.keep_file(CLIENT, RUN, capture, b"{}")
    if authorities is None:
        authorities = GrantAll(exp)
    access_answers = None
    if domain != "yes":
        report = ct.shape("access_report", domain={"connected": domain, "how_read": "Read from the funnel record.",
                                                   "next_step": "Connect a domain in Convert & Flow: Settings > Domains."})
        access_answers = {"report": report}
    access = stand_ins.ModuleStandIn("access", now=now, answers=access_answers)
    skill = skill06 if skill06 is not None else FakeSkill06(world)
    chose = chooser if chooser is not None else stand_ins.ChooserStandIn()
    return SimpleNamespace(store=store, host=host, now=now, experiment=exp, destination=dest,
                           authority=authorities, access=access, skill06=skill, chooser=chose,
                           split_run=split_run, kept=kept, folder=folder)


def command(action, **changes):
    ask = ct.tables.actions()[action]["example"]
    needs = ct.tables.actions()[action]["approval"]
    base = ct.example("command", action=action, target=copy.deepcopy(ask["target"]),
                      inputs=copy.deepcopy(ask["inputs"]), expected_revision=0,
                      approval_refs=["approval-1"] if needs else [])
    base.update(changes)
    return base


def split(parts):
    from ufa.experiments.native_split.split import Split
    return Split(parts.store, parts.host, parts.now, authority=parts.authority, access=parts.access,
                 skill06=parts.skill06, chooser=parts.chooser)


def run_split(parts, action, **changes):
    return split(parts).handle(command(action, **changes))


EVIDENCE = "runs/run-a/split/start.json"
CAPTURE = f"runs/{CLIENT}/{RUN}/split/{EXPERIMENT}/split-finish-capture.json"
