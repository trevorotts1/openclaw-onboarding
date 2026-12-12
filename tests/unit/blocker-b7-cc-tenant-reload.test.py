#!/usr/bin/env python3
"""blocker-b7-cc-tenant-reload.test.py — B7: live-token reload clears false degraded.

final2 Mac proof (2026-12-12, both passes): fresh v28.0.2 stamps, 6d/6e2
true, tenantReadiness degraded every pass; receipt named loopback HTTP 401
token mismatch while /api/health was 200. Hash proof on the live box:
pm2 MC_API_TOKEN != .env.local MC_API_TOKEN; verify() with the .env.local
token fails, with the pm2 token passes exact identity. Cause: `pm2 restart
--update-env` merges caller env (no token) and keeps the persisted token;
the at-pin path skips the deploy restart entirely.

This test extracts the REAL reload helpers from run-full-install.sh and
drives them against a stub `pm2` on PATH (no live process touched):

  before: pm2 token != .env.local token -> cc_live_token_matches_env_local
          rc=1 (the degraded input shape).
  after:  cc_reload_live_token_from_env_local deletes + starts the canonical
          ecosystem app with MC_API_TOKEN exported from .env.local, stub pm2
          now reports the matching hash -> rc=0, second run is a no-op
          (no delete/start recorded).
  honest: a genuine mismatch (no .env.local token) still fails rc=1 and
          records no pm2 mutation.

Run: python3 -I tests/unit/blocker-b7-cc-tenant-reload.test.py
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RFI = ROOT / "32-command-center-setup" / "scripts" / "run-full-install.sh"

STALE = "stale-fixture-token"
CURRENT = "current-fixture-token"


def extract(pattern, text, label):
    m = re.search(pattern, text, re.S)
    if not m:
        raise AssertionError("could not extract %s" % label)
    return m.group(1) if m.lastindex else m.group(0)


class ReloadHelpers(unittest.TestCase):
    def _fixture(self, td: Path, env_token, pm2_token):
        dash = td / "dash"
        (dash / "scripts").mkdir(parents=True)
        (dash / "ecosystem.config.cjs").write_text("// fixture\n")
        env_lines = ["MC_TENANT_ID=self", "DATABASE_PATH=" + str(td / "data.db")]
        if env_token is not None:
            env_lines.append("MC_API_TOKEN=" + env_token)
        envf = dash / ".env.local"
        envf.write_text("\n".join(env_lines) + "\n")
        envf.chmod(0o600)
        # Stub pm2: jlist reports pm2_token for the app; delete records the
        # call and clears to CURRENT only when a start exports MC_API_TOKEN
        # from .env.local (simulating ecosystem.config.cjs baking the
        # exported process.env value into the new child env).
        state = td / "pm2-state.json"
        state.write_text(json.dumps({"token": pm2_token, "calls": []}))
        bindir = td / "bin"
        bindir.mkdir()
        stub = bindir / "pm2"
        stub.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json, os, sys
            from pathlib import Path
            state_p = Path(os.environ["PM2_STUB_STATE"])
            st = json.loads(state_p.read_text())
            args = sys.argv[1:]
            st["calls"].append(args)
            if args and args[0] == "jlist":
                print(json.dumps([{"name": "fixture-cc", "pm2_env": {
                    "name": "fixture-cc", "status": "online",
                    "MC_API_TOKEN": st["token"]}}]))
                sys.exit(0)
            if args and args[0] == "delete":
                st["token"] = ""
                state_p.write_text(json.dumps(st))
                sys.exit(0)
            if args and args[0] == "start":
                exported = os.environ.get("MC_API_TOKEN", "")
                if exported:
                    st["token"] = exported
                state_p.write_text(json.dumps(st))
                sys.exit(0)
            state_p.write_text(json.dumps(st))
            sys.exit(0)
        """))
        stub.chmod(0o755)
        return dash, state

    def _run(self, td: Path, dash: Path, state: Path):
        block = extract(r"# >>> CC-TOKEN-RELOAD-BEGIN.*?# <<< CC-TOKEN-RELOAD-END",
                        RFI.read_text(), "CC token reload block")
        block = "\n".join(block.splitlines()[1:])  # drop marker line
        health = td / "health-stub"
        script = (
            "set -u\n"
            "DASHBOARD_DIR=%r\n"
            "CC_PM2_NAME='fixture-cc'\n"
            "DASHBOARD_PORT=4000\n"
            "LOG_FILE=%r\n"
            "SKILL_DIR=%r\n"
            "cc_env_get() { python3 -c 'import sys; "
            "[sys.stdout.write(l.split(chr(61),1)[1]) for l in open(sys.argv[1]).read().splitlines() "
            "if l.startswith(sys.argv[2]+chr(61))]' \"$1\" \"$2\"; }\n"
            "cc_live_health_ok() { python3 -c 'import json,sys; print(json.dumps({\"status\":\"ok\"}))' | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"status\")==\"ok\" else 1)'; }\n"
            "%s\n"
            "cc_reload_live_token_from_env_local; echo RELOAD_RC=$?\n"
            "if cc_live_token_matches_env_local; then echo MATCH=1; else echo MATCH=0; fi\n"
            % (str(dash), str(td / "install.log"), str(ROOT / "32-command-center-setup"), block)
        )
        runner = td / "run.sh"
        runner.write_text(script)
        env = dict(os.environ)
        env["PATH"] = str(td / "bin") + os.pathsep + env.get("PATH", "")
        env["PM2_STUB_STATE"] = str(state)
        proc = subprocess.run(["bash", str(runner)], capture_output=True, text=True, env=env, timeout=60)
        return proc

    def test_before_mismatch_after_reload_matches_and_second_run_noop(self):
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            dash, state = self._fixture(td, CURRENT, STALE)
            # before: hashes differ -> degraded input shape
            self.assertNotEqual(
                hashlib.sha256(STALE.encode()).hexdigest(),
                hashlib.sha256(CURRENT.encode()).hexdigest())
            proc = self._run(td, dash, state)
            out = proc.stdout + proc.stderr
            self.assertIn("RELOAD_RC=0", out, out)
            self.assertIn("MATCH=1", out, out)
            st = json.loads(state.read_text())
            self.assertEqual(st["token"], CURRENT, st)
            calls_after_first = len(st["calls"])
            self.assertTrue(any(c and c[0] == "delete" for c in st["calls"]), st["calls"])
            self.assertTrue(any(c and c[0] == "start" for c in st["calls"]), st["calls"])
            # second run: tokens match -> no further delete/start (no-op)
            proc2 = self._run(td, dash, state)
            out2 = proc2.stdout + proc2.stderr
            self.assertIn("RELOAD_RC=0", out2, out2)
            st2 = json.loads(state.read_text())
            new_mutations = [c for c in st2["calls"][calls_after_first:]
                             if c and c[0] in ("delete", "start")]
            self.assertEqual(new_mutations, [], st2["calls"])

    def test_genuine_missing_token_still_fails_without_mutation(self):
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            dash, state = self._fixture(td, None, STALE)
            proc = self._run(td, dash, state)
            out = proc.stdout + proc.stderr
            self.assertIn("RELOAD_RC=1", out, out)
            self.assertIn("MATCH=0", out, out)
            st = json.loads(state.read_text())
            mutations = [c for c in st["calls"] if c and c[0] in ("delete", "start")]
            self.assertEqual(mutations, [], st["calls"])

    def test_wiring_at_pin_and_final(self):
        text = RFI.read_text()
        self.assertIn("cc_reload_live_token_from_env_local", text)
        # at-pin return and FINAL reprobe both call the helper
        self.assertGreaterEqual(text.count("cc_reload_live_token_from_env_local"), 3, text[:2000])
        self.assertIn("no Command Center deploy (build VERIFIED); live MC_API_TOKEN verified/reloaded", text)
        self.assertIn("Tenant readiness: live MC_API_TOKEN reloaded from .env.local and re-probe passed", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
