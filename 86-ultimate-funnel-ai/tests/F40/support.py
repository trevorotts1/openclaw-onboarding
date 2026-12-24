"""Fixtures shared by the F40 tests: stand-ins from F01 and a small fixture world."""
import copy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parents[1]
for folder in (str(SKILL), str(HERE)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

from ufa.core.contracts import stand_ins  # noqa: E402
from ufa.core.contracts.contract_tests import command, example, shape  # noqa: E402
from ufa.experiments.plan import Experiments  # noqa: E402

NOW = "2026-12-22T14:30:00Z"
QUALITY = {"metric": "attendance", "window_days": 7, "max_loss_points": 5, "min_mature_per_arm": 50}


def version_b_record(**changes):
    return {**copy.deepcopy(shape("version_b_record")), **changes}


def page_body(version="A", *, page_key="solo", page_kind="opt_in", temperature="cold", version_b=None, **changes):
    body = copy.deepcopy(shape("page_revision"))
    body.update(page_key=page_key, version=version, page_kind=page_kind, visitor_temperature=temperature,
                html_file=f"runs/run-a/{page_key}/r{version}.html",
                paste_ready_file=f"runs/run-a/{page_key}/r{version}-paste.html",
                version_b=copy.deepcopy(version_b) if version_b is not None else None)
    body.update(changes)
    return body


def stored_page(body, *, record_id=None, revision=1, client_id=stand_ins.EXAMPLE_CLIENT, run_id="run-a"):
    record_id = record_id or f"{run_id}:{body['page_key']}:{body['version']}"
    return stand_ins.stored("page_revision", copy.deepcopy(body), record_id=record_id, revision=revision,
                            client_id=client_id, run_id=run_id)


def default_pages():
    return [stored_page(page_body("A")), stored_page(page_body("B", version_b=version_b_record()))]


def history_stand_in(revisions, *, run_id="run-a"):
    """F39's History stand-in answering from the page revisions given to the fixture world."""
    by_key = {(record["record_id"], record["revision"]): record["body"] for record in revisions}

    def answer(client_id, asked_run, record_id, *, revision=None):
        if client_id != stand_ins.EXAMPLE_CLIENT or asked_run != run_id:
            return None
        available = sorted(rev for rid, rev in by_key if rid == record_id)
        if not available:
            return None
        wanted = revision if revision is not None else available[-1]
        body = by_key.get((record_id, wanted))
        if body is None:
            return None
        return stand_ins.stored("page_revision", copy.deepcopy(body), record_id=record_id, revision=wanted)

    return stand_ins.ModuleStandIn("history", answers={"page_revision": answer})


def destination_record(pages=None, **changes):
    base = copy.deepcopy(example("destination"))
    if pages is not None:
        base["pages"] = copy.deepcopy(pages)
    base.update(changes)
    return base


def assignment_line(number, at="2026-12-20T14:30:00Z", *, unit=None):
    return example("assignment_outcome", record_id=f"assign-{number}", record_type="assignment",
                   unit_id=unit or f"visit-{number}", experiment_id="experiment-0", arm="A", assigned_at=at,
                   outcome_key=None, outcome_kind=None, provider_key=f"delivery-{number}", event_at=at,
                   status="received", value=None, environment="live")


def seeded_outcomes(count, at="2026-12-20T14:30:00Z"):
    outcomes = stand_ins.OutcomesStandIn()
    for number in range(1, count + 1):
        assert outcomes.record(assignment_line(number, at))
    return outcomes


def register_command(**changes):
    """The frozen test.register command example with some fields changed."""
    base = command("test.register")
    input_changes = changes.pop("inputs", {})
    if input_changes:
        base["inputs"] = {**base["inputs"], **input_changes}
    base.update(changes)
    return base


class World:
    """A campaign of client-a, run-a with one destination, two stored versions of the solo page and
    F01's stand-ins for the modules F40 reads: playbooks, outcomes and the learning ledger."""

    def __init__(self, *, destination=None, destinations=None, page_revisions=None, outcomes=None, playbooks=None,
                 ledger=None, now=None):
        self.now = now or stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.destination = destination if destination is not None else destination_record()
        for item in (destinations if destinations is not None else [self.destination]):
            self.store.put("destination", item)
        self.pages = [copy.deepcopy(r) for r in (page_revisions if page_revisions is not None else default_pages())]
        for record in self.pages:
            self.store.put("page_revision", record)
        self.history = history_stand_in(self.pages)
        self.playbooks = playbooks or stand_ins.ModuleStandIn("playbooks")
        self.outcomes = outcomes if outcomes is not None else stand_ins.OutcomesStandIn()
        self.ledger = ledger or stand_ins.LearningLedgerStandIn()
        self.experiments = Experiments(self.store, self.history, self.playbooks, self.outcomes, self.ledger, self.now)

    def module(self):
        return self.experiments

    def register(self, **changes):
        return self.experiments.handle(register_command(**changes))

    def experiment(self, experiment_id="experiment-1"):
        return self.store.get("client-a", "experiment", experiment_id)

    def plan(self, experiment_id="experiment-1", revision=None):
        return self.store.get("client-a", "experiment_plan", f"run-a:{experiment_id}:plan", revision=revision)
