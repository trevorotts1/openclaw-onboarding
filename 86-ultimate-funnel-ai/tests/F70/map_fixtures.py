"""Fixtures for F70: stand-in store/host, saved F63 quiz, F23 page set, F21 destination, F61 plan,
F27 form copies and page revisions, at most a few hundred lines of made-up data. No network, no
browser, no credential and no real home folder is used."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from ufa.adapters.skill49 import steps as step_rules  # noqa: E402
from ufa.core.contracts import records, tables, validate  # noqa: E402
from ufa.core.contracts.interfaces import Conflict  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.journeys.quiz import rules as quiz_rules  # noqa: E402
from ufa.studio.map import FunnelMap  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION = "client-a", "run-a", "workspace-a", "location-a"
NOW = "2026-12-22T14:30:00Z"
APP = {"door": "app", "ref": "studio:chat_demo_1"}
OWNER = {"kind": "owner", "id": "owner-1"}

ID = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
LINE = r"^[^\r\n]{1,300}$"
HTTPS = r"^https://[A-Za-z0-9.-]+(:[0-9]+)?([/?#][^\s]*)?$"

_MAP = {
    "type": "object", "additionalProperties": False, "required": ["target", "boxes", "connections"],
    "properties": {
        "target": {"type": "object", "additionalProperties": False, "required": ["target_kind", "target_id"],
                   "properties": {"target_kind": {"enum": ["quiz", "page_set", "campaign"]},
                                  "target_id": {"type": "string", "pattern": ID}}},
        "boxes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["box_id", "box_number", "box_name", "picture_ref", "state"],
            "properties": {"box_id": {"type": "string", "pattern": ID},
                           "box_number": {"type": "integer", "minimum": 1},
                           "box_name": {"type": "string", "pattern": LINE},
                           "picture_ref": {"anyOf": [{"type": "string", "pattern": ID}, {"type": "null"}]},
                           "state": {"type": "string", "pattern": LINE}}}},
        "connections": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["from_box_id", "to_box_id", "label"],
            "properties": {"from_box_id": {"type": "string", "pattern": ID},
                           "to_box_id": {"type": "string", "pattern": ID},
                           "label": {"type": "string", "pattern": LINE}}}},
    },
}
_LINKS = {
    "type": "object", "additionalProperties": False, "required": ["lines"],
    "properties": {"lines": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["ad_set_id", "audience_tag", "link"],
        "properties": {"ad_set_id": {"type": "string", "pattern": ID},
                       "audience_tag": {"type": "string", "pattern": LINE},
                       "link": {"type": "string", "pattern": HTTPS}}}}},
}


def check_map(payload):
    """The F64 `map` payload of docs/CONTRACT.md and cards.ts, field for field."""
    found = validate.problems(payload, _MAP, "F64")
    ids = [box.get("box_id") for box in payload.get("boxes") or [] if isinstance(box, dict)]
    if len(set(ids)) != len(ids):
        found.append(validate.Problem("boxes", "repeated", "box ids are unique"))
    for connection in payload.get("connections") or []:
        if isinstance(connection, dict) and (connection.get("from_box_id") not in ids or connection.get("to_box_id") not in ids):
            found.append(validate.Problem("connections", "not_allowed", "every connection joins two boxes of this map"))
            break
    if found:
        raise records.ContractError("map", found)
    return payload


def check_links(payload):
    """The F64 `links` payload of docs/CONTRACT.md and cards.ts, field for field."""
    found = validate.problems(payload, _LINKS, "F64")
    ids = [row.get("ad_set_id") for row in payload.get("lines") or [] if isinstance(row, dict)]
    if len(set(ids)) != len(ids):
        found.append(validate.Problem("lines", "repeated", "each ad set is listed once"))
    if found:
        raise records.ContractError("links", found)
    return payload


class QuietHost(OpenClawHostStandIn):
    """A host that fails the test if anything asks for a model, a child, a worker or a message."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class StudioStore(StoreStandIn):
    """StoreStandIn that checks F70's two app read cards against F64's map and links shapes and keeps them
    beside phase one's events (the pattern F69 and F71 use for their app cards)."""

    APP_CARD_KINDS = ("map", "links")
    REQUIRED = ("schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                "next_actions")

    def __init__(self, **more):
        super().__init__(**more)
        self.app_cards = []

    def emit(self, event):
        if event.get("event_type") == "card" and event.get("card_kind") in self.APP_CARD_KINDS:
            for field in self.REQUIRED:
                if field not in event:
                    raise records.ContractError("card_event", [validate.Problem(field, "missing", "is required")])
            if event["state"] != "done" or event["event_type"] != "card":
                raise records.ContractError("card_event", [validate.Problem("state", "not_allowed", "not a done card")])
            (check_map if event["card_kind"] == "map" else check_links)(event["content"])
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
        mine = [copy.deepcopy(event) for event in self.app_cards
                if (event["client_id"], event["run_id"]) == (client_id, run_id)]
        return base + mine


class World:
    def __init__(self, case=None, *, plain=False):
        self.folder = tempfile.mkdtemp(prefix="f70-")
        if case is not None:
            case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock) if plain else StudioStore(host=self.host, now=self.clock)
        self.mapper = FunnelMap(self.store, now=self.clock)

    def handle(self, command):
        return self.mapper.handle(command)

    def cards(self, kind=None):
        return [event for event in self.store.events(CLIENT, RUN)
                if event["event_type"] == "card" and (kind is None or event["card_kind"] == kind)]


def make_command(action, inputs, *, target=None, client_id=CLIENT, run_id=RUN, command_id="command-1",
                 request_key="request-1", source_channel="chat", origin=None, expected_revision=0):
    fields = dict(client_id=client_id, workspace_id=WORKSPACE, location_id=LOCATION, run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal=dict(OWNER), binding_id="binding-a", action=action,
                  target=copy.deepcopy(target or {"kind": "campaign", "id": run_id}),
                  expected_revision=expected_revision, inputs=copy.deepcopy(inputs), approval_refs=[])
    if origin is not None:
        fields["origin"] = copy.deepcopy(origin)
    return records.new("command", **fields)


def map_command(kind, target_id, *, target_kind=None, **more):
    target = {"target_kind": kind, "target_id": target_id}
    command_target = {"kind": target_kind or {"quiz": "quiz", "page_set": "funnel", "campaign": "campaign"}[kind],
                      "id": target_id}
    return make_command("map.read", {"target": target}, target=command_target, **more)


def example(kind, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][kind]), **changes}


def shape(kind, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][kind]), **changes}


# ---- page revisions, destination, plan, creatives, forms -------------------------------------------------
def add_page_revision(world, page_key, *, version="A", revision=1, pictures=None, page_kind="opt_in",
                      form_id=None, needs_look=False, client_id=CLIENT, run_id=RUN):
    body = shape("page_revision", page_key=page_key, version=version, page_kind=page_kind,
                 pictures=copy.deepcopy(pictures if pictures is not None else []),
                 html_file=f"{page_key}/{version}/r{revision}.html",
                 paste_ready_file=f"{page_key}/{version}/r{revision}-paste.html",
                 form_id=form_id, needs_look=needs_look)
    record = records.new("stored_record", client_id=client_id, workspace_id=WORKSPACE, location_id=LOCATION,
                         run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                         revision=revision, body=body)
    return world.store.put("page_revision", record)


def two_pictures(page_key, version="A", revision=1):
    return [{"view": "phone", "file": f"{page_key}/{version}/r{revision}-390.png"},
            {"view": "desktop", "file": f"{page_key}/{version}/r{revision}-1440.png"}]


QUIZ_QUESTIONS = [
    {"question": "Which sounds most like you?", "options": [
        {"label": "I work alone", "tag": "solo"},
        {"label": "I make videos", "tag": "creators"}]},
    {"question": "What do you need most right now?", "options": [
        {"label": "A simpler plan", "tag": "solo"},
        {"label": "More visibility", "tag": "creators"}]},
    {"question": "How soon do you want to start?", "required": False, "options": [
        {"label": "This week", "tag": "creators"},
        {"label": "When I am ready", "tag": "solo"}]},
]


def quiz_record(questions=None, *, run_id=RUN, record_id=None):
    """A stored quiz draft exactly as F63's own rules build its body."""
    plan = {
        "audiences": [
            {"tag": "solo", "page_key": "solo", "name": "Solo founders", "page_address": "https://www.example.com/solo"},
            {"tag": "creators", "page_key": "creators", "name": "Creators",
             "page_address": "https://www.example.com/creators"},
        ],
        "default_page": {"page_key": "main", "address": "https://www.example.com/"},
        "destination": {"approved_tags": ["solo", "creators"], "default_page_key": "main"},
    }
    links_info = quiz_rules.build_links(plan)
    normalized, problems = quiz_rules.question_problems(copy.deepcopy(questions or QUIZ_QUESTIONS), links_info["order"])
    if problems:
        raise AssertionError("the quiz fixture questions are refused: " + "; ".join(problems))
    table = quiz_rules.data_table(normalized, links_info)
    paths = quiz_rules.path_table(normalized, table)
    body = {
        "schema_version": records.SCHEMA_VERSION, "page_key": quiz_rules.QUIZ_PAGE_KEY, "version": quiz_rules.VERSION,
        "title": "Which page is right for you?", "intro": None, "questions": normalized,
        "tie_rule": quiz_rules.TIE_RULE, "default_key": quiz_rules.DEFAULT_KEY, "audiences": links_info["audiences"],
        "default": links_info["default"], "result_links": links_info["links"], "answer_table": table,
        "answer_paths": paths, "path_count": len(paths), "offered": True,
    }
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=run_id, kind="quiz", record_id=record_id or f"{run_id}:quiz", revision=1, body=body)


def quiz_world(case=None, *, pictures=True):
    world = World(case)
    stored = world.store.put("quiz", quiz_record())
    if pictures:
        add_page_revision(world, "solo", pictures=two_pictures("solo"))
    return world, stored


# ---- F21 Destination and F61 page plan for a campaign ----------------------------------------------------
DESTINATION_ID = "run-a:destination"


def destination_record(*, with_ad_groups=True, solo_address="https://www.example.com/solo", run_id=RUN,
                       destination_id=None):
    record = example("destination", client_id=CLIENT, run_id=run_id, workspace_id=WORKSPACE,
                     location_id=LOCATION, destination_id=destination_id or DESTINATION_ID,
                     promise_id="promise-1", target={"kind": "page", "ref": "page-main"}, link_version=1,
                     source_precision="ad_set",
                     approved_default={"target": {"kind": "page", "ref": "page-main"}, "approval_id": None},
                     approved_tags=["solo", "creators"], default_page_key="main")
    solo_rules = {"audience_tag": "solo"}
    creators_rules = {"audience_tag": "creators"}
    if with_ad_groups:
        solo_rules["ad_group"] = ["adset-solo"]
        creators_rules["ad_group"] = ["adset-creators", "adset-creators-2"]
    record["pages"] = [
        {"page_key": "main", "address": "https://www.example.com/", "rules": {}, "state": "published",
         "versions": [{"version": "A", "revision": 1, "page_id": "page-main"}]},
        {"page_key": "solo", "address": solo_address, "rules": solo_rules, "state": "published",
         "versions": [{"version": "A", "revision": 1, "page_id": "page-solo-a"},
                      {"version": "B", "revision": 1, "page_id": "page-solo-b"}]},
        {"page_key": "creators", "address": "https://www.example.com/creators", "rules": creators_rules,
         "state": "draft", "versions": [{"version": "A", "revision": 1, "page_id": None}]},
    ]
    return records.new("destination", **record)


def page_plan_record(*, run_id=RUN, destination_id=None):
    destination_id = destination_id or DESTINATION_ID
    audiences, tagged_links, links = [], [], []
    for tag, page_key, name in (("solo", "solo", "Solo founders"), ("creators", "creators", "Creators")):
        address = f"https://www.example.com/{page_key}"
        audiences.append({
            "tag": tag, "page_key": page_key, "name": name, "angle": f"angle for {name}",
            "page_address": address, "page_revisions": {"A": {"record_id": f"{run_id}:{page_key}:A", "revision": 1},
                                                         "B": {"record_id": f"{run_id}:{page_key}:B", "revision": 1}},
            "question_link": f"{address}?aud={tag}&pick=1",
        })
        for place in ("meta", "google_search", "youtube", "tiktok", "email", "text"):
            simple = f"{address}?aud={tag}"
            tagged = f"{simple}&visit_ref=visit:{tag}:angle"
            links.append({"page_key": page_key, "audience_tag": tag, "place": place, "address": simple})
            tagged_links.append({"page_key": page_key, "audience_tag": tag, "place": place, "address": tagged,
                                 "labels": [], "labels_left_off": []})
    body = {
        "schema_version": "1.0", "run_id": run_id, "promise_id": "promise-1", "offer_revision": 1,
        "page_kind": "opt_in", "visitor_temperature": "cold",
        "default_page": {"page_key": "main", "address": "https://www.example.com/",
                         "page_revision": {"record_id": f"{run_id}:main:A", "revision": 1}},
        "audiences": audiences,
        "destination": {"destination_id": destination_id, "revision": 1, "approved_tags": ["solo", "creators"],
                        "default_page_key": "main"},
        "links": links, "tagged_links": tagged_links,
        "question": {"for_page_key": "main", "question": "Which sounds most like you?", "choices": []},
        "set_up_steps": [],
    }
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=run_id, kind="page_plan", record_id=f"{run_id}:page-plan", revision=1, body=body)


def creative_record(*, creative_id="creative-1", headline="Your book, outlined tonight", image=True, run_id=RUN):
    record = example("creative", client_id=CLIENT, run_id=run_id, workspace_id=WORKSPACE, location_id=LOCATION,
                     creative_id=creative_id, headline=headline,
                     image={"media_id": "media-1", "file": "pictures/ad-1.png", "sha256": "0" * 64,
                            "address": "https://media.example.com/ad-1.png"} if image else None,
                     destination_ids=[DESTINATION_ID])
    return records.new("creative", **record)


def add_form_copy(world, page_key, version="A", form_id=None, run_id=RUN):
    form_id = form_id or f"form-{page_key}-{version.lower()}"
    record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                         run_id=run_id, kind="form_copy", record_id=f"{run_id}:{page_key}:{version}", revision=1,
                         body={"form_id": form_id, "page_key": page_key, "version": version,
                               "version_tag": f"ufa-{page_key}-{version.lower()}"})
    world.store.put("form_copy", record)
    return record


def campaign_world(case=None, *, with_ad_groups=True, with_plan=True, solo_address="https://www.example.com/solo",
                   plain=False):
    world = World(case, plain=plain)
    destination = destination_record(with_ad_groups=with_ad_groups, solo_address=solo_address)
    world.store.put("destination", destination)
    if with_plan:
        world.store.put("page_plan", page_plan_record())
    world.store.put("creative", creative_record())
    add_page_revision(world, "main", pictures=two_pictures("main"))
    add_page_revision(world, "solo", version="A", pictures=two_pictures("solo"))
    add_page_revision(world, "solo", version="B", pictures=two_pictures("solo", "B"))
    add_page_revision(world, "creators", pictures=[], form_id="form-creators-a")
    add_form_copy(world, "solo", "A")
    add_form_copy(world, "solo", "B")
    add_form_copy(world, "creators", "A")
    add_page_revision(world, "ty-1", page_kind="thank_you", pictures=two_pictures("ty-1"))
    return world, destination


# ---- F23 page set ----------------------------------------------------------------------------------------
PAGE_SET_STEPS = ["main", "checkout", "upsell", "downsell", "thank_you"]


def page_set_record(*, set_key="class", steps=None, run_id=RUN, look_status="passed"):
    steps = list(steps or PAGE_SET_STEPS)
    rows = [{"step": step, "page_key": step_rules.page_key_for(set_key, step), "page_type": step,
             "page_role": step, "revision": 1, "look_status": look_status} for step in steps]
    body = {"set_key": set_key, "style": "signature", "offer_revision": 1, "steps": rows,
            "finished": look_status == "passed", "stopped": False, "prior_release": None, "sale_evidence": {}}
    return records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=run_id, kind="page_set", record_id=f"{run_id}:{set_key}", revision=1, body=body)


def page_set_world(case=None, *, set_key="class", steps=None):
    world = World(case)
    stored = world.store.put("page_set", page_set_record(set_key=set_key, steps=steps))
    keys = [step_rules.page_key_for(set_key, step) for step in (steps or PAGE_SET_STEPS)]
    for page_key in keys:
        pictures = [] if "upsell" in page_key else two_pictures(page_key)
        add_page_revision(world, page_key, pictures=pictures)
    return world, stored, keys


def snapshot_records(world):
    """Every stored record in the kinds F70 reads; events are kept apart."""
    kinds = ("quiz", "page_set", "destination", "page_plan", "page_revision", "form_copy", "creative",
             "campaign")
    return {kind: copy.deepcopy(world.store.find(CLIENT, kind)) for kind in kinds}
