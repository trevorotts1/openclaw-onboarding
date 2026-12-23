"""Fixtures for the F48 tests: fake clocks, figure and source builders, and a composer on F01 stand-ins."""
from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.reports.compose import ReportComposer  # noqa: E402

NY = "America/New_York"
CLIENT = "client-a"


def utc(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def figure(name, value, *, count=None, denominator=None, currency=None, source="Convert & Flow", note=None):
    return records.check_shape("figure", {
        "name": name, "value": value, "count": count, "denominator": denominator,
        "currency": currency, "source": source, "note": note})


def source(name="convert_and_flow", *, state="fresh", read_at="2026-12-22T14:30:00Z", total=42,
           spend=None, given_by_owner=False):
    return {"name": name, "state": state, "read_at": read_at, "total": total,
            "spend": spend, "given_by_owner": given_by_owner}


def reconciliation(period, *, sources=(), gaps=(), unmatched=(), corrections=(), trusted=True):
    return records.check_shape("reconciliation", {
        "period": period, "sources": list(sources), "gaps": list(gaps),
        "unmatched": list(unmatched), "corrections": list(corrections), "trusted": trusted})


def campaign(**changes):
    return contract_tests.example("campaign", **changes)


def binding(**changes):
    return records.check("binding", {**tables.examples()["contracts"]["binding"], **changes})


class BindingAccess(stand_ins.ModuleStandIn):
    """The access stand-in with one binding that may be changed for a test."""

    def __init__(self, **changes):
        super().__init__("access")
        record = binding(**changes)
        self.answers["binding"] = lambda client_id, binding_id, **more: (
            record if client_id == CLIENT and binding_id == record["binding_id"] else None)


class ShapeReconciliation(stand_ins.ReconciliationStandIn):
    """The reconciliation stand-in answering with a whole reconciliation shape made by the test."""

    def __init__(self, maker):
        super().__init__()
        self.maker = maker

    def reconcile(self, client_id, run_id, period):
        return records.check_shape("reconciliation", self.maker(client_id, run_id, period))


def default_recommendation(client_id, run_id, **more):
    if client_id != CLIENT:
        return None
    return stand_ins.stored("recommendation", contract_tests.shape("recommendation"),
                            record_id=f"recommendation:{run_id}", run_id=run_id)


UNSET = object()


def make_composer(folder, *, now, campaigns=None, figures=None, reconciliation_fn=None,
                  recommendation_fn=default_recommendation, access=UNSET, **options):
    """(composer, store, host) on F01 stand-ins; `figures(client_id, run_id, period)` returns figures."""
    store = stand_ins.StoreStandIn(now=now)
    for record in (campaigns if campaigns is not None else [campaign()]):
        store.put("campaign", record)
    host = stand_ins.OpenClawHostStandIn(folder)
    metrics = stand_ins.ModuleStandIn("metrics", answers={"figures": figures} if figures is not None else None)
    if reconciliation_fn is None:
        def reconciliation_fn(client_id, run_id, period):
            return reconciliation(period, sources=[source()], trusted=True)
    recon = ShapeReconciliation(reconciliation_fn)
    recs = stand_ins.ModuleStandIn("recommendations", answers={"next_change": recommendation_fn})
    chosen = BindingAccess() if access is UNSET else access
    composer = ReportComposer(store, metrics, recon, recs, host, now=now,
                              access=chosen, binding_id="binding-a", **options)
    return composer, store, host


def temp_folder(test):
    folder = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, folder)
    return folder
