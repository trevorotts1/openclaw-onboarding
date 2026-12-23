"""Shared stand-ins for the F116 tests: two throwaway SQLite stores, one per side, and a power cut."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.move import Move  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn  # noqa: E402
from ufa.core.store import Store, StoreConnector  # noqa: E402

# The F64 contract sample (apps/web/tests/fixtures/move-file.json), copied here as a fixture.
FIXTURE_CAMPAIGN = {
    "schema_version": "1.0",
    "client_id": "client-a",
    "workspace_id": "workspace-a",
    "location_id": "location-a",
    "run_id": "run-a",
    "revision": 1,
    "offer_revision": 1,
    "build_state": "draft",
    "provider_delivery_state": "absent",
    "experiment_state": "none",
    "working_mode": "do_it_for_me",
}
FIXTURE_DIGEST = "e104b095609b4ebbdec205a7c392dea89efdbc3ce6eb46ba24eebe4e0fb7391f"
FIXTURE_FILE = {
    "version": 1,
    "from": "box",
    "to": "app",
    "company_id": "client-a",
    "exported_at": "2026-12-22T14:30:00Z",
    "campaigns": [FIXTURE_CAMPAIGN],
    "digest": FIXTURE_DIGEST,
}


class CutOff(Exception):
    """The power went off in the middle of a transaction."""


class CutStore:
    """A store that raises on a chosen `put` call, inside the transaction that is already open."""

    def __init__(self, store, *, cut_on):
        self.store, self.cut_on, self.puts = store, cut_on, 0

    def __getattr__(self, name):
        return getattr(self.store, name)

    def put(self, kind, record):
        self.puts += 1
        if self.cut_on(self.puts, kind, record):
            raise CutOff("the power went off")
        return self.store.put(kind, record)


class Side:
    """One side's store (real F04 Store on SQLite) and its Move engine."""

    def __init__(self, case, name, clock):
        self.name, self.clock = name, clock
        folder = tempfile.mkdtemp(prefix=f"f116-{name}-")
        case.addCleanup(shutil.rmtree, folder, True)
        self.host = OpenClawHostStandIn(folder)
        path = str(Path(folder) / "store.db")
        self.path = path
        self.host.connect = lambda: StoreConnector().connect(path)
        self.store = Store(host=self.host, now=clock)
        self.move = Move(self.store, side=name, now=clock)

    def cut_move(self, cut_on):
        return Move(CutStore(self.store, cut_on=cut_on), side=self.name, now=self.clock)


class World:
    """A box store and an app store with one shared clock."""

    def __init__(self, case):
        self.clock = Clock()
        self.box = Side(case, "box", self.clock)
        self.app = Side(case, "app", self.clock)

    def seed(self, *campaigns):
        for campaign in campaigns:
            self.box.move.save_campaign(campaign)
        return self

    def move_to_app(self, client_id="client-a"):
        move_file = self.box.move.export_move(client_id, to="app")
        self.app.move.import_move(move_file)
        self.box.move.finish_move(move_file)
        return move_file

    def move_to_box(self, client_id="client-a"):
        move_file = self.app.move.export_move(client_id, to="box")
        self.box.move.import_move(move_file)
        self.app.move.finish_move(move_file)
        return move_file


def campaign(run_id="run-a", *, client_id="client-a", revision=1, **more):
    return records.new("campaign", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                       run_id=run_id, offer_revision=1, revision=revision, **more)


def job(run_id="run-a", job_id="job-1", *, client_id="client-a", request_key=None, state="queued"):
    return records.new("job", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                       run_id=run_id, job_id=job_id, request_key=request_key or f"{run_id}:{job_id}",
                       step="page.assemble", action="page.build", inputs={"page_key": "solo"}, doer="agent",
                       department="web-development", state=state, created_at="2026-12-22T14:30:00Z",
                       runner=None, claimed_until=None, result_ref=None)


def command(command_id="command-1", request_key="request-1"):
    return records.new("command", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                       run_id="run-a", command_id=command_id, request_key=request_key, source_channel="chat",
                       principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a",
                       action="campaign.set_mode", target={"kind": "campaign", "id": "run-a"},
                       expected_revision=1, inputs={"working_mode": "drive_it_myself"}, approval_refs=[])


def step_event(event_id="event-1"):
    return records.new("step_event", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                       run_id="run-a", event_id=event_id, occurred_at="2026-12-22T14:30:00Z",
                       event_type="step", step="page.section", state="now",
                       line="Working on the page: headline")


def two_campaigns():
    return [copy.deepcopy(FIXTURE_CAMPAIGN), campaign("run-b", goal="More bookings")]
