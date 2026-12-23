#!/usr/bin/env python3
"""R1 retention updater gate: due sweep defeats the already-converted skip.

Extracts _oc_already_converted, _oc_retired_sweep_due and
oc_convert_core_company from update-skills.sh (same extraction style as
tests/unit/fable-f2-updater-skip.test.py) into a temp include and runs
them against fixture roots. Cases:
  due      converted box + 3-day .moved-at + a resolved Z01 obligation ->
           gate answers "yes" (sweep due) and oc_convert_core_company
           INVOKES the converter beyond the prove pass (U26).
  held     converted box + 3-day .moved-at + an unresolved obligation ->
           "no", only --prove-consolidated invoked (bytes held, not work;
           U26: the skip is earned by a passing prove, never the marker).
  archive  converted box + 3-day .moved-at + state 'archive' (unclassified)
           -> "yes", converter invoked beyond prove (D1: classify first).
  fresh    converted box + 1h stamp -> gate "no", prove only.
  nostamp  converted box + folder without stamp -> "no", prove only.
  malformed converted box + garbage stamp -> "no", prove only.
  symlink  stamp via symlinked folder in agents-retired -> "no".
Run: python3 -I tests/unit/r1-retention-updater-skip.test.py
"""
from __future__ import annotations
import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UPDATER = REPO / "update-skills.sh"

def _extract_fn(source, name):
    lines = source.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(name + "() {"))
    for end in range(start + 1, len(lines)):
        if lines[end] == "}":
            return "\n".join(lines[start:end + 1])
    raise AssertionError("fn not found: " + name)

def _stamp(folder, epoch):
    folder.mkdir(parents=True, exist_ok=True)
    iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))
    (folder / ".moved-at").write_text("%s\n%d\n" % (iso, int(epoch)), encoding="utf-8")
    (folder / "keep.txt").write_text("x\n", encoding="utf-8")


def _resolved():
    """Z01 settled obligation row shape (mirrors the converter receipt)."""
    return {"id": "dept-old", "frozen_at": "2026-12-01T00:00:00Z",
            "files": [{"rel": "MEMORY.md", "type": "file", "bytes": 3,
                       "sha256": "0" * 64}],
            "state": "proven_restore"}


def _obligations(root, rows):
    """Merge Z01 obligation rows into the retired receipt."""
    path = root / "workspace" / ".agents-retired-folders.receipt.json"
    rec = json.loads(path.read_text()) if path.is_file() else {}
    rec.setdefault("obligations", {}).update(rows)
    path.write_text(json.dumps(rec), encoding="utf-8")

class SweepDueGate(unittest.TestCase):
    def _box(self, td, kind):
        root = td / "box"
        (root / "workspace").mkdir(parents=True)
        (root / "agents").mkdir(parents=True)
        state = {"companySlug": "t", "rosterModel": "core-v1",
                 "coreCompanyPhase": "retired"}
        (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(state))
        (root / "workspace" / ".core-company-convert.receipt.json").write_text(
            json.dumps({"completed": True}))
        now = time.time()
        if kind == "due":
            _stamp(root / "agents-retired" / "dept-old", now - 3 * 86400)
            _obligations(root, {"dept-old": _resolved()})
        elif kind == "archive":
            _stamp(root / "agents-retired" / "dept-archive", now - 3 * 86400)
            _obligations(root, {"dept-archive": {"id": "dept-archive",
                                              "frozen_at": "2026-12-01T00:00:00Z",
                                              "files": [{"rel": "MEMORY.md", "type": "file",
                                                         "bytes": 3, "sha256": "0" * 64}],
                                              "state": "archive"}})
        elif kind == "held":
            # Z01: aged + parseable but the obligation is unresolved -> held,
            # so the converter has nothing to sweep and the skip must hold.
            _stamp(root / "agents-retired" / "dept-held", now - 3 * 86400)
            _obligations(root, {"dept-held": {"id": "dept-held",
                                              "frozen_at": "2026-12-01T00:00:00Z",
                                              "files": [{"rel": "MEMORY.md", "type": "file",
                                                         "bytes": 3, "sha256": "0" * 64}],
                                              "state": "unresolved",
                                              "held_reason": "no-surviving-copy"}})
        elif kind == "fresh":
            _stamp(root / "agents-retired" / "dept-new", now - 3600)
        elif kind == "nostamp":
            d = root / "agents-retired" / "dept-nostamp"; d.mkdir(parents=True)
            (d / "keep.txt").write_text("x\n", encoding="utf-8")
        elif kind == "malformed":
            d = root / "agents-retired" / "dept-bad"; d.mkdir(parents=True)
            (d / ".moved-at").write_text("garbage\n", encoding="utf-8")
        elif kind == "symlink":
            real = td / "elsewhere"; real.mkdir()
            _stamp(real, now - 3 * 86400)
            (root / "agents-retired").mkdir(parents=True, exist_ok=True)
            (root / "agents-retired" / "dept-link").symlink_to(real)
        return root

    def _run(self, td, kind, call):
        root = self._box(td, kind)
        src = UPDATER.read_text(encoding="utf-8")
        inc = td / "gate.sh"
        body = ("_oc_root_dir() { printf '%s'; }\n_oc_cc_field() { printf 'consolidated'; }\n"
                % root)
        for fn in ("_oc_already_converted", "_oc_retired_sweep_due", "oc_convert_core_company"):
            body += _extract_fn(src, fn) + "\n"
        body += call + "\n"
        inc.write_text(body)
        env = dict(os.environ, HOME=str(td / "home"))
        (td / "home").mkdir(exist_ok=True)
        r = subprocess.run(["bash", str(inc)], capture_output=True, text=True, env=env)
        return r

    def test_due_yes_fresh_no_nostamp_no_malformed_no_symlink_no(self):
        for kind, want in (("due", "yes"), ("archive", "yes"), ("held", "no"), ("fresh", "no"),
                           ("nostamp", "no"), ("malformed", "no"), ("symlink", "no")):
            with tempfile.TemporaryDirectory() as td_s:
                td = Path(td_s)
                r = self._run(td, kind, "_oc_retired_sweep_due")
                self.assertEqual(r.stdout.strip(), want,
                                 "%s rc=%s err=%s" % (kind, r.returncode, r.stderr[-400:]))

    def test_converted_box_invokes_converter_only_when_due(self):
        for kind, invoked in (("due", True), ("archive", True), ("held", False), ("fresh", False)):
            with tempfile.TemporaryDirectory() as td_s:
                td = Path(td_s)
                root = td / "box"
                scripts = td / "skills" / "23-ai-workforce-blueprint" / "scripts"
                scripts.mkdir(parents=True)
                conv = scripts / "core-company-convert.py"
                log = td / "conv.log"
                conv.write_text(
                    "#!/usr/bin/env python3\nimport os, sys\n"
                    "open(os.environ['OC_CONV_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                    "print('PROVE-CONSOLIDATED: PASS (9/9)' if '--prove-consolidated' in sys.argv else "
                    "'core-convert: STATUS=consolidated live=1 expected=1 added=0 retired=0 kept=0 reason=-')\n")
                src = UPDATER.read_text(encoding="utf-8")
                inc = td / "gate.sh"
                body = ("_oc_root_dir() { printf '%s'; }\n"
                        "SKILLS_DIR='%s'\nEXTRACTED_DIR='%s'\nONBOARDING_DIR='%s'\n"
                        "_oc_cc_field() { printf 'consolidated'; }\n"
                        % (root, td / "skills", td / "nope", td / "nope2"))
                for fn in ("_oc_already_converted", "_oc_retired_sweep_due",
                           "oc_convert_core_company"):
                    body += _extract_fn(src, fn) + "\n"
                body += "oc_convert_core_company convert\n"
                inc.write_text(body)
                # box fixture (same shapes as _box)
                (root / "workspace").mkdir(parents=True)
                (root / "agents").mkdir(parents=True)
                (root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(
                    {"companySlug": "t", "rosterModel": "core-v1", "coreCompanyPhase": "retired"}))
                (root / "workspace" / ".core-company-convert.receipt.json").write_text(
                    json.dumps({"completed": True}))
                now = time.time()
                if kind == "due":
                    _stamp(root / "agents-retired" / "dept-old", now - 3 * 86400)
                    _obligations(root, {"dept-old": _resolved()})
                elif kind == "archive":
                    _stamp(root / "agents-retired" / "dept-archive", now - 3 * 86400)
                    _obligations(root, {"dept-archive": {"id": "dept-archive",
                                                      "frozen_at": "2026-12-01T00:00:00Z",
                                                      "files": [{"rel": "MEMORY.md",
                                                                 "type": "file",
                                                                 "bytes": 3,
                                                                 "sha256": "0" * 64}],
                                                      "state": "archive"}})
                elif kind == "held":
                    _stamp(root / "agents-retired" / "dept-held", now - 3 * 86400)
                    _obligations(root, {"dept-held": {"id": "dept-held",
                                                      "frozen_at": "2026-12-01T00:00:00Z",
                                                      "files": [{"rel": "MEMORY.md",
                                                                 "type": "file",
                                                                 "bytes": 3,
                                                                 "sha256": "0" * 64}],
                                                      "state": "unresolved",
                                                      "held_reason": "no-surviving-copy"}})
                else:
                    _stamp(root / "agents-retired" / "dept-new", now - 3600)
                env = dict(os.environ, HOME=str(td / "home"),
                           OC_CONV_LOG=str(log), OC_CORE_COMPANY="full")
                (td / "home").mkdir(exist_ok=True)
                r = subprocess.run(["bash", str(inc)], capture_output=True,
                                   text=True, env=env)
                lines = log.read_text().splitlines() if log.exists() else []
                # U26: every already-converted box proves first; the sweep
                # gate decides whether anything beyond prove runs.
                self.assertTrue(any("--prove-consolidated" in ln for ln in lines),
                                "%s never proved: %s err=%s" % (kind, lines, r.stderr[-300:]))
                ran = any("--prove-consolidated" not in ln for ln in lines)
                self.assertEqual(ran, invoked,
                                 "%s lines=%s out=%s err=%s" % (kind, lines, r.stdout[-500:], r.stderr[-500:]))

if __name__ == "__main__":
    unittest.main(verbosity=2)
