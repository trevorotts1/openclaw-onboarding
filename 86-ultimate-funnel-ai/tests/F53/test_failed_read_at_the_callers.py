"""A failed read of the owner's answer reaches the agent as a failed read from every part that asks for a yes.

None of these may turn it into "there is no yes" or send the agent back to the owner."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from _world import World  # noqa: F401  puts the engine on the path

from ufa.adapters.forms.prerequisites import Forms
from ufa.adapters.graphics.graphics import Graphics
from ufa.adapters.plai.draft.adapter import Plai
from ufa.adapters.skill44 import Skill44Adapter
from ufa.adapters.skill48.selection import Skill48Selection
from ufa.core.contracts import contract_tests, records
from ufa.core.contracts.interfaces import NotAvailable
from ufa.experiments.native_split.split import Split
from ufa.installation.bindings.bindings import SnapshotBindings, _Stop

WHY = "The owner's answer could not be read. Do not ask the owner again; send this request again in a few minutes."
GRANT = {"approval_id": "approval-1"}


def now():
    return datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)


class Unread:
    """An authority, and the approvals behind it, whose every read fails."""

    def __init__(self):
        self.approvals = self

    def check(self, *_args, **_more):
        raise NotAvailable(WHY)

    read_for_write_gate = check


def command(action):
    return contract_tests.command(action, approval_refs=["approval-1"])


def stopped(act):
    try:
        act()
    except _Stop as stop:
        return stop.result
    raise AssertionError("it went on")


class TestAFailedReadStaysAFailedRead(unittest.TestCase):
    def test_every_part_that_asks_for_a_yes_says_it_plainly(self):
        yes, at = Unread(), records.time_text(now())
        skill44 = Skill44Adapter(host=None, store=None, authority=yes, work_orders=None, full_funnel_gate=None, now=now)
        forms = Forms(host=None, authority=yes, access=None, now=now)
        bindings = SnapshotBindings(host=None, store=None, authority=yes, access=None, now=now)
        split = Split(None, None, now, authority=yes, access=None, skill06=None, chooser=None)
        experiment = {"experiment_id": "experiment-1", "revision": 1}
        ask = command("split.start")
        parts = {
            "records.write": lambda: skill44.handle(command("records.write")),
            "records.write, the gate's read": lambda: skill44._gate_yes(command("records.write"), GRANT)[1],
            "form.prerequisites": lambda: forms.handle(command("form.prerequisites")),
            "form.prerequisites, the gate's read": lambda: forms._gate_yes(command("form.prerequisites"), GRANT)[1],
            "snapshot": lambda: stopped(lambda: bindings._yes(command("records.write"), "plan-1")),
            "snapshot, the gate's read": lambda: stopped(lambda: bindings._gate_yes(command("records.write"), GRANT)),
            "split.start": lambda: split._not_authorized(ask, True, split._grant(ask, experiment)[1]),
            "ads.launch": lambda: Plai(host=None, authority=yes, approvals=yes, access=None, routes=None, store=None, now=now)
                ._launch(command("ads.launch"), at),
            "picture.make": lambda: Graphics(host=None, store=None, authority=yes, now=now)
                ._grant(command("picture.make"), at, {"kind": "creative", "id": "creative-1"}, {"amount_minor": 1, "currency": "USD"})[1],
            "ads.choose": lambda: Skill48Selection(host=None, intake=None, playbooks=None, authority=yes, now=now)
                ._approval_grant(command("ads.choose"), {"ad_set_id": "ads-1", "revision": 1}),
        }
        for name, act in parts.items():
            with self.subTest(name):
                result = records.check("result", act())
                self.assertEqual(("refused", "unavailable", "same_request"), (result["state"], result["failure_code"], result["retry"]))
                self.assertEqual(WHY, result["message"])
                self.assertEqual("Send the request again in a few minutes.", result["recovery_action"])


if __name__ == "__main__":
    unittest.main()
