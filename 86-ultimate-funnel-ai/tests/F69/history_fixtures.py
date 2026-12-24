"""Shared fixtures for the F69 tests: saved pages, a quiet host, a store stand-in for F64's two read cards,
and builders for the five F64 history commands and the records they read."""
import copy
import importlib.util
import json
import re
import shutil
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.adapters.approvals import Approvals  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins, tables, validate  # noqa: E402
from ufa.core.contracts.interfaces import Conflict  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.releases.history.history import History  # noqa: E402
from ufa.studio.history.history import PageHistory  # noqa: E402



def neighbour(feature, name):
    """Another feature's own test stand-in, under a name of its own (as tests/F60/world.py does)."""
    key = f"f69_{feature}_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, Path(__file__).resolve().parents[1] / feature / f"{name}.py")
        sys.modules[key] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[key]


inbox = neighbour("F53", "_world")  # Command Center's inbox behind the real approvals module

LOOK_PASSED = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])

SAVED_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Start today | Evening class</title>
</head>
<body>
<main>
<section data-section="hero" class="hero">
  <h1>Start today with your outline</h1>
  <p class="lede">Bring your notes and leave with a plan for the week.</p>
  <a href="https://www.example.com/next">See the class schedule</a>
</section>
</main>
</body>
</html>
"""

OTHER_PAGE = SAVED_PAGE.replace("Start today with your outline", "Join Thursday night with your outline")
THIRD_PAGE = OTHER_PAGE.replace("Join Thursday night with your outline", "Save your seat with your outline")
VERSION_B_PAGE = SAVED_PAGE.replace("Start today with your outline", "Build your outline tonight")

ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
TIME = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])T([01]\d|2[0-3]):[0-5]\d:[0-5]\dZ$")
LINE = re.compile(r"^[^\r\n]{1,300}$")
APP_CARD_KINDS = ("history_list", "versions_list")


def check_history_list(payload):
    """The F64 `history-list` shape of docs/CONTRACT.md and cards.ts, field for field."""
    problems = validate.problems(payload, {
        "type": "object", "additionalProperties": False, "required": ["page", "entries"],
        "properties": {"page": {"type": "string", "pattern": ID.pattern},
                       "entries": {"type": "array", "items": {
                           "type": "object", "additionalProperties": False,
                           "required": ["revision", "at", "by", "description"],
                           "properties": {"revision": {"type": "integer", "minimum": 1},
                                          "at": {"type": "string", "pattern": TIME.pattern},
                                          "by": {"enum": ["owner_app", "owner_chat", "agent"]},
                                          "description": {"type": "string", "pattern": LINE.pattern}}}}}}, "F64")
    revs = [entry.get("revision") for entry in (payload.get("entries") or []) if isinstance(entry, dict)]
    if any(newer <= older for newer, older in zip(revs, revs[1:])):
        problems.append(validate.Problem("entries", "not_allowed", "history entries are newest first"))
    if problems:
        raise records.ContractError("history-list", problems)
    return payload


def check_versions_list(payload):
    """The F64 `versions-list` shape of docs/CONTRACT.md and cards.ts, field for field."""
    problems = validate.problems(payload, {
        "type": "object", "additionalProperties": False, "required": ["page", "versions"],
        "properties": {"page": {"type": "string", "pattern": ID.pattern},
                       "versions": {"type": "array", "items": {
                           "type": "object", "additionalProperties": False,
                           "required": ["version_id", "version_name", "tag", "revision", "live"],
                           "properties": {"version_id": {"type": "string", "pattern": ID.pattern},
                                          "version_name": {"type": "string", "pattern": LINE.pattern},
                                          "tag": {"enum": ["original", "test", "waiting_for_yes"]},
                                          "revision": {"type": "integer", "minimum": 1},
                                          "live": {"type": "boolean"}}}}}}, "F64")
    ids = [v.get("version_id") for v in (payload.get("versions") or []) if isinstance(v, dict)]
    if len(set(ids)) != len(ids):
        problems.append(validate.Problem("versions", "repeated", "version ids are unique"))
    if problems:
        raise records.ContractError("versions-list", problems)
    return payload


class StudioStore(StoreStandIn):
    """StoreStandIn with F64's two read card kinds kept aside.

    F69 depends on F66, which owns ufa/core/contracts and widens card_event.json for the app's new card
    kinds (docs/CONTRACT.md section 4). At this commit card_event.json still lists phase one's six kinds,
    so this stand-in checks the two F69 cards (history_list, versions_list) against F64's shapes and keeps
    them beside the phase-one events; every other record and event goes through the frozen store unchanged.
    """

    def __init__(self, **more):
        super().__init__(**more)
        self.app_cards = []

    def emit(self, event):
        if event.get("event_type") == "card" and event.get("card_kind") in APP_CARD_KINDS:
            for field in ("schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                          "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures",
                          "content", "next_actions"):
                if field not in event:
                    raise records.ContractError("card_event", [validate.Problem(field, "missing", "is required")])
            if event["state"] != "done" or event["record"].get("kind") != "page":
                raise records.ContractError("card_event", [validate.Problem("state", "not_allowed", "is not an app read card")])
            (check_history_list if event["card_kind"] == "history_list" else check_versions_list)(event["content"])
            for known in self.app_cards:
                if (known["client_id"], known["event_id"]) == (event["client_id"], event["event_id"]):
                    if known == event:
                        return copy.deepcopy(known)
                    raise Conflict("this event id is already used for another event")
            self.app_cards.append(copy.deepcopy(event))
            return copy.deepcopy(event)
        return super().emit(event)

    def events(self, client_id, run_id, *, after=None):
        base = super().events(client_id, run_id, after=after)
        mine = [copy.deepcopy(e) for e in self.app_cards
                if (e["client_id"], e["run_id"]) == (client_id, run_id)]
        return base + mine


class QuietHost(OpenClawHostStandIn):
    """A host that keeps files and never starts a child, a worker or a model connection."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    inbox = None  # Command Center, once an approval is asked; until then no child may start

    def run_child(self, argv, **more):
        if self.inbox is None or Path(argv[1]).name != "cc_child.py":
            raise AssertionError("a child process was started")
        answer = inbox.cc_child.execute(more["input_text"], request=self.inbox.request, environ={
            "MISSION_CONTROL_URL": inbox.BASE, "MC_API_TOKEN": inbox.TOKEN})
        return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class FakeSkill71:
    """F22's adapter stand-in for F39's page.change_text / page.undo: records each page.check and passes."""

    module = "skill71"

    def __init__(self, clock, *, passed=True):
        self.clock, self.passed, self.checked = clock, passed, []

    def handle(self, command):
        records.check("command", command)
        self.checked.append(copy.deepcopy(command))
        details = {"page_key": command["inputs"]["page_key"], "version": command["inputs"]["version"],
                   "revision": command["inputs"]["revision"], "passed": bool(self.passed),
                   "failing_lines": [], "look_receipt": copy.deepcopy(LOOK_PASSED) if self.passed else None}
        return records.result_for(command, "done", "Skill 71 checked the page.", records.time_text(self.clock()),
                                  details=details)


class World:
    def __init__(self, case, *, passed=True):
        self.folder = tempfile.mkdtemp(prefix="f69-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StudioStore(host=self.host, now=self.clock)
        self.skill = FakeSkill71(self.clock, passed=passed)
        self.base = History(self.store, self.host, self.clock, skill71=self.skill)
        self.approvals = Approvals(self.host, self.store, now=self.clock)
        self.history = PageHistory(self.store, self.host, self.clock, approvals=self.approvals)

    def handle(self, command):
        return self.history.handle(command)


def page_code(html):
    """The paste-ready code of a page: what stands in its body, as Skill 71's builders write it."""
    return html.partition("<body>\n")[2].partition("</body>")[0] or html


def add_revision(world, html, *, page_key="solo", version="A", revision=1, client_id="client-a", run_id="run-a",
                 html_inner=None, needs_look=False, look_receipt=None, undo_point=None, version_b=None,
                 page_kind="opt_in", design_system=2, pictures=None, scripts=None, form_id=None,
                 destination_id="destination-1"):
    html_file = world.host.keep_file(client_id, run_id, html_inner or f"{page_key}/{version}/r{revision}.html",
                                     html.encode("utf-8"))
    if look_receipt is None and not needs_look:
        look_receipt = copy.deepcopy(LOOK_PASSED)
    body = copy.deepcopy(tables.examples()["shapes"]["page_revision"])
    body.update(page_key=page_key, version=version, page_kind=page_kind, html_file=html_file,
                paste_ready_file=world.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{revision}-paste.html",
                                                      page_code(html).encode("utf-8")),
                pictures=copy.deepcopy(pictures or []), design_system=design_system,
                look_receipt=copy.deepcopy(look_receipt), undo_point=undo_point, needs_look=needs_look,
                scripts=list(scripts or []), form_id=form_id, destination_id=destination_id,
                version_b=copy.deepcopy(version_b))
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                         revision=revision, body=body)
    return world.store.put("page_revision", record)


def emit_page_card(world, record_id, revision, *, lines=(), title=None, origin=None, at=None, state="draft",
                   client_id="client-a", run_id="run-a"):
    """Seed one page card event for a stored revision (as F22 or F39 emit beside a revision)."""
    record = world.store.get(client_id, "page_revision", record_id, revision=revision)
    body = record["body"]
    more = {"origin": copy.deepcopy(origin)} if origin is not None else {}
    event = records.new("card_event", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                        run_id=run_id, event_id=f"card:seed:{record_id}:r{revision}", occurred_at=at or records.time_text(world.clock()),
                        event_type="card", card_kind="page", record={"kind": "page", "id": record_id, "revision": revision},
                        title=title or f"Page {body['page_key']}, version {body['version']}, revision {revision}",
                        state=state, html_file=body["html_file"], pictures=[], content={"lines": list(lines)},
                        next_actions=[], **more)
    return world.store.emit(event)


def make_command(action, inputs, *, page="run-a:solo:A", expected_revision=0, client_id="client-a", run_id="run-a",
                 command_id="command-1", request_key="request-1", source_channel="chat", principal=None, origin=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal=copy.deepcopy(principal) if principal is not None else {"kind": "owner", "id": "owner-1"},
                  binding_id="binding-a", action=action, target={"kind": "page", "id": page},
                  expected_revision=expected_revision, inputs=copy.deepcopy(inputs), approval_refs=[])
    if origin is not None:
        fields["origin"] = copy.deepcopy(origin)
    return records.new("command", **fields)


def read_command(action, page="run-a:solo:A", **more):
    return make_command(action, {"page": page}, page=page, **more)


def move_command(action, *, page="run-a:solo:A", revision=1, expected_revision=None, target_revision=None,
                 block_id="page", **more):
    inputs = {"page": page, "revision": revision, "block_id": block_id}
    if target_revision is not None:
        inputs["target_revision"] = target_revision
    return make_command(action, inputs, page=page,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def change_command(*, page_key="solo", version="A", revision=1, offset=None, old_text="Start today",
                   new_text="Join Thursday night", expected_revision=None, **more):
    inputs = {"page_key": page_key, "version": version, "revision": revision, "offset": offset,
              "old_text": old_text, "new_text": new_text}
    return make_command("page.change_text", inputs, page=f"run-a:{page_key}:{version}", expected_revision=
                        revision if expected_revision is None else expected_revision, **more)


def add_destination(world, pages=None, *, revision=1, client_id="client-a", run_id="run-a"):
    record = copy.deepcopy(tables.examples()["contracts"]["destination"])
    record.update(revision=revision, pages=copy.deepcopy(pages if pages is not None else [
        {"page_key": "solo", "address": "https://www.example.com/solo", "rules": {},
         "state": "published", "versions": [{"version": "A", "revision": 1, "page_id": "page-1"}]}]))
    keys = [page["page_key"] for page in record["pages"]]
    if "main" not in keys and keys:
        record["default_page_key"] = keys[0]
        record["pages"][0]["rules"] = {}
    return world.store.put("destination", records.new("destination", **record))


def add_experiment(world, experiment_id="experiment-1", *, page_key="solo", baseline_revision=1,
                   challenger_revision=1, idea="B0", state="collecting", client_id="client-a", run_id="run-a"):
    record = copy.deepcopy(tables.examples()["contracts"]["experiment"])
    record.update(experiment_id=experiment_id, state=state, route={"destination_id": "destination-1", "page_key": page_key},
                  baseline={"version": "A", "revision": baseline_revision},
                  challenger={"version": "B", "revision": challenger_revision}, revision=1)
    record["version_b"] = {**copy.deepcopy(tables.examples()["shapes"]["version_b_record"]), "idea": idea}
    record.update(run_id=run_id, client_id=client_id)
    return world.store.put("experiment", records.new("experiment", **record))


def add_approval(world, *, page_id="run-a:solo:A", revision=2, status="pending", kind="publish",
                 action="page.publish", audience="Solo owners"):
    """Ask through the real approvals module, then let Command Center hold `status`; the approval's id."""
    world.host.inbox = world.host.inbox or inbox.FakeCommandCenter(clock=world.clock)
    request = copy.deepcopy(tables.examples()["shapes"]["approval_request"])
    request.update(kind=kind, action=action, object={"kind": "page", "id": page_id, "revision": revision},
                   audience=audience)
    request["expires_at"] = records.time_text(world.clock() + timedelta(days=7))
    ask = contract_tests.command("approval.ask")
    ask["inputs"] = {"request": request}
    answer = world.approvals.handle(ask)
    if answer["state"] != "done":
        raise AssertionError(answer["message"])
    approval_id = answer["details"]["approval_id"]
    if status == "approved":
        world.host.inbox.owner_decides(approval_id)
    elif status == "revoked":
        _code, row = world.host.inbox.owner_decides(approval_id)
        world.host.inbox.revoke(row["approval_id"])
    elif status != "pending":
        world.host.inbox.set_request_status(approval_id, status)
    return approval_id


def add_publish(world, *, page_key="solo", version="A", revision=1, page_id="page-1", published=True,
                client_id="client-a", run_id="run-a", approval_id="approval-0"):
    body = {"page_key": page_key, "version": version, "revision": revision, "page_id": page_id,
            "address": "https://www.example.com/solo", "read_back_at": "2026-12-22T13:00:00Z",
            "published": bool(published), "approval_id": approval_id}
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="skill06_publish",
                         record_id=f"{run_id}:{page_key}:{version}:r{revision}", revision=1, body=body)
    return world.store.put("skill06_publish", record)


def page_cards(world, client_id="client-a", run_id="run-a"):
    return [event for event in world.store.events(client_id, run_id) if event["event_type"] == "card"]


def app_cards(world, kind=None, client_id="client-a", run_id="run-a"):
    found = [event for event in world.store.events(client_id, run_id) if event["card_kind"] in APP_CARD_KINDS]
    return [event for event in found if kind in (None, event["card_kind"])]


__all__ = ["Clock", "World", "StudioStore", "QuietHost", "FakeSkill71", "SAVED_PAGE", "OTHER_PAGE", "THIRD_PAGE",
           "VERSION_B_PAGE", "LOOK_PASSED", "check_history_list", "check_versions_list", "add_revision",
           "emit_page_card", "make_command", "read_command", "move_command", "change_command", "add_destination",
           "add_experiment", "add_approval", "add_publish", "page_cards", "app_cards", "APP_CARD_KINDS",
           "stand_ins", "tables", "records"]
