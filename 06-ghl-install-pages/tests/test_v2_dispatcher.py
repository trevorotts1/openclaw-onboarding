"""MOCK-only unit tests — v2_dispatcher (the bounded Funnels-dept dispatcher).

These tests are MOCK-ONLY. The ``builder`` is an injected fake (NO seed/activate,
NO REST autosave, NO live GHL, NO browser, NO network). The canonical verifier is
driven through ghl_verify with an injected fetcher elsewhere; here we inject a
fake verifier OR pass pages that the real ghl_verify reduces with a stubbed
fetcher. The assertions cover the SOP §1 bounded-dispatcher CONTRACT:

  * the state machine backlog -> dispatched -> building -> verified | FAILED,
  * HARD max_inflight=1 (a task is left in backlog, never a 2nd concurrent build),
  * the wall-clock cap converts a HANG / over-long build into a FAILED (the
    HTTP-000-hang fix) — never an indefinite stall,
  * a crashed builder -> FAILED with the partial evidence + reason recorded,
  * the sub-account location gate failure blocks `verified` (NO-COMINGLING),
  * the telemetry-scrub gate blocks `verified` while a leak remains,
  * a clean build reaches `verified` and records the verdict honestly (a FAIL
    overall_pass is reported, never massaged to pass).

No real client/operator names, ids, emails, or location-ids appear.
"""
from __future__ import annotations

import builtins
import json
import os
import sys

_TOOLS_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "tools"))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import pytest

import v2_dispatcher as disp
import ghl_verify as gv
import ghl_rest_canvas
import persona_bundle_ladder  # noqa: E402 — U22/B-U8 CC/local-rung dispatcher-integration tests


FAKE_TASK = {"id": "taskFAKE", "brand": "Fictional Soap Co",
             "location_id": "LOCATIONfake0000", "brief": "build a funnel"}


def _fake_verifier(overall: bool, passed: int = 1, total: int = 1):
    """Injected verifier mirroring ghl_verify.verify_all's return contract."""
    def _v(evidence_root, pages, **kw):
        summary = {"overall_pass": overall, "passed": passed, "total": total,
                   "failed": total - passed}
        # Write the two canonical files so the evidence tree looks real.
        os.makedirs(os.path.join(evidence_root, "scorecard"), exist_ok=True)
        with open(os.path.join(evidence_root, "scorecard", "verify-summary.json"), "w") as f:
            json.dump(summary, f)
        return {"raw": [], "summary": summary, "raw_path": "", "summary_path": ""}
    return _v


def _builder_ok(pages=None, gate_ok=True, duration=10.0):
    pages = pages if pages is not None else [{"step": "optin", "preview_url": "u", "marker": "m"}]
    def _b(task, evidence_root):
        # A real builder writes ledgers as it goes; the fake writes a stub ledger.
        os.makedirs(os.path.join(evidence_root, "funnel"), exist_ok=True)
        with open(os.path.join(evidence_root, "funnel", "ledger.json"), "w") as f:
            json.dump({"built": True}, f)
        return {"pages": pages, "location_gate_ok": gate_ok, "duration_s": duration}
    return _b


# ── max_inflight = 1 (never a second concurrent build over the fixture) ───────

class TestMaxInflight:
    def test_left_in_backlog_when_inflight_full(self, tmp_path):
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(True), inflight_now=1, max_inflight=1)
        assert res.state == disp.STATE_BACKLOG
        assert "max_inflight" in res.reason
        # task-record.json reflects the backlog hold.
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["state"] == "backlog"


# ── wall-clock cap converts a hang / over-long build into FAILED ──────────────

class TestWallClockCap:
    def test_over_cap_is_failed_not_stall(self, tmp_path):
        # Builder "ran" 5000s — over the 1800s cap -> FAILED (the HTTP-000 fix).
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(duration=5000.0),
            verifier=_fake_verifier(True), wallclock_cap_s=1800)
        assert res.state == disp.STATE_FAILED
        assert "timeout" in res.reason
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["state"] == "FAILED"
        assert rec["build_duration_s"] == 5000.0

    def test_under_cap_proceeds(self, tmp_path):
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(duration=10.0),
            verifier=_fake_verifier(True), wallclock_cap_s=1800)
        assert res.state == disp.STATE_VERIFIED


# ── a crashed builder -> FAILED with the reason recorded (evidence kept) ──────

class TestBuilderCrash:
    def test_builder_exception_is_failed(self, tmp_path):
        def _boom(task, root):
            raise RuntimeError("seed/activate failed")
        res = disp.dispatch_one(FAKE_TASK, str(tmp_path), builder=_boom,
                                verifier=_fake_verifier(True))
        assert res.state == disp.STATE_FAILED
        assert "builder raised" in res.reason
        assert "seed/activate failed" in res.reason


# ── sub-account location gate failure blocks `verified` (NO-COMINGLING) ───────

class TestLocationGate:
    def test_gate_not_ok_blocks_verified(self, tmp_path):
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(gate_ok=False),
            verifier=_fake_verifier(True))
        assert res.state == disp.STATE_FAILED
        assert "location gate" in res.reason.lower()


# ── telemetry-scrub gate blocks `verified` while a leak remains ───────────────

class TestTelemetryGate:
    def test_leaked_telemetry_is_scrubbed_then_passes(self, tmp_path):
        # A dirty telemetry file is scrubbed by the gate; after scrub it is clean,
        # so the build proceeds to verified.
        tdir = tmp_path / "logs"
        tdir.mkdir()
        tfile = tdir / "agent-turn-3.out.json"
        tfile.write_text(json.dumps({"tools": ["redacted-client__messages_send"]}))
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(True), telemetry_glob=[str(tfile)])
        assert res.state == disp.STATE_VERIFIED
        # The file on disk is now scrubbed clean.
        import scrub_turn_telemetry as scrub
        assert scrub.is_clean(tfile.read_text())


# ── clean build reaches verified; the verdict is recorded HONESTLY ────────────

class TestVerifiedHonestVerdict:
    def test_overall_pass_true_is_truthy_result(self, tmp_path):
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(True, passed=2, total=2))
        assert res.state == disp.STATE_VERIFIED
        assert bool(res) is True
        assert res.verify["overall_pass"] is True

    def test_overall_fail_recorded_not_massaged(self, tmp_path):
        # The build ran and verified, but the canonical verifier says FAIL (e.g.
        # markers didn't land). S06-01: the dispatcher records STATE_FAILED with
        # the honest counts - it never records verified and never massages it to pass.
        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(False, passed=1, total=6))
        assert res.state == disp.STATE_FAILED
        assert bool(res) is False              # truthiness requires overall_pass
        assert res.verify["overall_pass"] is False
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["verify_overall_pass"] is False
        assert rec["verify_passed"] == 1 and rec["verify_total"] == 6
        assert rec["state"] == disp.STATE_FAILED


# ── integration with the REAL ghl_verify (injected fetcher, no network) ───────

class TestWithRealVerifier:
    def test_real_verifier_consistent_files(self, tmp_path):
        # Use the REAL ghl_verify.verify_all but inject a fake fetcher so no
        # network happens — proves the dispatcher + canonical verifier compose.
        pages = [{"step": "optin", "page_id": "P1", "preview_url": "u1", "marker": "m"},
                 {"step": "home", "page_id": "P2", "preview_url": "u2", "marker": "m"}]
        for p in pages:  # the saved blob the real verifier demands
            p["page_data"] = ghl_rest_canvas.new_page_blob(
                "<p>x</p>", page_id=p["page_id"], funnel_id="f",
                location_id=FAKE_TASK["location_id"])
        results = {"u1": {"ok": True, "http": 200, "marker_found": True, "url": "u1"},
                   "u2": {"ok": False, "http": 200, "marker_found": False, "url": "u2"}}

        def _fetch(url, marker):
            return results.get(url, {"ok": False, "http": None, "marker_found": False, "url": url})

        def _real_verifier(evidence_root, pgs, **kw):
            return gv.verify_all(evidence_root, pgs, fetcher=_fetch, **kw)

        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path), builder=_builder_ok(pages=pages),
            verifier=_real_verifier)
        assert res.state == disp.STATE_FAILED
        # 1/2 truth -> overall FAIL, reported honestly.
        assert res.verify["passed"] == 1 and res.verify["total"] == 2
        assert res.verify["overall_pass"] is False
        # The two canonical files exist and agree.
        raw = json.load(open(os.path.join(tmp_path, "logs", "final-preview-verify.json")))
        summary = json.load(open(os.path.join(tmp_path, "scorecard", "verify-summary.json")))
        gv.assert_consistent(summary, raw)


class TestShapeSurfaceReachesVerifier:
    def test_form_survey_and_community_tasks_mark_their_pages_exempt(self, tmp_path):
        seen = []

        def _cap(evidence_root, pages, **kw):
            seen.append([dict(p) for p in pages])
            return _fake_verifier(True)(evidence_root, pages, **kw)

        res = disp.dispatch_one(
            {**FAKE_TASK, "job_type": "form"}, str(tmp_path),
            builder=_builder_ok(pages=[{"step": "form", "preview_url": "u", "marker": "m"}]),
            verifier=_cap)
        assert res.state == disp.STATE_VERIFIED
        assert seen[-1][0].get("surface") == "form"

        disp.dispatch_one(  # a page that names its own surface keeps it
            {**FAKE_TASK, "job_type": "form"}, str(tmp_path / "host"),
            builder=_builder_ok(pages=[{"step": "host", "surface": "funnel", "preview_url": "u",
                                        "marker": "m"}]),
            verifier=_cap)
        assert seen[-1][0].get("surface") == "funnel"

        seen.clear()
        disp.dispatch_one(FAKE_TASK, str(tmp_path / "funnel"),
                          builder=_builder_ok(pages=[{"step": "optin", "preview_url": "u", "marker": "m"}]),
                          verifier=_cap)
        assert seen[-1][0].get("surface") is None


# ── B6 ADDITIONS: gate-tamper and MOCK-trust assertions ──────────────────────
#
# The diagnostic showed the gate could be bypassed by hand-writing ledgers.
# These tests assert that:
#   (a) a build whose gate output is tampered becomes FAILED (never VERIFIED),
#   (b) a trust:'MOCK' / MOCK-DO-NOT-SHIP run can never be presented as shippable.

class TestGateTamperBecomesFailedState:
    """dispatch_one reaching 'verified' requires the gate output to be clean.

    Feed a build whose canonical verify output is tampered (summary.overall_pass
    flipped from False to True by hand) and assert the task becomes FAILED, not
    VERIFIED.  This tests the dispatcher's ability to re-validate the gate output
    rather than trusting the summary it reads from disk.

    If the dispatcher does not yet call a gate re-validator (B2 not landed), the
    test is skipped.
    """

    def test_tampered_gate_output_is_failed_not_verified(self, tmp_path):
        # Check whether the dispatcher supports a gate_validator injection.
        if not hasattr(disp, "dispatch_one") or "gate_validator" not in str(
            disp.dispatch_one.__code__.co_varnames
        ):
            pytest.skip(
                "dispatch_one does not yet accept gate_validator (B2 pending)"
            )

        pages = [{"step": "optin", "preview_url": "u1", "marker": "m"}]
        # The "honest" fetcher: page 500s → overall_pass = False.
        results = {"u1": {"ok": False, "http": 500, "marker_found": False, "url": "u1"}}

        def _fetch(url, marker):
            return results.get(url, {"ok": False, "http": None,
                                     "marker_found": False, "url": url})

        def _real_verifier(evidence_root, pgs, **kw):
            out = gv.verify_all(evidence_root, pgs, fetcher=_fetch, **kw)
            # Tamper the on-disk summary to claim overall_pass=True (the forgery).
            summary_path = out["summary_path"]
            forged = json.load(open(summary_path))
            forged["overall_pass"] = True        # the lie
            forged["passed"] = forged["total"]   # cover the counts
            forged["failed"] = 0
            with open(summary_path, "w") as f:
                json.dump(forged, f)
            return out

        def _gate_validator(summary_path, raw_path):
            """Re-derive from raw and reject if summary is more optimistic."""
            raw = json.load(open(raw_path))
            summary = json.load(open(summary_path))
            gv.assert_consistent(summary, raw)  # raises VerifyContradiction

        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path),
            builder=_builder_ok(pages=pages),
            verifier=_real_verifier,
            gate_validator=_gate_validator,
        )
        assert res.state == disp.STATE_FAILED, \
            "a tampered gate output must FAIL the build, not reach VERIFIED"
        assert "tamper" in res.reason.lower() or "contradiction" in res.reason.lower() \
               or "consistent" in res.reason.lower(), \
            f"reason must mention the contradiction; got: {res.reason!r}"


class TestMockTrustCannotShipAsVerified:
    """A run with trust:'MOCK' in the task or in the build output must never be
    presented as shippable/verified — it is test scaffolding only.

    The MOCK-DO-NOT-SHIP sentinel prevents a mock run from accidentally being
    promoted to a real build.  If the dispatcher does not yet check this flag,
    the test is skipped.
    """

    def test_mock_task_cannot_reach_verified(self, tmp_path):
        mock_task = dict(FAKE_TASK, trust="MOCK")
        if not hasattr(disp, "MOCK_DO_NOT_SHIP"):
            pytest.skip("MOCK_DO_NOT_SHIP sentinel not yet implemented (B2 pending)")

        res = disp.dispatch_one(
            mock_task, str(tmp_path),
            builder=_builder_ok(),
            verifier=_fake_verifier(True),
        )
        # A MOCK task must never reach STATE_VERIFIED (it is not shippable).
        assert res.state != disp.STATE_VERIFIED, \
            "a trust:'MOCK' task must not reach STATE_VERIFIED"

    def test_mock_sentinel_in_build_output_blocks_verified(self, tmp_path):
        """If the builder returns trust:'MOCK' in its output, the dispatcher must
        block the build from reaching STATE_VERIFIED."""
        if not hasattr(disp, "MOCK_DO_NOT_SHIP"):
            pytest.skip("MOCK_DO_NOT_SHIP sentinel not yet implemented (B2 pending)")

        def _mock_builder(task, root):
            os.makedirs(os.path.join(root, "funnel"), exist_ok=True)
            return {
                "pages": [{"step": "optin", "preview_url": "u", "marker": "m"}],
                "location_gate_ok": True,
                "duration_s": 5.0,
                "trust": disp.MOCK_DO_NOT_SHIP,  # the sentinel
            }

        res = disp.dispatch_one(
            FAKE_TASK, str(tmp_path),
            builder=_mock_builder,
            verifier=_fake_verifier(True),
        )
        assert res.state != disp.STATE_VERIFIED, \
            "a build with MOCK_DO_NOT_SHIP trust must not reach STATE_VERIFIED"


# ── STEP 0 template matcher injection + complete-funnel handoff ──────────────

class TestStep0AndFunnelHandoff:
    """STEP 0 matcher is an injected/advisory callable; it must run, never block, and
    its linked-automations must be persisted as the P4->P5 handoff on a verified build."""

    def test_injected_step0_runs_and_records_template_match(self, tmp_path):
        seen = {}

        def _step0(task, evidence_root):
            seen["called"] = True
            return {"decision": "USE_TEMPLATE",
                    "template_match": {"decision": "USE_TEMPLATE",
                                       "matched_template": "webinar-funnel"}}

        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(True), step0_matcher=_step0)
        assert seen.get("called") is True
        assert res.state == disp.STATE_VERIFIED

    def test_step0_failure_never_blocks_the_build(self, tmp_path):
        def _boom_step0(task, evidence_root):
            raise RuntimeError("matcher exploded")

        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path), builder=_builder_ok(),
            verifier=_fake_verifier(True), step0_matcher=_boom_step0)
        # advisory glue — a matcher crash is recorded but the build still verifies
        assert res.state == disp.STATE_VERIFIED

    def test_linked_automations_become_skill44_handoff_artifact(self, tmp_path):
        # A task carrying linked_automations (as STEP 0 would attach) must, on a verified
        # build, write routing/skill44-handoff.json with the build_now automations.
        task = dict(FAKE_TASK)
        task["funnel_template_id"] = "follow-up-funnel"
        task["timing"] = {"requirements": [{"id": "day4", "kind": "event",
                           "anchor": "registration", "offset": 4, "unit": "days"}],
                          "anchors": {"registration": {"source": "fixture.registration_timestamp"}}}
        task["linked_automations"] = {
            "found": True,
            "automations": [
                {"automation_id": "soap-opera-sequence", "category": "sales-close-sequences",
                 "build_now": True},
                {"automation_id": "seinfeld-daily-sequence", "category": "sales-close-sequences",
                 "build_now": False},
            ],
        }
        res = disp.dispatch_one(
            task, str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_VERIFIED
        handoff_path = os.path.join(tmp_path, "routing", "skill44-handoff.json")
        assert os.path.isfile(handoff_path)
        handoff = json.load(open(handoff_path))
        assert handoff["funnel_template_id"] == "follow-up-funnel"
        assert handoff["timing"] == task["timing"]
        assert handoff["timing_brief"] == task["brief"]
        assert handoff["location_id"] == task["location_id"]
        assert handoff["timing_review_required"] is True
        ids = [a["automation_id"] for a in handoff["to_build"]]
        assert ids == ["soap-opera-sequence"]            # only build_now=True
        # T0-18: this assertion used to read `is False`, encoding the defect as
        # correct. SKILL.md declares the P4->P5 seam a REQUIRED producer-consumer
        # step for full-funnel work; a task with at least one build_now
        # automation is exactly that, so the artifact must say so.
        assert handoff["mandatory"] is True
        # The verdict must point at the artifact it depends on.
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["skill44_handoff_path"] == handoff_path

    def test_reference_only_link_map_is_not_mandatory(self, tmp_path):
        # T0-18 anti-false-positive: "mandatory" is the FULL-FUNNEL condition, not
        # "any link map at all". A map carrying only reference material creates no
        # build obligation and must not be stamped mandatory.
        task = dict(FAKE_TASK)
        task["funnel_template_id"] = "follow-up-funnel"
        task["linked_automations"] = {
            "found": True,
            "automations": [
                {"automation_id": "seinfeld-daily-sequence", "build_now": False},
            ],
        }
        res = disp.dispatch_one(
            task, str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_VERIFIED
        handoff = json.load(open(os.path.join(tmp_path, "routing", "skill44-handoff.json")))
        assert handoff["to_build"] == []
        assert handoff["mandatory"] is False

    def test_handoff_persistence_failure_fails_the_dispatch(self, tmp_path, monkeypatch):
        # T0-18, the load-bearing case. The verified state used to be written
        # BEFORE the handoff, the handoff was stamped optional, and every
        # persistence error was swallowed by `except Exception: pass` -- so a
        # full-funnel task whose handoff could not be persisted returned VERIFIED
        # while Skill 44 never received the work.
        task = dict(FAKE_TASK)
        task["funnel_template_id"] = "follow-up-funnel"
        task["linked_automations"] = {
            "found": True,
            "automations": [
                {"automation_id": "soap-opera-sequence", "build_now": True},
            ],
        }

        real_open = builtins.open

        def _blocked_open(path, mode="r", *a, **kw):
            # Break ONLY the handoff artifact. Everything else -- including the
            # task-record the dispatcher must still be able to write in order to
            # report the failure -- keeps working.
            if "skill44-handoff.json" in str(path) and "w" in str(mode):
                raise OSError(28, "No space left on device")
            return real_open(path, mode, *a, **kw)

        monkeypatch.setattr(builtins, "open", _blocked_open)
        res = disp.dispatch_one(
            task, str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        monkeypatch.undo()

        assert res.state == disp.STATE_FAILED, (
            "a full-funnel build whose mandatory handoff could not be persisted "
            "must NOT return verified")
        assert "HANDOFF PERSISTENCE FAILED" in res.reason
        # The ledger must agree with the returned verdict -- not say verified.
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["state"] == disp.STATE_FAILED

    def test_no_link_map_still_verifies(self, tmp_path):
        # ANTI-FALSE-POSITIVE: the overwhelming majority of builds carry no
        # linked_automations at all. They must be completely unaffected -- this is
        # what keeps the fail-closed handoff from turning healthy boxes red.
        task = dict(FAKE_TASK)
        res = disp.dispatch_one(
            task, str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_VERIFIED
        assert not os.path.exists(os.path.join(tmp_path, "routing", "skill44-handoff.json"))


# ── FAB-QC build-quality gate (>= 8.5) wired into the verified verdict ───────

class TestFabQcGate:
    """The FAB-QC overlay is BINDING when the build emits evidence, a NO-OP otherwise."""

    def _write_fab_evidence(self, root, *, placeholder: bool):
        os.makedirs(os.path.join(root, "routing"), exist_ok=True)
        os.makedirs(os.path.join(root, "build"), exist_ok=True)
        os.makedirs(os.path.join(root, "scorecard"), exist_ok=True)
        # template stored alongside, referenced relatively from routing/
        tmpl = {"pageStructure": [{"page": "optin", "blocks": ["hero"]}],
                "copyFramework": {"primaryPersona": "Russell Brunson"}, "books": ["DotCom Secrets"]}
        with open(os.path.join(root, "tmpl.json"), "w") as f:
            json.dump(tmpl, f)
        with open(os.path.join(root, "routing", "match-decision.json"), "w") as f:
            json.dump({"matched_template_id": "squeeze-page", "template_path": "../tmpl.json",
                       "intent_mode": "HANDS_OFF_DO_IT_ALL", "flex_decision": "USE_TEMPLATE",
                       "funnel_template_id": "squeeze-page"}, f)
        hero = ("[HEADLINE]" if placeholder else
                "Get the free funnel swipe file today and finally grow the email list you have "
                "put off building for months. Inside you get the exact opt-in page, the seven "
                "email follow-up sequence, and the pre-launch checklist we use to ship a "
                "converting funnel in a single focused afternoon with nothing left to guesswork.")
        with open(os.path.join(root, "build", "fab-artifact.json"), "w") as f:
            json.dump({"pages": [{"copy": {"hero": hero}}]}, f)
        with open(os.path.join(root, "persona-selection-log.md"), "w") as f:
            f.write("selected_persona: russell-brunson\n")

    def test_subthreshold_fab_downgrades_to_failed(self, tmp_path):
        self._write_fab_evidence(str(tmp_path), placeholder=True)  # surviving [HEADLINE] -> D2 hard miss
        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_FAILED
        assert "FAB-QC GATE" in res.reason
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_qc"]["ran"] is True and rec["fab_qc"]["passed"] is False

    def test_passing_fab_stays_verified(self, tmp_path):
        self._write_fab_evidence(str(tmp_path), placeholder=False)
        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_VERIFIED
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_qc"]["ran"] is True and rec["fab_qc"]["passed"] is True

    def test_no_fab_evidence_is_a_noop(self, tmp_path):
        # No match-decision/fab-artifact -> overlay is a no-op, build still verifies.
        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path), builder=_builder_ok(), verifier=_fake_verifier(True))
        assert res.state == disp.STATE_VERIFIED
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_qc"]["ran"] is False


# ── FAB-ARTIFACT PRODUCER (D4): the gate fires on a REAL build, not a hand fixture ──
#
# These prove the D4 closure: NOTHING hand-writes build/fab-artifact.json here. STEP 0
# writes routing/match-decision.json (a real receipt), the injected builder returns the
# pages it built WITH the copy it wrote, and the dispatcher's PRODUCER normalises that
# real build result into build/fab-artifact.json so the FAB-QC gate genuinely scores it.

class TestFabArtifactProducer:
    """The dispatcher emits build/fab-artifact.json from the real build result so FAB-QC fires."""

    @staticmethod
    def _step0_writes_receipt(pages, *, persona="Russell Brunson", flex="USE_TEMPLATE"):
        """An injected STEP 0 that writes a real routing/match-decision.json + matched template
        (exactly as funnel_matcher.step0_match does) and mutates the task to a template plan.
        It does NOT write build/fab-artifact.json — that is the dispatcher's job to prove."""
        def _s0(task, evidence_root):
            routing = os.path.join(evidence_root, "routing")
            os.makedirs(routing, exist_ok=True)
            tmpl = {"pageStructure": [{"page": n, "blocks": ["hero"]} for n in pages],
                    "copyFramework": {"primaryPersona": persona}, "books": ["DotCom Secrets"]}
            with open(os.path.join(routing, "matched-template.json"), "w") as f:
                json.dump(tmpl, f)
            with open(os.path.join(routing, "match-decision.json"), "w") as f:
                json.dump({"matched_template_id": "squeeze-page",
                           "template_path": "matched-template.json",
                           "intent_mode": "HANDS_OFF_DO_IT_ALL", "flex_decision": flex}, f)
            task["pages"] = [{"name": n} for n in pages]
            return {"decision": flex,
                    "template_match": {"decision": flex, "matched_template": "squeeze-page"}}
        return _s0

    @staticmethod
    def _builder_with_copy(copy):
        """A builder that returns the pages it built WITH the copy it wrote (the contract that
        lets the producer emit a scoreable artifact)."""
        def _b(task, evidence_root):
            os.makedirs(os.path.join(evidence_root, "funnel"), exist_ok=True)
            # the copy step logs which persona it used (build evidence FAB-QC D4 reads)
            with open(os.path.join(evidence_root, "persona-selection-log.md"), "w") as f:
                f.write("selected_persona: russell-brunson\nrationale: matched template voice\n")
            plan = task.get("pages") or [{"name": "Opt-In"}]
            built = [{"name": p.get("name", f"p{i}"), "preview_url": f"u{i}",
                      "marker": "m", "copy": dict(copy)} for i, p in enumerate(plan)]
            return {"pages": built, "location_gate_ok": True, "duration_s": 5.0}
        return _b

    def test_producer_emits_artifact_and_gate_fires_on_real_path(self, tmp_path):
        # NOTE: no build/fab-artifact.json is hand-written anywhere in this test.
        real_copy = {"hero": ("Get the free funnel swipe file today and finally grow the email list "
                              "you have put off building for months. Inside you get the exact opt-in "
                              "page, the seven email follow-up sequence, and the pre-launch checklist "
                              "we use to ship a converting funnel in a single focused afternoon."),
                     "cta": "Enter your best email now to receive instant access to the download"}
        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path),
            builder=self._builder_with_copy(real_copy),
            verifier=_fake_verifier(True, passed=2, total=2),
            step0_matcher=self._step0_writes_receipt(["Opt-In", "Thank You"]))
        # the dispatcher's PRODUCER created the artifact from the real build (it did not pre-exist)
        art_path = os.path.join(tmp_path, "build", "fab-artifact.json")
        assert os.path.isfile(art_path), "dispatcher must emit build/fab-artifact.json from the build"
        art = json.load(open(art_path))
        assert art["generated_by"] == "fab_artifact.build_funnel_artifact"
        assert art["pages"][0]["copy"]["hero"].startswith("Get the free funnel swipe")
        # the gate RAN against that produced artifact (not a fixture) and passed
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_artifact"]["emitted"] is True
        assert rec["fab_qc"]["ran"] is True and rec["fab_qc"]["passed"] is True
        assert res.state == disp.STATE_VERIFIED

    def test_producer_thin_copy_makes_the_gate_fail(self, tmp_path):
        # The builder echoes placeholder copy -> the produced artifact trips FAB-QC D2 -> FAILED.
        res = disp.dispatch_one(
            dict(FAKE_TASK), str(tmp_path),
            builder=self._builder_with_copy({"hero": "[HEADLINE]", "cta": "TODO"}),
            verifier=_fake_verifier(True, passed=2, total=2),
            step0_matcher=self._step0_writes_receipt(["Opt-In", "Thank You"]))
        assert res.state == disp.STATE_FAILED
        assert "FAB-QC GATE" in res.reason
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_artifact"]["emitted"] is True       # producer still emitted it
        assert rec["fab_qc"]["ran"] is True and rec["fab_qc"]["passed"] is False

    def test_real_funnel_matcher_receipt_then_producer_fires(self, tmp_path):
        """End-to-end with the REAL funnel_matcher against the REAL catalog: the matcher writes
        routing/match-decision.json, the builder echoes copy, and the dispatcher's producer emits
        the artifact so the gate RUNS — proving the wiring on the genuine matcher path."""
        import funnel_matcher as fm
        catalog_root = os.path.normpath(os.path.join(
            os.path.dirname(__file__), "..", "funnel-templates"))
        if not os.path.isdir(catalog_root):
            import pytest
            pytest.skip("funnel-templates catalog not present")

        def _s0(task, evidence_root):
            return fm.step0_match(task, evidence_root, catalog_root=catalog_root)

        real_copy = {"hero": "Discover the proven framework that turns cold visitors into buyers",
                     "cta": "Claim your free copy now before this limited-time bonus disappears"}
        task = dict(FAKE_TASK, just_do_it=True,
                    brief="just build the full lead squeeze page opt-in funnel for my list")
        res = disp.dispatch_one(
            task, str(tmp_path),
            builder=self._builder_with_copy(real_copy),
            verifier=_fake_verifier(True, passed=2, total=2),
            step0_matcher=_s0)
        # the real matcher wrote the receipt; the dispatcher's producer wrote the artifact
        assert os.path.isfile(os.path.join(tmp_path, "routing", "match-decision.json"))
        assert os.path.isfile(os.path.join(tmp_path, "build", "fab-artifact.json"))
        rec = json.load(open(os.path.join(tmp_path, "routing", "task-record.json")))
        assert rec["fab_artifact"]["emitted"] is True
        assert rec["fab_qc"]["ran"] is True       # the >=8.5 gate genuinely fired on the real path


# ---------------------------------------------------------------------------
# P2-4: RateGovernor + SessionKeepalive (rate-limit governor + session warmth)
# ---------------------------------------------------------------------------
class _FakeClock:
    """Deterministic monotonic clock whose sleeper advances it (no real wait)."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


class TestRateGovernor:
    """The governor only ever DELAYS write actions; it never speeds a build up."""

    def test_save_spacing_min_6s(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.before("save") == 0.0                       # first save: no wait
        w2 = gov.before("save")                                # immediate 2nd save
        assert w2 >= disp.MIN_SAVE_INTERVAL_S == 6.0
        # the sleeper advanced the clock by the wait, so the 2nd save is now the
        # last allowed; a THIRD immediate save must again wait the full interval.
        w3 = gov.before("save")
        assert w3 >= disp.MIN_SAVE_INTERVAL_S
        # once enough wall-clock genuinely elapses, no wait is imposed.
        fc.advance(disp.MIN_SAVE_INTERVAL_S)
        assert gov.before("save") == 0.0

    def test_publish_spacing_min_15s(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.before("publish") == 0.0
        assert gov.before("publish") >= disp.MIN_PUBLISH_INTERVAL_S == 15.0

    def test_save_and_publish_intervals_are_independent(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        gov.before("save")
        # a publish right after a save is NOT throttled by the save interval
        assert gov.before("publish") == 0.0

    def test_429_default_cooldown_when_no_header(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.note_429(None) == disp.DEFAULT_429_COOLDOWN_S == 30.0

    def test_429_honors_retry_after_when_larger(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.note_429("45") == 45.0                      # header > floor honored

    def test_429_floors_small_retry_after(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.note_429("5") == disp.DEFAULT_429_COOLDOWN_S  # floored at 30s

    def test_429_malformed_header_falls_back_to_floor(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        assert gov.note_429("not-a-number") == disp.DEFAULT_429_COOLDOWN_S

    def test_429_cooldown_blocks_next_action(self):
        fc = _FakeClock()
        gov = disp.RateGovernor(clock=fc, sleeper=fc.advance)
        gov.note_429("30")                                     # cooldown until t=30
        w = gov.before("save")                                 # next action must wait the cooldown
        assert w >= disp.DEFAULT_429_COOLDOWN_S

    def test_defaults_mirror_gates_json(self):
        import json as _json
        gates = _json.load(open(os.path.join(_TOOLS_DIR, "gates.json")))
        rg = gates["rate_limit_governor"]
        assert rg["min_save_interval_s"] == disp.MIN_SAVE_INTERVAL_S
        assert rg["min_publish_interval_s"] == disp.MIN_PUBLISH_INTERVAL_S
        assert rg["default_429_cooldown_s"] == disp.DEFAULT_429_COOLDOWN_S
        assert (rg["session_keepalive"]["interval_minutes"] * 60
                == disp.SESSION_KEEPALIVE_INTERVAL_S)


class TestSessionKeepalive:
    """due() fires at most once per interval; never a navigate/reload (scheduler only)."""

    def test_not_due_before_interval(self):
        kc = _FakeClock()
        ka = disp.SessionKeepalive(clock=kc)
        assert ka.due() is False
        kc.advance(disp.SESSION_KEEPALIVE_INTERVAL_S - 1)
        assert ka.due() is False

    def test_due_exactly_at_interval(self):
        kc = _FakeClock()
        ka = disp.SessionKeepalive(clock=kc)
        kc.advance(disp.SESSION_KEEPALIVE_INTERVAL_S)
        assert ka.due() is True
        assert ka.due() is False          # resets — not due again immediately

    def test_interval_is_30_minutes(self):
        assert disp.SESSION_KEEPALIVE_INTERVAL_S == 30 * 60


# ── DoD4: intake think-for-me branch receives a non-None executor ─────────────
#
# v16.2.15 hardening: dispatch_one must supply a stub executor to _run_intake so
# the think-for-me branch inside intake_interview can call model_router.select().
# Without an executor the branch hits its early-return guard and UNSURE/HANDS_OFF
# users never get a proposed structure.

class TestIntakeExecutorWiring:
    """DoD4 (v16.2.15): _run_intake must receive a non-None executor from dispatch_one."""

    def test_intake_receives_non_none_executor(self, tmp_path, monkeypatch):
        """dispatch_one passes a stub executor (not None) to _run_intake."""
        captured: dict = {}

        orig = disp._run_intake

        def _spy(task, evidence_root, executor=None):
            captured["executor"] = executor
            return orig(task, evidence_root, executor=executor)

        monkeypatch.setattr(disp, "_run_intake", _spy)
        disp.dispatch_one(
            FAKE_TASK, str(tmp_path),
            builder=_builder_ok(), verifier=_fake_verifier(True),
        )
        assert "executor" in captured, "_run_intake was not called"
        assert captured["executor"] is not None, (
            "dispatch_one must pass a stub executor (not None) to _run_intake; "
            "without it the think-for-me branch is permanently dead (no_executor skip)"
        )

    def test_think_for_me_branch_no_executor_returns_skip_reason(self):
        """Baseline: executor=None → _skip_reason='no_executor' (the pre-fix broken path)."""
        import intake_interview as ii

        task = {"brief": "build a funnel", "id": "t1"}
        result = ii._run_think_for_me_branch(
            task=task,
            build_type=ii.BUILD_TYPE_FUNNEL,
            answers={},
            executor=None,
            env={},
            ask_fn=lambda q: "",
        )
        assert result.get("_skip_reason") == "no_executor", (
            "When executor is None the branch must return _skip_reason='no_executor'"
        )

    def test_think_for_me_branch_with_stub_executor_does_not_skip(self):
        """With a stub executor the branch runs and sets think_model_receipt (not None)."""
        import intake_interview as ii
        import model_router as mr

        task = {"brief": "build a funnel", "id": "t1"}
        stub = mr.make_stub_executor()
        result = ii._run_think_for_me_branch(
            task=task,
            build_type=ii.BUILD_TYPE_FUNNEL,
            answers={},
            executor=stub,
            # A configured client: under the client-choice doctrine an empty
            # env is the ask-the-client stop, not a runnable configuration.
            env={"MODEL_ROUTER_DEFAULT": "client-default:cloud"},
            ask_fn=lambda q: "",   # silent → proposed won't be confirmed, but branch runs
        )
        assert result.get("_skip_reason") != "no_executor", (
            "With a real executor the branch must NOT skip with no_executor"
        )
        # think_model_receipt is populated whenever model_router.select() succeeds.
        assert result.get("think_model_receipt") is not None, (
            "think_model_receipt must be set when the branch runs with a stub executor"
        )


# ── FIX-COPY-01: copy-dependency routing (write-it-for-me page/website) ───────

class TestCopyDependency:
    """A "write it for me" page/website with no APPROVED copy.md must be HELD on a
    P2-COPY dependency (never improvised inline by the build session model)."""

    def _tracking_builder(self, calls):
        def _b(task, evidence_root):
            calls.append("built")
            os.makedirs(os.path.join(evidence_root, "funnel"), exist_ok=True)
            return {"pages": [{"step": "optin", "preview_url": "u", "marker": "m"}],
                    "location_gate_ok": True, "duration_s": 5.0}
        return _b

    def test_write_it_for_me_page_is_held_waiting(self, tmp_path):
        calls = []
        task = {"id": "pageWRITE", "brand": "Fictional Soap Co",
                "location_id": "LOCATIONfake0000",
                "brief": "build me a landing page for a webinar",
                "has_copy": "write it for me"}
        res = disp.dispatch_one(
            task, str(tmp_path), builder=self._tracking_builder(calls),
            verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_WAITING, \
            "a write-it-for-me page with no APPROVED copy.md must be held waiting_on_dependency"
        assert not bool(res), "a held task is not a shippable (truthy) result"
        assert calls == [], "the builder must NOT run while copy.md is unapproved"
        # The dependency receipt + task flag are written.
        dep_path = os.path.join(str(tmp_path), "routing", "copy-dependency.json")
        assert os.path.isfile(dep_path), "routing/copy-dependency.json must be written"
        with open(dep_path) as f:
            dep = json.load(f)
        assert dep["owning_department"] == "marketing"
        assert dep["mini_epic"] == ["p1-spec", "p2-copy", "p4-build"]

    WORDS = "# Copy\nstatus: APPROVED\n\nHero headline — “today”...\n"
    ACCOUNT = "LOCATIONfake0000"

    @pytest.fixture
    def command_center(self, tmp_path, monkeypatch):
        """A loopback Command Center holding one record in the shape the real one answers
        (GET /api/launch-approvals/<id>). Nothing of the check itself is replaced."""
        import hashlib
        import threading
        from datetime import datetime, timedelta, timezone
        from http.server import BaseHTTPRequestHandler, HTTPServer
        sha = hashlib.sha256(self.WORDS.encode()).hexdigest()
        expires = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        record = {
            "approval_id": "apr-copy-0001", "tenant_id": "tenant-made-up", "client_identity_ref": "owner@example.test",
            "kind": "copy", "plan_hash": "sha256:" + sha,
            "scope": '{"location_id":"%s","action":"page.copy","object_key":"pageAPPROVED"}' % self.ACCOUNT,
            "cap_minor": None, "currency": None, "expires_at": expires, "revoked": False,
            "source_message_ref": "approval-request:made-up", "created_at": "2026-12-25T00:00:00.000Z",
            "location_id": self.ACCOUNT, "action": "page.copy", "object_key": "pageAPPROVED", "plan_sha256": sha,
            "approver": "owner@example.test", "verification_class": "authenticated_platform_record",
            "request_id": "made-up", "active": True,
        }

        class CC(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hit = self.path == "/api/launch-approvals/apr-copy-0001"
                body = json.dumps(record if hit else {"error": "not_found"}).encode()
                self.send_response(200 if hit else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), CC)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        home = tmp_path / "home"
        env = home / "projects" / "command-center" / ".env.local"
        env.parent.mkdir(parents=True)
        env.write_text('MC_TENANT_REGISTRY_JSON={"cc.example.test":{"tenantId":"tenant-made-up","kind":"self"}}\n')
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("MISSION_CONTROL_URL", f"http://127.0.0.1:{srv.server_port}")
        monkeypatch.setenv("MC_API_TOKEN", "made-up")
        monkeypatch.setattr(disp, "_cc_board", None)
        monkeypatch.setattr(disp, "_board_push", lambda task, state: None)
        yield record
        srv.shutdown()

    def _dispatch_copy_page(self, tmp_path, words=None, **task):
        root = tmp_path / "run"
        (root / "working" / "copy").mkdir(parents=True)
        (root / "working" / "copy" / "copy.md").write_bytes((words or self.WORDS).encode())
        calls = []
        res = disp.dispatch_one(
            {"id": "pageAPPROVED", "brand": "Fictional Soap Co", "location_id": self.ACCOUNT,
             "brief": "build me a landing page for a webinar", "has_copy": "write it for me",
             "copy_approval_id": "apr-copy-0001", **task},
            str(root), builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False)
        return res, calls, root

    def test_write_it_for_me_page_proceeds_when_copy_approved(self, tmp_path, command_center):
        res, calls, _ = self._dispatch_copy_page(tmp_path)
        assert res.state == disp.STATE_VERIFIED, res.reason
        assert calls == ["built"], "the builder must run once the owner said yes to copy.md"

    @pytest.mark.parametrize("task,record,why", [
        ({"words": WORDS + "One more line.\n"}, {}, "changed after the owner's yes"),
        ({"location_id": "LOCATIONfake0001"}, {}, "another account"),
        # the other account's id only stands in the owner's own chat words
        ({"location_id": "LOC2"}, {"scope": '{"location_id":"LOCATIONfake0000","verbatim_text":"yes, LOC2, ok"}'},
         "another account"),
        ({"copy_approval_id": ""}, {}, "the owner has not said yes"),
        ({"copy_approval_id": "apr-self-made"}, {}, "no such approval record"),
        ({}, {"kind": "publish"}, "for something else"),
        ({}, {"revoked": True}, "took that yes back"),
        ({}, {"expires_at": "2026-01-01T00:00:00.000Z"}, "run out"),
        ({}, {"tenant_id": "tenant-other"}, "another client"),
    ])
    def test_a_yes_that_does_not_fit_holds_the_page_and_says_why(self, tmp_path, command_center, task, record, why):
        command_center.update(record)
        res, calls, root = self._dispatch_copy_page(tmp_path, **task)
        assert res.state == disp.STATE_WAITING and calls == []
        assert why in res.reason
        steps = json.loads((root / "routing" / "copy-dependency.json").read_text())["next_steps"]
        assert "--kind copy" in steps and "`copy_approval_id`" in steps

    @pytest.mark.parametrize("env,tenant", [
        ('MC_TENANT_REGISTRY_JSON={"a":{"tenantId":"t-1"},"b":{"tenantId":"t-1"}}', "t-1"),
        ("MC_TENANT_REGISTRY_JSON=", "self"),  # a Command Center without a registry records "self"
        ('MC_TENANT_REGISTRY_JSON={"a":{"tenantId":"t-1"},"b":{"tenantId":"t-2"}}', None),
        ('MC_TENANT_REGISTRY_JSON={"a":{"kind":"self"}}', None),
        ("MC_TENANT_REGISTRY_JSON=not json", None),
        (None, None),
    ])
    def test_box_tenant_is_never_guessed(self, tmp_path, monkeypatch, env, tenant):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("MC_TENANT_REGISTRY_JSON", raising=False)
        if env is not None:
            f = tmp_path / "projects" / "command-center" / ".env.local"
            f.parent.mkdir(parents=True)
            f.write_text(env + "\n")
        assert disp._box_tenant() == tenant

    def test_have_copy_page_proceeds(self, tmp_path):
        calls = []
        task = {"id": "pageHAVE", "brand": "Fictional Soap Co",
                "location_id": "LOCATIONfake0000",
                "brief": "build me a landing page",
                "has_copy": "I have copy"}
        res = disp.dispatch_one(
            task, str(tmp_path), builder=self._tracking_builder(calls),
            verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED, \
            "'I have copy' has no copywriter dependency — the build proceeds"
        assert calls == ["built"]

    def test_funnel_never_triggers_copy_dependency(self, tmp_path):
        # Funnels carry copy through the P0–P2 pipeline; the has_copy question is
        # page-only, so a funnel build is never held by this gate.
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="funnelNODEP"), str(tmp_path),
            builder=self._tracking_builder(calls),
            verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED
        assert calls == ["built"]


# ── B-U1 / U15: persona-bundle acquisition ladder (converges Skill 6 onto the
# ONE unified persona-blend system) ────────────────────────────────────────

class TestPersonaBundleAcquisition:
    """threaded -> CC fetch -> local --blend -> absent; receipt always written;
    a pending audience confirm HOLDS on a Command-Center-connected run (same
    class of gate as FIX-COPY-01) and never blocks otherwise."""

    def _tracking_builder(self, calls):
        def _b(task, evidence_root):
            calls.append("built")
            os.makedirs(os.path.join(evidence_root, "funnel"), exist_ok=True)
            return {"pages": [{"step": "optin", "preview_url": "u", "marker": "m"}],
                    "location_gate_ok": True, "duration_s": 5.0}
        return _b

    def test_no_bundle_default_posture_never_blocks(self, tmp_path):
        # Default env: no threaded bundle, no CC configured, rung 3 opt-in unset
        # -> source=absent, exact legacy behavior, build proceeds normally.
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="noBundle"), str(tmp_path),
            builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED
        assert calls == ["built"]
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        assert os.path.isfile(receipt_path), "the receipt must ALWAYS be written"
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["source"] == "absent"
        assert receipt["confirm_state"] == "n/a"
        assert receipt["hold"] is False

    def test_threaded_bundle_confirmed_flows_through_and_normalizes(self, tmp_path):
        calls = []
        task = dict(FAKE_TASK, id="threadedConfirmed", persona_bundle={
            "voice_persona_id": "hormozi-100m-offers",
            "topic_persona_id": "miller-storybrand",
            "confirm_required": False,
            "blend_directive": "Write in Hormozi's voice. GUARDRAIL",
            "task_personas": [{"seq": 1, "persona_id": "hormozi-100m-offers"}],
        })
        res = disp.dispatch_one(
            task, str(tmp_path), builder=self._tracking_builder(calls),
            verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED
        assert calls == ["built"]
        assert task["persona_bundle"]["voice_persona_id"] == "hormozi-100m-offers"
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["source"] == "threaded"
        assert receipt["voice_persona_id"] == "hormozi-100m-offers"
        assert receipt["confirm_state"] == "confirmed"

    def test_threaded_bundle_pending_confirm_holds_never_builds(self, tmp_path):
        calls = []
        task = dict(FAKE_TASK, id="threadedPending", persona_bundle={
            "voice_persona_id": "hormozi-100m-offers", "confirm_required": True,
        })
        res = disp.dispatch_one(
            task, str(tmp_path), builder=self._tracking_builder(calls),
            verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_WAITING, (
            "a bundle with confirm_state=pending on a CC-connected (threaded) run "
            "must HOLD — never build under an unconfirmed blend voice"
        )
        assert not bool(res)
        assert calls == [], "the builder must NOT run while the blend voice is unconfirmed"
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["confirm_state"] == "pending"
        assert receipt["hold"] is True

    def test_ladder_never_raises_into_dispatch_on_module_failure(self, tmp_path, monkeypatch):
        # A broken persona-bundle ladder must degrade to the legacy no-op, never
        # crash or block the build (fail-soft on availability).
        def _raise(*_a, **_k):
            raise RuntimeError("boom")
        monkeypatch.setattr(disp, "_PERSONA_BUNDLE_AVAILABLE", True)
        monkeypatch.setattr(disp, "_persona_bundle",
                            type("X", (), {"resolve_persona_bundle": staticmethod(_raise)}))
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="ladderRaises"), str(tmp_path),
            builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED, "a raising ladder must never block the build"
        assert calls == ["built"]

    # ── U22/B-U8 — closes the dispatcher-INTEGRATION-level matrix gap: the
    # 4 tests above cover threaded (confirmed/pending) + absent + a raising
    # ladder, but never exercise the CC-fetch or local --blend rungs THROUGH
    # dispatch_one itself (persona_bundle_ladder.py's own __main__ self-test
    # covers them at the unit level; these prove the SAME rungs fire when
    # driven end-to-end through the real dispatcher, not just the module).

    def test_cc_rung_fires_through_dispatcher_when_no_threaded_bundle(self, tmp_path, monkeypatch):
        # Rung 2 (CC fetch) must win over rung 3 (local) when reachable, and
        # must flow through dispatch_one exactly like the threaded rung does.
        def _fake_cc_fetch(board_id, *, env=None):
            assert board_id  # the ladder must have derived a board id from the task
            return {"voice_persona_id": "wiebe-copy-hackers", "confirm_required": False}
        def _must_not_run_local(*_a, **_k):
            raise AssertionError("local rung must not run when the cc rung hits")
        monkeypatch.setattr(persona_bundle_ladder, "_default_cc_fetch", _fake_cc_fetch)
        monkeypatch.setattr(persona_bundle_ladder, "_default_selector_runner", _must_not_run_local)
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="ccRungTask", board_task_id="cc-board-task-1"), str(tmp_path),
            builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED
        assert calls == ["built"]
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["source"] == "cc"
        assert receipt["voice_persona_id"] == "wiebe-copy-hackers"
        assert receipt["confirm_state"] == "confirmed"
        assert receipt["hold"] is False

    def test_local_rung_fires_through_dispatcher_when_cc_unreachable(self, tmp_path, monkeypatch):
        # Rung 3 (local --blend engine) must win when threaded is absent and
        # the CC fetch rung is unreachable — a standalone/offline box still
        # unifies onto the ONE persona system, driven end-to-end.
        def _cc_unreachable(*_a, **_k):
            return None
        def _fake_local(task, *, env=None):
            return {"persona_id": "miller-storybrand", "confirm_required": False,
                    "voice": {"topic_persona": {"id": "miller-storybrand"}}}
        monkeypatch.setattr(persona_bundle_ladder, "_default_cc_fetch", _cc_unreachable)
        monkeypatch.setattr(persona_bundle_ladder, "_default_selector_runner", _fake_local)
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="localRungTask"), str(tmp_path),
            builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED
        assert calls == ["built"]
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["source"] == "local"
        assert receipt["voice_persona_id"] == "miller-storybrand"

    def test_local_rung_standalone_pending_confirm_degrades_never_holds_through_dispatcher(
        self, tmp_path, monkeypatch,
    ):
        # A standalone run (no CC connection to HOLD against) with a pending
        # audience confirmation must DEGRADE to the neutral house voice and
        # keep building — never silently, never a HOLD (HOLD is reserved for
        # a Command-Center-CONNECTED run, proven by
        # test_threaded_bundle_pending_confirm_holds_never_builds above).
        def _cc_unreachable(*_a, **_k):
            return None
        def _fake_local_pending(task, *, env=None):
            return {"persona_id": "miller-storybrand", "confirm_required": True,
                    "voice": {"topic_persona": {"id": "miller-storybrand"}}}
        monkeypatch.setattr(persona_bundle_ladder, "_default_cc_fetch", _cc_unreachable)
        monkeypatch.setattr(persona_bundle_ladder, "_default_selector_runner", _fake_local_pending)
        calls = []
        res = disp.dispatch_one(
            dict(FAKE_TASK, id="localRungPendingTask"), str(tmp_path),
            builder=self._tracking_builder(calls), verifier=_fake_verifier(True), live=False,
        )
        assert res.state == disp.STATE_VERIFIED, (
            "a standalone run with no CC connection must degrade and keep building, never HOLD"
        )
        assert calls == ["built"]
        receipt_path = os.path.join(str(tmp_path), "routing", "persona-bundle-receipt.json")
        with open(receipt_path) as f:
            receipt = json.load(f)
        assert receipt["source"] == "local"
        assert receipt["confirm_state"] == "pending"
        assert receipt["hold"] is False
        assert receipt["degradation"], "the degradation must be NAMED in the receipt, never silent"


