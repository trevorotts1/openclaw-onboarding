"""Every real module of the engine, built once, on one store and one host."""
from __future__ import annotations

import inspect
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace

from ufa.adapters.access.access import Access
from ufa.adapters.approvals import Approvals
from ufa.adapters.forms import Forms
from ufa.adapters.graphics import Graphics
from ufa.adapters.media.library import Media
from ufa.adapters.models import ModelRoutes
from ufa.adapters.plai.video import placement
from ufa.adapters.skill06 import Skill06
from ufa.adapters.skill44 import Skill44Adapter
from ufa.adapters.skill48.creative_records import Skill48Creative
from ufa.adapters.skill49 import Skill49Adapter
from ufa.adapters.skill71 import Skill71Adapter
from ufa.campaign.audiences import Suppression
from ufa.campaign.commands import Dispatcher
from ufa.campaign.creative_matrix import CreativeMix, ad_tests, combinations
from ufa.campaign.explain import OwnerExperience
from ufa.campaign.handoffs.module import FullFunnel, FullFunnelGate
from ufa.campaign.move import Move
from ufa.campaign.intake.intake import Intake
from ufa.campaign.personas import Personas
from ufa.campaign.playbooks import Playbooks
from ufa.campaign.routes.module import Routes
from ufa.campaign.stages.reporter import StageReporter
from ufa.campaign.workorders.work_orders import WorkOrders
from ufa.core.authority import Authority
from ufa.core.store import Store
from ufa.doors.cloud import CloudDoor
from ufa.experiments.assignment import numbers
from ufa.experiments.assignment.assignment import FollowUpAssignment
from ufa.experiments.assignment.chooser import Chooser
from ufa.experiments.evaluate.decision import DecisionCalculator
from ufa.experiments.finish import Finish
from ufa.experiments.native_split import Split
from ufa.experiments.plan import Experiments
from ufa.installation.bindings import SnapshotBindings
from ufa.journeys.conversation.skill38 import Skill38
from ufa.journeys.events import appointment, registration, reminders
from ufa.journeys.events import workflows as event_workflows
from ufa.journeys.forms import proofs, restrictions
from ufa.journeys.forms import workflows as form_workflows
from ufa.journeys.forms.form_builder import FormBuilder
from ufa.journeys.payments import delivery
from ufa.journeys.payments import ledger as payment_ledger
from ufa.journeys.payments import workflows as payment_workflows
from ufa.journeys.quiz.module import Quiz
from ufa.measurement import channels
from ufa.measurement.gtm import plans as tracking_setup
from ufa.measurement.gtm.tracking_plan import TrackingPlan
from ufa.measurement.meta import MetaCapi
from ufa.measurement.records import OutcomeLedger
from ufa.releases.history import History
from ufa.releases.restore.recovery import Recovery
from ufa.reports.delivery import ReportDelivery

from .joins import AudienceMetrics, Counting, DailyImport, Learning, LiveRecommendations, Reports, Sources
from .looks import Skill71WithStoredLook
from .own_actions import OwnActions, OwnersPicks
from .search_ads import AdsDoor


def _now():
    return datetime.now(timezone.utc)


def _ready(*modules, store, **given):
    """The public functions of these modules with the engine's own store, clock and neighbours filled in."""
    found = {}
    for module in modules:
        for name, function in vars(module).items():
            if inspect.isfunction(function) and function.__module__ == module.__name__ and not name.startswith("_"):
                asked = list(inspect.signature(function).parameters)
                first = (store,) if asked[:1] == ["store"] else ()
                found[name] = partial(function, *first, **{key: value for key, value in given.items() if key in asked})
    return SimpleNamespace(**found)


class Engine:
    """One engine. Each attribute is one released module; `dispatcher` is the way in for every command.

    What only a machine or an account can give is handed in, and left out it stays switched off:
    `plai` and `plai_browser` (a PLAi connection the owner has proven, F16), `page_fetch` (reads one web
    page for F06), `page_read` (one address read back live for F25, F45 and F46), `report_channel` (F49),
    `tracking_reader` (F46), `conversation_rules` (F28). The daily import counts the Convert & Flow records a
    host hands over with `convert_and_flow_records(client_id, run_id, period)`; a host without it hands over nothing.

    A machine that works alone brings its own yes, dispatcher and account reader: `approvals` and `access`
    (objects, made on the `store` that is handed in with them) and `dispatcher_class`. The one given is the
    one every part here uses."""

    def __init__(self, host, *, now=_now, store=None, plai=None, plai_browser=None, page_fetch=None, page_read=None,
                 report_channel=None, tracking_reader=None, conversation_rules=None, local_only=False,
                 approvals=None, dispatcher_class=None, access=None):
        self.host, self.now = host, now
        self.stage_reporter = StageReporter()
        self.store = store = store or Store(host=host, now=now, stage_reporter=self.stage_reporter)
        self.approvals = approvals or Approvals(host, store, now=now)
        self.authority = Authority(self.approvals, store, now)
        self.access = access or Access(store, host=host, now=now)
        self.models = ModelRoutes(host, local_only=local_only)

        # the campaign
        self.intake = Intake(store, host, now=now, fetch=page_fetch)
        self.playbooks = Playbooks(self.intake)
        self.work_orders = WorkOrders(store, stage_reporter=self.stage_reporter, now=now, host=host)
        self.full_funnel = FullFunnel(store, self.work_orders, host=host, intake=self.intake, now=now)
        self.full_funnel_gate = FullFunnelGate(store, now=now)
        self.routes = Routes(store, now=now)
        self.creative_mix = CreativeMix(store)

        # the outside skills
        self.skill71 = Skill71WithStoredLook(Skill71Adapter(host, store, now=now), store, self.routes, now)
        self.skill06 = Skill06(host, store, self.approvals, self.authority, self.skill71, now=now)
        self.skill44 = Skill44Adapter(host=host, store=store, authority=self.authority, work_orders=self.work_orders,
                                      full_funnel_gate=self.full_funnel_gate, now=now)
        self.skill48_selection = OwnersPicks(self, host=host, intake=self.intake, playbooks=self.playbooks,
                                             authority=self.authority, now=now)
        self.skill48_creative = Skill48Creative(host, store, now)
        self.skill49 = Skill49Adapter(host, store, full_funnel_gate=self.full_funnel_gate, routes=self.routes, now=now)
        self.skill38 = Skill38(host=host, store=store, routes=self.routes, conversation_rules=conversation_rules, now=now)
        self.graphics = Graphics(host=host, store=store, authority=self.authority, now=now)
        self.media = Media(host=host, store=store, access=self.access, models=self.models, now=now)
        self.forms = Forms(host=host, authority=self.authority, access=self.access, intake=self.intake, now=now)
        self.form_builder = FormBuilder(host=host, store=store, skill06=self.skill06, now=now)
        self.ads = AdsDoor(host=host, authority=self.authority, approvals=self.approvals, access=self.access,
                           routes=self.routes, store=store, mcp=plai, browser=plai_browser, now=now)
        self.video_ads = placement

        # numbers
        self.outcomes = OutcomeLedger(store)
        self.meta = MetaCapi(store=store, outcomes=self.outcomes, authority=self.authority, now=now)
        self.reconciliation = Sources(store, self.outcomes, self.meta, now)
        self.metrics = AudienceMetrics(self.outcomes, self.reconciliation, store=store, now=now)
        self.tracking_plan = TrackingPlan(store)
        self.tracking_setup, self.channels = tracking_setup, channels
        self.suppression = Suppression(self.playbooks, self.authority, store=store, now=now, routes=self.routes)

        # pages, tests and undo
        self.history = History(store, host, now, skill71=self.skill71)
        self.learning_ledger = Learning(host, store)
        self.experiments = Experiments(store, self.history, self.playbooks, self.outcomes, self.learning_ledger, now)
        self.chooser = Chooser()
        self.split = Split(store, host, now, authority=self.authority, access=self.access, skill06=self.skill06, chooser=self.chooser)
        self.split_numbers = _ready(numbers, store=store)
        self.follow_up_assignment = FollowUpAssignment(self.outcomes, now=now)
        self.decisions = DecisionCalculator(now=now, started_at_of=self.started_at_of)
        self.recovery = Recovery(store, host, authority=self.authority, skill06=self.skill06, history=self.history,
                                 access=self.access, stage_reporter=self.stage_reporter, now=now, http_get=page_read,
                                 tracking_reader=tracking_reader)
        self.finish = Finish(store, host, now, authority=self.authority, history=self.history, skill06=self.skill06,
                             recovery=self.recovery, learning_ledger=self.learning_ledger, http_get=page_read)
        self.skill06.page_read = self.finish.http_get
        self.personas = Personas(store, intake=self.intake, playbooks=self.playbooks, routes=self.routes, skill71=self.skill71,
                                 history=self.history, experiments=self.experiments, learning_ledger=self.learning_ledger,
                                 access=self.access, now=now)
        self.quiz = Quiz(store, host=host, skill06=self.skill06, skill71=self.skill71, now=now)

        # the journeys, and the one place their results are counted
        self.signups = _ready(proofs, restrictions, form_workflows, store=store, now=now)
        self.events = _ready(registration, appointment, reminders, event_workflows, store=store, now=now)
        self.payments = _ready(payment_ledger, delivery, payment_workflows, store=store, now=now, authority=self.authority,
                               skill44=self.skill44, suppression=self.suppression)
        self.ad_tests = _ready(combinations, ad_tests, now=now, store=store)
        self.counting = Counting(store, self.outcomes, self.experiments, self.payments, self.events, now)

        # which side writes each campaign: the reports, the one way in and the clock leave a moved one alone (F116-A2)
        self.move = Move(store, side=getattr(host, "move_side", "box"), now=now)

        # what the owner is told
        self.recommendations = LiveRecommendations(store, metrics=self.metrics, experiments=self.experiments,
                                                   creative_mix=self.creative_mix, now=now)
        self.reports = Reports(store, self.metrics, self.reconciliation, self.recommendations, host, now, self.move)
        self.report_delivery = ReportDelivery(host=host, store=store, authority=self.authority, now=now, channel=report_channel)
        self.snapshot_bindings = SnapshotBindings(host=host, store=store, authority=self.authority, access=self.access, now=now)

        # the one way in, and the clock
        self.dispatcher = (dispatcher_class or Dispatcher)(
            store, now, host=host, access=self.access, authority=self.authority,
            work_orders=self.work_orders, next_step=self._next_step, move=self.move, modules=(
                self.approvals, self.intake, self.full_funnel, self.routes, self.skill71, self.skill06,
                self.skill44, self.skill48_selection, self.skill48_creative, self.skill49, self.skill38,
                self.graphics, self.media, self.forms, self.form_builder, self.ads, self.history,
                self.experiments, self.split, self.recovery, self.report_delivery))
        self.finish.register_with(self.dispatcher)
        self.snapshot_bindings.register(self.dispatcher)
        self.own_actions = OwnActions(self)
        self.own_actions.register(self.dispatcher)
        self.owner = OwnerExperience(store=store, recommendations=self.recommendations, recovery=self.recovery,
                                     dispatcher=self.dispatcher, authority=self.authority, now=now)
        self.scheduler = DailyImport(host=host, store=store, recovery=self.recovery, reconciliation=self.reconciliation,
                                     reports=self.reports, approvals=self.approvals, report_delivery=self.report_delivery, now=now,
                                     counting=self.counting, move=self.move)
        self.door = self.dispatcher.door = CloudDoor(dispatcher=self.dispatcher, access=self.access, host=host,
                                                     scheduler=self.scheduler, now=now, move=self.move)

    def started_at_of(self, experiment):
        """When this test's split started (F42 writes it as the split starts), or None."""
        run = self.store.get(experiment["client_id"], "split_run", f"{experiment['run_id']}:{experiment['experiment_id']}")
        return run["body"].get("started_at") if run else None

    @staticmethod
    def _next_step(command, result, campaign):
        """What an agent does next with nothing guessed: only where the finished step names all it needs."""
        details = result["details"]
        if command["action"] == "ads.choose":
            return {"step": "ads.write", "action": "ads.write", "inputs": {"ad_set_id": details["ad_set_id"]},
                    "doer": "agent", "department": "marketing"}
        if command["action"] == "picture.make" and not details["ready"]:
            return {"step": "pictures.make", "action": "picture.collect", "inputs": {"task_id": details["task_id"]},
                    "doer": "agent", "department": "graphics"}
        return None


def compose(host=None, **given):
    """The wired engine for this machine. With no host named it is the OpenClaw box."""
    if host is None:  # imported here: a pack of another machine leaves its host file out
        from ufa.adapters.access.host import OpenClawHost
        host = OpenClawHost()
    return Engine(host, **given)


def dispatcher_for(client_id):
    """What the pending-commands script runs (F09). Every command names its own client."""
    return compose().dispatcher


def scheduler():
    """What the tick script runs (F50): the scheduler behind the cloud door, which ticks nothing with the app on."""
    return compose().door
