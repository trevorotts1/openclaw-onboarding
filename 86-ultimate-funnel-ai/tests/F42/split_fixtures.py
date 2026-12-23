"""Fixtures for F42: the real split module against F01's stand-ins and a Skill 6 stand-in."""
from __future__ import annotations

import copy
import hashlib
import tempfile
from types import SimpleNamespace

from ufa.core.contracts import contract_tests as ct, records, stand_ins

CLIENT, RUN = "client-a", "run-a"
EXPERIMENT = "experiment-1"
DEFAULT_NUMBERS = [{"version": "A", "visits": 700, "sign_ups": 70},
                   {"version": "B", "visits": 700, "sign_ups": 112}]
NO_NUMBERS = [{"version": "A", "visits": None, "sign_ups": None},
              {"version": "B", "visits": None, "sign_ups": None}]
AT = "2026-12-22T14:30:00Z"
READ_BY_HAND = (
    "Open Convert & Flow, open Funnels, open the funnel of this page, open the split step and its Stats tab, "
    "read the visits and sign-ups shown for version A and version B, and send both lines to the agent with today's date."
)


def experiment(**changes):
    return ct.example("experiment", **changes)


def destination(**changes):
    return ct.example("destination", **changes)


def approval_for(action, object_ref, *, approval_id="approval-1", status="approved"):
    shape = ct.shape("approval", approval_id=approval_id, status=status)
    return {**shape, "request": {**shape["request"], "kind": "traffic_routing", "action": action,
                                 "object": copy.deepcopy(object_ref), "amount": None,
                                 "expires_at": "2027-01-01T00:00:00Z"}}
    # approval_refs hold this approval's id; object_ref includes the revision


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
            from ufa.core.contracts.interfaces import NotAuthorized
            raise NotAuthorized("the command names no approval")
        return records.check_shape("grant", {
            "grant_id": "grant:approval-1", "approval_id": "approval-1", "client_id": command["client_id"],
            "location_id": command["location_id"], "kind": kind, "actor": "owner-1", "action": command["action"],
            "object": copy.deepcopy(object_ref), "amount": amount, "expires_at": "2027-01-01T00:00:00Z",
            "recovery": "Version A stays stored and goes back in."})


class FakeSkill06:
    """F25's adapter stand-in: replays the frozen convert_flow actions without a browser."""

    module = "skill06"

    def __init__(self, world="works", *, variant_id="page-2", stats=None, finish_by_hand=None,
                 blocks=None, fail_on=None):
        self.world, self.variant_id = world, variant_id
        self.stats = dict(stats or {})
        self.finish_by_hand = finish_by_hand
        self.blocks = blocks
        self.fail_on = dict(fail_on or {})
        self.handled = []

    def _done(self, command, details):
        return records.result_for(command, "done", "Done.", AT, details=details)

    def handle(self, command):
        records.check("command", command)
        self.handled.append(copy.deepcopy(command))
        key = command["action"]
        if key == "convert_flow.split_step":
            op = command["inputs"]["operation"]
            request = command["inputs"]["operation_inputs"].get("request")
            key = f"{op}:{request}"
        elif key == "convert_flow.split_read":
            key = "funnels.split_stats"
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
            op = command["inputs"]["operation_inputs"]
            return self._done(command, {"objects": [{"kind": "page", "id": op["expected_variant_id"]}],
                                        "receipt": "runs/run-a/split/start.json", "by_hand": []})
        if key == "page.put_back":
            page_id = command["inputs"]["page_id"]
            blocks = self.blocks
            if callable(blocks):
                blocks = blocks(command)
            if isinstance(blocks, dict):
                return blocks
            if blocks is None:
                blocks = [{"name": "solo-b01", "place": 1, "bytes": 1200,
                           "sha256": hashlib.sha256(("B:" + str(command["inputs"]["revision"])).encode()).hexdigest(),
                           "receipt": "runs/run-a/solo/b01-receipt.json"}]
            return self._done(command, {"page_key": command["inputs"]["page_key"], "version": "B",
                                        "revision": command["inputs"]["revision"], "page_id": page_id,
                                        "blocks": copy.deepcopy(blocks)})
        if key == "funnels.split_finish:stop_and_keep":
            if self.finish_by_hand:
                return self._done(command, {"objects": [], "receipt": None, "by_hand": list(self.finish_by_hand)})
            op = command["inputs"]["operation_inputs"]
            return self._done(command, {"objects": [{"kind": "page", "id": op["kept_page_id"]}],
                                        "receipt": "runs/run-a/split/finish.json", "by_hand": []})
        if key == "funnels.split_stats":
            by_hand = self.stats.get("by_hand", [])
            numbers = self.stats.get("numbers", NO_NUMBERS if by_hand else DEFAULT_NUMBERS)
            return self._done(command, {"objects": [], "receipt": "runs/run-a/split/stats.json",
                                        "by_hand": list(by_hand), "numbers": copy.deepcopy(numbers)})
        raise AssertionError("unexpected child command " + key)


def _page_revision_body(version, html_file, page_key="solo"):
    body = ct.shape("page_revision", page_key=page_key, version=version, html_file=html_file,
                    paste_ready_file=html_file.replace(".html", "-paste.html"))
    return body


def build(*, state="planned", html_a="<section>Version A</section>", html_b="<section>Version B</section>",
          revisions=("A", "B"), split_run=None, domain="yes", destination_overrides=None,
          experiment_overrides=None, skill06=None, chooser=None, authorities=None, world="works"):
    """A fresh store, host and stand-ins for one test. Returns a SimpleNamespace."""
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
        store.put("page_revision", records.new(
            "stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id="location-a", run_id=RUN,
            kind="page_revision", record_id=f"{RUN}:{exp['route']['page_key']}:{version}", revision=1, body=body))
    if split_run is not None:
        store.put("split_run", records.new(
            "stored_record", client_id=CLIENT, workspace_id="workspace-a", location_id="location-a", run_id=RUN,
            kind="split_run", record_id=f"{RUN}:{EXPERIMENT}", revision=1, body=split_run))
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


def row_cases():
    """Every state the builder's own tests share."""
    return {"planned": build(state="planned"), "collecting": build(state="collecting")}
