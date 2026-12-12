#!/usr/bin/env python3
"""canary-r3-f3-cc-phases.test.py — F3 (rerun2 item 4): CC provisioning gate phases.

On the 2026-12-11 canary rerun every pass ended
``needs-fix cc_provisioning_done-degraded: mdContentSynced(6d), deptRuntimeParity(6e2), tenantReadiness``
even at updater_rc=0 / claim_gate=CURRENT. Each case below reproduces one phase
with the consolidated-box input shape from the rerun logs (Mac layout,
~34 registered agents in agents.entries, ~52 board rows, retired specialties):

  6d  sync-md-content-to-db.py resolves the company root only through the
      canonical master-files tree. On a consolidated Mac box the live
      departments tree is ``~/.openclaw/workspace/departments`` while the
      canonical company dir exists with NO ``departments/`` inside it, so the
      phase died rc=4 ("company root not resolvable" / "departments missing")
      and agents.*_md stayed NULL. The sync must fall back to the live
      workspace departments tree the box really runs from, and must still
      fail honestly when no departments tree exists anywhere.

  6e2 guard-department-runtime-parity.py: after consolidation the build state
      carries no ``rosterModel == "core-v1"`` marker (the converter stamps it
      only at CONSOLIDATED, which this box never reached), so the CORE-06
      department-head pass stayed off and live departments covered by a
      registered head (dept-general-task) failed parity. A convert receipt
      that proves consolidation happened (retired rows present) must enable
      the same head pass; the head still has to be REGISTERED, and custom
      rows still need their own agent — a genuine mismatch still fails.

  tenant verify-tenant-readiness.py: the public host answered 401 JSON
      {"error": "Unauthorized"} (front-door middleware), which _probe did not
      classify (only 403/503 JSON and Access redirects were), degrading to a
      bare "HTTPError" and never trying the on-box receiver. A 401 front-door
      answer is not a receiver readiness refusal: the probe must ask the
      Command Center on this box (loopback, same bearer, exact identity
      checks unchanged), and a JSON refusal body on any error status must be
      reported with the receiver's own names. A loopback refusal still fails.

Run: python3 tests/unit/canary-r3-f3-cc-phases.test.py
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SKILL32 = ROOT / "32-command-center-setup" / "scripts"
SYNC_MD = SKILL32 / "sync-md-content-to-db.py"
GUARD = SKILL32 / "guard-department-runtime-parity.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    # Real CC schema shape (operator box): agents carries soul_md/user_md/
    # agents_md/tools_md/memory_md — no identity_md/how_to_md/heartbeat_md.
    conn.execute(
        "CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT, role TEXT,"
        " soul_md TEXT, user_md TEXT, agents_md TEXT, tools_md TEXT,"
        " memory_md TEXT, workspace_id TEXT, persona TEXT)"
    )
    conn.execute(
        "CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT,"
        " department_group TEXT, archived_at TEXT)"
    )
    conn.commit()
    conn.close()


class Phase6dSyncMd(unittest.TestCase):
    def _fixture_home(self, td: Path, with_live_tree: bool) -> dict:
        home = td / "home"
        # Canonical master-files company dir exists but has no departments/.
        write(home / "Downloads/openclaw-master-files/zero-human-company/blackceo/company-config.json", "{}")
        (home / ".openclaw/workspace").mkdir(parents=True, exist_ok=True)
        if with_live_tree:
            # Real consolidated-box folder name/shape: departments/podcast/
            # carries SOUL.md/MEMORY.md/IDENTITY.md at its root.
            role = home / ".openclaw/workspace/departments/podcast"
            write(role / "SOUL.md", "# Soul\n")
            write(role / "MEMORY.md", "# Memory\n")
            write(role / "IDENTITY.md", "# Identity\n")
        env = dict(os.environ)
        env.update({
            "HOME": str(home),
            "OPENCLAW_PLATFORM": "mac",
            "MASTER_FILES_DIR": str(home / "Downloads/openclaw-master-files"),
            "TMPDIR": str(td),
        })
        for k in ("DASHBOARD_DB_PATH", "DATABASE_PATH"):
            env.pop(k, None)
        return env

    def _run_sync(self, td: Path, env: dict) -> subprocess.CompletedProcess:
        db = td / "data/mission-control.db"
        make_db(db)
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO agents (id, name, workspace_id) VALUES ('podcast', 'Podcast', 'podcast')"
        )
        conn.commit()
        conn.close()
        return subprocess.run(
            [sys.executable, "-I", str(SYNC_MD), "--db", str(db)],
            capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120,
        ), db

    def test_consolidated_workspace_tree_syncs(self):
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            env = self._fixture_home(td, with_live_tree=True)
            proc, db = self._run_sync(td, env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            conn = sqlite3.connect(str(db))
            row = conn.execute("SELECT soul_md, memory_md FROM agents WHERE id='podcast'").fetchone()
            conn.close()
            self.assertEqual(row, ("# Soul\n", "# Memory\n"))

    def test_no_departments_anywhere_still_fails_honestly(self):
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            env = self._fixture_home(td, with_live_tree=False)
            proc, _db = self._run_sync(td, env)
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("departments", (proc.stdout + proc.stderr).lower())


class Phase6e2Parity(unittest.TestCase):
    def _run_guard(self, td: Path, entries, workspaces, retired):
        oc = td / ".openclaw"
        write(oc / "workspace/.core-company-convert.receipt.json",
              json.dumps({"phase": "convert", "retired": [{"id": i} for i in retired]}))
        write(oc / "openclaw.json", json.dumps({"agents": {"entries": {e: {} for e in entries}}}))
        state = td / "state.json"
        write(state, json.dumps({}))  # no rosterModel marker — the rerun box shape
        db = td / "mission-control.db"
        make_db(db)
        conn = sqlite3.connect(str(db))
        for slug, group in workspaces:
            conn.execute(
                "INSERT INTO workspaces (id, name, slug, department_group) VALUES (?, ?, ?, ?)",
                (slug, slug, slug, group),
            )
        conn.commit()
        conn.close()
        proc = subprocess.run(
            [sys.executable, "-I", str(GUARD), "--db", str(db), "--config", str(oc / "openclaw.json"),
             "--state", str(state), "--json"],
            capture_output=True, text=True, timeout=120,
        )
        payload = json.loads(proc.stdout[proc.stdout.index("{"):]) if "{" in proc.stdout else {}
        return proc.returncode, payload

    def test_head_cover_passes_when_receipt_proves_consolidation(self):
        with tempfile.TemporaryDirectory() as raw:
            rc, payload = self._run_guard(
                Path(raw),
                entries=["main", "dept-general-task", "dept-sales-partnerships"],
                workspaces=[("anthology", "general"), ("sales-partnerships", None)],
                retired=["dept-audio"],
            )
            self.assertEqual(rc, 0, payload)
            self.assertEqual(payload.get("mismatches"), [], payload)

    def test_missing_head_still_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            rc, payload = self._run_guard(
                Path(raw),
                entries=["main", "dept-sales-partnerships"],  # head NOT registered
                workspaces=[("anthology", "general")],
                retired=["dept-audio"],
            )
            self.assertEqual(rc, 1, payload)
            self.assertEqual([m["slug"] for m in payload.get("mismatches", [])], ["anthology"])

    def test_custom_row_without_agent_still_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            rc, payload = self._run_guard(
                Path(raw),
                entries=["main", "dept-general-task"],
                workspaces=[("acme-custom", None)],
                retired=["dept-audio"],
            )
            self.assertEqual(rc, 1, payload)
            self.assertEqual([m["slug"] for m in payload.get("mismatches", [])], ["acme-custom"])


# ── tenant readiness ──────────────────────────────────────────────────────────
import importlib.util

_spec = importlib.util.spec_from_file_location(
    "verify_tenant_readiness_f3", SKILL32 / "verify-tenant-readiness.py")
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

HOST, PORT, TOKEN = "client.invalid", "4123", "fixture-only-token"
ENV = {"MC_TENANT_ID": "tenant", "MC_COMPANY_ID": "fixture", "MC_INSTALLATION_ID": "install",
       "MC_TENANT_PUBLIC_URL": "https://" + HOST, "MC_API_TOKEN": TOKEN, "DASHBOARD_PORT": PORT}
READY = {"ready": True, "missing": [], "tenantId": "tenant", "companyId": "fixture",
         "installationId": "install", "host": HOST, "kind": "self", "protocol": "interview.v1"}


class Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Box:
    """Public host answers per `public`; loopback answers `local` (code, body)."""

    def __init__(self, public="unauthorized", local=(200, READY)):
        self.public, self.local, self.calls = public, local, []

    def open(self, opener, request, data=None, timeout=None):
        import http.client

        url = request.full_url
        self.calls.append(url)

        def err(code, body=b"", headers=None):
            msg = http.client.HTTPMessage()
            for k, v in (headers or {}).items():
                msg[k] = v
            return urllib.error.HTTPError(url, code, "x", msg, io.BytesIO(body))

        if url.startswith("https://"):
            if self.public == "unauthorized":
                raise err(401, json.dumps({"error": "Unauthorized"}).encode())
            if self.public == "refused-json":
                raise err(403, json.dumps({"ready": False, "error": "tenant_registration_or_identity_unverified"}).encode())
            raise AssertionError(url)
        if url == "http://127.0.0.1:%s/api/auth/tenant-ready" % PORT:
            code, body = self.local
            if code != 200:
                raise err(code, json.dumps(body).encode())
            return Resp(json.dumps(body).encode())
        raise AssertionError(url)


def verify_with(box, env=ENV, state=None):
    with mock.patch.object(urllib.request.OpenerDirector, "open",
                           lambda self, request, data=None, timeout=None: box.open(self, request, data, timeout)):
        return V.verify(state or {"companyId": "fixture"}, env)


class TenantReadiness401(unittest.TestCase):
    def test_public_401_asks_loopback_and_passes_exact_identity(self):
        box = Box()
        receipt = verify_with(box)
        self.assertEqual((receipt["ready"], receipt["missing"]), (True, []), receipt)
        self.assertEqual(receipt["probe"], "loopback")
        self.assertEqual(len(box.calls), 2)

    def test_loopback_refusal_still_fails_with_receiver_names(self):
        receipt = verify_with(Box(local=(401, {"error": "Unauthorized"})))
        self.assertFalse(receipt["ready"])
        # CANARY R5 (G10): a loopback 401 now names the stale-live-token cause
        # (see canary-r5-g10-cc-mac-cause.test.py); still fail-closed.
        self.assertTrue(any("token mismatch" in m for m in receipt["missing"]), receipt)

    def test_loopback_missing_context_still_fails(self):
        body = dict(READY, ready=False, missing=["persona_company_context_or_catalog"])
        receipt = verify_with(Box(local=(503, body)))
        self.assertFalse(receipt["ready"])
        self.assertTrue(any("persona_company_context_or_catalog" in m for m in receipt["missing"]), receipt)

    def test_public_json_refusal_403_never_falls_back(self):
        box = Box(public="refused-json")
        receipt = verify_with(box)
        self.assertFalse(receipt["ready"])
        self.assertEqual(len(box.calls), 1)
        self.assertTrue(any("tenant_registration_or_identity_unverified" in m for m in receipt["missing"]), receipt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
