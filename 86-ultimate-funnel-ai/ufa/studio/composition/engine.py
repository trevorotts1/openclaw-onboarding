"""F92 — the composition root for the app's engine commands.

One place wires F67 to F72 and F106 behind F66's registry, on the real store and the real handlers:

    from ufa.studio.composition import compose, dispatcher_for, parse_header_line
    engine = compose(host)                # real Store, Dispatcher, Approvals, Authority, Access, Skill71, Media
    result = engine.dispatcher.submit(command)   # chat, the command line and a queued action end here
    engine.dispatcher                    # every app command is on Dispatcher.no_model_commands()

Putting it together starts nothing: no job, no schedule, no message, no child process and no provider call.
When phase one's own composition (`ufa.campaign.composition.Engine`, F60) is present, `compose` builds that
engine and attaches the studio modules to its dispatcher; on this base, where F60 is not folded yet, the small
StudioEngine below builds the same real modules for the app and mirrors phase one's `campaign.start`, which
F92's stand-in agent turn uses when the header says "no campaign yet". No phase-one module is edited.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ufa.adapters.access.access import Access
from ufa.adapters.approvals import Approvals
from ufa.adapters.media.library import Media
from ufa.adapters.models import ModelRoutes
from ufa.adapters.skill71 import Skill71Adapter
from ufa.campaign.commands import Dispatcher
from ufa.campaign.commands import events as command_events
from ufa.campaign.stages.reporter import StageReporter
from ufa.campaign.workorders.work_orders import WorkOrders
from ufa.core.authority import Authority
from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal
from ufa.core.store import Store
from ufa.measurement.records import OutcomeLedger
from ufa.releases.history import History
from ufa.studio import registry as studio_registry
from ufa.studio.blocks import Blocks
from ufa.studio.design_import import DesignImport
from ufa.studio.history import PageHistory
from ufa.studio.map import FunnelMap
from ufa.studio.quizview import QuizView
from ufa.studio.style import PageStyler
from ufa.studio.tiles import DashboardTiles

from .header import origin_from_header, parse_header_line, render_header_line

try:  # F60's composition is folded only when its branch is in; use it the moment it is there.
    from ufa.campaign.composition import Engine as _PhaseOneEngine
except ModuleNotFoundError as why:  # only this module's absence is expected on the base
    if why.name != "ufa.campaign.composition":
        raise
    _PhaseOneEngine = None

# F64's app-command shape gives campaign.stop a run_id input; F09's own stop handler reads command.run_id.
STOP_INPUTS = {"type": "object", "additionalProperties": False, "required": [],
               "properties": {"run_id": {"$ref": "common.json#/$defs/id"}}}
START_INPUTS = {"type": "object", "additionalProperties": False, "required": ["goal"], "properties": {
    "goal": {"$ref": "common.json#/$defs/line"},
    "offer_name": {"$ref": "common.json#/$defs/line"},
    "visitor_temperature": {"$ref": "common.json#/$defs/visitor_temperature"},
    "working_mode": {"$ref": "common.json#/$defs/working_mode"}}}


def _utcnow():
    return datetime.now(timezone.utc)


class _HistorySeat:
    """F39's real History behind the dispatcher's table module seat.

    History's own ACTIONS tuple is F39's command list; F66's studio registry would read it as a second set
    of studio commands and refuse the duplicate names. The seat keeps the module name and the real handler.
    """

    module = "history"

    def __init__(self, history):
        self.handle = history.handle


def _fit_app_contract(dispatcher):
    """The two small contract seams the app's commands need from phase one's own actions handler."""
    # F64 marks campaign.stop needs_model false; F09's own actions handler registers it without the flag.
    if "campaign.stop" in dispatcher._inputs:
        dispatcher._inputs["campaign.stop"] = STOP_INPUTS
        if "campaign.stop" not in dispatcher._no_model:
            dispatcher._no_model.append("campaign.stop")


def attach_studio(engine, *, skill71=None, media=None, figma=None, reconciliation=None):
    """Register F67 to F72 and F106 on the engine's dispatcher, on the engine's own store and neighbours."""
    if getattr(engine, "studio_modules", None):
        return engine
    store, host, now = engine.store, engine.host, engine.now
    skill71 = skill71 if skill71 is not None else getattr(engine, "skill71", None)
    media = media if media is not None else getattr(engine, "media", None)
    outcomes = getattr(engine, "outcomes", None) or OutcomeLedger(store)
    reconciliation = reconciliation if reconciliation is not None else getattr(engine, "reconciliation", None)
    modules = (
        Blocks(store, host, now, skill71=skill71),
        PageStyler(store, host, now, skill71=skill71),
        PageHistory(store, host, now),
        FunnelMap(store, now),
        DashboardTiles(outcomes, reconciliation, store=store, now=now),
        QuizView(store, host, now),
        DesignImport(store, host, now, media=media, figma=figma),
    )
    studio_registry.register_all(engine.dispatcher, modules)
    _fit_app_contract(engine.dispatcher)
    engine.studio_modules = modules
    (engine.blocks, engine.style, engine.page_history, engine.funnel_map,
     engine.tiles, engine.quizview, engine.design_import) = modules
    return engine


class StudioEngine:
    """The app's engine on the base where F60 is not folded: the real Store and the real modules it needs.

    Putting it together starts nothing. Skill 71's child scripts are only run when a command asks for a page
    check; a host stand-in in tests answers them offline, as tests/F22's rig does.
    """

    def __init__(self, host, *, now=None, store=None, skill71=None, media=None, figma=None,
                 reconciliation=None, local_only=False, access=None):
        self.host = host
        self.now = now or _utcnow
        self.stage_reporter = StageReporter()
        self.store = store or Store(host=host, now=self.now, stage_reporter=self.stage_reporter)
        self.approvals = Approvals(host, self.store, now=self.now)
        self.authority = Authority(self.approvals, self.store, self.now)
        self.access = access if access is not None else Access(self.store, host=host, now=self.now)
        self.models = ModelRoutes(host, local_only=local_only)
        self.work_orders = WorkOrders(self.store, stage_reporter=self.stage_reporter, now=self.now, host=host)
        self.skill71 = skill71 if skill71 is not None else Skill71Adapter(host, self.store, now=self.now)
        self.history = History(self.store, host, self.now, skill71=self.skill71)
        self.media = media if media is not None else Media(host=host, store=self.store, access=self.access,
                                                           models=self.models, now=self.now)
        self.outcomes = OutcomeLedger(self.store)
        self.reconciliation = reconciliation
        self.dispatcher = Dispatcher(self.store, self.now, host=host, access=self.access, authority=self.authority,
                                     work_orders=self.work_orders, modules=(self.approvals, _HistorySeat(self.history)))
        self.dispatcher.register("campaign.start", START_INPUTS, self._start_campaign)
        attach_studio(self, skill71=self.skill71, media=self.media, figma=figma, reconciliation=reconciliation)

    def _start_campaign(self, command):
        """Phase one's campaign-start command, mirrored from F60's own actions for the stand-in agent turn."""
        client_id, inputs = command["client_id"], command["inputs"]
        at = records.time_text(self.now())
        if command["target"] != {"kind": "campaign", "id": command["run_id"]}:
            raise Refusal("a new campaign is named by its own run")
        binding = self.access.binding(client_id, command["binding_id"])
        if not binding or any(binding[name] != command[name] for name in ("workspace_id", "location_id")):
            return records.result_for(command, "refused", "This client's one account is not connected yet, so nothing was started.",
                                      at, failure_code="missing_prerequisite",
                                      recovery_action="Connect this client's account first.")
        origin = command.get("origin")
        with self.store.transaction(client_id):
            self.store.put("campaign", records.new(
                "campaign", **{name: command[name] for name in records.SCOPE}, revision=1, offer_revision=1,
                build_state="draft", provider_delivery_state="absent", experiment_state="none",
                **{"working_mode": "do_it_for_me", **inputs}, **({"origin": origin} if origin else {})))
            self.store.emit(command_events.build("step_event", command, at, origin, command["command_id"],
                                                 event_type="step", step="campaign.start", state="done",
                                                 line=command_events.line("Your campaign has started.")))
        return records.result_for(command, "done", command_events.line("Your campaign has started."), at,
                                  details={"run_id": command["run_id"]},
                                  object_refs=[{"kind": "campaign", "id": command["run_id"], "revision": 1}],
                                  observed_version=1)


def compose(host=None, **given):
    """The wired engine for the app, on the real store. Starts nothing."""
    studio_given = {key: given.pop(key) for key in ("skill71", "media", "figma", "reconciliation") if key in given}
    if host is None:
        from ufa.adapters.access.host import OpenClawHost
        host = OpenClawHost()
    if _PhaseOneEngine is not None:
        return attach_studio(_PhaseOneEngine(host, **given), **studio_given)
    return StudioEngine(host, **given, **studio_given)


def dispatcher_for(client_id=None, host=None, **given):
    """The one dispatcher every door ends at; `client_id` is accepted for F09's pending-commands compose hook."""
    return compose(host, **given).dispatcher


__all__ = ["START_INPUTS", "STOP_INPUTS", "StudioEngine", "attach_studio", "compose", "dispatcher_for",
           "origin_from_header", "parse_header_line", "render_header_line"]
