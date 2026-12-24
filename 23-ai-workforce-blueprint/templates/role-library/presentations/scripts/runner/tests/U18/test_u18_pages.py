"""U18: the pages lane. Sales, checkout and VSL copy units; page designs through the one shared
KIE counter; HTML with the existing builders; the lane starts when offer and outline exist (AT31)."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import pages_lane  # noqa: E402
import checkout_form_builder as cfb  # noqa: E402
import kie_generate  # noqa: E402
import page_brief  # noqa: E402
import sales_checkout_builder as scb  # noqa: E402
import vsl_builder as vb  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner, discover_lanes  # noqa: E402


def plain(reason):
    """A reason a person reads: plain words, no codes, no paths, ends on a next step."""
    assert reason.strip().endswith("."), reason
    assert not re.search(r"AF-[A-Z]", reason), reason
    assert "/" not in reason and "\\" not in reason, reason
    assert not re.search(r"https?://", reason), reason
    assert "try" in reason.lower() or "fix" in reason.lower(), reason


def pos(ops, wanted):
    return next(i for i, op in enumerate(ops) if wanted(op))


# The lane contract.

def test_pages_lane_declares_contract_units_and_follows_asked(tmp_path):
    run_dir = H.make_run(tmp_path)
    assert tuple(getattr(pages_lane, "AFTER", ())) == ()
    assert pages_lane.PAGE_ROLES == tuple(page_brief.PAGE_TYPES) == ("sales", "checkout", "vsl")

    units = pages_lane.units(run_dir, ["sales_page", "checkout_page", "vsl_page"])
    assert [u.name for u in units] == [
        "page_copy/sales", "page_design/sales", "page/sales",
        "page_copy/checkout", "page_design/checkout", "page/checkout",
        "page_copy/vsl", "page_design/vsl", "page/vsl",
    ]
    by_name = {u.name: u for u in units}
    for role in ("sales", "checkout", "vsl"):
        copy_u = by_name["page_copy/%s" % role]
        assert (copy_u.lane, copy_u.kind, copy_u.makes, copy_u.needs) == (
            "%s_page" % role, "bulk", "copy/page-%s.json" % role, ("plan/outline", "plan/offer"))
        design_u = by_name["page_design/%s" % role]
        assert (design_u.lane, design_u.kind, design_u.makes, design_u.needs) == (
            "%s_page" % role, "picture", "renders/page-%s.png" % role, ("page_copy/%s" % role,))
        page_u = by_name["page/%s" % role]
        assert (page_u.lane, page_u.kind, page_u.makes, page_u.needs) == (
            "%s_page" % role, "local", "pages/%s.html" % role,
            ("page_copy/%s" % role, "page_design/%s" % role))

    assert pages_lane.units(run_dir, []) == []
    only_vsl = pages_lane.units(run_dir, ["vsl_page"])
    assert [u.name for u in only_vsl] == ["page_copy/vsl", "page_design/vsl", "page/vsl"]

    one = tmp_path / "lanes"
    one.mkdir()
    shutil.copy(SCRIPTS / "runner/lanes/pages.py", one / "pages.py")
    modules = discover_lanes(one)
    assert len(modules) == 1
    assert pages_lane.units(run_dir, ["sales_page"])[0].name == "page_copy/sales"
    assert [u.name for u in modules[0].units(run_dir, ["sales_page"])] == [
        "page_copy/sales", "page_design/sales", "page/sales"]


# U18-AT31: in the ledger, the first page-copy unit starts before the last slide-copy unit ends.

def test_at31_first_page_copy_starts_before_last_slide_copy_ends(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("deck", "sales_page", "checkout_page", "vsl_page"))
    kg = H.install_fake_kie(monkeypatch, H.FakeKie())
    writer = H.AT31Writer()
    runner = Runner(run_dir, modules=[H.FakePlanLane(), H.FakeDeckCopyLane(4), pages_lane],
                    writer=writer, provider_limit=100, safe_width=H.FakeRoom(),
                    money=MoneyGuard(50.0))
    summary = H.run_runner(runner, timeout=120)
    assert summary["state"] == "done", summary

    lines = read_lines(run_dir / "ledger.jsonl")
    page_started = [i for i, line in enumerate(lines)
                    if line["event"] == "started" and line["unit"].startswith("page_copy/")]
    slide_done = [i for i, line in enumerate(lines)
                  if line["event"] == "done" and line["unit"].startswith("copy/slide-")]
    assert page_started, "no page-copy unit started"
    assert len(slide_done) == 4, slide_done
    assert page_started[0] < slide_done[-1], (
        "the first page-copy unit started after the last slide-copy unit ended")
    assert len(writer.calls) == 7, "four slide copies and three page copies should each call the writer"
    for role in ("sales", "checkout", "vsl"):
        assert (run_dir / "pages" / ("%s.html" % role)).stat().st_size > 0
    submitted = sorted(op[1] for op in kg.ops if op[0] == "submit")
    assert submitted == ["page-checkout", "page-sales", "page-vsl"]


# Copy units.

@pytest.mark.parametrize("role", ["sales", "checkout", "vsl"])
def test_copy_unit_writes_page_copy_with_the_bulk_writer(tmp_path, role):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter()
    unit = H.unit_named(run_dir, "page_copy/%s" % role)
    assert unit.kind == "bulk"
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 1 and writer.calls[0]["shared"].strip()
    own = writer.calls[0]["own"]
    assert H.OFFER in own and H.PROMISE in own and H.PRICE in own
    saved = (run_dir / unit.makes).read_text(encoding="utf-8")
    data = json.loads(saved)
    assert data["page"] == role
    for key in pages_lane.PAGE_COPY_FIELDS[role]:
        assert data[key] == H.PAGE_REPLIES[role][key]
    assert str(run_dir) not in saved


def test_copy_unreadable_answer_fails_plainly_and_the_retry_carries_the_reason(tmp_path):
    run_dir = H.make_run(tmp_path)
    writer = H.FakeWriter(replies={"sales": ["I cannot make JSON today",
                                             H.PAGE_REPLIES["sales"]]})
    unit = H.unit_named(run_dir, "page_copy/sales")
    first = H.run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Failed)
    plain(first.reason)
    assert "shape" in first.reason.lower()
    assert not (run_dir / "copy/page-sales.json").exists()
    second = H.run_unit(unit, run_dir, writer, last_reason=first.reason)
    assert isinstance(second, unit_api.Done), getattr(second, "reason", second)
    assert len(writer.calls) == 2
    assert first.reason in writer.calls[1]["own"]


def test_copy_missing_or_unsafe_field_is_failed_plainly(tmp_path):
    run_dir = H.make_run(tmp_path)
    unit = H.unit_named(run_dir, "page_copy/sales")
    missing = dict(H.PAGE_REPLIES["sales"])
    missing.pop("cta")
    result = H.run_unit(unit, run_dir, H.FakeWriter(replies={"sales": missing}))
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "cta" in result.detail

    bad = dict(H.PAGE_REPLIES["sales"], headline="<script>alert(1)</script>")
    result = H.run_unit(unit, run_dir, H.FakeWriter(replies={"sales": bad}))
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert not (run_dir / "copy/page-sales.json").exists()

    blank = dict(H.PAGE_REPLIES["sales"], proof="[proof goes here]")
    result = H.run_unit(unit, run_dir, H.FakeWriter(replies={"sales": blank}))
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)


# Design units: builders + the one shared KIE counter.

@pytest.mark.parametrize("role", ["sales", "checkout", "vsl"])
def test_design_unit_uses_builders_and_the_kie_counter_order(tmp_path, monkeypatch, role):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, role)
    kg = H.install_fake_kie(monkeypatch, H.FakeKie())
    lines = H.Lines(kg.ops)
    unit = H.unit_named(run_dir, "page_design/%s" % role)
    assert unit.kind == "picture"
    result = H.run_unit(unit, run_dir, None, write_line=lines)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert (run_dir / unit.makes).read_bytes() == H.PNG

    entry = kg.last_entry
    assert entry["slide"] == "page-%s" % role and entry["mode"] == "t2i"
    assert entry["aspect_ratio"] == (vb.ASPECT_RATIO if role == "vsl" else scb.ASPECT_RATIO)
    assert entry["resolution"] == (vb.RESOLUTION if role == "vsl" else scb.RESOLUTION)
    fields = {"headline": H.PAGE_REPLIES[role]["headline"],
              "subhead": H.PAGE_REPLIES[role]["subhead"],
              "cta": H.PAGE_REPLIES[role]["cta"]}
    checker = vb if role == "vsl" else scb
    checker.assert_content_in_prompt("page-%s-hero" % role, fields, entry["prompt"])
    checker._assert_prompt_band(entry["prompt"], "page-%s-hero" % role)

    # counter turn and write-first order: acquire -> submitting -> submit -> submitted -> look -> fetch
    ops = kg.ops
    assert pos(ops, lambda o: o[0] == "acquire") < pos(ops, lambda o: o == ("line", "submitting"))
    assert pos(ops, lambda o: o == ("line", "submitting")) < pos(ops, lambda o: o[0] == "submit")
    assert pos(ops, lambda o: o[0] == "submit") < pos(ops, lambda o: o == ("line", "submitted"))
    assert pos(ops, lambda o: o == ("line", "submitted")) < pos(ops, lambda o: o[0] == "look")
    assert pos(ops, lambda o: o[0] == "look") < pos(ops, lambda o: o[0] == "fetch")
    assert ("answer", 200, "fake-kie-key-for-tests") in ops
    assert ("release", ("lease", "fake-kie-key-for-tests")) in ops

    data = lines.lines
    assert [line["event"] for line in data] == ["submitting", "submitted"]
    assert data[0]["tag"] and data[1]["tag"] == data[0]["tag"]
    assert data[1]["task_id"] == "task-page-1"
    assert "fake-kie-key" not in json.dumps(data)
    assert str(run_dir) not in json.dumps(data)


def test_default_kie_turn_is_a_page_design_turn_on_the_shared_counter(monkeypatch):
    from presentation_job import governor
    calls = []

    def acquire(*args, **kwargs):
        calls.append(("acquire", args, kwargs))
        return "lease-x"

    monkeypatch.setattr(governor, "acquire", acquire)
    monkeypatch.setattr(governor, "release", lambda lease: calls.append(("release", lease)))
    lease = pages_lane._acquire_kie_turn("fake-key-for-counter-test")
    pages_lane._release_kie_turn(lease)
    assert lease == "lease-x"
    assert calls[0][0] == "acquire" and calls[0][1][0] == "kie"
    kwargs = calls[0][2]
    assert kwargs.get("kind") == "page_design" and kwargs.get("poll") is False
    assert kwargs.get("key") == "fake-key-for-counter-test"
    assert calls[1] == ("release", "lease-x")


def test_design_slow_down_and_refusals_map_to_contract_failures(tmp_path, monkeypatch):
    cases = [
        (kie_generate.RateLimited("HTTP 429"), "kie", None, 429),
        (kie_generate.AuthError("HTTP 401"), None, "key_refused", 401),
        (kie_generate.CreditsOut("HTTP 402"), None, "credits_out", 402),
    ]
    for exc, hold, ask, code in cases:
        run_dir = H.make_run(tmp_path / ("case-%s" % code))
        H.write_copy(run_dir, "sales")
        kg = H.FakeKie()
        kg.submit_errors = [exc]
        H.install_fake_kie(monkeypatch, kg)
        lines = H.Lines(kg.ops)
        result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None,
                            write_line=lines)
        assert isinstance(result, unit_api.Failed)
        plain(result.reason)
        assert result.hold == hold and result.ask == ask
        assert result.tag and len(result.tag) >= 8
        assert [line["event"] for line in lines.lines] == ["submitting"]
        assert ("answer", code, "fake-kie-key-for-tests") in kg.ops
        assert not (run_dir / "renders/page-sales.png").exists()


def test_design_missing_key_fails_plainly_before_counter_or_ledger(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    monkeypatch.delenv("KIE_API_KEY", raising=False)
    lines = H.Lines()
    result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None,
                        write_line=lines)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "picture key" in result.reason.lower()
    assert lines.lines == []
    assert not (run_dir / "renders/page-sales.png").exists()


def test_design_polls_saved_task_ids_and_sends_possible_double_pay_for_open_tag(tmp_path, monkeypatch):
    # A saved task id is polled, never re-sent.
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    kg = H.FakeKie()
    kg.poll_results["saved-task-9"] = {"state": "success",
                                       "result_url": "https://fake.test/saved.png"}
    H.install_fake_kie(monkeypatch, kg)
    lines = H.Lines(kg.ops)
    result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None,
                        write_line=lines, task_ids=("saved-task-9",), open_tag="tag-open")
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert not any(op[0] == "submit" for op in kg.ops)
    assert lines.lines == []
    assert ("fetch", "https://fake.test/saved.png") in kg.ops

    # An open tag with no id: the service cannot find it by tag, so send once more and say so.
    run_dir2 = H.make_run(tmp_path / "second")
    H.write_copy(run_dir2, "sales")
    kg2 = H.FakeKie()
    kg2.poll_results[kg2.task_ids[0]] = [None, {"state": "success",
                                                "result_url": "https://fake.test/again.png"}]
    H.install_fake_kie(monkeypatch, kg2)
    lines2 = H.Lines(kg2.ops)
    result = H.run_unit(H.unit_named(run_dir2, "page_design/sales"), run_dir2, None,
                        write_line=lines2, open_tag="old-open-tag")
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    events = [line["event"] for line in lines2.lines]
    assert events == ["possible_double_pay", "submitting", "submitted"]
    assert lines2.lines[0]["tag"] == "old-open-tag"
    assert lines2.lines[1]["tag"] != "old-open-tag"
    assert pos(kg2.ops, lambda o: o == ("line", "possible_double_pay")) < \
        pos(kg2.ops, lambda o: o[0] == "submit")
    assert ("wait",) in kg2.ops


def test_design_resends_once_when_overdue_and_uses_first_picture_back(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    kg = H.FakeKie()
    kg.poll_results["task-page-1"] = None  # never finishes
    kg.poll_results["task-page-2"] = {"state": "success",
                                      "result_url": "https://fake.test/second.png"}
    H.install_fake_kie(monkeypatch, kg)
    lines = H.Lines(kg.ops)
    calls = {"overdue": 0}

    def overdue():
        calls["overdue"] += 1
        return calls["overdue"] == 1

    result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None,
                        write_line=lines, overdue=overdue)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert [line["event"] for line in lines.lines] == [
        "submitting", "submitted", "submitting", "resent"]
    assert lines.lines[1]["task_id"] == "task-page-1"
    assert lines.lines[3]["task_id"] == "task-page-2"
    assert lines.lines[2]["tag"] != lines.lines[0]["tag"]
    assert lines.lines[3]["tag"] == lines.lines[2]["tag"]
    assert sum(1 for op in kg.ops if op[0] == "submit") == 2
    assert kg.ops.count(("look", "task-page-1")) >= 1
    assert ("fetch", "https://fake.test/second.png") in kg.ops


def test_design_status_wobble_is_retried_and_a_terminal_failure_fails_plainly(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    kg = H.FakeKie()
    kg.poll_results["task-page-1"] = [RuntimeError("HTTP 500 GET recordInfo"),
                                      {"state": "success",
                                       "result_url": "https://fake.test/after-wobble.png"}]
    H.install_fake_kie(monkeypatch, kg)
    result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert kg.ops.count(("look", "task-page-1")) == 2

    run_dir2 = H.make_run(tmp_path / "terminal")
    H.write_copy(run_dir2, "sales")
    kg2 = H.FakeKie()
    kg2.poll_results["task-page-1"] = RuntimeError(
        "taskId task-page-1: terminal state 'fail'. failCode=500 failMsg=bad")
    H.install_fake_kie(monkeypatch, kg2)
    failed = H.run_unit(H.unit_named(run_dir2, "page_design/sales"), run_dir2, None)
    assert isinstance(failed, unit_api.Failed)
    plain(failed.reason)
    assert "broken" in failed.reason.lower()
    assert not (run_dir2 / "renders/page-sales.png").exists()


def test_design_download_wobble_retries_same_url_without_paying_again(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    kg = H.FakeKie()
    kg.download_errors = [OSError("network blip"), None]
    H.install_fake_kie(monkeypatch, kg)
    lines = H.Lines(kg.ops)
    result = H.run_unit(H.unit_named(run_dir, "page_design/sales"), run_dir, None,
                        write_line=lines)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert sum(1 for op in kg.ops if op[0] == "submit") == 1
    assert sum(1 for op in kg.ops if op[0] == "fetch") == 2
    assert (run_dir / "renders/page-sales.png").read_bytes() == H.PNG


# Page HTML units.

def _prepared(tmp_path):
    run_dir = H.make_run(tmp_path)
    for role in ("sales", "checkout", "vsl"):
        H.write_copy(run_dir, role)
        H.write_design(run_dir, role)
    return run_dir


def test_sales_and_checkout_html_use_the_existing_builders_and_checks(tmp_path):
    run_dir = _prepared(tmp_path)
    for role in ("sales", "checkout"):
        unit = H.unit_named(run_dir, "page/%s" % role)
        assert unit.kind == "local"
        result = H.run_unit(unit, run_dir)
        assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
        html = (run_dir / unit.makes).read_text(encoding="utf-8")
        assert "ZHC-SALES-CHECKOUT-BUILDER" in html
        for value in H.PAGE_REPLIES[role].values():
            assert value in html
        assert '<img src="../renders/page-%s.png"' % role in html
        assert cfb.audit_cta_hrefs(html, page_role=role) == []
        if role == "sales":
            assert 'href="/quiet-habit-checkout"' in html
        else:
            assert 'action="/quiet-habit-checkout"' in html
            boxes = re.findall(r'<input type="checkbox"[^>]*>', html)
            assert len(boxes) == 2 and all("required" in box for box in boxes)
            assert "consent_transactional" in html and "consent_marketing" in html
    # same inputs give the same file
    sales = (run_dir / "pages/sales.html").read_bytes()
    again = H.run_unit(H.unit_named(run_dir, "page/sales"), run_dir)
    assert isinstance(again, unit_api.Done)
    assert (run_dir / "pages/sales.html").read_bytes() == sales


def test_vsl_html_uses_the_vsl_builder_and_a_real_button_route(tmp_path):
    run_dir = _prepared(tmp_path)
    unit = H.unit_named(run_dir, "page/vsl")
    result = H.run_unit(unit, run_dir)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    html = (run_dir / unit.makes).read_text(encoding="utf-8")
    assert "ZHC-VSL-BUILDER" in html
    assert "<video" in html and "quiet-habit-WEBINAR.mp4" in html
    assert 'href="#"' not in html
    assert 'href="/quiet-habit-checkout"' in html
    for value in H.PAGE_REPLIES["vsl"].values():
        assert value in html
    assert 'name="consent_email"' in html and 'name="consent_sms_voice"' in html
    assert cfb.audit_cta_hrefs(html, page_role="sales") == []
    fields = {key: H.PAGE_REPLIES["vsl"][key] for key in ("headline", "subhead", "cta")}
    assert vb._html_content_strings_present(html, fields) == []


def test_page_unit_refuses_missing_design_missing_copy_and_a_foreign_checkout_link(tmp_path):
    run_dir = H.make_run(tmp_path)
    H.write_copy(run_dir, "sales")
    unit = H.unit_named(run_dir, "page/sales")
    missing_design = H.run_unit(unit, run_dir)
    assert isinstance(missing_design, unit_api.Failed)
    plain(missing_design.reason)
    assert "picture" in missing_design.reason.lower()
    assert not (run_dir / "pages/sales.html").exists()

    H.write_design(run_dir, "sales")
    copy_path = run_dir / "copy/page-sales.json"
    good = copy_path.read_text(encoding="utf-8")
    copy_path.write_text(json.dumps({"page": "sales", "headline": "Only a headline"}), encoding="utf-8")
    bad_copy = H.run_unit(unit, run_dir)
    assert isinstance(bad_copy, unit_api.Failed)
    plain(bad_copy.reason)
    assert not (run_dir / "pages/sales.html").exists()
    copy_path.write_text(good, encoding="utf-8")

    intake = json.loads((run_dir / "plan/intake.json").read_text(encoding="utf-8"))
    intake["deck_brief"] = {"APPROVED_CHECKOUT_URL": "https://pay.other-shop.test/other/checkout"}
    (run_dir / "plan/intake.json").write_text(json.dumps(intake), encoding="utf-8")
    foreign = H.run_unit(unit, run_dir)
    assert isinstance(foreign, unit_api.Failed)
    plain(foreign.reason)
    assert "checkout link" in foreign.reason.lower()
    assert not (run_dir / "pages/sales.html").exists()


def test_same_copy_unit_gives_the_same_file(tmp_path):
    run_dir = H.make_run(tmp_path)
    unit = H.unit_named(run_dir, "page_copy/checkout")
    writer = H.FakeWriter()
    first = H.run_unit(unit, run_dir, writer)
    assert isinstance(first, unit_api.Done)
    bytes_one = (run_dir / unit.makes).read_bytes()
    second = H.run_unit(unit, run_dir, writer)
    assert isinstance(second, unit_api.Done)
    assert (run_dir / unit.makes).read_bytes() == bytes_one


# The whole three page lanes run through the real runner.

def test_runner_runs_all_three_page_lanes_to_done(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    H.install_fake_kie(monkeypatch, H.FakeKie())
    writer = H.FakeWriter()
    runner = Runner(run_dir, modules=[H.FakePlanLane(), pages_lane], writer=writer,
                    provider_limit=50, safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = H.run_runner(runner)
    assert summary["state"] == "done", summary
    units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
    for role in ("sales", "checkout", "vsl"):
        for name, makes in (("page_copy/%s" % role, "copy/page-%s.json" % role),
                            ("page_design/%s" % role, "renders/page-%s.png" % role),
                            ("page/%s" % role, "pages/%s.html" % role)):
            assert units[name]["state"] == "done" and units[name]["file"] == makes
            assert (run_dir / makes).stat().st_size > 0
    done = [line for line in read_lines(run_dir / "ledger.jsonl") if line["event"] == "done"]
    assert len([line for line in done if line["unit"].startswith("page/")]) == 3


# The answer U18 writes down for the 04 Part 3 UNDETERMINED row.

def test_simple_builder_cannot_make_a_page_with_no_checkout():
    """Answer: no. The simple builder always builds the sales and checkout pages as one pair."""
    assert scb.resolve_sales_checkout_gate({})["decision"] == "defer"
    yes = scb.resolve_sales_checkout_gate({"WANT_SALES_CHECKOUT": "yes"})
    assert yes["decision"] == "build" and set(yes) == {"decision", "detail", "want_raw"}
    # the sales page buttons route to the checkout page
    assert cfb.resolve_cta_href(page_role="sales", deck_slug="quiet-habit") == "/quiet-habit-checkout"
    # the builder knows only two page roles: anything that is not sales is treated as checkout
    assert scb._content_fields_for_page("booking", {}, "Test") == \
        scb._content_fields_for_page("checkout", {}, "Test")
    brand = scb.resolve_brand(Path("/nonexistent"), {})
    html = scb.build_page_html(page_role="sales", brand=brand, client_name="Test",
                               fields={"headline": "Headline", "subhead": "Subhead",
                                       "cta": "Go", "proof": "Proof line"},
                               hero_image_src=None, marker="m", deck_slug="quiet-habit")
    assert 'href="/quiet-habit-checkout"' in html


# Q11 and Q8: no model id, limit, price, operator path or client name in the lane source.

def test_pages_source_carries_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner/lanes/pages.py").read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "opus-chain", "nano-banana", "gpt-image", "sunburst",
                  "flare", "happywan", "2,500", "64,000", "standard_cap", "/volumes/", "/users/",
                  "blackceo", "trevor"):
        assert token not in low, token
    assert not re.search(r"\$\d", source)
