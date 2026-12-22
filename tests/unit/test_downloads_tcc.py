#!/usr/bin/env python3
"""The weekly update must not fail when macOS privacy (TCC) denies ~/Downloads.

Dec 20 2026, 2 AM: three Macs failed in seconds with
  "cannot read ~/Downloads/openclaw-master-files/zero-human-company (Operation not permitted)"
because the gateway's launchd job (no Downloads permission) hit EPERM (or an
"Interrupted system call" hang) while resolving the company folder. Now every
Downloads read on the update path is bounded, one WARN names the folder, the
copy inside ~/.openclaw is used, and a stale legacy ~/clawd copy is NEVER taken
in place of the company the refused folder really holds.

EPERM is simulated with chmod 000 (EACCES: same OSError path); a hang by making
os.stat / os.listdir / Path.is_dir sleep under the folder.

Run: python3 tests/unit/test_downloads_tcc.py
"""
import contextlib, io, os, pathlib, shutil, sys, tempfile, time, types, unittest
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared-utils"))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DP = load("detect_platform", "shared-utils/detect_platform.py")
sys.modules["detect_platform"] = DP  # the runner and the reconciler import it by name
DP_BP = load("dp_blueprint", "23-ai-workforce-blueprint/lib/detect_platform.py")


@contextlib.contextmanager
def hung(folder, secs=5):
    """os.stat / os.listdir / pathlib probes under `folder` never answer (sleep), like a stuck sandboxd."""
    folder = str(folder)
    real_stat, real_listdir = os.stat, os.listdir
    real = {n: getattr(pathlib.Path, n) for n in ("exists", "is_dir", "is_file", "iterdir")}

    def slow(fn):
        def f(p, *a, **k):
            if str(p).startswith(folder):
                time.sleep(secs)
            return fn(p, *a, **k)
        return f
    os.stat, os.listdir = slow(real_stat), slow(real_listdir)
    for n, fn in real.items():
        setattr(pathlib.Path, n, slow(fn))
    try:
        yield
    finally:
        os.stat, os.listdir = real_stat, real_listdir
        for n, fn in real.items():
            setattr(pathlib.Path, n, fn)


@unittest.skipIf(os.geteuid() == 0, "root ignores chmod 000")
class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.downloads = self.tmp / "Downloads"
        self.zhc = self.downloads / "openclaw-master-files" / "zero-human-company"
        self.zhc.mkdir(parents=True)
        self.ws = self.tmp / ".openclaw" / "workspace"
        self.ws.mkdir(parents=True)
        self.legacy = self.tmp / "clawd" / "zero-human-company"
        self.legacy.mkdir(parents=True)
        os.environ["OPENCLAW_PROBE_TIMEOUT"] = "0.4"
        for m in (DP, DP_BP):
            m._WARNED.clear()
            m.build_state_company = lambda workspace=None: (None, None)  # this machine's own state must not leak in
        for k in ("OPENCLAW_COMPANY_SLUG", "WORKFORCE_BUILD_STATE_FILE"):
            os.environ.pop(k, None)

    def tearDown(self):
        os.chmod(self.downloads, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def resolve(self, mod=DP, deny=False, hang=False):
        roots = [self.ws / "zero-human-company", self.legacy]
        err, t0 = io.StringIO(), time.time()
        if deny:
            os.chmod(self.downloads, 0)
        try:
            with contextlib.ExitStack() as st:
                st.enter_context(contextlib.redirect_stderr(err))
                if hang:
                    st.enter_context(hung(self.downloads))
                got = mod.resolve_active_company_dir(self.zhc, extra_roots=roots, workspace=self.ws)
        finally:
            os.chmod(self.downloads, 0o755)
        return got, err.getvalue(), time.time() - t0

    def test_refused_downloads_uses_the_copy_inside_openclaw_and_warns_once(self):
        (self.zhc / "acme").mkdir()
        (self.ws / "zero-human-company" / "acme").mkdir(parents=True)
        for mod in (DP, DP_BP):
            mod._WARNED.clear()
            got, err, _ = self.resolve(mod, deny=True)
            self.assertEqual(got, self.ws / "zero-human-company" / "acme")
            self.assertEqual(err.count("WARN: cannot read"), 1)
            self.assertIn(str(self.zhc), err)

    def test_refused_downloads_never_takes_a_stale_legacy_copy(self):
        # A client Mac: live company in Downloads, an old June copy in ~/clawd.
        (self.zhc / "media-boss-pro").mkdir()
        (self.legacy / "media-boss-pro").mkdir()
        got, err, _ = self.resolve(deny=True)
        self.assertIsNone(got)
        self.assertIn("WARN: cannot read", err)

    def test_refused_downloads_never_takes_a_departments_link_as_the_company(self):
        # Another client Mac: ~/clawd/zero-human-company holds only a departments link.
        (self.zhc / "client-co").mkdir()
        (self.legacy / "departments").symlink_to(self.ws)
        self.assertIsNone(self.resolve(deny=True)[0])

    def test_refused_downloads_with_a_slug_never_takes_the_legacy_copy(self):
        (self.legacy / "acme").mkdir()
        os.environ["OPENCLAW_COMPANY_SLUG"] = "acme"
        try:
            self.assertIsNone(self.resolve(deny=True)[0])
        finally:
            os.environ.pop("OPENCLAW_COMPANY_SLUG")

    def test_hung_downloads_is_bounded_and_continues(self):
        (self.ws / "zero-human-company" / "acme").mkdir(parents=True)
        got, err, secs = self.resolve(hang=True)
        self.assertEqual(got, self.ws / "zero-human-company" / "acme")
        self.assertLess(secs, 3)
        self.assertIn("did not answer", err)

    def test_healthy_downloads_unchanged(self):
        (self.zhc / "only-co").mkdir()
        (self.legacy / "old-co").mkdir()
        self.assertEqual(self.resolve()[0], self.zhc / "only-co")
        self.zhc.joinpath("only-co").rmdir()
        self.assertEqual(self.resolve()[0], self.legacy / "old-co")  # empty Downloads still falls through

    def test_a_real_bug_is_not_reported_as_unreadable(self):
        with self.assertRaises(ZeroDivisionError):
            DP.bounded_probe(lambda: 1 / 0, "x", None)

    # --- the fleet runner -------------------------------------------------
    def runner(self):
        os.environ["FLEET_REFRESH_ROOT"] = str(self.tmp / "fx")
        return load("frr_tcc", "shared-utils/fleet_refresh_runner.py")

    def test_runner_999_probe_survives_refused_folders(self):
        fr = self.runner()
        try:
            home = self.tmp / "fx" / "home"
            (home / "Downloads" / "999-setup").mkdir(parents=True)
            os.chmod(home / "Downloads", 0)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertIsNone(fr._find_999_checkout())
            self.assertIn("WARN: cannot read", err.getvalue())
        finally:
            os.chmod(self.tmp / "fx" / "home" / "Downloads", 0o755)
            os.environ.pop("FLEET_REFRESH_ROOT", None)

    def test_runner_log_step_skips_when_downloads_refused_or_hung(self):
        fr = self.runner()
        os.environ.pop("FLEET_REFRESH_ROOT", None)
        for name in ("_verify_loaded", "step_embedding_health", "step_persona_embedding_drift",
                     "step_persona_grounding_health", "step_provisioning_completeness"):
            setattr(fr, name, lambda *a, **k: None)
        paths = {"master_files": self.downloads / "openclaw-master-files", "workspace": self.ws}
        for how in ("deny", "hang"):
            DP._WARNED.clear()
            res = fr.BoxResult(box="t", dry_run=False)
            t0 = time.time()
            with contextlib.ExitStack() as st:
                st.enter_context(contextlib.redirect_stderr(io.StringIO()))
                st.enter_context(contextlib.redirect_stdout(io.StringIO()))
                if how == "deny":
                    os.chmod(self.downloads, 0)
                else:
                    st.enter_context(hung(self.downloads))
                try:
                    fr._finish_run(res, {}, "v0", paths, ROOT / "shared-utils", ROOT,
                                   False, False, "cc0", None)
                finally:
                    os.chmod(self.downloads, 0o755)
            self.assertLess(time.time() - t0, 3, how)
            self.assertNotIn("failed", str(res.steps.get("log")), how)
            self.assertIn("skip", str(res.steps.get("log")), how)

    # --- the Command Center reconciler -------------------------------------
    def test_reconciler_skips_a_refused_company_root(self):
        rc = load("rccr_tcc", "shared-utils/reconcile_command_center_runtime.py")
        mf = self.downloads / "openclaw-master-files"
        (self.zhc / "acme").mkdir()
        (self.zhc / "acme" / "departments.json").write_text("[]")
        os.chmod(self.downloads, 0)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(rc._resolve_company_dir(self.ws, mf, {"companySlug": "acme"}))
                self.assertIsNone(rc._resolve_company_dir(self.ws, mf, {}))
        finally:
            os.chmod(self.downloads, 0o755)


if __name__ == "__main__":
    unittest.main()
