#!/usr/bin/env python3
"""CORE-06: the count check and the repair script learn the roster.

Prove line (7D.3, CORE-06)::

    HOME=$(mktemp -d) python3 -B test_department_floor_core_roster.py

Cases, each the card's proof:

  A. On a core-v1 tree ``department-floor.py --json`` prints
     ``expected_agent_count`` / ``expected_agents`` from core_roster.py and
     ``expected_floor_count`` (the library floor) is unchanged.
  B. Removing one specialty FOLDER still fails the library floor.
  C. No marker: the verdict carries no ``expected_agent*`` key at all
     (today's output, line for line).
  D. On a core-v1 tree the repair script adds nothing and changes no name
     ("Head Of Sales & Partnerships - Ana" survives two runs).
  E. D15: a core-v1 tree carrying a stand-in ``dept-rescue-rangers`` agent,
     a ``rescue-rangers/repair-desk/`` folder and the jobs
     ``rr-repair-desk-*`` / ``rr-check-*`` / ``rr-wake-*`` is byte-identical
     after two repair runs, and the desk agent is never registered, renamed
     or re-created.
  F. No marker: the repair script behaves exactly as today -- a non-roster
     folder IS registered and an existing name IS replaced by the title.

Everything runs against a throwaway HOME; nothing outside it is written and
no real box is touched.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
FLOOR = HERE / "department-floor.py"
REPAIR = HERE.parent.parent / "32-command-center-setup" / "scripts" / "materialize-dept-agents.sh"
GROUPS = json.loads((HERE.parent / "department-groups.json").read_text(encoding="utf-8"))
DEPARTMENTS = GROUPS["departments"]

REAL_DATA_ROOT = pathlib.Path("/data/.openclaw")


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _full_ten_tree(departments_dir):
    """Every department folder with every specialty folder from the table."""
    for dept, row in sorted(DEPARTMENTS.items()):
        for spec in row.get("specialties") or ():
            _write(departments_dir / dept / spec / "roles" / "role.md")


def _home(td):
    home = pathlib.Path(td)
    oc = home / ".openclaw"
    (oc / "workspace").mkdir(parents=True, exist_ok=True)
    return home, oc


def _state(oc, marker):
    state = {"interviewComplete": True, "company": {"agentNames": {}},
             "canonicalReconciliation": {"decisions": {}}, "departments": []}
    if marker:
        state["rosterModel"] = marker
    (oc / "workspace" / ".workforce-build-state.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8")
    return state


def _env(home):
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("OC_ROOT", None)
    env.pop("OPENCLAW_ROOT", None)
    return env


def _run(argv, home, timeout=120):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                          env=_env(home))


class FloorRoster(unittest.TestCase):
    def _verdict(self, marker, drop_specialty=None):
        with tempfile.TemporaryDirectory() as td:
            home, oc = _home(td)
            _state(oc, marker)
            departments = home / "departments"
            _full_ten_tree(departments)
            if drop_specialty:
                shutil.rmtree(departments / "marketing-growth" / drop_specialty)
            r = _run([sys.executable, "-B", str(FLOOR), "--json",
                      "--departments-dir", str(departments)], home)
            self.assertIn(r.returncode, (0, 3), r.stderr)
            return json.loads(r.stdout)

    def test_A_core_v1_prints_the_roster(self):
        verdict = self._verdict("core-v1")
        self.assertEqual(verdict["rc"], 0, verdict.get("missing_specialties"))
        # The library floor is unchanged by the marker.
        self.assertIn("expected_floor_count", verdict)
        self.assertEqual(verdict["expected_floor_count"], len(verdict["expected_floor"]))
        # The roster: CEO + one head per department + the three kept agents.
        self.assertEqual(verdict["expected_agent_count"], 15)
        self.assertEqual(len(verdict["expected_agents"]), 15)
        self.assertIn("main", verdict["expected_agents"])
        self.assertIn("dept-general-task", verdict["expected_agents"])
        self.assertIn("dept-sales-partnerships", verdict["expected_agents"])
        self.assertEqual(verdict["expected_agent_count"], len(set(verdict["expected_agents"])))

    def test_B_removing_a_specialty_folder_still_fails_the_floor(self):
        verdict = self._verdict("core-v1", drop_specialty="social-media")
        self.assertEqual(verdict["rc"], 3)
        self.assertFalse(verdict["floor_met"])
        self.assertIn("social-media", verdict["missing_mandatory"])

    def test_C_no_marker_prints_no_agent_keys(self):
        verdict = self._verdict(None)
        self.assertNotIn("expected_agents", verdict)
        self.assertNotIn("expected_agent_count", verdict)

    def test_G_core_v1_with_a_settings_file_reads_it_and_survives_a_stub_cli(self):
        """WS1 item 15: the roster is read with the box's own config and jobs.

        A settings file exists and a stub `openclaw` is first on PATH, exactly
        like a real box: the count must come from the planner and the stub's
        job list (one job owned by `dept-marketing`), and the call must not
        crash. With `{}` as the config every shipped specialty looked live, so
        `dept-marketing` could never fold and the count never saw it.
        """
        with tempfile.TemporaryDirectory() as td:
            home, oc = _home(td)
            state = _state(oc, "core-v1")
            state["companySlug"] = "acme-fixture"
            (oc / "workspace" / ".workforce-build-state.json").write_text(
                json.dumps(state, indent=2), encoding="utf-8")
            departments = home / "departments"
            _full_ten_tree(departments)
            entries = {"main": {"workspace": str(oc / "workspace")},
                       "buzz": {"workspace": str(oc / "workspace")},
                       "dept-marketing-growth": {"workspace": str(departments)},
                       "dept-marketing": {"workspace": str(departments / "marketing-growth")}}
            cfg = {"agents": {"entries": entries},
                   "bindings": [{"agentId": "dept-marketing",
                                 "match": {"channel": "buzz"}}]}
            (oc / "openclaw.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            stub_dir = home / "bin"
            stub_dir.mkdir()
            stub = stub_dir / "openclaw"
            # Item 7b evidence: Z06 (171e06375/3fab9b57e) made _cron_jobs
            # fail-closed -- `cron list --help` must advertise a full-
            # visibility switch or jobs=None and the planner folds nobody
            # by design. This stub exited 2 on --help, so dept-marketing
            # stayed expected. Stale fixture, not a planner regression:
            # advertise --all like every neighbour stub (Z06 return fixes).
            stub.write_text(
                "#!%s\nimport json,sys\n"
                "if sys.argv[1:3] == ['cron','list'] and '--help' in sys.argv:\n"
                "    print('usage: openclaw cron list --all --json')\n"
                "    raise SystemExit(0)\n"
                "if sys.argv[1:3] == ['cron','list'] and '--json' in sys.argv:\n"
                "    print(json.dumps({'jobs':[{'id':'j1','name':'digest',"
                "'agent':'dept-marketing'}]}))\n"
                "    raise SystemExit(0)\n"
                "raise SystemExit(2)\n" % sys.executable, encoding="utf-8")
            stub.chmod(0o755)
            env = _env(home)
            env["PATH"] = str(stub_dir) + os.pathsep + env.get("PATH", "")
            r = subprocess.run([sys.executable, "-B", str(FLOOR), "--json",
                                "--departments-dir", str(departments)],
                               capture_output=True, text=True, timeout=120, env=env)
            self.assertIn(r.returncode, (0, 3), r.stderr)
            verdict = json.loads(r.stdout)
            self.assertEqual(verdict["expected_agent_count"],
                             len(verdict["expected_agents"]))
            # The planner ran with the real config: the two live specialties
            # fold into `dept-marketing-growth` and are NOT expected agents.
            self.assertIn("dept-marketing-growth", verdict["expected_agents"])
            self.assertNotIn("dept-marketing", verdict["expected_agents"])
            # A live non-department agent is part of the box's end state. With
            # `{}` as the config (main's behaviour) it is invisible, so this is
            # the assertion that separates item 15 from today's code.
            self.assertIn("buzz", verdict["expected_agents"])


def _roster_entries(oc, names):
    """A core-v1 roster already registered: every department head present."""
    entries = {"main": {"workspace": str(oc / "workspace")}}
    search = {"extraPaths": [], "multimodal": {"enabled": False, "modalities": []},
              "fallback": "openai"}
    for dept, row in sorted(DEPARTMENTS.items()):
        agent_id = row.get("agent") or "dept-%s" % dept
        entries[agent_id] = {
            "name": names.get(agent_id, "Head Of %s" % row.get("label", dept)),
            "workspace": str(oc / "workspace" / "departments" / dept),
            "agentDir": str(oc / "agents" / agent_id),
            "memory": {"search": dict(search)},
        }
    for agent_id in ("dept-presentations", "dept-podcast", "dept-master-orchestrator"):
        entries[agent_id] = {"name": agent_id, "workspace": str(oc / "workspace" / agent_id),
                             "agentDir": str(oc / "agents" / agent_id),
                             "memory": {"search": dict(search)}}
    return entries


def _fixture(oc, entries, marker, jobs=None):
    cfg = {"agents": {"ownership": "explicit", "entries": entries},
           "cron": {"jobs": list(jobs or [])}}
    (oc / "openclaw.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    state = _state(oc, marker)
    state["companySlug"] = "acme-fixture"
    (oc / "workspace" / ".workforce-build-state.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8")
    # The department folders the heads point at, plus the roster-less extras.
    for dept in DEPARTMENTS:
        (oc / "workspace" / "departments" / dept).mkdir(parents=True, exist_ok=True)
    return cfg


def _run_repair(home):
    self_guard = REAL_DATA_ROOT.exists()
    if self_guard:
        raise AssertionError("refusing to run hermetically: %s exists" % REAL_DATA_ROOT)
    return _run(["bash", str(REPAIR)], home)


class RepairRoster(unittest.TestCase):
    def test_D_E_core_v1_adds_nothing_and_keeps_names_and_desk(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc = _home(td)
            entries = _roster_entries(oc, {"dept-sales-partnerships":
                                           "Head Of Sales & Partnerships - Ana"})
            jobs = [{"name": "rr-repair-desk-daily", "schedule": "0 6 * * *"},
                    {"name": "rr-check-hourly", "schedule": "0 * * * *"},
                    {"name": "rr-wake-5m", "schedule": "*/5 * * * *"}]
            entries["dept-rescue-rangers"] = {
                "name": "Rescue Rangers",
                "workspace": str(oc / "workspace" / "departments" / "rescue-rangers"),
                "agentDir": str(oc / "agents" / "dept-rescue-rangers"),
            }
            _fixture(oc, entries, "core-v1", jobs)
            _write(oc / "workspace" / "departments" / "rescue-rangers" / "repair-desk" / "desk.md")
            # Give each registered head its real workspace folder (byte-stable).
            cfg_path = oc / "openclaw.json"
            before = cfg_path.read_bytes()

            r1 = _run_repair(home)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            first = cfg_path.read_bytes()
            self.assertIn("added 0 agents", r1.stdout)
            # The client's name survives a run, byte for byte.
            cfg1 = json.loads(first.decode("utf-8"))
            self.assertEqual(cfg1["agents"]["entries"]["dept-sales-partnerships"]["name"],
                             "Head Of Sales & Partnerships - Ana")
            self.assertEqual(cfg1["agents"]["entries"]["dept-rescue-rangers"]["name"],
                             "Rescue Rangers")
            self.assertEqual([j["name"] for j in cfg1["cron"]["jobs"]],
                             [j["name"] for j in jobs])

            r2 = _run_repair(home)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            second = cfg_path.read_bytes()
            self.assertIn("added 0 agents", r2.stdout)
            # Byte-identical across two repair runs (the D15 fixture).
            self.assertEqual(second, first,
                             "a core-v1 repair run changed the config on the second pass")

    def test_F_no_marker_keeps_todays_behaviour(self):
        with tempfile.TemporaryDirectory() as td:
            home, oc = _home(td)
            entries = {
                "dept-web-development": {
                    # Z30/B4: the fixture used a name the owner chose and expected
                    # it replaced. That expectation predates FIX-A16 (9823085c8,
                    # 2026-12-09), which made the name guard UNCONDITIONAL: only an
                    # absent or shipped-default name is written. The card's B3
                    # ("Preserve Client Chose This Name ... across repair") names
                    # this fixture. The case's own subject is the folder that IS
                    # registered, so the name here is a shipped default: it
                    # refreshes to today's title, and the keep is test_H.
                    "name": "Head of Web Development",
                    "workspace": str(oc / "workspace" / "departments" / "web-development"),
                    "agentDir": str(oc / "agents" / "dept-web-development"),
                    "memory": {"search": {"extraPaths": [],
                                          "multimodal": {"enabled": False, "modalities": []},
                                          "fallback": "openai"}},
                },
            }
            _fixture(oc, entries, None)
            _write(oc / "workspace" / "departments" / "rescue-rangers" / "repair-desk" / "desk.md")
            _write(oc / "workspace" / "departments" / "web-development" / "roles" / "role.md")

            r = _run_repair(home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            # Today: a non-roster folder IS registered...
            self.assertIn("dept-rescue-rangers", cfg["agents"]["entries"])
            # ...and a shipped default name IS replaced by today's title (Z30/B4:
            # FIX-A16 refreshes a shipped default only; web-development homes to
            # Technology & Automation, so that is the head's title).
            self.assertEqual(cfg["agents"]["entries"]["dept-web-development"]["name"],
                             "Head Of Technology & Automation")

    def test_H_no_marker_keeps_a_name_the_owner_personalised(self):
        """Z30: the "no marker" path is where the owner's suffix was being lost.

        Z30.2: a shipped default the owner personalised is still shipped-shaped,
        so the title moves forward -- carrying " - Ana", which is the owner's.
        The bare title still refreshes, and a name that is not a shipped default
        at all is never touched.
        """
        with tempfile.TemporaryDirectory() as td:
            home, oc = _home(td)
            entries = {
                "dept-web-development": {
                    "name": "Client Chose This Name",
                    "workspace": str(oc / "workspace" / "departments" / "web-development"),
                    "agentDir": str(oc / "agents" / "dept-web-development"),
                    "memory": {"search": {"extraPaths": [],
                                          "multimodal": {"enabled": False, "modalities": []},
                                          "fallback": "openai"}},
                },
                "dept-sales-partnerships": {
                    "name": "Head Of Sales & Partnerships - Ana",
                    "workspace": str(oc / "workspace" / "departments" / "sales-partnerships"),
                    "agentDir": str(oc / "agents" / "dept-sales-partnerships"),
                    "memory": {"search": {"extraPaths": [],
                                          "multimodal": {"enabled": False, "modalities": []},
                                          "fallback": "openai"}},
                },
            }
            _fixture(oc, entries, None)
            _write(oc / "workspace" / "departments" / "sales-partnerships" / "roles" / "role.md")
            _write(oc / "workspace" / "departments" / "web-development" / "roles" / "role.md")

            r = _run_repair(home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg = json.loads((oc / "openclaw.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["agents"]["entries"]["dept-sales-partnerships"]["name"],
                             "Head Of Sales & Partnerships - Ana",
                             "the owner's given name survives the repair pass")
            self.assertEqual(cfg["agents"]["entries"]["dept-web-development"]["name"],
                             "Client Chose This Name",
                             "a name that is not a shipped default is never touched")


if __name__ == "__main__":
    unittest.main(verbosity=2)
