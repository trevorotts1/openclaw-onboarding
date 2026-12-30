"""The owner's yes and the gate evidence for one draft page, through Skill 6's own gate.

The install worker holds no Command Center token. It names the record with binding
and calls require_approval, which refuses until the yes for this exact page is on file. The operator then runs
`python3 -m crm.page_evidence <review.json>` with the Command Center settings: it
renders the draft with ghl_verify, asks through owner_approval.py and, after the
owner's yes, copies that one verified decision into LAUNCH_APPROVAL_STORE. That copy is accepted for 60
minutes; run the command again to confirm the yes is still standing.

Known limit: publishing reads that local file and does not ask Command Center again, so anyone who can write
LAUNCH_APPROVAL_STORE can write a yes by hand. That is the same user who could change this code.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .native import _load_skill6
from .plan import https

ACTION = "ad-to-text-page-publish"
MARKER = "Text Me Now"
FRESH = timedelta(minutes=60)  # how long one Command Center confirmation is trusted


def _shared(name, *parts):
    """One shared-utils module, loaded by path (installed beside this skill)."""
    if name not in sys.modules:
        path = Path(__file__).resolve().parents[2].joinpath("shared-utils", *parts)
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _binding(state_root, location, page_id, url, content_digest):
    """Skill 6's record names only the account and page, so content and address are bound here."""
    if not re.fullmatch("[a-f0-9]{64}", str(content_digest)):
        raise InstallationBlocked("Missing the draft page content fingerprint")
    https(url)
    facts = {"locationId": native_id(location), "pageId": native_id(page_id), "url": url,
             "pageContentDigest": content_digest}
    fingerprint = digest({"schema": "ats.page-publish.v1", **facts})
    return (facts, fingerprint, "ats-page-" + fingerprint[:40],
            Path(state_root) / "page-evidence" / fingerprint[:32])


def binding(state_root, location, page_id, url, content_digest):
    """(approval_ref, evidence_root) for exactly this draft. Pure; both change with page, address or content."""
    return _binding(state_root, location, page_id, url, content_digest)[2:]


def _moment(value):
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else None


def require_approval(client, plan, capture, *, takedown=False):
    """InstallationBlocked until the owner's yes for this capture's page, address and content is on file.

    A takedown is held to the same page, address and content, and never to a yes: none may block it.
    """
    facts, fingerprint, ref, root = _binding(client.state_root, client.location, capture.get("pageId"),
                                             capture.get("url"), capture.get("pageContentDigest"))
    if capture.get("approvalRef") != ref or capture.get("evidenceRoot") != str(root):
        raise InstallationBlocked("This page record is not bound to the draft's page, address and content")
    if takedown:
        return
    _load_skill6()
    import ghl_evidence
    import ghl_publish_approval as gate
    record = gate.read_record(ref)
    refused = (gate.record_refusals(record, ref, location_id=facts["locationId"], page_id=facts["pageId"])
               or record.get("plan_sha256") != fingerprint)
    if not refused:
        now = datetime.now(timezone.utc)
        expires, confirmed = _moment(record.get("expires_at")), _moment(record.get("copied_at"))
        refused = (expires is None or expires <= now
                   or confirmed is None or not timedelta(0) <= now - confirmed <= FRESH)
    if refused:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        ghl_evidence.write_json_private(str(root / "review.json"), facts)
        if getattr(client, "saved_page_data", None) is not None:
            ghl_evidence.write_json_private(str(root / "page-data.json"), client.saved_page_data)
        raise InstallationBlocked(
            "The owner has not approved this exact draft page, or that yes was not confirmed with Command Center "
            f"in the last 60 minutes. Run `python3 -m crm.page_evidence '{root / 'review.json'}'` again with the "
            "Command Center settings, then Retry.")


def _phone_viewport():
    """Phone-size render for this check: the approved page is a phone page, and at desktop
    width it shows only its desktop placeholder (live proof Dec 30, 2026). The page switches
    on viewport width alone; the real user agent stays. Refuses when the command fails."""
    from ghl_builder import browser_cmd
    result = subprocess.run(shlex.split(browser_cmd("set", "viewport", "390", "844")),
                            capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise InstallationBlocked(
            f"phone viewport refused (exit {result.returncode}): {(result.stderr or '').strip()[:200]}")


_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I | re.S)
_IMG_SRC_ATTR_RE = re.compile(r"""\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)


def _img_srcs(html):
    srcs = set()
    for tag in _IMG_TAG_RE.findall(html or ""):
        match = _IMG_SRC_ATTR_RE.search(tag)
        if match:
            srcs.add(next(g for g in match.groups() if g is not None).strip())
    return srcs


def _approved_code(root):
    """The saved draft's Code block text, only when its digest is the facts' pageContentDigest."""
    try:
        data = json.loads((root / "page-data.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            code = node.get("rawCustomCode")
            if isinstance(code, str):
                return code
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return None


def _only_approved_data_images(root, facts):
    """True only when every refusal is an unmanifested-image error whose every offending
    src is a data: image byte-identical in the digest-bound approved code. Anything else
    (blank render, https or unknown image, wrong digest, no saved code) still fails."""
    code = _approved_code(root)
    if code is None or hashlib.sha256(code.encode()).hexdigest() != facts["pageContentDigest"]:
        return False
    import ghl_verify
    try:
        raw = json.loads((root / ghl_verify.RAW_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    rows = [r for r in raw if isinstance(r, dict) and str(r.get("page_id")) == str(facts["pageId"])]
    if not rows:
        return False
    approved = _img_srcs(code)
    for row in rows:
        errors = row.get("render_errors") or []
        if (row.get("http") != 200 or not row.get("marker_in_rendered_dom") or not errors
                or not all(str(e).startswith("unmanifested_image:") for e in errors)):
            return False
        try:
            dom = Path(row.get("dom_path") or "").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        for src in _img_srcs(dom):
            if not (src.startswith("data:") and src in approved):
                return False
    return True


def _check_draft(root, facts, preview):
    """ghl_verify's own live render of the saved draft, then Skill 6's gate over it."""
    import ghl_publish_approval as gate
    import ghl_verify
    if not gate.gate_refusals(str(root), facts["pageId"]):
        return
    (root / ghl_verify.SUMMARY_REL).unlink(missing_ok=True)  # verify_all refuses an old summary
    # The approved words are not compared here: every Retry re-reads the saved draft against them before it
    # publishes (native.draft_page).
    # No expected_location_id: a preview need not name its account, and Skill 6 refuses an unnamed pass when
    # one is given. The page id was read from this account's own editor.
    step = {"step": "ad-to-text", "page_id": facts["pageId"], "preview_url": preview,
            "marker": MARKER, "location_id": facts["locationId"]}
    data_file = root / "page-data.json"
    if data_file.exists():
        step["page_data"] = json.loads(data_file.read_text(encoding="utf-8"))
    with ghl_verify._live_browser_session(f"verify-{step['step']}"):
        _phone_viewport()
        ghl_verify.verify_all(str(root), [step])
    why = gate.gate_refusals(str(root), facts["pageId"])
    if why and not _only_approved_data_images(root, facts):
        raise InstallationBlocked(f"The draft page failed its check, so the owner was not asked: {why}. "
                                  f"See {root / ghl_verify.RAW_REL}")


def review(review_file):
    """One rerunnable step. Returns (status, message); status 'approved' means Retry the install."""
    path = Path(review_file).resolve()
    saved = json.loads(path.read_text(encoding="utf-8"))
    root = path.parent
    facts, fingerprint, ref, expected = _binding(
        root.parent.parent, saved.get("locationId"), saved.get("pageId"), saved.get("url"),
        saved.get("pageContentDigest"))
    if expected != root:
        raise InstallationBlocked("This review file was changed or moved; Retry the install to write a new one")
    store = Path(os.environ.get("LAUNCH_APPROVAL_STORE", ""))
    if not store.is_absolute() or not store.is_dir():
        raise InstallationBlocked("LAUNCH_APPROVAL_STORE must be the existing private approval folder")
    _, ui = _load_skill6()
    import ghl_evidence
    preview = f"https://{ui.SHARED_PREVIEW}/preview/{facts['pageId']}?notrack=true"
    # A rerun keeps a yes only by confirming it again, so any stop below leaves no copy behind.
    record_file = store / (ref + ".json")
    record_file.unlink(missing_ok=True)
    _check_draft(root, facts, preview)

    asking = _shared("owner_approval", "owner_approval", "owner_approval.py")
    wanted = {"location_id": facts["locationId"], "action": ACTION, "object_key": facts["pageId"]}
    asked = asking.request_approval(
        kind="publish", **wanted, plan_sha256=fingerprint, requested_by="Ad to Text",
        title="Publish your Ad to Text landing page",
        summary=f"Look at the draft page first: {preview} . Your yes is for that draft's code block, at "
                f"{facts['url']}. Publishing stops if its text has changed, or if another item, tracking code or "
                f"custom CSS is found on the page; tracking code set on the whole funnel is not checked "
                f"(page fingerprint {fingerprint[:12]}).",
        view_urls=[f"See the draft page={preview}"])
    state = asking.check_status(asked["request_id"])
    if state["status"] != "approved":
        return state["status"], asking.owner_message(state)

    verifier = _shared("launch_approval_record", "signature_launch_contract", "approval_record.py")
    yes = verifier.verify(state["approval_id"], "publish", fingerprint, None, request=wanted)
    # shortcut: a yes taken back is seen when this command next runs, or FRESH after this copy at the latest.
    ghl_evidence.write_json_private(str(record_file), {
        "approval_ref": ref, "allowed_write_target": "approved_live_publication", "test_only": False,
        "revoked": False, "expires_at": yes["expires_at"], "location_id": facts["locationId"],
        "page_ids": [facts["pageId"]], "plan_sha256": fingerprint, "url": facts["url"],
        "pageContentDigest": facts["pageContentDigest"], "approval_id": yes["approval_id"],
        "approver": yes["consenting_actor_ref"], "verification_class": yes["verification_class"],
        "copied_at": datetime.now(timezone.utc).isoformat()})
    return "approved", "The owner approved this exact page. Retry the install within 60 minutes."


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
        print(f"usage: python3 -m crm.page_evidence <review.json>\n\n{__doc__}")
        raise SystemExit(0 if sys.argv[1:] in (["-h"], ["--help"]) else 2)
    try:
        status, message = review(sys.argv[1])
    except Exception as exc:
        raise SystemExit(f"Page review blocked: {exc}") from None
    print(message)
    raise SystemExit({"approved": 0, "pending": 3, "changes_requested": 4}.get(status, 5))
