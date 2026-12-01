#!/usr/bin/env python3
"""test_chat_door.py -- a producer approval given in the chat the producer already uses
(Telegram, the OpenClaw Mac or web chat, SMS, WhatsApp ...) is accepted at producer and
assembly gates, with the inbound message reference recorded on the ledger row.

Operator directive 2026-12-01: client wishes are final; approval from any channel is valid and
the producer is never forced back to the Command Center board. The own-producer, confirm-name
and one-way guards stay; the ledger row names the exact inbound message (audit trail).

Run: python3 -m pytest 59-anthology-engine/tests/test_chat_door.py -q
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_bus_producer_gates as rb  # noqa: E402

REF = "telegram:1234567890:4412"


def _approvals(tmp_path):
    _rc, bundle = rb.state(tmp_path, "export-bundle", "--anthology-id", rb.AID)
    return bundle["approvals"]


def test_door_maps_are_extended_not_replaced():
    sys.path.insert(0, str(rb.SCRIPTS))
    import gate_engine as ge
    import anthology_state as st
    assert ge.DOOR_VALUE["chat"] == "chat"
    assert {"token", "board"} <= set(ge.DOOR_VALUE)          # the two original doors are untouched
    assert "chat" in st.APPROVAL_DOORS and "dashboard" in st.APPROVAL_DOORS and "nudge_link" in st.APPROVAL_DOORS


def test_chat_door_producer_approve_commits_releases_and_records_the_message(tmp_path):
    rb._seed(tmp_path)
    pk = rb._walk_to(tmp_path, "cCHAT", "s7_cover")
    rc, st = rb.gate(tmp_path, "status", "--subject-key", pk, expect_rc=0)
    assert "chat" in st["doors"]
    rc, out = rb.gate(tmp_path, "decide", "--door", "chat", "--action", "approve",
                      "--subject-key", pk, "--source-message-ref", REF, expect_rc=0)
    assert out["committed"] is True and out["door"] == "chat"
    assert out["release_tag"]["slug"] == "anthology-release-cover"      # same release bus as the board door
    rows = [r for r in _approvals(tmp_path) if r["subject_key"] == pk and r["gate"] == "s7_producer"]
    assert rows and rows[-1]["door"] == "chat"
    assert "[source_message_ref=%s]" % REF in rows[-1]["notes"]          # audit: the exact inbound message


def test_chat_door_without_a_message_reference_is_refused(tmp_path):
    rb._seed(tmp_path)
    pk = rb._walk_to(tmp_path, "cNOREF", "s7_cover")
    for extra in ([], ["--source-message-ref", "made up"], ["--source-message-ref", "telegram:1"]):
        rc, out = rb.gate(tmp_path, "decide", "--door", "chat", "--action", "approve",
                          "--subject-key", pk, *extra, expect_rc=2)
        assert out["reason"] == "missing_source_message_ref"
    assert not [r for r in _approvals(tmp_path) if r["door"] == "chat"]


def test_chat_door_is_refused_at_a_participant_gate(tmp_path):
    rb._seed(tmp_path)
    pk = "cPART::%s" % rb.AID
    rb.state(tmp_path, "upsert-participant", "--contact-id", "cPART", "--anthology-id", rb.AID,
             "--first-name", "Coauthor")
    for nxt in ("s1_avatar", "s1_gate"):
        rb.state(tmp_path, "advance-stage", "--participant-key", pk, "--to", nxt)
    rb.state(tmp_path, "record-approval", "--gate", "s1_producer", "--participant-key", pk, "--decision", "approve")
    rb.state(tmp_path, "advance-stage", "--participant-key", pk, "--to", "s2_gate")
    rb.state(tmp_path, "record-approval", "--gate", "s2_producer", "--participant-key", pk, "--decision", "approve")
    rb.state(tmp_path, "advance-stage", "--participant-key", pk, "--to", "s3_gate")
    rc, out = rb.gate(tmp_path, "decide", "--door", "chat", "--action", "select", "--subject-key", pk,
                      "--title", "Rise", "--source-message-ref", REF, expect_rc=2)
    assert out["reason"] == "door_not_allowed_for_gate"


def test_state_writer_requires_the_reference_for_chat_and_keeps_old_doors(tmp_path):
    rb._seed(tmp_path)
    pk = rb._walk_to(tmp_path, "cWRITER", "s5_chapter")
    rc, _ = rb.state(tmp_path, "record-approval", "--gate", "s5_producer", "--participant-key", pk,
                     "--decision", "approve", "--door", "chat", expect_ok=False)
    assert rc != 0                                                  # chat door with no reference: refused
    rb.state(tmp_path, "record-approval", "--gate", "s5_producer", "--participant-key", pk,
             "--decision", "approve", "--door", "dashboard")        # the original door still works


def test_confirm_order_by_chat_names_the_inbound_message(tmp_path):
    import json
    import test_gate_engine_assembly_status as ga
    ga._seed_ready(tmp_path)
    run_dir = tmp_path / "run"
    base = ["decide", "--door", "chat", "--action", "confirm_order", "--subject-key", ga.AID,
            "--producer-id", ga.PID, "--order", json.dumps([ga.P1, ga.P2]), "--run-dir", str(run_dir)]
    rc, out = ga.gate(tmp_path, *base)
    assert rc == 2 and out["reason"] == "missing_source_message_ref"
    rc, out = ga.gate(tmp_path, *base, "--source-message-ref", REF)
    assert rc == 0 and out["committed"] is True and out["door"] == "chat" and out["source_message_ref"] == REF
    rc, out = ga.gate(tmp_path, *base[:-2][:0], "decide", "--door", "chat", "--action", "confirm_order",
                      "--subject-key", ga.AID, "--producer-id", "intruder", "--order", json.dumps([ga.P1, ga.P2]),
                      "--source-message-ref", REF)
    assert rc == 2 and out["reason"] == "not_owning_producer"          # own-producer guard unchanged
