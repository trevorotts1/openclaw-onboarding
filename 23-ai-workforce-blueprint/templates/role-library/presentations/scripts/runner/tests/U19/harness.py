"""Fakes and fixtures for the U19 page-install lane tests. No network, no browser, no paid call."""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import ghl_external_installer as installer  # noqa: E402
from runner import decisions as decisions_module  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.lanes import page_install as lane  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

SLUG = "quiet-habit"
LOCATION = "loc-test-1"
ALL_PAGES = ("sales_page", "checkout_page", "vsl_page")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 48


def html(role):
    return ("<!DOCTYPE html><html><head><title>Page</title></head><body>"
            "<h1>Build a habit that stays</h1><img src=\"../renders/page-%s.png\" alt=\"\">"
            % role + "<p>One small cue beats a big plan.</p>" * 12 + "</body></html>")


class Clock:
    """A clock the test moves. Every Decisions the lane opens reads it."""

    def __init__(self):
        self.at = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))

    def __call__(self):
        return self.at


def make_run(tmp_path, asked=ALL_PAGES):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title="The Quiet Habit", asked=list(asked))
    (path / "plan").mkdir(parents=True, exist_ok=True)
    (path / "plan" / "intake.json").write_text(json.dumps(
        {"deck_slug": SLUG, "company": "Quiet Habit Studio",
         "offer_name": "The Quiet Habit Course"}), encoding="utf-8")
    return path


def write_pages(run_dir, roles):
    for role in roles:
        for rel, data in (("pages/%s.html" % role, html(role).encode("utf-8")),
                          ("renders/page-%s.png" % role, PNG)):
            path = Path(run_dir) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


class FakePagesLane:
    """Stand-in for U18: each asked page's HTML and its picture."""

    def units(self, run_dir, asked):
        out = []
        for role in lane.ROLES:
            if lane.LANE_FOR_ROLE[role] in asked:
                def work(given, r=role):
                    write_pages(given.run_dir, [r])
                    return unit_api.Done("pages/%s.html" % r)
                out.append(Unit("page/%s" % role, lane.LANE_FOR_ROLE[role], "local",
                                "pages/%s.html" % role, work))
        return out


class FakePageAdapter(installer.MemoryPageAdapter):
    """The installer's own in-memory Skill 06, with a sign-in the test can break."""

    def __init__(self, sign_in_error=None, publish_error=None):
        super().__init__(LOCATION)
        self.sign_in_error, self.publish_error, self.page_type = sign_in_error, publish_error, "draft"

    def __enter__(self):
        self.calls.append("sign_in")
        if self.sign_in_error:
            raise self.sign_in_error
        return self

    def __exit__(self, *_):
        self.calls.append("sign_out")

    def readback_page(self, page_id):
        rb = super().readback_page(page_id)
        if self.page_type != "draft" and rb["page_type"] == "draft":
            rb.update(page_type=self.page_type, draft=False, live=True)
        return rb

    def publish_page(self, page_id):
        if self.publish_error:
            raise self.publish_error
        return super().publish_page(page_id)


class FakeGateAdapter(installer.MemoryGateAdapter):
    def __init__(self, error=None):
        super().__init__(LOCATION)
        self.error = error

    def create_form(self, contract):
        if self.error:
            self.calls.append("create_form")
            raise self.error
        return super().create_form(contract)


class FakeRoom:
    def room(self, in_flight):
        return 100


class World:
    """One run with fakes in place of Skill 06, Skill 44, the connection and the clock."""

    def __init__(self, monkeypatch, tmp_path, asked=ALL_PAGES, *, connected=True,
                 page_adapter=None, gate_adapter=None):
        self.run_dir = make_run(tmp_path, asked)
        self.asked = asked
        self.clock = Clock()
        self.connected = connected
        self.pages = page_adapter or FakePageAdapter()
        self.gate = gate_adapter or FakeGateAdapter()
        monkeypatch.setattr(lane, "_connected_location", lambda: LOCATION if self.connected else "")
        monkeypatch.setattr(lane, "build_adapters", lambda given, location: (self.pages, self.gate))
        monkeypatch.setattr(lane, "_decisions", lambda run_dir: self.book())
        monkeypatch.setattr(lane, "POLL_SECONDS", 0.01)

    def book(self):
        return decisions_module.Decisions(self.run_dir, clock=self.clock)

    def start(self):
        self.runner = Runner(self.run_dir, modules=[FakePagesLane(), lane], writer=None,
                             provider_limit=50, safe_width=FakeRoom(), money=MoneyGuard(50.0),
                             decision_clock=self.clock)
        self.box = {}
        self.thread = threading.Thread(
            target=lambda: self.box.setdefault("summary", self.runner.run()), daemon=True)
        self.thread.start()

    def finish(self, timeout=30.0):
        self.thread.join(timeout)
        if self.thread.is_alive():
            self.stop()
            raise AssertionError("the run did not finish")
        assert self.box["summary"]["state"] == "done", self.box["summary"]

    def stop(self):
        self.runner.stop()
        self.thread.join(5)
        assert not self.thread.is_alive()

    def records(self, decision_id):
        path = self.run_dir / "decisions.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        return [rec for rec in map(json.loads, lines) if rec["id"] == decision_id]

    def wait_open(self, decision_id, times=1, timeout=20.0):
        """The question once it has been opened `times` times."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            opened = [r for r in self.records(decision_id) if r["state"] == "open"]
            if len(opened) >= times:
                return opened[-1]
            time.sleep(0.01)
        self.stop()
        raise AssertionError("%s was not asked %d time(s)" % (decision_id, times))

    def answer(self, decision_id, choice):
        return self.book().answer(decision_id, "run", choice, answered_from="page")

    def nobody_answers(self):
        """Fifteen minutes pass. The lane itself runs the timer."""
        self.clock.at += timedelta(minutes=15)

    def read(self, name):
        return json.loads((self.run_dir / "pages" / name).read_text(encoding="utf-8"))

    def run_unit(self, name, **changes):
        """One try of one unit, without a runner."""
        unit = {u.name: u for u in lane.units(self.run_dir, self.asked)}[name]
        fields = dict(unit=unit, run_dir=self.run_dir, inputs={}, writer=None,
                      write_line=lambda line: None, run_program=None, alive=lambda: None,
                      overdue=lambda: False)
        fields.update(changes)
        return unit_api.run_once(unit_api.Given(**fields))
