#!/usr/bin/env python3
"""K11 pin-blind writers: plugin blocks honour pin, gateway restart skips
under foreign pin, ready-check ignores r1-carry custom folders.

FAIL base / PASS head shape: each test extracts REAL code from
update-skills.sh / scripts/ready-check.py, never reimplements.
Run: python3 -I tests/unit/k11-pin-blind-writers.test.py
"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UPDATER = REPO / "update-skills.sh"
INSTALLER = REPO / "install.sh"
READY = REPO / "scripts" / "ready-check.py"

def extract_brace(text, name):
    i = text.index(name + "() {")
    j = text.index("{", i); depth = 0; k = j
    while k < len(text):
        if text[k] == "{": depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0: return text[i:k+1]
        k += 1
    raise AssertionError("no close for " + name)

def find_python_block(text, marker, start=0):
    """Return (indent, block) of first <<'PY' heredoc whose body contains marker."""
    m = re.search(r"(?m)^([ \t]*)python3[^\n]*<<'PY'\n", text[start:])
    while m:
        s = start + m.end(); e = text.index("\nPY\n", s) if "\nPY\n" in text[s:] else text.index("\nPY", s)
        block = text[s:e]
        if marker in block: return m.group(1), block
        start = s + e - s
        m = re.search(r"(?m)^([ \t]*)python3[^\n]*<<'PY'\n", text[start:])
    raise AssertionError("block not found: " + marker)

def find_gw_block(text):
    """Segment from '# Conditional gateway restart' to the '# else' unchanged echo."""
    s = text.index("# Conditional gateway restart")
    e = text.index('echo "  ℹ Routing config unchanged', s)
    e = text.index("\n  fi\n", e) + len("\n  fi\n")
    return text[s:e]

class K11(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="k11-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.home = self.tmp / "livehome"; (self.home / ".openclaw").mkdir(parents=True)
        (self.home / ".openclaw" / "openclaw.json").write_text(json.dumps({"plugins": {}}))
        self.pin = self.tmp / "copy"; self.pin.mkdir()
        (self.pin / "openclaw.json").write_text(json.dumps({"plugins": {}}))
        self.live_before = (self.home / ".openclaw" / "openclaw.json").read_bytes()
        self.updater_text = UPDATER.read_text()
        self.installer_text = INSTALLER.read_text()

    def run_extracted(self, text, marker, env_extra, label):
        indent, block = find_python_block(text, marker)
        # strip leading indent (heredoc body already column-0 compatible; keep as-is)
        script = self.tmp / (label + ".py"); script.write_text(block)
        env = dict(os.environ); env.update(env_extra)
        r = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True, env=env, timeout=30)
        return r

    def base_env(self):
        return {"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}

    # (a) plugin blocks write ONLY pin config
    def check_plugin(self, text, marker, label, bak_suffix):
        env = self.base_env(); env["OC_JSON"] = str(self.pin / "openclaw.json")
        env["OPENCLAW_ROOT"] = str(self.pin)
        r = self.run_extracted(text, marker, env, label)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual((self.home / ".openclaw" / "openclaw.json").read_bytes(), self.live_before,
                         label + ": live config mutated under pin")
        pin_cfg = json.loads((self.pin / "openclaw.json").read_text())
        pid = "ceo-routing-doctrine" if "ceo" in label else "agent-exchange-telemetry"
        self.assertTrue(pin_cfg["plugins"]["entries"][pid]["enabled"], label + ": pin not enabled")
        baks = list(self.pin.glob("openclaw.json.bak.*" + bak_suffix + "*"))
        self.assertTrue(baks, label + ": backup not beside pin config: " + str(list(self.pin.glob('*'))))
        live_baks = list((self.home / ".openclaw").glob("openclaw.json.bak.*"))
        self.assertFalse(live_baks, label + ": backup beside LIVE config")

    def test_a_ceo_updater_pin(self): self.check_plugin(self.updater_text, "ceo-routing-doctrine enabled", "ceo-upd", "ceo-doctrine")
    def test_a_telemetry_updater_pin(self): self.check_plugin(self.updater_text, "agent-exchange-telemetry enabled", "xet-upd", "xet")
    def test_a_ceo_installer_pin(self): self.check_plugin(self.installer_text, "ceo-routing-doctrine enabled", "ceo-ins", "ceo-doctrine")
    def test_a_telemetry_installer_pin(self): self.check_plugin(self.installer_text, "agent-exchange-telemetry enabled", "xet-ins", "xet")

    def check_plugin_unpinned(self, text, marker, label):
        env = self.base_env()
        env.pop("OC_JSON", None); env.pop("OPENCLAW_ROOT", None); env.pop("OC_ROOT", None); env.pop("OC_CONFIG", None)
        r = self.run_extracted(text, marker, env, label)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        cfg = json.loads((self.home / ".openclaw" / "openclaw.json").read_text())
        pid = "ceo-routing-doctrine" if "ceo" in label else "agent-exchange-telemetry"
        self.assertTrue(cfg["plugins"]["entries"][pid]["enabled"], label + ": unpinned live not enabled")

    def test_a_unpinned_identity(self):
        self.check_plugin_unpinned(self.updater_text, "ceo-routing-doctrine enabled", "ceo-live")
        # reset live for telemetry unpinned run freshness (second block reads same file fine)
        self.check_plugin_unpinned(self.installer_text, "agent-exchange-telemetry enabled", "xet-live")

    # (b) gateway restart segment
    def run_gw(self, pin_root):
        seg = find_gw_block(self.updater_text)
        helpers = []
        for fn in ("_oc_bound_pin", "_registry_parity_ocjson", "_oc_parity_refused_marker", "_oc_repair_retiring_conflicts"):
            helpers.append(extract_brace(self.updater_text, fn))
        stubdir = self.tmp / "bin"; stubdir.mkdir(exist_ok=True)
        log = self.tmp / "openclaw-calls.log"; log.write_text("")
        stub = stubdir / "openclaw"
        stub.write_text("#!/bin/sh\necho \"openclaw $*\" >> \"%s\"\nexit 0\n" % log); stub.chmod(0o755)
        script = self.tmp / "gw.sh"
        head = "set -uo pipefail\n"
        head += 'HOME="%s"\nexport HOME\n' % self.home
        head += 'OC_JSON="%s/openclaw.json"\n' % (pin_root or (self.home / ".openclaw"))
        head += 'OC_ROOT="%s"\n' % (pin_root or (self.home / ".openclaw"))
        if pin_root:
            head += 'OPENCLAW_ROOT="%s"\n_OC_GIVEN_BOX_PIN="%s"\nexport OPENCLAW_ROOT\n' % (pin_root, pin_root)
        else:
            head += '_OC_GIVEN_BOX_PIN=""\nOPENCLAW_ROOT=""; OC_CONFIG=""\n'
        head += '_OC_CONFIG_HASH_BEFORE="beforehash"\n_OC_CONFIG_HASH_AFTER=""\nOC_JSON_EXPORTED=1\n'
        head += 'export OC_JSON OC_ROOT\nPATH="%s:$PATH"\n' % stubdir
        body = head + "\n".join(helpers) + "\n" + seg + "\n"
        script.write_text(body)
        r = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60)
        return r, log.read_text()

    def _prepare_gw_hashes(self):
        pass  # segment recomputes AFTER from OC_JSON file; before-hash mismatch needs differing file

    def test_b_pin_skips_restart_loud(self):
        # make pin config differ from before-hash: segment hashes OC_JSON (pin) -> md5 != beforehash
        r, calls = self.run_gw(str(self.pin))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("K11", r.stdout + r.stderr)
        self.assertNotIn("openclaw gateway restart", calls)

    def test_b_unpinned_calls_stub(self):
        r, calls = self.run_gw("")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("openclaw gateway restart", calls)

    # (c) ready-check custom_folders carry skip
    def test_c_r1carry_no_fail_real_custom_fails(self):
        # build minimal box via importing ready-check functions directly (same function both sides)
        rc_dir = self.tmp / "box"; dept = rc_dir / "departments"; dept.mkdir(parents=True)
        for d in ("creative-media",):
            (dept / d).mkdir(); (dept / d / "how-to.md").write_text("sop\n")
        (dept / "r1-carry").mkdir(); (dept / "r1-carry" / "x.md").write_text("carried\n")
        (dept / "my-custom").mkdir(); (dept / "my-custom" / "how-to.md").write_text("custom\n")
        (rc_dir / "openclaw.json").write_text(json.dumps({"agents": {"entries": {}, "list": []}}))
        # import module without running main
        import importlib.util
        spec = importlib.util.spec_from_file_location("readycheck", str(READY))
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
        cf = mod.custom_folders([dept])
        self.assertNotIn("r1-carry", cf, "r1-carry counted as custom folder")
        self.assertIn("my-custom", cf)
        # simulate verify loop faithfully: BEFORE snapshot taken with HEAD
        # code never records r1-carry, so a migrated box (folder moved to
        # carry home, gone from top level) cannot FAIL on it; a real custom
        # folder removed after snapshot still FAILs.
        before_cf = mod.custom_folders([dept])  # snapshot side, same function
        self.assertNotIn("r1-carry", before_cf)
        # migrate: r1-carry leaves top level (to workspace/memory home)
        shutil.rmtree(dept / "r1-carry")
        after_cf = mod.custom_folders([dept])
        migrated_fails = [n for n, c in before_cf.items() if n not in after_cf]
        self.assertEqual(migrated_fails, [], "migrated r1-carry must not FAIL")
        # real custom removal still FAILs
        shutil.rmtree(dept / "my-custom")
        after2 = mod.custom_folders([dept])
        removed_fails = [n for n, c in before_cf.items() if n not in after2]
        self.assertEqual(removed_fails, ["my-custom"], "real custom gone must FAIL")

if __name__ == "__main__":
    unittest.main(verbosity=2)
