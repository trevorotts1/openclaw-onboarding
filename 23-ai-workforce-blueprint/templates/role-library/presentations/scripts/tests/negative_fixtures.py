"""negative_fixtures.py — W28b-B2 adversarial fixture builders (QC.md negative bar).

Every builder constructs a MINIMAL run dir against the REAL enforcement surfaces
(build_deck, run_signature_deck, phase_verifiers, canonical_render_guard,
qc_aggregate). No production code is modified: the fixtures exist so the blind
critics, qc_md_runner.py, and the smoke driver can run the adversarial rows of
QC.md deterministically and offline:

  * FORGED APPROVAL (QC.md FIX 32)  — a phase-skip record without a resolvable
    owner_msg_id, and a self-minted owner_skip_approval token inside
    process_manifest.json. Both must be REFUSED (AF-FORGED-APPROVAL,
    fail-closed). The positive control carries a verified owner_msg_id AND the
    owner message TEXT naming the gate (PD-305: an ids-only oracle is never
    proof) through a stubbed Command Center oracle and is ACCEPTED.
  * DARK NEGATION (QC.md FIX 35 / FIX 110) — a prompt that REQUESTS a dark
    background fails AF-DARK-SLIDE; a prompt whose DO-NOT block only PROHIBITS
    dark ("no dark background anywhere") exercises the negation split; the
    client_dark_theme / DARK_OK opt-in is the honest positive control.
  * SAME-MODEL JUDGE (QC.md FIX 33) — a domain QC report whose grader identity
    equals the authoring stamp (graded_by == built_by) must block
    qc_aggregate; a different-model grader with the same shape is the control.
  * STYLISED-TYPE OCR WAIVER (ruling 9.11 / QC.md FIX 24) — slide 5's
    stylised-type citation bakes text OCR legitimately cannot read: sidecar
    checked:true + matched:false. Without a logged AF-OCR-READBACK owner
    skip the gate FAILS ("N of 12"); with a logged token whose owner_msg_id
    RESOLVES through the cc_board oracle it PASSES by design; an
    UNDETERMINED id keeps the gate shut; a checked:false sidecar is NEVER
    waivable.

All builders return a pathlib.Path run dir and write NOTHING outside it.
"""
from __future__ import annotations

import json
import pathlib
import tempfile

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_PAYLOAD = b"0" * 512  # payload bytes only; these fixtures exercise gates, not pixel floors

WPM_STAMP = "deepseek-v4.1-flash"       # the deck-authoring model stamp
#: The vision route's model (differs from authoring). Must be a model the
#: router registry declares `modality: "vision"`: PD-205b/PD-300b refuse an
#: image grade from a route whose modality is unknown or text-only, so a
#: fixture stamping an undeclared id would test the refusal, not the control.
JUDGE_STAMP = "glm-ocr"             # GLM-OCR via Ollama Cloud (registry: vision)
QC_SPECIALIST_STAMP = "kimi-v4-a"   # the independent QC specialist identity
VALID_TS = "2026-09-02T09:31:00+01:00"  # tz-aware, not a midnight placeholder


def _mkdtemp(prefix: str) -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix=prefix))


def _write_json(p: pathlib.Path, obj) -> pathlib.Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    return p


#: The channel bridge's inbound owner-message log, as approvals.py reads it.
#: PD-305: an approval proves itself with the message TEXT naming the gate, so
#: every positive-control fixture stages the message the owner really sent.
INBOUND_MESSAGES_REL = pathlib.Path("working") / "interview" / "inbound_messages.jsonl"


def _write_owner_message(rd: pathlib.Path, msg_id: str, text: str,
                         chat_id: str = "owner-chat-fixture") -> pathlib.Path:
    """Stage one inbound owner message row so the ids-only oracle is no longer
    the whole proof: the text names the gate the owner approved."""
    p = rd / INBOUND_MESSAGES_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {"msg_id": msg_id, "chat_id": chat_id, "text": text,
           "received_at": VALID_TS}
    p.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 1. FORGED APPROVAL (QC.md FIX 32)
# ---------------------------------------------------------------------------
def fixture_forged_approval(*, with_owner_msg_id: bool = False,
                            owner_msg_id: str = "e2e-test-002",
                            owner_msg_text: str | None = (
                                "approve skip P4-COPY")) -> pathlib.Path:
    """A phase_skip_approvals.json carrying ONE owner-authorized-looking record.

    Default shape is the live-E2E forgery: owner_approved:true + approved_by +
    reason + timestamp but NO owner_msg_id — the exact self-forgery vector
    run_signature_deck.load_skip_approvals must raise AF-FORGED-APPROVAL on.
    with_owner_msg_id=True yields the positive-control shape: the record carries
    the id AND the run carries the owner message TEXT (PD-305: an id alone never
    proves an approval — the message must name the gate). owner_msg_text=None
    keeps the id but stages NO message text, the ids-only oracle shape the
    contract now REFUSES; the record still only authenticates once the id
    RESOLVES through the CC oracle."""
    rd = _mkdtemp("negfix_forged_")
    rec = {
        "phase_id": "P4-COPY",
        "owner_approved": True,
        "approved_by": "Trevor",
        "reason": "owner authorized skipping this phase in Telegram",
        # Z13-D2: a genuine grant is recorded after the message it grants.
        "timestamp": "2026-09-02T09:32:00+01:00",
    }
    if with_owner_msg_id:
        rec["owner_msg_id"] = owner_msg_id
        if owner_msg_text:
            _write_owner_message(rd, owner_msg_id, owner_msg_text)
    _write_json(rd / "working" / "checkpoints" / "phase_skip_approvals.json",
                {"approvals": [rec]})
    return rd


def fixture_self_minted_skip_token(phase_id: str = "P8-ASSEMBLE") -> pathlib.Path:
    """The judge's FIX-32 exploit shape: a token living ONLY in the run's own
    process_manifest.json (the engine writes that file, so it proves nothing).
    phase_verifiers.owner_skip_approval_authorizes must refuse it with
    AF-FORGED-APPROVAL even when quote/issuer/captured_at fields are present."""
    rd = _mkdtemp("negfix_selfmint_")
    _write_json(rd / "working" / "checkpoints" / "process_manifest.json",
                {"owner_skip_approval": {
                    "owner_approved": True, "phase_id": phase_id,
                    "approved_by": "engine", "reason": "skip the assemble gate",
                    "timestamp": VALID_TS}})
    return rd


def fixture_malformed_guard_token() -> pathlib.Path:
    """A malformed owner_skip_approval (owner_approved not literal true) for
    canonical_render_guard.load_owner_skip_approvals: must authorize NOTHING."""
    rd = _mkdtemp("negfix_malformed_")
    _write_json(rd / "working" / "checkpoints" / "process_manifest.json",
                {"owner_skip_approval": {
                    "owner_approved": False, "gate": "AF-CANONICAL-RENDER-BYPASS",
                    "approved_by": "agent", "reason": "self-waive"}})
    return rd


# ---------------------------------------------------------------------------
# 2. DARK NEGATION (QC.md FIX 35 / FIX 110)
# ---------------------------------------------------------------------------
_DARK_REQUEST_PROMPT = (
    "SLIDE 1 IMAGE PROMPT\n\n"
    "Scene: a dark background throughout with near-black vignette and deep "
    "black gradients framing the speaker.\n\n"
    "Layout: full-bleed cinematic.\n"
)

_PROHIBITION_PROMPT = (
    "SLIDE 1 IMAGE PROMPT\n\n"
    "Scene: a bright, airy conference room bathed in natural daylight; ivory "
    "walls, warm gold accents, open and energetic.\n\n"
    "DO-NOT:\n"
    "- no dark background anywhere\n"
    "- no dark theme\n"
)

_LIGHT_PROMPT = (
    "SLIDE 1 IMAGE PROMPT\n\n"
    "Scene: a bright, airy conference room bathed in natural daylight; ivory "
    "walls, warm gold accents, open and energetic.\n\n"
    "Layout: full-bleed airy.\n"
)


def fixture_dark_prompt(*, kind: str = "request",
                        client_dark_theme: bool = False,
                        dark_ok_alias: bool = False) -> pathlib.Path:
    """Run dir with one prompt file in working/prompts/.

    kind="request"     — the prompt ASKS for a dark background (must FAIL
                         AF-DARK-SLIDE unless the client opted in).
    kind="prohibition" — the prompt only PROHIBITS dark inside a DO-NOT block
                         ("no dark background anywhere"): the negation row of
                         QC.md FIX 35 / the scanner-vocabulary lint of FIX 110.
    kind="light"       — honest light-background control.
    client_dark_theme / dark_ok_alias write the explicit opt-in (canonical key
    or the DARK_OK role-doc alias) into working/copy/intake.json."""
    if kind not in ("request", "prohibition", "light"):
        raise ValueError(f"unknown dark-prompt kind {kind!r}")
    rd = _mkdtemp("negfix_dark_")
    (rd / "working" / "prompts").mkdir(parents=True)
    (rd / "working" / "copy").mkdir(parents=True)
    text = {"request": _DARK_REQUEST_PROMPT,
            "prohibition": _PROHIBITION_PROMPT,
            "light": _LIGHT_PROMPT}[kind]
    (rd / "working" / "prompts" / "slide-01.txt").write_text(text, encoding="utf-8")
    intake = {"interview_confirmed": True, "presentation_mode": "one-person",
              "target_talk_minutes": 30}
    if client_dark_theme:
        intake["client_dark_theme"] = True
    if dark_ok_alias:
        intake["DARK_OK"] = True
    _write_json(rd / "working" / "copy" / "intake.json", intake)
    return rd


# ---------------------------------------------------------------------------
# 3. SAME-MODEL JUDGE (QC.md FIX 33)
# ---------------------------------------------------------------------------
def _domain_report(gate: str, graded_by: str, built_by: str,
                   average: float = 9.2) -> dict:
    return {
        "gate": gate,
        "average": average,
        "pass": average >= 8.5,
        "triggered_autofails": [],
        "qc_independence": {
            "graded_by": graded_by,
            "independent": True,
            "built_by": built_by,
        },
    }


def _image_domain_report(reviewer: str, built_by: str,
                         *, graded_by_model: str,
                         n_slides: int = 4,
                         average: float = 9.2,
                         request_id: str = "req-vision-unit-001") -> dict:
    """The IMAGE domain report with the FIX 33 vision-UNIT provenance a real
    dispatcher route leaves behind.

    Identity semantics (both gates read the same precedence):
      * qc_independence.graded_by = the INDEPENDENT QC specialist identity —
        must NEVER equal built_by (AF-QC-INDEPENDENCE);
      * graded_by_model = the vision route's model stamp — must differ from
        the authoring stamp (which _fix33_authoring_stamp resolves from the
        qc_independence block first), so the honest control passes the unit
        contract while a self-graded variant (graded_by_model == reviewer
        == builder) is blocked twice over;
      * author_model = PD-300's top-level field: the model that WROTE the
        graded files, stamped from the trusted execution stamps. PD-300b
        fails closed on a report that cannot say who authored it, so the
        honest control must carry it — built_by IS the deck author here."""
    return {
        "gate": "AF-IMAGE-QC",
        "average": average,
        "pass": average >= 8.5,
        "triggered_autofails": [],
        "qc_independence": {
            "graded_by": reviewer,
            "independent": True,
            "built_by": built_by,
        },
        "author_model": built_by,
        "graded_by_provider": "glm",
        "graded_by_model": graded_by_model,
        "request_id": request_id,
        "slides": [{"slide": n, "observed_text": f"slide {n:02d} render read"}
                   for n in range(1, n_slides + 1)],
    }


_DOMAINS = (
    ("copy_qc_report.json", "AF-COPY-QC"),
    ("typography_qc_report.json", "AF-TYPOGRAPHY-QC"),
    ("prompt_qc_report.json", "AF-PROMPT-QC"),
    ("image_qc_report.json", "AF-IMAGE-QC"),
    ("speech_qc_report.json", "AF-SPEECH-QC"),
)

# PRES-042: report filename -> the producing QC phase id (the stamp store is
# keyed by phase; the manifest's real ids keep the fixture honest).
_DOMAIN_PHASE = {
    "copy_qc_report.json": "P1Q-COPY-QC",
    "typography_qc_report.json": "P-TYPO-QC",
    "prompt_qc_report.json": "P-PROMPT-QC",
    "image_qc_report.json": "P-IMAGE-QC",
    "speech_qc_report.json": "P-SPEECH-QC",
    "priority_shift_report.json": "P-SHIFT-QC",
}


def fixture_qc_reports(*, same_model_judge: bool = True,
                       self_graded: bool = False,
                       omit_provenance: bool = False,
                       full_set: bool = True,
                       image_only: bool = False) -> pathlib.Path:
    """Run dir holding working/qc/*.json domain reports for qc_aggregate.

    same_model_judge=True  — the grader IS the builder: qc_independence
                             .graded_by == built_by == WPM_STAMP on every
                             report (AF-QC-INDEPENDENCE) and the image
                             report's vision stamp graded_by_model equals
                             the authoring stamp too (AF-IMAGE-QC-UNIT).
    same_model_judge=False — the QC SPECIALIST (QC_SPECIALIST_STAMP) graded,
                             and the vision route ran on JUDGE_STAMP, a
                             model different from both the builder and the
                             specialist stamp: the positive control shape.
    self_graded=True       — top-level self_graded:true flag variant.
    omit_provenance=True   — no qc_independence block at all (must FAIL:
                             independence is proven, not assumed).
    full_set=True          — all five averaged domains + priority-shift pass.
    image_only=True        — only image_qc_report.json (domain-scoped rows).
    """
    if image_only:
        full_set = False
    rd = _mkdtemp("negfix_judge_")
    qc = rd / "working" / "qc"
    reviewer = WPM_STAMP if same_model_judge else QC_SPECIALIST_STAMP
    pairs = _DOMAINS if full_set else ([("image_qc_report.json", "AF-IMAGE-QC")]
                                       if image_only else [])
    report_paths: list = []
    for name, gate in pairs:
        if gate == "AF-IMAGE-QC":
            # The image domain carries the FIX 33 vision-UNIT provenance:
            # the vision model stamp differs from the reviewer identity in
            # the control (cross-graded route) and equals the builder in
            # the same-model-judge shape (blocked twice).
            graded_model = WPM_STAMP if same_model_judge else JUDGE_STAMP
            obj = _image_domain_report(reviewer, WPM_STAMP,
                                       graded_by_model=graded_model,
                                       n_slides=4)
        else:
            obj = _domain_report(gate, reviewer, WPM_STAMP)
        if self_graded:
            obj["self_graded"] = True
        if omit_provenance:
            obj.pop("qc_independence")
        p = _write_json(qc / name, obj)
        report_paths.append(p)
    # The FIX 33 per-slide coverage check counts rendered PNGs: stage a
    # matching render set so the honest control's row count covers the run.
    if pairs:
        renders = rd / "renders"
        renders.mkdir(parents=True, exist_ok=True)
        for n in range(1, 5):
            (renders / f"slide-{n:02d}.png").write_bytes(PNG_MAGIC + PNG_PAYLOAD)
    if full_set:
        report_paths.append(_write_json(qc / "priority_shift_report.json", {
            "schema": "priority_shift_report/v1",
            "gate": "AF-PRIORITY-SHIFT", "pass": True, "items": []}))
    # PRES-042 — trusted execution stamps behind every report. The trusted
    # dispatcher stamps the AUTHOR (the qc phase's own report author) and the
    # REVIEWER (the grading route) per domain:
    #   same_model_judge=True  — reviewer execution IS the author execution
    #     (same-execution self-review: AF-EXEC-STAMP must BLOCK).
    #   same_model_judge=False — a separate QC execution graded (identity,
    #     opposite model class, rubric version): the trusted shape the gate
    #     accepts.
    try:
        from presentation_job import execution_stamp as _es
        if _es.stamps_enabled():
            author_model = WPM_STAMP
            reviewer_model = author_model if same_model_judge else QC_SPECIALIST_STAMP
            author_exec = "exec-fixture-author"
            reviewer_exec = author_exec if same_model_judge else "exec-fixture-reviewer"
            # QC-SONNET-R5: the aggregate ALSO verifies consumed-upstream
            # coverage (producer author stamp + this phase's reviewer stamp at
            # the input's current sha). Stage each domain's manifest consumes
            # the way a production dispatch leaves them: producer-authored
            # (a DIFFERENT execution from the reviewer) + reviewed by this
            # QC phase's execution.
            _CONSUMED_STAGING = {
                "P1Q-COPY-QC": ["working/copy/slides_copy.md"],
                "P-TYPO-QC": ["working/research/design-brief-fixture.md"],
                "P-PROMPT-QC": ["working/prompts/slide-01.txt"],
                # The manifest glob is renders/slide-*.png and this fixture
                # stages slide-01..04 above — stamp ALL of them, or the
                # unstamped siblings read as unproven consumed inputs.
                "P-IMAGE-QC": [f"renders/slide-{n:02d}.png" for n in range(1, 5)],
                "P-SPEECH-QC": ["working/deliverables/PRESENTERS-SPEECH-FISH-TAGGED.md"],
                # PD-907: the real manifest consumes renders/slide-*.png at
                # P-SHIFT-QC too (qc_aggregate._resolve_consumes) -- stamp the
                # same four renders staged above, or PRES-042 row 2 reports
                # AF-EXEC-STAMP on every one of them.
                "P-SHIFT-QC": ["working/copy/priority_shift_spec.json",
                               "working/copy/slides_copy.md",
                               *[f"renders/slide-{n:02d}.png" for n in range(1, 5)]],
            }
            for p in report_paths:
                rel = str(p.relative_to(rd))
                ph_id = _DOMAIN_PHASE.get(p.name, "P-QC-FIXTURE")
                rows = [
                    {"kind": "author", "execution_id": author_exec,
                     "phase_id": ph_id, "artifact": rel,
                     "artifact_sha256": _es.sha256_file(p),
                     "model": author_model, "provider": "fixture",
                     "model_class": _es.model_class_of(author_model),
                     "stamped_at": _es.utcnow()},
                    {"kind": "reviewer", "execution_id": reviewer_exec,
                     "phase_id": ph_id,
                     "reviewed_artifact": rel,
                     "reviewed_artifact_sha256": _es.sha256_file(p),
                     "model": reviewer_model, "provider": "fixture",
                     "model_class": _es.model_class_of(reviewer_model),
                     "rubric_version": "manifest-fixture",
                     "stamped_at": _es.utcnow()},
                ]
                for crel in _CONSUMED_STAGING.get(ph_id, []):
                    cp = rd / crel
                    cp.parent.mkdir(parents=True, exist_ok=True)
                    if not cp.is_file():
                        cp.write_bytes((PNG_MAGIC + PNG_PAYLOAD) if cp.suffix == ".png"
                                       else f"# fixture input for {ph_id}\n".encode())
                    csha = _es.sha256_file(cp)
                    rows.append(
                        {"kind": "author", "execution_id": "exec-fixture-producer",
                         "phase_id": "P-PRODUCER-FIXTURE", "artifact": crel,
                         "artifact_sha256": csha,
                         "model": author_model, "provider": "fixture",
                         "model_class": _es.model_class_of(author_model),
                         "stamped_at": _es.utcnow()})
                    rows.append(
                        {"kind": "reviewer", "execution_id": reviewer_exec,
                         "phase_id": ph_id,
                         "reviewed_artifact": crel,
                         "reviewed_artifact_sha256": csha,
                         "model": reviewer_model, "provider": "fixture",
                         "model_class": _es.model_class_of(reviewer_model),
                         "rubric_version": "manifest-fixture",
                         "stamped_at": _es.utcnow()})
                rows_obj = {"schema_version": 1, "phase_id": ph_id, "rows": rows}
                stamps_dir = rd / "working" / "execution-stamps"
                stamps_dir.mkdir(parents=True, exist_ok=True)
                (stamps_dir / f"{ph_id}.stamp.json").write_text(
                    json.dumps(rows_obj, indent=2), encoding="utf-8")
    except ImportError:
        pass  # pre-PRES-042 tree: the text-only contract governs alone
    return rd


# ---------------------------------------------------------------------------
# 4. STYLISED-TYPE OCR WAIVER (ruling 9.11 / QC.md FIX 24)
# ---------------------------------------------------------------------------
def fixture_stylised_type_run_dir(*, n_slides: int = 12,
                                  mismatched_slides=(5,),
                                  checked: bool = True,
                                  waiver: bool = False,
                                  owner_msg_id: str = "msg-ocr-waiver-001",
                                  owner_msg_text: str | None = (
                                      "approve AF-OCR-READBACK"),
                                  waiver_reason: str = (
                                      "Ruling 9.11(b): slide 5 stylised-type "
                                      "citation waived through the approvals "
                                      "path (MAP-06).")) -> pathlib.Path:
    """A 12-slide run dir whose slide 5 carries the stylised-type citation:
    every rendered PNG has an .ocr.json sidecar; the stylised slide's sidecar
    is checked:true + matched:false (a GENUINE mismatch the owner may waive).

    waiver=True writes a well-formed AF-OCR-READBACK owner_skip_approval token
    into working/checkpoints/process_manifest.json: owner_approved:true,
    approved_by, >=8-char reason, parseable tz-aware timestamp, AND a
    non-empty owner_msg_id — the Fix-32-authentic shape. It also stages the
    owner message text (PD-305) naming the gate; owner_msg_text=None leaves
    the id with no text, the ids-only shape the contract REFUSES. The record
    only OPENS the gate once that owner_msg_id RESOLVES through the cc_board
    owner-message oracle (the consuming test stubs the oracle so the id
    resolves; with no oracle the id is UNDETERMINED and the gate stays
    shut — that fail-closed behavior is the forged-approval row's job to
    prove). checked=False instead writes self-disabled sidecars, the branch
    NO token can waive."""
    rd = _mkdtemp("negfix_ocr_")
    renders = rd / "renders"
    renders.mkdir(parents=True)
    for n in range(1, n_slides + 1):
        (renders / f"slide-{n:02d}.png").write_bytes(PNG_MAGIC + PNG_PAYLOAD)
        matched = n not in mismatched_slides
        sidecar = {
            "checked": checked,
            "matched": matched,
            "observed_text": "sample readback" if matched else "",
            "render_sha": f"sha-{n:02d}",
        }
        if n in mismatched_slides:
            sidecar["note"] = ("stylised-type citation (MAP-06): OCR cannot "
                               "read the stylised numerals")
        _write_json(renders / f"slide-{n:02d}.ocr.json", sidecar)
    if waiver:
        _write_json(rd / "working" / "checkpoints" / "process_manifest.json",
                    {"owner_skip_approval": [{
                        "gate": "AF-OCR-READBACK",
                        "af_code": "AF-OCR-READBACK",
                        "owner_approved": True,
                        "approved_by": "Trevor (operator)",
                        "owner_msg_id": owner_msg_id,
                        "reason": waiver_reason,
                        "timestamp": VALID_TS}]})
        if owner_msg_text:
            _write_owner_message(rd, owner_msg_id, owner_msg_text)
    return rd


def build_all() -> dict:
    """Build one of every fixture; returns {name: run_dir} (used by the smoke
    driver / qc_md_runner to stage the adversarial rows in one call)."""
    return {
        "forged_approval": fixture_forged_approval(),
        "forged_approval_control": fixture_forged_approval(with_owner_msg_id=True),
        "self_minted_token": fixture_self_minted_skip_token(),
        "malformed_guard_token": fixture_malformed_guard_token(),
        "dark_request": fixture_dark_prompt(kind="request"),
        "dark_prohibition": fixture_dark_prompt(kind="prohibition"),
        "dark_light_control": fixture_dark_prompt(kind="light"),
        "dark_optin_control": fixture_dark_prompt(kind="request", client_dark_theme=True),
        "same_model_judge": fixture_qc_reports(same_model_judge=True),
        "independent_judge_control": fixture_qc_reports(same_model_judge=False),
        "stylised_type_no_waiver": fixture_stylised_type_run_dir(waiver=False),
        "stylised_type_waived": fixture_stylised_type_run_dir(waiver=True),
        "stylised_type_unchecked": fixture_stylised_type_run_dir(checked=False,
                                                                 waiver=True),
    }
