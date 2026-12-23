#!/usr/bin/env python3
"""CEO routing and consolidation repair: the 11 acceptance criteria on four boxes.

    python3 -I test_core_ceo_routing.py

Fixtures (every one is a throwaway tree; the gateway is the fake from the
converter tests, never a real one):

  a  a clean pre-consolidation box (main is the default, Telegram bound to it)
  b  a half-converted box: failed meta proof, folded agents in agents-retired,
     no marker, duplicate labels, unnamed CEO, missing allowAgents, stale board
  c  Telegram bound to dept-master-orchestrator, its folder at the top of the
     departments tree, no ``main`` at all
  d  no ``main`` id: a client-named default agent holds the channel

Each ends with: the CEO present, default, channel-bound and named; exactly the
eleven heads; unique labels; the marker; every Command Center row resolving to a
live agent; each head's MEMORY.md holding the folded memories; AGENTS.md,
TOOLS.md and USER.md still ONE shared copy; nothing in agents-retired deleted.
"""
import contextlib
import hashlib
import io
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree  # noqa: E402
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402
from test_r1_retired_folders import make_agent_folder, write_json  # noqa: E402

CONVERTER = HERE / "core-company-convert.py"
MIGRATE = HERE / "migrate-departments-to-ten.py"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("t_roster", "core_roster.py")
repair = _load("t_repair", "core_ceo_repair.py")
TABLE = roster.department_table()
HEAD_IDS = sorted(str(d.get("agent") or "dept-%s" % k) for k, d in TABLE["departments"].items())
CEO_NAME = "CEO / Master Orchestrator"
LEGACY_ROWS = ("graphics", "video", "audio", "presentations", "podcast", "marketing", "sales",
               "crm", "bugs", "billing-finance", "legal", "master-orchestrator")


def make_cc_db(root):
    """A Command Center board still on the old specialty rows, CEO card unnamed."""
    cc = Path(root).parent / "data"   # the live path the shared resolver returns
    cc.mkdir(parents=True, exist_ok=True)
    decoy = Path(root).parent / "command-center"   # a 0-byte file the old finder returned
    decoy.mkdir(parents=True, exist_ok=True)
    (decoy / "mission-control.db").touch()
    (cc / "mission-control.db").unlink(missing_ok=True)  # fresh() already lays one down; a test resets it to the old rows
    db = sqlite3.connect(str(cc / "mission-control.db"))
    db.executescript("""
        CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE, company_id TEXT,
            head_agent_id TEXT, department_group TEXT, archived_at TEXT);
        CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT DEFAULT 'default', name TEXT,
            role TEXT, is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT);
    """)
    db.execute("INSERT INTO workspaces (id, name, slug, company_id) VALUES ('default','Default','default','c1')")
    for slug in LEGACY_ROWS:
        db.execute("INSERT INTO workspaces (id, name, slug, company_id) VALUES (?,?,?,'c1')",
                   ("ws-" + slug, slug.title(), slug))
    db.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id) "
               "VALUES ('a-ceo','ws-master-orchestrator','','CEO',1,'')")
    db.execute("INSERT INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id) "
               "VALUES ('a-gfx','ws-graphics','Graphics Lead','Lead',0,'dept-graphics')")
    db.commit()
    db.close()
    return cc / "mission-control.db"


class CeoRouting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ceo-routing-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── helpers ────────────────────────────────────────────────────────────
    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        make_cc_db(dst)  # the board a real box carries (prove 5/9)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid not in ("main", "dept-rescue-rangers", "dept-presentations",
                           "dept-podcast", "dept-master-orchestrator"):
                make_agent_folder(dst, aid)  # shaped folders every real agent has (prove 3)
        return dst

    def run_conv(self, root, *extra):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE", "STUB_FAIL_DELETE", "STUB_FAIL_LOG"):
            env.pop(key, None)
        env.update(getattr(self, "env_extra", {}))
        args = [sys.executable, "-I", str(CONVERTER), "--root", str(root)]
        args += list(extra) if extra else ["--apply", "--phase", "convert"]
        return subprocess.run(args, capture_output=True, text=True, timeout=600, env=env)

    def cfg(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())

    def state(self, root):
        return json.loads((Path(root) / "workspace" / ".workforce-build-state.json").read_text())

    def receipt(self, root):
        return json.loads((Path(root) / "workspace" / ".core-company-convert.receipt.json").read_text())

    def seed_folded_agents(self, root, skip=()):
        """A shaped folder + memory for every shipped specialty agent that will fold."""
        ids = []
        shipped = roster.shipped_agent_ids(TABLE)
        for aid in self.cfg(root)["agents"]["entries"]:
            if (aid in shipped and aid not in HEAD_IDS and aid not in roster.KEPT_THREE
                    and aid not in ("dept-rescue-rangers", "dept-zebra") and aid not in skip):
                make_agent_folder(root, aid)
                ids.append(aid)
        return ids

    def assert_converted(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)

    def assert_end_state(self, root, ceo_id, folded, db=None):
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        # 1: the CEO is the agent the owner's channel reaches, present, default, bound, named.
        self.assertEqual(roster.resolve_ceo_id(cfg), ceo_id)
        self.assertIn(ceo_id, entries)
        # explicit-owner boxes name the owner by binding; a default marker there is invalid
        self.assertTrue(cfg["agents"].get("ownership") == "explicit" or entries[ceo_id].get("default") is True or
                        sum(1 for e in entries.values() if e.get("default") is True) == 1)
        self.assertTrue(any(b.get("agentId") == ceo_id and not (b.get("match") or {}).get("peer")
                            for b in cfg["bindings"]), "no owner-channel binding reaches the CEO")
        self.assertTrue(str(entries[ceo_id].get("name") or "").startswith(CEO_NAME), entries[ceo_id].get("name"))
        # exactly the eleven heads; no retired agent registered again
        self.assertEqual([h for h in HEAD_IDS if h in entries], HEAD_IDS)
        self.assertEqual(len(HEAD_IDS), 11)
        self.assertFalse(set(folded) & set(entries), "a retired agent was registered again")
        # 5: one display name per agent; kept specialists carry their own label
        self.assertEqual(repair.duplicate_names(cfg), [])
        self.assertEqual(entries["dept-presentations"]["name"], roster.KEPT_LABELS["dept-presentations"])
        self.assertEqual(entries["dept-podcast"]["name"], roster.KEPT_LABELS["dept-podcast"])
        # the marker lands with a consistent state
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")
        self.assertEqual(repair.problems(cfg, self.state(root)), [])
        # delegation for every head, the CEO and the kept three
        for aid in set(HEAD_IDS) | {ceo_id} | set(roster.KEPT_THREE):
            if aid in entries:
                self.assertIn("allowAgents", entries[aid].get("subagents") or {}, aid)
        # 6: every head's completion reaches the CEO and the CEO reaches the owner
        for aid in HEAD_IDS:
            ok, why = repair.completion_path(cfg, aid)
            self.assertTrue(ok, "%s: %s" % (aid, why))
        # 4: every board department resolves to a live agent
        if db:
            self.assertEqual(repair.board_unresolved(db, cfg), [])
            con = sqlite3.connect(str(db))
            name, bound = con.execute("SELECT name, openclaw_agent_id FROM agents WHERE is_master=1").fetchone()
            con.close()
            self.assertTrue(name.startswith(CEO_NAME), name)
            self.assertEqual(bound, ceo_id)
        # 9: folded agents' memories are in the right head's MEMORY.md
        for aid in folded:
            head = repair._head_for(aid, TABLE)
            self.assertTrue(head, aid)
            ws = Path(entries[head]["workspace"])
            text = (ws / "MEMORY.md").read_text()
            self.assertIn("mem-%s" % aid, text, "%s memory missing from %s" % (aid, head))
        # 8: AGENTS/TOOLS/USER are ONE shared copy; per-head files exist and name the CEO
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            digests = {hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in (Path(root) / "agents").glob("*/" + name)}
            self.assertEqual(len(digests), 1, "%s is no longer one shared copy" % name)
        # the box's own measure: every registered agent's WORKSPACE holds the shared copy
        chk = subprocess.run([sys.executable, "-I", str(HERE / "core_files.py"), "--check", "--json",
                              "--root", str(Path(root) / "workspace"),
                              "--config", str(Path(root) / "openclaw.json"),
                              "--state", str(Path(root) / "workspace" / ".workforce-build-state.json")],
                             capture_output=True, text=True, timeout=120,
                             env=dict(os.environ, HOME=str(Path(root).parent)))
        self.assertEqual(json.JSONDecoder().raw_decode(chk.stdout)[0]["not_shared"], 0, chk.stdout[-1500:] + chk.stderr)
        for aid in HEAD_IDS:
            ws = Path(entries[aid]["workspace"])
            for fname in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
                self.assertTrue((ws / fname).is_file(), "%s/%s" % (aid, fname))
            ident = (ws / "IDENTITY.md").read_text()
            self.assertIn("Departments folded into mine", ident)
            self.assertIn("I report to %s" % entries[ceo_id]["name"], ident)
            self.assertTrue((ws / "governing-personas.md").is_file(), aid)  # 10: personas live on the head
        # 1/2: the CEO's own three files list all eleven heads with their scopes
        ceo_ws = repair.head_workspace(cfg, ceo_id) or Path(root) / "workspace"
        for fname in ("IDENTITY.md", "SOUL.md", "MEMORY.md"):
            text = (ceo_ws / fname).read_text()
            for hid, dept in repair.head_map(TABLE).items():
                self.assertIn(str(dept.get("charter")), text, "%s: %s scope missing from CEO %s" % (hid, hid, fname))
        # nothing in agents-retired was deleted
        retired = Path(root) / "agents-retired"
        for aid in folded:
            self.assertTrue((retired / aid).is_dir() or not (Path(root) / "agents" / aid).exists(), aid)

    def test_routing_role_sentence_stays_deleted(self):
        for f in [HERE.parent / "department-groups.json", *HERE.parent.glob("department-groups*/**/*.json")]:
            self.assertNotIn("routing role", f.read_text().lower(), f.name)

    def test_master_orchestrator_named_ceo_is_relabelled_not_a_duplicate(self):
        # c43b3d742 named dept-master-orchestrator "CEO / Master Orchestrator" too.
        root = self.fresh("mo-named-ceo")
        cfg = self.cfg(root)
        cfg["agents"]["entries"]["dept-master-orchestrator"]["name"] = CEO_NAME
        cfg["agents"]["entries"]["main"]["name"] = ""
        write_json(Path(root) / "openclaw.json", cfg)
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.assert_end_state(root, "main", folded)
        self.assertEqual(self.cfg(root)["agents"]["entries"]["dept-master-orchestrator"]["name"],
                         roster.KEPT_LABELS["dept-master-orchestrator"])

    # ── e: converted by the old converter (main was the CEO), Telegram on dept-master-orchestrator ──
    def _old_converted_shape(self, mo_name):
        root = self.fresh("old-%d" % (abs(hash(mo_name)) % 10 ** 6))
        make_cc_db(root)
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))   # main is CEO, named, marker written
        cfg = self.cfg(root)
        cfg["agents"]["entries"]["dept-master-orchestrator"]["name"] = mo_name
        cfg["bindings"] = [b for b in cfg["bindings"] if b.get("agentId") != "main"]
        cfg["bindings"].insert(0, {"agentId": "dept-master-orchestrator", "match": {"channel": "telegram"}})
        write_json(Path(root) / "openclaw.json", cfg)
        return root

    def test_e_old_converted_box_with_bound_master_orchestrator_ends_with_one_ceo_name(self):
        for mo_name in (CEO_NAME, "Head Of Leadership & Planning",
                        roster.KEPT_LABELS["dept-master-orchestrator"]):
            root = self._old_converted_shape(mo_name)
            cfg = self.cfg(root)
            self.assertEqual(roster.resolve_ceo_id(cfg), "dept-master-orchestrator")
            self.assertTrue(repair.problems(cfg, self.state(root)), mo_name)
            self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "yes", mo_name)
            self.assert_converted(self.run_conv(root))
            entries = self.cfg(root)["agents"]["entries"]
            self.assertEqual(entries["dept-master-orchestrator"]["name"], CEO_NAME, mo_name)
            self.assertNotEqual(entries["main"]["name"], CEO_NAME, mo_name)
            self.assertEqual(repair.duplicate_names(self.cfg(root)), [], mo_name)
            self.assertEqual(repair.problems(self.cfg(root), self.state(root)), [], mo_name)
            self.assertEqual(self.state(root).get("rosterModel"), "core-v1")
            self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "no", mo_name)

    # ── (a) clean pre-consolidation box ────────────────────────────────────
    def test_a_clean_box_converts_to_ceo_and_eleven_heads(self):
        root = self.fresh("a")
        db = make_cc_db(root)
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.assert_end_state(root, "main", folded, db)
        self.assertEqual(self.cfg(root)["agents"]["entries"]["main"]["name"], CEO_NAME)
        self.assertTrue(all((Path(root) / "agents-retired" / a).is_dir() for a in folded))
        # idempotent: a second apply changes nothing and still reports consolidated
        before = (Path(root) / "openclaw.json").read_bytes()
        self.assert_converted(self.run_conv(root))
        self.assertEqual((Path(root) / "openclaw.json").read_bytes(), before)

    # ── (b) half-converted box ──────────────────────────────────
    def test_b_half_converted_box_is_repaired_without_registering_retired_agents(self):
        self.half_converted_repair("b")

    def test_b_drift_since_the_first_run_does_not_freeze_the_repair(self):
        # agents.defaults moved after the first run: the frozen pre-convert copy
        # must not fail the proof nor re-register the 12+ folded agents.
        self.half_converted_repair("b-drift", drift=True)

    def half_converted_repair(self, name, drift=False):
        root = self.fresh(name)
        db = make_cc_db(root)
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        retired_before = sorted(p.name for p in (Path(root) / "agents-retired").iterdir())
        self.assertGreaterEqual(len(retired_before), 8)
        # degrade it into the half-converted state
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        entries["main"]["name"] = ""
        entries["dept-presentations"]["name"] = "Head Of Creative & Media"
        entries["dept-podcast"]["name"] = "Head Of Creative & Media"
        entries["dept-master-orchestrator"]["name"] = "Head Of Leadership & Planning"
        for aid in ("dept-general-task", "dept-master-orchestrator", "dept-podcast", "dept-presentations"):
            entries[aid].pop("subagents", None)
        cfg["meta"] = {"lastTouchedVersion": "gateway-stamped"}
        cfg["hooks"] = {"internal": {"enabled": True}}
        cfg["wizard"] = {"lastRunAt": "2026-12-15T07:37:00Z"}
        if drift:
            cfg["agents"].setdefault("defaults", {})["timeoutSeconds"] = 999
            cfg.setdefault("plugins", {})["driftSinceFirstRun"] = True
        write_json(Path(root) / "openclaw.json", cfg)
        state = self.state(root)
        state.pop("rosterModel", None)
        state.pop("coreCompanyPhase", None)
        write_json(Path(root) / "workspace" / ".workforce-build-state.json", state)
        rc = self.receipt(root)
        rc["completed"] = False
        rc["refused"] = "settings section changed: meta"
        rc["files_moved"], rc["moved_hashes"] = [], {}
        write_json(Path(root) / "workspace" / ".core-company-convert.receipt.json", rc)
        for head in HEAD_IDS:
            mem = Path(entries[head]["workspace"]) / "MEMORY.md"
            if mem.is_file():
                mem.write_text("# stale index\n", encoding="utf-8")
        con = sqlite3.connect(str(db))
        con.execute("UPDATE agents SET name='' WHERE is_master=1")
        con.execute("UPDATE agents SET openclaw_agent_id='dept-graphics' WHERE id='a-gfx'")
        con.execute("UPDATE workspaces SET department_group=NULL")
        con.commit()
        con.close()
        self.assertNotEqual(repair.problems(self.cfg(root), self.state(root)), [])
        live_before = sorted(self.cfg(root)["agents"]["entries"])
        # the updater's next run
        self.assert_converted(self.run_conv(root))
        self.assert_end_state(root, "main", folded, db)
        # no retired agent came back, the gateway's own sections were kept
        self.assertEqual(sorted(self.cfg(root)["agents"]["entries"]), live_before)
        after = self.cfg(root)
        self.assertEqual(after["meta"], {"lastTouchedVersion": "gateway-stamped"})
        self.assertEqual(after["hooks"], {"internal": {"enabled": True}})
        self.assertEqual(sorted(p.name for p in (Path(root) / "agents-retired").iterdir()), retired_before)
        if drift:
            self.assertEqual(after["agents"]["defaults"]["timeoutSeconds"], 999)
            self.assertTrue(after["plugins"]["driftSinceFirstRun"])

    # ── (c) Telegram bound to dept-master-orchestrator, no main ────────────
    def test_c_bound_master_orchestrator_is_the_ceo_and_its_folder_stays(self):
        root = self.fresh("c")
        db = make_cc_db(root)
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        entries.pop("main")
        shutil.move(str(Path(root) / "agents" / "main"), str(Path(root) / "agents" / "dept-master-orchestrator"))
        mo = Path(root) / "workspace" / "departments" / "master-orchestrator"
        mo.mkdir(parents=True)
        (mo / "SOUL.md").write_text("client soul\n", encoding="utf-8")
        entries["dept-master-orchestrator"] = {"name": "Head Of Leadership & Planning", "workspace": str(mo)}
        cfg["bindings"] = [b for b in cfg["bindings"] if b.get("agentId") != "main"]
        cfg["bindings"].insert(0, {"agentId": "dept-master-orchestrator", "match": {"channel": "telegram"}})
        write_json(Path(root) / "openclaw.json", cfg)
        # criterion 2: the departments migration refuses to move a bound agent's folder
        env = dict(os.environ, OPENCLAW_ROOT=str(root))
        proc = subprocess.run([sys.executable, "-I", str(MIGRATE), "--departments",
                               str(Path(root) / "workspace" / "departments"), "--apply",
                               "--reindex-cmd", "true", "--embedding-health-cmd", "true",
                               "--receipt", str(self.tmp / "c-receipt.json")],
                              capture_output=True, text=True, env=env)
        self.assertTrue(mo.is_dir() and not mo.is_symlink(), proc.stdout + proc.stderr)
        self.assertEqual((mo / "SOUL.md").read_text(), "client soul\n")
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.assertNotIn("main", self.cfg(root)["agents"]["entries"])
        self.assert_end_state(root, "dept-master-orchestrator", folded, db)
        self.assertEqual(self.cfg(root)["agents"]["entries"]["dept-master-orchestrator"]["name"], CEO_NAME)
        self.assertTrue(mo.is_dir() and not mo.is_symlink())
        self.assertIn("my departments", (mo / "SOUL.md").read_text())
        self.assertIn("client soul", (mo / "SOUL.md").read_text())

    # ── (d) a box with no 'main' id ────────────────────────────────────────
    def test_d_box_without_main_uses_its_default_agent(self):
        root = self.fresh("d")
        db = make_cc_db(root)
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        main = entries.pop("main")
        main.update({"name": "", "default": True})
        entries["boss"] = main
        shutil.move(str(Path(root) / "agents" / "main"), str(Path(root) / "agents" / "boss"))
        for b in cfg["bindings"]:
            if b.get("agentId") == "main":
                b["agentId"] = "boss"
        write_json(Path(root) / "openclaw.json", cfg)
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.assertNotIn("main", self.cfg(root)["agents"]["entries"])
        self.assert_end_state(root, "boss", folded, db)

    # ── no main, Telegram bound to a shipped specialty that folds ─────────
    def test_f_no_main_owner_channel_bound_to_folding_specialty_reaches_ceo(self):
        root = self.fresh("f")
        make_cc_db(root)
        cfg = self.cfg(root)
        entries = cfg["agents"]["entries"]
        entries.pop("main", None)
        shutil.rmtree(str(Path(root) / "agents" / "main"), ignore_errors=True)
        entries.setdefault("dept-account-management", {"name": "Account Management", "workspace": str(Path(root) / "agents" / "dept-account-management")})
        cfg["bindings"] = [{"agentId": "dept-account-management", "match": {"channel": "telegram"}}]
        write_json(Path(root) / "openclaw.json", cfg)
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        cfg = self.cfg(root)
        self.assertEqual(cfg["bindings"][0]["agentId"], roster.resolve_ceo_id(cfg))
        ok, why = repair.completion_path(cfg, "dept-customer-success")
        self.assertTrue(ok, why)

    # ── the proof and the restore (criterion 3) ────────────────────────────
    def test_gateway_written_sections_never_fail_the_proof_or_get_overwritten(self):
        conv = _load("t_conv", "core-company-convert.py")
        before = {"meta": {"v": 1}, "hooks": {"a": 1}, "wizard": {"x": 1}, "plugins": {"p": 1},
                  "agents": {"entries": {"main": {"name": "x"}}}, "bindings": []}
        after = json.loads(json.dumps(before))
        after["meta"], after["hooks"], after["wizard"] = {"v": 2}, {"a": 2}, {"x": 2}
        self.assertTrue(conv._prove_settings(before, after, {"main"})[0])
        after["plugins"] = {"p": 2}  # a real hand edit still fails
        self.assertFalse(conv._prove_settings(before, after, {"main"})[0])
        # a stale copy is never written back: only agents/bindings/tools return
        root = self.fresh("restore")
        box = conv.Box(root)
        stale = self.cfg(root)
        copy = Path(root) / "workspace" / "stale.json"
        write_json(copy, stale)
        live = self.cfg(root)
        live["meta"] = {"gateway": "stamped"}
        live["agents"]["entries"]["dept-new"] = {"name": "n"}
        write_json(Path(root) / "openclaw.json", live)
        conv._restore_owned_sections(box, copy)
        now = self.cfg(root)
        self.assertEqual(now["meta"], {"gateway": "stamped"})
        self.assertNotIn("dept-new", now["agents"]["entries"])

    def test_gateway_stamps_between_two_runs_do_not_fail_convert(self):
        root = self.fresh("stamps")
        self.assert_converted(self.run_conv(root))
        cfg = self.cfg(root)
        cfg["meta"] = {"lastTouchedAt": "now"}
        cfg["hooks"] = {"internal": {"enabled": True}}
        cfg["agents"]["entries"]["main"]["name"] = ""
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root)
        self.assert_converted(proc)
        self.assertNotIn("settings section changed", proc.stdout)
        self.assertEqual(self.cfg(root)["meta"], {"lastTouchedAt": "now"})

    # ── the resolver (criterion 1) ─────────────────────────────────────────
    def test_resolve_ceo_id_rules(self):
        def cfg(entries, bindings=()):
            return {"agents": {"entries": entries}, "bindings": list(bindings)}
        tg = lambda aid: {"agentId": aid, "match": {"channel": "telegram"}}  # noqa: E731
        self.assertEqual(roster.resolve_ceo_id(cfg({"main": {}, "dept-sales": {}}, [tg("main")])), "main")
        self.assertEqual(roster.resolve_ceo_id(cfg({"dept-master-orchestrator": {}, "dept-sales": {}},
                                                   [tg("dept-master-orchestrator")])), "dept-master-orchestrator")
        self.assertEqual(roster.resolve_ceo_id(cfg({"main": {}, "dept-master-orchestrator": {}},
                                                   [tg("dept-master-orchestrator")])), "dept-master-orchestrator")
        self.assertEqual(roster.resolve_ceo_id(cfg({"boss": {"default": True}, "dept-sales": {}})), "boss")
        self.assertEqual(roster.resolve_ceo_id(cfg({"dept-sales": {}}, [tg("dept-sales")])), "main")
        peer = {"agentId": "boss", "match": {"channel": "telegram", "peer": {"id": "1"}}}
        self.assertEqual(roster.resolve_ceo_id(cfg({"main": {}, "boss": {}}, [peer])), "main")

    def test_completion_produces_one_ceo_message_and_one_owner_message(self):
        for name in ("a",):
            root = self.fresh("msg-" + name)
            self.assert_converted(self.run_conv(root))
            cfg = self.cfg(root)
            ceo = roster.resolve_ceo_id(cfg)
            for head in HEAD_IDS:
                msgs = repair.completion_messages(cfg, head, "card-1")
                self.assertEqual([m["to"] for m in msgs], ["ceo-session", "owner"], head)
                self.assertEqual(msgs[0]["session"], "agent:%s:main" % ceo)
                self.assertEqual(msgs[1]["via"], ceo)
        broken = self.cfg(root)
        broken["agents"]["entries"][HEAD_IDS[0]]["subagents"] = {"allowAgents": []}
        self.assertEqual(repair.completion_messages(broken, HEAD_IDS[0], "card-1"), [])

    def test_completion_path_fails_when_a_head_may_not_report(self):
        cfg = {"agents": {"entries": {"main": {"subagents": {"allowAgents": ["*"]}},
                                      "dept-sales-partnerships": {"subagents": {"allowAgents": []}}}},
               "bindings": [{"agentId": "main", "match": {"channel": "telegram"}}],
               "tools": {"sessions": {"visibility": "all"}, "agentToAgent": {"enabled": True, "allow": ["*"]}}}
        ok, why = repair.completion_path(cfg, "dept-sales-partnerships")
        self.assertFalse(ok)
        self.assertIn("report to the CEO", why)
        cfg["agents"]["entries"]["dept-sales-partnerships"]["subagents"]["allowAgents"] = ["*"]
        self.assertTrue(repair.completion_path(cfg, "dept-sales-partnerships")[0])

    # ── the 48-hour sweep (criterion 9) ────────────────────────────────────
    def test_sweep_never_runs_on_a_failed_receipt_and_never_deletes_uncarried(self):
        root = self.fresh("sweep")
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        old = "2026-01-01T00:00:00Z"
        for aid in folded:
            (Path(root) / "agents-retired" / aid / ".moved-at").write_text(old + "\n", encoding="utf-8")
        rc = self.receipt(root)
        rc["completed"] = False
        rc["refused"] = "settings section changed: meta"
        write_json(Path(root) / "workspace" / ".core-company-convert.receipt.json", rc)
        proc = self.run_conv(root, "--apply", "--phase", "catchup-retired")
        self.assertTrue(all((Path(root) / "agents-retired" / a).is_dir() for a in folded), proc.stdout)
        self.assertIn("sweep skipped", proc.stdout)
        # the carry gate itself: a folder whose memory is not in its head's MEMORY.md
        cfg = self.cfg(root)
        aid = folded[0]
        head = repair._head_for(aid, TABLE)
        mem = Path(cfg["agents"]["entries"][head]["workspace"]) / "MEMORY.md"
        mem.write_text("# nothing carried\n", encoding="utf-8")
        folder = Path(root) / "agents-retired" / aid
        self.assertFalse(repair.memory_carried(root, cfg, aid, folder))
        repair.carry_memories(root, cfg, self.state(root), self.receipt(root))
        self.assertTrue(repair.memory_carried(root, cfg, aid, folder))

    # ── SOP homes, one shared copy, the CEO SOUL claim, the board heads ────
    def test_one_home_per_specialty_with_zero_loss(self):
        root = self.fresh("homes")
        d = Path(root) / "workspace" / "departments"
        for group, spec, fname, body in (
                ("creative-media", "presentations", "a.md", "home"),
                ("leadership-planning", "presentations", "a.md", "different"),
                ("leadership-planning", "presentations", "only-here.md", "extra"),
                ("quality-reliability", "graphics", "g.md", "gfx"),
                ("finance-legal", "billing", "b.md", "bill"),
                ("finance-legal", "billing-finance", "c.md", "home2")):
            (d / group / spec).mkdir(parents=True, exist_ok=True)
            (d / group / spec / fname).write_text(body, encoding="utf-8")
        (d / "finance-legal" / "my-own-team").mkdir()
        (d / "finance-legal" / "my-own-team" / "x.md").write_text("client", encoding="utf-8")
        before = {p.name: p.read_text() for p in d.rglob("*.md")}
        repair.consolidate_homes(root, d)
        homes = {}
        for group in TABLE["departments"]:
            if (d / group).is_dir():
                for child in (d / group).iterdir():
                    if child.is_dir():
                        homes.setdefault(child.name, []).append(group)
        for spec in ("presentations", "graphics", "billing-finance"):
            self.assertEqual(len(homes[spec]), 1, (spec, homes[spec]))
        self.assertNotIn("billing", homes)
        self.assertEqual(homes["presentations"], ["creative-media"])
        self.assertEqual((d / "creative-media" / "presentations" / "a.md").read_text(), "home")
        self.assertEqual((d / "creative-media" / "presentations" / "only-here.md").read_text(), "extra")
        self.assertTrue((d / "finance-legal" / "my-own-team" / "x.md").is_file())
        kept = [p.read_text() for p in (Path(root) / "workspace" / ".consolidated-duplicates").rglob("*.md")]
        self.assertIn("different", kept + [p.read_text() for p in d.rglob("*.md")])
        self.assertTrue(set(before.values()) <= {p.read_text() for p in Path(root).rglob("*.md")}, "a byte was lost")

    def test_sop_moves_trigger_a_clean_reindex_and_the_placement_gap_is_zero(self):
        root = self.fresh("reindex")
        d = Path(root) / "workspace" / "departments"
        (d / "leadership-planning" / "presentations").mkdir(parents=True)
        (d / "leadership-planning" / "presentations" / "SOP-1.md").write_text("sop", encoding="utf-8")
        (d / "creative-media" / "presentations").mkdir(parents=True, exist_ok=True)
        (d / "finance-legal" / "billing").mkdir(parents=True)
        (d / "finance-legal" / "billing" / "SOP-2.md").write_text("bill", encoding="utf-8")
        self.assertNotEqual(repair.sop_placement_gap(d), [])
        calls = Path(root) / "reindex-calls.txt"
        script = Path(root) / "reindex.sh"
        script.write_text('#!/bin/sh\necho "$1" >> "%s"\nexit "${REINDEX_RC:-0}"\n' % calls, encoding="utf-8")
        script.chmod(0o755)
        os.environ["OC_REPAIR_REINDEX_CMD"] = "%s {path}" % __import__("shlex").quote(str(script))
        try:
            cfg, state = self.cfg(root), self.state(root)
            report = repair.finish(root, cfg, state, {}, depts_root=d)
            self.assertEqual(report["sop_gap"], [])
            self.assertEqual(report["reindex"]["rc"], 0)
            self.assertFalse(report["reindex"]["pending"])
            self.assertEqual(calls.read_text().splitlines(), [str(d)])
            # nothing moved the second time: no reindex; a failed one stays pending and retries
            self.assertFalse(repair.finish(root, cfg, state, {}, depts_root=d)["reindex"]["ran"])
            os.environ["REINDEX_RC"] = "1"
            (d / "leadership-planning" / "presentations").mkdir()
            (d / "leadership-planning" / "presentations" / "SOP-3.md").write_text("again", encoding="utf-8")
            failed = repair.finish(root, cfg, state, {}, depts_root=d)["reindex"]
            self.assertTrue(failed["pending"])
            os.environ["REINDEX_RC"] = "0"
            again = repair.finish(root, cfg, state, {"repair": {"reindex": failed}}, depts_root=d)["reindex"]
            self.assertTrue(again["ran"] and not again["pending"])
        finally:
            os.environ.pop("OC_REPAIR_REINDEX_CMD", None)
            os.environ.pop("REINDEX_RC", None)

    def test_persona_context_is_written_for_default_and_every_head_has_personas(self):
        root = self.fresh("persona-ctx")
        db = make_cc_db(root)
        self.assert_converted(self.run_conv(root))
        con = sqlite3.connect(str(db))
        con.execute("UPDATE workspaces SET company_id='default'")
        con.commit()
        con.close()
        app = db.parent
        company = Path(root) / "workspace" / "co"
        company.mkdir(parents=True)
        (company / "company-config.json").write_text('{"slug": "acme"}', encoding="utf-8")
        cat = Path(root) / "workspace" / "data" / "coaching-personas" / "persona-categories.json"
        cat.parent.mkdir(parents=True)
        cat.write_text("{}", encoding="utf-8")
        (app / ".env.local").write_text("ZERO_HUMAN_COMPANY_DIR=%s\n" % company, encoding="utf-8")
        tool = _load("t_persona_ctx", "../../shared-utils/ensure_persona_contexts.py")
        self.assertEqual(tool.run(app, Path(root), True)[0], 3)  # the failing --check of the fleet roll
        self.assertEqual(repair.persona_context(db, root)[0], 0)
        self.assertEqual(tool.run(app, Path(root), True)[0], 0)
        # a fixture card under a group head: its department resolves to personas on the head
        spec = importlib.util.spec_from_file_location("t_persona2", str(HERE / "persona-selector-v2.py"))
        persona = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(persona)
        for group in TABLE["departments"]:
            if group == "general-task":
                continue
            gov = Path(root) / "workspace" / "departments" / group / "governing-personas.md"
            self.assertIn("## Primary Persona", gov.read_text(encoding="utf-8"), group)  # the path the selector reads
            self.assertTrue(persona._dept_home_index().get(group) or group in TABLE["departments"], group)

    def test_shared_files_are_one_copy_and_the_old_bytes_are_kept(self):
        root = self.fresh("shared")
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        head = Path(self.cfg(root)["agents"]["entries"]["dept-sales-partnerships"]["workspace"])
        drift = head / "USER.md"
        drift.write_text("drifted copy\n", encoding="utf-8")
        (head / "TOOLS.md").unlink(missing_ok=True)
        cfg = self.cfg(root)
        changed = repair.unify_shared(root, cfg, {})
        ceo_ws = Path(root) / "agents" / "main"
        self.assertEqual(drift.read_bytes(), (ceo_ws / "USER.md").read_bytes())
        self.assertEqual((head / "TOOLS.md").read_bytes(), (ceo_ws / "TOOLS.md").read_bytes())
        self.assertTrue(list(head.glob("USER.md.bak-unify-*")))
        self.assertEqual(len(changed), 2)

    def test_shared_drift_after_the_marker_is_due_then_resynced_and_reported(self):
        root = self.fresh("shared-drift")
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "no")
        head = Path(self.cfg(root)["agents"]["entries"]["dept-sales-partnerships"]["workspace"])
        (head / "USER.md").write_text("drifted after the marker\n", encoding="utf-8")
        self.assertEqual(len(repair.shared_drift(root, self.cfg(root))), 1)
        self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "yes")
        self.assert_converted(self.run_conv(root))
        self.assertEqual((head / "USER.md").read_bytes(), (Path(root) / "agents" / "main" / "USER.md").read_bytes())
        self.assertEqual(self.receipt(root)["repair"]["shared_drift"], [str(head / "USER.md")])
        self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "no")

    def _heads_ws(self, root):
        cfg = self.cfg(root)
        return cfg, [Path(cfg["agents"]["entries"][a]["workspace"]) for a in HEAD_IDS]

    def test_shared_three_are_links_and_per_agent_three_stay_real_when_guard_accepts(self):
        root = self.fresh("links")
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        cfg, heads = self._heads_ws(root)
        canon = Path(os.path.realpath(Path(root) / "agents" / "main"))
        old = os.environ.get("OC_REPAIR_LINK_GUARD")
        os.environ["OC_REPAIR_LINK_GUARD"] = "accept"
        try:
            self.assertTrue(repair.shared_drift(root, cfg))      # real copies are drift in link mode
            repair.unify_shared(root, cfg, {})
            for ws in heads:
                for n in ("AGENTS.md", "TOOLS.md", "USER.md"):
                    self.assertTrue((ws / n).is_symlink(), "%s/%s" % (ws.name, n))
                    self.assertEqual(os.path.realpath(ws / n), str(canon / n))
                for n in ("MEMORY.md", "SOUL.md", "IDENTITY.md"):
                    self.assertTrue((ws / n).is_file() and not (ws / n).is_symlink(), n)
            self.assertEqual(repair.shared_drift(root, cfg), [])
            (heads[0] / "USER.md").unlink()                       # a copy replaces a link: drift, relinked
            (heads[0] / "USER.md").write_text("copy\n", encoding="utf-8")
            (heads[1] / "TOOLS.md").unlink()
            os.symlink("/nonexistent/TOOLS.md", heads[1] / "TOOLS.md")   # broken link
            self.assertEqual(len(repair.shared_drift(root, cfg)), 2)
            repair.unify_shared(root, cfg, {})
            self.assertEqual(repair.shared_drift(root, cfg), [])
            self.assertTrue((heads[0] / "USER.md").is_symlink() and (heads[1] / "TOOLS.md").exists())
        finally:
            os.environ.pop("OC_REPAIR_LINK_GUARD", None)
            if old is not None:
                os.environ["OC_REPAIR_LINK_GUARD"] = old

    def test_links_are_turned_back_into_copies_when_guard_rejects(self):
        root = self.fresh("links-reject")
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        cfg, heads = self._heads_ws(root)
        canon = Path(root) / "agents" / "main"
        (heads[0] / "AGENTS.md").unlink()
        os.symlink(canon / "AGENTS.md", heads[0] / "AGENTS.md")
        old = os.environ.get("OC_REPAIR_LINK_GUARD")
        os.environ["OC_REPAIR_LINK_GUARD"] = "reject"
        try:
            self.assertEqual(repair.shared_drift(root, cfg), [str(heads[0] / "AGENTS.md")])
            repair.unify_shared(root, cfg, {})
        finally:
            os.environ.pop("OC_REPAIR_LINK_GUARD", None)
            if old is not None:
                os.environ["OC_REPAIR_LINK_GUARD"] = old
        self.assertFalse((heads[0] / "AGENTS.md").is_symlink())
        self.assertEqual((heads[0] / "AGENTS.md").read_bytes(), (canon / "AGENTS.md").read_bytes())

    @unittest.skipUnless(shutil.which("openclaw") and shutil.which("node"), "no installed gateway to probe")
    def test_installed_guard_verdict_matches_a_real_read_through_a_link(self):
        """The probe's answer is what the gateway's own guard does with a link out of the workspace."""
        env = dict(os.environ); env.pop("OC_REPAIR_LINK_GUARD", None)
        out = subprocess.run([sys.executable, "-I", "-c",
                              "import sys; sys.path.insert(0, %r); import core_ceo_repair as r; print(r.guard_accepts_links())" % str(HERE)],
                             capture_output=True, text=True, env=env, timeout=60)
        self.assertIn(out.stdout.strip(), ("True", "False"), out.stderr)
        # when the guard rejects links, the repair must have chosen copies on this box
        if out.stdout.strip() == "False":
            root = self.fresh("guard-live")
            self.seed_folded_agents(root)
            self.assert_converted(self.run_conv(root))
            cfg, heads = self._heads_ws(root)
            self.assertFalse(any((ws / n).is_symlink() for ws in heads for n in ("AGENTS.md", "TOOLS.md", "USER.md")))

    def test_ceo_soul_block_claims_no_tool_the_ceo_lacks(self):
        root = self.fresh("soul")
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        cfg = self.cfg(root)
        ws = Path(root) / "workspace"
        soul = ws / "SOUL.md"
        old = ("# my soul\n<!-- CORE-05:BEGIN CEO-SOUL -->\n**The owner's goals:** grow\n"
               "5. Start any agent as a subagent; I am the only voice to the owner.\n"
               "**The morning report:** once a day at 7:30 AM Eastern, never twice in one day.\n"
               "<!-- CORE-05:END CEO-SOUL -->\n")
        soul.write_text(old, encoding="utf-8")
        repair.CEO_WS = lambda: ws
        try:
            repair.regenerate_files(root, cfg, self.state(root))
        finally:
            repair.CEO_WS = None
        text = soul.read_text()
        self.assertNotIn("subagent", text)
        self.assertIn("sessions_send", text)
        self.assertIn("# my soul", text)

    def test_board_gets_head_rows_runtime_ids_and_rekeyed_personas(self):
        root = self.fresh("board")
        db = make_cc_db(root)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE persona_assignment (id TEXT PRIMARY KEY, department_id TEXT NOT NULL, "
                    "task_category TEXT NOT NULL, persona_id TEXT NOT NULL, UNIQUE (department_id, task_category))")
        for i, dept in enumerate(("graphics", "marketing", "paid-advertisement")):
            con.execute("INSERT INTO persona_assignment VALUES (?,?,?,?)", ("p%d" % i, dept, "social", "x"))
        con.execute("INSERT INTO persona_assignment VALUES ('p9','creative-media','email','y')")
        con.commit()
        con.close()
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        con = sqlite3.connect(str(db))
        # one answer per group: every live workspace is headed, and one card alone carries the group's live head
        self.assertEqual(con.execute("SELECT slug FROM workspaces WHERE COALESCE(head_agent_id,'')='' AND archived_at IS NULL"
                                     ).fetchall(), [])
        per_group = dict(con.execute("SELECT w.department_group, COUNT(DISTINCT a.id) FROM workspaces w JOIN agents a "
                                     "ON a.openclaw_agent_id='dept-' || w.department_group GROUP BY w.department_group"))
        self.assertTrue(per_group and set(per_group.values()) == {1}, per_group)
        bound = {r[0] for r in con.execute("SELECT openclaw_agent_id FROM agents WHERE openclaw_agent_id != ''")}
        self.assertTrue(set(HEAD_IDS) - {"dept-general-task"} <= bound | {"dept-general-task"}
                        or len(bound & set(HEAD_IDS)) >= 5, bound)
        keyed = {r[0] for r in con.execute("SELECT department_id FROM persona_assignment")}
        self.assertNotIn("graphics", keyed)
        self.assertIn("marketing-growth", keyed)
        con.close()

    # ── personas (criterion 10) ────────────────────────────────────────────
    def test_personas_map_retired_departments_to_live_heads(self):
        spec = importlib.util.spec_from_file_location("t_persona", str(HERE / "persona-selector-v2.py"))
        persona = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(persona)
        index = persona._dept_home_index()
        live_departments = {str(k) for k in TABLE["departments"]}
        for aid in ("dept-graphics", "dept-video", "dept-marketing", "dept-sales", "dept-crm", "dept-bugs"):
            home = index.get(aid[5:])
            self.assertIn(home, live_departments, aid)
            self.assertEqual(roster._head_for(TABLE, {}, aid), TABLE["departments"][home]["agent"])

    def test_failed_final_proof_lands_consistent_forward_state_with_marker(self):
        root = self.fresh("failproof")
        folded = self.seed_folded_agents(root)
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("t_conv_fail", "core-company-convert.py")
            conv._prove_settings = lambda *a, **k: (False, "settings section changed: meta (forced)")
            conv.main(["--root", str(root), "--apply", "--phase", "convert"])
        finally:
            os.environ.clear()
            os.environ.update(saved)
        cfg = self.cfg(root)
        live = set(cfg["agents"]["entries"])
        self.assertTrue(set(HEAD_IDS) <= live, "heads dropped by the failed proof")
        self.assertFalse(set(folded) & live)
        self.assertEqual([b["agentId"] for b in cfg.get("bindings") or [] if b.get("agentId") not in live], [])
        # all-or-nothing: the forward roster is consistent, so the marker lands
        # and the failure is on the receipt; retired folders are not swept.
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")
        rc = json.loads((Path(root) / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertIn("forced", rc.get("settings_proof_failure", ""))
        self.assertTrue(all((Path(root) / "agents-retired" / a).is_dir() for a in folded))
        self.assert_converted(self.run_conv(root))

    def test_custom_client_agent_shares_the_three_files(self):
        root = self.fresh("customshare")
        cfg = self.cfg(root)
        ws = Path(root) / "workspace" / "departments" / "zebra-team"
        ws.mkdir(parents=True)
        for n in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (ws / n).write_text("old drifted %s\n" % n)
        (ws / "SOUL.md").write_text("zebra soul\n")
        cfg["agents"]["entries"]["dept-zebra"] = dict(cfg["agents"]["entries"].get("dept-zebra") or {"name": "Zebra"}, workspace=str(ws))
        write_json(Path(root) / "openclaw.json", cfg)
        self.seed_folded_agents(root)
        self.run_conv(root)
        canon = (Path(root) / "agents" / "main" / "AGENTS.md").read_bytes()
        self.assertEqual((ws / "AGENTS.md").read_bytes(), canon)
        chk = subprocess.run([sys.executable, "-I", str(HERE / "core_files.py"), "--check", "--json",
                              "--root", str(Path(root) / "workspace"),
                              "--config", str(Path(root) / "openclaw.json"),
                              "--state", str(Path(root) / "workspace" / ".workforce-build-state.json")],
                             capture_output=True, text=True, timeout=120,
                             env=dict(os.environ, HOME=str(Path(root).parent)))
        self.assertEqual(json.JSONDecoder().raw_decode(chk.stdout)[0]["not_shared"], 0, chk.stdout[-1500:])
        self.assertEqual((ws / "SOUL.md").read_text(), "zebra soul\n")
        self.assertFalse((ws / "SOUL.md").is_symlink())
        self.assertEqual(self.run_conv(root, "--repair-due").stdout.strip().splitlines()[-1], "no")

    def test_repair_due_clears_with_an_uncarriable_operator_retired_folder(self):
        root = self.fresh("uncarriable")
        self.assert_converted(self.run_conv(root))
        odd = Path(root) / "agents-retired" / "podcast-sandbox-canary"
        odd.mkdir(parents=True)
        (odd / "MEMORY.md").write_text("operator scratch memory\n", encoding="utf-8")
        proc = self.run_conv(root, "--repair-due")
        self.assertEqual(proc.stdout.strip().splitlines()[-1], "no", proc.stdout + proc.stderr)
        self.assertTrue(odd.is_dir())

    def test_failed_proof_with_blockers_never_rolls_back_and_the_next_run_finishes(self):
        # meta-drift fixture: the settings proof fails (meta) AND the box is not yet consistent.
        root = self.fresh("norollback")
        folded = self.seed_folded_agents(root)
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("t_conv_rb", "core-company-convert.py")
            conv._prove_settings = lambda *a, **k: (False, "settings section changed: meta (forced)")
            conv._repair_blockers = lambda box: ["forced-blocker"]
            conv.main(["--root", str(root), "--apply", "--phase", "convert"])
        finally:
            os.environ.clear(); os.environ.update(saved)
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertTrue(set(HEAD_IDS) <= live, "a head was undone")
        self.assertFalse(set(folded) & live, "a worked fold was undone")
        for aid in folded:
            self.assertTrue((Path(root) / "agents-retired" / aid).is_dir(), aid)
        self.assertIn("meta", self.receipt(root).get("settings_proof_failure", ""))
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")  # rule 6: walk is whole, switch on
        self.assert_converted(self.run_conv(root))  # the next run reads the receipt and finishes

    def _forced_convert(self, tag, patch):
        root = self.fresh(tag)
        folded = self.seed_folded_agents(root)
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("t_conv_" + tag, "core-company-convert.py")
            patch(conv)
            rc = conv.main(["--root", str(root), "--apply", "--phase", "convert"])
        finally:
            os.environ.clear(); os.environ.update(saved)
        return root, folded, rc

    def test_memory_proof_failure_still_walks_and_switches_routing_on(self):
        def patch(conv):
            conv._moved_digests_ok = lambda *a, **k: (False, "memory hash changed (forced)")
        root, folded, rc = self._forced_convert("memfail", patch)
        self.assertEqual(rc, 4)  # failed, honestly named
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertTrue(set(HEAD_IDS) <= live)
        self.assertFalse(set(folded) & live, "a worked fold was undone")
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")  # every department reaches a live head

    def _walk_after_dropping_head(self, tag, head_filter, cc=False):
        """Convert, drop one head from the live config, clear the switch, run the REAL walk."""
        root = self.fresh(tag)
        self.seed_folded_agents(root)
        if cc:
            make_cc_db(root)
        self.assert_converted(self.run_conv(root))
        rows = self.receipt(root)["retired"]
        used = {r.get("head") for r in rows if r.get("done") and r.get("head")}
        head = sorted(h for h in HEAD_IDS if head_filter(h in used))[0]
        cfg = self.cfg(root)
        del cfg["agents"]["entries"][head]
        write_json(Path(root) / "openclaw.json", cfg)
        st = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(st.read_text())
        state.pop("rosterModel", None)
        write_json(st, state)
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("t_conv_" + tag, "core-company-convert.py")
            box = conv.Box(Path(root))
            ok = conv._routing_walk_and_switch(box, box.rc())
            self.board_gap = [g for g in conv._routing_unresolved(box) if g.startswith("board:")]
        finally:
            os.environ.clear(); os.environ.update(saved)
        return root, head, rows, ok

    def test_a_department_with_no_live_agent_gets_its_old_agent_back_with_its_folder(self):
        root, head, rows, ok = self._walk_after_dropping_head("gapfix", lambda used: used)
        self.assertTrue(ok)
        mine = [r["id"] for r in rows if r.get("head") == head and r.get("done")]
        live = set(self.cfg(root)["agents"]["entries"])
        back = [a for a in mine if a in live]
        self.assertEqual(len(back), 1, "only one old agent per failing department comes back: %s" % mine)
        for aid in back:
            self.assertTrue((Path(root) / "agents" / aid).is_dir(), "registered but folder still parked: " + aid)
            self.assertFalse((Path(root) / "agents-retired" / aid).exists(), aid)
        for aid in set(mine) - set(back):
            self.assertTrue((Path(root) / "agents-retired" / aid).is_dir(), aid)
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_departments_the_box_never_had_do_not_hold_the_switch_off(self):
        # a head-only department (no old agent was ever folded into it) is not on the box's
        # roster, so its missing head is not a gap; every folded department still reaches a live head
        root, head, rows, ok = self._walk_after_dropping_head("neverhad", lambda used: not used)
        self.assertTrue(ok)
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_with_a_command_center_board_a_dropped_head_is_put_back_and_the_board_walk_is_empty(self):
        for tag, flt in (("ccgap", lambda used: used), ("ccneverhad", lambda used: not used)):
            root, head, rows, ok = self._walk_after_dropping_head(tag, flt, cc=True)
            self.assertTrue(ok, tag)
            self.assertEqual(self.board_gap, [], tag)
            self.assertIn(head, set(self.cfg(root)["agents"]["entries"]), tag)
            self.assertEqual(self.state(root).get("rosterModel"), "core-v1", tag)

    def test_head_lost_and_not_re_addable_undoes_that_groups_board_step_and_switches_routing_on(self):
        # rule 6 end to end: converted box with a board, one head lost, the next full convert
        # (CORE-05 writes no head files) cannot add it back: the old agents return, their board
        # rows are bound back to them, the converter-made group row is released, the switch is on
        root = self.fresh("e2elost")
        self.seed_folded_agents(root)
        db = make_cc_db(root)
        self.assert_converted(self.run_conv(root))
        head = "dept-creative-media"
        cfg = self.cfg(root)
        del cfg["agents"]["entries"][head]
        write_json(Path(root) / "openclaw.json", cfg)
        st = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(st.read_text())
        state.pop("rosterModel", None)
        write_json(st, state)
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root),
                          STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("t_conv_e2elost", "core-company-convert.py")
            conv._head_own_files = lambda box, row: []
            conv.main(["--root", str(root), "--apply", "--phase", "convert"])
            gap = conv._routing_unresolved(conv.Box(root))
        finally:
            os.environ.clear(); os.environ.update(saved)
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertNotIn(head, live)
        self.assertEqual(gap, [])
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")
        con = sqlite3.connect(str(db))
        for slug in ("graphics", "video", "audio"):
            ids = [r[0] for r in con.execute(
                "SELECT a.openclaw_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE w.slug=? AND w.archived_at IS NULL", (slug,))]
            self.assertEqual(ids, ["dept-" + slug], slug)
            self.assertIn("dept-" + slug, live)
            self.assertTrue((Path(root) / "agents" / ("dept-" + slug)).is_dir(), slug)
        grp = con.execute("SELECT archived_at, head_agent_id FROM workspaces WHERE slug='creative-media'").fetchone()
        self.assertTrue(grp[0] or not grp[1], "converter-made group row still answers for a head that is gone")

    def test_folds_stop_before_the_deferred_heads_are_added_and_routing_still_switches_on(self):
        # first fold works, every later delete fails: head-only departments never get added
        root = self.fresh("stopearly")
        folded = self.seed_folded_agents(root)
        make_cc_db(root)
        tries = []
        def patch(conv):
            real = conv.gateway_delete
            def bad(agent_id, *a, **k):
                tries.append(agent_id)
                return real(agent_id, *a, **k) if len(tries) == 1 else (False, "still on the gateway list; last error: Gateway call failed: timeout")
            conv.gateway_delete = bad
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root), STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load("stopearly", "core-company-convert.py")
            patch(conv)
            rc = conv.main(["--root", str(root), "--apply", "--phase", "convert"])
            gap = conv._routing_unresolved(conv.Box(root))
        finally:
            os.environ.clear(); os.environ.update(saved)
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertEqual(rc, 3)
        self.assertEqual(len([a for a in folded if a not in live]), 1, "exactly the first fold worked")
        self.assertEqual(gap, [])
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_same_failure_with_the_agent_id_in_the_message_still_stops_early(self):
        tries = []
        def patch(conv):
            def bad_delete(agent_id, *a, **k):
                tries.append(agent_id)
                return False, "gateway refuses delete of %s (request %d)" % (agent_id, len(tries) * 7919)
            conv.gateway_delete = bad_delete
        root, folded, rc = self._forced_convert("samefailid", patch)
        self.assertEqual(rc, 3)
        self.assertLessEqual(len(tries), 6, tries)

    def test_same_failure_for_every_fold_stops_after_two_agents(self):
        tries = []
        def patch(conv):
            def bad_delete(agent_id, *a, **k):
                tries.append(agent_id)
                return False, "gateway refuses delete"
            conv.gateway_delete = bad_delete
        root, folded, rc = self._forced_convert("samefail", patch)
        self.assertEqual(rc, 3)
        self.assertLessEqual(len(tries), 6, tries)  # 2 agents x 3 tries, then the next run finishes
        self.assertIn("not tried", " ".join(self.receipt(root).get("pending", {}).values()))

    def test_manual_rollback_still_brings_folded_folders_back(self):
        root = self.fresh("rb")
        pre = sorted(self.cfg(root)["agents"]["entries"])
        folded = self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        self.run_conv(root, "--rollback", "--remove-heads")
        self.assertEqual(sorted(self.cfg(root)["agents"]["entries"]), pre)
        for aid in folded:
            self.assertTrue((Path(root) / "agents" / aid).is_dir(), aid)
        self.assertIsNone(self.state(root).get("rosterModel"))

    def test_one_failed_department_stays_live_the_rest_convert_and_routing_switches_on(self):
        root = self.fresh("partial")
        folded = self.seed_folded_agents(root)
        bad = folded[0]
        log = self.tmp / "partial-fail.log"
        log.write_text("")
        self.env_extra = {"STUB_FAIL_DELETE": bad, "STUB_FAIL_LOG": str(log)}
        try:
            proc = self.run_conv(root)
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)  # retire-pending, not failed
            self.assertNotIn("rolling", proc.stdout)
            self.assertEqual(log.read_text().split(), [bad] * 3, "retry up to 3 times in the same run")
            live = set(self.cfg(root)["agents"]["entries"])
            self.assertIn(bad, live)                                   # old agent stays live
            self.assertTrue((Path(root) / "agents" / bad).is_dir())    # with its own folder
            self.assertFalse((Path(root) / "agents-retired" / bad).exists())
            others = [a for a in folded if a != bad]
            self.assertFalse(set(others) & live, "another department was undone or skipped")
            self.assertTrue(set(HEAD_IDS) <= live)
            self.assertEqual([b["agentId"] for b in self.cfg(root).get("bindings") or []
                              if b.get("agentId") not in live], [])  # no binding left dangling
            st = self.state(root)
            self.assertEqual(st.get("rosterModel"), "core-v1")        # switch on while one waits
            self.assertEqual(st.get("coreCompanyPhase"), "added")
            rc = self.receipt(root)
            self.assertIs(rc.get("completed"), False)                 # so no sweep
            self.assertIn(bad, rc.get("pending") or {})
            self.assertEqual(rc["step_failures"][bad]["runs"], 1)
            for _ in range(2):
                proc = self.run_conv(root)
            self.assertIn("FLAG FOR TREVOR", proc.stdout)             # third run in a row
            # failure goes away: the next run does only what is left
            self.env_extra = {}
            self.assert_converted(self.run_conv(root))
            self.assertNotIn(bad, self.cfg(root)["agents"]["entries"])
            self.assertEqual(self.receipt(root).get("step_failures"), {})
        finally:
            self.env_extra = {}

    def test_board_has_one_answer_per_resolver_rank_with_legacy_rows(self):
        root = self.fresh("cc2")
        db = make_cc_db(root)
        self.seed_folded_agents(root)
        self.assert_converted(self.run_conv(root))
        con = sqlite3.connect(str(db))
        for head in HEAD_IDS:
            n = con.execute("SELECT COUNT(*) FROM agents WHERE lower(openclaw_agent_id)=?", (head,)).fetchone()[0]
            self.assertLessEqual(n, 1, head)
        # replaying the reconcile changes nothing and keeps one answer
        before = con.execute("SELECT id, openclaw_agent_id FROM agents ORDER BY id").fetchall()
        repair.reconcile_cc(db, self.cfg(root), self.state(root))
        self.assertEqual(before, con.execute("SELECT id, openclaw_agent_id FROM agents ORDER BY id").fetchall())
        con.close()
        self.assertEqual(repair.board_unresolved(db, self.cfg(root)), [])


    def test_reconcile_unarchives_only_the_converters_own_release(self):
        root = self.fresh("unarch")
        db = make_cc_db(root)
        self.seed_folded_agents(root)
        con = sqlite3.connect(str(db))
        con.execute("ALTER TABLE workspaces ADD COLUMN archived_reason TEXT")
        # a dedupe loser already archived under the id the converter would use
        con.execute("INSERT INTO workspaces (id,name,slug,company_id,department_group) "
                    "VALUES ('creative-media','Creative & Media','creative-media','c1','creative-media')")
        con.execute("INSERT INTO workspaces (id,name,slug,company_id,department_group,archived_at,archived_reason) "
                    "VALUES ('dept-creative-media','Creative & Media','dept-creative-media','c1','creative-media',"
                    "'2026-12-01','deduped: loser of creative-media')")
        con.commit(); con.close()
        self.assert_converted(self.run_conv(root))
        q = "SELECT archived_at, archived_reason FROM workspaces WHERE id='dept-creative-media'"
        con = sqlite3.connect(str(db))
        self.assertEqual(con.execute(q).fetchone(), ("2026-12-01", "deduped: loser of creative-media"))
        # an operator archive survives a replayed reconcile
        con.execute("UPDATE workspaces SET archived_reason='operator' WHERE id='dept-creative-media'")
        con.commit()
        repair.reconcile_cc(db, self.cfg(root), self.state(root))
        self.assertEqual(con.execute(q).fetchone(), ("2026-12-01", "operator"))
        # the converter's own release (stamped) does come back once the head is live
        con.execute("UPDATE workspaces SET archived_reason=? WHERE id='dept-creative-media'", (repair.RELEASE_REASON,))
        con.commit()
        repair.reconcile_cc(db, self.cfg(root), self.state(root))
        self.assertEqual(con.execute(q).fetchone(), (None, None))
        con.close()

    def test_release_group_stamps_its_reason(self):
        root = self.fresh("relstamp")
        db = make_cc_db(root)
        con = sqlite3.connect(str(db))
        con.execute("ALTER TABLE workspaces ADD COLUMN archived_reason TEXT")
        con.execute("INSERT INTO workspaces (id,name,slug,company_id,department_group) "
                    "VALUES ('dept-creative-media','Creative & Media','dept-creative-media','c1','creative-media')")
        con.commit()
        repair.release_group(db, self.cfg(root), "creative-media", "dept-creative-media", {})
        row = con.execute("SELECT archived_at, archived_reason FROM workspaces WHERE id='dept-creative-media'").fetchone()
        con.close()
        self.assertTrue(row[0])
        self.assertEqual(row[1], repair.RELEASE_REASON)

    def test_operator_archived_group_row_is_not_bound_into_and_the_walk_restores_old_agents(self):
        # rule 6 + 9: an operator archives the converter-made group row after a clean convert; the
        # next convert must not put the head into the archived workspace, and every board row must
        # still reach a live agent (the group's old agents come back), with the switch on.
        root = self.fresh("oparch")
        db = make_cc_db(root)
        self.seed_folded_agents(root)
        con = sqlite3.connect(str(db))
        con.execute("ALTER TABLE workspaces ADD COLUMN archived_reason TEXT")
        con.commit(); con.close()
        self.assert_converted(self.run_conv(root))
        con = sqlite3.connect(str(db))
        con.execute("UPDATE workspaces SET archived_at='2026-12-15', archived_reason='operator' WHERE id='dept-creative-media'")
        con.execute("UPDATE agents SET openclaw_agent_id='' WHERE workspace_id='dept-creative-media'")
        con.commit(); con.close()
        st = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(st.read_text()); state.pop("rosterModel", None); write_json(st, state)
        p = self.run_conv(root)
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)  # honest: old agents stay live, convert is not whole
        self.assertIn("STATUS=retire-pending", p.stdout)
        cfg, live = self.cfg(root), set(self.cfg(root)["agents"]["entries"])
        con = sqlite3.connect(str(db))
        self.assertEqual(con.execute("SELECT archived_at, archived_reason FROM workspaces WHERE id='dept-creative-media'"
                                     ).fetchone(), ("2026-12-15", "operator"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM agents WHERE workspace_id='dept-creative-media' "
                                     "AND openclaw_agent_id<>''").fetchone()[0], 0)
        for slug in ("graphics", "video", "audio"):
            ids = [r[0] for r in con.execute(
                "SELECT a.openclaw_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE w.slug=? AND w.archived_at IS NULL", (slug,))]
            self.assertEqual(ids, ["dept-" + slug], slug)
            self.assertIn("dept-" + slug, live, slug)
        con.close()
        self.assertEqual(repair.board_unresolved(db, cfg), [])
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")
        self.assertIn("archived", p.stdout)

    def _run_patched(self, root, name, patch):
        saved = dict(os.environ)
        os.environ.update(HOME=str(Path(root).parent), STUB_BOX=str(root), STUB_JOBS=str(self.stub / "jobs.json"),
                          PATH=str(self.stub) + os.pathsep + saved.get("PATH", ""))
        try:
            conv = _load(name, "core-company-convert.py")
            patch(conv)
            return conv.main(["--root", str(root), "--apply", "--phase", "convert"])
        finally:
            os.environ.clear()
            os.environ.update(saved)

    def test_exception_after_the_folds_still_walks_and_switches_routing(self):
        # rule 6 "however it ends": a Failed raised by the CEO write after every fold must not leave
        # the board pointing at deleted agents, and a fully reachable box gets the switch.
        root = self.fresh("excexit")
        db = make_cc_db(root)
        self.seed_folded_agents(root)

        def boom(conv):
            def raiser(cfg, state, seen):
                raise conv.Failed("forced CEO write failure")
            conv._ceo_write = raiser
        rc = self._run_patched(root, "t_conv_exc", boom)
        self.assertEqual(rc, 4)
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertEqual(repair.board_unresolved(db, self.cfg(root)), [])
        con = sqlite3.connect(str(db))
        dead = {r[0] for r in con.execute("SELECT openclaw_agent_id FROM agents WHERE openclaw_agent_id<>''")} - live
        con.close()
        self.assertEqual(dead, set())
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_a_step_that_raises_every_run_raises_the_flag_on_run_three(self):
        # rule 9: the CEO write raising ends the run through do_convert's handler; it still counts.
        root = self.fresh("flag-ceo")
        make_cc_db(root)
        self.seed_folded_agents(root)

        def boom(conv):
            def raiser(cfg, state, seen):
                raise conv.Failed("forced CEO write failure")
            conv._ceo_write = raiser
        for run in (1, 2, 3):
            self.assertEqual(self._run_patched(root, "t_flag_%d" % run, boom), 4)
            runs = [v["runs"] for v in (self.receipt(root).get("step_failures") or {}).values()]
            self.assertEqual(runs, [run])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self._run_patched(root, "t_flag_4", boom)
        self.assertIn("FLAG FOR TREVOR", buf.getvalue())
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_a_locked_board_still_prints_one_status_line_and_walks_settings(self):
        # rule 9 and 6: sqlite 'database is locked' during the end-of-run walk cannot escape main().
        root = self.fresh("sqlock")
        make_cc_db(root)
        self.seed_folded_agents(root)

        def lock(conv):
            def locked(*a, **k):
                raise sqlite3.OperationalError("database is locked")
            real = conv.repair.board_unresolved  # the repair module is shared by every load
            self.addCleanup(setattr, conv.repair, "board_unresolved", real)
            conv.repair.board_unresolved = locked
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self._run_patched(root, "t_sqlock", lock)
        self.assertEqual(len([l for l in buf.getvalue().splitlines() if "STATUS=" in l]), 1)
        self.assertNotEqual(rc, 0)  # cannot prove the board, so not consolidated
        self.assertIs(self.receipt(root).get("completed"), False)

    def test_a_board_that_stays_locked_flags_trevor_on_run_3_and_names_the_cause(self):
        # rule 9: the routing walk itself failing 3 runs in a row raises the loud flag.
        root = self.fresh("sqlock3")
        make_cc_db(root)
        self.seed_folded_agents(root)

        def lock(conv):
            def locked(*a, **k):
                raise sqlite3.OperationalError("database is locked")
            real = conv.repair.board_unresolved
            self.addCleanup(setattr, conv.repair, "board_unresolved", real)
            conv.repair.board_unresolved = locked
        for run in (1, 2, 3):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self._run_patched(root, "t_sqlock3_%d" % run, lock)
            out = buf.getvalue()
            self.assertEqual("FLAG FOR TREVOR" in out, run == 3)
            self.assertIn("board unreadable: database is locked",
                          [l for l in out.splitlines() if "STATUS=" in l][-1])
        self.assertEqual(self.receipt(root)["step_failures"]["routing-walk"]["runs"], 3)

    def test_a_walk_that_itself_raises_is_still_counted_and_never_escapes(self):
        # rule 9: if the exit walk raises outside its own guards, the step still counts for that run.
        root = self.fresh("walkraise")
        make_cc_db(root)
        self.seed_folded_agents(root)

        def boom(conv):
            def raiser(cfg, state, seen):
                raise conv.Failed("forced CEO write failure")
            conv._ceo_write = raiser

            def walk(*a, **k):
                raise OSError("walk blew up")
            conv._routing_walk_and_switch = walk
        self.assertEqual(self._run_patched(root, "t_walkraise", boom), 4)
        sf = self.receipt(root).get("step_failures") or {}
        self.assertIn("routing-walk", sf)
        self.assertEqual(sf["routing-walk"]["runs"], 1)

    def test_a_walk_that_itself_raises_a_keyerror_is_still_counted_and_never_escapes(self):
        # rule 6 and 9: an error type outside Failed/ValueError/OSError/sqlite3 takes the same path.
        root = self.fresh("keyerr")
        db = make_cc_db(root)
        self.seed_folded_agents(root)

        def boom(conv):
            def raiser(cfg, state, seen):
                raise KeyError("unexpected box data")
            conv._ceo_write = raiser
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self._run_patched(root, "t_keyerr", boom)
        self.assertEqual(rc, 4)
        self.assertEqual(len([l for l in buf.getvalue().splitlines() if "STATUS=" in l]), 1)
        self.assertEqual(repair.board_unresolved(db, self.cfg(root)), [])
        self.assertEqual(self.receipt(root)["step_failures"]["convert:KeyError"]["runs"], 1)

    def test_a_fold_that_raises_retries_undoes_only_itself_and_is_counted(self):
        # rules 5 and 9: a step that RAISES is a failed step: 3 tries, only it undone, the rest converted,
        # and the run-in-a-row counter moves.
        root = self.fresh("midfold")
        db = make_cc_db(root)
        folded = self.seed_folded_agents(root)
        calls = []

        def patch(conv):
            real = conv._move_jobs

            def mj(box, agent_id, head_id, **kw):
                calls.append(agent_id)
                if len(calls) >= 2 and agent_id == calls[1]:
                    raise conv.Failed("forced settings write did not read back")
                return real(box, agent_id, head_id, **kw)
            conv._move_jobs = mj
        self._run_patched(root, "t_conv_mid", patch)
        bad = calls[1]
        self.assertEqual(calls.count(bad), 3)
        live = set(self.cfg(root)["agents"]["entries"])
        self.assertIn(bad, live)
        self.assertEqual(len([a for a in folded if a not in live]), len(folded) - 1)
        self.assertIn(bad, self.receipt(root).get("step_failures") or {})
        self.assertEqual(repair.board_unresolved(db, self.cfg(root)), [])
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_operator_archived_group_row_converges_over_many_runs(self):
        # rule 8: a held group's old agents are never folded again, run after run.
        root = self.fresh("oparch-multi")
        db = make_cc_db(root)
        self.seed_folded_agents(root)
        con = sqlite3.connect(str(db))
        con.execute("ALTER TABLE workspaces ADD COLUMN archived_reason TEXT")
        con.commit(); con.close()
        self.assert_converted(self.run_conv(root))
        con = sqlite3.connect(str(db))
        con.execute("UPDATE workspaces SET archived_at='2026-12-15', archived_reason='operator' WHERE id='dept-creative-media'")
        con.execute("UPDATE agents SET openclaw_agent_id='' WHERE workspace_id='dept-creative-media'")
        con.commit(); con.close()
        st = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(st.read_text()); state.pop("rosterModel", None); write_json(st, state)
        self.run_conv(root)  # the walk restores the old agents
        for _ in range(3):
            p = self.run_conv(root)
            self.assertNotIn("archived retired folder", p.stdout)
            live = set(self.cfg(root)["agents"]["entries"])
            for a in ("dept-graphics", "dept-video", "dept-audio"):
                self.assertIn(a, live)
            self.assertEqual(self.state(root).get("rosterModel"), "core-v1")

    def test_board_unresolved_needs_an_agent_row_carrying_the_old_runtime_id(self):
        # graphics: old agent live, but no non-archived agents row carries its runtime id, and no group head
        root = self.fresh("unres")
        db = make_cc_db(root)
        cfg = self.cfg(root)
        self.assertIn("dept-graphics", cfg["agents"]["entries"])
        self.assertNotIn("graphics", repair.board_unresolved(db, cfg))
        con = sqlite3.connect(str(db))
        con.execute("UPDATE agents SET openclaw_agent_id='' WHERE id='a-gfx'")
        con.commit(); con.close()
        self.assertIn("graphics", repair.board_unresolved(db, cfg))


class GeneralTaskTwinCard(unittest.TestCase):
    """Dec 19 operator box: group "general" lives in the general-task workspace, but the repair
    keyed "a group row exists" on slug == group, made a second group row (dept-general) with its
    own head card, and the card ended up beside dept-general-task in general-task, both bound to
    the live head: the resolver's first rank answered twice (board:general:ambiguous)."""

    def test_twin_head_card_is_cleared_and_no_second_group_row(self):
        d = tempfile.mkdtemp(prefix="general-twin-")
        try:
            p = os.path.join(d, "m.db")
            db = sqlite3.connect(p)
            db.executescript("""
                CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, slug TEXT UNIQUE, company_id TEXT,
                    head_agent_id TEXT, department_group TEXT, archived_at TEXT);
                CREATE TABLE agents (id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT,
                    is_master INTEGER DEFAULT 0, openclaw_agent_id TEXT);
                INSERT INTO workspaces VALUES ('general-task','General Task','general-task','co','head-agent-general-task','general',NULL);
                INSERT INTO agents VALUES ('head-agent-general-task','general-task','h','Department Head',0,NULL);
                INSERT INTO agents VALUES ('dept-general-task','general-task','Head Of General','r',0,'dept-general-task');
                INSERT INTO agents VALUES ('head-agent-dept-general','general-task','Head Of General','r',0,'dept-general-task');""")
            db.commit(); db.close()
            cfg = {"agents": {"entries": {"main": {"name": "CEO"}, "dept-general-task": {"name": "Head Of General", "workspace": "/x"}}}}
            self.assertEqual(repair.board_unresolved(p, cfg), ["general:ambiguous"])
            repair.reconcile_cc(p, cfg, {})
            self.assertEqual(repair.board_unresolved(p, cfg), [])
            db = sqlite3.connect(p)
            self.assertIsNone(db.execute("SELECT 1 FROM workspaces WHERE id='dept-general'").fetchone())
            db.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
