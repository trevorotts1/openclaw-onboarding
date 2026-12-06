#!/usr/bin/env python3
"""The ten-department move must not leave OpenClaw agent workspaces "repointed".

OpenClaw 2026.12.x keeps each workspace's saved records (state/openclaw.sqlite,
workspace_path_aliases) under the real path the workspace had when it was set
up. Moving departments/<name> to departments/<group>/<name> and leaving a link
makes those records point at a path that now resolves somewhere else, and the
department agent refuses messages until doctor rebinds them. These cases drive
the real migrate() with a fake state database and fake rebind commands:

* a working rebind leaves 0 repointed workspaces and the run succeeds;
* a blocked rebind is non-success (exit 6, workspaceRebindPending) with the
  path named;
* a rebind that exits 0 but leaves records repointed is still non-success;
* no rebind command, records repointed: non-success, never "moved";
* no records for the tree, or an OpenClaw build without the tables: no rebind;
* a tree moved before this fix is found by --check and rebound by --apply.
"""
import importlib.util
import json
import os
import pathlib
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPT = str(HERE / "migrate-departments-to-ten.py")


def _load_migrate():
    spec = importlib.util.spec_from_file_location("migrate_departments_to_ten_rebind", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migrate = _load_migrate()

# What the fake `doctor --fix --force` does: every record whose path now resolves
# somewhere else follows it (database rows only), the same rule as the real one.
REBIND_PY = r'''
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for a, w in c.execute("select alias_path, workspace_path from workspace_path_aliases").fetchall():
    t = os.path.realpath(a)
    if os.path.exists(a) and t != w:
        c.execute("update workspace_path_aliases set workspace_path=? where alias_path=?", (t, a))
c.commit()
print("WORKSPACE_REBIND repointed=0 result=rebound")
'''


class WorkspaceRebind(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.ocroot = self.base / ".openclaw"
        self.root = self.ocroot / "workspace" / "departments"
        for name in ("marketing", "video"):
            (self.root / name / "roles").mkdir(parents=True)
            (self.root / name / "roles" / "lead.md").write_text("%s\n" % name, encoding="utf-8")
        self.db = self.ocroot / "state" / "openclaw.sqlite"
        self.db.parent.mkdir(parents=True)
        self._make_db(("marketing", "video"))
        self.receipt = self.base / "mig.receipt"
        self.marker = self.base / "rebind-ran"
        self.rebind_py = self.base / "rebind.py"
        self.rebind_py.write_text(REBIND_PY, encoding="utf-8")
        self.env = dict(os.environ, OC_MIGRATE_STATE_DB=str(self.db))
        self._saved = os.environ.get("OC_MIGRATE_STATE_DB")
        os.environ["OC_MIGRATE_STATE_DB"] = str(self.db)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("OC_MIGRATE_STATE_DB", None)
        else:
            os.environ["OC_MIGRATE_STATE_DB"] = self._saved
        self.tmp.cleanup()

    def _make_db(self, names, tables=True):
        con = sqlite3.connect(str(self.db))
        if tables:
            con.execute("create table workspace_path_aliases (alias_key text primary key, alias_path text, "
                        "workspace_key text, workspace_path text, updated_at_ms integer)")
            real = os.path.realpath(str(self.root))
            for name in names:
                path = os.path.join(real, name)
                con.execute("insert into workspace_path_aliases values (?,?,?,?,0)", (name, path, name, path))
        else:
            con.execute("create table unrelated (x integer)")
        con.commit()
        con.close()

    def _cmd(self, body):
        """A rebind command: a shell snippet that records that it ran, then does `body`."""
        script = self.base / "rebind.sh"
        script.write_text("#!/bin/sh\necho ran >> %s\n%s\n" % (shlex.quote(str(self.marker)), body), encoding="utf-8")
        return "sh %s" % shlex.quote(str(script))

    def _good(self):
        return self._cmd("%s %s %s" % (shlex.quote(sys.executable), shlex.quote(str(self.rebind_py)),
                                       shlex.quote(str(self.db))))

    def _run(self, rebind_cmd, apply=True):
        return subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root), "--apply" if apply else "--check",
             "--reindex-cmd", "true", "--embedding-health-cmd", "true", "--receipt", str(self.receipt)]
            + (["--rebind-cmd", rebind_cmd] if rebind_cmd else []),
            capture_output=True, text=True, env=self.env)

    def _receipt(self):
        return json.loads(self.receipt.read_text(encoding="utf-8"))

    def test_a_migration_plus_rebind_leaves_zero_repointed(self):
        out = self._run(self._good())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((self.root / "marketing").is_symlink())
        self.assertEqual(migrate.repointed_workspaces(self.root), ([], []))
        receipt = self._receipt()
        self.assertTrue(receipt["ok"])
        self.assertIs(receipt["workspaceRebindPending"], False)
        block = receipt["workspaceRebind"]
        self.assertTrue(block["needed"])
        self.assertEqual(block["returnCode"], 0)
        self.assertEqual(len(block["before"]), 2)
        self.assertEqual(block["after"], [])
        self.assertEqual(self.marker.read_text().count("ran"), 1, "the rebind runs exactly once")

    def test_b_blocked_rebind_is_non_success_and_names_the_path(self):
        alias = os.path.join(os.path.realpath(str(self.root)), "marketing")
        cmd = self._cmd("echo 'BLOCKED %s -> %s/marketing-growth/marketing: saved records already belong to the "
                        "destination'; echo 'WORKSPACE_REBIND repointed=2 ready=1 blocked=1 result=blocked'; exit 78"
                        % (alias, os.path.realpath(str(self.root))))
        out = self._run(cmd)
        self.assertEqual(out.returncode, 6, out.stdout + out.stderr)
        self.assertIn("OpenClaw workspace rebind PENDING (rebind command exited 78)", out.stderr)
        self.assertIn("workspace still repointed: %s" % alias, out.stderr)
        self.assertIn("rebind: BLOCKED %s" % alias, out.stderr)
        self.assertNotIn("receipt", out.stdout, "a pending rebind must never print the plain 'moved' success line")
        receipt = self._receipt()
        self.assertFalse(receipt["ok"])
        self.assertIs(receipt["workspaceRebindPending"], True)
        self.assertEqual(receipt["workspaceRebind"]["returnCode"], 78)
        self.assertIn(alias, receipt["workspaceRebind"]["after"])

    def test_c_rebind_that_claims_success_but_changes_nothing_is_pending(self):
        out = self._run(self._cmd("exit 0"))
        self.assertEqual(out.returncode, 6, out.stdout + out.stderr)
        receipt = self._receipt()
        self.assertIs(receipt["workspaceRebindPending"], True)
        self.assertIn("exited 0 but 2 record(s) are still repointed", receipt["workspaceRebind"]["reason"])

    def test_d_no_rebind_command_is_pending_never_success(self):
        out = self._run(None)
        self.assertEqual(out.returncode, 6, out.stdout + out.stderr)
        self.assertIn("no rebind command was given", out.stderr)
        self.assertIs(self._receipt()["workspaceRebindPending"], True)

    def test_e_no_records_for_the_tree_runs_no_rebind(self):
        self.db.unlink()
        self._make_db(())
        out = self._run(self._good())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(self.marker.exists(), "nothing repointed: the gateway must not be stopped for nothing")
        self.assertIs(self._receipt()["workspaceRebindPending"], False)

    def test_f_openclaw_without_workspace_tables_runs_no_rebind(self):
        self.db.unlink()
        self._make_db((), tables=False)
        out = self._run(self._good())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertFalse(self.marker.exists())

    def test_g_tree_moved_before_this_fix_is_found_and_rebound(self):
        self.assertEqual(self._run(None).returncode, 6)
        self.receipt.unlink()          # the old migration wrote no rebind fields
        check = self._run(None, apply=False)
        self.assertEqual(check.returncode, 6, check.stdout + check.stderr)
        self.assertIn("workspace rebind pending", check.stdout)
        out = self._run(self._good())
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(migrate.repointed_workspaces(self.root), ([], []))
        self.assertEqual(self._run(None, apply=False).returncode, 0)

    def test_h_receipt_pending_keeps_check_mode_pending(self):
        self.assertEqual(self._run(self._cmd("exit 1")).returncode, 6)
        self.assertEqual(self._run(None, apply=False).returncode, 6)

    def test_i_default_never_kills_the_rebind_from_outside(self):
        # The rebind stops the gateway and self-heal and has no signal trap: an
        # outer kill mid-window would leave the box dark. Default = no deadline.
        self.assertEqual(self._run(None).returncode, 6)     # folders moved, records repointed
        seen = []
        real_run = subprocess.run

        def spy(*args, **kwargs):
            seen.append(kwargs.get("timeout", "absent"))
            return real_run(*args, **kwargs)

        subprocess.run = spy
        try:
            migrate.rebind_workspaces(self.root, self._cmd("exit 0"))            # rebinds nothing: both run
            migrate.rebind_workspaces(self.root, self._cmd("exit 0"), timeout=7)
        finally:
            subprocess.run = real_run
        self.assertEqual(seen, [None, 7])
        self.assertEqual(migrate.DEFAULT_REBIND_TIMEOUT_SECONDS, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
