"""F11 fixtures: one run folder with S1 overlays, the F01 stand-ins and the real selection module.

No real process, network, browser or credential is used. `ad_selection.py` is imported from
Skill 48 so the owner's PICK-10 receipt written by the real capture helper is the one the
engine adapter reads.
"""
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENGINE = ROOT / "86-ultimate-funnel-ai"
SCRIPTS48 = ROOT / "48-facebook-ad-generator" / "scripts"
for _path in (str(ENGINE), str(SCRIPTS48)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, ModuleStandIn, OpenClawHostStandIn  # noqa: E402
from ufa.adapters.skill48.selection import Skill48Selection  # noqa: E402
import ad_selection  # noqa: E402

CLIENT, RUN = "client-a", "run-a"
AD_SET_ID = "ads-1"
DEFAULT_PICKS = "PICK: 1,2,3,4,5,6,7,8,9,10"
BASE_OVERLAYS = [
    "Register tonight for the evening class",
    "Outline your book in one evening",
    "Free evening class saves your seat",
    "Attended live with the class",
    "Bring your outline to registration",
]
OVERLAYS = BASE_OVERLAYS + [f"Guest spotlight overlay line {i}" for i in range(6, 71)]


class UnavailableIntake:
    """F06's offer question out of reach on this machine."""

    def offer(self, client_id, run_id):
        raise NotAvailable("the offer source is not available on this machine")


class UnavailablePlaybooks:
    """F10's rules question out of reach on this machine."""

    def rules(self, client_id, run_id):
        raise NotAvailable("the playbook rules are not available on this machine")


def fresh_run_dir(test_case=None, *, lines=None, overlay_count=None, with_receipt=True):
    """A bare Skill 48 run folder holding the S1 overlays and (usually) their receipt."""
    folder = Path(tempfile.mkdtemp(prefix="f11-run-"))
    if test_case is not None:
        test_case.addCleanup(shutil.rmtree, str(folder), True)
    (folder / "working" / "checkpoints").mkdir(parents=True, exist_ok=True)
    write_overlays(folder, lines, overlay_count=overlay_count, with_receipt=with_receipt)
    return folder


def write_job_manifest(run_dir, **fields):
    """The budget fields of the S0 job manifest: approved estimate inside the ceiling."""
    manifest = {"job_id": "fbad-f11-001", "show_name": "Example Company show",
                "audience_profile_ref": "working/inputs/audience.md", "owner": "Owner Name",
                "money_ceiling_usd": 5.0, "estimated_cost_usd": 0.65, "cost_estimate_approved": True}
    manifest.update(fields)
    path = Path(run_dir) / "working" / "job-manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def write_overlays(run_dir, lines=None, *, overlay_count=None, with_receipt=True):
    """Write the existing S1 overlay generator's output: s1-overlays.md and its receipt."""
    run_dir = Path(run_dir)
    lines = list(OVERLAYS if lines is None else lines)
    (run_dir / "working").mkdir(parents=True, exist_ok=True)
    text = "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)) + "\n"
    (run_dir / "working" / "s1-overlays.md").write_text(text, encoding="utf-8")
    if with_receipt:
        receipt = {
            "overlay_count": len(lines) if overlay_count is None else overlay_count,
            "word_counts": [len(line.split()) for line in lines],
            "top_line_present": True, "on_mission": True, "audience_wording_preserved": True,
        }
        path = run_dir / "working" / "checkpoints" / "s1-receipt.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return lines


def offer_answer(kind):
    """The F06 offer stand-in answer for a wanted state."""
    if kind == "missing":
        return None
    body = dict(contract_tests.shape("offer"))
    if kind == "unconfirmed":
        body["confirmed"] = False
    return stand_ins.stored("offer", body, record_id=RUN)


def rules_answer(kind):
    """The F10 playbook rules stand-in answer for a wanted state."""
    if kind == "missing":
        return None
    rules = dict(contract_tests.shape("playbook_rules"))
    if kind == "needs_review":
        rules["needs_review"] = True
    if kind == "restricted":
        rules["restricted_category"] = "housing"
    return rules


class World:
    pass


def build_world(world="works", *, test_case=None, offer="available", rules="allow",
                overlay_lines=None, overlay_count=None, with_s1_receipt=True,
                propose=True, seed_choice=True, pick_reply=None, ad_set_id=AD_SET_ID,
                approvals=None, now=None):
    """One run folder for client-a run-a with the real selection adapter wired to F01 stand-ins."""
    folder = Path(tempfile.mkdtemp(prefix="f11-"))
    if test_case is not None:
        test_case.addCleanup(shutil.rmtree, str(folder), True)
    clock = now or Clock()
    host = OpenClawHostStandIn(folder, settings={})
    run_dir = Path(host.run_folder(CLIENT, RUN))
    write_overlays(run_dir, overlay_lines, overlay_count=overlay_count, with_receipt=with_s1_receipt)
    intake = UnavailableIntake() if offer == "unavailable" else ModuleStandIn(
        "intake", answers={"offer": offer_answer(offer)})
    playbooks = UnavailablePlaybooks() if rules == "unavailable" else ModuleStandIn(
        "playbooks", answers={"rules": rules_answer(rules)})
    authority = None
    if approvals is not None:
        planted = stand_ins.ApprovalsStandIn(now=clock)
        for approval in approvals:
            planted.plant(approval)
        authority = stand_ins.AuthorityStandIn(planted, now=clock)
    adapter = Skill48Selection(host=host, intake=intake, playbooks=playbooks,
                               authority=authority, now=clock)
    proposed = None
    if propose:
        proposed = adapter.handle(contract_tests.command("ads.propose"))
    captured = None
    if seed_choice:
        captured = ad_selection.capture(
            run_dir, pick_reply or DEFAULT_PICKS, ad_set_id=ad_set_id,
            ad_set_revision=(proposed or {}).get("observed_version") if isinstance(proposed, dict) else 1)
    w = World()
    w.folder, w.host, w.run_dir, w.clock = folder, host, run_dir, clock
    w.intake, w.playbooks, w.authority, w.adapter = intake, playbooks, authority, adapter
    w.proposed, w.captured = proposed, captured
    return w


def _with_changes(action, changes):
    asked = contract_tests.command(action)
    inputs = changes.pop("inputs", None)
    target = changes.pop("target", None)
    expected = changes.pop("expected_revision", None)
    asked.update(changes)
    if inputs is not None:
        asked["inputs"] = copy.deepcopy(inputs)
    if target is not None:
        asked["target"] = dict(target)
    if expected is not None:
        asked["expected_revision"] = expected
    return asked


def propose_command(**changes):
    return _with_changes("ads.propose", dict(changes))


def choose_command(creative_ids=None, **changes):
    asked = _with_changes("ads.choose", dict(changes))
    if creative_ids is not None:
        asked["inputs"]["creative_ids"] = list(creative_ids)
    return asked


def read_json(run_dir, rel):
    return json.loads((Path(run_dir) / rel).read_text(encoding="utf-8"))


def approval_for(kind="plan_build", action="ads.choose", obj=None, *, approval_id="approval-1",
                 status="approved", client_id=CLIENT, location_id="location-a", run_id=RUN,
                 expires_at="2027-01-01T00:00:00Z"):
    approved = status == "approved"
    request = {"kind": kind, "action": action,
               "object": obj or {"kind": "ad_set", "id": AD_SET_ID, "revision": 1},
               "plan": "Keep the ads the owner picked.", "audience": "Solo owners who clicked the ad",
               "amount": None, "expires_at": expires_at, "undo": "Ask the owner to pick again."}
    return records.check_shape("approval", {
        "approval_id": approval_id, "client_id": client_id, "location_id": location_id, "run_id": run_id,
        "request": request, "status": status,
        "decided_by": {"kind": "owner", "id": "owner-1"} if approved else None,
        "decided_at": "2026-12-22T14:30:00Z" if approved else None,
        "decided_in": "chat" if approved else None})
