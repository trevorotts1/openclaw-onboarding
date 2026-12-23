"""Stand-ins for the F06 tests: saved pages only, a moving clock, and a stored offer ready made."""
from __future__ import annotations

import copy
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.campaign.intake import intake as intake_module, website  # noqa: E402
from ufa.core.contracts import contract_tests, stand_ins, tables  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
HOME = "https://www.example.com/"
CLASS = "https://www.example.com/class"
ABOUT = "https://www.example.com/about"
PRICING = "https://www.example.com/pricing"
BLOG = "https://www.example.com/blog"
DATED = "https://www.example.com/dated"
NOBRAND = "https://www.example.com/plain"
REFERENCE = "https://other.example.net/offer"
GONE = "https://www.example.com/gone"
CORE_ANSWERS = (
    ("offer_name", "Evening class"),
    ("primary_action", "Register"),
    ("quality_outcome", "Attended"),
    ("terms", "none"),
    ("start_date", "2027-01-10"),
)


def fixture(name):
    return (FIX / name).read_text(encoding="utf-8")


def answer_core(module, client_id="client-a", run_id="run-a"):
    for name, value in CORE_ANSWERS:
        module.answer(client_id, run_id, name, value)


class SavedSites:
    """fetch(url) over saved pages only. A route is a page's HTML, an Answer, or an exception to raise.
    robots defaults to 'not there' (404); `robots` maps a host to its robots.txt text or Answer."""

    def __init__(self, routes=None, robots=None):
        self.calls, self.robots = [], dict(robots or {})
        self.routes = {
            HOME: fixture("home.html"), CLASS: fixture("class.html"), NOBRAND: fixture("nobrand.html"),
            REFERENCE: fixture("reference.html"), ABOUT: fixture("nobrand.html"), PRICING: fixture("nobrand.html"),
            DATED: fixture("dated.html"), **(routes or {}),
        }

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            host = url[len("https://"):-len("/robots.txt")]
            configured = self.robots.get(host, self.robots.get("*"))
            if configured is None:
                return website.Answer(404, "text/plain", "")
            if isinstance(configured, website.Answer):
                return configured
            return website.Answer(200, "text/plain", configured)
        route = self.routes.get(url)
        if route is None:
            return website.Answer(404, "text/html", "<h1>Not found</h1>")
        if isinstance(route, Exception):
            raise route
        if isinstance(route, website.Answer):
            return route
        return website.Answer(200, "text/html", route)


class MovingClock:
    """A clock that moves only when told to, for the short time limit."""

    def __init__(self, start=datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)):
        self.time = start

    def __call__(self):
        return self.time

    def forward(self, seconds):
        self.time += timedelta(seconds=seconds)


class IntakeCase:
    """A test case with a store, a host, a stored campaign and an intake wired to saved pages."""

    def setUp(self):
        self.now = stand_ins.Clock()
        self.folder = tempfile.mkdtemp(prefix="f06-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.host = stand_ins.OpenClawHostStandIn(self.folder)
        self.store.put("campaign", contract_tests.example("campaign", revision=1, offer_revision=1))
        self.sites = SavedSites()
        self.intake = intake_module.Intake(self.store, self.host, now=self.now, fetch=self.sites)

    def profile_files(self):
        self.host.keep_file("client-a", "run-a", intake_module.BIO_PATH, (FIX / "product-bio.json").read_bytes())
        self.host.keep_file("client-a", "run-a", intake_module.INTERVIEW_PATH, (FIX / "interview-answers.md").read_bytes())


def command(action, **changes):
    """A checked Command for one of the intake's actions, from its frozen example."""
    action_row = tables.actions().get(action)
    ask = action_row["example"] if action_row else None
    base = contract_tests.example("command", action=action, target=dict(ask["target"]) if ask else {"kind": "tag", "id": "tag-1"},
                                  inputs=copy.deepcopy(ask["inputs"]) if ask else {}, expected_revision=0)
    return {**base, **changes}
