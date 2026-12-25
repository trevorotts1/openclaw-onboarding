"""Every skill check that reads the owner's yes, against a record in Command Center's real shape.

The owner answers a request that names an account, an action and an object. Command Center stores those as JSON
text in `scope` and its own tenant id in `tenant_id`; the callers used to ask for a bare word ("stub_render") and
for COMPANY_SLUG, so no honest yes ever passed. Here each caller's own code runs against a loopback Command
Center (49-signature-funnel/tests/fake_command_center.py) and the real verifier: the honest yes passes, and a yes
for another account, other content, another kind, an expired, a taken back, an unreadable or a missing one does not.
Nothing is sent, published or written outside a temporary folder.
"""
import ast
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[3]
CLI44 = REPO / "44-convert-and-flow-operator" / "tools" / "engine" / "cli_anything" / "gohighlevel" / "gohighlevel_cli.py"
QC44 = REPO / "44-convert-and-flow-operator" / "qc-built-workflow.sh"
VERIFIER = REPO / "shared-utils" / "signature_launch_contract" / "approval_record.py"
OTHER = "anotherAccount02"
HEX = "ab" * 32
ONCE = {"publish": "DRAFT", "reentry": "ONCE"}


def load(name, rel):
    path = REPO / rel
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("callers_" + name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(path.parent))


fake = load("fake_cc", "49-signature-funnel/tests/fake_command_center.py")
ACCOUNT, OWNER = fake.ACCOUNT, fake.OWNER
stub = load("stub", "49-signature-funnel/scripts/stub_approval.py")
dispatch = load("dispatch", "49-signature-funnel/scripts/dispatch_launch.py")
shape = load("shape50", "50-email-engine/tools/s49_launch_shape.py")
board = load("board71", "71-blackceo-signature-page/scripts/design_board.py")
receiver = load("receiver44", "44-convert-and-flow-operator/tools/siglaunch/receiver/receiver.py")
products = load("products", "shared-utils/ghl/products_prices.py")
engine50 = load("engine50", "50-email-engine/run_email_engine.py")
visual = load("visual71", "71-blackceo-signature-page/scripts/visual_repair.py")
vlp = dispatch.vlp

LAUNCH = {"launch_id": "launch-1", "tenant_id": "A typed company name", "location_id": ACCOUNT, "status": "approved",
          "test_only": False}
LAUNCH_HASH = vlp.plan_document_hash(LAUNCH)
PEOPLE = {"client_identity_ref": OWNER, "worker_identity_ref": "worker:agent"}
DEPLOY_RUN = "run-seam-81"
DEPLOY_EMAILS = b'{"emails": []}'
DEPLOY_HASH = hashlib.sha256(DEPLOY_EMAILS).hexdigest()
PICTURE_PAGE = '<!doctype html><html><body><section data-section="1"><h1>TEST-ONLY</h1>' \
               '<img src="https://media.example.test/one.png" alt="TEST-ONLY" data-image-slot="IMG-001">' \
               '</section></body></html>'
PICTURE_HASH = hashlib.sha256(PICTURE_PAGE.encode("utf-8")).hexdigest()


def cli44(*names):
    """The CLI's own functions, taken from its source: it imports `click`, which a test may not."""
    tree = ast.parse(CLI44.read_text(encoding="utf-8"))
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    space = {"os": os, "json": json, "_approval_record": lambda: load("verifier44", str(VERIFIER.relative_to(REPO)))}
    exec(compile(ast.Module(found, []), str(CLI44), "exec"), space)
    return space


class Box:
    """One box: the fake Command Center it talks to, a scratch folder, and nothing of this machine."""

    def __init__(self, cc, tmp):
        self.cc, self.tmp = cc, tmp

    def file(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path


def ask_stub(box, approval_id):
    ledger = box.file("copy_ledger.json", {"funnel_size": 3})
    return stub.verify_for_ledger(approval_id, ledger)["verified"]


def ask_plan49(box, approval_id):
    return vlp.assert_plan_build_approved(LAUNCH, {"approval_id": approval_id}, **PEOPLE)["ok"]


def ask_publish49(box, approval_id):
    return vlp.assert_scoped_approval(LAUNCH, {"approval_id": approval_id}, "page_publication", **PEOPLE)["ok"]


def ask_paid49(box, approval_id):
    # the record as it was fetched: the cap stands flat in it
    claim = {"approval_id": approval_id, "kind": "paid_asset_budget", "cap_minor": 2500, "currency": "USD"}
    dispatch._check_scoped_approvals(LAUNCH, [claim], "local_only", paid_images=True, **PEOPLE)
    return True


def ask_deploy50(box, approval_id):
    run = box.tmp / DEPLOY_RUN
    (run / "working" / "copy").mkdir(parents=True, exist_ok=True)
    (run / "working" / "deploy").mkdir(parents=True, exist_ok=True)
    (run / "working" / "copy" / "emails.json").write_bytes(DEPLOY_EMAILS)
    (run / "working" / "deploy" / "approval.json").write_text(json.dumps({"approval_id": approval_id}),
                                                             encoding="utf-8")
    return engine50._chk_deploy_approval(run)[0]


def ask_paid_picture71(box, approval_id):
    run = box.tmp / "picture-run"
    page = run / "responsive-html" / "index.html"
    if not page.is_file():
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(PICTURE_PAGE, encoding="utf-8")
    return visual.recorded_paid_approval(run, approval_id, "IMG-001") is not None


def ask_plan50(box, approval_id):
    return shape.check_plan_build_approval(LAUNCH, {"approval_id": approval_id}, client_identity_ref=OWNER,
                                           worker_identity_ref="worker:agent")["ok"]


def ask_board71(box, approval_id):
    saved = {}
    with mock.patch.multiple(board, validate=lambda *a, **k: [], approval_binding=lambda rec: {},
                             load_record=lambda run: {"board": {"sha256": HEX}},
                             save_record=lambda run, rec: saved.update(rec)):
        board.approve_with_command_center(box.tmp, approval_id)
    return saved["approval"]["decision"] == "approved"


def ask_plan_mode44(box, approval_id):
    path = box.file("plan-mode.json", {"approval_id": approval_id, "plan_hash": HEX, "publish_intent": "DRAFT",
                                       "re_entry": "ONCE"})
    why = cli44("_plan_mode_refusal")["_plan_mode_refusal"](str(path))
    assert why is None or why.startswith("approval_not_verified"), why
    return why is None


def ask_product44(box, approval_id):
    cli = cli44("_verify_automation_write", "_write_approval")
    got = cli["_write_approval"](products, approval_id, HEX, "products.create",
                                 products.LogicalKey(ACCOUNT, "product", "Workshop Seat"))
    return got["object_key"] == ACCOUNT + ":product::Workshop Seat"


def ask_receiver44(box, approval_id):
    plan = {"folder": "Launch"}
    with mock.patch.object(receiver, "plan_hash", return_value=HEX):
        rx = receiver.Receiver(mock.Mock(get_request=lambda i: None), mock.Mock(
            probe=lambda: {"token_state": "absent"}), configured_location=ACCOUNT)
        _, receipt = rx.dispatch({
            "request_id": "gxo_0123456789ab", "request_version": 1, "location_id": ACCOUNT, "launch_id": "L",
            "requesting_room": "S50", "deploy_mode": "draft-only", "plan": plan,
            "approval": {"ref": approval_id, "plan_hash": HEX},
            "workflows": [{"slug": "folder", "expected_steps": 1, "allow_multiple": True,
                           "trigger": {"type": "contact_tag", "tag": "t"}}]})
    # past the yes, the made-up executor has no token: BLOCKED_AUTH is the first stop after the approval check
    return receipt.get("dispatch_refusal", {}).get("code") == "BLOCKED_AUTH"


def quality_check44(box, plan_id, qc_id):
    code = QC44.read_text(encoding="utf-8").split("<<'PLANPY'", 1)[1].split("\n", 1)[1].split("\nPLANPY\n", 1)[0]
    plan = box.file("plan.json", {"approval_id": plan_id, "plan_hash": HEX, "publish_intent": "DRAFT",
                                  "re_entry": "ONCE", "build_model": "model-a"})
    qc = box.file("qc.json", {"approval_id": qc_id, "plan_hash": HEX, "qc_model": "model-b", "session_id": "s-1"})
    out = subprocess.run([sys.executable, "-I", "-", str(plan), "DRAFT", "ONCE", str(VERIFIER), str(qc)],
                         input=code, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.startswith("PASS|")


def ask_qc_plan44(box, approval_id):
    return quality_check44(box, approval_id, box.cc.mint("qc_session", HEX, action="qc_model:model-b",
                                                         object_key="qc_session:s-1"))


def ask_qc_session44(box, approval_id):
    return quality_check44(box, box.cc.mint("plan_build", HEX, answers=ONCE), approval_id)


LEDGER_HASH = hashlib.sha256(json.dumps({"funnel_size": 3}).encode()).hexdigest()
PRODUCT = {"action": "products.create", "object_key": ACCOUNT + ":product::Workshop Seat"}
QC = {"action": "qc_model:model-b", "object_key": "qc_session:s-1"}
# name: (the caller, the kind asked for, the hash of what the owner saw, what the request named)
CALLERS = {
    "49 placeholder pictures": (ask_stub, "stub_render", LEDGER_HASH, {}),
    "49 launch plan": (ask_plan49, "plan_build", LAUNCH_HASH, {}),
    "49 going live": (ask_publish49, "publish", LAUNCH_HASH, {}),
    "49 paid pictures": (ask_paid49, "paid_asset_budget", LAUNCH_HASH, {"cap_minor": 2500, "currency": "USD"}),
    "50 launch plan": (ask_plan50, "plan_build", LAUNCH_HASH, {}),
    "50 email deploy": (ask_deploy50, "email_deploy", DEPLOY_HASH, {"action": "email_deploy", "object_key": DEPLOY_RUN}),
    "71 design board": (ask_board71, "design_board", HEX, {}),
    "71 paid picture": (ask_paid_picture71, "paid_asset_budget", PICTURE_HASH,
                        {"action": "picture.remake", "object_key": "IMG-001"}),
    "44 follow-up build": (ask_plan_mode44, "plan_build", HEX, {"answers": ONCE}),
    "44 product": (ask_product44, "automation_write", HEX, PRODUCT),
    "44 receiver": (ask_receiver44, "plan_build", HEX, {"action": "workflows_draft_build"}),
    "44 quality check, plan": (ask_qc_plan44, "plan_build", HEX, {"answers": ONCE}),
    "44 quality check, session": (ask_qc_session44, "qc_session", HEX, QC),
}
# these four bind the person who said yes; every other caller binds the company
PERSON = ("49 launch plan", "49 going live", "49 paid pictures", "50 launch plan")
BOX_ACCOUNT = ("49 placeholder pictures", "50 email deploy", "71 design board", "71 paid picture",
               "44 quality check, plan", "44 quality check, session")
every_caller = pytest.mark.parametrize("name", CALLERS)


@pytest.fixture()
def box(tmp_path, monkeypatch):
    with fake.FakeCommandCenter() as cc:
        for key in [k for k in os.environ if "LOCATION" in k.upper() or k.startswith(("MC_", "GHL_"))]:
            monkeypatch.delenv(key)
        for key, value in {**cc.env(), "HOME": str(tmp_path)}.items():
            monkeypatch.setenv(key, value)
        yield Box(cc, tmp_path)


def accepts(box, name, approval_id):
    try:
        return CALLERS[name][0](box, approval_id) is True
    except (stub.StubApprovalRefused, vlp.ApprovalError, dispatch.DispatchError, shape.ShapeError, board.BoardError,
            products.ApprovalRequired):
        return False


def yes(box, name, **change):
    _, kind, digest, asked = CALLERS[name]
    args = {"kind": kind, "plan_hash": digest, **asked, **change}
    return box.cc.mint(args.pop("kind"), args.pop("plan_hash"), **args)


@every_caller
@pytest.mark.parametrize("via", ["page", "chat", "relayed"])
def test_the_honest_yes_passes(box, name, via):
    if via == "relayed" and CALLERS[name][3].get("answers"):
        # Command Center keeps the two answers of a yes the agent only relayed to itself: that one is no answer
        assert not accepts(box, name, yes(box, name, via=via))
        return
    assert accepts(box, name, yes(box, name, via=via))


WRONG = {
    "another account": {"location": OTHER},
    "other content": {"plan_hash": "cd" * 32},
    "another kind": {"kind": "pin_rotation", "answers": None, "cap_minor": None, "currency": None},
    "run out": {"expires_in": -60},
    "taken back": {"revoked": True},
    "another company": {"tenant": "other-tenant"},
}


@every_caller
@pytest.mark.parametrize("wrong", WRONG)
def test_a_wrong_yes_is_refused(box, name, wrong):
    assert accepts(box, name, yes(box, name)), "control: the honest yes passes"
    assert not accepts(box, name, yes(box, name, **WRONG[wrong]))


@pytest.mark.parametrize("name", [n for n in CALLERS if n not in PERSON])
def test_a_record_of_another_company_is_refused_even_when_it_is_served(box, name):
    approval_id = yes(box, name, tenant="other-tenant")
    box.cc.rows[approval_id]["_served_anyway"] = True
    assert not accepts(box, name, approval_id)


@pytest.mark.parametrize("name", PERSON)
def test_a_yes_of_another_person_is_refused_where_the_person_is_bound(box, name):
    approval_id = yes(box, name)
    box.cc.rows[approval_id].update(client_identity_ref="somebody-else", approver="somebody-else")
    assert not accepts(box, name, approval_id)


@every_caller
def test_no_answer_and_an_answer_nobody_can_read_are_refused(box, name, monkeypatch):
    approval_id = yes(box, name)
    assert not accepts(box, name, "11111111-2222-3333-4444-555555555555")
    for answer in (b"<html>busy</html>", b"[]", b'"yes"', b"{}", json.dumps({"approved": True}).encode()):
        box.cc.answer = answer
        assert not accepts(box, name, approval_id), answer
    box.cc.answer = None
    monkeypatch.setenv("MISSION_CONTROL_URL", "http://127.0.0.1:1")
    assert not accepts(box, name, approval_id)


@every_caller
def test_words_in_free_text_name_no_account(box, name):
    """A reply minted without a request holds only words. They may name everything; they are still no account."""
    approval_id = yes(box, name)
    words = ", ".join(["stub_render", "launch_plan_build", "plan_build", "design_board", "publish", "page_publication",
                       "paid_asset_budget", "products.create", "workflows_draft_build", "publish:DRAFT",
                       "reentry:ONCE", "qc_model:model-b", "qc_session:s-1", ACCOUNT])
    row = box.cc.rows[approval_id]
    row.update(scope=words, source_message_ref="telegram:100:7")
    for key in ("location_id", "action", "object_key", "request_id"):
        row.pop(key)
    assert not accepts(box, name, approval_id)


@every_caller
def test_the_right_words_inside_the_object_name_change_nothing(box, name):
    """Text is never cut at its commas to find what was asked for."""
    smuggled = "x,publish:DRAFT,reentry:ONCE,design_board,stub_render,products.create,y"
    assert not accepts(box, name, yes(box, name, location=OTHER, object_key=smuggled, answers=None))
    if CALLERS[name][3].get("answers"):
        assert not accepts(box, name, yes(box, name, object_key=smuggled, answers=None)), "nobody answered"


@pytest.mark.parametrize("name", BOX_ACCOUNT)
def test_a_box_that_does_not_know_its_account_accepts_nothing(box, name, monkeypatch):
    approval_id, nobody = yes(box, name), yes(box, name, location="")
    monkeypatch.delenv("GHL_LOCATION_ID")
    assert not accepts(box, name, approval_id) and not accepts(box, name, nobody)


def test_the_company_falls_back_to_the_name_on_record_and_never_to_anything(box, monkeypatch):
    approval_id = yes(box, "49 placeholder pictures")
    monkeypatch.delenv("MC_TENANT_REGISTRY_JSON")
    assert not accepts(box, "49 placeholder pictures", approval_id)  # COMPANY_SLUG is another name
    monkeypatch.setenv("COMPANY_SLUG", fake.TENANT)
    assert accepts(box, "49 placeholder pictures", approval_id)
    monkeypatch.delenv("COMPANY_SLUG")
    assert not accepts(box, "49 placeholder pictures", approval_id)


def test_the_run_s_own_account_wins_over_the_box_s(box):
    box.file("launch.json", {"tenant_id": "A typed company name", "location_id": OTHER})
    assert accepts(box, "71 design board", yes(box, "71 design board", location=OTHER))
    assert not accepts(box, "71 design board", yes(box, "71 design board"))


@pytest.mark.parametrize("name,change", [
    ("44 product", {"object_key": ACCOUNT + ":product::Another Product"}),
    ("44 product", {"action": "products.delete"}),
    ("44 receiver", {"action": "workflows_publish"}),
    ("44 quality check, session", {"action": "qc_model:model-a"}),
    ("44 quality check, session", {"object_key": "qc_session:s-2"}),
    ("44 follow-up build", {"answers": {"publish": "DRAFT", "reentry": "ALLOW-MULTIPLE"}}),
    ("44 quality check, plan", {"answers": {"publish": "DRAFT", "reentry": "ALLOW-MULTIPLE"}}),
    ("49 paid pictures", {"cap_minor": 2499}),
    ("49 paid pictures", {"currency": "EUR"}),
    ("50 email deploy", {"object_key": "another-run"}),
    ("71 paid picture", {"object_key": "IMG-002"}),
])
def test_a_yes_to_something_else_is_refused(box, name, change):
    assert not accepts(box, name, yes(box, name, **change))


def test_a_yes_for_another_account_with_the_run_name_between_commas_is_refused(box):
    """The old scope check split the record's JSON text at commas, so a word between commas matched."""
    assert not accepts(box, "50 email deploy",
                       yes(box, "50 email deploy", location=OTHER, object_key="x,%s,y" % DEPLOY_RUN))
    assert not accepts(box, "50 email deploy",
                       yes(box, "50 email deploy", location=ACCOUNT[:6], object_key="x,%s,y" % DEPLOY_RUN))
    assert not accepts(box, "50 email deploy",
                       yes(box, "50 email deploy", object_key="x,%s,y" % DEPLOY_RUN))
    assert not accepts(box, "71 paid picture",
                       yes(box, "71 paid picture", location=OTHER, object_key="x,IMG-001,y"))
    assert not accepts(box, "71 paid picture",
                       yes(box, "71 paid picture", location=ACCOUNT[:6], object_key="x,IMG-001,y"))
    assert not accepts(box, "71 paid picture", yes(box, "71 paid picture", object_key="x,IMG-001,y"))


def test_a_free_text_scope_naming_the_run_or_picture_is_no_yes(box):
    for name, words in (("50 email deploy", DEPLOY_RUN), ("71 paid picture", "IMG-001")):
        for location in (OTHER, ACCOUNT):
            row = yes(box, name, location=location)
            box.cc.rows[row]["scope"] = words
            for key in ("location_id", "action", "object_key"):
                box.cc.rows[row].pop(key, None)
            assert not accepts(box, name, row), (name, location)


def test_a_hand_made_local_approval_file_is_never_the_owners_yes(box):
    run = box.tmp / "picture-run"
    page = run / "responsive-html" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PICTURE_PAGE, encoding="utf-8")
    (run / "private").mkdir(parents=True, exist_ok=True)
    (run / "private" / "approvals.json").write_text(json.dumps([{
        "status": "approved", "kind": "paid_asset_budget", "approval_id": "hand-made-1", "slot": "IMG-001",
        "expires_at": "2999-01-01T00:00:00Z", "tenant_id": "other-tenant", "location_id": OTHER,
        "scope": "whatever"}]), encoding="utf-8")
    assert visual.recorded_paid_approval(run, "hand-made-1", "IMG-001") is None


def test_the_runs_own_account_is_the_paid_pictures_account(box):
    run = box.tmp / "picture-run"
    page = run / "responsive-html" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PICTURE_PAGE, encoding="utf-8")
    (run / "intake.json").write_text(json.dumps({"design_system": 2, "location_id": OTHER}), encoding="utf-8")
    assert visual.recorded_paid_approval(run, yes(box, "71 paid picture", location=OTHER), "IMG-001") is not None
    assert visual.recorded_paid_approval(run, yes(box, "71 paid picture"), "IMG-001") is None


def test_the_boxes_own_account_is_the_email_deploys_account(box):
    run = box.tmp / DEPLOY_RUN
    (run / "working" / "copy").mkdir(parents=True, exist_ok=True)
    (run / "working" / "deploy").mkdir(parents=True, exist_ok=True)
    (run / "working" / "copy" / "emails.json").write_bytes(DEPLOY_EMAILS)
    approval = run / "working" / "deploy" / "approval.json"
    good = yes(box, "50 email deploy")
    approval.write_text(json.dumps({"approval_id": good}), encoding="utf-8")
    assert engine50._chk_deploy_approval(run)[0] is True  # control, with this box's account
    wrong = box.cc.mint("email_deploy", DEPLOY_HASH, location=OTHER, action="email_deploy", object_key=DEPLOY_RUN)
    approval.write_text(json.dumps({"approval_id": wrong}), encoding="utf-8")
    assert engine50._chk_deploy_approval(run)[0] is False  # another account's yes is not this box's


@pytest.mark.parametrize("name", list(CALLERS))
def test_a_yes_on_a_shared_command_center_belongs_to_the_boxes_account(box, name, monkeypatch):
    assert accepts(box, name, yes(box, name)), "control: the honest yes passes on one company"
    monkeypatch.setenv("MC_TENANT_REGISTRY_JSON", json.dumps({
        "a.example.test": {"tenantId": fake.TENANT, "kind": "self"},
        "b.example.test": {"tenantId": "other-tenant", "kind": "self"}}))
    monkeypatch.delenv("MC_TENANT_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MC_TENANT_ID", raising=False)
    assert accepts(box, name, yes(box, name))


@pytest.mark.parametrize("name", BOX_ACCOUNT)
def test_a_served_record_of_a_company_the_box_does_not_serve_is_refused(box, name, monkeypatch):
    monkeypatch.setenv("MC_TENANT_REGISTRY_JSON", json.dumps({
        "a.example.test": {"tenantId": fake.TENANT, "kind": "self"},
        "b.example.test": {"tenantId": "other-tenant", "kind": "self"}}))
    approval_id = yes(box, name, tenant="third-tenant")
    box.cc.rows[approval_id]["_served_anyway"] = True
    assert not accepts(box, name, approval_id)


@pytest.mark.parametrize("name", BOX_ACCOUNT)
def test_a_registered_public_host_names_the_boxes_tenant_on_a_shared_command_center(box, name, monkeypatch):
    monkeypatch.setenv("MC_TENANT_REGISTRY_JSON", json.dumps({
        "a.example.test": {"tenantId": fake.TENANT, "kind": "self"},
        "b.example.test": {"tenantId": "other-tenant", "kind": "self"}}))
    monkeypatch.setenv("MC_TENANT_PUBLIC_URL", "https://a.example.test")
    assert accepts(box, name, yes(box, name))
    other = yes(box, name, tenant="other-tenant")
    box.cc.rows[other]["_served_anyway"] = True
    assert not accepts(box, name, other)


def test_a_picture_budget_is_never_a_yes_to_go_live(box):
    row = box.cc.rows[yes(box, "49 going live")]
    with pytest.raises(dispatch.DispatchError, match="requires a paid_asset_budget approval"):
        dispatch._check_scoped_approvals(LAUNCH, [row], "local_only", paid_images=True, **PEOPLE)
    # going live also needs its own test-location yes; Command Center cannot give one yet, and "publish" is not it
    with pytest.raises(dispatch.DispatchError, match="requires a test_location_use approval"):
        dispatch._check_scoped_approvals(LAUNCH, [row], "approved_live_publication", **PEOPLE)


def test_the_email_brief_keeps_what_the_check_confirmed(box):
    """The adapter copies this into the brief, and prove-email.py reads it in one spelling only."""
    approval_id = yes(box, "50 launch plan")
    got = shape.check_plan_build_approval(LAUNCH, {"approval_id": approval_id, "client_identity": "made up"},
                                          client_identity_ref=OWNER)["record"]
    assert got["kind"] == "launch_plan_build" and got["scope"] == ["launch_plan_build"] and got["revoked"] is False
    assert (got["approval_id"], got["plan_hash"], got["client_identity"]) == (approval_id, LAUNCH_HASH, OWNER)
    assert got["source_message_ref"].startswith("approval-request:")
    assert got["verification_class"] == "authenticated_platform_record"
