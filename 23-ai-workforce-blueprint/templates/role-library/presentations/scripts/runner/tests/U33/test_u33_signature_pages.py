"""U33 (AT35): Signature pages hand-off between page brief, Skills 71/79/82 and R32.

Offline only: fake Skill 06/44 adapters from the U19 harness; no network, no paid call.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
ROOT = HERE.parents[7]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U19")]

import page_brief  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner import unit_api  # noqa: E402
import ghl_external_installer as installer  # noqa: E402
import harness as U19H  # noqa: E402

SKILLS = page_brief.SIGNATURE_SKILLS


def make_signature_run(tmp_path, *, pages="signature", pages_kind="signature", goal="buy_offer",
                       asked=("sales_page", "checkout_page"), with_offer=True, wants=True):
    path = tmp_path / "run"
    RunFolder.create(path, run="run-1", title="The Quiet Habit Talk", asked=list(asked))
    intake = {
        "deck_slug": "quiet-habit", "company": "Quiet Habit Studio", "goal": goal,
        "offer_name": "The Quiet Habit Course" if with_offer else "",
        "audience": "busy people who want a steady routine",
        "topic": "a small habit that stays",
        "pages_kind": pages_kind,
        "deck_brief": {"TRANSFORMATION_PROMISE": "A steady routine you can keep.",
                       "AUDIENCE": "busy people", "BRAND_PRIMARY": "#1a2b6d"},
        "pre_presentation_capture": {
            "WANT_SALES_CHECKOUT": "yes" if wants else "no",
            "WANT_VSL_PAGE": "yes" if wants else "no",
        },
    }
    (path / "plan" / "intake.json").write_text(json.dumps(intake, indent=2), encoding="utf-8")
    if with_offer:
        (path / "plan" / "offer.json").write_text(json.dumps({
            "title": "The Quiet Habit Talk",
            "offer": {"name": "The Quiet Habit Course", "price": "",
                      "promise": "A steady routine you can keep.",
                      "what_you_get": ["Daily lessons", "A checklist"], "proof": [],
                      "guarantee": "", "close": ""},
            "call_to_action": "Buy my offer",
        }, indent=2), encoding="utf-8")
    (path / "plan" / "outline.json").write_text(json.dumps({
        "title": "The Quiet Habit Talk", "slide_count": 45,
        "arc": {"promise": "A steady routine"}, "slides": [],
    }, indent=2), encoding="utf-8")
    if pages is not None:
        with RunFolder(path) as folder:
            folder.update(pages=pages)
    return path


def load_reader(skill):
    path = ROOT / skill / "scripts" / "read_page_brief.py"
    spec = importlib.util.spec_from_file_location("u33_reader_" + skill.split("-")[0], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---- AT35(a): before the hand-off is live, simple pages only -------------------------------------------

def test_at35a_before_handoff_live_only_simple_pages_are_offered(tmp_path):
    assert page_brief.signature_pages_live(ROOT) is True
    before = tmp_path / "before-live"
    before.mkdir()
    assert page_brief.signature_pages_live(before) is False
    assert page_brief.signature_ready_flags(repo_root=before) == []

    run_dir = make_signature_run(tmp_path, pages="signature", pages_kind="signature")
    choice = page_brief.signature_pages_choice(run_dir, repo_root=before)
    assert choice["live"] is False
    assert choice["choices"] == ["simple"]
    assert choice["picked"] == "simple" and choice["recommended"] == "simple"
    assert choice["labels"] == {"simple": "Simple pages"}
    assert choice["ready"] == []

    handed = page_brief.hand_off_signature_pages(run_dir, repo_root=before)
    assert handed == {"status": "not_live", "written": [], "briefs": []}
    assert not (run_dir / "working" / "skills").exists()


def test_at35a_and_c_real_plan_screen_shows_simple_only_then_signature_picked_for_a_seller():
    proc = subprocess.run(
        ["node", "--test", str(HERE / "test_u33_plan_screen.mjs")],
        cwd=str(ROOT), text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "AT35(a)" in proc.stdout and "AT35(c)" in proc.stdout


# ---- AT35(b): work folders hold the brief; readers read it; R32 installs the output --------------------

def test_at35b_handoff_puts_brief_in_71_79_82_readers_read_it_and_r32_installs_outputs(tmp_path, monkeypatch):
    world = U19H.World(monkeypatch, tmp_path, asked=("sales_page", "checkout_page"))
    run_dir = world.run_dir
    intake = {
        "deck_slug": "quiet-habit", "company": "Quiet Habit Studio", "goal": "buy_offer",
        "offer_name": "The Quiet Habit Course", "audience": "busy people who want a steady routine",
        "topic": "a small habit that stays", "pages_kind": "signature",
        "deck_brief": {"TRANSFORMATION_PROMISE": "A steady routine you can keep.",
                       "AUDIENCE": "busy people", "BRAND_PRIMARY": "#1a2b6d"},
        "pre_presentation_capture": {"WANT_SALES_CHECKOUT": "yes", "WANT_VSL_PAGE": "yes"},
    }
    (run_dir / "plan" / "intake.json").write_text(json.dumps(intake, indent=2), encoding="utf-8")
    (run_dir / "plan" / "offer.json").write_text(json.dumps({
        "title": "The Quiet Habit Talk",
        "offer": {"name": "The Quiet Habit Course", "price": "",
                  "promise": "A steady routine you can keep.",
                  "what_you_get": ["Daily lessons"], "proof": [], "guarantee": "", "close": ""},
    }, indent=2), encoding="utf-8")
    (run_dir / "plan" / "outline.json").write_text(json.dumps({
        "title": "The Quiet Habit Talk", "slide_count": 45, "slides": [],
    }, indent=2), encoding="utf-8")
    with RunFolder(run_dir) as folder:
        folder.update(pages="signature")

    handed = page_brief.hand_off_signature_pages(run_dir)
    assert handed["status"] == "handed_off"
    assert len(handed["written"]) == 3
    first_bytes = {}
    for skill, page, output in SKILLS:
        brief_file = run_dir / "working" / "skills" / skill / "page-brief.json"
        assert brief_file.is_file(), skill
        first_bytes[skill] = brief_file.read_bytes()
        reader = load_reader(skill)
        brief = reader.read_page_brief(run_dir)  # a run folder works too
        assert brief == json.loads(brief_file.read_text(encoding="utf-8"))
        assert brief["skill"] == skill and brief["page"] == page and brief["output"] == output
        assert brief["run_id"] == "run-1" and brief["deck_slug"] == "quiet-habit"
        assert brief["offer"]["name"] == "The Quiet Habit Course"
        assert brief["publish"] == {"draft_first": True, "may_publish": False}
        assert brief["provenance"]["source_artifacts"]
    # A second hand-off makes the same bytes (safe to run again).
    assert page_brief.hand_off_signature_pages(run_dir)["status"] == "handed_off"
    for skill, _page, _output in SKILLS:
        assert (run_dir / "working" / "skills" / skill / "page-brief.json").read_bytes() == first_bytes[skill]
    # Each skill's work folder works on its own too; the CLI prints the brief.
    assert load_reader("79-signature-order-form").read_page_brief(
        run_dir / "working" / "skills" / "79-signature-order-form")["page"] == "checkout"
    assert load_reader("82-signature-thank-you").read_page_brief(
        run_dir / "working" / "skills" / "82-signature-thank-you")["page"] == "thank_you"
    cli = subprocess.run(
        [sys.executable, str(ROOT / "71-blackceo-signature-page" / "scripts" / "read_page_brief.py"),
         str(run_dir)], text=True, capture_output=True)
    assert cli.returncode == 0 and json.loads(cli.stdout)["skill"] == "71-blackceo-signature-page"

    # Skills 71 and 79 write their pages from the brief they read; R32 (U19) installs them as drafts.
    briefs = {skill: load_reader(skill).read_page_brief(run_dir) for skill, _p, _o in SKILLS}
    for skill, role in (("71-blackceo-signature-page", "sales"), ("79-signature-order-form", "checkout")):
        brief = briefs[skill]
        body = U19H.html(role).replace(
            "</body>", "<p>%s</p></body>" % brief["title"])
        (run_dir / brief["output"]).write_text(body, encoding="utf-8")
        (run_dir / "renders" / ("page-%s.png" % role)).write_bytes(U19H.PNG)
    thank_you = briefs["82-signature-thank-you"]["output"]
    (run_dir / thank_you).write_text(U19H.html("checkout"), encoding="utf-8")
    assert (run_dir / "pages" / "thank-you.html").is_file()

    for role in ("sales", "checkout"):
        result = world.run_unit("install/%s" % role)
        assert isinstance(result, unit_api.Done), result
        receipt = json.loads((run_dir / "pages" / ("%s-install.json" % role)).read_text(encoding="utf-8"))
        assert receipt["status"] == "draft_installed"
        assert receipt["every_page_not_live"] is True and receipt["funnel_id"]
        assert set(receipt["page_ids"]) == {"sales", "checkout"}
        for readback in receipt["readback"].values():
            assert installer.page_is_proven_draft(readback)
    assert len(world.pages.pages) == 2
    assert {page["page_type"] for page in world.pages.pages.values()} == {"draft"}
    assert "publish_page" not in world.pages.calls


# ---- AT35(c): after live, selling runs get Signature pages first; simple is a tap away ----------------

def test_at35c_after_live_selling_run_picks_signature_and_simple_is_one_tap_away(tmp_path):
    assert page_brief.signature_pages_live(ROOT) is True
    assert page_brief.signature_ready_flags(repo_root=ROOT) == ["signature_pages"]

    run_dir = make_signature_run(tmp_path, pages=None, pages_kind="")
    choice = page_brief.signature_pages_choice(run_dir)
    assert choice["live"] is True and choice["selling"] is True
    assert choice["choices"] == ["simple", "signature"]
    assert choice["picked"] == "signature" and choice["recommended"] == "signature"
    assert choice["other"] == "simple"
    assert choice["ready"] == ["signature_pages"]
    assert choice["labels"] == {"simple": "Simple pages",
                                "signature": "Signature pages (stronger, a little longer)"}

    questions = json.loads((ROOT / "23-ai-workforce-blueprint/templates/role-library/presentations/"
                            "intake/interview-app/pages/questions.json").read_text(encoding="utf-8"))
    row = next(q for q in questions["questions"] if q["id"] == "pages_kind")
    assert row["allowed_values"] == ["simple", "signature"]
    assert row["value_labels"] == choice["labels"]
    assert row["needs_ready"] == {"signature": "signature_pages"}
    assert row["recommended_when"] == [{"ready": "signature_pages", "id": "goal",
                                       "equals": "buy_offer", "value": "signature"}]

    # A seller can change to Simple pages; that pick wins and no Signature hand-off runs.
    changed = make_signature_run(tmp_path / "changed", pages="simple", pages_kind="simple")
    changed_choice = page_brief.signature_pages_choice(changed)
    assert changed_choice["recommended"] == "signature" and changed_choice["picked"] == "simple"
    assert changed_choice["other"] == "signature"
    handed = page_brief.hand_off_signature_pages(changed)
    assert handed == {"status": "simple_pages", "written": [], "briefs": []}
    assert not (changed / "working" / "skills").exists()

    # A run that is not selling stays on Simple pages even after the hand-off is live.
    non_selling = make_signature_run(tmp_path / "plain", pages=None, pages_kind="", goal="just_learn",
                                     asked=("deck",), wants=False)
    plain = page_brief.signature_pages_choice(non_selling)
    assert plain["selling"] is False and plain["recommended"] == "simple" and plain["picked"] == "simple"


# ---- real failure paths --------------------------------------------------------------------------------

def test_missing_or_wrong_brief_fails_plainly_and_writes_nothing(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(page_brief.BriefError) as missing:
        page_brief.read_skill_page_brief(empty, skill="71-blackceo-signature-page")
    assert str(missing.value) == "the run's page brief is not in this work folder yet"

    no_offer = make_signature_run(tmp_path / "no-offer", pages="signature", pages_kind="signature",
                                  with_offer=False)
    assert not (no_offer / "plan" / "offer.json").exists()
    with pytest.raises(page_brief.BriefError) as absent:
        page_brief.hand_off_signature_pages(no_offer)
    assert "no offer" in str(absent.value).lower()
    assert not (no_offer / "working" / "skills").exists()

    run_dir = make_signature_run(tmp_path / "good", pages="signature", pages_kind="signature")
    page_brief.hand_off_signature_pages(run_dir)
    wrong = run_dir / "working" / "skills" / "71-blackceo-signature-page" / "page-brief.json"
    with pytest.raises(page_brief.BriefError):
        page_brief.read_skill_page_brief(wrong.parent, skill="79-signature-order-form")

    corrupt = tmp_path / "corrupt"
    (corrupt / "working" / "skills" / "79-signature-order-form").mkdir(parents=True)
    (corrupt / "working" / "skills" / "79-signature-order-form" / "page-brief.json").write_text(
        "{not json", encoding="utf-8")
    with pytest.raises(page_brief.BriefError) as bad:
        page_brief.read_skill_page_brief(corrupt, skill="79-signature-order-form")
    assert "could not be read" in str(bad.value)

    cli = subprocess.run(
        [sys.executable, str(ROOT / "82-signature-thank-you" / "scripts" / "read_page_brief.py"),
         str(empty)], text=True, capture_output=True)
    assert cli.returncode == 2 and "not in this work folder yet" in cli.stderr


# ---- parse and source rules (Q7, Q8, Q11) -------------------------------------------------------------

def test_u33_files_parse_and_carry_no_model_id_limit_price_or_operator_path(tmp_path):
    changed = [SCRIPTS / "page_brief.py"] + [
        ROOT / skill / "scripts" / "read_page_brief.py" for skill, _p, _o in SKILLS]
    for path in changed:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    node = subprocess.run(["node", "--check", str(HERE / "test_u33_plan_screen.mjs")],
                          text=True, capture_output=True)
    assert node.returncode == 0, node.stderr

    source = (SCRIPTS / "page_brief.py").read_text(encoding="utf-8")
    start = source.index("# Signature pages hand-off")
    end = source.index("# Offline deterministic self-test")
    scanned = source[start:end]
    for path in changed[1:] + [HERE / "test_u33_plan_screen.mjs"]:
        scanned += "\n" + path.read_text(encoding="utf-8")
    banned = ["/Volumes" + "/", "/Users" + "/", "deep" + "seek", "open" + "router",
              "son" + "net", "op" + "us", "clau" + "de", "gpt" + "-4", "gemini" + "-"]
    lowered = scanned.lower()
    for word in banned:
        assert word.lower() not in lowered, word
    assert page_brief.signature_pages_live(tmp_path / "nowhere") is False
