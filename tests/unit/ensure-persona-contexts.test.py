#!/usr/bin/env python3
"""R16: ensure_persona_contexts writes the key once, verifies, never overwrites a valid value, fails loud when undeterminable."""
import json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import ensure_persona_contexts as E
from service_env import read_env


def box(td, cfg_id="co-1", with_catalog=True, ws_ids=("co-1",), cfg_extra=None):
    td = Path(td); app = td / "app"; oc = td / "oc"; app.mkdir(); (oc / "workspace/data/coaching-personas").mkdir(parents=True)
    root = oc / "workspace/zero-human-company/acme"; root.mkdir(parents=True)
    cfg = {"slug": "acme", **({"companyId": cfg_id} if cfg_id else {}), **(cfg_extra or {})}  # cfg_id=None: an id-less config
    (root / "company-config.json").write_text(json.dumps(cfg))
    if with_catalog:
        (oc / "workspace/data/coaching-personas/persona-categories.json").write_text("{}")
    (app / ".env.local").write_text("MC_API_TOKEN='x'\nZERO_HUMAN_COMPANY_DIR='%s'\n" % root)
    con = sqlite3.connect(app / "mission-control.db"); con.execute("create table workspaces(id,company_id)")
    for n, w in enumerate(ws_ids): con.execute("insert into workspaces values(?,?)", (n, w))
    con.commit(); con.close()
    return app, oc


class T(unittest.TestCase):
    def test_write_verify_idempotent_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td)
            self.assertEqual(E.run(app, oc, True)[0], 3)           # missing -> fails loudly
            rc, _ = E.run(app, oc); self.assertEqual(rc, 0)
            v = json.loads(read_env(app / ".env.local")["MC_PERSONA_COMPANY_CONTEXTS_JSON"])
            self.assertEqual(v["co-1"]["companySlug"], "acme")
            self.assertEqual(read_env(app / ".env.local")["MC_API_TOKEN"], "x")
            before = (app / ".env.local").read_text()
            self.assertEqual(E.run(app, oc)[0], 0); self.assertEqual(before, (app / ".env.local").read_text())
            self.assertEqual(E.run(app, oc, True)[0], 0)
    def test_mismatched_config_id_refused(self):
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td, cfg_id="other")
            rc, _ = E.run(app, oc); self.assertEqual(rc, 3)
            self.assertNotIn("MC_PERSONA_COMPANY_CONTEXTS_JSON", read_env(app / ".env.local"))
    def test_command_center_rule_idless_config_valid_conflicting_ids_invalid(self):
        # Same rule as the Command Center's personaCompanyContext(): every id field must equal the key; no id fields is fine.
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td, cfg_id=None)
            self.assertEqual(E.run(app, oc)[0], 0)
            v = json.loads(read_env(app / ".env.local")["MC_PERSONA_COMPANY_CONTEXTS_JSON"])
            self.assertTrue(E._valid(v["co-1"], "co-1"))
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td, cfg_id="co-1", cfg_extra={"company_id": "co-2"})   # two ids that disagree: the CC rejects it
            self.assertEqual(E.run(app, oc)[0], 3)
            self.assertNotIn("MC_PERSONA_COMPANY_CONTEXTS_JSON", read_env(app / ".env.local"))
    def test_two_company_ids_one_folder_writes_the_match_and_never_edits_the_config(self):
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td, ws_ids=("co-1", "default"))
            conf = oc / "workspace/zero-human-company/acme/company-config.json"; before = conf.read_text()
            rc, msg = E.run(app, oc)
            self.assertEqual(rc, 3); self.assertIn("never add a second id", msg)   # the other id is reported, loudly
            v = json.loads(read_env(app / ".env.local")["MC_PERSONA_COMPANY_CONTEXTS_JSON"])
            self.assertEqual(list(v), ["co-1"])                                     # the matching id was still healed
            self.assertEqual(conf.read_text(), before)                              # the config gained no second id
    def test_missing_catalog_refused(self):
        with tempfile.TemporaryDirectory() as td:
            app, oc = box(td, with_catalog=False)
            self.assertEqual(E.run(app, oc)[0], 3)


def _isolated(home):
    """Env for a synthetic box whose platform root is <home>/.openclaw only."""
    keep = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
    return mock.patch.dict(os.environ, dict(keep, HOME=str(home)), clear=True)


class PersonaConfigPlacement(unittest.TestCase):
    """N6: the personas step puts the canonical company-config.json at the path
    the persona picker reads when exactly one valid config exists elsewhere."""

    def _box(self, td, ws_copy=True, env_root=True):
        td = Path(td); home = td / "home"; oc = home / ".openclaw"; ws = oc / "workspace"
        app = td / "app"; company = ws / "zero-human-company" / "acme"
        (ws / "data/coaching-personas").mkdir(parents=True)
        company.mkdir(parents=True)
        (ws / "data/coaching-personas/persona-categories.json").write_text("{}")
        if ws_copy:
            (ws / "company-config.json").write_text(json.dumps(
                {"schema_version": "2.0", "companyId": "co-1", "companySlug": "acme"}))
        app.mkdir()
        line = "MC_API_TOKEN='x'\n"
        if env_root:
            line += "ZERO_HUMAN_COMPANY_DIR='%s'\n" % company
        (app / ".env.local").write_text(line)
        con = sqlite3.connect(app / "mission-control.db"); con.execute("create table workspaces(id,company_id)")
        con.execute("insert into workspaces values(1,'co-1')"); con.commit(); con.close()
        return home, oc, app, ws, company

    def _probe(self):
        import persona_grounding_health_probe as P
        return P.run_probe()

    def test_workspace_root_only_config_is_placed_and_probe_clears(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td)
            with _isolated(home):
                before = self._probe()
                self.assertTrue(before["grounding"]["degraded"], before)
                rc, msg = E.run(app, oc)
                self.assertEqual(rc, 0, msg)
                canon = company / "company-config.json"
                self.assertTrue(canon.is_file(), msg)
                self.assertEqual(canon.read_bytes(), (ws / "company-config.json").read_bytes())
                self.assertIn("placed canonical company-config copy at %s from %s"
                              % (canon, ws / "company-config.json"), msg)
                after = self._probe()
                self.assertFalse(after["grounding"]["degraded"], after)
                self.assertTrue(after["grounding"]["layers"]["company_config_present"])

    def test_two_different_configs_refuse_and_are_named(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td)
            other = ws / "data" / "company-config.json"
            other.write_text(json.dumps({"schema_version": "2.0", "companyId": "co-1",
                                         "companySlug": "acme", "name": "Other Copy"}))
            with _isolated(home):
                rc, msg = E.run(app, oc)
                self.assertEqual(rc, 3, msg)
                self.assertIn("refusing", msg)
                self.assertIn(str(ws / "company-config.json"), msg)
                self.assertIn(str(other), msg)
                self.assertFalse((company / "company-config.json").exists())
                self.assertNotIn("MC_PERSONA_COMPANY_CONTEXTS_JSON", read_env(app / ".env.local"))

    def test_identical_copies_are_one_config_and_get_placed(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td)
            (ws / "data" / "company-config.json").write_bytes((ws / "company-config.json").read_bytes())
            with _isolated(home):
                rc, msg = E.run(app, oc)
                self.assertEqual(rc, 0, msg)
                self.assertTrue((company / "company-config.json").is_file(), msg)
                self.assertIn("placed canonical company-config copy", msg)

    def test_no_copy_keeps_existing_not_found_refusal(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td, ws_copy=False)
            with _isolated(home):
                rc, msg = E.run(app, oc)
                self.assertEqual(rc, 3, msg)
                self.assertIn("company config not found", msg)
                self.assertIn("zero-human-company/acme/company-config.json", msg)
                self.assertFalse((company / "company-config.json").exists())
                self.assertNotIn("MC_PERSONA_COMPANY_CONTEXTS_JSON", read_env(app / ".env.local"))

    def test_existing_canonical_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td)
            canon = company / "company-config.json"
            canon.write_text(json.dumps({"schema_version": "2.0", "companyId": "co-1",
                                         "companySlug": "acme", "keep": "canonical"}))
            before = canon.read_bytes()
            with _isolated(home):
                rc, msg = E.run(app, oc)
                self.assertEqual(rc, 0, msg)
                self.assertEqual(canon.read_bytes(), before)
                self.assertNotIn("placed canonical", msg)

    def test_check_mode_places_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc, app, ws, company = self._box(td)
            with _isolated(home):
                self.assertEqual(E.run(app, oc, True)[0], 3)
                self.assertFalse((company / "company-config.json").exists())
                self.assertEqual(E.run(app, oc)[0], 0)
                self.assertTrue((company / "company-config.json").is_file())

if __name__ == "__main__":
    unittest.main()
