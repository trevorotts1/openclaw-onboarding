"""Synthetic local receiver, real durable inbox, policy gates and journal transport."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ats_authority as ats
import test_pb_send as base


@pytest.fixture
def route(tmp_path, monkeypatch):
    ws = base._workspace()
    person = base._bind(ws)
    directory = tmp_path / "receiver"
    directory.mkdir(mode=0o700)
    monkeypatch.setattr(ats, "state_dir", lambda: directory)
    record = dict(schema="ats.skill38-enrolled.v1", installationId="install",
                  locationId=base.TENANT, agentId="agent", hook="campaign",
                  playbookRef="conversation-workflows/offer.md", playbookSha256="b"*64)
    marker = directory / "skill38-enrolled.json"
    marker.write_text(json.dumps(record))
    marker.chmod(0o600)
    proof = dict(record, schema="ats.responder-handoff.v1", authenticated=True,
                 conversationResponder="openclaw", decision="handoff", direction="inbound",
                 channel="sms", activeClaim=True, permissionVerified=True, priorityCodeMatched=True,
                 receivingNumberVerified=True, ownershipVerified=True, contactId="crm-contact",
                 messageId="first", revision=1, expiresAtUnix=int(time.time()) + 90,
                 receivingLine="+15550000002", receivingNumber="+15550000002", phone="+15550000001",
                 releaseDigest="e"*64, origin="https://example.invalid", tenantId="org", companyId="co",
                 workspaceId="sales", permissionRevision="current", campaignId="offer",
                 conversationId="thread", claimId="claim", messageBody="private request")
    monkeypatch.setattr(ats, "_read", lambda *_: proof.copy())
    return ws, person, proof, marker


def run(ws, command, mid="first", use_route=True):
    argv = [command, "--tenant", base.TENANT, "--outbox", ws["outbox"], "--contact", "crm-contact"]
    if use_route:
        argv += ["--route", "campaign"]
    if command == "admit":
        argv += ["--message-id", mid]
    else:
        argv += ["--inbound-message-id", mid, "--identity-db", ws["identity"], "--text", "Answer",
                 "--channel", "sms", "--transport", "journal", "--journal", ws["journal"]]
    if command == "reply" and ws.get("handoff"):
        argv += ["--handoff-db", ws["handoff"]]
    rc, out = base._run(argv)
    assert "private request" not in out and "+1555" not in out
    return rc


def test_restart_and_duplicate(route):
    ws, _, proof, _ = route
    for mid in ("first", "second"):
        proof.update(messageId=mid, claimId="claim-" + mid)
        assert run(ws,"admit",mid) == 0
        assert run(ws,"admit",mid) == 3
        assert run(ws,"reply",mid,False) == 4
        assert run(ws,"reply",mid) == 0
    assert base._sends(ws) == 2


@pytest.mark.parametrize("delta", [
    {"conversationResponder":"native"}, {"conversationResponder":"crm_sender_pro"},
    {"permissionVerified":False}, {"ownershipVerified":False}, {"expiresAtUnix":0},
    {"revision":2}, {"messageBody":"changed"}, {"playbookSha256":"a"*64},
    {"receivingNumber":"+15550000003"}, {"installationId":"other"}, {"campaignId":"other"},
    {"contactId":"other"}, {"workspaceId":"other"}, {"channel":"email"}, {"activeClaim":False},
])
def test_drift(route, delta):
    ws, _, proof, _ = route
    assert run(ws,"admit") == 0
    proof.update(delta)
    assert run(ws,"reply") == 4 and not base._sends(ws)


def test_stop(route):
    ws, person, _, _ = route
    assert run(ws,"admit") == 0
    base.consent_gate.ConsentStore(base.tenant_identity.TenantIdentity(ws["identity"])).global_stop(
        base.TENANT, person, reason="stop", actor="fixture")
    assert run(ws,"reply") == 4 and not base._sends(ws)


def test_missing_marker(route):
    ws, _, _, marker = route
    assert run(ws,"admit") == 0
    marker.unlink()
    assert run(ws,"reply") == 4 and not base._sends(ws)


def test_at_dispatch(route,monkeypatch):
    ws, _, proof, _ = route
    assert run(ws,"admit") == 0
    replies = iter([proof, dict(proof,activeClaim=False)])
    monkeypatch.setattr(ats,"_read",lambda *_:next(replies))
    assert run(ws,"reply") == 4 and not base._sends(ws)


@pytest.mark.parametrize("change", ["stop", "human", "claim"])
def test_change_after_initial_allow_prevents_send(route, monkeypatch, change):
    """A decision can change while Skill 38 is collecting the final authority."""
    ws, person, proof, _ = route
    assert run(ws, "admit") == 0
    ledger = base.consent_gate.ConsentStore(base.tenant_identity.TenantIdentity(ws["identity"]))
    reads = []

    def authority(*_):
        snapshot = proof.copy()
        reads.append(snapshot)
        if len(reads) == 2:  # First gate just read consent and ownership.
            if change == "claim":
                proof["activeClaim"] = False
            elif change == "stop":
                ledger.global_stop(base.TENANT, person, reason="stop", actor="fixture")
            else:
                ledger.human_takeover(base.TENANT, person, actor="fixture", reason="human")
        return snapshot

    monkeypatch.setattr(ats, "_read", authority)
    assert run(ws, "reply") == 4
    assert len(reads) >= 2
    assert base._sends(ws) == 0


def test_same_user_socket(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = Path("check.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
        srv.bind(str(path))
        path.chmod(0o600)
        srv.listen()
        def handle():
            client, _ = srv.accept()
            with client:
                client.sendall(client.recv(4096))
        th = threading.Thread(target=handle,daemon=True)
        th.start()
        assert ats._read(path, {"probe":1}) == {"probe":1}
        th.join(2)
    path.chmod(0o666)
    with pytest.raises(ats.Denied):
        ats._read(path, {})


def test_template():
    text = ats.mapped_template("offer", outbox="/private/out box", identity_db="/private/identity",
                               handoff_db="/private/identity", sent_index="/private/index", approval_ref="pilot")
    assert text.count("--route offer ") == 2 and "--transport ghl" in text
    assert "{{channel}}" in text and "{{message_body}}" in text


def test_cannot_drop_route(route):
    ws, _, _, _ = route
    assert run(ws,"admit",use_route=False) == 4
    assert run(ws,"reply",use_route=False) == 4
    assert not base._sends(ws)


def test_unrelated_installation(route):
    ws, _, _, _ = route
    assert ats.check("another", "contact", "id", None) is None
    assert ats.check(base.TENANT, "contact", "id", None, "email") is None


def test_followup_requires_verified_thread(route):
    ws, _, proof, _ = route
    proof.update(priorityCodeMatched=False, messageBody="A follow-up question")
    assert run(ws,"admit") == 4
    proof.update(continuationVerified=True)
    assert run(ws,"admit") == 0
    assert run(ws,"reply") == 0
    assert base._sends(ws) == 1


def test_ambiguous_authority(route):
    ws, _, proof, _ = route
    proof.update(continuationVerified=True)
    assert run(ws,"admit") == 4
    assert not base._sends(ws)


def test_cannot_replace_handoff_ledger(route):
    ws, _, _, _ = route
    assert run(ws, "admit") == 0
    ws["handoff"] = str(Path(ws["dir"]) / "other.sqlite")
    assert run(ws, "reply") == 4 and not base._sends(ws)
