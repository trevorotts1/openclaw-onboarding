"""Money safety: a charged or provider-accepted job can never be settled as provider_busy.

provider_busy gives the round authorization back and drops the attempt out of
the ordinal, the repair cap and the retry category. That is only honest for a
refusal that created and charged nothing. These tests pin the guard through the
Python API and through the command line.
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)

import spend_ledger as L  # noqa: E402

LEDGER_PY = os.path.join(CORE, "spend_ledger.py")


def _ledger(d, cap=1):
    db = os.path.join(d, "spend.sqlite3")
    L.init_run(db, "run-m", 100000, repair_cap=cap)
    return db


def _reserved(db, key="k", auth="client-ok-1"):
    p = L.plan(db, "run-m", key, "", "dig", 0, stage="s", auth_ref=auth,
               owner="t")
    assert p["outcome"] == "ok", p
    aid = p["attempt_id"]
    assert L.reserve(db, "run-m", key, aid, owner="t")["outcome"] == "ok"
    return aid


def _failed_after_submit(db, key="k"):
    aid = _reserved(db, key)
    assert L.mark_submitted(db, "run-m", key, aid, "task-1",
                            owner="t")["outcome"] == "ok"
    assert L.mark_terminal(db, "run-m", key, aid, "failed",
                           owner="t")["outcome"] == "ok"
    return aid


def _failed_never_accepted(db, key="k"):
    aid = _reserved(db, key)
    assert L.cancel(db, "run-m", key, aid, owner="t")["outcome"] == "ok"
    assert L.mark_terminal(db, "run-m", key, aid, "failed",
                           owner="t")["outcome"] == "ok"
    return aid


def _cli(db, *args):
    out = subprocess.run([sys.executable, LEDGER_PY, "--db", db] + list(args),
                         capture_output=True, text=True, timeout=60)
    return out.returncode, json.loads(out.stdout)


def test_submitted_job_cannot_be_reconciled_as_busy_api():
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_after_submit(db)
        env = L.reconcile(db, "run-m", "k", aid, "failed", 500,
                          outcome_class="provider_busy", owner="t")
        assert env["outcome"] == "rejected", env
        assert env["reason_code"] == "BUSY_NOT_FREE", env
        # even at a claimed zero cost: the provider accepted it
        env0 = L.reconcile(db, "run-m", "k", aid, "failed", 0,
                           outcome_class="provider_busy", owner="t")
        assert env0["reason_code"] == "BUSY_NOT_FREE", env0
        # the honest class still works and keeps counting
        ok = L.reconcile(db, "run-m", "k", aid, "failed", 500, owner="t")
        assert ok["outcome"] == "ok", ok


def test_charged_job_cannot_be_busy_even_if_never_submitted():
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_never_accepted(db)
        for kw in ({"actual_cost": 500},
                   {"actual_cost": 0, "actual_credits_micro": 7}):
            env = L.reconcile(db, "run-m", "k", aid, "failed",
                              kw["actual_cost"],
                              actual_credits_micro=kw.get("actual_credits_micro"),
                              outcome_class="provider_busy", owner="t")
            assert env["reason_code"] == "BUSY_NOT_FREE", env


def test_job_with_paid_receipt_cannot_be_busy():
    import sqlite3
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_never_accepted(db)
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO receipts(run_id,logical_key,attempt_id,"
                     "amount,currency,provider_ref,evidence_ref,created_at) "
                     "VALUES('run-m','k',?,300,'USD','','','2026-01-01')",
                     (aid,))
        conn.commit()
        conn.close()
        env = L.reconcile(db, "run-m", "k", aid, "failed", 0,
                          outcome_class="provider_busy", owner="t")
        assert env["reason_code"] == "BUSY_NOT_FREE", env


def test_job_with_a_provider_job_row_cannot_be_busy():
    import sqlite3
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_never_accepted(db)
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO provider_jobs(run_id,remote_task_id,"
                     "logical_key,attempt_id,billable,credits_micro,created_at)"
                     " VALUES('run-m','task-x','k',?,1,NULL,'2026-01-01')",
                     (aid,))
        conn.commit()
        conn.close()
        env = L.reconcile(db, "run-m", "k", aid, "failed", 0,
                          outcome_class="provider_busy", owner="t")
        assert env["reason_code"] == "BUSY_NOT_FREE", env


def test_a_true_busy_refusal_is_still_free():
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_never_accepted(db)
        env = L.reconcile(db, "run-m", "k", aid, "failed", 0,
                          outcome_class="provider_busy", owner="t")
        assert env["outcome"] == "ok", env


def test_busy_cannot_launder_paid_attempts_past_the_repair_cap():
    """The reproduced attack: paid attempts relabelled busy funded forever."""
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d, cap=1)
        funded = 0
        for _ in range(6):
            p = L.plan(db, "run-m", "k", "", "dig", 500, stage="s",
                       auth_ref="client-ok-1", owner="t")
            if p["outcome"] != "ok":
                break
            aid = p["attempt_id"]
            L.reserve(db, "run-m", "k", aid, owner="t")
            L.mark_submitted(db, "run-m", "k", aid, "task-%d" % funded,
                             owner="t")
            L.mark_terminal(db, "run-m", "k", aid, "failed", owner="t")
            env = L.reconcile(db, "run-m", "k", aid, "failed", 500,
                              outcome_class="provider_busy", owner="t")
            assert env["reason_code"] == "BUSY_NOT_FREE", env
            L.reconcile(db, "run-m", "k", aid, "failed", 500, owner="t")
            funded += 1
        assert funded <= 2, "paid attempts must hit the repair cap, not repeat"


def test_submitted_job_cannot_be_busy_through_the_cli():
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_after_submit(db)
        rc, env = _cli(db, "reconcile", "--run", "run-m", "--key", "k",
                       "--attempt", aid, "--final", "failed", "--actual", "500",
                       "--outcome-class", "provider_busy")
        assert env["reason_code"] == "BUSY_NOT_FREE", env
        assert rc != 0, rc
        rc2, env2 = _cli(db, "reconcile", "--run", "run-m", "--key", "k",
                         "--attempt", aid, "--final", "failed", "--actual", "0",
                         "--outcome-class", "provider_busy")
        assert env2["reason_code"] == "BUSY_NOT_FREE", env2


def test_a_never_accepted_job_is_busy_through_the_cli():
    with tempfile.TemporaryDirectory(prefix="busy-guard-") as d:
        db = _ledger(d)
        aid = _failed_never_accepted(db)
        rc, env = _cli(db, "reconcile", "--run", "run-m", "--key", "k",
                       "--attempt", aid, "--final", "failed", "--actual", "0",
                       "--outcome-class", "provider_busy")
        assert env["outcome"] == "ok" and rc == 0, (rc, env)


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
