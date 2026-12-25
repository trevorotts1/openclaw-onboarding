"""M16 round three: a kept finished Signature page must stay kept.

Proven through the real Runner and its real ledger, not one unit alone: the
runner writes a done line for page/<role> when write_page keeps the finished
page, so a ledger done line can never again be taken as proof that the run
made the page itself. Only the simple builders' marker proves that (no
finished Signature page builder in Skills 71/79/82 stamps it).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U7"), str(HERE.parent / "U18")]

import harness as H  # noqa: E402
import page_brief  # noqa: E402
from helpers import lane  # noqa: E402
from runner import deliver  # noqa: E402
from runner.lanes import pages as pages_lane  # noqa: E402
from runner.lanes import signature_pages as signature_lane  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402

KEPT_SALES = b'<html><body><a href="https://example.test/checkout">Buy</a></body></html>\n'
KEPT_CHECKOUT = (b'<html><body><form action="https://example.test/order">'
                 b'<input type="email" name="email"><button type="submit">Order</button>'
                 b'</form></body></html>\n')
SIMPLE_SALES = b"<html><body><!-- ZHC-SALES-CHECKOUT-BUILDER marker=ZHC-SC-test --><p>old simple</p></body></html>\n"


def _redo_lane(calls):
    """A check piece that sends page/sales back exactly once, as delivery does."""

    def check_work(given):
        calls.append(given.unit.name)
        if len(calls) == 1:
            return Failed("the sales page check failed", redo="page/sales")
        return given.save("checked")

    unit = Unit("check/sales", "sales_page", "local", "pages/check-sales.json",
                check_work, needs=("page/sales",))
    return lane([unit])


def _real_run(tmp_path, monkeypatch, *, sales, checkout=KEPT_CHECKOUT, writer=None, redo=False):
    """One real Runner run to done, Signature picked, briefs handed over first."""
    run_dir = H.make_run(tmp_path, asked=("sales_page", "checkout_page"))
    with RunFolder(run_dir) as folder:
        folder.update(pages="signature")
    assert page_brief.hand_off_signature_pages(run_dir)["status"] == "handed_off"
    (run_dir / "pages").mkdir(parents=True, exist_ok=True)
    (run_dir / "pages" / "sales.html").write_bytes(sales)
    (run_dir / "pages" / "checkout.html").write_bytes(checkout)
    H.install_fake_kie(monkeypatch, H.FakeKie())
    calls: list = []
    modules = [H.FakePlanLane(), pages_lane, signature_lane]
    if redo:
        modules.append(_redo_lane(calls))
    runner = Runner(run_dir, modules=modules, writer=writer or H.FakeWriter(),
                    provider_limit=100, safe_width=H.FakeRoom(), money=MoneyGuard(100.0),
                    tick_seconds=0.01, idle_seconds=0.05)
    summary = H.run_runner(runner, timeout=90)
    return run_dir, summary, modules, calls


def _restart(run_dir, modules):
    runner = Runner(run_dir, modules=modules, writer=H.FakeWriter(),
                    provider_limit=100, safe_width=H.FakeRoom(), money=MoneyGuard(100.0),
                    tick_seconds=0.01, idle_seconds=0.05)
    return H.run_runner(runner, timeout=30)


def test_r3_kept_pages_stay_kept_after_restart_and_delivery_says_so(tmp_path, monkeypatch):
    run_dir, summary, modules, _calls = _real_run(tmp_path, monkeypatch, sales=KEPT_SALES)
    assert summary["state"] == "done", summary
    # The real ledger now holds the runner's own done lines for the kept pages.
    done = [l for l in read_lines(run_dir / "ledger.jsonl")
            if l.get("event") == "done" and l.get("unit") == "page/sales"]
    assert done, "precondition: the runner wrote its done line for the keeping"
    assert (run_dir / "pages" / "sales.html").read_bytes() == KEPT_SALES

    notes = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "These are the simple pages." not in notes, notes
    assert "kept as they are" in notes, notes

    summary2 = _restart(run_dir, modules)
    assert summary2["state"] == "done", summary2
    assert (run_dir / "pages" / "sales.html").read_bytes() == KEPT_SALES
    assert (run_dir / "pages" / "checkout.html").read_bytes() == KEPT_CHECKOUT
    notes2 = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "These are the simple pages." not in notes2, notes2
    assert "kept as they are" in notes2, notes2


def test_r3_a_second_making_never_overwrites_a_kept_signature_page(tmp_path, monkeypatch):
    run_dir, summary, _modules, calls = _real_run(tmp_path, monkeypatch, sales=KEPT_SALES, redo=True)
    assert summary["state"] == "done", summary
    assert len(calls) == 2, "the check really sent the page back for a second making"
    assert (run_dir / "pages" / "sales.html").read_bytes() == KEPT_SALES


def test_r3_a_page_the_run_made_is_made_again_when_sent_back(tmp_path, monkeypatch):
    writer = H.FakeWriter(replies={
        "sales": dict(H.PAGE_REPLIES["sales"], headline="NEWFROMRUNNER321")})
    run_dir, summary, _modules, calls = _real_run(
        tmp_path, monkeypatch, sales=SIMPLE_SALES, writer=writer, redo=True)
    assert summary["state"] == "done", summary
    assert len(calls) == 2, "the check really sent the page back for a second making"
    html = (run_dir / "pages" / "sales.html").read_text(encoding="utf-8")
    assert "NEWFROMRUNNER321" in html, "the run's own simple page is made again with the new words"
    assert "ZHC-SC-" in html
