#!/usr/bin/env python3
"""The weekly update must not fail when macOS privacy (TCC) denies ~/Downloads.

Dec 20 2026, 2 AM: three Macs failed in seconds with
  "cannot read ~/Downloads/openclaw-master-files/zero-human-company (Operation not permitted)"
because the gateway's launchd job (no Downloads permission) hit EPERM (or an
"Interrupted system call" hang) while resolving the company folder. Now the read is
bounded, one WARN names the folder, and the other copies (workspace, ~/clawd) are used.

Run: python3 tests/unit/test_downloads_tcc.py
"""
import contextlib, errno, importlib.util, io, os, pathlib, tempfile, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("dp_tcc", ROOT / "shared-utils" / "detect_platform.py")
DP = importlib.util.module_from_spec(spec); spec.loader.exec_module(DP)


@contextlib.contextmanager
def denied(folder, how):
    """Every Path probe under `folder` raises EPERM (how='eperm') or sleeps 5s (how='hang')."""
    folder = str(folder)
    names = ("exists", "is_dir", "iterdir")
    real = {n: getattr(pathlib.Path, n) for n in names}

    def wrap(n):
        def f(self, *a, **k):
            if str(self).startswith(folder):
                if how == "hang":
                    time.sleep(5)
                raise PermissionError(errno.EPERM, "Operation not permitted", str(self))
            return real[n](self, *a, **k)
        return f
    for n in names:
        setattr(pathlib.Path, n, wrap(n))
    try:
        yield
    finally:
        for n in names:
            setattr(pathlib.Path, n, real[n])


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dl = self.tmp / "Downloads" / "openclaw-master-files" / "zero-human-company"
        self.dl.mkdir(parents=True)
        self.ws = self.tmp / "ws" / "zero-human-company"
        (self.ws / "acme-co").mkdir(parents=True)
        os.environ["OPENCLAW_PROBE_TIMEOUT"] = "0.4"
        getattr(DP, "_WARNED", set()).clear()
        DP.build_state_company = lambda workspace=None: (None, None)  # this machine's own state must not leak in
        for k in ("OPENCLAW_COMPANY_SLUG", "WORKFORCE_BUILD_STATE_FILE"):
            os.environ.pop(k, None)

    def _resolve(self, how):
        err = io.StringIO()
        t0 = time.time()
        with denied(self.dl, how), contextlib.redirect_stderr(err):
            got = DP.resolve_active_company_dir(self.dl, extra_roots=[self.ws], workspace=self.tmp / "nows")
        return got, err.getvalue(), time.time() - t0

    def test_eperm_falls_back_to_workspace_copy_and_warns_once(self):
        got, err, _ = self._resolve("eperm")
        self.assertEqual(got, self.ws / "acme-co")
        self.assertEqual(err.count("WARN: cannot read"), 1)
        self.assertIn(str(self.dl), err)

    def test_hang_is_bounded_and_continues(self):
        got, err, secs = self._resolve("hang")
        self.assertEqual(got, self.ws / "acme-co")
        self.assertLess(secs, 3)
        self.assertIn("did not answer", err)

    def test_nothing_else_available_returns_none_not_error(self):
        err = io.StringIO()
        with denied(self.dl, "eperm"), contextlib.redirect_stderr(err):
            self.assertIsNone(DP.resolve_active_company_dir(self.dl, workspace=self.tmp / "nows"))

    def test_healthy_folder_unchanged(self):
        (self.dl / "only-co").mkdir()
        self.assertEqual(DP.resolve_active_company_dir(self.dl, workspace=self.tmp / "nows"), self.dl / "only-co")

    def test_runner_log_step_skips_on_denied_folder(self):
        src = (ROOT / "shared-utils" / "fleet_refresh_runner.py").read_text()
        self.assertIn("except OSError as e:\n            # ~/Downloads denied", src)


if __name__ == "__main__":
    unittest.main()
