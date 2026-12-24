"""Shared fixtures for the F67 tests: saved pages, a quiet host, a fake F22 adapter, command builders."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.studio.blocks.blocks import Blocks  # noqa: E402

LOOK_PASSED = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])

# One saved page with exactly one block of each F64 kind, so the block map has one section, heading,
# text, list item, picture, button and form.
SAVED_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Saved test page</title>
</head>
<body>
<section data-section="hero" id="hero" class="hero">
  <h1 id="title">Start today</h1>
  <p class="lede">Bring your notes and leave with a plan.</p>
  <ul class="points"><li>One evening</li></ul>
  <img id="hero-pic" src="runs/run-a/solo/hero.png" alt="A writer outlining a book" width="800" height="600">
  <button type="submit" form="signup">Register now</button>
  <form id="signup" action="https://www.example.com/signup" method="post" data-form-id="form-1">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email">
  </form>
</section>
</body>
</html>
"""

# Three top-level sections: the hero holds the page's only way forward, the story is a plain section,
# and the close holds the page's only form.
SECTION_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Changing page</title>
</head>
<body>
<main>
<section data-section="hero" id="hero" class="hero">
  <h1 id="hero-title">Start today</h1>
  <p class="lede">Bring your notes and leave with a plan.</p>
  <a class="sl-cta sl-opening-button" href="#signup">Register</a>
  <img id="hero-pic" src="runs/run-a/solo/hero.png" alt="A writer outlining a book" width="800" height="600">
</section>

<section data-section="story" id="story" class="story">
  <h2>What happens</h2>
  <ul><li>First</li><li>Second</li></ul>
  <p>Two quiet hours.</p>
</section>

<section data-section="close" id="close" class="close">
  <h2 id="close-title">Save your seat</h2>
  <form id="signup" action="https://www.example.com/signup" method="post" data-form-id="form-1">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email">
    <button type="submit">Save my seat</button>
  </form>
</section>
</main>
</body>
</html>
"""

# A page built in Skill 71's design system 2 style (F22's own fixture shape).
DESIGN_SYSTEM_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Evening class</title>
<style>.sl-opening{padding:24px}</style>
</head>
<body>
<section class="sl-opening" data-block="hero-type-led" data-section="1" data-ground="ground_light">
  <div class="sl-opening-inner sl-opening-hero">
    <div class="sl-opening-words">
      <p class="sl-opening-eyebrow">Free evening class</p>
      <h1 class="sl-opening-headline">Outline your book in one evening.</h1>
      <p class="sl-opening-support">Start today</p>
      <a class="sl-cta sl-opening-button" href="#signup">Register</a>
      <p class="sl-opening-microcopy">Free to join.</p>
    </div>
  </div>
  <figure class="sl-opening-photo"><img src="https://media.example.com/ad-1.png" alt="Class picture" data-image-slot="photo" data-treatment="caption-over-photo"></figure>
</section>
<section class="sl-opening" data-block="close-footer" data-section="2" data-ground="ground_light">
  <div class="sl-opening-inner">
    <div class="sl-opening-words">
      <h2 class="sl-opening-headline">Save your seat</h2>
      <form id="signup" action="#"><input type="text" name="first_name"><input type="email" name="email"><button class="sl-cta sl-opening-button" type="submit">Save my seat</button></form>
    </div>
  </div>
</section>
</body>
</html>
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
        self.folder = tempfile.mkdtemp(prefix="f67-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.skill = FakeSkill71(self.clock, passed=passed, failing_lines=failing_lines)
        self.blocks = Blocks(self.store, self.host, self.clock, skill71=self.skill)

    def handle(self, command):
        return self.blocks.handle(command)


def page_code(html):
    """The paste-ready code of a page: what stands in its body, as Skill 71's builders write it."""
    return html.partition("<body>\n")[2].partition("</body>")[0] or html


def add_revision(world, html, *, page_key="solo", version="A", revision=1, client_id="client-a", run_id="run-a",
                 needs_look=False, look_receipt=None, undo_point=None, html_inner=None, page_kind="opt_in",
                 design_system=2, pictures=None, scripts=None, form_id=None, destination_id="destination-1"):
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
                scripts=list(scripts or []), form_id=form_id, destination_id=destination_id)
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                         revision=revision, body=body)
    return world.store.put("page_revision", record)


def make_command(action, inputs, *, page="run-a:solo:A", expected_revision=None, client_id="client-a", run_id="run-a",
                 command_id="command-1", request_key="request-1", source_channel="chat", origin=None, target=None,
                 principal=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal=copy.deepcopy(principal) if principal is not None else {"kind": "owner", "id": "owner-1"},
                  binding_id="binding-a", action=action,
                  target=target or {"kind": "page", "id": page},
                  expected_revision=inputs.get("revision", 1) if expected_revision is None else expected_revision,
                  inputs=inputs, approval_refs=[])
    if origin is not None:
        fields["origin"] = origin
    return records.new("command", **fields)


def block_map_command(*, page="run-a:solo:A", revision=1, expected_revision=None, **more):
    return make_command("page.block_map", {"page": page, "revision": revision}, page=page,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def change_command(action, block_id, *, page="run-a:solo:A", revision=1, expected_revision=None, **more):
    return make_command(action, {"page": page, "revision": revision, "block_id": block_id}, page=page,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def cards(world, client_id="client-a", run_id="run-a"):
    return [e for e in world.store.events(client_id, run_id) if e["event_type"] == "card"]


def revision(world, record_id="run-a:solo:A", revision=None):
    return world.store.get("client-a", "page_revision", record_id, revision=revision)


__all__ = ["Clock", "World", "QuietHost", "FakeSkill71", "LOOK_PASSED", "SAVED_PAGE", "SECTION_PAGE",
           "DESIGN_SYSTEM_PAGE", "add_revision", "make_command", "block_map_command", "change_command",
           "cards", "revision", "stand_ins"]
