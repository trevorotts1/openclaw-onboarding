#!/usr/bin/env python3
"""Fable F2 (plan item 2): updater skips consolidation on converted boxes;
grown IDENTITY.md append tails move to a reference file, no loss.

Cases:
  A  _oc_already_converted: marker core-v1/retired + receipt completed=true
     -> "yes"; any piece missing -> "no". (Existing converter marker only;
     no new marker invented.)
  B  oc_convert_core_company on a converted box proves first
     (--prove-consolidated only; no plan, no apply) and records
     STATUS=consolidated only on a PASS; a failing prove falls through
     to plan/apply and never records consolidated. On a non-converted
     box it invokes as before. (U26: the marker alone never earns the
     skip -- every already-converted box still runs U26's re-head.)
  C  Grown IDENTITY fixture: head text + THREE legacy PRESERVED appends
     (real blocks= hashes, blocks in NO shared file and NO .bak-unify
     sibling -- the pruned case the old rules cannot cut). One --apply:
     head text restored intact, size back under the limit, appended
     block preserved verbatim in identity-archive/PRESERVED-tail.*.md,
     receipt row names it, whole original archived byte-identical.
     Two more --apply runs (x3 total): zero changed bytes in the
     workspace tree (receipt stamp file excluded: it restamps by design
     and _stamp_receipt_verdict writes nothing when nothing changed).
  D  A PRESERVED tail with a fake blocks= list (genuine own text) is
     never cut -- same guard as FINAL P1.

Run: python3 -I tests/unit/fable-f2-updater-skip.test.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UPDATER = REPO / "update-skills.sh"
CORE_FILES = (REPO / "23-ai-workforce-blueprint" / "scripts"
              / "core_files.py")
sys.path.insert(0, str(REPO / "23-ai-workforce-blueprint" / "scripts"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _extract_fn(source: str, name: str) -> str:
    lines = source.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(name + "() {"))
    for end in range(start + 1, len(lines)):
        if lines[end] == "}":
            return "\n".join(lines[start:end + 1])
    raise AssertionError("fn not found: " + name)


def _append_block(agent: str, stamp: str, blocks: list) -> str:
    hashes = ",".join(
        hashlib.sha256(b.strip().encode("utf-8")).hexdigest()[:16]
        for b in blocks)
    return ("<!-- PRESERVED FROM %s AGENTS.md (unification %s) "
            "blocks=%s -->\n%s\n" % (agent, stamp, hashes,
                                    "\n\n".join(blocks)))


def _tree_hashes(root: Path, exclude=()):
    out = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = str(path.relative_to(root))
        if rel in exclude:
            continue
        out[rel] = _sha(path.read_bytes())
    return out


class AlreadyConverted(unittest.TestCase):
    def _run_gate(self, td: Path, marker: bool, completed):
        root = td / "box"
        (root / "workspace").mkdir(parents=True)
        state = {"companySlug": "t"}
        if marker:
            state.update({"rosterModel": "core-v1",
                          "coreCompanyPhase": "retired"})
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps(state))
        rec = {} if completed is None else {"completed": completed}
        (root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps(rec))
        src = UPDATER.read_text(encoding="utf-8")
        inc = td / "gate.sh"
        inc.write_text(
            "_oc_root_dir() { printf '%s'; }\n" % root
            + _extract_fn(src, "_oc_already_converted")
            + "\n_oc_already_converted\n")
        env = dict(os.environ, HOME=str(td / "home"))
        (td / "home").mkdir(exist_ok=True)
        r = subprocess.run(["bash", str(inc)], capture_output=True,
                           text=True, env=env, check=False)
        return r.stdout.strip(), r.returncode, r.stderr

    def test_marker_plus_completed_is_yes(self):
        with tempfile.TemporaryDirectory() as td:
            word, rc, err = self._run_gate(Path(td), True, True)
            self.assertEqual(word, "yes", err)
            self.assertEqual(rc, 0, err)

    def test_each_missing_piece_is_no(self):
        for marker, completed in ((True, False), (True, None),
                                  (False, True), (False, None)):
            with tempfile.TemporaryDirectory() as td:
                word, rc, err = self._run_gate(Path(td), marker, completed)
                self.assertEqual(word, "no", (marker, completed, err))


class ConvertSkip(unittest.TestCase):
    """B: converted box -> prove only, skip on PASS; else invoked."""

    def _drive(self, td: Path, converted: bool, prove_ok: bool = True):
        src = UPDATER.read_text(encoding="utf-8")
        home = td / "home"
        root = td / "box"
        skills = td / "skills"
        (skills / "23-ai-workforce-blueprint" / "scripts").mkdir(parents=True)
        (root / "workspace").mkdir(parents=True)
        (td / "bin").mkdir()
        fake = td / "bin" / "openclaw"
        fake.write_text("#!/usr/bin/env bash\nexit 0\n")
        fake.chmod(0o755)
        conv = skills / "23-ai-workforce-blueprint" / "scripts" / \
            "core-company-convert.py"
        conv.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "open(os.environ['FAKE_LOG'], 'a').write(' '.join(sys.argv[1:])"
            " + '\\n')\n"
            "if '--prove-consolidated' in sys.argv:\n"
            "    if os.environ.get('FAKE_PROVE_OK') == '1':\n"
            "        print('PROVE-CONSOLIDATED: PASS (9/9)')\n"
            "        raise SystemExit(0)\n"
            "    print('PROVE-CONSOLIDATED: FAIL (8/9)')\n"
            "    raise SystemExit(1)\n"
            "print('core-convert: STATUS=work live=3 expected=3 "
            "added=0 retired=0 kept=0 reason=-')\n"
            "raise SystemExit(0 if '--help' in sys.argv else 1)\n")
        conv.chmod(0o755)
        if converted:
            (root / "workspace" / ".workforce-build-state.json").write_text(
                json.dumps({"rosterModel": "core-v1",
                            "coreCompanyPhase": "retired"}))
            (root / "workspace" / ".core-company-convert.receipt.json"
             ).write_text(json.dumps({"completed": True}))
        script = td / "step.sh"
        script.write_text(
            "set -u\n"
            "_OC_CC_STATUS=''; _OC_CC_LIVE=''; _OC_CC_EXPECTED=''\n"
            "_oc_root_dir() { printf '%s'; }\n" % root
            + _extract_fn(src, "_oc_already_converted") + "\n"
            + _extract_fn(src, "_oc_cc_field") + "\n"
            + _extract_fn(src, "oc_run_warn") + "\n"
            + _extract_fn(src, "oc_convert_core_company") + "\n"
            + "oc_convert_core_company convert\n"
            + "printf 'STATUS=%s\\n' \"$_OC_CC_STATUS\"\n")
        (home / ".openclaw").mkdir(parents=True)
        env = {
            "FAKE_PROVE_OK": "1" if prove_ok else "0",
            "HOME": str(home), "PATH": str(td / "bin") + ":" + os.environ["PATH"],
            "SKILLS_DIR": str(skills), "OC_CONFIG": str(root),
            "LOG_FILE": str(td / "roll.log"), "FAKE_LOG": str(td / "fake.log"),
            "TMPDIR": str(td),
        }
        log = td / "fake.log"
        r = subprocess.run(["bash", str(script)], capture_output=True,
                           text=True, env=env, check=False)
        invoked = log.read_text() if log.exists() else ""
        return r.stdout, r.stderr, invoked

    def test_converted_box_proves_then_skips_apply(self):
        with tempfile.TemporaryDirectory() as td:
            out, err, invoked = self._drive(Path(td), converted=True)
            lines = [ln for ln in invoked.splitlines() if ln]
            self.assertTrue(any("--prove-consolidated" in ln for ln in lines), invoked + err)
            self.assertFalse(any("--apply" in ln for ln in lines), invoked + err)
            self.assertIn("STATUS=consolidated", out)

    def test_converted_box_with_failing_prove_applies_and_never_records_consolidated(self):
        with tempfile.TemporaryDirectory() as td:
            out, err, invoked = self._drive(Path(td), converted=True, prove_ok=False)
            self.assertIn("--prove-consolidated", invoked, invoked + err)
            self.assertIn("--apply", invoked, invoked + err)
            self.assertNotIn("STATUS=consolidated", out, out + err)
            self.assertIn("STATUS=failed", out, out + err)

    def test_unconverted_box_still_invokes_converter(self):
        with tempfile.TemporaryDirectory() as td:
            out, err, invoked = self._drive(Path(td), converted=False)
            self.assertNotEqual(invoked, "", out + err)


class GrownIdentity(unittest.TestCase):
    def _box(self, td: Path):
        # Reuse test_core_files.Box shape minimally (same flags/layout).
        root = td / "box"
        root.mkdir(parents=True)
        depts = root / "departments"
        depts.mkdir()
        ceo_ws = root / "ceo"
        ceo_ws.mkdir()
        shared = "## SHARED RULE\n\nShared paragraph stays shared.\n"
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (ceo_ws / name).write_text(shared, encoding="utf-8")
        state = root / ".workforce-build-state.json"
        state.write_text(json.dumps({"companySlug": "testco"}))
        ws = depts / "marketing-growth"
        ws.mkdir(parents=True)
        for name in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (ws / name).write_text(shared, encoding="utf-8")
        config = root / "openclaw.json"
        config.write_text(json.dumps({"agents": {"entries": {
            "main": {"workspace": str(ceo_ws),
                     "subagents": {"allowAgents": ["*"]}},
            "dept-marketing-growth": {"workspace": str(ws)},
        }}, "tools": {"sessions": {"visibility": "all"},
                      "agentToAgent": {"enabled": True, "allow": ["*"]}}}))
        return root, ws, state, config

    def _run_apply(self, root, state, config, td):
        env = dict(os.environ, HOME=str(td / "home"), TMPDIR=str(td / "tmp"))
        (td / "home").mkdir(exist_ok=True)
        (td / "tmp").mkdir(exist_ok=True)
        return subprocess.run(
            [sys.executable, "-I", "-B", str(CORE_FILES), "--root",
             str(root), "--state", str(state), "--config", str(config),
             "--apply"], capture_output=True, text=True, env=env, check=False)

    def test_grown_identity_moves_tail_and_pass2_zero_changed(self):
        with tempfile.TemporaryDirectory() as td_:
            td = Path(td_)
            root, ws, state, config = self._box(td)
            head = "# Head\n\nUnique persona line GROWN-111.\n"
            # One blank-line block each: the old writer split on blank
            # lines and hashed each such block into blocks=.
            blocks = ["## OLD SHARED RULE %d -- Old divergent paragraph "
                      "number %d long enough to matter here." % (i, i)
                      for i in range(12)]
            grown = head
            for n in range(3):  # x3 legacy appends, one per old roll
                grown += "\n" + _append_block(
                    "marketing-growth", "2026010%dT000000Z" % n,
                    ["%s (copy %d)" % (b, n) for b in blocks]) + "\n"
            identity = ws / "IDENTITY.md"
            identity.write_text(grown, encoding="utf-8")
            original = identity.read_bytes()
            self.assertGreater(len(grown), 1200)

            r = self._run_apply(root, state, config, td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            after = identity.read_text(encoding="utf-8")
            self.assertIn("Unique persona line GROWN-111.", after)
            self.assertNotIn("<!-- PRESERVED FROM", after)
            self.assertNotIn("Old divergent paragraph", after)
            self.assertLessEqual(len(after), 1200, after[:200])

            refs = sorted((ws / "identity-archive").glob("PRESERVED-tail.*.md"))
            self.assertEqual(len(refs), 1, [str(p) for p in refs])
            ref = refs[0].read_text(encoding="utf-8")
            tail = grown[grown.index("<!-- PRESERVED FROM"):]
            self.assertEqual(ref, tail, "appended block preserved verbatim")
            self.assertEqual(
                _sha(refs[0].read_bytes()), _sha(tail.encode("utf-8")))

            receipt = json.loads(
                (root / ".core-files.receipt.json").read_text())
            row = receipt["files"][str(identity)]
            self.assertEqual(Path(row["archive"]).read_bytes(), original)
            self.assertEqual(_sha(original), row["sha256"])
            self.assertEqual(row.get("preserved_tail"), str(refs[0]))

            # x3 total applies: runs 2 and 3 change zero bytes on disk
            # (receipt restamp excluded by design; see module docstring).
            before = _tree_hashes(root, exclude={".core-files.receipt.json"})
            for _ in range(2):
                r = self._run_apply(root, state, config, td)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(
                _tree_hashes(root, exclude={".core-files.receipt.json"}),
                before)

            # Rollback restores the grown original byte for byte.
            env = dict(os.environ, HOME=str(td / "home"))
            rb = subprocess.run(
                [sys.executable, "-I", "-B", str(CORE_FILES), "--root",
                 str(root), "--state", str(state), "--config", str(config),
                 "--rollback"], capture_output=True, text=True, env=env,
                check=False)
            self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
            self.assertEqual(identity.read_bytes(), original)

    def test_fake_marker_own_text_never_cut(self):
        with tempfile.TemporaryDirectory() as td_:
            td = Path(td_)
            root, ws, state, config = self._box(td)
            own = "\n\n".join(
                "Unique persona passage number %d." % i for i in range(60))
            identity = ws / "IDENTITY.md"
            identity.write_text(
                "# Head\n\n<!-- PRESERVED FROM marketing-growth AGENTS.md "
                "(unification 20260101T000000Z) blocks=abc123 -->\n"
                + own + "\n", encoding="utf-8")
            r = self._run_apply(root, state, config, td)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            after = identity.read_text(encoding="utf-8")
            self.assertIn("Unique persona passage number 59.", after)
            self.assertIn("<!-- PRESERVED FROM", after)
            self.assertFalse(
                list((ws / "identity-archive").glob("PRESERVED-tail.*.md"))
                if (ws / "identity-archive").exists() else False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
