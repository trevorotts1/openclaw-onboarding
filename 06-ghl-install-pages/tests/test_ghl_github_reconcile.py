"""MOCK-only unit tests — ghl_github_reconcile (reconciliation sweep proving a
VERCEL_EMBED page's code actually landed in GitHub, per SKILL.md's
Reconciliation section).

These tests are MOCK-ONLY. No live GitHub call, no real subprocess. Every
receipt is a real ``ghl_receipts`` file written to a tmp evidence root
(read/write flows are exercised for real); GitHub network calls, when a retry
needs one, go through an injected ``requester``.

Coverage:
  * No ``vercel_deploy`` receipts at all -> report is clean (nothing to check).
  * A deploy with a verified archive receipt -> counted archived_ok.
  * A deploy with NO archive receipt, retry=False -> counted missing_or_failed,
    NOT retried (retry is opt-in).
  * A deploy with NO archive receipt, retry=True, staged source present ->
    retried_ok (archive actually performed via the injected requester).
  * A deploy with NO archive receipt, retry=True, NO staged source -> flagged
    (reconciliation must never fabricate source code).
  * A deploy with a FAILED archive receipt -> treated as missing, retried the
    same as a fully-absent one.
  * CLI exit code: 0 when the report is all_clean, 1 otherwise.
  * Spec item 4: sweep base with no evidence runs at all (no v2-* dirs, no
    intake receipts — incl. only v1-*/acceptance-* leftovers) -> exit 0 with
    NOTHING TO RECONCILE; v2-* candidates all rejected -> exit 2 (kept).
  * QC11 regression: a nested ``intake-receipt.json`` anywhere under the base
    (not only at ``<candidate>/routing/``) counts as an evidence candidate ->
    exit 2 EMPTY SWEEP, never exit 0 NOTHING TO RECONCILE.

No real client/operator names, ids, emails, or location-ids appear.

Run:
    python3 -m pytest tests/test_ghl_github_reconcile.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

_TOOLS_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "tools"))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import pytest
import ghl_receipts
import ghl_github_archive as gha
import ghl_github_reconcile as rec


def _write_deploy(evidence_root, marker, *, ok=True):
    ghl_receipts.write_receipt(evidence_root, ghl_receipts.make_receipt(
        gha.DEPLOY_RECEIPT_TYPE, marker, "created", response_id=f"dpl_{marker}",
        verify={"ok": ok}))


def _write_archive_ok(evidence_root, marker):
    ghl_receipts.write_receipt(evidence_root, ghl_receipts.make_receipt(
        gha.ARCHIVE_RECEIPT_TYPE, marker, "created", response_id=f"owner/repo-{marker}",
        verify={"ok": True, "repo_url": f"https://github.com/owner/repo-{marker}"}))


def _write_archive_failed(evidence_root, marker):
    ghl_receipts.write_receipt(evidence_root, ghl_receipts.make_receipt(
        gha.ARCHIVE_RECEIPT_TYPE, marker, "failed", error="simulated prior failure"))


def _good_requester():
    def fake_req(method, url, body, token):
        if method == "GET" and url.endswith("/user"):
            return 200, {"login": "fake-owner"}
        if method == "GET" and "/repos/" in url and "/contents/" not in url:
            return 404, {}
        if method == "POST" and url.endswith("/user/repos"):
            return 201, {"full_name": "fake-owner/repo", "html_url": "https://github.com/fake-owner/repo"}
        if method == "GET" and "/contents/" in url:
            return 404, {}
        if method == "PUT" and "/contents/" in url:
            return 201, {}
        raise AssertionError((method, url))
    return fake_req


def _stage(evidence_root, marker, tmp_path):
    src = tmp_path / f"src-{marker}"
    src.mkdir()
    (src / "index.html").write_text(f"<html>{marker}</html>")
    staged = gha.stage_source(str(src), evidence_root, marker)
    gha.write_task_file(evidence_root, marker, {
        "marker": marker, "src_dir": staged, "evidence_root": evidence_root,
        "deployment_url": "https://x.vercel.app", "project_name": "zhc-x",
    })


class TestReconcile:
    def test_empty_evidence_root_is_clean(self, tmp_path):
        report = rec.reconcile(str(tmp_path))
        assert report.total_deploys == 0
        assert report.all_clean() is True

    def test_fully_archived_page_counted_ok(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-A")
        _write_archive_ok(er, "PAGE-A")
        report = rec.reconcile(er)
        assert report.archived_ok == ["PAGE-A"]
        assert report.all_clean() is True

    def test_missing_archive_without_retry_is_flagged_missing(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-B")
        report = rec.reconcile(er, retry=False)
        assert report.missing_or_failed == ["PAGE-B"]
        assert report.retried_ok == []
        assert report.all_clean() is False

    def test_missing_archive_with_retry_and_staged_source_recovers(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-C")
        _stage(er, "PAGE-C", tmp_path)
        report = rec.reconcile(er, retry=True, requester=_good_requester(), env={"GH_TOKEN": "x"})
        assert report.retried_ok == ["PAGE-C"]
        assert report.missing_or_failed == []
        assert report.all_clean() is True

    def test_missing_archive_with_retry_but_no_staged_source_is_flagged(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-D")
        report = rec.reconcile(er, retry=True, requester=_good_requester(), env={"GH_TOKEN": "x"})
        assert report.retried_ok == []
        assert len(report.flagged) == 1
        assert report.flagged[0]["marker"] == "PAGE-D"
        assert "task.json" in report.flagged[0]["reason"] or "staged" in report.flagged[0]["reason"]
        assert report.all_clean() is False

    def test_malformed_task_json_is_flagged_not_a_crash(self, tmp_path, monkeypatch):
        """A corrupt/incomplete task.json (e.g. hand-edited, or written by a
        future bug) must never abort the whole sweep — it's flagged for that
        one page and reconciliation continues."""
        er = str(tmp_path)
        _write_deploy(er, "PAGE-BADTASK")
        # Stage a task.json missing a required key ('src_dir').
        task_dir = os.path.join(er, gha.ARCHIVE_SUBDIR, "PAGE-BADTASK")
        os.makedirs(task_dir, exist_ok=True)
        import json
        with open(os.path.join(task_dir, "task.json"), "w") as fh:
            json.dump({"marker": "PAGE-BADTASK", "evidence_root": er}, fh)  # no src_dir

        report = rec.reconcile(er, retry=True, requester=_good_requester(), env={"GH_TOKEN": "x"})
        assert report.retried_ok == []
        assert any(f["marker"] == "PAGE-BADTASK" for f in report.flagged)

    def test_failed_archive_receipt_treated_as_missing_and_can_be_retried(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-E")
        _write_archive_failed(er, "PAGE-E")
        _stage(er, "PAGE-E", tmp_path)
        report = rec.reconcile(er, retry=True, requester=_good_requester(), env={"GH_TOKEN": "x"})
        assert report.retried_ok == ["PAGE-E"]

    def test_retry_that_still_fails_stays_missing_or_failed(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-F")
        _stage(er, "PAGE-F", tmp_path)

        def boom(method, url, body, token):
            raise RuntimeError("still broken")

        report = rec.reconcile(er, retry=True, requester=boom, env={"GH_TOKEN": "x"})
        assert "PAGE-F" in report.missing_or_failed
        assert report.retried_ok == []

    def test_mixed_report_is_not_all_clean(self, tmp_path):
        er = str(tmp_path)
        _write_deploy(er, "OK-1")
        _write_archive_ok(er, "OK-1")
        _write_deploy(er, "MISSING-1")
        report = rec.reconcile(er)
        assert report.total_deploys == 2
        assert report.archived_ok == ["OK-1"]
        assert report.missing_or_failed == ["MISSING-1"]
        assert report.all_clean() is False


class TestCLI:
    def test_cli_exits_zero_when_clean(self, tmp_path, capsys):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-OK")
        _write_archive_ok(er, "PAGE-OK")
        rc = rec.main(["--evidence-root", er, "--json"])
        assert rc == 0
        out = capsys.readouterr().out
        assert '"all_clean": true' in out

    def test_cli_exits_nonzero_when_dirty(self, tmp_path, capsys):
        er = str(tmp_path)
        _write_deploy(er, "PAGE-MISSING")
        rc = rec.main(["--evidence-root", er, "--json"])
        assert rc == 1
        out = capsys.readouterr().out
        assert '"all_clean": false' in out

    def test_cli_requires_one_of_evidence_root_or_sweep_base(self):
        with pytest.raises(SystemExit):
            rec.main([])

    def test_cli_rejects_both_evidence_root_and_sweep_base(self, tmp_path):
        with pytest.raises(SystemExit):
            rec.main(["--evidence-root", str(tmp_path), "--sweep-base", str(tmp_path)])


# ── U24/B-U10 item 2 — the daily maintenance-window multi-root sweep ─────────

class TestSweepBase:
    def _seed_run(self, base_dir, run_id, tmp_path):
        """Build one v2-<RUN_ID> evidence run with an intake receipt (the
        cc_board.list_evidence_runs discovery signal) under base_dir."""
        run_dir = os.path.join(base_dir, run_id)
        os.makedirs(os.path.join(run_dir, "routing"), exist_ok=True)
        with open(os.path.join(run_dir, "routing", "intake-receipt.json"), "w") as fh:
            fh.write("{}")
        return run_dir

    def test_missing_base_dir_is_not_an_alarm(self, tmp_path):
        """U24 rebuild (2026-07-18) — false-alarm fix. A box that has never
        run a Skill-6 build (no evidence base dir yet) is `applicable=False`,
        but that must NOT read as "attention needed": there is nothing to
        sweep, which is a clean result, not a dirty one. Before this fix,
        `all_clean()` ANDed `applicable` straight into the result, so every
        never-built fleet box alarmed on its first scheduled sweep. This test
        is mutation-proof against that regression: reverting the fix (i.e.
        restoring `return self.applicable and all(...)`) makes
        `all_clean()` return False here and fails this assertion."""
        report = rec.sweep_base(str(tmp_path / "does-not-exist"))
        assert report.applicable is False
        assert report.total_runs == 0
        assert report.all_clean() is True

    def test_cli_sweep_base_missing_dir_exits_zero_not_attention(self, tmp_path, capsys):
        """Same false-alarm fix, exercised through the CLI entrypoint a
        scheduled cron actually invokes: a missing/unresolvable base dir must
        exit 0 (clean), never 1 (attention needed)."""
        rc = rec.main(["--sweep-base", str(tmp_path / "does-not-exist"), "--json", "--no-log"])
        assert rc == 0
        out = capsys.readouterr().out
        data = json.loads(out)
        # SK6002: the CLI creates a missing base (a recreated Docker box can
        # lose it), so the sweep is applicable-and-empty, still clean.
        assert data["all_clean"] is True
        assert data["total_runs"] == 0

    def test_cli_sweep_base_creates_missing_folder_and_writes_log(self, tmp_path, capsys):
        """SK6002 -- the nightly job must not fail or skip because the folder
        vanished: the CLI recreates it (nested) and still writes its dated log."""
        base = tmp_path / "gone" / "clawd" / "skill6-fix"
        rc = rec.main(["--sweep-base", str(base), "--json"])
        assert rc == 0
        assert base.is_dir()
        logs = list((base / "github-archive-reconcile-logs").glob("*.json"))
        assert len(logs) == 1
        assert json.loads(capsys.readouterr().out)["all_clean"] is True

    def test_cli_sweep_base_uncreatable_folder_is_not_clean(self, tmp_path, capsys):
        """A base that cannot be created cannot be swept, so a green exit is a
        false success: name the failure and exit 2. (Pre-fix this returned 0
        with applicable=False — a green log for a job that never ran.)"""
        blocker = tmp_path / "file"
        blocker.write_text("x")
        rc = rec.main(["--sweep-base", str(blocker / "sub"), "--json", "--no-log"])
        assert rc == 2
        captured = capsys.readouterr()
        assert "SWEEP UNAVAILABLE" in captured.err
        assert str(blocker / "sub") in captured.err

    def test_unlistable_base_is_not_clean(self, tmp_path, monkeypatch, capsys):
        """An unreadable base yields the same empty discovery list as an empty
        one — the finding-50 lie. It must be reported, never greened."""
        def _boom(_base):
            raise PermissionError(13, "Permission denied")
        monkeypatch.setattr(rec, "_candidate_run_dirs", _boom)
        report = rec.sweep_base(str(tmp_path), write_log=False)
        assert report.discovery_error
        assert report.applicable is False
        assert report.empty_sweep() is False
        assert report.all_clean() is False
        rc = rec.main(["--sweep-base", str(tmp_path), "--json", "--no-log"])
        assert rc == 2
        assert "SWEEP UNAVAILABLE" in capsys.readouterr().err

    def test_bare_empty_existing_base_is_nothing_to_sweep(self, tmp_path):
        """2026-07-18 non-alarm, restated for an existing-but-bare base — the
        state the cron installer creates on EVERY box before any build. No
        run-like directories means nothing to sweep, not an empty sweep."""
        report = rec.sweep_base(str(tmp_path), write_log=False)
        assert report.candidate_dirs == []
        assert report.applicable is False
        assert report.empty_sweep() is False
        assert report.all_clean() is True

    def test_cli_sweep_base_installer_created_dir_stays_clean(self, tmp_path, capsys):
        """The real deployment shape: install-github-archive-reconcile-cron.sh
        creates the base during install, then the nightly cron runs. A
        never-built box must NOT alarm (exit 0), on the first run or any
        later one."""
        base = tmp_path / "clawd" / "skill6-fix"
        base.mkdir(parents=True)
        for _ in range(2):
            rc = rec.main(["--sweep-base", str(base), "--json", "--no-log"])
            assert rc == 0
            data = json.loads(capsys.readouterr().out)
            assert data["applicable"] is False
            assert data["empty_sweep"] is False
            assert data["all_clean"] is True

    def test_cli_sweep_base_second_run_on_fresh_base_stays_clean(self, tmp_path, capsys):
        """Regression: the CLI itself creates the base (SK6002) and writes its
        log inside it, so judging "did the dir exist before?" made the SECOND
        nightly run flip to exit 2 on a box that never built anything."""
        base = str(tmp_path / "never-built")
        assert rec.main(["--sweep-base", base, "--json"]) == 0
        capsys.readouterr()
        assert rec.main(["--sweep-base", base, "--json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["applicable"] is False
        assert data["empty_sweep"] is False
        assert data["all_clean"] is True

    def test_empty_existing_base_is_not_clean(self, tmp_path):
        """Finding 50 — the base is NOT empty, but discovery yields zero runs.

        Live operator evidence (SKILL.md): the base held ``v1-*``, ``v3-*``,
        ``acceptance-*`` and three ``v2-*`` dirs, yet ``total_runs`` was 0
        because none carried ``routing/intake-receipt.json``. The candidates
        the predicate rejected are what make this not-clean; before the fix
        ``all([])`` returned True and the log said CLEAN."""
        base = str(tmp_path)
        for run_id in ("v2-run1", "v2-run2", "v2-run3"):
            os.makedirs(os.path.join(base, run_id))
        report = rec.sweep_base(base, write_log=False)
        assert sorted(report.candidate_dirs) == ["v2-run1", "v2-run2", "v2-run3"]
        assert report.total_runs == 0
        assert report.empty_sweep() is True
        assert report.all_clean() is False

    def test_empty_existing_base_log_records_the_empty_sweep(self, tmp_path):
        """The dated log is the on-disk proof a sweep ran — it must carry the
        candidate count and the empty-set verdict, not a false CLEAN."""
        base = str(tmp_path)
        os.makedirs(os.path.join(base, "v2-run1"))
        report = rec.sweep_base(base, clock=lambda: "20261025T090000Z")
        assert report.log_path
        with open(report.log_path) as fh:
            logged = json.load(fh)
        assert logged["applicable"] is True
        assert logged["candidate_dirs"] == ["v2-run1"]
        assert logged["total_runs"] == 0
        assert logged["empty_sweep"] is True
        assert logged["all_clean"] is False

    def test_populated_base_is_not_an_empty_sweep(self, tmp_path):
        """Negative control: a base whose run IS discovered must not carry the
        empty-sweep verdict — otherwise the new signal is always-on noise."""
        base = str(tmp_path)
        r1 = self._seed_run(base, "v2-RUN1", tmp_path)
        _write_deploy(r1, "PAGE-A")
        _write_archive_ok(r1, "PAGE-A")
        report = rec.sweep_base(base, retry=False, write_log=False)
        assert report.candidate_dirs == ["v2-RUN1"]
        assert report.total_runs == 1
        assert report.empty_sweep() is False
        assert report.all_clean() is True

    def test_cli_sweep_base_empty_existing_base_exits_two_and_names_base(self, tmp_path, capsys):
        """Loud, distinct, non-zero: exit 2 (not 0 'clean', not 1 'attention
        needed'), naming the base, the rejected candidates, and the predicate
        that rejected them — 'the base is empty' and 'the predicate is wrong'
        are different operators' problems."""
        base = str(tmp_path)
        for run_id in ("v2-run1", "v2-run2", "v2-run3"):
            os.makedirs(os.path.join(base, run_id))
        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 2
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["empty_sweep"] is True
        assert data["all_clean"] is False
        assert data["total_runs"] == 0
        assert len(data["candidate_dirs"]) == 3
        assert base in captured.err
        assert "3 run-like dir(s)" in captured.err
        assert "DISCOVERY PREDICATE" in captured.err

    def test_cli_sweep_base_fresh_missing_base_still_exits_zero(self, tmp_path, capsys):
        """The 2026-07-18 false-alarm fix stands: a base the CLI had to create
        for a box that never built here is 'nothing to sweep', not an empty
        sweep."""
        base = str(tmp_path / "never-built")
        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["applicable"] is False
        assert data["empty_sweep"] is False
        assert data["all_clean"] is True

    def test_no_evidence_dirs_at_all_is_nothing_to_reconcile(self, tmp_path, capsys):
        """Spec item 4: base holds only unrelated run-like dirs (v1-*/
        v3-*/acceptance-*), no v2-* dirs, no intake receipts anywhere ->
        nothing to reconcile, exit 0, NOTHING TO RECONCILE printed. Before
        the fix this exited 2 (EMPTY SWEEP) every day forever."""
        base = str(tmp_path)
        for run_id in ("v1-operator", "v3-createfix", "acceptance-73-20261022"):
            os.makedirs(os.path.join(base, run_id))
        report = rec.sweep_base(base, write_log=False)
        assert report.total_runs == 0
        assert report.evidence_candidates == []
        assert report.nothing_to_reconcile() is True
        assert report.empty_sweep() is False
        assert report.all_clean() is True
        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 0
        captured = capsys.readouterr()
        assert "NOTHING TO RECONCILE" in captured.err
        data = json.loads(captured.out)
        assert data["nothing_to_reconcile"] is True
        assert data["empty_sweep"] is False
        assert data["all_clean"] is True

    def test_bare_empty_base_cli_prints_nothing_to_reconcile(self, tmp_path, capsys):
        """Spec item 4, bare case: no run-like dirs at all -> exit 0 with
        NOTHING TO RECONCILE (stderr), JSON reports nothing_to_reconcile."""
        rc = rec.main(["--sweep-base", str(tmp_path), "--json", "--no-log"])
        assert rc == 0
        captured = capsys.readouterr()
        assert "NOTHING TO RECONCILE" in captured.err
        data = json.loads(captured.out)
        assert data["nothing_to_reconcile"] is True
        assert data["empty_sweep"] is False
        assert data["all_clean"] is True

    def test_v2_candidates_all_rejected_still_exits_two(self, tmp_path, capsys):
        """Spec item 4 kept case: v2-* dirs exist (evidence candidates) but
        none carries routing/intake-receipt.json -> discovery rejected every
        candidate -> exit 2, EMPTY SWEEP, all_clean False. This is the real
        "candidates exist but were all rejected" alarm."""
        base = str(tmp_path)
        for run_id in ("v2-run1", "v2-run2"):
            os.makedirs(os.path.join(base, run_id))
        report = rec.sweep_base(base, write_log=False)
        assert sorted(report.evidence_candidates) == ["v2-run1", "v2-run2"]
        assert report.nothing_to_reconcile() is False
        assert report.empty_sweep() is True
        assert report.all_clean() is False
        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 2
        captured = capsys.readouterr()
        assert "EMPTY SWEEP" in captured.err
        data = json.loads(captured.out)
        assert data["nothing_to_reconcile"] is False
        assert data["empty_sweep"] is True
        assert data["all_clean"] is False

    def test_nested_receipt_anywhere_counts_as_evidence_candidate(self, tmp_path, capsys):
        """QC11 regression: ``legacy/nested/routing/intake-receipt.json``
        exists under the base, yet cc_board discovery (immediate v2-* +
        routing/intake-receipt.json) finds zero runs. Receipt detection must
        search recursively (any depth) — before the fix this exited 0
        NOTHING TO RECONCILE; it must exit 2 EMPTY SWEEP."""
        base = str(tmp_path)
        nested = os.path.join(base, "legacy", "nested", "routing")
        os.makedirs(nested)
        with open(os.path.join(nested, "intake-receipt.json"), "w") as fh:
            fh.write("{}")
        report = rec.sweep_base(base, write_log=False)
        assert report.total_runs == 0
        assert report.evidence_candidates == ["legacy"]
        assert report.nothing_to_reconcile() is False
        assert report.empty_sweep() is True
        assert report.all_clean() is False
        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 2
        captured = capsys.readouterr()
        assert "EMPTY SWEEP" in captured.err
        assert "NOTHING TO RECONCILE" not in captured.err
        data = json.loads(captured.out)
        assert data["nothing_to_reconcile"] is False
        assert data["empty_sweep"] is True
        assert data["all_clean"] is False
        assert data["evidence_candidates"] == ["legacy"]

    def test_deep_receipt_in_v1_dir_counts_as_evidence_candidate(self, tmp_path):
        """Same recursive rule from the other side: a v1-* dir carrying a
        deeply nested receipt is evidence, not never-built."""
        base = str(tmp_path)
        deep = os.path.join(base, "v1-old", "a", "b", "c")
        os.makedirs(deep)
        with open(os.path.join(deep, "intake-receipt.json"), "w") as fh:
            fh.write("{}")
        report = rec.sweep_base(base, write_log=False)
        assert report.evidence_candidates == ["v1-old"]
        assert report.nothing_to_reconcile() is False
        assert report.empty_sweep() is True
        assert report.all_clean() is False

    def test_non_json_cli_prints_nothing_to_reconcile(self, tmp_path, capsys):
        """Human (non---json) sweep on a never-built box prints the
        NOTHING TO RECONCILE line on stdout and exits 0."""
        base = str(tmp_path)
        os.makedirs(os.path.join(base, "v1-old"))
        rc = rec.main(["--sweep-base", base, "--no-log"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "NOTHING TO RECONCILE" in out

    def test_sweeps_every_run_and_aggregates(self, tmp_path):
        base = str(tmp_path)
        r1 = self._seed_run(base, "v2-RUN1", tmp_path)
        r2 = self._seed_run(base, "v2-RUN2", tmp_path)
        _write_deploy(r1, "PAGE-A")
        _write_archive_ok(r1, "PAGE-A")
        _write_deploy(r2, "PAGE-B")   # no archive receipt at all -> dirty

        report = rec.sweep_base(base, retry=False, write_log=False)
        assert report.total_runs == 2
        by_run = {r["run"]: r["report"] for r in report.runs}
        assert by_run["v2-RUN1"]["all_clean"] is True
        assert by_run["v2-RUN2"]["all_clean"] is False
        assert report.all_clean() is False

    def test_sweep_with_retry_recovers_a_run_from_staged_source(self, tmp_path):
        base = str(tmp_path)
        r1 = self._seed_run(base, "v2-RUN1", tmp_path)
        _write_deploy(r1, "PAGE-C")
        _stage(r1, "PAGE-C", tmp_path)

        report = rec.sweep_base(base, retry=True, requester=_good_requester(),
                                 env={"GH_TOKEN": "x"}, write_log=False)
        assert report.all_clean() is True
        assert report.runs[0]["report"]["retried_ok"] == ["PAGE-C"]

    def test_writes_a_dated_log_by_default(self, tmp_path):
        """Mechanism-level proof for DEFERRED-TO-U22 live-proof item (iii)
        ('the schedule's first live dated log'): sweep_base's own default
        behavior writes one timestamped JSON log file under
        <base>/github-archive-reconcile-logs/ whose content matches the
        returned report. The genuine live proof (an actual cron firing on an
        operator box) is deferred to U22; the schedule ENTRY itself (this
        unit's own offline acceptance (c)) is proven separately in
        test_github_archive_maintenance_schedule.py."""
        base = str(tmp_path)
        self._seed_run(base, "v2-RUN1", tmp_path)

        report = rec.sweep_base(base, clock=lambda: "20260714T040000Z")
        expected = os.path.join(base, "github-archive-reconcile-logs", "20260714T040000Z.json")
        assert report.log_path == expected
        assert os.path.isfile(expected)

        with open(expected) as fh:
            logged = json.load(fh)
        assert logged["base_dir"] == base
        assert logged["total_runs"] == 1
        assert logged["log_path"] == expected

    def test_no_log_flag_suppresses_the_log_file(self, tmp_path):
        base = str(tmp_path)
        report = rec.sweep_base(base, write_log=False)
        assert report.log_path == ""
        assert not os.path.isdir(os.path.join(base, "github-archive-reconcile-logs"))

    def test_two_sweeps_never_overwrite_each_others_log(self, tmp_path):
        base = str(tmp_path)
        self._seed_run(base, "v2-RUN1", tmp_path)
        r1 = rec.sweep_base(base, clock=lambda: "20260714T040000Z")
        r2 = rec.sweep_base(base, clock=lambda: "20260715T040000Z")
        assert r1.log_path != r2.log_path
        assert os.path.isfile(r1.log_path)
        assert os.path.isfile(r2.log_path)

    def test_cli_sweep_base_mode_json_and_exit_code(self, tmp_path, capsys):
        base = str(tmp_path)
        r1 = self._seed_run(base, "v2-RUN1", tmp_path)
        _write_deploy(r1, "PAGE-D")
        _write_archive_ok(r1, "PAGE-D")

        rc = rec.main(["--sweep-base", base, "--json"])
        assert rc == 0
        out = capsys.readouterr().out
        data = json.loads(out)
        assert data["all_clean"] is True
        assert data["log_path"] and os.path.isfile(data["log_path"])

    def test_cli_sweep_base_mode_dirty_exit_code(self, tmp_path, capsys):
        base = str(tmp_path)
        r1 = self._seed_run(base, "v2-RUN1", tmp_path)
        _write_deploy(r1, "PAGE-E")   # no archive receipt

        rc = rec.main(["--sweep-base", base, "--json", "--no-log"])
        assert rc == 1
        out = capsys.readouterr().out
        data = json.loads(out)
        assert data["all_clean"] is False
        assert data["log_path"] == ""


# ── DEFERRED-TO-U22 live-proof (ii) mechanism — deliberately-broken token, ──
# then restored, retries. NOTE (OPERATOR RULINGS 2026-07-15 amendment): the
# genuine live proof for this scenario — a REAL broken GH_TOKEN on an
# operator box, a REAL GitHub API 401, a REAL restored-token retry — is
# DEFERRED to U22 per the per-repo/offline doctrine (this unit's merge gate
# is offline-only). This test is NOT that live proof; it proves the SAME
# mechanism (honest FAILED receipt -> never touches the live page -> retry
# recovers from staged source, never fabricates) fully offline via an
# injected fake requester, which is as far as an offline single-branch
# sandbox can go. Kept as mechanism-level coverage, not cited as the U22
# live-proof deliverable.

class TestBrokenTokenThenRestoredRetry:
    def test_no_token_then_restored_token_retry_succeeds(self, tmp_path):
        """End-to-end round trip (not a hand-written fixture receipt): a real
        ``archive_async`` call with NO token on the box writes an honest
        FAILED F6 receipt and never raises or touches the (already-live)
        deployed page; a subsequent reconcile --retry, run once the token is
        restored, recovers it from the staged source with no fabrication."""
        import types

        project_dir = tmp_path / "proj"
        project_dir.mkdir()
        (project_dir / "index.html").write_text("<html>live page, unaffected</html>")
        evidence_root = str(tmp_path / "evidence")

        project = types.SimpleNamespace(project_dir=str(project_dir))
        deployment = types.SimpleNamespace(url="https://x.vercel.app")

        # 1. Deliberately-broken token (none set at all) — the live page is
        #    represented by the deploy receipt below, written independently
        #    of the archive attempt: it is never touched by archive_async.
        _write_deploy(evidence_root, "PAGE-BROKEN")
        result = gha.archive_async(project, deployment, "PAGE-BROKEN", evidence_root, env={})
        assert result["status"] == "failed"
        assert "token" in result["reason"].lower()

        summ = ghl_receipts.reduce_receipts(evidence_root)
        assert "vercel_github_archive:PAGE-BROKEN" in summ["failed"]
        # The deploy object itself is untouched/unaffected by the archive failure.
        assert "vercel_deploy:PAGE-BROKEN" in summ["created"]

        # Pre-retry: reconcile without --retry reports it dirty.
        pre = rec.reconcile(evidence_root, retry=False)
        assert pre.all_clean() is False
        assert "PAGE-BROKEN" in pre.missing_or_failed

        # archive_async's own staging (which runs before the token check's
        # spawn attempt is reached) does NOT happen on the no-token path (it
        # returns before staging) — so reconcile's retry must stage nothing
        # to work with here and correctly FLAGS it (never fabricates source).
        post_no_stage = rec.reconcile(evidence_root, retry=True,
                                       requester=_good_requester(), env={"GH_TOKEN": "restored-token"})
        assert any(f["marker"] == "PAGE-BROKEN" for f in post_no_stage.flagged)

        # 2. Now prove the SAME scenario recovers when a build DID stage
        #    source (the realistic case: archive_async staged the files
        #    before the detached subprocess — which never got to run because
        #    the box's token was broken at the time the subprocess itself
        #    resolved it, e.g. a token file that got corrupted mid-run) and
        #    only the retry pass has the restored token.
        _stage(evidence_root, "PAGE-BROKEN", tmp_path)
        recovered = rec.reconcile(evidence_root, retry=True,
                                   requester=_good_requester(), env={"GH_TOKEN": "restored-token"})
        assert "PAGE-BROKEN" in recovered.retried_ok
        assert recovered.all_clean() is True


# ── B-U10 CODE-MERGE gate acceptance (b), amended 2026-07-15 ────────────────
# "ghl_github_reconcile.py run against a LOCAL FIXTURE git repo (seeded on
# disk, no network/GitHub) exits 0 and the fixture repo's index.html
# byte-matches the fixture deployed source; a seeded byte-mismatch exits
# non-zero." This is THIS UNIT'S offline merge-gate proof for the byte-match
# mechanism — the live leg (a REAL pushed GitHub repo, fetched over the
# network) is deferred to U22 per the per-repo/offline doctrine.

class TestVerifyLocalRepoByteMatch:
    def _init_fixture_git_repo(self, repo_dir, index_bytes):
        """Seed a REAL local git repository on disk — `git init` + a commit —
        no network, no GitHub API. This stands in for a clone of the per-page
        archive repo `ghl_github_archive.py` pushes to."""
        os.makedirs(repo_dir, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.email", "fixture@example.invalid"],
                        cwd=repo_dir, check=True)
        subprocess.run(["git", "config", "user.name", "fixture"], cwd=repo_dir, check=True)
        with open(os.path.join(repo_dir, "index.html"), "wb") as fh:
            fh.write(index_bytes)
        subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "fixture archive commit"],
                        cwd=repo_dir, check=True)

    def test_matching_fixture_repo_byte_matches_and_function_reports_match(self, tmp_path):
        content = b"<html>\x00fixture index \xe2\x9c\x93 non-ascii + binary-ish bytes</html>"
        repo_dir = str(tmp_path / "fixture-repo")
        self._init_fixture_git_repo(repo_dir, content)

        deployed = tmp_path / "deployed-source"
        deployed.mkdir()
        (deployed / "index.html").write_bytes(content)

        result = rec.verify_repo_byte_match(repo_dir, str(deployed))
        assert result["match"] is True
        assert result["file"] == "index.html"

    def test_cli_verify_local_repo_exits_zero_on_byte_match(self, tmp_path, capsys):
        content = b"<html>CLI byte-match fixture</html>"
        repo_dir = str(tmp_path / "fixture-repo")
        self._init_fixture_git_repo(repo_dir, content)

        deployed = tmp_path / "deployed-source"
        deployed.mkdir()
        (deployed / "index.html").write_bytes(content)

        rc = rec.main(["--verify-local-repo", repo_dir, "--deployed-source", str(deployed), "--json"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["match"] is True

    def test_seeded_byte_mismatch_exits_nonzero(self, tmp_path):
        repo_dir = str(tmp_path / "fixture-repo")
        self._init_fixture_git_repo(repo_dir, b"<html>ORIGINAL archived content</html>")

        deployed = tmp_path / "deployed-source"
        deployed.mkdir()
        # Seeded mismatch: the deployed source has since changed but the
        # archived fixture repo was never re-pushed.
        (deployed / "index.html").write_bytes(b"<html>MUTATED deployed content -- seeded mismatch</html>")

        rc = rec.main(["--verify-local-repo", repo_dir, "--deployed-source", str(deployed)])
        assert rc == 1

        result = rec.verify_repo_byte_match(repo_dir, str(deployed))
        assert result["match"] is False
        assert "mismatch" in result["reason"].lower()

    def test_non_git_directory_is_refused_not_silently_trusted(self, tmp_path):
        """A directory that is NOT a git checkout must never be treated as an
        archived repo, even if its file content happens to match — silently
        trusting an arbitrary directory would defeat the whole point of
        proving the archive actually landed in a repo."""
        not_a_repo = tmp_path / "not-a-repo"
        not_a_repo.mkdir()
        (not_a_repo / "index.html").write_bytes(b"same bytes")

        deployed = tmp_path / "deployed-source"
        deployed.mkdir()
        (deployed / "index.html").write_bytes(b"same bytes")

        result = rec.verify_repo_byte_match(str(not_a_repo), str(deployed))
        assert result["match"] is False
        assert "not a git repository" in result["reason"]

    def test_missing_file_in_fixture_repo_is_a_non_match(self, tmp_path):
        repo_dir = str(tmp_path / "fixture-repo")
        os.makedirs(repo_dir)
        subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)

        deployed = tmp_path / "deployed-source"
        deployed.mkdir()
        (deployed / "index.html").write_bytes(b"<html>deployed</html>")

        result = rec.verify_repo_byte_match(repo_dir, str(deployed))
        assert result["match"] is False
        assert "not found in repo" in result["reason"]

    def test_cli_verify_local_repo_requires_deployed_source(self, tmp_path):
        with pytest.raises(SystemExit):
            rec.main(["--verify-local-repo", str(tmp_path)])

    def test_cli_verify_local_repo_is_mutually_exclusive_with_evidence_root(self, tmp_path):
        with pytest.raises(SystemExit):
            rec.main(["--verify-local-repo", str(tmp_path), "--evidence-root", str(tmp_path)])


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
