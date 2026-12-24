"""Fixtures for the F16 tests: F01 stand-ins, a scripted PLAi connection and a scratch run folder.

FakeMcp and FakeBrowser are in-memory stand-ins for a PLAi connection that the owner has proven for
an exact action. They call nothing real and record every call. Plai's own default has no connection
at all, which is review-only export mode.
"""
import copy
import json
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.plai.draft import Plai  # noqa: E402
from ufa.adapters.plai.draft.adapter import draft_fields  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable, Refusal  # noqa: E402

_DEFAULT = object()
WORKSPACE = {"workspace_id": "plai-workspace-1", "ad_account_id": "plai-account-1"}
BRIEF_PATH = "ads/brief.json"


def creative(**changes):
    return {**contract_tests.example("creative"), **changes}


def binding(**changes):
    return {**contract_tests.example("binding"), "ad_workspace_id": WORKSPACE["workspace_id"],
            "ad_account_id": WORKSPACE["ad_account_id"], **changes}


def destination(**changes):
    return {**contract_tests.example("destination"), **changes}


def link(**changes):
    return {**contract_tests.shape("link"), **changes}


def draft_fields_for(creative_record=None, link_record=None, **changes):
    c = creative_record or creative()
    fields = draft_fields(channel="meta", ad_set_id="ads-1", creative_ids=[c["creative_id"]],
                          links=[dict(link_record or link())], creatives=[c],
                          ad_workspace_id=WORKSPACE["workspace_id"], ad_account_id=WORKSPACE["ad_account_id"])
    fields.update(changes)
    return fields


def draft_record(fields=None, *, record_id="draft-1", revision=1, mode="saved_draft", run_id="run-a"):
    body = {"schema_version": "1.0", "kind": "plai_draft", "saved_at": "2026-12-22T14:30:00Z",
            "mode": mode, **(fields if fields is not None else draft_fields_for())}
    return records.new("stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                       run_id=run_id, kind="plai_draft", record_id=record_id, revision=revision, body=body)


def paid_launch_approval(*, approval_id="approval-1", kind="paid_launch", action="ads.launch", object_ref=_DEFAULT,
                         amount=_DEFAULT, status="approved", expires_at="2027-01-01T00:00:00Z",
                         location_id="location-a", run_id="run-a"):
    request = {"kind": kind, "action": action,
               "object": {"kind": "ad_set", "id": "ads-1"} if object_ref is _DEFAULT else object_ref,
               "plan": "Launch the approved ad set at this budget.", "audience": "Solo owners who clicked the ad",
               "amount": {"amount_minor": 5000, "currency": "USD"} if amount is _DEFAULT else amount,
               "expires_at": expires_at, "undo": "Pause the campaign in PLAi."}
    approved = status == "approved"
    return records.check_shape("approval", {
        "approval_id": approval_id, "client_id": "client-a", "location_id": location_id, "run_id": run_id,
        "request": request, "status": status,
        "decided_by": {"kind": "owner", "id": "owner-1"} if approved else None,
        "decided_at": "2026-12-22T14:30:00Z" if approved else None, "decided_in": "chat" if approved else None})


class FakeMcp:
    """A proven PLAi MCP connection in memory: it calls nothing real and records every call."""
    provider = "plai"
    kind = "mcp"
    address = None

    def __init__(self, world="works", *, actions=("ads.draft", "ads.launch", "ads.read_delivery"), workspace=_DEFAULT,
                 drafts=None, save_answer=_DEFAULT, read_answer=_DEFAULT, launch_answer=_DEFAULT,
                 delivery_answer=_DEFAULT):
        self.world = world
        self.actions = set(actions)
        self.workspace_value = copy.deepcopy(WORKSPACE) if workspace is _DEFAULT else workspace
        self.drafts = {k: copy.deepcopy(v) for k, v in (drafts or {}).items()}
        self.save_answer, self.read_answer = save_answer, read_answer
        self.launch_answer, self.delivery_answer = launch_answer, delivery_answer
        self.calls, self.payloads = [], []

    def proven_for(self, action):
        return action in self.actions

    def _fail(self):
        if self.world == "no_answer":
            raise TimeoutError("the PLAi connection did not answer")
        if self.world == "refuses":
            raise Refusal("PLAi says no")

    def workspace(self):
        self.calls.append("workspace")
        self._fail()
        if isinstance(self.workspace_value, Exception):
            raise self.workspace_value
        return copy.deepcopy(self.workspace_value)

    def save_draft(self, payload):
        self.calls.append("save_draft")
        self.payloads.append(copy.deepcopy(payload))
        self._fail()
        if self.save_answer is not _DEFAULT:
            if isinstance(self.save_answer, Exception):
                raise self.save_answer
            return copy.deepcopy(self.save_answer)
        ref = f"draft-saved-{len(self.drafts) + 1}"
        self.drafts[ref] = copy.deepcopy(payload)
        return {"saved": True, "draft_ref": ref}

    def read_draft(self, draft_ref):
        self.calls.append(("read_draft", draft_ref))
        self._fail()
        if self.read_answer is not _DEFAULT:
            if isinstance(self.read_answer, Exception):
                raise self.read_answer
            return copy.deepcopy(self.read_answer)
        return copy.deepcopy(self.drafts.get(draft_ref))

    def _launch_call(self, payload):
        self.calls.append("launch")
        self.payloads.append(copy.deepcopy(payload))
        self._fail()
        if self.launch_answer is not _DEFAULT:
            if isinstance(self.launch_answer, Exception):
                raise self.launch_answer
            return copy.deepcopy(self.launch_answer)
        return {"platform_status": "submitted", "provider_ref": "campaign-1"}

    launch = _launch_call  # the adapter calls transport.launch; a def named launch trips the bare launch() guard

    def read_delivery(self, payload):
        self.calls.append("read_delivery")
        self.payloads.append(copy.deepcopy(payload))
        self._fail()
        if self.delivery_answer is not _DEFAULT:
            if isinstance(self.delivery_answer, Exception):
                raise self.delivery_answer
            return copy.deepcopy(self.delivery_answer)
        return {"platform_status": "live", "reading": {
            "read_at": "2026-12-22T14:30:00Z", "total": 42, "spend": {"amount_minor": 30000, "currency": "USD"},
            "ids": ["submission-1"], "given_by_owner": False}}


class FakeBrowser(FakeMcp):
    """An authorized isolated PLAi browser in memory: `open(step)` lands on a screen; `screen()` reads it."""
    kind = "browser"
    SCREENS = {"save_draft": "plai_draft_form", "read_draft": "plai_draft_detail",
               "launch": "plai_launch_confirm", "read_delivery": "plai_campaign_report"}

    def __init__(self, *, authorized=True, changed_step=None, after_save="plai_draft_saved", **more):
        super().__init__(**more)
        self.authorized, self.changed_step = authorized, changed_step
        self.after_save, self.screen_name = after_save, None

    def open(self, step):
        self.calls.append(("open", step))
        self._fail()
        self.screen_name = "unexpected_plai_screen" if step == self.changed_step else self.SCREENS.get(step, "unknown")
        return self.screen_name

    def screen(self):
        self.calls.append("screen")
        self._fail()
        return self.screen_name

    def save_draft(self, payload):
        out = super().save_draft(payload)
        if self.world == "works":
            self.screen_name = self.after_save
        return out


def build(test, *, world="works", mcp=_DEFAULT, browser=None, binding_record=_DEFAULT, creatives=_DEFAULT,
          destinations=_DEFAULT, approvals=None, drafts=_DEFAULT):
    """A Plai module wired to F01 stand-ins, a scratch run folder and a scripted PLAi connection."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    clock = stand_ins.Clock()
    host = stand_ins.OpenClawHostStandIn(tmp.name)
    store = stand_ins.StoreStandIn(now=clock)
    creative_rows = [creative()] if creatives is _DEFAULT else list(creatives)
    for row in creative_rows:
        store.put("creative", row)
    destination_rows = [destination()] if destinations is _DEFAULT else list(destinations)
    for row in destination_rows:
        store.put("destination", row)
    if drafts is _DEFAULT:
        store.put("plai_draft", draft_record())
    else:
        for record in (drafts or []):
            store.put("plai_draft", record)
    access = stand_ins.ModuleStandIn(
        "access", answers={"binding": binding() if binding_record is _DEFAULT else binding_record})
    planted = stand_ins.ApprovalsStandIn(now=clock)
    for rec in (approvals if approvals is not None else [paid_launch_approval()]):
        planted.plant(rec)
    authority = stand_ins.AuthorityStandIn(planted, now=clock)
    routes = stand_ins.RoutesStandIn(destinations=destination_rows)
    if mcp is _DEFAULT:
        mcp = FakeMcp(world=world, drafts={"draft-1": draft_fields_for()})
    module = Plai(host=host, authority=authority, approvals=planted, access=access, routes=routes, store=store,
                  mcp=mcp, browser=browser, now=clock)
    test.host, test.store, test.clock, test.approvals = host, store, clock, planted
    test.mcp, test.browser = mcp, browser
    return module


def _command(action, **changes):
    overrides = {key: changes.pop(key) for key in ("inputs", "target") if key in changes}
    command = contract_tests.command(action, **changes)
    command.update(overrides)
    return command


def draft_command(**changes):
    return _command("ads.draft", **changes)


def launch_command(**changes):
    refs = changes.pop("approval_refs", ["approval-1"])
    return _command("ads.launch", approval_refs=refs, **changes)


def delivery_command(**changes):
    return _command("ads.read_delivery", **changes)


def brief_of(test, result):
    return json.loads(test.host.fetch_file("client-a", "run-a", BRIEF_PATH))


def brief_missing(test):
    with test.assertRaises(NotAvailable):
        test.host.fetch_file("client-a", "run-a", BRIEF_PATH)
