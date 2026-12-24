"""U20 lane contract: unit names, lanes, kinds, files; and the bundle step says done only when
every extras deliverable passes its own R53 done rule (AT55)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402


def make_all_good(tmp_path):
    run_dir = H.make_run(tmp_path)
    manifest = extras.workbook_outline(run_dir)
    for i in range(1, manifest["page_count"] + 1):
        (run_dir / "extras" / ("workbook-page-%03d.png" % i)).write_bytes(H.png_bytes())
    H.image_pdf(run_dir / "extras" / "workbook.pdf", manifest["page_count"])
    H.image_pdf(run_dir / "extras" / "workbook-fillable.pdf", manifest["page_count"])
    png = run_dir / "extras" / "infographic.png"
    png.write_bytes(H.png_bytes(1440, 2560))
    (run_dir / "checks" / "infographic-check.json").write_text(
        json.dumps({"pass": True, "sha256": extras._sha256(png), "notes": "looks right"}), encoding="utf-8")
    for item in extras.email_plan(run_dir, ["workbook", "infographic", "emails", "motion"]):
        (run_dir / "extras" / ("email-%03d.json" % item["number"])).write_text(
            json.dumps({"subject": "Subject", "body": "A real body."}), encoding="utf-8")
    for number in extras.motion_slides(run_dir):
        (run_dir / "extras" / ("motion-slide-%03d.mp4" % number)).write_bytes(b"fake clip")
    return run_dir


def test_lane_declares_the_contract_units_for_the_asked_lanes(tmp_path):
    run_dir = H.make_run(tmp_path)
    assert tuple(getattr(extras, "AFTER", ())) == ("plan/outline",)
    units = extras.units(run_dir, ["workbook", "infographic", "emails", "motion"])
    by_name = {u.name: u for u in units}
    assert len(units) == 30
    # Workbook: one picture unit per outline page plus the two PDFs.
    assert by_name["workbook/page-001"].kind == "picture"
    assert by_name["workbook/page-001"].makes == "extras/workbook-page-001.png"
    assert by_name["workbook/page-001"].needs == ("plan/outline", "plan/offer")
    assert by_name["workbook/page-002"].needs == ("plan/outline", "plan/offer", "workbook/page-001")
    assert by_name["workbook/pdf"].makes == "extras/workbook.pdf"
    assert by_name["workbook/pdf"].heavy == "workbook"
    assert by_name["workbook/fillable"].makes == "extras/workbook-fillable.pdf"
    # Infographic: the picture and its check.
    assert by_name["infographic/main"].lane == "infographic"
    assert by_name["infographic/main"].kind == "picture"
    assert by_name["infographic/main"].makes == "extras/infographic.png"
    assert by_name["infographic_check/main"].kind == "check"
    assert by_name["infographic_check/main"].makes == "checks/infographic-check.json"
    assert "infographic/main" in by_name["infographic_check/main"].needs
    # Emails: the count Skill 50 asks for.
    assert by_name["email/email-001"].lane == "emails" and by_name["email/email-001"].kind == "bulk"
    assert by_name["email/email-001"].makes == "extras/email-001.json"
    assert "email/email-012" in by_name and "email/email-013" not in by_name
    # Motion: one clip per chosen slide.
    assert by_name["motion/slide-001"].lane == "motion"
    assert by_name["motion/slide-001"].kind == "local"
    assert by_name["motion/slide-001"].heavy == "clip"
    assert by_name["motion/slide-001"].makes == "extras/motion-slide-001.mp4"
    assert "motion/slide-003" in by_name
    # Every unit passes the contract's own validation.
    assert all(isinstance(u, unit_api.Unit) for u in units)


def test_units_follow_the_asked_lanes_only(tmp_path):
    run_dir = H.make_run(tmp_path)
    assert extras.units(run_dir, []) == []
    assert {u.lane for u in extras.units(run_dir, ["workbook"])} == {"workbook"}
    assert {u.lane for u in extras.units(run_dir, ["infographic"])} == {"infographic"}
    assert {u.lane for u in extras.units(run_dir, ["emails"])} == {"emails"}
    assert {u.lane for u in extras.units(run_dir, ["motion"])} == {"motion"}


def test_bundle_step_is_done_only_when_every_rule_passes(tmp_path, monkeypatch):
    run_dir = make_all_good(tmp_path)
    monkeypatch.setattr(extras, "probe_clip", lambda path: (True, "ok"))
    assert extras.verify(run_dir, ["workbook", "infographic", "emails", "motion"]) == []

    # Every row breaks when its own rule breaks; the lane is not done.
    (run_dir / "extras" / "workbook.pdf").unlink()
    H.image_pdf(run_dir / "extras" / "workbook.pdf", 3)  # 3 pages for a 12-page outline
    (run_dir / "extras" / "email-004.json").write_text(
        json.dumps({"subject": "Hi", "body": ""}), encoding="utf-8")
    (run_dir / "extras" / "infographic.png").write_bytes(H.png_bytes(1920, 1080))
    monkeypatch.setattr(extras, "probe_clip",
                        lambda path: (False, "bad") if path.name.endswith("001.mp4") else (True, "ok"))
    problems = extras.verify(run_dir, ["workbook", "infographic", "emails", "motion"])
    units = {p["unit"] for p in problems}
    assert "workbook/pdf" in units
    assert "email/email-004" in units
    assert "infographic/main" in units
    assert "motion/slide-001" in units
    assert "motion/slide-003" not in units


def test_verify_accepts_asked_override(tmp_path):
    run_dir = H.make_run(tmp_path, asked=("workbook",))
    manifest = extras.workbook_outline(run_dir)
    for i in range(1, manifest["page_count"] + 1):
        (run_dir / "extras" / ("workbook-page-%03d.png" % i)).write_bytes(H.png_bytes())
    H.image_pdf(run_dir / "extras" / "workbook.pdf", manifest["page_count"])
    H.image_pdf(run_dir / "extras" / "workbook-fillable.pdf", manifest["page_count"])
    assert extras.verify(run_dir) == []
