#!/usr/bin/env python3
"""Item 43 / 34: every job that resolves to a retiring agent moves before agents.delete.

    python3 -I test_i43_jobs_before_delete.py

Sheila Reynolds (20 jobs with no agentId lost with the default agent), Talaya Kelley
(14 jobs, then 22 more) and Sonatta Camara (23 jobs in a second set).
"""
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("i43_conv", str(HERE / "core-company-convert.py"))
conv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conv)

CFG = {"agents": {"list": [{"id": "dept-account-management"}, {"id": "dept-customer-success"}]}}


class Fake:
    """A cron store: repoint rewrites the row; ``refuse`` ids are refused by the gateway."""

    def __init__(self, jobs, refuse=()):
        self.jobs, self.refuse, self.calls = jobs, set(refuse), []

    def inventory(self, box=None):
        return [dict(j) for j in self.jobs], True, ""

    def repoint(self, key, head, box=None, job=None):
        self.calls.append(key)
        if key in self.refuse:
            return False, "session key belongs to x"
        next(j for j in self.jobs if j["id"] == key)["agentId"] = head
        return True, "ok"


def run(fake, cfg=CFG, agent="dept-account-management"):
    conv._cron_inventory, conv._cron_repoint = fake.inventory, fake.repoint
    return conv._move_jobs(SimpleNamespace(cfg=lambda: cfg), agent, "dept-customer-success")


class Item43(unittest.TestCase):
    def test_sheila_agentless_jobs_resolve_to_default_and_move(self):
        jobs = [{"id": "j%d" % i, "name": "n%d" % i} for i in range(20)] + [{"id": "x", "agentId": "other"}]
        fake = Fake(jobs)
        ok, why, moved = run(fake)
        self.assertTrue(ok, why)
        self.assertEqual(len(moved), 20)
        self.assertEqual(conv._default_agent(CFG), "dept-account-management")
        self.assertEqual(jobs[-1]["agentId"], "other")

    def test_default_flag_beats_first_row(self):
        cfg = {"agents": {"list": [{"id": "a"}, {"id": "b", "default": True}]}}
        self.assertEqual(conv._default_agent(cfg), "b")
        self.assertEqual(conv._default_agent({}), "main")

    def test_agentless_jobs_of_a_non_default_agent_are_not_touched(self):
        fake = Fake([{"id": "j", "name": "j"}])
        ok, _why, moved = run(fake, agent="dept-customer-success")
        self.assertEqual((ok, moved), (True, []))
        self.assertEqual(fake.calls, [])

    def test_talaya_sonatta_all_waves_tried_in_one_pass(self):
        jobs = [{"id": "j%d" % i, "name": "n%d" % i, "agentId": "dept-account-management"} for i in range(36)]
        fake = Fake(jobs, refuse={"j0"})  # first job refused: the rest must still move
        ok, why, moved = run(fake)
        self.assertFalse(ok)
        self.assertIn("scheduled job not moved: n0", why)
        self.assertEqual(len(fake.calls), 36)
        self.assertEqual(len(moved), 35)

    def test_real_problem_still_fails_a_job_left_on_the_agent_refuses_delete(self):
        fake = Fake([{"id": "j", "name": "j"}], refuse={"j"})
        ok, why, _moved = run(fake)
        self.assertFalse(ok)  # _fold_one returns retire-pending and never calls gateway_delete
        self.assertIn("not moved", why)


if __name__ == "__main__":
    unittest.main()
