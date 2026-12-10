#!/usr/bin/env python3
"""ghl_github_reconcile.py — reconciliation sweep for VERCEL_EMBED -> GitHub archival.

WHAT THIS CHECKS
----------------
``ghl_vercel.run_pipeline`` fires GitHub archival (``ghl_github_archive``) in a
DETACHED subprocess so a Vercel deploy never waits on GitHub. That means a
build can finish, report PASS, and its archive can still be in flight — or it
can have silently failed (no token, GitHub API error, box rebooted before the
subprocess finished, etc.). This sweep is the honesty check:

    list every page that went through the VERCEL_EMBED path (the
    ``vercel_deploy`` F6 receipts ``ghl_vercel.run_pipeline`` writes)
        -> confirm each one has a matching ``vercel_github_archive`` receipt
           with ``verify.ok == True`` (i.e. the code actually landed in GitHub)
        -> RETRY (if the staged source is still on disk under the evidence
           root) or FLAG (if it is not, or the retry itself fails).

``reconcile()`` is a STRAIGHTFORWARD sweep over ONE evidence root at a time —
it is deliberately NOT a fleet-wide crawler/daemon on its own. ``sweep_base()``
(U24/B-U10) is the maintenance-window mode: it reuses the ONE canonical
evidence-root discovery ``cc_board.py``'s own reconcile (U27) already uses
(``cc_board.list_evidence_runs`` over a base dir) to sweep every run in one
pass and writes a dated JSON log proving each scheduled pass actually ran —
see SKILL.md's Reconciliation section for the `openclaw cron create` wiring.

Reuses ``ghl_receipts`` (the existing F6 store) for both reading the ledger
and, on retry, writing the updated archive receipt — no new receipt schema.

CLI
---
    python3 ghl_github_reconcile.py --evidence-root <dir> [--retry] [--json]
    python3 ghl_github_reconcile.py --sweep-base <dir> [--retry] [--json] [--no-log]
    python3 ghl_github_reconcile.py --verify-local-repo <repo-dir> --deployed-source <dir> [--json]

Exit code (evidence-root / sweep-base modes): 0 if every vercel_deploy page
has a verified archive (after retry, if requested); 1 if one or more remain
missing/failed/flagged. ``--sweep-base`` adds 2, for the two ways a sweep can
prove NOTHING (finding 50): the base holds evidence-run CANDIDATES (``v2-*``
dirs or intake receipts) but ``cc_board.list_evidence_runs`` discovered ZERO
of them (the discovery predicate rejected every candidate), or the base
cannot be created or listed at all. A base with no evidence runs at all (no
``v2-*`` dirs, no intake receipts) is "NOTHING TO RECONCILE" and exits 0 —
the documented 2026-07-18 non-alarm case, which must survive on the many
fleet boxes that have never run a Skill-6 build (their installer creates the
base dir, so "the directory exists" is NOT evidence that builds happened),
including boxes whose base holds only unrelated run-like dirs (``v1-*`` etc.)
with no ``v2-*``/receipt evidence. (VPS FIX 4, spec item 4.)

Exit code (--verify-local-repo mode, B-U10 acceptance (b) — the offline
byte-match proof): 0 if the compared file byte-matches; 1 on any mismatch or
missing file. See ``verify_repo_byte_match`` below.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import ghl_receipts  # noqa: E402
import ghl_github_archive as gha  # noqa: E402
import cc_board  # noqa: E402  (U24/B-U10 — the ONE evidence-root discovery U27 already uses)


@dataclass
class ReconcileReport:
    evidence_root: str
    total_deploys: int = 0
    archived_ok: list = field(default_factory=list)
    retried_ok: list = field(default_factory=list)
    missing_or_failed: list = field(default_factory=list)
    flagged: list = field(default_factory=list)

    def all_clean(self) -> bool:
        return not self.missing_or_failed and not self.flagged

    def as_dict(self) -> dict:
        return {
            "evidence_root": self.evidence_root,
            "total_deploys": self.total_deploys,
            "archived_ok": self.archived_ok,
            "retried_ok": self.retried_ok,
            "missing_or_failed": self.missing_or_failed,
            "flagged": self.flagged,
            "all_clean": self.all_clean(),
        }


def _archive_ok(receipt: Optional[dict]) -> bool:
    """Delegates to ``ghl_github_archive.is_archive_verified`` — the ONE
    "verified" definition, shared with ``ghl_archive_receipt_gate.py``
    (U24/B-U10) so the retry sweep and the per-build FAB-QC gate can never
    silently disagree on what counts as archived."""
    return gha.is_archive_verified(receipt)


def reconcile(evidence_root: str, *, retry: bool = False,
              requester=None, env: dict | None = None) -> ReconcileReport:
    """Run one reconciliation pass over ``evidence_root``.

    With ``retry=True``: for every deploy missing a verified archive, look for
    the staged source ``ghl_github_archive`` already wrote at build time
    (``<evidence_root>/vercel-github-archive/<marker>/task.json``) and, if
    present, re-run the archive job SYNCHRONOUSLY (blocking here is correct —
    this is an explicit maintenance sweep, not the live build path). If no
    staged source exists (e.g. a pre-existing page built before this feature
    shipped, or the evidence root was pruned), the page is FLAGGED — there is
    no source to re-push and reconciliation must never fabricate one.
    """
    report = ReconcileReport(evidence_root=evidence_root)

    all_receipts = ghl_receipts.list_receipts(evidence_root)
    deploy_receipts = [r for r in all_receipts if r.get("object_type") == gha.DEPLOY_RECEIPT_TYPE]
    archive_by_slug = {
        r["slug"]: r for r in all_receipts if r.get("object_type") == gha.ARCHIVE_RECEIPT_TYPE
    }

    report.total_deploys = len(deploy_receipts)

    for dep in deploy_receipts:
        marker = dep.get("slug")
        archive = archive_by_slug.get(marker)

        if _archive_ok(archive):
            report.archived_ok.append(marker)
            continue

        if not retry:
            report.missing_or_failed.append(marker)
            continue

        task_path = os.path.join(evidence_root, gha.ARCHIVE_SUBDIR, marker, "task.json")
        if not os.path.isfile(task_path):
            report.flagged.append({
                "marker": marker,
                "reason": "no staged source found (task.json missing) — cannot retry without fabricating source",
            })
            continue

        try:
            task = gha.read_task_file(task_path)
        except Exception as exc:  # noqa: BLE001
            report.flagged.append({"marker": marker, "reason": f"task.json unreadable: {exc}"})
            continue

        try:
            result = gha.run_archive_task(task, requester=requester, env=env)
        except Exception as exc:  # noqa: BLE001 — one bad page must never abort the whole sweep
            report.flagged.append({"marker": marker, "reason": f"retry raised unexpectedly: {exc}"})
            continue
        if _archive_ok(result.get("receipt")):
            report.retried_ok.append(marker)
        else:
            report.missing_or_failed.append(marker)

    return report


# ── Multi-root sweep — the daily maintenance-window mode (U24/B-U10 item 2) ──
#
# ``reconcile()`` above is deliberately scoped to ONE evidence root at a time
# (see the module docstring: "not a fleet-wide crawler"). That is still true —
# ``sweep_base`` does not invent a new evidence-root discovery mechanism, it
# reuses the ONE canonical one U27's ``cc_board.reconcile()`` already sweeps
# (``cc_board.resolve_evidence_base`` / ``cc_board.list_evidence_runs`` — every
# ``v2-<RUN_ID>`` directory under the base that carries an intake receipt) and
# simply runs ``reconcile()`` over each one, so scheduling this as ONE cron
# entry closes the doctrine gap without a second "where does evidence live"
# definition to drift out of sync with U27's.

_SWEEP_LOG_SUBDIR = "github-archive-reconcile-logs"


@dataclass
class SweepReport:
    base_dir: str
    applicable: bool = True
    total_runs: int = 0
    runs: list = field(default_factory=list)   # [{"run": <run_id>, "report": <ReconcileReport.as_dict()>}]
    candidate_dirs: list = field(default_factory=list)  # immediate run-like subdirs the discovery SAW
    evidence_candidates: list = field(default_factory=list)  # v2-* dirs / intake-receipt carriers (spec item 4)
    discovery_error: str = ""                  # set when the base could not be listed at all
    log_path: str = ""

    def nothing_to_reconcile(self) -> bool:
        """True when the base holds NO evidence runs at all (spec item 4):
        no ``v2-*`` dirs and no intake receipts anywhere under candidate
        dirs. Such a box has never produced Skill-6 evidence — exit 0 with
        NOTHING TO RECONCILE, never an error. Derived from raw disk state
        when ``evidence_candidates`` was never populated (unit-constructed
        reports)."""
        if self.runs or self.discovery_error:
            return False
        if self.evidence_candidates:
            return False
        return not _has_evidence_candidates(self.base_dir, self.candidate_dirs)

    def empty_sweep(self) -> bool:
        """Evidence candidates exist but discovery yielded ZERO runs.

        This is finding 50's live failure: the operator box's base was right
        and NOT empty (``v1-*``, ``v3-*``, ``acceptance-*`` plus three ``v2-*``
        dirs), yet ``cc_board.list_evidence_runs`` returned nothing because
        none of the ``v2-*`` dirs carried ``routing/intake-receipt.json`` —
        the DISCOVERY PREDICATE under-discovered, and the sweep still logged
        ``all_clean: true``. Evidence-present-but-undiscovered is the only
        state that proves nothing was checked; a base with no evidence at
        all is "NOTHING TO RECONCILE" (exit 0, spec item 4), and a base with
        no run-like directories at all is "nothing to sweep"
        (``applicable=False``), the documented 2026-07-18 non-alarm case —
        not this. See SKILL.md "ZERO CANDIDATES IS NOT A CLEAN SWEEP".
        """
        if not self.applicable or self.runs:
            return False
        if self.evidence_candidates:
            return True
        # Back-compat for reports built without evidence_candidates (tests):
        # fall back to any candidate dir actually carrying evidence.
        return _has_evidence_candidates(self.base_dir, self.candidate_dirs)

    def all_clean(self) -> bool:
        # A base we could not even list proves nothing, so it is never clean.
        if self.discovery_error:
            return False
        # "not applicable" (no evidence base exists yet on this box — e.g. it
        # has never run a Skill-6 build) is NOT an attention-needed condition;
        # it means there is nothing to sweep. Conflating the two was a genuine
        # false-alarm bug (fixed U24 rebuild, 2026-07-18): every fleet box
        # that had never run Skill-6 alarmed on its very first scheduled
        # sweep. See TestSweepBase.test_missing_base_dir_is_not_an_alarm.
        if not self.applicable:
            return True
        # Finding 50 / spec item 4: evidence candidates with zero discovered
        # runs prove nothing was checked — never clean. No evidence at all
        # (v1-*/acceptance-* leftovers only) is NOTHING TO RECONCILE, clean.
        if self.empty_sweep():
            return False
        if not self.runs:
            return True
        return all(r["report"]["all_clean"] for r in self.runs)

    def as_dict(self) -> dict:
        return {
            "base_dir": self.base_dir,
            "applicable": self.applicable,
            "total_runs": self.total_runs,
            "candidate_dirs": self.candidate_dirs,
            "evidence_candidates": self.evidence_candidates,
            "nothing_to_reconcile": self.nothing_to_reconcile(),
            "discovery_error": self.discovery_error,
            "runs": self.runs,
            "empty_sweep": self.empty_sweep(),
            "all_clean": self.all_clean(),
            "log_path": self.log_path,
        }


def _candidate_has_intake_receipt(candidate_path: str) -> bool:
    """True iff an ``intake-receipt.json`` exists anywhere under
    ``candidate_path`` (any depth). Receipts are not only at the canonical
    ``routing/intake-receipt.json`` (cc_board discovery): legacy/nested
    layouts carry them deeper, and such a base must not read as
    never-built. Never raises."""
    try:
        for _dirpath, _dirnames, _filenames in os.walk(candidate_path):
            if "intake-receipt.json" in _filenames:
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _has_evidence_candidates(base_dir: str, candidate_dirs: list) -> bool:
    """True iff any candidate dir is a ``v2-*`` run dir or carries an
    intake receipt anywhere under it (any depth) — the spec item 4 line
    between "never built here" (exit 0) and "evidence rejected" (exit 2).
    Unrelated dirs (``v1-*``, ``v3-*``, ``acceptance-*``) alone do not count.
    Never raises; an unlistable base reports False (discovery_error path
    handles that case separately)."""
    try:
        for name in candidate_dirs or []:
            if name.startswith("v2-"):
                return True
            if _candidate_has_intake_receipt(os.path.join(base_dir, name)):
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _candidate_run_dirs(base_dir: str) -> list:
    """Every immediate subdirectory of ``base_dir`` that could be a run root.

    This is the discovery's INPUT set, and it is what finding 50 asks a sweep
    to assert: ``cc_board.list_evidence_runs`` is the discovery OUTPUT, and a
    zero output over a non-zero input is a broken predicate, never a clean
    box. Deliberately prefix-agnostic — the live operator base carried
    ``v1-*``/``v3-*``/``acceptance-*`` runs the ``v2-*`` predicate rejects
    outright, and a future naming change must surface the same way instead of
    silently greening the sweep. Our own log dir and dot-dirs are excluded
    (the sweep itself creates the log dir, so counting it would make every
    never-built box look like it has evidence). Raises ``OSError`` when the
    base cannot be listed — an unreadable base is not an empty one.
    """
    out = []
    for name in sorted(os.listdir(base_dir)):
        if name == _SWEEP_LOG_SUBDIR or name.startswith("."):
            continue
        if os.path.isdir(os.path.join(base_dir, name)):
            out.append(name)
    return out


def sweep_base(base_dir: str, *, retry: bool = True,
                requester=None, env: dict | None = None,
                write_log: bool = True, clock=None) -> SweepReport:
    """Run ``reconcile()`` over EVERY Skill-6 evidence run under ``base_dir``
    and (by default) write ONE dated JSON log recording the pass — the
    on-disk proof a scheduled maintenance-window cron actually fired, every
    time it fires (never overwritten; one new timestamped file per sweep).

    Never raises. An unresolvable/absent ``base_dir`` (a bare checkout, a
    fresh box with no builds yet) is ``applicable=False`` — nothing to sweep,
    not an error. So is a base that exists but holds no run-like directories:
    ``install-github-archive-reconcile-cron.sh`` creates the base on EVERY
    box at install time, so its mere existence says nothing about whether a
    build ever ran there.

    An existing base that HOLDS evidence candidates (``v2-*`` dirs or intake
    receipts) while discovery returns zero runs is the opposite:
    ``applicable=True``, ``empty_sweep()`` True, ``all_clean()`` False.
    A base holding only unrelated run-like dirs (``v1-*`` etc.) with no
    evidence is NOTHING TO RECONCILE: ``applicable`` stays True,
    ``empty_sweep()`` False, ``all_clean()`` True (spec item 4).
    """
    report = SweepReport(base_dir=base_dir)
    if not base_dir or not os.path.isdir(base_dir):
        report.applicable = False
        return report

    try:
        report.candidate_dirs = _candidate_run_dirs(base_dir)
    except OSError as exc:
        # An unreadable base yields the same empty discovery list as an empty
        # one; reporting clean here would be the finding-50 lie again.
        report.discovery_error = f"cannot list base dir {base_dir}: {exc}"
        report.applicable = False
        return report

    report.evidence_candidates = [
        n for n in report.candidate_dirs
        if n.startswith("v2-")
        or _candidate_has_intake_receipt(os.path.join(base_dir, n))
    ]
    if not report.candidate_dirs:
        # Nothing was ever built here (or the base holds only our own logs).
        report.applicable = False
    else:
        for run_dir in cc_board.list_evidence_runs(base_dir):
            run_report = reconcile(run_dir, retry=retry, requester=requester, env=env)
            report.runs.append({"run": os.path.basename(run_dir), "report": run_report.as_dict()})
        report.total_runs = len(report.runs)

    if write_log:
        _now = clock or (lambda: time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        log_dir = os.path.join(base_dir, _SWEEP_LOG_SUBDIR)
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, f"{_now()}.json")
        report.log_path = log_path   # set BEFORE serializing so the log's own
                                      # content self-references its own path
        tmp_path = f"{log_path}.tmp-{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(report.as_dict(), fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, log_path)

    return report


# ── Local-fixture-repo byte-match — the offline proof mechanism (B-U10 (b)) ──
#
# The OPERATOR RULINGS 2026-07-15 amendment split B-U10's acceptance into a
# CODE-MERGE gate (this unit's merge bar, offline) and a LIVE-PROOF gate
# (deferred to U22). The offline gate proves the byte-match logic against a
# LOCAL FIXTURE git repo — no network, no GitHub — while the genuine live
# leg (a REAL pushed GitHub repo, cloned/fetched over the network) stays
# deferred. ``verify_repo_byte_match`` is that proof mechanism: it treats
# ``repo_dir`` as a git-repo checkout (in production, a clone of the per-page
# archive repo ``ghl_github_archive.py`` pushes to; in tests, a fixture
# seeded on disk with a real ``git init``) and byte-compares ``filename``
# against the deployed source directory ``ghl_vercel`` actually served from —
# the SAME comparison a live reconcile run performs, just pointed at a repo
# that happens to be local instead of remote.

def verify_repo_byte_match(repo_dir: str, deployed_source_dir: str, *,
                            filename: str = "index.html") -> dict:
    """Byte-compare ``filename`` between a git-repo checkout (``repo_dir``)
    and the deployed source directory. Never raises: a repo_dir that is not
    a git checkout, or a missing file on either side, is a non-match with a
    ``reason``, not a crash — reconciliation must never fabricate a result.

    Returns:
        {"match": bool, "file": filename,
         "repo_path"/"source_path": <set on both paths present>,
         "reason": <set whenever match is False>}
    """
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        return {"match": False, "file": filename,
                "reason": f"{repo_dir} is not a git repository (no .git — refusing to treat an "
                          f"arbitrary directory as an archived repo)"}

    repo_file = os.path.join(repo_dir, filename)
    source_file = os.path.join(deployed_source_dir, filename)

    if not os.path.isfile(repo_file):
        return {"match": False, "file": filename,
                "reason": f"{filename} not found in repo {repo_dir}"}
    if not os.path.isfile(source_file):
        return {"match": False, "file": filename,
                "reason": f"{filename} not found in deployed source {deployed_source_dir}"}

    with open(repo_file, "rb") as fh:
        repo_bytes = fh.read()
    with open(source_file, "rb") as fh:
        source_bytes = fh.read()

    if repo_bytes == source_bytes:
        return {"match": True, "file": filename,
                "repo_path": repo_file, "source_path": source_file}
    return {"match": False, "file": filename,
            "repo_path": repo_file, "source_path": source_file,
            "reason": f"byte mismatch ({len(repo_bytes)} bytes in repo vs "
                      f"{len(source_bytes)} bytes in deployed source)"}


# ── CLI ───────────────────────────────────────────────────────────────────────

def main(argv: Optional[list] = None) -> int:
    import argparse
    p = argparse.ArgumentParser(
        prog="ghl_github_reconcile",
        description="Reconcile VERCEL_EMBED deployments against their GitHub archival receipts.",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--evidence-root",
                       help="Sweep ONE run-evidence root (same root passed to ghl_vercel.run_pipeline).")
    mode.add_argument("--sweep-base",
                       help="U24/B-U10 daily maintenance-window mode: sweep EVERY evidence run under "
                            "this base dir and write a dated log (see --no-log to suppress, testing only).")
    mode.add_argument("--verify-local-repo",
                       help="B-U10 acceptance (b) offline proof: path to a LOCAL git-repo checkout "
                            "(seeded on disk, no network/GitHub) whose --filename is byte-compared "
                            "against --deployed-source. Exit 0 on match, 1 on mismatch/missing.")
    p.add_argument("--retry", action="store_true",
                   help="Retry any missing/failed archive using its staged source, if still present.")
    p.add_argument("--json", action="store_true", help="Print the report as JSON.")
    p.add_argument("--no-log", action="store_true",
                   help="--sweep-base only: skip writing the dated log file (testing).")
    p.add_argument("--deployed-source",
                   help="--verify-local-repo only: the deployed source directory to compare against.")
    p.add_argument("--filename", default="index.html",
                   help="--verify-local-repo only: which file to byte-compare (default index.html).")
    args = p.parse_args(argv)

    if args.verify_local_repo:
        if not args.deployed_source:
            p.error("--verify-local-repo requires --deployed-source")
        result = verify_repo_byte_match(args.verify_local_repo, args.deployed_source,
                                         filename=args.filename)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Local fixture repo: {args.verify_local_repo}")
            print(f"Deployed source:    {args.deployed_source}")
            print(f"File:               {result['file']}")
            print("RESULT:", "MATCH" if result["match"] else f"MISMATCH ({result.get('reason', '')})")
        return 0 if result["match"] else 1

    if args.sweep_base:
        # SK6002: a recreated Docker box can lose the folder; the nightly job
        # must not depend on it existing. Best effort — but a folder that
        # cannot be created at all means the sweep CANNOT run, and exiting 0
        # there would be a green log over a job that never checked anything
        # (finding 50's shape). The base's existence is deliberately NOT used
        # to decide applicable-vs-empty: the installer creates it on every
        # box, so it says nothing about whether a build ever happened.
        try:
            os.makedirs(args.sweep_base, exist_ok=True)
        except OSError as exc:
            print(f"SWEEP UNAVAILABLE: cannot create/access base dir {args.sweep_base}: {exc} — "
                  f"the sweep did not run, so this is NOT a clean result.", file=sys.stderr)
            return 2
        sweep = sweep_base(args.sweep_base, retry=args.retry, write_log=not args.no_log)
        d = sweep.as_dict()
        if args.json:
            if d.get("nothing_to_reconcile"):
                print("NOTHING TO RECONCILE: no evidence runs under the base "
                      "(no v2-* dirs, no intake receipts — a box that never built here).",
                      file=sys.stderr)
            print(json.dumps(d, indent=2))
        else:
            print(f"Base dir: {d['base_dir']}")
            print(f"Run-like candidate dirs found: {len(d['candidate_dirs'])} {d['candidate_dirs']}")
            print(f"Total evidence runs swept: {d['total_runs']}")
            for r in d["runs"]:
                print(f"  {r['run']}: {'CLEAN' if r['report']['all_clean'] else 'ATTENTION NEEDED'} "
                      f"(deploys={r['report']['total_deploys']})")
            print(f"Log written: {d['log_path'] or '(none — --no-log)'}")
            if d.get("nothing_to_reconcile"):
                print("NOTHING TO RECONCILE: no evidence runs under the base "
                      "(no v2-* dirs, no intake receipts — a box that never built here).")
            elif not d["applicable"] and not d["empty_sweep"]:
                print("Nothing to sweep: no run-like directories under the base "
                      "(the 2026-07-18 non-alarm case — a box that never built here).")
            print("RESULT:", "CLEAN" if d["all_clean"] else "ATTENTION NEEDED")
        if sweep.discovery_error:
            print(f"SWEEP UNAVAILABLE: {sweep.discovery_error} — the sweep did not run, "
                  f"so this is NOT a clean result.", file=sys.stderr)
            return 2
        if sweep.empty_sweep():
            shown = ", ".join(d["candidate_dirs"][:8])
            if len(d["candidate_dirs"]) > 8:
                shown += f", … (+{len(d['candidate_dirs']) - 8} more)"
            print(f"EMPTY SWEEP: base dir {d['base_dir']} holds {len(d['candidate_dirs'])} "
                  f"run-like dir(s) ({shown}) but discovery found {d['total_runs']} evidence "
                  f"run(s) via cc_board.list_evidence_runs (immediate v2-* dirs carrying "
                  f"routing/intake-receipt.json) — the DISCOVERY PREDICATE rejected every "
                  f"candidate, so nothing was checked and this is NOT a clean result.",
                  file=sys.stderr)
            return 2
        return 0 if sweep.all_clean() else 1

    report = reconcile(args.evidence_root, retry=args.retry)

    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        d = report.as_dict()
        print(f"Evidence root: {d['evidence_root']}")
        print(f"Total VERCEL_EMBED deploys: {d['total_deploys']}")
        print(f"  Archived OK:      {len(d['archived_ok'])} {d['archived_ok']}")
        print(f"  Retried OK:       {len(d['retried_ok'])} {d['retried_ok']}")
        print(f"  Missing/Failed:   {len(d['missing_or_failed'])} {d['missing_or_failed']}")
        print(f"  Flagged:          {len(d['flagged'])} {d['flagged']}")
        print("RESULT:", "CLEAN" if d["all_clean"] else "ATTENTION NEEDED")

    return 0 if report.all_clean() else 1


if __name__ == "__main__":
    sys.exit(main())
