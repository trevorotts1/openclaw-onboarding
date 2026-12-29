"""U19 (AT32): pages go in as drafts, publishing needs the person's own yes, and no token means a zip.

Offline: Skill 06 and Skill 44 are fakes, so the live install on the operator test location is not
proven here.
"""
from __future__ import annotations

import ast
import json
import re
import sys
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
import checkout_form_builder as cfb  # noqa: E402
import ghl_external_installer as installer  # noqa: E402
from harness import lane  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.ledger import read_lines  # noqa: E402

LANE_FILE = SCRIPTS / "runner" / "lanes" / "page_install.py"


def install_of(role):
    return "%s-install.json" % role


# ---- AT32 ---------------------------------------------------------------------------------------------

def test_at32_drafts_with_matching_read_back_and_nobody_answers_so_every_page_stays_a_draft(
        tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path)
    world.start()
    asked = world.wait_open("publish_pages")
    assert asked["question"] == "Your pages are ready as drafts. Publish now?"
    assert [c["label"] for c in asked["choices"]] == ["Not yet. Look first.", "Publish now"]
    assert asked["recommended"] == "A" and asked["blocks"] == []
    world.nobody_answers()
    world.finish()

    for role in H.lane.ROLES:
        receipt = world.read(install_of(role))
        assert receipt["status"] == "draft_installed" != installer.STATUS_PENDING
        assert receipt["funnel_id"] and receipt["page_id"] == receipt["page_ids"][role]
        assert set(receipt["page_ids"].values()) == set(receipt["readback"])
        for page_id, rb in receipt["readback"].items():
            assert rb["page_id"] == page_id and rb["funnel_id"] == receipt["funnel_id"]
            assert rb["location_id"] == H.LOCATION and installer.page_is_proven_draft(rb)
        assert receipt["every_page_not_live"] is True
    assert world.read(install_of("vsl"))["sign_up_form"]["status"] == "draft_installed"

    # The timer answered, once, and nothing went live.
    published = world.read("publish.json")
    assert published["status"] == "drafts" and published["live_pages"] == {}
    assert published["answer"]["state"] == "picked_for_you"
    assert [r["state"] for r in world.records("publish_pages")] == ["open", "picked_for_you"]
    assert "publish_page" not in world.pages.calls
    assert {page["page_type"] for page in world.pages.pages.values()} == {"draft"}
    # Three pages, each made once; the checkout unit used what the sales unit had put in.
    assert world.pages.calls.count("install_page") == 3
    assert world.pages.calls.count("sign_in") == world.pages.calls.count("sign_out") == 2


def test_at32_no_token_asks_connect_or_zip_once_and_the_timer_picks_the_zip(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, connected=False)
    world.start()
    asked = world.wait_open("connect_pages")
    assert asked["question"] == ("Connect Convert and Flow so I can install your pages, "
                                 "or get the page files as a zip?")
    assert [c["label"] for c in asked["choices"]] == ["Connect", "Get the page files as a zip"]
    assert asked["recommended"] == "B"
    assert asked["blocks"] == ["install/sales", "install/checkout", "install/vsl"]
    world.nobody_answers()
    world.finish()

    assert [r["state"] for r in world.records("connect_pages")] == ["open", "picked_for_you"]
    for role in H.lane.ROLES:
        receipt = world.read(install_of(role))
        assert receipt["status"] == "zip_files" and receipt["funnel_id"] is None
        with zipfile.ZipFile(world.run_dir / receipt["zip"]) as bundle:
            assert bundle.read("pages/%s.html" % role).decode("utf-8") == H.html(role)
            assert bundle.read("renders/page-%s.png" % role) == H.PNG
    # Nothing was installed, so there is nothing to publish and nobody is asked about it.
    assert world.read("publish.json")["status"] == "no_pages_installed"
    assert world.records("publish_pages") == [] and world.pages.calls == []


# ---- publishing ---------------------------------------------------------------------------------------

def test_only_the_persons_own_yes_publishes(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path)
    world.start()
    world.wait_open("publish_pages")
    world.answer("publish_pages", "B")
    world.finish()
    published = world.read("publish.json")
    assert published["status"] == "published" and len(published["live_pages"]) == 3
    assert all(installer.page_is_proven_live(rb) for rb in published["live_pages"].values())


def test_a_publish_that_fails_leaves_drafts_and_says_what_to_do(tmp_path, monkeypatch):
    pages = H.FakePageAdapter(publish_error=PermissionError("no approval record"))
    world = H.World(monkeypatch, tmp_path, asked=("sales_page",), page_adapter=pages)
    world.start()
    world.wait_open("publish_pages")
    world.answer("publish_pages", "publish now")
    world.finish()
    published = world.read("publish.json")
    assert published["status"] == "could_not_publish" and published["live_pages"] == {}
    assert "saved as drafts" in published["notes"][0]
    assert {page["page_type"] for page in pages.pages.values()} == {"draft"}


@pytest.mark.parametrize("answer, yes", [
    ({"state": "answered", "answered_from": "chat", "answered_by": "person", "answer": "B"}, True),
    ({"state": "answered", "answered_from": "page", "answered_by": "person", "answer": "Publish now."}, True),
    ({"state": "answered", "answered_from": "page", "answered_by": "person", "answer": "A"}, False),
    ({"state": "answered", "answered_from": "chat", "answered_by": "person",
      "answer": "publish it tomorrow"}, False),
    ({"state": "picked_for_you", "answered_from": "timer", "answered_by": "timer", "answer": "B"}, False),
    ({"state": "answered", "answered_from": "timer", "answered_by": "timer", "answer": "B"}, False),
    ({"state": "open", "answer": None}, False), ("Publish now", False), (True, False), (None, False)])
def test_what_counts_as_a_yes(answer, yes, tmp_path):
    if isinstance(answer, dict):
        answer["choices"] = list(lane.PUBLISH[1])
    assert installer.publish_is_person_approved(answer) is yes
    if not yes:
        pages = H.FakePageAdapter()
        with pytest.raises(PermissionError):
            installer.publish_pages_with_person_yes(tmp_path, installer.PHASE_GHL_SALES, pages, answer)
        assert pages.calls == []


# ---- the read-back gate -------------------------------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"page_type": "published", "draft": False, "live": True}, {"page_type": "", "draft": None, "live": None},
    {"funnel_id": "another"}, {"page_id": "another"}, {"location_id": "another"}])
def test_a_read_back_that_is_live_silent_or_different_is_never_a_finished_install(
        change, tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, asked=("sales_page",))
    H.write_pages(world.run_dir, ["sales"])
    real = world.pages.readback_page
    world.pages.readback_page = lambda page_id: dict(real(page_id), **change)
    result = world.run_unit("install/sales")
    assert isinstance(result, unit_api.Failed)
    assert not (world.run_dir / "pages" / install_of("sales")).exists()
    # The page it did make is used again, not made twice.
    del world.pages.readback_page
    assert isinstance(world.run_unit("install/sales"), unit_api.Done)
    assert world.pages.calls.count("install_page") == world.pages.calls.count("create_funnel") == 1


# ---- when the install cannot run by itself ------------------------------------------------------------

def test_connect_is_looked_at_again_and_asked_again_until_it_works(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, asked=("sales_page", "vsl_page"), connected=False)
    world.start()
    world.wait_open("connect_pages")
    world.answer("connect_pages", "A")
    world.wait_open("connect_pages", times=2)
    world.connected = True
    world.answer("connect_pages", "A")
    world.wait_open("publish_pages")
    world.nobody_answers()
    world.finish()
    assert world.read(install_of("sales"))["status"] == "draft_installed"
    assert world.read(install_of("vsl"))["status"] == "draft_installed"


def test_a_dead_sign_in_asks_at_once_and_other_trouble_only_after_the_last_try(tmp_path, monkeypatch):
    dead = H.FakePageAdapter(sign_in_error=lane.NotConnected("The saved sign-in no longer works."))
    world = H.World(monkeypatch, tmp_path / "dead", asked=("sales_page",), page_adapter=dead)
    world.start()
    world.wait_open("connect_pages")
    world.nobody_answers()
    world.finish()
    assert dead.calls.count("sign_in") == 1
    receipt = world.read(install_of("sales"))
    assert receipt["status"] == "zip_files" and "no longer works" in receipt["notes"][0]

    slow = H.FakePageAdapter(sign_in_error=unit_api.UnitFailed(unit_api.Failed("The browser did not open.")))
    world = H.World(monkeypatch, tmp_path / "slow", asked=("sales_page",), page_adapter=slow)
    world.start()
    world.wait_open("connect_pages")
    world.nobody_answers()
    world.finish()
    tries = [ln for ln in read_lines(world.run_dir / "ledger.jsonl")
             if ln["event"] == "failed" and ln.get("unit") == "install/sales"]
    assert len(tries) == 3 and slow.calls.count("sign_in") == 4
    assert world.read(install_of("sales"))["notes"] == ["The browser did not open."]


def test_the_page_is_in_even_when_the_sign_up_form_needs_an_approval(tmp_path, monkeypatch):
    gate = H.FakeGateAdapter(error=PermissionError(lane.NEEDS_APPROVAL))
    world = H.World(monkeypatch, tmp_path, asked=("vsl_page",), gate_adapter=gate)
    H.write_pages(world.run_dir, ["vsl"])
    assert isinstance(world.run_unit("install/vsl"), unit_api.Done)
    receipt = world.read(install_of("vsl"))
    assert receipt["status"] == "draft_installed" and receipt["sign_up_form"]["status"] == "not_installed"
    assert "sign-up form" in receipt["notes"][0] and gate.calls == ["create_form"]
    # Trouble that another try may fix uses the ladder first.
    gate.error = RuntimeError("busy")
    (world.run_dir / "pages" / install_of("vsl")).unlink()
    assert isinstance(world.run_unit("install/vsl"), unit_api.Failed)
    assert isinstance(world.run_unit("install/vsl", rung=lane.LAST_RUNG), unit_api.Done)


def test_a_stopped_run_picks_the_same_question_up_again(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, asked=("sales_page",), connected=False)
    world.start()
    world.wait_open("connect_pages")
    world.stop()
    world.answer("connect_pages", "B")
    world.start()
    world.finish()
    assert [r["state"] for r in world.records("connect_pages")] == ["open", "answered"]
    first = (world.run_dir / world.read(install_of("sales"))["zip"]).read_bytes()
    assert isinstance(world.run_unit("install/sales"), unit_api.Done)
    assert (world.run_dir / world.read(install_of("sales"))["zip"]).read_bytes() == first


# ---- the lane and the installer's layout --------------------------------------------------------------

def test_units_follow_what_was_asked(tmp_path):
    names = [(u.name, u.lane, u.needs) for u in lane.units(tmp_path, list(H.ALL_PAGES) + ["deck"])]
    both = ("page/sales", "page/checkout")
    assert names == [
        ("install/sales", "sales_page", both), ("install/checkout", "checkout_page", both),
        ("install/vsl", "vsl_page", ("page/vsl",)),
        ("publish/pages", "sales_page", ("install/sales", "install/checkout", "install/vsl"))]
    assert lane.units(tmp_path, ["deck"]) == []
    state = {name: {"state": "done"} for name, _lane, _needs in names}
    assert unit_api.bars(state) == [{"label": "Pages", "done": 3, "total": 3}]


def test_one_page_alone_installs_alone_and_the_buttons_match_the_address(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, asked=("checkout_page",))
    H.write_pages(world.run_dir, ["checkout"])
    assert isinstance(world.run_unit("install/checkout"), unit_api.Done)
    assert list(world.read(install_of("checkout"))["page_ids"]) == ["checkout"]
    (page,) = [made["page"] for made in world.pages.pages.values()]
    assert cfb.resolve_cta_href(page_role="sales", deck_slug=H.SLUG).endswith(page["slug"])


def test_without_the_list_the_old_engine_still_needs_both_pages(tmp_path):
    keys = [spec["key"] for spec in installer._page_specs(
        tmp_path, installer.PHASE_GHL_SALES, {"company": "Co", "deck_slug": "d"})[1]]
    assert keys == ["sales", "checkout"]
    assert len(installer._input_files(tmp_path, installer.PHASE_GHL_SALES)) == 2


# ---- the real adapters, over Skill 06's real call builders and a fake browser --------------------------

SECRET = "id-token-that-must-not-be-saved"


class FakeBrowser:
    """ghl_form_builder's session parts, answering like Convert and Flow for the calls the lane makes."""

    def __init__(self):
        self.calls, self.saved, self.page_type, self.fail = [], None, "draft", None
        self.omit_location = self.omit_funnel = False
        self.browser_manager = SimpleNamespace(
            headless_guard=lambda: None, assert_agent_browser_version=lambda: None,
            browser_session=self._session)

    @contextmanager
    def _session(self, location):
        yield "session"

    def _seed_and_land(self, session, location, folder):
        path = Path(folder) / "auth" / "ghl-auth-seed.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"indexeddb": {"entry": {"value": {"stsTokenManager": {
            "accessToken": SECRET}}}}}), encoding="utf-8")
        self.seed_file = path

    def _close_session(self, location):
        self.calls.append("close")

    def _eval(self, session, js, timeout=20):
        if js.startswith("window."):
            self.calls.append("token")
            return SECRET
        for part, reply in (
                ("/funnels/funnel/create-step", (201, {"page": {"id": "page-1"}})),
                ("/funnels/funnel/create", (201, {"ok": True, "id": "funnel-1"})),
                ("/funnels/builder/autosave/page-1", (201, {})),
                ("/funnels/page/page-1", (200, {
                    "pageType": self.page_type, "pageVersion": 1, "funnelId": "funnel-1",
                    "locationId": H.LOCATION, "pageDataDownloadUrl": "https://saved.test/page-1"}))):
            if part in js:
                self.calls.append(part)
                if part.startswith("/funnels/builder"):
                    self.saved = js
                if self.fail == part:
                    return json.dumps({"status": 500, "body": {}})
                body = reply[1]
                if part.startswith("/funnels/page/"):
                    body = {k: v for k, v in body.items()
                            if not (self.omit_location and k == "locationId")
                            and not (self.omit_funnel and k == "funnelId")}
                return json.dumps({"status": reply[0], "ok": True, "body": body})
        raise AssertionError(js[:200])


@pytest.fixture
def real_page(tmp_path, monkeypatch):
    """A Skill06PageAdapter with only the browser, the upload and the download replaced."""
    skill = lane._skill06()
    browser = FakeBrowser()
    auth = SimpleNamespace(resolve_location_pit=lambda env: ("key-that-must-not-be-saved", "test"))
    monkeypatch.setattr(lane, "_skill06", lambda: SimpleNamespace(
        auth=auth, builder=skill.builder, canvas=skill.canvas, browser=browser))
    uploads = []

    def upload(path, location, name, key):
        uploads.append(name)
        return {"url": "https://storage.googleapis.com/msgsndr/%s/media/%s" % (location, name)}

    import ghl_media
    monkeypatch.setattr(ghl_media, "upload_media", upload)
    blobs = []
    real_blob = skill.canvas.new_page_blob
    monkeypatch.setattr(skill.canvas, "new_page_blob",
                        lambda *a, **k: blobs.append(real_blob(*a, **k)) or blobs[-1])
    monkeypatch.setattr(lane, "_download_json", lambda url: blobs[-1])
    run_dir = H.make_run(tmp_path, ("sales_page",))
    H.write_pages(run_dir, ["sales"])
    given = SimpleNamespace(run_dir=run_dir, alive=lambda: None, run_program=None, rung=1)
    root = lane._installer_root(run_dir)
    lane._lay_out(run_dir, root, ["sales"])

    def go():
        pages, _form = lane.build_adapters(given, H.LOCATION)
        with pages:
            return installer.execute_phase(root, installer.PHASE_GHL_SALES, page_adapter=pages,
                                           env={"GOHIGHLEVEL_LOCATION_ID": H.LOCATION},
                                           require_draft_readback=True)
    return SimpleNamespace(go=go, browser=browser, uploads=uploads, run_dir=run_dir, blobs=blobs)


def test_the_real_page_adapter_saves_a_draft_with_a_hosted_picture_and_no_secret(real_page):
    code, receipt = real_page.go()
    assert code == installer.EXIT_OK and receipt["status"] == "complete", receipt
    assert receipt["funnel_id"] == "funnel-1" and receipt["page_id"] == "page-1"
    assert installer.page_is_proven_draft(receipt["readback"]["pages"]["page-1"])
    assert real_page.browser.calls[0] == "token" and real_page.browser.calls[-1] == "close"
    # The save is Skill 06's own draft save, and the picture is no longer a file on this computer.
    assert re.search(r'"pageType": ?"draft"', real_page.browser.saved)
    assert "storage.googleapis.com/msgsndr" in real_page.browser.saved
    assert "../renders" not in real_page.browser.saved
    assert not real_page.browser.seed_file.exists()
    for path in real_page.run_dir.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes() and b"key-that-must" not in path.read_bytes()


def test_the_real_page_adapter_saves_the_shape_the_editor_opens(real_page, monkeypatch):
    canvas = lane._skill06().canvas
    real, sent = canvas.page_autosave, []
    monkeypatch.setattr(canvas, "page_autosave",
                        lambda *a, **k: sent.append(real(*a, **k)) or sent[-1])
    assert real_page.go()[0] == installer.EXIT_OK
    blob = sent[0]["body"]["pageData"]
    section = blob["sections"][0]
    assert (section["pageId"], section["funnelId"], section["locationId"]) == (
        "page-1", "funnel-1", H.LOCATION)
    assert blob["settings"]["settings"]["background"]["bgImage"]["value"]["options"] == "bgCover"
    row, col, _ = section["elements"]
    assert row["classStr"] == "row-align-center" and row["tabletStyles"] == {}
    assert col["tabletWrapper"] == {} and section["metaData"]["classStr"] == "fullSection"
    assert canvas.editor_shape_refusals(sent[0]["body"]["pageData"], page_id="page-1",
                                        funnel_id="funnel-1", location_id=H.LOCATION) == []


def test_the_real_page_adapter_never_makes_a_page_twice_and_refuses_a_live_or_changed_page(real_page):
    real_page.browser.fail = "/funnels/builder/autosave/page-1"
    assert real_page.go()[0] == installer.EXIT_BUILD_FAILED
    real_page.browser.fail, real_page.browser.page_type = None, "published"
    assert real_page.go()[0] == installer.EXIT_VERIFY_FAILED
    real_page.browser.page_type = ""  # the record does not say: that is not proof of a draft
    assert real_page.go()[0] == installer.EXIT_VERIFY_FAILED
    real_page.browser.page_type = "draft"
    real_page.blobs.append({"sections": []})  # what comes back is not what was sent
    assert real_page.go()[0] == installer.EXIT_BUILD_FAILED
    real_page.blobs.pop()
    assert real_page.go()[0] == installer.EXIT_OK
    calls = real_page.browser.calls
    assert calls.count("/funnels/funnel/create-step") == calls.count("/funnels/funnel/create") == 1
    assert len(real_page.uploads) == 1


def test_a_refused_sign_in_closes_the_browser_and_a_dead_token_is_not_connected(real_page):
    def refuse(step):
        def land(*_):
            error = RuntimeError(step)
            error.step = step
            raise error
        return land
    real_page.browser._seed_and_land = refuse("auth.mint")
    with pytest.raises(lane.NotConnected):
        real_page.go()
    real_page.browser._seed_and_land = refuse("auth.seed")
    with pytest.raises(unit_api.UnitFailed):
        real_page.go()
    assert real_page.browser.calls == ["close", "close"]


def test_the_real_page_adapter_cannot_publish():
    with pytest.raises(PermissionError):
        lane.Skill06PageAdapter(H.LOCATION, "root", "run", lambda: None).publish_page("page-1")


def form_programs(record):
    """run_program for the form adapter: the form builder, then caf's own commands."""
    seen = []

    def run_program(argv):
        words = " ".join(argv)
        seen.append(argv)
        for part, answer in (("ghl_form_builder", {"form_id": "form-1"}),
                             ("workflows build", {"workflow_ids": {"vsl_form": "wf-1"}, "errors": []}),
                             ("patch-trigger", {"ok": True}), ("workflows get", record),
                             ("forms list", {"forms": [{"id": "form-1", "locationId": H.LOCATION}]})):
            if part in words:
                return SimpleNamespace(returncode=0, stdout="a note\n" + json.dumps(answer, indent=2), stderr="")
        raise AssertionError(words)
    return run_program, seen


def run_form(root, run_program):
    lane.installer._write_json_atomic(root / installer.INTAKE_REL, {
        "deck_slug": H.SLUG, "company": "Co", "pre_presentation_capture": {"WANT_VSL_PAGE": "yes"}})
    return installer.execute_phase(
        root, installer.PHASE_FORM_GATE, gate_adapter=lane.Skill44FormAdapter(H.LOCATION, root, run_program),
        env={"GOHIGHLEVEL_LOCATION_ID": H.LOCATION})


def test_the_real_form_adapter_makes_nothing_without_the_owners_approval(tmp_path, monkeypatch):
    monkeypatch.delenv("CAF_APPROVAL_ID", raising=False)
    run_program, seen = form_programs({})
    code, result = run_form(tmp_path, run_program)
    assert code == installer.EXIT_BUILD_FAILED and lane.NEEDS_APPROVAL in result["error"] and seen == []


def test_the_real_form_adapter_proves_a_draft_tied_to_its_form(tmp_path, monkeypatch):
    monkeypatch.setenv("CAF_APPROVAL_ID", "approval-1")
    tied = {"id": "wf-1", "locationId": H.LOCATION, "status": "draft", "triggers": [{"form": "form-1"}]}
    for name, record, code in (("tied", tied, installer.EXIT_OK),
                               ("live", dict(tied, status="published"), installer.EXIT_VERIFY_FAILED),
                               ("loose", dict(tied, triggers=[]), installer.EXIT_VERIFY_FAILED)):
        run_program, seen = form_programs(record)
        assert run_form(tmp_path / name, run_program)[0] == code, name
        assert any("--experimental" in argv for argv in seen)


# ---- code rules ---------------------------------------------------------------------------------------

def test_the_code_runs_on_python_39_and_never_names_the_operator():
    for path in (LANE_FILE, SCRIPTS / "ghl_external_installer.py", *HERE.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        ast.parse(source, feature_version=(3, 9))
        for words in ("/Vol" + "umes/", "/Us" + "ers/", "black" + "ceo"):
            assert words not in source.lower().replace(words.lower(), words), path.name


# ---- repair attempt 2: the strict switch, an unnamed read-back, a part-publish ------------------------

def test_the_pages_lane_always_turns_the_strict_draft_proof_on(tmp_path, monkeypatch):
    world = H.World(monkeypatch, tmp_path, asked=("sales_page", "vsl_page"))
    seen = []
    real_execute = installer.execute_phase

    def recording(run_dir, phase_id, **kw):
        seen.append(kw.get("require_draft_readback"))
        return real_execute(run_dir, phase_id, **kw)

    monkeypatch.setattr(installer, "execute_phase", recording)
    H.write_pages(world.run_dir, ["sales", "vsl"])
    assert isinstance(world.run_unit("install/sales"), unit_api.Done)
    assert isinstance(world.run_unit("install/vsl"), unit_api.Done)
    assert seen and all(flag is True for flag in seen), seen


def _direct_execute(tmp_path, monkeypatch, *, strict, page_type="draft"):
    world = H.World(monkeypatch, tmp_path, asked=("sales_page",))
    world.pages.page_type = page_type
    H.write_pages(world.run_dir, ["sales"])
    root = lane._installer_root(world.run_dir)
    lane._lay_out(world.run_dir, root, ["sales"])
    code, result = installer.execute_phase(
        root, installer.PHASE_GHL_SALES, page_adapter=world.pages,
        env={"GOHIGHLEVEL_LOCATION_ID": H.LOCATION}, require_draft_readback=strict)
    return world, root, code, result


def test_strict_mode_refuses_a_read_back_that_is_not_a_draft(tmp_path, monkeypatch):
    _world, root, code, result = _direct_execute(tmp_path, monkeypatch, strict=True,
                                                 page_type="published")
    assert code == installer.EXIT_VERIFY_FAILED, result
    assert "draft" in result["error"]
    receipt = installer.load_receipt(root, installer.PHASE_GHL_SALES)
    assert receipt.get("status") not in installer.STATUSES_COMPLETE


def test_without_the_strict_switch_the_old_caller_gets_the_old_behaviour(tmp_path, monkeypatch):
    _world, _root, code, result = _direct_execute(tmp_path / "plain", monkeypatch, strict=False,
                                                  page_type="published")
    assert code == installer.EXIT_OK, result
    assert result["status"] == installer.STATUS_COMPLETE


def test_a_record_that_names_no_location_or_funnel_is_refused(real_page):
    real_page.browser.omit_location = True
    assert real_page.go()[0] == installer.EXIT_VERIFY_FAILED
    real_page.browser.omit_location = False
    real_page.browser.omit_funnel = True
    assert real_page.go()[0] == installer.EXIT_VERIFY_FAILED
    real_page.browser.omit_funnel = False
    assert real_page.go()[0] == installer.EXIT_OK


def test_a_partial_publish_says_which_pages_are_live_and_which_are_still_drafts(tmp_path, monkeypatch):
    class PartialPages(H.FakePageAdapter):
        def publish_page(self, page_id):
            if self.pages[page_id]["page"]["key"] == "vsl":
                raise PermissionError("no approval record")
            return super().publish_page(page_id)

    world = H.World(monkeypatch, tmp_path, asked=("sales_page", "vsl_page"),
                    page_adapter=PartialPages())
    world.start()
    world.wait_open("publish_pages")
    world.answer("publish_pages", "B")
    world.finish()
    published = world.read("publish.json")
    assert published["status"] == "could_not_publish"
    assert len(published["live_pages"]) == 1
    note = published["notes"][0]
    assert "Sales page" in note and "Video page" in note
    assert "They are saved as drafts" not in note
    assert {page["page_type"] for page in world.pages.pages.values()} == {"draft", "published"}
