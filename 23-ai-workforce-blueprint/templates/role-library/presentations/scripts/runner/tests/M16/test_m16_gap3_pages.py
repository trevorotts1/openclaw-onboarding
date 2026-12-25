"""M16 GAP 3 (R35/AT35): the run hands Signature page briefs over by itself.

Real runner, real pages lane, fake writer and fake picture service (U18 harness). No program in
Skills 71/79/82 makes a finished page from the brief alone, so the run keeps making its simple
pages and the delivery says so in plain words.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
U18 = HERE.parent / "U18"
sys.path[:0] = [str(SCRIPTS), str(HERE), str(U18)]

import harness as H  # noqa: E402
from harness import pages_lane  # noqa: E402
import page_brief  # noqa: E402
from runner import deliver  # noqa: E402
from runner.lanes import signature_pages as signature_lane  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402

SKILLS = ("71-blackceo-signature-page", "79-signature-order-form", "82-signature-thank-you")


def _run_with_pages(tmp_path, monkeypatch, pages):
    run_dir = H.make_run(tmp_path, asked=("sales_page", "checkout_page"))
    if pages is not None:
        with RunFolder(run_dir) as folder:
            folder.update(pages=pages)
    H.install_fake_kie(monkeypatch, H.FakeKie())
    runner = Runner(run_dir, modules=[H.FakePlanLane(), pages_lane, signature_lane],
                    writer=H.FakeWriter(), provider_limit=100, safe_width=H.FakeRoom(),
                    money=MoneyGuard(100.0), tick_seconds=0.01, idle_seconds=0.05)
    summary = H.run_runner(runner, timeout=90)
    return run_dir, summary


def test_gap3_signature_picked_run_hands_briefs_over_by_itself(tmp_path, monkeypatch):
    run_dir, summary = _run_with_pages(tmp_path, monkeypatch, "signature")
    assert summary["state"] == "done", summary
    for skill in SKILLS:
        brief_file = run_dir / "working" / "skills" / skill / "page-brief.json"
        assert brief_file.is_file(), skill
        brief = page_brief.read_skill_page_brief(run_dir / "working" / "skills" / skill, skill=skill)
        assert brief["skill"] == skill
    assert (run_dir / "pages" / "sales.html").is_file(), "simple pages are still made"
    receipt = json.loads((run_dir / "pages" / "signature-brief.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "handed_off" and len(receipt["written"]) == 3


def test_gap3_delivery_says_simple_pages_and_where_the_signature_brief_is(tmp_path, monkeypatch):
    run_dir, summary = _run_with_pages(tmp_path, monkeypatch, "signature")
    assert summary["state"] == "done", summary
    notes = deliver._notes(run_dir, "sales_page")
    joined = " ".join(notes)
    assert "simple pages" in joined.lower(), notes
    assert "Signature page brief is ready" in joined, notes
    assert "working/skills" in joined, notes


def test_gap3_simple_picked_writes_no_briefs(tmp_path, monkeypatch):
    run_dir, summary = _run_with_pages(tmp_path, monkeypatch, "simple")
    assert summary["state"] == "done", summary
    assert list(run_dir.glob("working/skills/*/page-brief.json")) == []
    assert (run_dir / "pages" / "sales.html").is_file()


def _fail_hand_off(run_dir, repo_root=None):
    raise RuntimeError("the hand-off is broken")


def test_gap3_never_picked_kind_failed_hand_off_is_not_told_to_the_person(tmp_path, monkeypatch):
    monkeypatch.setattr(page_brief, "hand_off_signature_pages", _fail_hand_off)
    run_dir, summary = _run_with_pages(tmp_path, monkeypatch, None)
    assert summary["state"] == "done", summary
    assert (run_dir / "pages" / "sales.html").is_file(), "simple pages are still made"
    joined = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "could not get your Signature page brief ready" not in joined, joined


def test_gap3_explicit_signature_failed_hand_off_is_told_to_the_person(tmp_path, monkeypatch):
    monkeypatch.setattr(page_brief, "hand_off_signature_pages", _fail_hand_off)
    run_dir, summary = _run_with_pages(tmp_path, monkeypatch, "signature")
    assert summary["state"] == "done", summary
    joined = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "could not get your Signature page brief ready" in joined, joined


def test_gap3_finished_signature_page_is_not_overwritten_by_a_simple_one(tmp_path):
    run_dir = H.make_run(tmp_path, asked=("sales_page", "checkout_page"))
    with RunFolder(run_dir) as folder:
        folder.update(pages="signature")
    handed = page_brief.hand_off_signature_pages(run_dir)
    assert handed["status"] == "handed_off"
    signature_page = run_dir / "pages" / "sales.html"
    signature_page.write_text("<html><body>SIGNATURE PAGE BODY</body></html>\n", encoding="utf-8")
    H.write_copy(run_dir, "sales")
    H.write_design(run_dir, "sales")
    unit = H.unit_named(run_dir, "page/sales", asked=("sales_page", "checkout_page"))
    result = H.run_unit(unit, run_dir, H.FakeWriter())
    assert result is not None
    assert signature_page.read_text(encoding="utf-8") == "<html><body>SIGNATURE PAGE BODY</body></html>\n"
