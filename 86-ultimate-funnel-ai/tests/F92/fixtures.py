"""Fixtures for F92: a real Store and the real StudioEngine on a scripted offline host.

Nothing here reaches a network, a provider, a browser or a credential. The host answers Skill 71's child
scripts from memory, as tests/F22's rig does; the store is the engine's real SQLite store in a throwaway
folder. Figma and the media library have saved-response stand-ins, copied from F106's fixture shapes.
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.store import StoreConnector  # noqa: E402
from ufa.journeys.quiz.module import Quiz  # noqa: E402
from ufa.studio.composition import compose  # noqa: E402
from ufa.studio.design_import import FigmaError  # noqa: E402

CLIENT, RUN, WORKSPACE, LOCATION, BINDING = "client-a", "run-a", "workspace-a", "location-a", "binding-a"
OWNER = {"kind": "owner", "id": "owner-1"}
APP_ORIGIN = {"door": "app", "ref": "studio:chat_demo_1"}
CHAT_ORIGIN = {"door": "chat", "ref": "turn-1"}
PAGE_ID = f"{RUN}:solo:A"
HERE = Path(__file__).resolve().parent
SAVED = HERE / "saved"

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f"
       b"\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00"
       b"\x00\x00IEND\xaeB`\x82")
FRAME_PNG, PIC1_PNG, PIC2_PNG = PNG + b"frame", PNG + b"pic1", PNG + b"pic2-render"
PIC2_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"pic2-jpeg"
FRAME_URL, PIC1_URL, PIC2_URL, PIC2_RENDER_URL = (
    "https://s3.example.com/frame.png", "https://s3.example.com/pic1.png",
    "https://s3.example.com/pic2.png", "https://s3.example.com/pic2-render.png")
PICTURES = {FRAME_URL: FRAME_PNG, PIC1_URL: PIC1_PNG, PIC2_URL: PIC2_JPEG, PIC2_RENDER_URL: PIC2_PNG}
FRAME_LINK = "https://www.figma.com/design/demoFileKey/Demo-class-file?node-id=1-2&t=abc"

PNG_390, PNG_1440 = b"\x89PNG\r\n\x1a\nphone-preview", b"\x89PNG\r\n\x1a\ndesktop-preview"
HELP_OUTPUT = ("usage: write_intake.py [-h] [--page-version PAGE_VERSION] [--page-kind {sales,opt_in}]\n"
               "  --design-system {1,2} --traffic-temperature cold|warm|hot --ad-match FILE\n")

# Four top-level sections: hero (the only way forward), story (plain), close (the only form), and a hidden
# promo section, so every section command has a safe target.
PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Evening class</title>
<style>
:root { --sl-color-accent: #112233; --sl-color-ground-light: #ffffff; --sl-text-body: 1rem; --sl-text-heading: 2rem; }
.sl-opening { padding: 24px; }
.sl-cta { background: var(--sl-color-accent); color: #ffffff; }
</style>
</head>
<body>
<main>
<section data-section="hero" id="hero" class="hero">
  <h1 id="title" class="sl-opening-headline">Start today</h1>
  <p class="lede">Bring your notes and leave with a plan.</p>
  <a class="sl-cta sl-opening-button" href="#signup">Register</a>
  <figure><img id="hero-pic" src="runs/run-a/solo/old.png" alt="A writer outlining a book" width="800" height="600"></figure>
</section>
<section data-section="story" id="story" class="story">
  <h2>What happens</h2>
  <ul><li>First</li><li>Second</li></ul>
  <p>Two quiet hours.</p>
</section>
<section data-section="close" id="close" class="close">
  <h2 id="close-title">Save your seat</h2>
  <form id="signup" action="https://www.steadystudio.com/signup" method="post" data-form-id="form-1">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email">
    <button type="submit">Save my seat</button>
  </form>
</section>
<section data-section="promo" id="promo" class="promo" hidden>
  <h2>Early notice</h2>
  <p>Details to come.</p>
</section>
</main>
</body>
</html>
"""

PAGE_OTHER = PAGE_HTML.replace("Start today", "Join Thursday night")
PAGE_THIRD = PAGE_OTHER.replace("Join Thursday night", "Save your seat tonight")

LOOK_PASSED = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])


def example(name, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def new_record(kind, **changes):
    base = example(kind)
    base.pop("schema_version", None)
    return records.new(kind, **base, **changes)


class Skill71Host(stand_ins.OpenClawHostStandIn):
    """A host whose Skill 71 child scripts answer from memory; no real program, model or network runs."""

    def __init__(self, folder, **more):
        more.setdefault("skills", {71: str(Path(folder) / "skill71")})
        super().__init__(folder, **more)
        self.child = self._child

    @staticmethod
    def _answer(exit_code, output=""):
        return {"exit_code": exit_code, "output": output, "error_output": "", "timed_out": False}

    def _child(self, argv, environment, folder, input_text, timeout_seconds):
        name = Path(argv[1]).name if len(argv) > 1 else ""
        args = list(argv[2:])
        if name == "write_intake.py" and "--help" in args:
            return self._answer(0, HELP_OUTPUT)
        if name in ("validate_page.py", "validate_design.py", "conversion_check.py"):
            return self._answer(0, "PASS")
        if name == "pictures.py":
            look_dir = Path(args[1])
            for role, raw in (("full-390", PNG_390), ("full-1440", PNG_1440)):
                target = look_dir / "render" / role / f"{role.rpartition('-')[2]}.png"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            return self._answer(0, "RENDER OK")
        if name == "visual_repair.py":
            look_dir = Path(folder) if folder else Path(self.folder)
            given = [a.partition("=") for flag, a in zip(args, args[1:]) if flag == "--picture"]
            pictures = [{"role": role, "sha256": hashlib.sha256((look_dir / path).read_bytes()).hexdigest()}
                        for role, _, path in given]
            stage = "look-only" if "--look-only" in args else "responsive-html"
            out = look_dir / "private" / "visual-check" / stage
            out.mkdir(parents=True, exist_ok=True)
            doc = {"schema": "skill71-look-result/v1", "stage": "responsive-html",
                   "checked_at": "2026-12-22T14:30:00Z", "status": "passed", "average": 8.8,
                   "averages": {"1": 8.8}, "failing_lines": [], "automatic_fails": [], "counted": [1],
                   "pictures": pictures}
            (out / "round-1.json").write_text(json.dumps(doc), encoding="utf-8")
            (out / "result.json").write_text(json.dumps(doc), encoding="utf-8")
            return self._answer(0, "PASS")
        raise AssertionError(f"unexpected child process: {argv!r}")


class SavedFigma:
    """F106's Figma stand-in over the four saved sample responses and in-memory PNG bytes."""

    def __init__(self, *, linked=True):
        self.saved = {name: json.loads((SAVED / f"{name}.json").read_text(encoding="utf-8"))
                      for name in ("frame_nodes", "frame_image", "image_fills", "file_top_frames")}
        self.linked_flag, self.pictures, self.calls, self.downloads = linked, dict(PICTURES), [], []

    def linked(self):
        return bool(self.linked_flag)

    def get_file_tree(self, file_key, node_id):
        self.calls.append(("get_file_tree", file_key, node_id))
        return copy.deepcopy(self.saved["frame_nodes"])

    def list_top_frames(self, file_key):
        self.calls.append(("list_top_frames", file_key))
        return copy.deepcopy(self.saved["file_top_frames"])

    def get_frame_image(self, file_key, node_ids):
        self.calls.append(("get_frame_image", file_key, str(node_ids)))
        return copy.deepcopy(self.saved["frame_image"])

    def get_image_fills(self, file_key):
        self.calls.append(("get_image_fills", file_key))
        return copy.deepcopy(self.saved["image_fills"])

    def download(self, url):
        self.downloads.append(url)
        if url not in self.pictures:
            raise FigmaError("provider_refused", "Figma's picture link answered with status 404.")
        return self.pictures[url]


class FakeMedia:
    """F14's media library stand-in: returns a valid F64 picture_ref and stores nothing live."""

    module = "media"

    def __init__(self, host, clock):
        self.host, self.clock, self.calls = host, clock, []

    def handle(self, command):
        records.check("command", command)
        self.calls.append(copy.deepcopy(command))
        at = records.time_text(self.clock())
        if command["action"] != "picture.store":
            return records.result_for(command, "refused", "This is not something the media library can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        inputs = command["inputs"]
        data = self.host.fetch_file(command["client_id"], command["run_id"], inputs["file"])
        if hashlib.sha256(data).hexdigest() != inputs["sha256"]:
            return records.result_for(command, "refused", "The picture bytes do not match their digest.", at,
                                      failure_code="check_failed", recovery_action="Hash the picture again.")
        number = len(self.calls)
        picture = {"media_id": f"media-{number}", "file": inputs["file"], "sha256": inputs["sha256"],
                   "address": f"https://media.example.com/media-{number}.png"}
        return records.result_for(command, "done", "Stored the picture in this client's media library.", at,
                                  details={"picture": picture, "checked_by": "reviewer-1"}, pictures=[picture],
                                  object_refs=[{"kind": "picture", "id": picture["media_id"]}])


def audience_row(tag, name):
    page_key = tag.replace("-", "_")
    return {
        "tag": tag, "page_key": page_key, "name": name, "angle": f"angle for {name}", "button": name,
        "for_whom": f"For {name}.", "reason": "Confirmed by the owner.", "sources": [],
        "page_address": f"https://www.steadystudio.com/{page_key}",
        "visit_reference": {"field": "visit_ref", "value": f"visit:{tag}:angle", "audience_tag": tag, "angle": "angle"},
        "page_revisions": {"A": {"record_id": f"{RUN}:{page_key}:A", "revision": 1},
                           "B": {"record_id": f"{RUN}:{page_key}:B", "revision": 1}},
        "test": {"experiment_id": f"{RUN}:{page_key}:test"},
        "question_link": f"https://www.steadystudio.com/{page_key}?aud={tag}&pick=1",
    }


def plan_body():
    audiences = [audience_row("solo", "Solo founders"), audience_row("creators", "Creators")]
    return {
        "schema_version": "1.0", "run_id": RUN, "promise_id": "promise-1", "offer_revision": 1,
        "page_kind": "opt_in", "visitor_temperature": "cold",
        "default_page": {"page_key": "main", "address": "https://www.steadystudio.com/",
                         "page_revision": {"record_id": f"{RUN}:main:A", "revision": 1,
                                           "html_file": f"runs/{CLIENT}/{RUN}/main/A/r1.html",
                                           "look_receipt": None, "needs_look": True}},
        "audiences": audiences,
        "destination": {"destination_id": f"{RUN}:destination", "revision": 1,
                        "approved_tags": [a["tag"] for a in audiences], "default_page_key": "main"},
        "question": {"for_page_key": "main", "question": "Which sounds most like you?", "choices": [],
                     "added": False, "revision": None, "why_not": "planted plan for F92", "quiz_offered": True},
        "links": [], "set_up_steps": [],
        "restricted_offer": {"marked": False, "category": None, "age_gender_split": False, "why": None},
    }


QUIZ_QUESTIONS = [
    {"question": "Which sounds most like you?", "options": [
        {"label": "I work alone", "tag": "solo"}, {"label": "I make videos", "tag": "creators"}]},
    {"question": "What do you need most right now?", "options": [
        {"label": "A simpler plan", "tag": "solo"}, {"label": "More visibility", "tag": "creators"}]},
    {"question": "How soon do you want to start?", "required": False, "options": [
        {"label": "This week", "tag": "creators"}, {"label": "When I am ready", "tag": "solo"}]},
]


class World:
    """One app machine: real Store, real StudioEngine, scripted Skill 71, saved Figma/media on request."""

    def __init__(self, case, *, design=False, seed=True):
        self.case = case
        self.folder = tempfile.mkdtemp(prefix="f92-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.now = stand_ins.Clock()
        self.host = Skill71Host(self.folder)
        self.db_path = str(Path(self.folder) / "store.db")
        self.host.connect = lambda: StoreConnector().connect(self.db_path)
        self.figma = SavedFigma() if design else None
        self.media = FakeMedia(self.host, self.now) if design else None
        self.engine = compose(self.host, now=self.now, figma=self.figma, media=self.media)
        self.store = self.engine.store
        if seed:
            self.seed_base()

    # ---- seeds ---------------------------------------------------------------------------------------
    def seed_base(self):
        # Skill 71 checks a page against the brand file this run's intake names, never a stand-in brand
        self.host.keep_file(CLIENT, RUN, "brand.json", (HERE / "fixtures" / "brand.json").read_bytes())
        self.host.keep_file(CLIENT, RUN, "intake.json", b'{"brand_file": "brand.json"}')
        self.store.put("campaign", new_record("campaign"))
        self.store.put("binding", new_record("binding"))
        self.store.put("destination", new_record("destination"))
        self.store.put("media_upload", records.new(
            "stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN,
            kind="media_upload", record_id="media-upload-media-2", revision=1,
            body={"schema": "ufa-media-upload/v1", "state": "complete", "location_id": LOCATION,
                  "sha256": "0" * 64, "file": "runs/run-a/solo/new.png", "usage_rights": "own",
                  "placement": "page", "transport": "api",
                  "picture": {"media_id": "media-2", "file": "runs/run-a/solo/new.png", "sha256": "0" * 64,
                              "address": "https://media.example.com/new.png"},
                  "checked_by": "reviewer-1", "folder": {"mode": "root", "id": "root", "name": ""},
                  "media": {"file_id": "media-2", "url": "https://media.example.com/new.png", "http": 200,
                            "name": "new.png"},
                  "liveness": {"live": True}, "image_qc": {}, "stored_at": "2026-12-22T14:30:00Z"}))
        self.add_page(PAGE_HTML, revision=1, note_by="owner_chat", description="Started the page")

    def add_page(self, html, *, revision=1, page_key="solo", version="A", note_by="owner_chat",
                 change_kind="change", description=None, add_note=True):
        html_file = self.host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}.html", html.encode("utf-8"))
        body = copy.deepcopy(tables.examples()["shapes"]["page_revision"])
        body.update(page_key=page_key, version=version, page_kind="opt_in", html_file=html_file,
                    paste_ready_file=self.host.keep_file(CLIENT, RUN, f"{page_key}/{version}/r{revision}-paste.html",
                                                         html.encode("utf-8")), pictures=[],
                    copy_revision=1, creative_ids=[], form_id="form-1", scripts=[], destination_id="destination-1",
                    design_system=2, design_record=None, look_receipt=copy.deepcopy(LOOK_PASSED),
                    version_b=None, undo_point=revision - 1 if revision > 1 else None, needs_look=False)
        record_id = f"{RUN}:{page_key}:{version}"
        record = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                             run_id=RUN, kind="page_revision", record_id=record_id, revision=revision, body=body)
        self.store.put("page_revision", record)
        if add_note:
            note = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                               run_id=RUN, kind="page_history", record_id=f"{record_id}:r{revision}", revision=1,
                               body={"page_key": page_key, "version": version, "revision": revision,
                                     "at": records.time_text(self.now()), "by": note_by, "change_kind": change_kind,
                                     "description": description or f"Saved revision {revision} of page {page_key}"})
            self.store.put("page_history", note)
        return record

    def add_page_chain(self, count, *, undo_at=None):
        pages = [PAGE_HTML, PAGE_OTHER, PAGE_THIRD]
        for number in range(1, count + 1):
            kind = "undo" if number == undo_at else "change"
            self.add_page(pages[(number - 1) % len(pages)], revision=number, change_kind=kind,
                          description=f"Revision {number} of page solo")

    def seed_quiz(self):
        plan = records.new("stored_record", client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION,
                           run_id=RUN, kind="page_plan", record_id=f"{RUN}:page-plan", revision=1, body=plan_body())
        self.store.put("page_plan", plan)
        brand = json.loads((HERE / "fixtures" / "brand.json").read_text(encoding="utf-8"))
        quiz = Quiz(self.store, host=self.host, skill71=self.engine.skill71, now=self.now)
        record = quiz.build(CLIENT, RUN, questions=copy.deepcopy(QUIZ_QUESTIONS), brand=brand,
                            title="Evening class quiz", intro="Answer three quick questions.")
        return record["record_id"], record["revision"]

    # ---- reading and commands ------------------------------------------------------------------------
    def campaign(self):
        return self.store.get(CLIENT, "campaign", RUN)

    def page(self, record_id=PAGE_ID, revision=None):
        return self.store.get(CLIENT, "page_revision", record_id, revision=revision)

    def events(self, since=0):
        return self.store.events(CLIENT, RUN)[since:]

    def command(self, action, inputs, *, target, expected_revision, origin=APP_ORIGIN,
                source_channel="chat", command_id="f92-command", request_key="f92-request", principal=OWNER):
        fields = dict(client_id=CLIENT, workspace_id=WORKSPACE, location_id=LOCATION, run_id=RUN,
                      command_id=command_id, request_key=request_key, source_channel=source_channel,
                      principal=copy.deepcopy(principal), binding_id=BINDING, action=action,
                      target=copy.deepcopy(target), expected_revision=expected_revision,
                      inputs=copy.deepcopy(inputs), approval_refs=[])
        if origin is not None:
            fields["origin"] = copy.deepcopy(origin)
        return records.new("command", **fields)

    def set_pending(self, command):
        """Make Command Center hold this one command for the run, for the pending-commands script."""
        view = copy.deepcopy(tables.examples()["shapes"]["run_view"])
        view.update(mode=None, pending_actions=[copy.deepcopy(command)], app=False, open_path=None, events=[])
        self.engine.access._view_reader = lambda *_, **__: copy.deepcopy(view)


__all__ = ["APP_ORIGIN", "BINDING", "CHAT_ORIGIN", "CLIENT", "ENGINE", "FakeMedia", "FRAME_LINK", "HERE",
           "LOCATION", "LOOK_PASSED", "OWNER", "PAGE_ID", "PAGE_HTML", "PAGE_OTHER", "PAGE_THIRD", "QUIZ_QUESTIONS",
           "RUN", "SAVED", "SavedFigma", "Skill71Host", "WORKSPACE", "World", "example", "new_record", "records",
           "stand_ins", "tables"]
