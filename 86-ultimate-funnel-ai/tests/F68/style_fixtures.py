"""Shared fixtures for the F68 tests: a saved page, a quiet host, F22's skill71 stand-in, command builders."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.studio.style.style import PageStyler  # noqa: E402

LOOK_PASSED = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Start today | Evening class</title>
<style>
:root {
  --sl-color-accent: #b45309;
  --sl-color-ground-dark: #112233;
  --sl-color-ground-light: #fffdd0;
  --sl-text-small: 1rem;
  --sl-text-body: 1.125rem;
  --sl-text-lead: 1.4rem;
  --sl-text-subheading: 1.75rem;
  --sl-text-heading: 2.2rem;
  --sl-text-opening: 2.75rem;
}
.hero { color: #112233; background: #fffdd0; }
.hero .hl { color: #b45309; }
</style>
</head>
<body>
<header class="site-header"><a href="https://www.example.com/class">Class home</a></header>
<main>
<section data-section="hero" id="hero" class="hero">
  <h1 style="margin: 0">Start today with your outline</h1>
  <p class="lede">Bring your notes and leave with a plan for the week.</p>
  <ul><li>Write one chapter</li></ul>
  <figure><img src="runs/run-a/solo/old.png" alt="A writer outlining a book" width="800" height="600" style="max-width: 100%"></figure>
  <a class="sl-cta button" href="https://www.example.com/old-signup">Register now</a>
  <form action="https://www.example.com/signup" method="post" data-form-id="form-1">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email">
    <button type="submit">Register now</button>
  </form>
  <img class="secondary" src="runs/run-a/solo/second.png" alt="Second picture" width="400" height="300">
  <img class="hidden-pic" src="runs/run-a/solo/hidden.png" alt="Hidden picture" width="120" height="80" hidden style="display: none">
</section>
</main>
</body>
</html>
"""

SIMPLE_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Simple</title></head>
<body><main><section data-section="intro"><h1>Start today</h1><p>Bring your notes.</p></section></main></body></html>
"""


class QuietHost(OpenClawHostStandIn):
    """A host that keeps files and never starts a child, a worker or a model connection."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class FakeSkill71:
    """F22's adapter stand-in. It records every page.check command and answers passed or failed."""

    module = "skill71"

    def __init__(self, clock, *, passed=True, failing_lines=()):
        self.clock, self.passed, self.failing_lines, self.checked = clock, passed, list(failing_lines), []

    def handle(self, command):
        records.check("command", command)
        self.checked.append(copy.deepcopy(command))
        passed = self.passed(command) if callable(self.passed) else bool(self.passed)
        details = {"page_key": command["inputs"]["page_key"], "version": command["inputs"]["version"],
                   "revision": command["inputs"]["revision"], "passed": passed,
                   "failing_lines": list(self.failing_lines) if not passed else [],
                   "look_receipt": copy.deepcopy(LOOK_PASSED) if passed else None}
        return records.result_for(command, "done", "Skill 71 checked the page.", records.time_text(self.clock()),
                                  details=details)


class World:
    def __init__(self, case, *, passed=True, failing_lines=()):
        self.folder = tempfile.mkdtemp(prefix="f68-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.skill = FakeSkill71(self.clock, passed=passed, failing_lines=failing_lines)
        self.style = PageStyler(self.store, self.host, self.clock, skill71=self.skill)

    def handle(self, command):
        return self.style.handle(command)


def page_code(html):
    """The paste-ready code of a page: what stands in its body, as Skill 71's builders write it."""
    return html.partition("<body>\n")[2].partition("</body>")[0] or html


def add_revision(world, html, *, page_key="solo", version="A", revision=1, client_id="client-a", run_id="run-a",
                 needs_look=False, look_receipt=None, undo_point=None, html_inner=None, page_kind="opt_in",
                 design_system=2, pictures=None, scripts=None, form_id=None, destination_id="destination-1",
                 paste_ready_file=None):
    html_file = world.host.keep_file(client_id, run_id, html_inner or f"{page_key}/{version}/r{revision}.html",
                                     html.encode("utf-8"))
    if look_receipt is None and not needs_look:
        look_receipt = copy.deepcopy(LOOK_PASSED)
    body = copy.deepcopy(tables.examples()["shapes"]["page_revision"])
    body.update(page_key=page_key, version=version, page_kind=page_kind, html_file=html_file,
                paste_ready_file=paste_ready_file or world.host.keep_file(
                    client_id, run_id, f"{page_key}/{version}/r{revision}-paste.html", page_code(html).encode("utf-8")),
                pictures=copy.deepcopy(pictures or []), design_system=design_system,
                look_receipt=copy.deepcopy(look_receipt), undo_point=undo_point, needs_look=needs_look,
                scripts=list(scripts or []), form_id=form_id, destination_id=destination_id)
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                         revision=revision, body=body)
    return world.store.put("page_revision", record)


def make_command(action, inputs, *, page="run-a:solo:A", expected_revision=1, client_id="client-a", run_id="run-a",
                 command_id="command-1", request_key="request-1", source_channel="chat", origin=None, principal=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal=copy.deepcopy(principal) if principal is not None else {"kind": "owner", "id": "owner-1"},
                  binding_id="binding-a", action=action,
                  target={"kind": "page", "id": page}, expected_revision=expected_revision, inputs=inputs,
                  approval_refs=[])
    if origin is not None:
        fields["origin"] = origin
    return records.new("command", **fields)


def style_command(*, page="run-a:solo:A", revision=1, block_id="block_heading_1", prop="bold", value=True,
                  expected_revision=None, **more):
    inputs = {"page": page, "revision": revision, "block_id": block_id, "property": prop, "value": value}
    return make_command("page.set_style", inputs, page=page,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def swap_command(*, page="run-a:solo:A", revision=1, block_id="block_picture_1", media_ref="media-2",
                 expected_revision=None, **more):
    inputs = {"page": page, "revision": revision, "block_id": block_id, "media_ref": media_ref}
    return make_command("page.swap_picture", inputs, page=page,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def media_record(world, media_id="media-2", address="https://media.example.com/new.png", *, state="complete",
                 client_id="client-a", run_id="run-a", record_id=None, picture=None, media=None):
    body = {
        "schema": "ufa-media-upload/v1", "state": state, "location_id": "location-a", "sha256": "0" * 64,
        "file": "runs/run-a/pictures/new.png", "usage_rights": "own", "placement": "page", "transport": "api",
        "picture": copy.deepcopy(picture) if picture is not None else {
            "media_id": media_id, "file": "runs/run-a/pictures/new.png", "sha256": "0" * 64, "address": address},
        "checked_by": "reviewer-1", "folder": {"mode": "root", "id": "root", "name": ""},
        "media": dict(media or {"file_id": media_id, "url": address, "http": 200, "name": "new.png"}),
        "liveness": {"live": True}, "image_qc": {}, "stored_at": "2026-12-22T14:30:00Z",
    }
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="media_upload", record_id=record_id or f"media-upload-{media_id}",
                         revision=1, body=body)
    return world.store.put("media_upload", record)


def offer_record(world, facts, *, client_id="client-a", run_id="run-a"):
    body = copy.deepcopy(tables.examples()["shapes"]["offer"])
    body["facts"] = copy.deepcopy(facts)
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="offer", record_id="offer-1", revision=1, body=body)
    return world.store.put("offer", record)


def destination_record(world, pages, *, target=None, approved_default=None, client_id="client-a", run_id="run-a",
                       destination_id="destination-1"):
    record = copy.deepcopy(tables.examples()["contracts"]["destination"])
    pages = list(pages)
    keys = [page["page_key"] for page in pages]
    tags = [page["rules"]["audience_tag"] for page in pages if page["rules"].get("audience_tag")]
    record.update(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  destination_id=destination_id, pages=copy.deepcopy(pages),
                  default_page_key=keys[0] if keys else None, approved_tags=tags)
    if target is not None:
        record["target"] = target
    if approved_default is not None:
        record["approved_default"] = approved_default
    record = records.new("destination", **{k: v for k, v in record.items() if k != "schema_version"})
    return world.store.put("destination", record)


def dest_page(key, address="https://www.example.com/solo", *, tag=None, state="published"):
    return {"page_key": key, "address": address,
            "rules": {"audience_tag": tag} if tag else {},
            "state": state, "versions": [{"version": "A", "revision": 1, "page_id": f"page-{key}"}]}


def cards(world, client_id="client-a", run_id="run-a"):
    return [e for e in world.store.events(client_id, run_id) if e["event_type"] == "card"]


def files_under(world):
    root = Path(world.folder)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


__all__ = ["Clock", "World", "PAGE", "SIMPLE_PAGE", "LOOK_PASSED", "add_revision", "make_command",
           "style_command", "swap_command", "media_record", "offer_record", "destination_record", "dest_page",
           "cards", "files_under", "stand_ins"]
