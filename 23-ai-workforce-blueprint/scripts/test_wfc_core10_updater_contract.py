#!/usr/bin/env python3
"""CORE-10 contract: the command lines update-skills.sh runs against the
23-ai-workforce-blueprint / shared-utils python tools are accepted by those tools.

Why this exists (ONB-COREFLAG, 2026-12-08): the updater called
``core-company-convert.py --check``; that tool has no ``--check`` option, argparse
exited 2, the updater printed "check returned rc=2 -- roll continues" and the
add and retire phases never ran on any box. Every unit test passed because each
side was tested alone. This test runs the updater's OWN function against the
REAL tool, in a sandbox root, and compares the updater's flags with each tool's
declared flags.

Run: ``python3 -I test_wfc_core10_updater_contract.py`` (no network, no real HOME,
no real OpenClaw; an ``openclaw`` stub and a throwaway root are built here).

Cases:
  1. every ``--flag`` on every ``python3 "$TOOL" ...`` line of update-skills.sh
     exists in that tool's source (static; the audit across the whole updater).
  2. the updater's add step really adds the heads on a 54-agent fixture, and a
     second add changes nothing (idempotent).
  3. the updater's retire step really retires the allow-listed agents, keeps
     every protected one, deletes no file, and a second retire changes nothing.
  4. check mode and OC_CORE_COMPANY=off write nothing.
  5. a tool failure (rc != 0) is reported, never applied.
  6. no tool invocation the updater made during the run was rejected by argparse.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
UPDATER = Path(os.environ.get("UPDATER_UNDER_TEST") or (REPO / "update-skills.sh"))
sys.path.insert(0, str(HERE))
import test_wfc_core09_convert as core09  # noqa: E402  (fixture builder reused, not copied)

FN = "oc_convert_core_company"


def updater_text():
    return UPDATER.read_text(encoding="utf-8", errors="replace")


def function_source(name):
    text = updater_text()
    match = re.search(r"^%s\(\) \{\n.*?^\}\n" % re.escape(name), text, re.S | re.M)
    if not match:
        raise AssertionError("function %s not found in %s" % (name, UPDATER))
    return match.group(0)


def logical_lines(text):
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        start, txt = i, lines[i]
        while txt.rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1
            txt = txt.rstrip()[:-1] + " " + lines[i].strip()
        yield start, lines, txt
        i += 1


class StaticAudit(unittest.TestCase):
    def tool_sources(self, base):
        out = []
        for root in ("23-ai-workforce-blueprint", "shared-utils", "scripts", "32-command-center-setup"):
            for path in (REPO / root).rglob(base):
                if "tests" not in path.parts and "node_modules" not in path.parts:
                    out.append(path)
        return out

    def test_1_every_flag_the_updater_passes_exists_in_the_tool(self):
        problems, checked = [], 0
        for start, lines, txt in logical_lines(updater_text()):
            if lines[start].lstrip().startswith("#"):
                continue
            call = re.search(r'python3 (?:-I )?"\$\{?([A-Za-z_]+)\}?(/[^"]*\.py)?"', txt)
            if not call:
                continue
            flags = set(re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", txt))
            if not flags:
                continue
            base = call.group(2).split("/")[-1] if call.group(2) else None
            if base is None:
                for k in range(start, max(0, start - 80), -1):
                    found = re.search(r'/([A-Za-z0-9_.-]+\.py)"', lines[k])
                    if found and not lines[k].lstrip().startswith("#") and "python3" not in lines[k]:
                        base = found.group(1)
                        break
            if base is None:
                problems.append("line %d: cannot tell which tool is called: %s" % (start + 1, txt.strip()[:120]))
                continue
            sources = self.tool_sources(base)
            if not sources:
                continue  # a tool this repo does not ship (a client-side file)
            for src in sources:
                body = src.read_text(encoding="utf-8", errors="replace")
                for flag in sorted(flags):
                    checked += 1
                    if ('"%s"' % flag) not in body and ("'%s'" % flag) not in body:
                        problems.append("update-skills.sh line %d passes %s to %s, which has no such option"
                                        % (start + 1, flag, src.relative_to(REPO)))
        self.assertGreater(checked, 40, "the audit looked at too few flags to mean anything")
        self.assertEqual(problems, [])


class UpdaterAgainstTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="core10-contract-"))
        cls.bin = cls.tmp / "bin"
        cls.bin.mkdir()
        cls.mac = core09.build_tree(cls.tmp / "mac" / ".openclaw", cls.bin)
        cls.log = cls.tmp / "python3.calls"
        real = shutil.which("python3") or sys.executable
        shim = cls.bin / "python3"
        # Records every python3 call the updater makes and its exit status, then runs the real one.
        shim.write_text(
            '#!/bin/sh\n"%s" "$@"\nrc=$?\nprintf "%%s\\t%%s\\n" "$rc" "$*" >> "%s"\nexit $rc\n' % (real, cls.log),
            encoding="utf-8")
        shim.chmod(0o755)
        cls.fn_file = cls.tmp / "fn.sh"
        cls.fn_file.write_text(function_source(FN), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_updater(self, root, step, extra_env=None, onboarding=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("OC_") and k != "OPENCLAW_ROOT"}
        env.update({
            "HOME": str(self.tmp / "mac"),
            "PATH": str(self.bin) + os.pathsep + env.get("PATH", ""),
            "OPENCLAW_ROOT": str(root),
            "STUB_BOX": str(root),
            "ONBOARDING_DIR": str(onboarding or REPO),
            "LOG_FILE": str(self.tmp / "roll.log"),
        })
        env.update(extra_env or {})
        proc = subprocess.run(["bash", "-c", 'set -euo pipefail; source "%s"; %s %s' % (self.fn_file, FN, step)],
                              capture_output=True, text=True, timeout=300, env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def fresh(self, name):
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.mac, dst)
        state_path = dst / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["companyRoot"] = str(self.tmp / name / "zhc" / "acme")
        state["commandCenterRoot"] = str(self.tmp / name / "command-center")
        cc = Path(state["commandCenterRoot"]) / "src" / "lib" / "routing"
        cc.mkdir(parents=True, exist_ok=True)
        (cc / "executor-runtime.ts").write_text(
            "export const DEPARTMENT_HEAD_FALLBACK = 'core-v1';\n", encoding="utf-8")
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return dst

    def entries(self, root):
        return json.loads((root / "openclaw.json").read_text(encoding="utf-8"))["agents"]["entries"]

    def files(self, root):
        return {rel for rel in core09.sha_tree(root)}

    def test_2_add_runs_and_is_idempotent(self):
        root = self.fresh("add")
        before = set(self.entries(root))
        out = self.run_updater(root, "add")
        self.assertNotIn("check returned rc=", out)
        self.assertIn("add: done", out)
        after = set(self.entries(root))
        added = after - before
        self.assertIn("dept-marketing-growth", added)
        self.assertIn("dept-general-task", added)
        self.assertEqual(before - after, set(), "add retires nothing")
        state = json.loads((root / "workspace" / ".workforce-build-state.json").read_text())
        self.assertEqual(state.get("rosterModel"), "core-v1")
        snapshot = core09.sha_tree(root)
        out2 = self.run_updater(root, "add")
        self.assertIn("add: already", out2)
        self.assertEqual(snapshot, core09.sha_tree(root), "a second add wrote something")

    def test_3_retire_runs_and_is_idempotent(self):
        root = self.fresh("retire")
        self.run_updater(root, "add")
        live_before = self.entries(root)
        files_before = self.files(root)
        out = self.run_updater(root, "retire")
        self.assertNotIn("check returned rc=", out)
        self.assertIn("retire: done", out)
        live_after = self.entries(root)
        retired = set(live_before) - set(live_after)
        self.assertTrue(retired, "retire removed nothing from the live roster")
        for kept in ("main", "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                     "dept-master-orchestrator", "dept-general-task", "buzz", "dept-graphics",
                     "dept-video", "dept-marketing-growth"):
            self.assertIn(kept, live_after, "%s must stay" % kept)
        self.assertEqual(files_before - self.files(root), set(), "retire deleted a file")
        receipt = json.loads((root / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertEqual({row["id"] for row in receipt["retired"] if row.get("done")}, retired)
        snapshot = core09.sha_tree(root)
        out2 = self.run_updater(root, "retire")
        self.assertIn("retire: already", out2)
        self.assertEqual(snapshot, core09.sha_tree(root), "a second retire wrote something")

    def test_4_check_mode_and_off_write_nothing(self):
        root = self.fresh("check")
        snapshot = core09.sha_tree(root)
        out = self.run_updater(root, "add", {"OC_CORE_COMPANY": "check"})
        self.assertIn("would add", out)
        self.assertNotIn("rc=", out)
        self.assertEqual(self.run_updater(root, "add", {"OC_CORE_COMPANY": "off"}), "")
        self.assertEqual(snapshot, core09.sha_tree(root))

    def test_5_a_tool_failure_is_reported_and_never_applied(self):
        fake = self.tmp / "fake-onboarding"
        script = fake / "23-ai-workforce-blueprint" / "scripts"
        script.mkdir(parents=True)
        (script / "core-company-convert.py").write_text(
            "import sys\nopen(sys.argv[0] + '.args', 'a').write(' '.join(sys.argv[1:]) + '\\n')\nsys.exit(1)\n",
            encoding="utf-8")
        root = self.fresh("fail")
        snapshot = core09.sha_tree(root)
        out = self.run_updater(root, "add", {"SKILLS_DIR": str(self.tmp / "none")}, onboarding=fake)
        self.assertIn("check returned rc=1", out)
        self.assertEqual(snapshot, core09.sha_tree(root))
        calls = (script / "core-company-convert.py.args").read_text().split("\n")
        self.assertNotIn("--apply", " ".join(calls), "a failed check must never lead to an apply")

    def test_6_no_invocation_was_rejected_by_argparse(self):
        root = self.fresh("argparse")
        self.run_updater(root, "add")
        self.assertTrue(self.log.is_file(), "no python3 calls were recorded")
        converter_calls = [line for line in self.log.read_text().split("\n") if "core-company-convert.py" in line]
        self.assertTrue(converter_calls, "the updater never ran the converter")
        rejected = [line for line in converter_calls if line.split("\t")[0] == "2"]
        self.assertEqual(rejected, [], "argparse rejected the updater's own command line")


if __name__ == "__main__":
    unittest.main(verbosity=2)
