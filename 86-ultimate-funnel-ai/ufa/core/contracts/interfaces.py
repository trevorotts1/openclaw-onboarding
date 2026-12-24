"""The calling interface of every engine module that another feature calls.

Build against these and the stand-ins, never against a neighbour's unfinished branch. The rules that
hold for all of them:

* Every read and every write names its client. A blank client_id raises NoClient.
* Work is a Command in and a Result out. A Command that breaks its contract raises ContractError; for
  any other, `handle(command)` never raises for a refusal, a failure or an unknown outcome: the Result
  says so. actions.json holds each action's inputs and outputs.
* A question about stored facts is a method that returns a checked record or shape, or None when it is
  not known. None is never read as nought, yes or done.
* A module that needs the time is given `now`, a function that returns the present UTC datetime.
"""
from __future__ import annotations

from typing import Any, Callable, ContextManager, Dict, List, Mapping, NamedTuple, Optional, Protocol, Sequence, Tuple

Record = Dict[str, Any]


class Refusal(Exception):
    """Something was refused and nothing was written. `code` is a Result failure_code."""
    code = "invalid_input"


class NoClient(Refusal):
    """A read or a write that names no client."""
    code = "implicit_default_account"


class StaleRevision(Refusal):
    """The record has moved on since it was read. Read it again before changing it."""
    code = "stale_revision"


class Conflict(Refusal):
    """The same key or id came back with different content."""
    code = "conflict"


class LostLease(Refusal):
    """Another holder has taken over. Nothing more may be written under this lease or claim."""
    code = "conflict"


class NotAuthorized(Refusal):
    """No owner's yes covers this action at this moment."""
    code = "not_authorized"


class NotAvailable(Refusal):
    """This machine or this account cannot do it. The message names what is missing, never a value."""
    code = "unavailable"


# ---- the host -------------------------------------------------------------------------------------
class Host(Protocol):
    """Everything that depends on where the engine runs. The OpenClaw box (F02) and the claude-nine
    machine (F57) each have one. No adapter answers any of these for itself or asks in another way."""
    name: str

    def model_connection(self, role: str) -> Optional[Record]:
        """Who does the model work for a role: a `model_connection` shape, or None. Never the key itself."""

    def skill_folder(self, skill: int) -> Optional[str]:
        """The folder of an outside skill by its number, or None when it is not on this machine."""

    def run_child(self, argv: Sequence[str], *, settings: Sequence[str] = (), optional_settings: Sequence[str] = (),
                  environment: Optional[Mapping[str, str]] = None, folder: Optional[str] = None,
                  input_text: Optional[str] = None, timeout_seconds: int = 600) -> Record:
        """Start one process with the values of the settings NAMED, given to that process alone, and
        return a `child_result` with every one of those values blanked out. `environment` holds plain
        values the caller already has. A missing required setting raises NotAvailable with its name and
        nothing is started. A work order (K06) and an approval (F53) reach Command Center this way too: a
        child that is given its address and bearer by name."""

    def store_connection(self) -> Any:
        """The connection (Python DB-API) to this machine's one store. The host knows the place and opens
        it with the store's own StoreConnector, because no file outside that package may name a database."""

    def run_folder(self, client_id: str, run_id: str) -> str:
        """The run's working folder. It is inside the workspace folder and is made when it is missing."""

    def keep_file(self, client_id: str, run_id: str, path: str, content: bytes) -> str:
        """Keep a file at `path` inside the run's folder. Returns its path inside the workspace folder,
        the one form a record or an event may carry."""

    def fetch_file(self, client_id: str, run_id: str, path: str) -> bytes:
        """The file kept at `path`: its path inside the run's folder, or what keep_file returned. Raises
        NotAvailable when it is not there or belongs to another run."""

    def start_skill71_worker(self, client_id: str, run_id: str, role: str, instructions: str) -> Record:
        """Start a Skill 71 session for the role builder or reviewer: a `worker` shape. Two calls never
        share a session, so a reviewer is never the builder."""

    def message_owner(self, client_id: str, text: str, *, message_key: str) -> Record:
        """Say something to the owner: an `owner_message` shape. The same key is said once."""

    def send_event(self, event: Record) -> Record:
        """Send one finished event to the place this machine's view reads: an `event_answer` shape. The
        named event `run` registers the campaign there. Never raises for a view that is absent or down."""


EIGHT_QUESTIONS: Dict[str, Tuple[str, ...]] = {
    "who does the model work": ("model_connection",),
    "where each outside skill's folder is": ("skill_folder",),
    "the named settings a child process needs": ("run_child",),
    "the store's database connection": ("store_connection",),
    "the run's working folder and its files by path": ("run_folder", "keep_file", "fetch_file"),
    "how a Skill 71 worker session is started": ("start_skill71_worker",),
    "how the owner is messaged": ("message_owner",),
    "where a finished event is sent": ("send_event",),
}


# ---- the store (F04): five interfaces, one object ---------------------------------------------------
class StoreConnector(Protocol):
    """How a host opens the database: `ufa/core/store/dialect.py` has this one function (F04)."""

    def connect(self, path: str) -> Any:
        """A new connection to the store kept at `path`, set up for writing; the file is made when missing.
        `path` comes from the host. The store itself never opens a file or builds a path."""


class Records(Protocol):
    """What is stored and read back. `kind` is a contract name, or the kind a feature gave its own
    stored_record. Every record passes records.check on the way in and on the way out."""

    def transaction(self, client_id: str, *, lease: Optional[Record] = None) -> ContextManager[Any]:
        """All or nothing: an exception inside leaves nothing behind. With a lease that is no longer
        held it raises LostLease and nothing is written."""

    def put(self, kind: str, record: Record) -> Record:
        """Write a new record, or the next revision of one (a gap or an old number raises StaleRevision).
        A kind that is written once raises Conflict when its content differs. Earlier revisions stay."""

    def get(self, client_id: str, kind: str, record_id: str, *, revision: Optional[int] = None) -> Optional[Record]:
        """The latest revision, or the one asked for."""

    def find(self, client_id: str, kind: str, *, run_id: Optional[str] = None) -> List[Record]:
        """The latest revision of every record of this kind, oldest first."""


class CommandLog(Protocol):
    """Each request is done once, whichever door it came through."""

    def begin_command(self, command: Record) -> Optional[Record]:
        """None: go ahead, once. A Result: do nothing and hand it back. That is the earlier Result for the
        same request; `unknown` when it was begun and never finished; a `conflict` refusal when the key
        came with changed data; a `stale_revision` refusal, which leaves the key free."""

    def finish_command(self, result: Record) -> Record:
        """Record what came of a begun command. running, waiting_on_owner and unknown may be replaced by a
        later Result; a final one may not (Conflict)."""

    def result_of(self, client_id: str, request_key: str) -> Optional[Record]:
        """The latest Result for a request, or None: never begun, or begun and not answered yet. Reading it
        starts nothing, so a caller that lost its connection asks here and never sends again."""

    def open_commands(self, client_id: str, run_id: str) -> List[Record]:
        """The commands begun and not finally finished, for reconciling."""


class Emitter(Protocol):
    """The one sender of step, card and every other named event."""

    origin: Optional[Record]  # of the command being carried out: a step or card event that names none is stored with it

    def emit(self, event: Record) -> Record:
        """Store the event and its place in the outbound queue together, a step event with the board
        fields the stage reporter adds. The same event id is stored once; changed content is a Conflict."""

    def events(self, client_id: str, run_id: str, *, after: Optional[str] = None) -> List[Record]:
        """The run's events in the order they were stored, or only those after the event named."""

    def deliver(self, client_id: str) -> Record:
        """Send what is queued to host.send_event, in order: a `delivery` shape. It stops at the first
        event not taken and leaves the rest queued. On `unknown_run` it sends the named event `run` with
        the Campaign first. It never raises for a view that is absent, old or down."""


class JobQueue(Protocol):
    """The due steps of a run (F04 holds the rows, K06 writes and reads them)."""

    def add_job(self, job: Record) -> Record:
        """Queue a job once per request key; a repeat returns the job already there."""

    def claim_job(self, client_id: str, runner: str, seconds: int, *, run_id: Optional[str] = None,
                  doer: Optional[str] = None, job_id: Optional[str] = None) -> Optional[Record]:
        """The oldest queued job, or the one named, now running for this runner alone. A claim not finished
        in time goes back to the queue."""

    def finish_job(self, client_id: str, job_id: str, runner: str, state: str, *, result_ref: Optional[str] = None) -> Record:
        """End a claimed job as done, failed or waiting. LostLease when the claim is no longer this runner's."""

    def wake_job(self, client_id: str, job_id: str) -> Record:
        """Put a waiting job back in the queue."""

    def stop_jobs(self, client_id: str, run_id: str, *, doer: Optional[str] = None) -> List[str]:
        """Stop the jobs nobody has started. A running job is left alone. Returns their ids."""

    def jobs(self, client_id: str, run_id: str) -> List[Record]:
        """Every job of the run, oldest first."""


class Leases(Protocol):
    """One writer at a time for each client and purpose."""

    def take_lease(self, client_id: str, name: str, holder: str, seconds: int) -> Optional[Record]:
        """A `lease` shape, or None while another holder has it. Taking it again renews it; taking it over
        after it ran out raises the epoch, so the old holder can write nothing more."""

    def give_back(self, lease: Record) -> None:
        """Let the next holder take it at once."""


class Store(Records, CommandLog, Emitter, JobQueue, Leases, Protocol):
    """What F04 builds: one transactional store that is all five."""


# ---- permission ---------------------------------------------------------------------------------------
class Module(Protocol):
    """An engine module that carries out actions. `module` is its name in actions.json."""
    module: str

    def handle(self, command: Record) -> Record:
        """The checked Result of one checked Command."""


class Approvals(Module, Protocol):
    """The one way to ask the owner for a yes and to read the answer (F53). It can never create one."""

    def read(self, client_id: str, approval_id: str) -> Optional[Record]:
        """An `approval` shape as it stands now."""

    def copy_for_publish_gate(self, client_id: str, run_id: str, approval_id: str, page_ids: Sequence[str]) -> Record:
        """Copy an owner's decided `publish` yes to where Skill 6's own gate reads it: a `publish_gate`
        shape. Raises NotAuthorized for anything that is not one."""


class Authority(Protocol):
    """Asked again at the moment of action, every time (F03)."""

    def check(self, command: Record, kind: str, object_ref: Record, *, amount: Optional[Record] = None) -> Record:
        """The `grant` that lets this command do this to this object now. Raises NotAuthorized when no
        approval it names is an owner's decided, unexpired yes for the same client, location, kind,
        action, object, revision and amount. The yes for a larger action also covers the steps it is made
        of: the action's `covered_by` in actions.json names the only ones. A module that hands such a step
        on gives it the same approval and the same object."""

    def interrupt(self, client_id: str, run_id: str) -> Record:
        """Stop what has not started and set aside what was sent without an answer: an `interruption` shape."""


# ---- facts about the client -----------------------------------------------------------------------------
class Access(Protocol):
    """Which accounts are this client's and what they allow today (F02)."""

    def binding(self, client_id: str, binding_id: str) -> Optional[Record]:
        """The Binding. There is no way to ask for one by a name."""

    def report(self, client_id: str, binding_id: str, *, run_id: Optional[str] = None) -> Optional[Record]:
        """An `access_report` shape. Whether the app is on is known only when a run is named."""

    def run_view(self, client_id: str, run_id: str, *, after: Optional[str] = None) -> Optional[Record]:
        """What Command Center's read route returns for the run: a `run_view` shape, or None when there is
        no Command Center, an older one, or no answer."""


class Models(Protocol):
    """Which model does which kind of work (F05). It returns a connection and sends nothing."""
    local_only: bool

    def connection(self, role: str, *, avoid_model: Optional[str] = None) -> Record:
        """A `model_connection` shape. Raises NotAvailable when the role has none, when only the model to
        avoid is left (a reviewer is never the builder's model), or when local-only rules it out. It never
        falls back to another model by itself."""


class Intake(Module, Protocol):
    """The confirmed offer (F06)."""

    def offer(self, client_id: str, run_id: str) -> Optional[Record]:
        """The stored_record of kind `offer`: the facts, each with its source."""


class Playbooks(Protocol):
    def rules(self, client_id: str, run_id: str) -> Optional[Record]:
        """A `playbook_rules` shape: the path, what counts as a result, what needs a review (F10)."""


# ---- steps and hand-overs ----------------------------------------------------------------------------------
class StageReporter(Protocol):
    """Says which stage a step belongs to and how that stage stands (K03)."""

    def stage_of(self, step: str) -> Optional[str]:
        """One of the five stages, or None for a step that makes no card."""

    def add_stage(self, event: Record, campaign: Optional[Record], earlier_events: Sequence[Record]) -> Record:
        """The step event with stage, stage_state and origin added. The approval id and the result stay as
        the step gave them. The same events always give the same answer."""

    def work_order_allowed(self, campaign: Record, doer: str, origin: Optional[Record]) -> bool:
        """Only when an agent does the next step, the mode is do_it_for_me and the door is chat or schedule."""


class WorkOrders(Protocol):
    """The next step of a run, as a job and, where an agent of a department does it, one card (K06)."""

    def queue_step(self, campaign: Record, step: str, action: str, inputs: Record, *, doer: str,
                   department: Optional[str] = None, origin: Optional[Record] = None) -> Record:
        """Write the step into the store's queue once and return its job."""

    def post_work_order(self, campaign: Record, job: Record) -> Record:
        """A `work_order` shape. At most one card per stage of a campaign; a repeat returns the same card.
        Not allowed or not reachable: nothing is posted, the reason is given and the job stays queued."""


class Dispatcher(Module, Protocol):
    """The one way in for chat, the command line and a queued command (F09)."""

    def register(self, action: str, input_schema: Record, handler: Callable[[Record], Record], *, no_model: bool = False) -> None:
        """Add an action. A name already there raises Conflict. A command whose inputs break `input_schema`
        raises ContractError before anything is begun."""

    def submit(self, command: Record) -> Record:
        """The same Result whichever door sent it. An action nobody registered is refused as unsupported."""

    def no_model_commands(self) -> Tuple[str, ...]:
        """The names a queue may run by itself."""


class FullFunnelGate(Protocol):
    def may_start(self, client_id: str, run_id: str, step: str) -> Optional[Record]:
        """A `gate_answer` shape for P0 to P5 (F08). A run that is no whole funnel is always allowed; None
        means the run is not known, so nothing starts."""


# ---- pages and routes -----------------------------------------------------------------------------------------
class Routes(Module, Protocol):
    """Which page answers which click (F21). It stores the Destination and is the only one that does."""

    def resolve(self, client_id: str, run_id: str, labels: Record) -> Record:
        """A `resolved_source` shape from the labels on a link. Labels that disagree or are not known give
        the approved default, marked so."""

    def choose_page(self, destination: Record, click: Record) -> Record:
        """A `page_choice` shape. A pure function: the same click always gets the same page."""

    def page_versions(self, destination: Record, page_key: str, test: Optional[Record]) -> Record:
        """A `page_versions` shape: which versions take this page's visitors while `test`, the page's own
        Experiment or None, runs. No other page's visitors are ever split."""

    def links(self, client_id: str, run_id: str) -> Optional[List[Record]]:
        """The link list: `link` shapes, each to that page's own address."""


class History(Module, Protocol):
    """Every version of every page (F39). A page's record_id is '<run_id>:<page_key>:<version>'."""

    def page_revision(self, client_id: str, run_id: str, record_id: str, *, revision: Optional[int] = None) -> Optional[Record]:
        """The stored_record of kind `page_revision`."""

    def undo_points(self, client_id: str, run_id: str, record_id: str) -> Optional[List[Record]]:
        """The earlier revisions this page can go back to, newest first."""


class Chooser(Protocol):
    """The one fixed script of the main address (F43)."""

    def script(self, destination: Record) -> str:
        """The script text for this destination, to go first in the main page."""

    def carried_by(self, html: str) -> bool:
        """Whether a page's code carries it, first."""


class TrackingPlan(Protocol):
    def tags(self, client_id: str, run_id: str, page_key: str) -> Optional[Record]:
        """A `tracking_tags` shape: what must be on the page and who sends each event (F33)."""


class CreativeMix(Protocol):
    def allowed(self, client_id: str, run_id: str, promise_id: str) -> Optional[List[Record]]:
        """The `combination` shapes that keep one promise (F17)."""


class Suppression(Protocol):
    def check(self, client_id: str, contact_id: str, purpose: str) -> Optional[Record]:
        """A `suppression` shape (F20). None, or excluded null, means do not send."""


# ---- numbers, tests and reports ----------------------------------------------------------------------------------
class Outcomes(Protocol):
    """The outcome ledger (F36)."""

    def record(self, line: Record) -> bool:
        """Store one assignment_outcome. False: this provider delivery, this business result or this
        assignment is already there, and nothing is counted or moved again."""

    def lines(self, client_id: str, location_id: str, run_id: str, *, period: Optional[Record] = None) -> Optional[List[Record]]:
        """The ledger itself, oldest first, or None when nothing was ever recorded for this run."""

    def counts(self, client_id: str, location_id: str, run_id: str, *, experiment_id: Optional[str] = None, arm: Optional[str] = None,
               period: Optional[Record] = None, mature_before: Optional[str] = None) -> Optional[Record]:
        """An `outcome_counts` shape of live records only, or None when nothing was ever recorded. `period`
        with an experiment_id means the visitors assigned in it and all they did since; without one, what
        happened in it. `mature_before`: a first result earlier than this is old enough to judge."""


class Reconciliation(Protocol):
    """Whether the sources agree (F37). Meta, other channels and payments each register themselves."""

    def register_source(self, name: str, read: Callable[[str, str, Record], Optional[Record]]) -> None:
        """`read(client_id, run_id, period)` returns a `source_reading` or None. A name twice is a Conflict."""

    def reconcile(self, client_id: str, run_id: str, period: Record) -> Record:
        """A `reconciliation` shape. A missing source stays missing and makes the whole untrusted."""


class Metrics(Protocol):
    def figures(self, client_id: str, run_id: str, period: Record) -> Optional[List[Record]]:
        """The `figure` shapes of one period (F38)."""


class Experiments(Module, Protocol):
    def active_test(self, client_id: str, run_id: str, page_key: str) -> Optional[Record]:
        """The one Experiment now running on this page (F40)."""


class Decisions(Protocol):
    def decide(self, experiment: Record, a: Record, b: Record, reconciliation: Record) -> Record:
        """The Decision for one test (F44) from the `outcome_counts` of its two arms. Arithmetic only; an
        untrusted reconciliation gives `repair`, never a winner."""


class LearningLedger(Protocol):
    """What won for this client (D15). Nothing crosses from one client to another."""

    def next_idea(self, client_id: str, page_kind: str, visitor_temperature: str, *, not_possible: Sequence[str] = ()) -> Optional[str]:
        """The next idea to test, B0 to B8, or None when every one was tried."""

    def add(self, decision: Record) -> None:
        """Add one finished test. A Decision with no number verdict raises Refusal."""


class Recommendations(Protocol):
    def next_change(self, client_id: str, run_id: str) -> Optional[Record]:
        """The stored_record of kind `recommendation`: one change, or None (F41)."""


class Recovery(Module, Protocol):
    """Undo of a live fault, and the named alerts (F46)."""

    def open_alerts(self, client_id: str, run_id: str) -> Optional[List[Record]]:
        """The stored_records of kind `alert` that are open or acknowledged."""

    def run_checks(self, client_id: str, run_id: str) -> Optional[List[Record]]:
        """Run the checks once, with no model, and return the alerts that changed state."""


class Reports(Protocol):
    def compose(self, client_id: str, period: Record) -> Optional[Record]:
        """The one Report for all of a client's campaigns in one fixed period (F48)."""


class Scheduler(Protocol):
    def tick(self, client_id: str) -> Optional[Record]:
        """Run what is due once, with no model: a `tick_summary` shape (F50)."""


class Interface(NamedTuple):
    protocol: type
    built_by: str


INTERFACES: Dict[str, Interface] = {
    "host": Interface(Host, "F02 and F57"),
    "store_connector": Interface(StoreConnector, "F04"),
    "records": Interface(Records, "F04"),
    "command_log": Interface(CommandLog, "F04"),
    "emitter": Interface(Emitter, "F04"),
    "job_queue": Interface(JobQueue, "F04"),
    "leases": Interface(Leases, "F04"),
    "authority": Interface(Authority, "F03"),
    "approvals": Interface(Approvals, "F53"),
    "access": Interface(Access, "F02"),
    "models": Interface(Models, "F05"),
    "intake": Interface(Intake, "F06"),
    "playbooks": Interface(Playbooks, "F10"),
    "stage_reporter": Interface(StageReporter, "K03"),
    "work_orders": Interface(WorkOrders, "K06"),
    "dispatcher": Interface(Dispatcher, "F09"),
    "full_funnel_gate": Interface(FullFunnelGate, "F08"),
    "routes": Interface(Routes, "F21"),
    "history": Interface(History, "F39"),
    "chooser": Interface(Chooser, "F43"),
    "tracking_plan": Interface(TrackingPlan, "F33"),
    "creative_mix": Interface(CreativeMix, "F17"),
    "suppression": Interface(Suppression, "F20"),
    "outcomes": Interface(Outcomes, "F36"),
    "reconciliation": Interface(Reconciliation, "F37"),
    "metrics": Interface(Metrics, "F38"),
    "experiments": Interface(Experiments, "F40"),
    "decisions": Interface(Decisions, "F44"),
    "learning_ledger": Interface(LearningLedger, "D15"),
    "recommendations": Interface(Recommendations, "F41"),
    "recovery": Interface(Recovery, "F46"),
    "reports": Interface(Reports, "F48"),
    "scheduler": Interface(Scheduler, "F50"),
    # One adapter for each outside skill, and the modules that only carry out actions.
    "skill71": Interface(Module, "F22"),
    "skill06": Interface(Module, "F25"),
    "skill44": Interface(Module, "F26"),
    "skill48_selection": Interface(Module, "F11"),
    "skill48_creative": Interface(Module, "F12"),
    "skill49": Interface(Module, "F23"),
    "skill38": Interface(Module, "F28"),
    "graphics": Interface(Module, "F13"),
    "media": Interface(Module, "F14"),
    "plai": Interface(Module, "F16"),
    "forms": Interface(Module, "F24"),
    "form_builder": Interface(Module, "F27"),
    "full_funnel": Interface(Module, "F08"),
    "split": Interface(Module, "F42"),
    "report_delivery": Interface(Module, "F49"),
}


class Question(NamedTuple):
    """A method that reads stored facts: what the contract test asks and what comes back."""
    args: Tuple[Any, ...]  # after the client id
    returns: str           # a contract name or a shape name; 'kind:<name>' is a stored_record of that kind
    many: bool = False


PERIOD = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
QUESTIONS: Dict[str, Dict[str, Question]] = {
    "access": {"binding": Question(("binding-a",), "binding"), "report": Question(("binding-a",), "access_report"),
               "run_view": Question(("run-a",), "run_view")},
    "intake": {"offer": Question(("run-a",), "kind:offer")},
    "playbooks": {"rules": Question(("run-a",), "playbook_rules")},
    "full_funnel_gate": {"may_start": Question(("run-a", "P5"), "gate_answer")},
    "history": {"page_revision": Question(("run-a", "run-a:solo:A"), "kind:page_revision"),
                "undo_points": Question(("run-a", "run-a:solo:A"), "kind:page_revision", True)},
    "tracking_plan": {"tags": Question(("run-a", "solo"), "tracking_tags")},
    "creative_mix": {"allowed": Question(("run-a", "promise-1"), "combination", True)},
    "suppression": {"check": Question(("contact-1", "follow_up"), "suppression")},
    "metrics": {"figures": Question(("run-a", PERIOD), "figure", True)},
    "experiments": {"active_test": Question(("run-a", "solo"), "experiment")},
    "recommendations": {"next_change": Question(("run-a",), "kind:recommendation")},
    "recovery": {"open_alerts": Question(("run-a",), "kind:alert", True), "run_checks": Question(("run-a",), "kind:alert", True)},
    "reports": {"compose": Question((PERIOD,), "report")},
    "scheduler": {"tick": Question((), "tick_summary")},
}
