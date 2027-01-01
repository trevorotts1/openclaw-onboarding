#!/usr/bin/env python3
"""workspace rebind: retired agent workspaces are not pending or blocked.

`oc-schema-migrate.py workspace-moves` and migrate-departments-to-ten.py's
repointed_workspaces count only the workspace of an agent listed in
openclaw.json (entries / legacy list `workspace`). Every other saved alias row
is RETIRED: doctor only rebinds configured agents' workspaces, so such rows
never block a rebind and never make the departments check exit 6.

Also: the migration rebind receipt keeps the full rebind command output.

Run: python3 tests/unit/oc-schema-migrate-retired-u10.test.py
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

_HERE = pathlib.Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent.parent
MIGRATOR = str(_REPO_ROOT / "scripts" / "oc-schema-migrate.py")
MIGRATE = str(_REPO_ROOT / "23-ai-workforce-blueprint" / "scripts" / "migrate-departments-to-ten.py")

_spec = importlib.util.spec_from_file_location("migrate_departments_to_ten_retired", MIGRATE)
migrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate)


def _db(path, aliases, owned=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("create table workspace_path_aliases (alias_key text primary key, alias_path text, "
                "workspace_key text, workspace_path text, updated_at_ms integer)")
    con.execute("create table workspace_setup_state (workspace_key text primary key, workspace_path text, version integer)")
    for i, (alias, stored) in enumerate(aliases):
        con.execute("insert into workspace_path_aliases values (?,?,?,?,0)", (str(i), alias, str(i), stored))
    for i, ws in enumerate(owned):
        con.execute("insert into workspace_setup_state values (?,?,1)", ("o%d" % i, ws))
    con.commit()
    con.close()


class TestWorkspaceMovesRetiresUnconfigured(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.base = pathlib.Path(os.path.realpath(self.t))
        self.oc = self.base / ".openclaw"
        self.dept = self.oc / "workspace" / "departments"
        self.db = self.oc / "state" / "openclaw.sqlite"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.t, ignore_errors=True)

    def _move(self, old_name, new_rel):
        new = self.dept / new_rel
        new.mkdir(parents=True, exist_ok=True)
        link = self.dept / old_name
        os.symlink(new_rel, link)
        return link, os.path.realpath(str(new))

    def _cfg(self, workspaces):
        self.oc.mkdir(parents=True, exist_ok=True)
        (self.oc / "openclaw.json").write_text(json.dumps(
            {"agents": {"entries": {("dept-" + str(i)): {"workspace": w} for i, w in enumerate(workspaces)}}}))

    def _run(self, *extra, config=None):
        env = dict(os.environ)
        env.pop("OC_OPENCLAW_CONFIG", None)
        if config:
            env["OC_OPENCLAW_CONFIG"] = str(config)
        return subprocess.run([sys.executable, MIGRATOR, "workspace-moves", str(self.db), *extra],
                              capture_output=True, text=True, env=env)

    def test_retired_alias_is_reported_retired_not_blocked(self):
        link, new = self._move("billing", "finance-legal/billing-finance")
        # stale pre-rename record: its stored path no longer exists -> previously BLOCKED
        _db(self.db, [(str(link), str(self.dept / "finance-legal" / "billing"))])
        self._cfg([str(self.dept / "leadership-planning")])
        out = self._run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("RETIRED %s ->" % link, out.stdout)
        self.assertIn("WORKSPACE_MOVES repointed=0 ready=0 blocked=0", out.stdout)
        self.assertNotIn("BLOCKED", out.stdout)

    def test_retired_alias_over_destination_state_does_not_block(self):
        link, new = self._move("funnels", "technology-automation/funnels")
        _db(self.db, [(str(link), str(link))], owned=[new])
        self._cfg([str(self.dept / "leadership-planning")])
        out = self._run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("RETIRED", out.stdout)
        self.assertIn("repointed=0 ready=0 blocked=0", out.stdout)

    def test_nested_retired_role_workspace_is_retired_not_blocked(self):
        old_dept = self.dept / "old-dept"
        new_dept = self.dept / "group-a" / "new-dept"
        (new_dept / "healer").mkdir(parents=True)
        os.symlink("group-a/new-dept", old_dept)
        alias = str(old_dept / "healer")
        _db(self.db, [(alias, alias)])
        self._cfg([str(new_dept)])
        out = self._run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("RETIRED %s ->" % alias, out.stdout)
        self.assertNotIn("BLOCKED", out.stdout)

    def test_configured_agent_workspace_is_still_a_move_and_still_blocks(self):
        link, new = self._move("marketing", "marketing-growth/marketing")
        _db(self.db, [(str(link), str(link))], owned=[new])
        self._cfg([new])
        out = self._run()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("BLOCKED %s ->" % link, out.stdout)
        self.assertIn("repointed=1 ready=0 blocked=1", out.stdout)

    def test_configured_agent_workspace_ready_move(self):
        link, new = self._move("marketing", "marketing-growth/marketing")
        _db(self.db, [(str(link), str(link))])
        self._cfg([new])
        out = self._run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MOVE %s ->" % link, out.stdout)
        self.assertIn("repointed=1 ready=1 blocked=0", out.stdout)

    def test_without_a_config_every_record_is_judged_as_before(self):
        link, new = self._move("marketing", "marketing-growth/marketing")
        _db(self.db, [(str(link), str(link))])
        out = self._run()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MOVE %s ->" % link, out.stdout)


class TestMigrateRepointedWorkspacesRetires(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.base = pathlib.Path(os.path.realpath(self.t))
        self.oc = self.base / ".openclaw"
        self.root = self.oc / "workspace" / "departments"
        for name in ("marketing", "retired-dept"):
            (self.root / name).mkdir(parents=True)
            (self.root / name / "roles").mkdir()
            (self.root / name / "roles" / "lead.md").write_text("x\n")
        self.db = self.oc / "state" / "openclaw.sqlite"
        real = os.path.realpath(str(self.root))
        _db(self.db, [(os.path.join(real, "marketing"), os.path.join(real, "marketing")),
                      (os.path.join(real, "retired-dept"), os.path.join(real, "retired-dept"))])
        self._saved = os.environ.get("OC_MIGRATE_STATE_DB")
        os.environ["OC_MIGRATE_STATE_DB"] = str(self.db)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("OC_MIGRATE_STATE_DB", None)
        else:
            os.environ["OC_MIGRATE_STATE_DB"] = self._saved
        import shutil
        shutil.rmtree(self.t, ignore_errors=True)

    def _migrate_folder(self, name, group):
        dest = self.root / group / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(self.root / name, dest)
        os.symlink("%s/%s" % (group, name), self.root / name)
        return os.path.realpath(str(dest))

    def test_only_configured_workspace_is_repointed(self):
        new_marketing = self._migrate_folder("marketing", "marketing-growth")
        self._migrate_folder("retired-dept", "group-a")
        (self.oc / "openclaw.json").write_text(json.dumps(
            {"agents": {"entries": {"dept-marketing-growth": {"workspace": new_marketing}}}}))
        repointed, undetermined = migrate.repointed_workspaces(self.root)
        self.assertEqual(undetermined, [])
        self.assertEqual([r["alias"] for r in repointed], [os.path.join(os.path.realpath(str(self.root)), "marketing")])

    def test_retired_only_tree_is_not_pending(self):
        self._migrate_folder("retired-dept", "group-a")
        (self.oc / "openclaw.json").write_text(json.dumps(
            {"agents": {"entries": {"dept-leadership-planning": {"workspace": str(self.root / "elsewhere")}}}}))
        repointed, undetermined = migrate.repointed_workspaces(self.root)
        self.assertEqual(repointed, [])
        self.assertEqual(undetermined, [])

    def test_rebind_receipt_keeps_full_output(self):
        # the migration rebind receipt keeps every output line, not only keyword lines
        script = self.base / "rebind.sh"
        script.write_text("#!/bin/sh\n"
                          "echo 'Doctor step: Gateway config (12s)'\n"
                          "echo 'some detailed doctor line that is not a keyword'\n"
                          "echo 'WORKSPACE_REBIND repointed=0 result=rebound'\nexit 0\n")
        cmd = "sh %s" % shlex.quote(str(script))
        self._migrate_folder("marketing", "marketing-growth")
        (self.oc / "openclaw.json").write_text(json.dumps(
            {"agents": {"entries": {"dept-marketing-growth": {
                "workspace": os.path.realpath(str(self.root / "marketing-growth" / "marketing"))}}}}))
        # rebind cmd above does not touch the DB; only output capture is under test
        block = migrate.rebind_workspaces(self.root, cmd, timeout=30)
        self.assertIn("Doctor step: Gateway config (12s)", block["output"])
        self.assertIn("some detailed doctor line that is not a keyword", block["output"])
        self.assertIn("WORKSPACE_REBIND repointed=0 result=rebound", block["output"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
