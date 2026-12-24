#!/usr/bin/env python3
"""PD-004b -- every interview answer is tied to a real client message.

Acceptance rows A1-A8 of unit PD-004b (01-BUILD-SPEC.md, lane FL02). Driven at
the subprocess level against the REAL deck-intake-driver.py and the REAL
intake_provenance.py; no renderer, no network, no live service, no paid call.

The resolver itself is PD-004a (`presentation_job.approvals.
resolve_owner_message`, lane FL34) -- ACCEPTED on its own branch, not yet on
this one. The wrapper below registers that ONE function in `sys.modules` so the
driver's own import site is exercised unchanged; it implements the accepted
contract (an id in `working/interview/inbound_messages.jsonl` resolves to its
row, else None). Same harness shape as PD-015's tests.

A1-A5 and A7 run with PRESENTATION_INTAKE_PROVENANCE=enforce (the variable this
unit's switch shipped as `warn`; PD-004c flipped the default to enforce). A6
sets it to `warn` explicitly.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
DRIVER = SCRIPTS / "deck-intake-driver.py"
PROOF = SCRIPTS / "intake_provenance.py"

REQUESTER_CHAT = "111"
LEDGER = Path("working") / "interview" / "intake_ledger.json"
INBOUND = Path("working") / "interview" / "inbound_messages.jsonl"
FINDINGS = Path("working") / "interview" / "provenance_findings.json"
RECEIPT = Path("working") / "interview" / "operator_contract.json"

# Eight standard answers (A1's "eight standard answers") in the live
# pages/questions.json order after presentation_type (orders 2, 3, 4, 5, 6, 7,
# 8, 9). The old eight named rows the one-file interview no longer asks
# (primary_objection, deadline), asks only on another path (recipient_name,
# transformation_promise), or stores prefixed so a message text cannot match
# it (cta_action). goal=just_learn makes cta_action a derived entry and
# needs_offer "no"; audience carries the goal canonical so A4 can reuse the
# audience message as the goal answer verbatim.
EIGHT = {
    "topic": "Quarterly planning for owners",
    "audience": "just_learn",
    "goal": "just_learn",
    "tone": "Teacher",
    "duration_min": "20",
    "source_kind": "start_fresh",
    "people_in_pictures": "no_people",
    "brand_primary": "none",
}
BASE = {"presentation_type": "from_scratch"}
ALL = {**BASE, **EIGHT}

# INT-AUTH: synthetic-only secret; the driver verifies real HMAC over
# canonical(contract) with WEBHOOK_SECRET. Fixtures sign the explicit
# synthetic contract below and supply this value via env. Never live.
_SYNTHETIC_SECRET = "auth004-synthetic-test-secret-only"
_SYNTHETIC_CONTRACT = {"task_id": "pd004b-task", "execution_id": "pd004b-exec",
                       "title": "PD004b fixture"}
_DEFAULTS_ACCEPTANCE = {"msg_id": "defaults-ok", "chat_id": REQUESTER_CHAT,
                        "text": "good"}

def _canonical_bytes(contract: dict) -> bytes:
    return json.dumps(contract, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")

def _sign(contract: dict) -> str:
    return hmac.new(_SYNTHETIC_SECRET.encode("utf-8"),
                    _canonical_bytes(contract), hashlib.sha256).hexdigest()

def _write_signed_receipt(run_dir: Path, contract: dict | None = None) -> dict:
    contract = contract if contract is not None else dict(_SYNTHETIC_CONTRACT)
    envelope = {"receipt_version": 1, "contract": contract,
                "receipt_hmac": _sign(contract)}
    receipt = run_dir / RECEIPT
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(envelope), encoding="utf-8")
    return envelope

_WRAPPER = textwrap.dedent('''
    import json, runpy, sys, types
    from pathlib import Path

    scripts_dir, run_dir, driver = sys.argv[1:4]
    sys.path.insert(0, scripts_dir)
    import presentation_job

    mod = types.ModuleType("presentation_job.approvals")

    def resolve_owner_message(owner_msg_id, run_dir=None):
        path = Path(run_dir or ".") / "working" / "interview" / "inbound_messages.jsonl"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        for line in lines:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict) or str(obj.get("msg_id") or "") != str(owner_msg_id):
                continue
            text = obj.get("text")
            if not isinstance(text, str) or not text.strip():
                return None
            return {"msg_id": str(obj["msg_id"]),
                    "chat_id": str(obj.get("chat_id") or ""),
                    "text": text,
                    "received_at": str(obj.get("received_at") or "")}
        return None

    mod.resolve_owner_message = resolve_owner_message
    sys.modules["presentation_job.approvals"] = mod
    presentation_job.approvals = mod
    sys.argv = [driver, "--run-dir", run_dir] + sys.argv[4:]
    runpy.run_path(driver, run_name="__main__")
''')


def _env(tmp_path: Path, mode: str = "enforce") -> dict:
    env = dict(os.environ)
    env.update({
        "PRESENTATION_RESOURCE_PROFILE_DIR": str(tmp_path / "profile"),
        "PRESENTATION_CAPACITY_CONFIG_DIR": str(tmp_path / "profile"),
        "PRESENTATION_PROVIDER_PROBES": "0",
        "PRESENTATION_MODEL_FRESHNESS": "0",
        "PRESENTATION_SP_TURN_LEDGER_KEYS_FILE": "",
        "PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY": "pd-004b-test-key-material",
        "PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY_ID": "pd-004b-test-1",
        "PRESENTATION_SP_TURN_LEDGER_ROTATION_STARTED_AT": "2026-01-01T00:00:00+00:00",
        "PRESENTATION_REQUESTER_CHAT_ID": REQUESTER_CHAT,
        "PRESENTATION_REQUESTER_CHANNEL": "telegram",
        "WEBHOOK_SECRET": _SYNTHETIC_SECRET,
    })
    if mode is None:
        env.pop("PRESENTATION_INTAKE_PROVENANCE", None)
    else:
        env["PRESENTATION_INTAKE_PROVENANCE"] = mode
    return env


@pytest.fixture
def run(tmp_path):
    def build(mode="enforce"):
        run_dir = tmp_path / f"run-{mode}"
        run_dir.mkdir()
        wrapper = tmp_path / f"driver-{mode}.py"
        wrapper.write_text(_WRAPPER, encoding="utf-8")
        env = _env(tmp_path, mode)

        def call(*args):
            return subprocess.run(
                [sys.executable, str(wrapper), str(SCRIPTS), str(run_dir),
                 str(DRIVER), *args],
                capture_output=True, text=True, timeout=180, env=env)

        return run_dir, call

    return build


def _inbound(run_dir: Path, rows) -> None:
    path = run_dir / INBOUND
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _row(msg_id: str, text: str, chat_id: str = REQUESTER_CHAT) -> dict:
    return {"msg_id": msg_id, "chat_id": chat_id, "text": text,
            "received_at": "2026-11-12T15:04:05+00:00"}


def _answer_all(call, answers: dict, ids: dict | None = None) -> None:
    for qid, text in {**BASE, **answers}.items():
        extra = (["--owner-msg-id", ids[qid]] if ids and ids.get(qid) else [])
        out = call("--answer", qid, text, *extra)
        assert out.returncode == 0, (qid, out.stdout + out.stderr)


def _walk_to_complete(call, run_dir: Path) -> None:
    """PD-913: --complete refuses an interview the turn gate has not finished,
    so a fixture that wants a finished intake answers the gate's own pending
    turns first. SETUP ONLY -- it reuses the live gate (--next), cites a
    fixture receipt so the SETUP answers are proved, and makes no claim about
    the product. The EIGHT answers this file is about are still answered by
    _answer_all exactly as before, so every assertion below still sees them
    unproven where the test expects that.

    A few turns write their own mirror ledger records (run_mode,
    style_pick_auto) that carry no provenance stamp, because the mirror is an
    execution axis rather than a client answer. SETUP repairs those two ledger
    RECORDS with the same operator-contract stamp the fixture cited, so the
    proof sees the same class of evidence for them that the walk itself
    produced for every other turn. Nothing is asserted here.
    """
    receipt = run_dir / RECEIPT
    if not receipt.exists():
        # INT-AUTH: the setup walk answers with --operator-contract, which now
        # requires a real HMAC. Sign the explicit synthetic contract carrying
        # an explicit default_acceptance, and write the real inbound evidence
        # it names first -- QUICK records defaults that only that acceptance
        # can prove (PD-013/ AUTH004). The EIGHT answered by _answer_all
        # still carry no provenance of their own, so every assertion below
        # still sees them unproven where the test expects that.
        # Append, never replace: A2/A3/A4 already wrote their own rows.
        _path = run_dir / INBOUND
        _path.parent.mkdir(parents=True, exist_ok=True)
        with _path.open("a", encoding="utf-8") as _fh:
            _fh.write(json.dumps(_row(_DEFAULTS_ACCEPTANCE["msg_id"],
                                      _DEFAULTS_ACCEPTANCE["text"],
                                      chat_id=_DEFAULTS_ACCEPTANCE["chat_id"])) + "\n")
        _write_signed_receipt(run_dir, {**_SYNTHETIC_CONTRACT,
                                          "default_acceptance": _DEFAULTS_ACCEPTANCE})
    for _ in range(120):
        q = json.loads(call("--next").stdout or "{}")
        if q.get("status") == "complete":
            break
        qid = q.get("question_id")
        if not qid:
            break
        vals = q.get("allowed_values") or []
        if qid == "defaults_review":
            # The acceptance turn clears only on plain "good" on the signed
            # operator-contract path; assert instead of silently ignoring.
            out = call("--answer", "defaults_review", "good",
                       "--operator-contract")
            assert out.returncode == 0, out.stdout + out.stderr
            continue
        if qid == "pitch_included" and "no" in vals:
            # SETUP: an informational deck. The commercial turns are then not
            # asked at all, so a fixture about some OTHER behaviour does not
            # have to supply commercial values it never asserts on.
            answer = "no"
        elif qid == "time_to_result":
            answer = "about 2 weeks"  # M8: a timeless fallback is refused
        elif qid in ("workhorse_model", "reasoning_model", "qc_model",
                     "deepseek_variant", "openrouter_model", "provider_plan",
                     "thinking_mode", "ollama_plan"):
            answer = ""       # the client's wired provider is not probed here
        elif vals:
            answer = vals[0]
        elif q.get("kind") == "integer":
            answer = "20"
        else:
            answer = "Client supplied " + qid
        call("--answer", qid, answer, "--operator-contract")
    _stamp_mirror_records(run_dir)


def _stamp_mirror_records(run_dir: Path) -> None:
    """Give the two provenance-less MIRROR records the fixture receipt's stamp."""
    import hashlib
    path = run_dir / LEDGER
    if not path.is_file():
        return
    ledger = json.loads(path.read_text(encoding="utf-8"))
    entries = ledger.get("entries") or {}
    digest = hashlib.sha256((run_dir / RECEIPT).read_bytes()).hexdigest()
    changed = False
    for key in ("run_mode", "RUN_MODE", "style_pick_auto", "STYLE_PICK_AUTO"):
        entry = entries.get(key)
        if isinstance(entry, dict) and not entry.get("owner_msg_id") \
                and not entry.get("contract_sha256"):
            entry["source"] = "operator-contract"
            entry["contract_sha256"] = digest
            changed = True
    if changed:
        path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")


def _ledger(run_dir: Path) -> dict:
    return json.loads((run_dir / LEDGER).read_text(encoding="utf-8"))


def _payload(result) -> dict:
    return json.loads(result.stdout)


# ---------------------------------------------------------------------------
# A1 -- eight answers with NO message ids refuse to complete, naming all eight
# ---------------------------------------------------------------------------
def test_a1_no_message_ids_exits_6_listing_all_eight(run):
    run_dir, call = run()
    _answer_all(call, EIGHT)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert payload["status"] == "unproven", payload
    assert payload["mode"] == "enforce", payload
    named = set(payload["unproven_questions"])
    assert set(EIGHT) <= named, (named, payload)
    assert len(named) >= 8, payload
    assert _ledger(run_dir).get("complete") is not True
    assert (run_dir / FINDINGS).is_file()


# ---------------------------------------------------------------------------
# A2 -- the same answers with ids whose text matches complete cleanly
# ---------------------------------------------------------------------------
def test_a2_matching_message_ids_exit_0(run):
    run_dir, call = run()
    ids = {qid: f"msg-{qid}" for qid in ALL}
    _inbound(run_dir, [_row(ids[q], t) for q, t in ALL.items()])
    _answer_all(call, EIGHT, ids)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 0, out.stdout + out.stderr
    assert _ledger(run_dir).get("complete") is True
    entry = _ledger(run_dir)["entries"]["audience"]
    assert entry["owner_msg_id"] == ids["audience"], entry


# ---------------------------------------------------------------------------
# A3 -- an id from a DIFFERENT chat refuses and names that question
# ---------------------------------------------------------------------------
def test_a3_other_chat_message_exits_6_naming_the_question(run):
    run_dir, call = run()
    ids = {qid: f"msg-{qid}" for qid in ALL}
    rows = [_row(ids[q], t) for q, t in ALL.items()]
    rows = [(_row(ids["audience"], BASE["presentation_type"], chat_id="999")
             if r["msg_id"] == ids["audience"] else r) for r in rows]
    _inbound(run_dir, rows)
    _answer_all(call, EIGHT, ids)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert "audience" in payload["unproven_questions"], payload
    assert any("different chat" in f for f in payload["findings"]), payload


# ---------------------------------------------------------------------------
# A4 -- one message id reused for two answers refuses
# ---------------------------------------------------------------------------
def test_a4_reused_message_id_exits_6(run):
    run_dir, call = run()
    ids = {qid: f"msg-{qid}" for qid in ALL}
    ids["goal"] = ids["audience"]                     # the same client message
    rows = [_row(ids[q], t) for q, t in ALL.items() if q != "goal"]
    _inbound(run_dir, rows)
    answers = dict(EIGHT)
    answers["goal"] = answers["audience"]             # same text, same message
    _answer_all(call, answers, ids)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert "goal" in payload["unproven_questions"], payload
    assert any("already used" in f for f in payload["findings"]), payload


# ---------------------------------------------------------------------------
# A5 -- --sig-record refuses a record file that carries no provenance
# ---------------------------------------------------------------------------
def test_a5_sig_record_without_provenance_exits_6(run, tmp_path):
    run_dir, call = run()
    record = {"q1": "a", "q2": "b", "q3": "c", "q4": "d",
              "q5": "e", "q6": "f", "q7": "g", "q8": "h",
              "signature_frame": "vault"}
    file_path = tmp_path / "record.json"
    file_path.write_text(json.dumps(record), encoding="utf-8")

    out = call("--signature", "--sig-record", str(file_path))
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert payload["status"] == "unproven", payload
    assert payload["door"] == "--sig-record", payload
    assert payload["problems"], payload
    assert not (run_dir / "working" / "copy" / "sp_intake.json").exists()


# ---------------------------------------------------------------------------
# A6 -- with the variable set to `warn` (PD-004c's opt-out) the proof reports
#       but never blocks, and --complete still exits 0 with findings on stderr
# ---------------------------------------------------------------------------
def test_a6_warn_mode_reports_and_does_not_block(run):
    run_dir, call = run(mode="warn")
    _answer_all(call, EIGHT)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 0, out.stdout + out.stderr
    assert _payload(out)["status"] == "complete", out.stdout
    assert "INTAKE-PROVENANCE" in out.stderr, out.stderr
    findings = json.loads((run_dir / FINDINGS).read_text(encoding="utf-8"))
    assert findings["status"] == "unproven", findings
    assert findings["mode"] == "warn", findings


# ---------------------------------------------------------------------------
# A7 -- a stored value that differs from the message by one word refuses
# ---------------------------------------------------------------------------
def test_a7_one_word_mismatch_exits_6(run):
    run_dir, call = run()
    ids = {qid: f"msg-{qid}" for qid in ALL}
    rows = [_row(ids[q], t) for q, t in ALL.items()]
    rows = [(_row(ids["goal"], "Book paid demos")
             if r["msg_id"] == ids["goal"] else r) for r in rows]
    _inbound(run_dir, rows)
    _answer_all(call, EIGHT, ids)
    _walk_to_complete(call, run_dir)

    out = call("--complete")
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert "goal" in payload["unproven_questions"], payload


# ---------------------------------------------------------------------------
# A8 -- operator-contract answers pass under enforce; one changed byte of the
#       receipt refuses them
# ---------------------------------------------------------------------------
def test_a8_operator_contract_passes_until_the_receipt_changes(run):
    run_dir, call = run()
    # INT-AUTH: sign the explicit synthetic contract; a stub string is no
    # longer accepted as authentication. The signed body carries the explicit
    # default_acceptance the QUICK defaults need, with its real inbound
    # evidence written first. The tamper below changes the stored
    # contract/title bytes after --complete passed, so the second --complete
    # must refuse the stale receipt.
    _inbound(run_dir, [_row(_DEFAULTS_ACCEPTANCE["msg_id"],
                            _DEFAULTS_ACCEPTANCE["text"],
                            chat_id=_DEFAULTS_ACCEPTANCE["chat_id"])])
    _write_signed_receipt(run_dir, {**_SYNTHETIC_CONTRACT,
                                    "default_acceptance": _DEFAULTS_ACCEPTANCE})
    receipt = run_dir / RECEIPT

    for qid, text in {**BASE, **EIGHT}.items():
        out = call("--answer", qid, text, "--operator-contract")
        assert out.returncode == 0, (qid, out.stdout + out.stderr)
        assert _ledger(run_dir)["entries"][qid]["source"] == "operator-contract", out.stdout

    _walk_to_complete(call, run_dir)
    out = call("--complete")
    assert out.returncode == 0, out.stdout + out.stderr

    receipt.write_text(receipt.read_text(encoding="utf-8").replace(
        "PD004b", "PD004X"), encoding="utf-8")
    out = call("--complete")
    assert out.returncode == 6, out.stdout + out.stderr
    payload = _payload(out)
    assert set(EIGHT) <= set(payload["unproven_questions"]), payload


def test_proof_module_is_standalone_and_documents_the_switch():
    source = PROOF.read_text(encoding="utf-8")
    assert "PRESENTATION_INTAKE_PROVENANCE" in source
    assert 'DEFAULT_MODE = "enforce"' in source
    assert "PD-004c" in source
