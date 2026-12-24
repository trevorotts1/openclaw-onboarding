"""Shared fixtures for F106: saved Figma responses, a quiet host, F14's media stand-in,
F64's design shape checks, the design-card store stand-in and saved-response Figma stand-ins.

No test here reaches Figma or any network: SavedFigma and FakeHttp answer from
`tests/F106/saved/*.json` and in-memory PNG bytes.
"""
import copy
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins, validate  # noqa: E402
from ufa.adapters.media import quality  # noqa: E402
from ufa.core.contracts.interfaces import Conflict  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.studio.design_import import (  # noqa: E402
    DesignImport, FigmaClient, FigmaError, TOKEN_SETTING, token_from_host,
)

SAVED_DIR = Path(__file__).resolve().parent / "saved"

# A real 1x1 PNG header and body, with a distinct tail per saved picture.
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f"
       b"\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00"
       b"\x00\x00IEND\xaeB`\x82")
FRAME_PNG = PNG + b"frame"
PIC1_PNG = PNG + b"pic1"
# Saved picture 2 is a JPEG on Figma's image-fill link; its node's PNG render is saved in frame_image.json.
PIC2_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"pic2-jpeg"
PIC2_PNG = PNG + b"pic2-render"

FRAME_URL = "https://s3.example.com/frame.png"
PIC1_URL = "https://s3.example.com/pic1.png"
PIC2_URL = "https://s3.example.com/pic2.png"
PIC2_RENDER_URL = "https://s3.example.com/pic2-render.png"
PICTURES = {FRAME_URL: FRAME_PNG, PIC1_URL: PIC1_PNG, PIC2_URL: PIC2_JPEG, PIC2_RENDER_URL: PIC2_PNG}

FRAME_LINK = "https://www.figma.com/design/demoFileKey/Demo-class-file?node-id=1-2&t=abc"
FRAME_LINK_LEGACY = "https://www.figma.com/file/demoFileKey/Demo-class-file?node-id=1-2"
FILE_LINK = "https://www.figma.com/design/demoFileKey/Demo-class-file"
ORIGIN = {"door": "app", "ref": "studio:chat-1"}
EXPECTED_NOT_BROUGHT = ["working_layout", "font_files", "components", "prototype_links", "effects", "hidden_layers"]
APP_CARD_KINDS = ("design",)

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
TIME_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
LINE_PATTERN = r"^[^\r\n]{1,300}$"
_ID = {"type": "string", "pattern": ID_PATTERN}
_LINE = {"type": "string", "pattern": LINE_PATTERN}
_POSITIVE = {"type": "number", "minimum": 0.000001}

# F64's `design` shape of docs/CONTRACT.md and cards.ts, copied field for field.
DESIGN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["campaign_run_id", "picture_ref", "width", "height", "text_layers", "colours",
                 "font_families", "picture_refs", "file_key", "frame_id", "file_version", "not_brought"],
    "properties": {
        "campaign_run_id": _ID,
        "picture_ref": _ID,
        "width": _POSITIVE,
        "height": _POSITIVE,
        "text_layers": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["text", "font_size", "font_weight"],
            "properties": {"text": {"type": "string", "minLength": 1}, "font_size": _POSITIVE,
                           "font_weight": {"type": "integer", "minimum": 100, "maximum": 900}}}},
        "colours": {"type": "array", "items": {"type": "string", "pattern": r"^#[0-9a-fA-F]{6}$"}},
        "font_families": {"type": "array", "items": _LINE},
        "picture_refs": {"type": "array", "items": _ID},
        "file_key": _ID,
        "frame_id": _ID,
        "file_version": _ID,
        "not_brought": {"type": "array", "items": {"enum": EXPECTED_NOT_BROUGHT}},
    },
}


def load_saved():
    """The saved Figma sample responses: no live call, no token, no client detail."""
    return {name: json.loads((SAVED_DIR / f"{name}.json").read_text(encoding="utf-8"))
            for name in ("frame_nodes", "frame_image", "image_fills", "file_top_frames")}


def check_design(payload):
    """The F64 `design` shape of docs/CONTRACT.md and cards.ts, field for field."""
    problems = validate.problems(payload, DESIGN_SCHEMA, "F64")
    for index, layer in enumerate(payload.get("text_layers") or []):
        if isinstance(layer, dict) and isinstance(layer.get("text"), str) and len(layer["text"]) > 2000:
            problems.append(validate.Problem(f"text_layers[{index}].text", "too_long", "must be at most 2000 characters"))
    if problems:
        raise records.ContractError("design", problems)
    return payload


class QuietHost(OpenClawHostStandIn):
    """A host that keeps files and never starts a child, a worker, a model or a message."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class TokenHost(QuietHost):
    """The box host's named settings, without a real home folder."""

    def setting(self, name, default=None):
        value = self._settings.get(name)
        return default if value in (None, "") else value


class FakeMedia:
    """F14's media library stand-in: checks the picture bytes, returns a picture_ref, stores nothing live."""

    module = "media"

    def __init__(self, host, clock, world="works"):
        self.host, self.clock, self.world = host, clock, world
        self.calls = []

    def handle(self, command, *, reference=False):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at = records.time_text(self.clock())
        if command["action"] != "picture.store":
            return records.result_for(command, "refused", "This is not something the media library can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        if self.world == "refuses":
            return records.result_for(command, "failed", "Convert & Flow refused the picture.", at,
                                      failure_code="provider_refused", recovery_action="Read what Convert & Flow says.")
        if self.world == "bad_answer":
            # A stand-in that breaks the media result contract: a done answer with an unusable picture reference.
            return {"state": "done", "message": "Stored.", "details": {
                "picture": {"media_id": "!!bad", "file": "x", "sha256": "x", "address": "x"}}}
        inputs = command["inputs"]
        data = self.host.fetch_file(command["client_id"], command["run_id"], inputs["file"])
        image_problem = quality.png_problem(data)
        if image_problem:
            return records.result_for(command, "refused", f"The picture file {inputs['file']!r} {image_problem}.",
                                      at, failure_code="invalid_input",
                                      recovery_action="Correct the picture's details and send a new request.")
        if hashlib.sha256(data).hexdigest() != inputs["sha256"]:
            return records.result_for(command, "refused", "The picture bytes do not match their digest.", at,
                                      failure_code="check_failed", recovery_action="Hash the picture again.")
        number = len(self.calls)
        picture = {"media_id": f"media-{number}", "file": inputs["file"], "sha256": inputs["sha256"],
                   "address": f"https://media.example.com/media-{number}.png"}
        return records.result_for(command, "done", "Stored the picture in this client's media library.", at,
                                  details={"picture": picture, "checked_by": "reviewer-1"}, pictures=[picture],
                                  object_refs=[{"kind": "picture", "id": picture["media_id"]}])


class DesignStore(StoreStandIn):
    """StoreStandIn with the F64 `design` card kept aside until F66 widens card_event.json."""

    def __init__(self, **more):
        super().__init__(**more)
        self.app_cards = []

    def emit(self, event):
        if event.get("event_type") == "card" and event.get("card_kind") in APP_CARD_KINDS:
            required = ("schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                        "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures",
                        "content", "next_actions")
            for field in required:
                if field not in event:
                    raise records.ContractError("card_event", [validate.Problem(field, "missing", "is required")])
            extra = set(event) - set(required) - {"origin"}
            if extra:
                raise records.ContractError("card_event", [validate.Problem(sorted(extra)[0], "unknown_field", "is not a field")])
            if event["state"] != "done" or event["pictures"] != [] or event["record"] != {"kind": "campaign", "id": event["run_id"]}:
                raise records.ContractError("card_event", [validate.Problem("state", "not_allowed", "is not an app design card")])
            if validate.problems(event["title"], _LINE, "F64"):
                raise records.ContractError("card_event", [validate.Problem("title", "bad_form", "is not one line")])
            check_design(event["content"])
            origin = event.get("origin")
            if origin is not None:
                if set(origin) - {"door", "ref"} or origin.get("door") not in ("chat", "app", "claude-nine", "schedule"):
                    raise records.ContractError("card_event", [validate.Problem("origin", "bad_form", "is not an origin")])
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


class SavedFigma:
    """Figma stand-in over the saved sample responses; records every call, never touches a network."""

    def __init__(self, saved=None, *, linked=True, pictures=None, fail=None):
        self.saved = saved if saved is not None else load_saved()
        self._linked = linked
        self.pictures = dict(PICTURES if pictures is None else pictures)
        self.fail = dict(fail or {})
        self.calls, self.downloads = [], []

    def linked(self):
        return bool(self._linked() if callable(self._linked) else self._linked)

    @property
    def api_calls(self):
        return len(self.calls)

    def _hit(self, method, args):
        self.calls.append((method, *map(str, args)))
        failure = self.fail.get(method)
        if failure is not None:
            if callable(failure) and not isinstance(failure, BaseException):
                failure = failure(*args)
            raise failure

    def get_file_tree(self, file_key, node_id):
        self._hit("get_file_tree", (file_key, node_id))
        return copy.deepcopy(self.saved["frame_nodes"])

    def list_top_frames(self, file_key):
        self._hit("list_top_frames", (file_key,))
        return copy.deepcopy(self.saved["file_top_frames"])

    def get_frame_image(self, file_key, node_ids):
        ids = node_ids if isinstance(node_ids, str) else ",".join(str(item) for item in node_ids)
        self._hit("get_frame_image", (file_key, ids))
        return copy.deepcopy(self.saved["frame_image"])

    def get_image_fills(self, file_key):
        self._hit("get_image_fills", (file_key,))
        return copy.deepcopy(self.saved["image_fills"])

    def download(self, url):
        self.downloads.append(url)
        failure = self.fail.get("download")
        if failure is not None:
            if callable(failure) and not isinstance(failure, BaseException):
                failure = failure(url)
            raise failure
        if url not in self.pictures:
            raise FigmaError("provider_refused", "Figma's picture link answered with status 404.")
        return self.pictures[url]


class FakeHttp:
    """The HTTP callable FigmaClient uses in tests: answers from saved routes and records header names only."""

    def __init__(self, routes, *, token=None):
        self.routes, self.token, self.calls = dict(routes), token, []

    def __call__(self, method, url, headers, timeout_seconds):
        self.calls.append({
            "method": method, "url": url, "timeout": timeout_seconds,
            "header_names": sorted(headers),
            "api_host": "api.figma.com" in url,
            "token_present": "X-Figma-Token" in headers,
            "token_matches": headers.get("X-Figma-Token") == self.token,
        })
        route = self.routes.get(url)
        if route is None:
            raise AssertionError(f"unexpected HTTP request to {url}")
        value = route(url, headers) if callable(route) else route
        if isinstance(value, BaseException):
            raise value
        return value


def api_routes(saved=None, *, pictures=None, node_id="1:2", node_ids="1:2,1:4,1:8", file_key="demoFileKey"):
    saved = saved or load_saved()
    pictures = PICTURES if pictures is None else pictures
    nodes_url = f"https://api.figma.com/v1/files/{file_key}/nodes?{urllib.parse.urlencode({'ids': node_id})}"
    image_url = (f"https://api.figma.com/v1/images/{file_key}?"
                 f"{urllib.parse.urlencode({'ids': node_ids, 'format': 'png'})}")
    fills_url = f"https://api.figma.com/v1/files/{file_key}/images"
    file_url = f"https://api.figma.com/v1/files/{file_key}?{urllib.parse.urlencode({'depth': '2'})}"
    routes = {
        nodes_url: (200, {"Content-Type": "application/json"}, json.dumps(saved["frame_nodes"]).encode("utf-8")),
        image_url: (200, {"Content-Type": "application/json"}, json.dumps(saved["frame_image"]).encode("utf-8")),
        fills_url: (200, {"Content-Type": "application/json"}, json.dumps(saved["image_fills"]).encode("utf-8")),
        file_url: (200, {"Content-Type": "application/json"}, json.dumps(saved["file_top_frames"]).encode("utf-8")),
    }
    for url, data in pictures.items():
        routes[url] = (200, {"Content-Type": "image/png"}, data)
    return routes


def make_command(action, inputs, *, client_id="client-a", run_id="run-a", workspace_id="workspace-a",
                 location_id="location-a", binding_id="binding-a", command_id="command-1", request_key="request-1",
                 origin=None, target=None, expected_revision=0, source_channel="chat", principal=None):
    fields = dict(client_id=client_id, workspace_id=workspace_id, location_id=location_id, run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal=copy.deepcopy(principal) if principal is not None else {"kind": "owner", "id": "owner-1"},
                  binding_id=binding_id, action=action,
                  target=copy.deepcopy(target) if target is not None else {"kind": "campaign", "id": run_id},
                  expected_revision=expected_revision, inputs=copy.deepcopy(inputs), approval_refs=[])
    if origin is not None:
        fields["origin"] = copy.deepcopy(origin)
    return records.new("command", **fields)


def import_command(link=FRAME_LINK, **more):
    return make_command("design.import", {"link": link}, **more)


def link_state_command(**more):
    return make_command("design.link_state", {}, **more)


class World:
    def __init__(self, case, *, media_world="works", linked=True, token=None, figma=None, media=True):
        self.folder = tempfile.mkdtemp(prefix="f106-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        settings = {TOKEN_SETTING: token} if token else {}
        self.host = TokenHost(self.folder, settings=settings)
        self.store = DesignStore(host=self.host, now=self.clock)
        self.media = FakeMedia(self.host, self.clock, world=media_world) if media else None
        self.figma = figma if figma is not None else SavedFigma(linked=linked)
        self.imports = DesignImport(self.store, self.host, self.clock, media=self.media, figma=self.figma)

    def handle(self, command):
        return self.imports.handle(command)


def design_records(world, client_id="client-a", run_id="run-a"):
    return world.store.find(client_id, "design_reference", run_id=run_id)


def design_cards(world, client_id="client-a", run_id="run-a"):
    return [event for event in world.store.events(client_id, run_id)
            if event.get("event_type") == "card" and event.get("card_kind") in APP_CARD_KINDS]


def all_cards(world, client_id="client-a", run_id="run-a"):
    return [event for event in world.store.events(client_id, run_id) if event.get("event_type") == "card"]


def client_figma(host, http, *, clock, token_ref=TOKEN_SETTING):
    return FigmaClient(lambda: token_from_host(host, token_ref), http=http, now=clock)


__all__ = [
    "Clock", "Conflict", "DesignImport", "DesignStore", "FakeHttp", "FakeMedia", "FigmaClient", "FigmaError",
    "OpenClawHostStandIn", "QuietHost", "SavedFigma", "StoreStandIn", "TokenHost", "World", "APP_CARD_KINDS",
    "DESIGN_SCHEMA", "EXPECTED_NOT_BROUGHT", "FILE_LINK", "FRAME_LINK", "FRAME_LINK_LEGACY", "FRAME_PNG",
    "FRAME_URL", "ORIGIN", "PIC1_PNG", "PIC1_URL", "PIC2_JPEG", "PIC2_PNG", "PIC2_RENDER_URL", "PIC2_URL",
    "PICTURES", "PNG", "SAVED_DIR",
    "TOKEN_SETTING", "all_cards", "api_routes", "check_design", "client_figma", "design_cards", "design_records",
    "import_command", "link_state_command", "load_saved", "make_command", "records", "stand_ins", "token_from_host",
    "validate",
]
