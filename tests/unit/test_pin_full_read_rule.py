#!/usr/bin/env python3
"""Tests for scripts/pin-full-read-rule.py (FULL-READ, NO-SKIP RULE pinner)."""
import hashlib
import importlib.util
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
PINNER = os.path.join(REPO, "scripts", "pin-full-read-rule.py")
RULE = os.path.join(REPO, "shared-utils", "full-read-no-skip-rule.md")

spec = importlib.util.spec_from_file_location("pinner", PINNER)
pinner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pinner)

BODY = pinner.load_body(RULE)
TOP, BOTTOM = pinner.blocks(BODY)
CLIENT_BLOCK = "<!-- CLIENT-IS-FINAL -->\n## Client is final\nThe client's words are final.\n"
ROLE_BLOCK = "<!-- ROLE_DISCIPLINE_V1 -->\n## Role discipline\nStay in your role.\n"
SKILL_BLOCK = "<!-- BEGIN skill:44:agents -->\n## Skill 44\nDo the thing.\n<!-- END skill:44:agents -->\n"
SKILL38 = "<!-- BEGIN SKILL38: STEP_1_30 -->\n## Skill 38 runtime\nInvariants.\n<!-- END SKILL38: STEP_1_30 -->\n"
FLAG = "## UPDATE PENDING -- Skill Update to v1\nDo the update.\n"


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-I", PINNER] + list(args), capture_output=True, text=True, env=e)


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.env = {"OC_ROOT": os.path.join(self.root, "oc")}
        os.makedirs(self.env["OC_ROOT"])

    def tearDown(self):
        self.tmp.cleanup()

    def mk(self, name, text):
        p = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def rd(self, p):
        with open(p, "rb") as fh:
            return fh.read().decode("utf-8", "surrogateescape")

    def pin(self, p, *extra):
        return run("--file", p, *extra, env=self.env)

    def assertPinned(self, text):
        self.assertTrue(text.startswith(TOP), "TOP not at line 1")
        self.assertTrue(text.endswith(BOTTOM), "BOTTOM not last")
        self.assertEqual(text.count(pinner.TOP_BEGIN), 1)
        self.assertEqual(text.count(pinner.BOTTOM_BEGIN), 1)
        self.assertEqual(text.count(pinner.TOP_END), 1)
        self.assertEqual(text.count(pinner.BOTTOM_END), 1)


class PinnerTests(Base):
    def test_01_fresh_file(self):
        p = self.mk("a/AGENTS.md", "# Agent\nhello\n")
        r = self.pin(p)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("full-read-pin: PINNED", r.stdout)
        t = self.rd(p)
        self.assertPinned(t)
        self.assertIn("# Agent\nhello", t)

    def test_02_idempotent(self):
        p = self.mk("a/AGENTS.md", "# Agent\nhello\n")
        self.pin(p)
        before = os.stat(p)
        b = open(p, "rb").read()
        r = self.pin(p)
        self.assertIn("full-read-pin: ALREADY", r.stdout)
        self.assertEqual(open(p, "rb").read(), b)
        self.assertEqual(os.stat(p).st_mtime_ns, before.st_mtime_ns)
        self.assertEqual([f for f in os.listdir(os.path.dirname(p)) if "bak" in f or f.startswith(".agents-pin")], [])

    def test_03_survives_append(self):
        p = self.mk("a/AGENTS.md", "# Agent\nhello\n")
        self.pin(p)
        with open(p, "a") as fh:
            fh.write("\nNew trailing rule.\n\n" + FLAG)
        self.pin(p)
        t = self.rd(p)
        self.assertPinned(t)
        self.assertIn(FLAG, t)
        self.assertLess(t.index("New trailing rule."), t.index(pinner.BOTTOM_BEGIN))

    def test_04_survives_prepend(self):
        p = self.mk("a/AGENTS.md", "# Agent\nhello\n")
        self.pin(p)
        t = self.rd(p)
        with open(p, "w") as fh:
            fh.write("<!-- CEO_ROUTING_V9 -->\n## CEO routing\nroute\n\n" + t)
        self.pin(p)
        t = self.rd(p)
        self.assertPinned(t)
        self.assertIn("## CEO routing", t)

    def test_05_other_blocks_untouched_and_ordered(self):
        original = "# Agent\n\n" + CLIENT_BLOCK + "\n" + ROLE_BLOCK + "\n" + SKILL_BLOCK + "\n" + SKILL38
        p = self.mk("a/AGENTS.md", original)
        self.pin(p)
        t = self.rd(p)
        self.assertPinned(t)
        pos = []
        for b in (CLIENT_BLOCK, ROLE_BLOCK, SKILL_BLOCK, SKILL38):
            self.assertIn(b, t)
            pos.append(t.index(b))
        self.assertEqual(pos, sorted(pos))
        middle = t[len(TOP):-len(BOTTOM)].strip("\n")
        self.assertEqual(middle, original.strip("\n"))

    def test_06_symlink_survives(self):
        real = self.mk("canon/AGENTS.md", "# Agent\n")
        link = os.path.join(self.root, "ws", "AGENTS.md")
        os.makedirs(os.path.dirname(link))
        os.symlink(real, link)
        self.pin(link)
        self.assertTrue(os.path.islink(link))
        self.assertPinned(self.rd(real))
        self.assertPinned(self.rd(link))

    def test_07_same_real_path_once(self):
        real = self.mk("canon/AGENTS.md", "# Agent\n")
        link = os.path.join(self.root, "ws", "AGENTS.md")
        os.makedirs(os.path.dirname(link))
        os.symlink(real, link)
        r = run("--file", real, "--file", link, env=self.env)
        self.assertEqual(r.stdout.count("full-read-pin: PINNED"), 1, r.stdout)

    def test_08_orphan_bottom_end_repaired(self):
        p = self.mk("a/AGENTS.md", "# Agent\nbody\n\n" + BODY + pinner.BOTTOM_END + "\n")
        self.pin(p)
        t = self.rd(p)
        self.assertPinned(t)
        self.assertEqual(t.count("## FULL-READ, NO-SKIP RULE"), 2)

    def test_08b_pending_flag_swallowed_marker_scenario(self):
        # the OLD pending-flag stripper deleted the BOTTOM BEGIN line; the pinner must still converge
        p = self.mk("a/AGENTS.md", "# Agent\n\n" + BODY + pinner.BOTTOM_END + "\n" + FLAG)
        self.pin(p)
        t = self.rd(p)
        self.assertPinned(t)
        self.assertEqual(t.count("## FULL-READ, NO-SKIP RULE"), 2)
        self.assertIn(FLAG, t)

    def test_09_unreadable_refused(self):
        p = os.path.join(self.root, "missing", "AGENTS.md")
        r = self.pin(p)
        self.assertIn("full-read-pin: REFUSED", r.stdout)
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(p))
        q = self.mk("b/AGENTS.md", "# x\n")
        if os.geteuid() != 0:
            os.chmod(q, 0)
            r = self.pin(q)
            os.chmod(q, 0o644)
            self.assertIn("REFUSED", r.stdout)
            self.assertEqual(self.rd(q), "# x\n")

    def test_10_check_exit_codes(self):
        p = self.mk("a/AGENTS.md", "# Agent\n")
        r = self.pin(p, "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("UNPINNED", r.stdout)
        self.assertEqual(self.rd(p), "# Agent\n")
        self.pin(p)
        r = self.pin(p, "--check")
        self.assertEqual(r.returncode, 0)

    def test_11_all_discovery_and_skips(self):
        oc = self.env["OC_ROOT"]
        ws = os.path.join(self.root, "ws")
        good = [
            self.mk("oc/AGENTS.md", "# root\n"),
            self.mk("ws/AGENTS.md", "# main\n"),
            self.mk("ws/departments/sales/AGENTS.md", "# sales\n"),
            self.mk("oc/agents/bob/AGENTS.md", "# bob\n"),
            self.mk("oc/workspaces/x/AGENTS.md", "# x\n"),
        ]
        skipped = {
            self.mk("ws/skills/51-sig/adapters/codex/AGENTS.md", "# vendored\n"): None,
            self.mk("ws/AGENTS.md.bak-123", "# bak\n"): None,
            self.mk("ws/.hidden/AGENTS.md", "# hidden\n"): None,
            self.mk("ws/node_modules/p/AGENTS.md", "# nm\n"): None,
            self.mk("ws/workflows/w1/agents/a1/AGENTS.md", "# wf\n"): None,
            self.mk("ws/departments-archive/old/AGENTS.md", "# arch\n"): None,
        }
        for p in skipped:
            skipped[p] = open(p, "rb").read()
        os.makedirs(os.path.join(ws, "departments", "empty"))  # role folder with no AGENTS.md
        import json
        with open(os.path.join(oc, "openclaw.json"), "w") as fh:
            json.dump({"agents": {"defaults": {"workspace": ws}}}, fh)
        r = run("--all", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for g in good:
            self.assertPinned(self.rd(g))
        for p, b in skipped.items():
            self.assertEqual(open(p, "rb").read(), b, p)
        self.assertFalse(os.path.exists(os.path.join(ws, "departments", "empty", "AGENTS.md")))

    def test_12_surrogateescape_roundtrip(self):
        p = os.path.join(self.root, "a", "AGENTS.md")
        os.makedirs(os.path.dirname(p))
        raw = b"# Agent\n\xff\xfe odd bytes\n"
        with open(p, "wb") as fh:
            fh.write(raw)
        self.pin(p)
        got = open(p, "rb").read()
        self.assertIn(raw.strip(b"\n"), got)
        self.assertTrue(got.startswith(TOP.encode()))
        self.assertTrue(got.endswith(BOTTOM.encode()))

    def test_13_mode_preserved(self):
        p = self.mk("a/AGENTS.md", "# Agent\n")
        os.chmod(p, 0o600)
        self.pin(p)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_14_rule_text_is_client_neutral_and_complete(self):
        self.assertIn("## FULL-READ, NO-SKIP RULE (binding for every agent)", BODY)
        for n in range(1, 8):
            self.assertRegex(BODY, r"(?m)^%d\. [A-Z]" % n)
        for banned in ("Trainer", "Dr.", "Trevor"):
            self.assertNotIn(banned, BODY)

    def test_15_rule_copies_identical(self):
        a = open(RULE, "rb").read()
        b = open(os.path.join(REPO, "scripts", "full-read-no-skip-rule.md"), "rb").read()
        self.assertEqual(a, b, "scripts/ copy of the rule drifted from shared-utils/")

    def test_16_repo_root_agents_md_is_pinned(self):
        r = run("--file", os.path.join(REPO, "AGENTS.md"), "--check", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_17_multiple_runs_converge_after_chaos(self):
        p = self.mk("a/AGENTS.md", "# Agent\n")
        for i in range(4):
            self.pin(p)
            with open(p, "a") as fh:
                fh.write("\nappend %d\n" % i)
            t = self.rd(p)
            with open(p, "w") as fh:
                fh.write("prepend %d\n" % i + t)
        self.pin(p)
        self.assertPinned(self.rd(p))
        self.assertEqual(self.pin(p).stdout.count("ALREADY"), 1)


class ConsumerTests(unittest.TestCase):
    def test_dedup_keeps_both_blocks(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "AGENTS.md")
            with open(p, "w") as fh:
                fh.write("# A\n\n")
            run("--file", p, env={"OC_ROOT": d})
            r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "scripts", "dedup-agents-md.py"),
                                "--file", p, "--apply", "--no-backup"], capture_output=True, text=True)
            if r.returncode not in (0,):
                r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "scripts", "dedup-agents-md.py"),
                                    "--file", p, "--apply"], capture_output=True, text=True)
            t = open(p, encoding="utf-8").read()
            self.assertEqual(t.count(pinner.TOP_BEGIN), 1, r.stdout + r.stderr)
            self.assertEqual(t.count(pinner.BOTTOM_BEGIN), 1, r.stdout + r.stderr)
            self.assertEqual(t.count("## FULL-READ, NO-SKIP RULE"), 2, r.stdout + r.stderr)

    def test_compactor_classifies_both_script_owned(self):
        src = open(os.path.join(REPO, "scripts", "compact-bootstrap.py"), encoding="utf-8").read()
        m = re.search(r"SCRIPT_OWNED_BLOCK_MARKERS = \[(.*?)\n\]", src, re.S)
        pats = re.findall(r"r'([^']+)'", m.group(1))
        for label in ("FULL-READ-NO-SKIP TOP BEGIN", "FULL-READ-NO-SKIP BOTTOM BEGIN"):
            self.assertTrue(any(re.search(p, label) for p in pats), label)

    def test_plist_template_valid(self):
        tpl = os.path.join(REPO, "platform", "mac", "full-read-pin", "com.openclaw.full-read-pin.plist.template")
        s = open(tpl, encoding="utf-8").read()
        import plistlib
        d = plistlib.loads(s.encode())
        self.assertEqual(d["StartInterval"], 300)
        self.assertIn("WatchPaths", d)
        self.assertTrue(d["RunAtLoad"])
        self.assertEqual(d["Label"], "__LABEL__")  # substituted by install-full-read-pin.sh

    def test_cron_registrar_command_mode_no_model(self):
        s = open(os.path.join(REPO, "scripts", "ensure-pipeline-crons.sh"), encoding="utf-8").read()
        m = re.search(r"_ensure_full_read_pin\(\) \{.*?\n\}\n", s, re.S)
        self.assertTrue(m)
        fn = m.group(0)
        self.assertIn("_register_command_cron", fn)
        self.assertIn("_cli_supports_command", fn)
        self.assertIn('"*/5 * * * *"', fn)
        self.assertNotIn("--model", fn)
        self.assertNotIn("announce", fn.replace("no announce", ""))
        self.assertIn('"agents-md-full-read-pin"', s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
