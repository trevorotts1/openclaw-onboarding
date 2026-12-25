"""U20-AT55 (workbook row): page count equals the workbook outline; every page has its picture.

A file that exists is not done: a 3-page workbook for a 12-page outline, or a page without a
picture, fails the rule, the lane is not done, and the unit is rebuilt.
"""
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
import workbook_builder as wb  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402


def run_unit(unit, run_dir, run_program=None, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=None,
                  write_line=lambda line: None,
                  run_program=run_program or (lambda argv: subprocess.CompletedProcess(argv, 1, "", "no program")),
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir, asked=("workbook",)):
    for unit in extras.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def test_workbook_outline_is_twelve_pages_for_three_teaching_steps(tmp_path):
    run_dir = H.make_run(tmp_path)
    manifest = extras.workbook_outline(run_dir)
    assert manifest["page_count"] == 12
    assert len(manifest["pages"]) == 12
    assert len({page["id"] for page in manifest["pages"]}) == 12
    # The cover is text-to-image; every page has content and at least one field.
    assert manifest["pages"][0]["mode"] == "t2i"
    assert all(page["content"] and page["fields"] for page in manifest["pages"])


def test_a_good_workbook_passes_the_done_rule(tmp_path):
    run_dir = H.make_run(tmp_path)
    pdf = run_dir / "extras" / "workbook.pdf"
    H.image_pdf(pdf, 12)
    assert extras.workbook_pdf_problems(pdf, 12) == []


def test_three_page_workbook_for_a_twelve_page_outline_is_not_done(tmp_path):
    run_dir = H.make_run(tmp_path)
    for i in range(1, 13):
        (run_dir / "extras" / ("workbook-page-%03d.png" % i)).write_bytes(H.png_bytes())
    pdf = run_dir / "extras" / "workbook.pdf"
    H.image_pdf(pdf, 3)
    issues = extras.workbook_pdf_problems(pdf, 12)
    assert issues and "3 pages" in issues[0] and "12" in issues[0]
    (run_dir / "extras" / "workbook-fillable.pdf").write_bytes(pdf.read_bytes())
    problems = extras.verify(run_dir, ["workbook"])
    units = {p["unit"] for p in problems}
    assert {"workbook/pdf", "workbook/fillable"} <= units
    assert not any(p["unit"].startswith("workbook/page-001") for p in problems)


def test_workbook_page_without_a_picture_breaks_the_rule(tmp_path):
    run_dir = H.make_run(tmp_path)
    pdf = run_dir / "extras" / "workbook.pdf"
    H.image_pdf(pdf, 12, blank_pages=(5,))
    issues = extras.workbook_pdf_problems(pdf, 12)
    assert issues == ["page 5 has no picture"]


def test_workbook_pdf_unit_is_rebuilt_after_a_short_workbook(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("workbook",))
    calls = {"assembly": 0}
    lock = threading.Lock()

    def fake_program(argv):
        if argv[2] == "-c" and "workbook_builder" in argv[4]:
            manifest_path, out_path = Path(argv[5]), Path(argv[7])
            page_count = json.loads(manifest_path.read_text(encoding="utf-8"))["page_count"]
            with lock:
                calls["assembly"] += 1
                number = calls["assembly"]
            # First workbook that comes back is the wrong size: 3 pages for a 12-page outline.
            H.image_pdf(out_path, 3 if number == 1 else page_count)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "unexpected program")

    writer_units = extras.units(run_dir, ["workbook"])
    assert len(writer_units) == 14
    problems = extras.verify(run_dir, ["workbook"])
    assert problems, "nothing is made yet, so the lane cannot be done"

    # Page pictures are already in place; hand the PDF unit a 3-page workbook first.
    for i in range(1, 13):
        (run_dir / "extras" / ("workbook-page-%03d.png" % i)).write_bytes(H.png_bytes())
    unit = unit_named("workbook/pdf", run_dir)
    first = run_unit(unit, run_dir, run_program=fake_program)
    assert isinstance(first, unit_api.Failed)
    assert H.plain(first.reason), first.reason
    assert "3 pages" in first.reason and "12" in first.reason
    assert not (run_dir / "extras" / "workbook.pdf").exists()
    assert extras.verify(run_dir, ["workbook"]), "lane is not done while the workbook is short"

    # Rebuilt: the next try writes the full 12-page workbook.
    rebuilt = run_unit(unit, run_dir, last_reason=first.reason, run_program=fake_program)
    assert isinstance(rebuilt, unit_api.Done), getattr(rebuilt, "reason", rebuilt)
    assert extras.workbook_pdf_problems(run_dir / "extras" / "workbook.pdf", 12) == []


def test_a_bad_workbook_page_picture_fails_and_is_rebuilt(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
    monkeypatch.setattr(wb, "_load_api_key", lambda: "fake-kie-key")
    counter = {"submits": 0}
    lock = threading.Lock()

    def submit(payload, key, turn_taken=False):
        with lock:
            counter["submits"] += 1
            return "task-%d" % counter["submits"]

    def http(method, url, key, body=None):
        return {"data": {"state": "success",
                         "resultJson": json.dumps({"resultUrls": ["https://cdn.example/page.png"]})}}

    def download(url, dest):
        dest = Path(dest)
        # First picture comes back broken (exists, not a PNG); the rebuilt one is good.
        dest.write_bytes(b"not a png at all" if counter["submits"] == 1 else H.png_bytes())
        return dest.stat().st_size

    monkeypatch.setattr(wb, "submit_page", submit)
    monkeypatch.setattr(wb, "_http_json", http)
    monkeypatch.setattr(wb, "download", download)

    unit = unit_named("workbook/page-001", run_dir)
    first = run_unit(unit, run_dir)
    assert isinstance(first, unit_api.Failed)
    assert H.plain(first.reason), first.reason
    assert not (run_dir / "extras" / "workbook-page-001.png").exists()

    second = run_unit(unit, run_dir, last_reason=first.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert extras._png_ok(run_dir / "extras" / "workbook-page-001.png")
    ref = json.loads((run_dir / "extras" / "workbook-ref.json").read_text(encoding="utf-8"))
    assert ref["result_url"] == "https://cdn.example/page.png"


def test_runner_builds_the_whole_workbook_lane_and_rebuilds_a_short_workbook(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("workbook",))
    lock = threading.Lock()
    state = {"submits": 0, "assembly": 0}

    monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
    monkeypatch.setattr(wb, "_load_api_key", lambda: "fake-kie-key")

    def submit(payload, key, turn_taken=False):
        with lock:
            state["submits"] += 1
            return "task-%d" % state["submits"]

    def http(method, url, key, body=None):
        return {"data": {"state": "success",
                         "resultJson": json.dumps({"resultUrls": ["https://cdn.example/page.png"]})}}

    def download(url, dest):
        Path(dest).write_bytes(H.png_bytes())
        return Path(dest).stat().st_size

    def fake_program(argv):
        if "workbook_builder" in argv[4]:
            manifest_path, out_path = Path(argv[5]), Path(argv[7])
            page_count = json.loads(manifest_path.read_text(encoding="utf-8"))["page_count"]
            with lock:
                state["assembly"] += 1
                number = state["assembly"]
            H.image_pdf(out_path, 3 if number == 1 else page_count)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "unexpected program")

    monkeypatch.setattr(wb, "submit_page", submit)
    monkeypatch.setattr(wb, "_http_json", http)
    monkeypatch.setattr(wb, "download", download)
    monkeypatch.setattr(extras, "_run", lambda given, argv: fake_program(argv))

    runner = Runner(run_dir, modules=[H.plan_module(), extras], writer=None, provider_limit=200,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    lines = read_lines(run_dir / "ledger.jsonl")
    failed = [l for l in lines if l["event"] == "failed"]
    assert failed and failed[0]["unit"] in ("workbook/pdf", "workbook/fillable")
    assert H.plain(failed[0]["reason"]), failed[0]["reason"]
    assert "3 pages" in failed[0]["reason"] and "12" in failed[0]["reason"]
    retried = failed[0]["unit"]
    started = [l for l in lines if l["event"] == "started" and l["unit"] == retried]
    assert len(started) >= 2, "the short workbook unit was rebuilt"
    assert len(extras.workbook_pdf_problems(run_dir / "extras" / "workbook.pdf", 12)) == 0
    assert pack_ok(run_dir / "extras" / "workbook-fillable.pdf")
    assert extras.verify(run_dir, ["workbook"]) == []
    assert state["submits"] == 12, "one picture per workbook outline page"


def pack_ok(pdf):
    return len(extras.workbook_pdf_problems(pdf, 12)) == 0


def test_refused_workbook_start_carries_tag_and_next_try_never_double_pays(tmp_path, monkeypatch):
    # U20-D1: a refused workbook start closes its tag; the next try (which the
    # runner hands no open_tag, because the failed line carried the tag) must
    # not send possible_double_pay.
    run_dir = H.make_run(tmp_path)
    monkeypatch.setattr(extras, "_take_turn", lambda key, kind="workbook": None)
    monkeypatch.setattr(extras, "_release_turn", lambda lease: None)
    monkeypatch.setattr(wb, "_load_api_key", lambda: "fake-kie-key")
    state = {"refuse": True}

    def submit(payload, key, turn_taken=False):
        if state["refuse"]:
            raise RuntimeError("HTTP 402 balance gone")
        return "task-1"

    def http(method, url, key, body=None):
        return {"data": {"state": "success",
                         "resultJson": json.dumps({"resultUrls": ["https://cdn.example/page.png"]})}}

    def download(url, dest):
        dest = Path(dest)
        dest.write_bytes(H.png_bytes())
        return dest.stat().st_size

    monkeypatch.setattr(wb, "submit_page", submit)
    monkeypatch.setattr(wb, "_http_json", http)
    monkeypatch.setattr(wb, "download", download)

    unit = unit_named("workbook/page-001", run_dir)
    lines = []
    first = run_unit(unit, run_dir, write_line=lines.append)
    assert isinstance(first, unit_api.Failed)
    submitting = [l for l in lines if l["event"] == "submitting"]
    assert len(submitting) == 1 and first.tag == submitting[0]["tag"]
    assert first.ask == "credits_out"
    assert not (run_dir / "extras" / "workbook-page-001.png").exists()

    state["refuse"] = False
    lines2 = []
    second = run_unit(unit, run_dir, last_reason=first.reason, open_tag=None,
                      write_line=lines2.append)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert [l for l in lines2 if l["event"] == "possible_double_pay"] == []
