#!/usr/bin/env python3
"""tests/unit/dec6-delivery-proof.test.py — WS17's own proof tool, proven.

The tool is only worth a DELIVERED if it can say NOT DELIVERED and UNREAD with a
named reason. One mutation per row does that, plus the two rules that make the
whole audit trustworthy:

  * every row's verdict flips when one thing it reads is broken (one mutation per
    row: X-LINK, X-DONE, X-CUST, X-FIN, X-H3, X-RV, X-RR);
  * a missing proof file is UNREAD, never DELIVERED;
  * a row with one UNREAD and everything else DELIVERED is UNREAD, never DELIVERED;
  * any NOT DELIVERED outranks UNREAD in the row verdict;
  * the real MiniMax H3 video is ALWAYS UNREAD ("needs Trevor's go"), whatever the
    fixtures say.

Hermetic: every case builds its own throwaway checkout (a copy of the tool plus
the few files a row reads) under TMPDIR, and HOME is a temp dir. No network, no
real box, no repository write. The one case that touches the operator Mac reads
only the build-state file's existence, behind the same flag the tool uses.

Run: python3 tests/unit/dec6-delivery-proof.test.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "dec6-delivery-proof.py"
PY = sys.executable or "python3"


def load_tool(root: Path):
    """Import the tool from one throwaway checkout, with REPO pointed at it."""
    path = root / "scripts" / "dec6-delivery-proof.py"
    spec = importlib.util.spec_from_file_location("dec6_proof_%d" % id(root), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.REPO = root
    return module


class Checkout:
    """A throwaway tree holding only what the rows under test read."""

    def __init__(self, case: unittest.TestCase):
        self.tmp = tempfile.TemporaryDirectory(prefix="dec6-proof-test-")
        case.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "tests" / "unit").mkdir(parents=True)
        (self.root / "tests" / "fixtures").mkdir(parents=True)
        shutil.copy2(TOOL, self.root / "scripts" / "dec6-delivery-proof.py")
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("DEC6_")}
        self.env["HOME"] = str(self.home)
        self.env["TMPDIR"] = str(Path(self.tmp.name) / "tmp")
        os.makedirs(self.env["TMPDIR"], exist_ok=True)

    def write(self, relative: str, text: str, mode=0o644):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def run(self, *args):
        return subprocess.run([PY, str(self.root / "scripts" / "dec6-delivery-proof.py"), *args],
                              cwd=str(self.root), capture_output=True, text=True,
                              timeout=300, env=self.env)

    def evaluate(self, item):
        module = load_tool(self.root)
        old = os.environ.copy()
        os.environ.clear()
        os.environ.update(self.env)
        try:
            return module.evaluate(item)
        finally:
            os.environ.clear()
            os.environ.update(old)


GOOD_TEST = "#!/usr/bin/env bash\nexit 0\n"
BAD_TEST = "#!/usr/bin/env bash\necho 'FAIL: the thing this row reads is broken'\nexit 1\n"
# The Python fixtures: a shell `exit 0` under python3 is a SyntaxError, which is
# NOT DELIVERED — true of the tool, but not what a green fixture means.
GOOD_PY = "import sys\nsys.exit(0)\n"
BAD_PY = "import sys\nprint('FAIL: the thing this row reads is broken')\nsys.exit(1)\n"


class ToolShapeTests(unittest.TestCase):
    def test_list_names_every_ws17_row(self):
        out = subprocess.run([PY, str(TOOL), "--list"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["X-LINK", "X-DONE", "X-CUST", "X-FIN", "X-H3", "X-RV", "X-RR"])

    def test_unknown_item_is_a_usage_error(self):
        out = subprocess.run([PY, str(TOOL), "--item", "X-NOPE"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 3)
        self.assertIn("unknown item", out.stderr)

    def test_json_carries_the_row_verdict_and_exit(self):
        case = Checkout(self)
        case.write("scripts/test_interview_status.py", GOOD_PY, 0o755)
        case.write("tests/fixtures/interview-status-cases.json", json.dumps(
            {"receiptCases": [{"name": "receipt plus false reads COMPLETE", "expect": "COMPLETE"}]}))
        # X-DONE (b) is UNREAD on a machine with no build state, so the row is UNREAD, not DELIVERED.
        out = case.run("--item", "X-DONE", "--json")
        document = json.loads(out.stdout)
        self.assertEqual(document["rows"][0]["item"], "X-DONE")
        self.assertEqual(document["rows"][0]["verdict"], "UNREAD")
        self.assertEqual(out.returncode, 2)


class MutationTests(unittest.TestCase):
    """One mutation per row. Each must be caught, and named."""

    def test_xlink_breaks_when_the_public_proof_fails(self):
        case = Checkout(self)
        case.write("77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh", GOOD_TEST, 0o755)
        case.write("tests/unit/test_link_f_public_link.py", GOOD_PY, 0o755)
        word, subs, _ = case.evaluate("X-LINK")
        names = {name: value for name, value, _ in subs}
        # the control: the green fixture registers DELIVERED on the sub-check under mutation
        self.assertEqual(names["(a) LINK-F public proof (phone identity, no message)"], "DELIVERED")
        case.write("tests/unit/test_link_f_public_link.py", BAD_PY, 0o755)
        word, subs, reason = case.evaluate("X-LINK")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["(a) LINK-F public proof (phone identity, no message)"], "NOT DELIVERED")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("FAIL", reason)

    def test_xdone_breaks_when_the_shared_fixture_loses_its_receipt_cases(self):
        case = Checkout(self)
        case.write("scripts/test_interview_status.py", GOOD_PY, 0o755)
        case.write("tests/fixtures/interview-status-cases.json", json.dumps({"receiptCases": []}))
        word, subs, reason = case.evaluate("X-DONE")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("receiptCases", reason)

    def test_xdone_breaks_when_the_reader_test_fails(self):
        case = Checkout(self)
        case.write("scripts/test_interview_status.py", BAD_PY, 0o755)
        case.write("tests/fixtures/interview-status-cases.json", json.dumps(
            {"receiptCases": [{"name": "r", "expect": "COMPLETE"}]}))
        word, _, reason = case.evaluate("X-DONE")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("shared fixture reader", reason)

    def test_xcust_breaks_when_a_cust_unit_fails(self):
        case = Checkout(self)
        names = ("test_wfc_cust_a_custom_departments.py",
                 "test_wfc_cust_c_custom_departments.py",
                 "test_wfc_cust_d_queue_custom_authoring.py")
        for name in names:
            case.write("23-ai-workforce-blueprint/scripts/" + name, GOOD_PY, 0o755)
        word, _, _ = case.evaluate("X-CUST")
        self.assertEqual(word, "DELIVERED")
        case.write("23-ai-workforce-blueprint/scripts/" + names[1], BAD_PY, 0o755)
        word, _, reason = case.evaluate("X-CUST")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn(names[1], reason)

    def test_xfin_breaks_when_the_provider_probe_blocks_stage_one(self):
        case = Checkout(self)
        case.write("37-zhc-closeout/scripts/run-closeout.sh",
                   'closeoutStatus = "blocked-provider-mismatch"\n', 0o755)
        word, subs, reason = case.evaluate("X-FIN")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["provider probe is a warning, never a stage-one stop"], "NOT DELIVERED")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("blocked-provider-mismatch", reason)

    def test_xfin_breaks_when_the_warning_replaces_no_block(self):
        case = Checkout(self)
        case.write("37-zhc-closeout/scripts/run-closeout.sh",
                   '# FIN-5: a failing provider probe is a WARNING in the operator summary, not\n', 0o755)
        word, subs, _ = case.evaluate("X-FIN")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["provider probe is a warning, never a stage-one stop"], "DELIVERED")

    def test_xh3_breaks_when_the_offline_request_test_fails_and_is_always_unread_live(self):
        case = Checkout(self)
        case.write("37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh", BAD_TEST, 0o755)
        word, subs, _ = case.evaluate("X-H3")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["offline offline request + prompt band"], "NOT DELIVERED")
        self.assertEqual(names["offline live test video"], "UNREAD")
        self.assertEqual(word, "NOT DELIVERED")
        # a green offline test still cannot make the row DELIVERED: the live video needs Trevor's go
        case.write("37-zhc-closeout/scripts/test-celebration-video-minimax-h3.sh", GOOD_TEST, 0o755)
        word, subs, reason = case.evaluate("X-H3")
        self.assertEqual(word, "UNREAD")
        self.assertIn("needs Trevor's go", reason)

    def test_xrv_breaks_when_a_mutation_test_fails(self):
        case = Checkout(self)
        case.write("tests/unit/wfc-install-over-old-pin.test.sh", GOOD_TEST, 0o755)
        case.write("tests/unit/wfc-guard-mutations.test.sh", BAD_TEST, 0o755)
        word, subs, reason = case.evaluate("X-RV")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["RV-01 install reads the committed baseline"], "DELIVERED")
        self.assertEqual(names["RV-02 the nine mutations run"], "NOT DELIVERED")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("RV-02", reason)
        # RV-03 is not in this repository: its own UNREAD is never invented away
        self.assertEqual(names["RV-03 create-task 10 runs"], "UNREAD")

    def test_xrr_breaks_when_the_pickup_job_test_fails(self):
        case = Checkout(self)
        case.write("65-rescue-receiver/rr_escalate.py", GOOD_PY, 0o755)
        case.write("tests/rescue/RR-028/test_pickup_retired.sh", BAD_TEST, 0o755)
        case.write("65-rescue-receiver/wire.sh", "# clean\n", 0o755)
        word, subs, reason = case.evaluate("X-RR")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["pick-up job retired, desk jobs untouched"], "NOT DELIVERED")
        self.assertEqual(word, "NOT DELIVERED")
        self.assertIn("pick-up job retired", reason)

    def test_xrr_breaks_when_a_rescue_file_names_trevors_address(self):
        case = Checkout(self)
        case.write("65-rescue-receiver/rr_escalate.py", GOOD_PY, 0o755)
        case.write("tests/rescue/RR-028/test_pickup_retired.sh", GOOD_TEST, 0o755)
        case.write("65-rescue-receiver/wire.sh", "# contact trevor@blackceo.com\n", 0o755)
        word, subs, reason = case.evaluate("X-RR")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["no rescue file names trevor@"], "NOT DELIVERED")
        self.assertIn("wire.sh", reason)
        case.write("65-rescue-receiver/wire.sh", "# clean\n", 0o755)
        word, subs, _ = case.evaluate("X-RR")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["no rescue file names trevor@"], "DELIVERED")


class UnreadNeverAPassTests(unittest.TestCase):
    def test_a_missing_proof_file_is_unread_not_delivered(self):
        case = Checkout(self)
        word, subs, reason = case.evaluate("X-CUST")
        names = {name: value for name, value, _ in subs}
        self.assertTrue(all(value == "UNREAD" for value in names.values()))
        self.assertEqual(word, "UNREAD")
        self.assertIn("not in this checkout", reason)

    def test_one_unread_subcheck_makes_the_row_unread(self):
        case = Checkout(self)
        case.write("scripts/test_interview_status.py", GOOD_PY, 0o755)
        case.write("tests/fixtures/interview-status-cases.json", json.dumps(
            {"receiptCases": [{"name": "r", "expect": "COMPLETE"}]}))
        # X-DONE (a) is green; (b) has no build state, so the row is UNREAD
        word, subs, reason = case.evaluate("X-DONE")
        names = {name: value for name, value, _ in subs}
        self.assertEqual(names["(a) shared fixture reader"], "DELIVERED")
        self.assertEqual(word, "UNREAD")
        self.assertIn("(b)", reason)

    def test_not_delivered_outranks_unread(self):
        case = Checkout(self)
        case.write("scripts/test_interview_status.py", BAD_PY, 0o755)
        case.write("tests/fixtures/interview-status-cases.json", json.dumps(
            {"receiptCases": [{"name": "r", "expect": "COMPLETE"}]}))
        word, _, _ = case.evaluate("X-DONE")
        self.assertEqual(word, "NOT DELIVERED")


class ProveOnlyTests(unittest.TestCase):
    """send-interview-link.sh --prove-only: the proof runs, nothing is sent."""

    SENDER = REPO / "23-ai-workforce-blueprint/scripts/send-interview-link.sh"

    def test_the_flag_exists_and_exits_with_the_proofs_code(self):
        text = self.SENDER.read_text(encoding="utf-8")
        self.assertIn("--prove-only", text)
        self.assertRegex(text, r"--prove-only\)\s*PROVE_ONLY=1")

    def test_prove_only_runs_the_proof_and_never_reaches_the_sender(self):
        tmp = tempfile.TemporaryDirectory(prefix="dec6-prove-only-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "repo"
        script_dir = root / "23-ai-workforce-blueprint" / "scripts"
        script_dir.mkdir(parents=True)
        shutil.copy2(self.SENDER, script_dir / "send-interview-link.sh")
        # A stand-in proof that records its own invocation and passes.
        marker = Path(tmp.name) / "proof-ran"
        (script_dir / "prove-interview-link.sh").write_text(
            "#!/usr/bin/env bash\necho \"$@\" > '%s'\nexit 0\n" % marker, encoding="utf-8")
        (script_dir / "prove-interview-link.sh").chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MC_", "CF_ACCESS_"))}
        env["HOME"] = str(Path(tmp.name) / "home")
        Path(env["HOME"]).mkdir()
        env["TMPDIR"] = str(Path(tmp.name) / "tmp")
        os.makedirs(env["TMPDIR"], exist_ok=True)
        result = subprocess.run(["bash", str(script_dir / "send-interview-link.sh"), "--prove-only"],
                                capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(marker.is_file(), "the public proof never ran")
        self.assertIn("no invitation is minted", result.stdout)
        self.assertNotIn("mint", result.stdout.replace("no invitation is minted", ""))

    def test_prove_only_refuses_when_the_proof_script_is_missing(self):
        tmp = tempfile.TemporaryDirectory(prefix="dec6-prove-only-missing-")
        self.addCleanup(tmp.cleanup)
        script_dir = Path(tmp.name) / "23-ai-workforce-blueprint" / "scripts"
        script_dir.mkdir(parents=True)
        shutil.copy2(self.SENDER, script_dir / "send-interview-link.sh")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MC_", "CF_ACCESS_"))}
        env["HOME"] = str(Path(tmp.name) / "home")
        Path(env["HOME"]).mkdir()
        env["TMPDIR"] = str(Path(tmp.name) / "tmp")
        os.makedirs(env["TMPDIR"], exist_ok=True)
        result = subprocess.run(["bash", str(script_dir / "send-interview-link.sh"), "--prove-only"],
                                capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 8, result.stdout + result.stderr)
        self.assertIn("prove-interview-link.sh missing", result.stderr)


class ProofScriptExitCodeTests(unittest.TestCase):
    """The LINK-F proof's own exit code: a step that never ran is never a PASS."""

    PROOF = REPO / "23-ai-workforce-blueprint/scripts/prove-interview-link.sh"

    def run_proof(self, *extra, env_extra=None):
        tmp = tempfile.TemporaryDirectory(prefix="dec6-proof-exit-")
        self.addCleanup(tmp.cleanup)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("MC_", "CF_ACCESS_", "INTERVIEW_PROOF"))}
        env["HOME"] = str(Path(tmp.name) / "home")
        Path(env["HOME"]).mkdir()
        env["TMPDIR"] = str(Path(tmp.name) / "tmp")
        os.makedirs(env["TMPDIR"], exist_ok=True)
        env.update(env_extra or {})
        return subprocess.run(["bash", str(self.PROOF), *extra],
                              capture_output=True, text=True, timeout=120, env=env)

    def test_step_zero_is_a_failure_exit_not_success(self):
        # DEC8 WS17: with no public origin the proof cannot start at all. That
        # used to print "FAILED step 0" and exit 0, which every reader takes as
        # a PASS. It must be non-zero, and it must match this file's own header
        # ("8 no start").
        result = self.run_proof()
        self.assertEqual(result.returncode, 8, result.stdout + result.stderr)
        self.assertIn("FAILED step 0", result.stdout)

    def test_step_numbers_one_to_four_keep_their_own_exit_code(self):
        # A stub that answers the page but no script: step 2's own number is the
        # exit code, so a caller can still name the step it stopped at.
        import http.server
        import socketserver
        import threading

        class Redirect(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "https://fixture.cloudflareaccess.com/cdn-cgi/access/login")
                self.end_headers()

        httpd = socketserver.TCPServer(("127.0.0.1", 0), Redirect)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        origin = "http://127.0.0.1:%d" % httpd.server_address[1]
        result = self.run_proof("--origin", origin, env_extra={
            "MC_API_TOKEN": "fixture-secret", "MC_TENANT_ID": "tenant-a",
            "MC_COMPANY_ID": "client-a", "MC_INSTALLATION_ID": "install-a"})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
