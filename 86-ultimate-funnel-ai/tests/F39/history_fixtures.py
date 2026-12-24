"""Shared fixtures for the F39 tests: saved pages, a quiet host, a fake Skill 71 adapter, command builders."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.releases.history.history import History  # noqa: E402

LOOK_PASSED = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])

# One saved page with a headline a person can see, and the same words planted where a text change must
# never touch them: a comment, a hidden element, a script, an attribute, a placeholder, a form value,
# a textarea, an option, and an address.
SAVED_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Start today | Evening class</title>
<style>.hero{padding:24px;color:#112233}.hero .hl{color:#9a3412}</style>
<script>window.dataLayer = window.dataLayer || []; dataLayer.push({"label": "Start today"});</script>
</head>
<body>
<!-- Start today -->
<header class="site-header"><a href="https://www.example.com/class?q=Start+today">Class home</a></header>
<main>
<section data-section="hero" id="hero" class="hero">
  <h1>Start today with your outline</h1>
  <p class="lede">Bring your notes and leave with a plan for the week.</p>
  <form action="https://www.example.com/signup" method="post" data-form-id="form-1">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email" placeholder="Start today" value="Start today">
    <textarea id="notes" name="notes" rows="3">Start today</textarea>
    <select id="pick" name="pick"><option value="solo">Start today</option><option value="creators">Creators</option></select>
    <button type="submit">Register now</button>
  </form>
  <p hidden>Start today</p>
  <p aria-hidden="true">Start today</p>
  <a href="https://www.example.com/next" data-link="next">See the class schedule</a>
  <img src="runs/run-a/solo/hero.png" alt="A writer outlining a book" width="800" height="600">
</section>
</main>
</body>
</html>
"""

RUNS_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Runs</title></head>
<body><main><section data-section="hero" class="hero">
<h1>Build <span class="hl">your</span> book tonight</h1>
<p class="lede">Bring your notes.</p>
</section></main></body></html>
"""

BLOCK_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Blocks</title></head>
<body><main><section data-section="intro"><h1>Start</h1><p>today</p></section></main></body></html>
"""

MULTI_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Twice</title></head>
<body><main><section data-section="intro"><h1>Start today</h1><p>Start today again</p></section></main></body></html>
"""


def offset_of(html, text, occurrence=1):
    at = -1
    for _ in range(occurrence):
        at = html.find(text, at + 1)
        if at < 0:
            raise AssertionError(f"{text!r} is not in the page")
    return at


def visible_offset(html, text, occurrence=1):
    """The offset of visible `text` in the page (never an attribute, a script, a comment or a hidden node)."""
    from ufa.releases.history import markup  # local import keeps this helper light
    found = []
    for run in markup.Page(html).runs:
        at = run["text"].find(text)
        while at >= 0:
            found.append(run["start"] + at)
            at = run["text"].find(text, at + 1)
    if len(found) < occurrence:
        raise AssertionError(f"{text!r} is not visible in the page")
    return found[occurrence - 1]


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
        self.folder = tempfile.mkdtemp(prefix="f39-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.skill = FakeSkill71(self.clock, passed=passed, failing_lines=failing_lines)
        self.history = History(self.store, self.host, self.clock, skill71=self.skill)

    def handle(self, command):
        return self.history.handle(command)


def add_revision(world, html, *, page_key="solo", version="A", revision=1, client_id="client-a", run_id="run-a",
                 needs_look=False, look_receipt=None, undo_point=None, html_inner=None, page_kind="opt_in",
                 design_system=2, pictures=None, scripts=None, form_id=None, destination_id="destination-1",
                 paste_ready_file=None):
    html_file = world.host.keep_file(client_id, run_id, html_inner or f"{page_key}/{version}/r{revision}.html",
                                     html.encode("utf-8"))
    if paste_ready_file is None:
        paste_ready_file = world.host.keep_file(client_id, run_id, f"{page_key}/{version}/r{revision}-paste.html", html.encode("utf-8"))
    if look_receipt is None and not needs_look:
        look_receipt = copy.deepcopy(LOOK_PASSED)
    body = copy.deepcopy(tables.examples()["shapes"]["page_revision"])
    body.update(page_key=page_key, version=version, page_kind=page_kind, html_file=html_file,
                paste_ready_file=paste_ready_file,
                pictures=copy.deepcopy(pictures or []), design_system=design_system,
                look_receipt=copy.deepcopy(look_receipt), undo_point=undo_point, needs_look=needs_look,
                scripts=list(scripts or []), form_id=form_id, destination_id=destination_id)
    record = records.new("stored_record", client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                         run_id=run_id, kind="page_revision", record_id=f"{run_id}:{page_key}:{version}",
                         revision=revision, body=body)
    return world.store.put("page_revision", record)


def make_command(action, inputs, *, page_key="solo", version="A", expected_revision, client_id="client-a", run_id="run-a",
                 command_id="command-1", request_key="request-1", source_channel="chat", origin=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a", run_id=run_id,
                  command_id=command_id, request_key=request_key, source_channel=source_channel,
                  principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a", action=action,
                  target={"kind": "page", "id": f"{run_id}:{page_key}:{version}"},
                  expected_revision=expected_revision, inputs=inputs, approval_refs=[])
    if origin is not None:
        fields["origin"] = origin
    return records.new("command", **fields)


def change_command(*, page_key="solo", version="A", revision=1, offset=None, old_text="Start today",
                   new_text="Join Thursday night", expected_revision=None, **more):
    inputs = {"page_key": page_key, "version": version, "revision": revision, "offset": offset,
              "old_text": old_text, "new_text": new_text}
    return make_command("page.change_text", inputs, page_key=page_key, version=version,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def undo_command(*, page_key="solo", version="A", revision=2, undo_point=1, expected_revision=None, **more):
    inputs = {"page_key": page_key, "version": version, "revision": revision, "undo_point": undo_point}
    return make_command("page.undo", inputs, page_key=page_key, version=version,
                        expected_revision=revision if expected_revision is None else expected_revision, **more)


def cards(world, client_id="client-a", run_id="run-a"):
    return [e for e in world.store.events(client_id, run_id) if e["event_type"] == "card"]


__all__ = ["Clock", "World", "SAVED_PAGE", "RUNS_PAGE", "BLOCK_PAGE", "MULTI_PAGE", "LOOK_PASSED", "offset_of", "visible_offset",
           "add_revision", "make_command", "change_command", "undo_command", "cards", "stand_ins"]
