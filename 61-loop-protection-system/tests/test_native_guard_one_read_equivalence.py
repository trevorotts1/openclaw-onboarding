#!/usr/bin/env python3
"""Skill 61 :: the native loop-guard check reads agents.entries ONCE - same verdicts.

check_native_loop_guard.run_check() used to start `openclaw config get
agents.entries.<id>.tools.loopDetection --json` once PER AGENT (54 CLI starts on a
54-agent Docker box). It now reads `agents.entries` once and splits it in-process.

This test runs BOTH versions against the same fake `openclaw`, which answers
`config get <path>` from a fixture config with real path rules ("Config path not
found" for any missing link, rc 1) and `agents list --json` from the fixture, and
proves on every fixture:
  1. the result is IDENTICAL: verdict, global, per-agent override + effective
     value, off list, inheriting-off list, prepared fix (text and revert), and the
     number of UNDETERMINED reasons
  2. the CLI call count drops from 2 + N to 3 (2 with no agents)

The OLD version is the pre-change run_check, kept here as the reference: the
per-agent loop over read_path(). Offline, hermetic, no real gateway.
Run: python3 61-loop-protection-system/tests/test_native_guard_one_read_equivalence.py
"""
import itertools
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import check_native_loop_guard as G  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(" ".join(a) + "\n")
mode = os.environ.get("FAKE_MODE", "ok")
cfg = json.load(open(os.environ["FAKE_CFG"]))
if a[:2] == ["agents", "list"]:
    print(json.dumps([{"id": i} for i in cfg.get("__agent_ids__", [])]))
    sys.exit(0)
if a[:2] != ["config", "get"]:
    sys.stderr.write("fake: refused %s\n" % a)
    sys.exit(9)
if mode == "maintenance":
    print(json.dumps({"ok": False, "error": {"type": "cli_error", "message":
          "OpenClaw config could not be read"}, "issues": [{"path": "<root>", "message":
          "read failed: Error: OpenClaw state is undergoing offline maintenance; retry when it finishes."}]}))
    sys.exit(1)
if mode == "garbage":
    print("definitely not json")
    sys.exit(0)
node = cfg
for k in a[2].split("."):
    if not isinstance(node, dict) or k not in node:
        if os.environ.get("FAKE_UNSET_MSG") == "valid":
            # OpenClaw 2026.12.x wording for a schema-known path with no value
            print("Config path is valid but unset: %s. The runtime default applies "
                  "until you set an authored value with openclaw config set %s <value>."
                  % (a[2], a[2]))
        else:
            sys.stderr.write("Config path not found: %s. Nothing was changed.\n" % a[2])
        sys.exit(1)
    node = node[k]
print(json.dumps(node, indent=2))
'''

# Every shape an agent's override can take on a box, including the odd ones.
AGENT_SHAPES = [
    ("no-entry", None),                              # id listed, no agents.entries.<id>
    ("entry-no-tools", {"workspace": "/w"}),
    ("tools-not-object", {"tools": "x"}),
    ("tools-no-loop", {"tools": {"profile": "full"}}),
    ("loop-null", {"tools": {"loopDetection": None}}),
    ("loop-empty", {"tools": {"loopDetection": {}}}),
    ("loop-true", {"tools": {"loopDetection": {"enabled": True}}}),
    ("loop-false", {"tools": {"loopDetection": {"enabled": False}}}),
    ("loop-bad-enabled", {"tools": {"loopDetection": {"enabled": "yes"}}}),
    ("loop-bare-bool-false", {"tools": {"loopDetection": False}}),
    ("loop-bare-string", {"tools": {"loopDetection": "on"}}),
    ("entry-null", "NULL"),
]
GLOBAL_SHAPES = [
    ("global-absent", None), ("global-empty", {}), ("global-true", {"enabled": True}),
    ("global-false", {"enabled": False}), ("global-bad", {"enabled": 1}),
]


def build_cfg(global_shape, agents, entries_override="__none__"):
    cfg = {"__agent_ids__": [aid for aid, _ in agents], "agents": {"entries": {}}}
    if global_shape is not None:
        cfg["tools"] = {"loopDetection": global_shape}
    for aid, shape in agents:
        if shape is None:
            continue
        cfg["agents"]["entries"][aid] = None if shape == "NULL" else shape
    if entries_override != "__none__":
        if entries_override == "__absent__":
            del cfg["agents"]["entries"]
        else:
            cfg["agents"]["entries"] = entries_override
    return cfg


def old_run_check(binary):
    """The pre-change run_check, verbatim apart from its name."""
    g = G.read_path(binary, G.GLOBAL_PATH)
    ids, problems = G.list_agent_ids(binary)
    reads = {i: G.read_path(binary, G.AGENT_PATH % i) for i in ids}
    res = G.evaluate(g, reads, problems)
    res["agent_ids"] = ids
    res["prepared_fix"] = G.prepared_fix(res)
    return res


def comparable(res):
    out = {k: res[k] for k in ("verdict", "global", "agents", "off", "inheriting_off",
                               "agent_ids", "prepared_fix")}
    out["n_undetermined"] = len(res["undetermined"])
    return out


class OneReadEquivalence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.mkdtemp(prefix="native-guard-eq-")
        cls.bin = os.path.join(cls.td, "openclaw")
        Path(cls.bin).write_text(FAKE)
        os.chmod(cls.bin, 0o755)
        cls.log = os.path.join(cls.td, "calls.log")
        cls.cfg = os.path.join(cls.td, "cfg.json")
        os.environ["FAKE_LOG"], os.environ["FAKE_CFG"] = cls.log, cls.cfg
        cls.cases = 0
        cls.old_calls = cls.new_calls = 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.td, ignore_errors=True)
        print("\n[equivalence] %d fixtures, identical verdicts on all; CLI calls old=%d new=%d"
              % (cls.cases, cls.old_calls, cls.new_calls))

    def _calls(self):
        return len(Path(self.log).read_text().splitlines()) if os.path.exists(self.log) else 0

    def _both(self, cfg, mode="ok"):
        Path(self.cfg).write_text(json.dumps(cfg))
        os.environ["FAKE_MODE"] = mode
        c0 = self._calls()
        old = old_run_check(self.bin)
        c1 = self._calls()
        new = G.run_check(self.bin)
        c2 = self._calls()
        type(self).cases += 1
        type(self).old_calls += c1 - c0
        type(self).new_calls += c2 - c1
        self.assertEqual(comparable(old), comparable(new), json.dumps(cfg)[:400])
        return old, new, c1 - c0, c2 - c1

    def test_every_agent_shape_under_every_global_shape(self):
        for (gname, gshape), (aname, ashape) in itertools.product(GLOBAL_SHAPES, AGENT_SHAPES):
            with self.subTest(global_=gname, agent=aname):
                agents = [("main", None), ("dept-x", ashape), ("dept-y", {"tools": {}})]
                _, _, n_old, n_new = self._both(build_cfg(gshape, agents))
                self.assertEqual(n_old, 2 + 3)
                self.assertEqual(n_new, 3)

    def test_agents_entries_absent_null_or_not_a_map(self):
        agents = [("alpha", None), ("beta", None)]
        for gname, gshape in GLOBAL_SHAPES:
            for ov in ("__absent__", None, [1, 2], "str", 7):
                with self.subTest(global_=gname, entries=repr(ov)):
                    self._both(build_cfg(gshape, agents, entries_override=ov))

    def test_store_unreadable_and_non_json(self):
        agents = [("alpha", {"tools": {"loopDetection": {"enabled": False}}}), ("beta", None)]
        for mode in ("maintenance", "garbage"):
            for gname, gshape in GLOBAL_SHAPES:
                with self.subTest(mode=mode, global_=gname):
                    old, new, _, _ = self._both(build_cfg(gshape, agents), mode=mode)
                    self.assertEqual(new["verdict"], "undetermined")

    def test_no_agents_makes_no_entries_read(self):
        _, _, n_old, n_new = self._both(build_cfg({"enabled": True}, []))
        self.assertEqual((n_old, n_new), (2, 2))

    def test_54_agent_docker_shape_and_random_mixes(self):
        rnd = random.Random(20261206)
        for trial in range(12):
            n = 54 if trial == 0 else rnd.randint(1, 30)
            agents = [("main", None)] + [
                ("dept-%02d" % i, rnd.choice(AGENT_SHAPES)[1]) for i in range(n - 1)]
            gshape = rnd.choice(GLOBAL_SHAPES)[1]
            with self.subTest(trial=trial, agents=n):
                _, _, n_old, n_new = self._both(build_cfg(gshape, agents))
                self.assertEqual(n_old, 2 + n)
                self.assertEqual(n_new, 3)

    def test_openclaw_2026_12_valid_but_unset_wording(self):
        """Real OpenClaw 2026.12.3 answers an unset leaf with 'Config path is valid but
        unset' (rc 1). Both versions must read it as unset, never UNDETERMINED."""
        os.environ["FAKE_UNSET_MSG"] = "valid"
        try:
            for (gname, gshape), (aname, ashape) in itertools.product(GLOBAL_SHAPES, AGENT_SHAPES):
                with self.subTest(global_=gname, agent=aname, wording="valid-but-unset"):
                    agents = [("main", None), ("dept-x", ashape)]
                    old, new, _, _ = self._both(build_cfg(gshape, agents))
                    if gname == "global-true" and aname in ("no-entry", "entry-no-tools",
                                                            "loop-null", "entry-null"):
                        self.assertEqual(new["verdict"], "ok")
                    if gname == "global-absent":
                        self.assertEqual(new["verdict"], "warn")
        finally:
            os.environ.pop("FAKE_UNSET_MSG", None)

    def test_new_path_never_reads_a_per_agent_path(self):
        Path(self.cfg).write_text(json.dumps(build_cfg({"enabled": True},
                                  [("a", None), ("b", None)])))
        os.environ["FAKE_MODE"] = "ok"
        c0 = self._calls()
        G.run_check(self.bin)
        calls = Path(self.log).read_text().splitlines()[c0:]
        self.assertEqual(calls, ["config get tools.loopDetection --json",
                                 "agents list --json",
                                 "config get agents.entries --json"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
