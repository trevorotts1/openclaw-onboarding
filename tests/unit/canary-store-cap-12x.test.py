#!/usr/bin/env python3
"""CANARY C5: store cap applies on OpenClaw 2026.12.6 through 2026.12.8.

Fragments are verbatim text copied from the real 2026.12.8 dist
(infra/shared-worker-host-sqlite-worker-store-tGMRozqM.mjs literal form and
sqlite-worker-store-CiEGxdtG.mjs const form). No live install is touched;
every test builds a throw-away fake install under a temp folder.

Run:  python3 -I tests/unit/canary-store-cap-12x.test.py
"""
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(REPO, "scripts", "oc-sqlite-store-cap.py")

spec = importlib.util.spec_from_file_location("cap", SCRIPT)
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)

# Verbatim 2026.12.8 literal-form broker fragment (shared-worker-host copy).
LITERAL_64 = (
    "this.lifecycle.acquireSlot(e,{maxWorkers:this.maxWorkers,maxStores:64},e=>this.createReplyOwner(e));\n"
    "maxPendingOpens:64})}reserveInputPreparation(e,t=`stream`){return this.inputAdmission.reserveInputPreparation(e,t)}\n"
    "a=reserveSqliteWorkerClient(this.clients,this.stores.values(),64,i),o=captureSqliteWorkerOpen(e,t,n,r);\n"
    "await reclaimSqliteWorkerClient(o,this.stores.values(),()=>reserveSqliteWorkerClient(this.clients,this.stores.values(),64,i),()=>this.draining!==void 0)\n"
)
LITERAL_200 = LITERAL_64.replace("maxStores:64}", "maxStores:200}").replace(
    "maxPendingOpens:64}", "maxPendingOpens:200}").replace(
    "this.stores.values(),64,", "this.stores.values(),200,")

# Verbatim 2026.12.8 const-form broker fragment.
CONST_64 = (
    "const MAX_STORES=64;const MAX_QUEUED_COMMAND_BYTES=67108864;\n"
    "this.lifecycle.acquireSlot(e,{maxWorkers:this.maxWorkers,maxStores:MAX_STORES},e=>this.createReplyOwner(e));\n"
    "maxPendingOpens:MAX_STORES})}reserveInputPreparation(e,t=`stream`){return 0}\n"
    "a=reserveSqliteWorkerClient(this.clients,this.stores.values(),MAX_STORES,i),o=captureSqliteWorkerOpen(e,t,n,r);\n"
    "await reclaimSqliteWorkerClient(o,this.stores.values(),()=>reserveSqliteWorkerClient(this.clients,this.stores.values(),MAX_STORES,i),()=>this.draining!==void 0)\n"
)
CONST_200 = CONST_64.replace("MAX_STORES=64;", "MAX_STORES=200;")

SHARED_REL = os.path.join("infra", "shared-worker-host-sqlite-worker-store-tGMRozqM.mjs")
CONST_REL = "sqlite-worker-store-CiEGxdtG.mjs"


def build_git_install(tmp, version="2026.12.8", agents=70):
    """Fake git-install: <tmp>/.openclaw/git-install/openclaw/{package.json,dist/}."""
    pkg = os.path.join(tmp, ".openclaw", "git-install", "openclaw")
    dist = os.path.join(pkg, "dist")
    os.makedirs(os.path.join(dist, "infra"))
    for rel, text in ((SHARED_REL, LITERAL_64), (CONST_REL, CONST_64)):
        p = os.path.join(dist, rel)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(p, 0o644)
    # executable CLI stub beside the package (git-install layout) + launcher sibling
    cli = os.path.join(pkg, "openclaw.mjs")
    with open(cli, "w") as fh:
        fh.write("#!/usr/bin/env node\n")
    os.chmod(cli, 0o755)
    with open(os.path.join(tmp, ".openclaw", "git-install", "openclaw-launcher.mjs"), "w") as fh:
        fh.write("#!/usr/bin/env node\n")
    os.chmod(os.path.join(tmp, ".openclaw", "git-install", "openclaw-launcher.mjs"), 0o755)
    with open(os.path.join(pkg, "package.json"), "w") as fh:
        json.dump({"name": "openclaw", "version": version}, fh)
    root = os.path.join(tmp, ".openclaw")
    for i in range(agents):
        os.makedirs(os.path.join(root, "agents", "a%03d" % i, "agent"))
    return pkg, dist, root


def build_npm_prefix(tmp, version="2026.12.5", agents=70):
    prefix = os.path.join(tmp, "prefix")
    pkg = os.path.join(prefix, "lib", "node_modules", "openclaw")
    dist = os.path.join(pkg, "dist")
    os.makedirs(os.path.join(dist, "infra"))
    for rel, text in ((SHARED_REL, LITERAL_64), (CONST_REL, CONST_64)):
        p = os.path.join(dist, rel)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(p, 0o644)
    with open(os.path.join(pkg, "package.json"), "w") as fh:
        json.dump({"name": "openclaw", "version": version}, fh)
    root = os.path.join(tmp, "oc-root")
    for i in range(agents):
        os.makedirs(os.path.join(root, "agents", "a%03d" % i, "agent"))
    return prefix, dist, root


def run(args, env=None):
    e = dict(os.environ)
    e.update({"OC_SQLITECAP_SETTLE_SECONDS": "0", "OC_SQLITECAP_POLL_SECONDS": "0.2",
              "OC_SQLITECAP_HEALTH_TIMEOUT": "3"})
    for k in ("OC_ROOT", "OPENCLAW_STATE_DIR", "OC_CONFIG", "OC_SQLITECAP_PREFIX",
              "OPENCLAW_NPM_PREFIX", "OC_SQLITECAP_GIT_INSTALL", "OPENCLAW_NO_GATEWAY_RESTART"):
        e.pop(k, None)
    if env:
        e.update(env)
    p = subprocess.run([sys.executable, "-I", SCRIPT] + args, capture_output=True, text=True, env=e, timeout=120)
    return p.returncode, p.stdout + p.stderr


def tree_hash(dist, skip=()):
    out = {}
    for base, _d, files in os.walk(dist):
        for fn in files:
            if fn in skip:
                continue
            p = os.path.join(base, fn)
            out[os.path.relpath(p, dist)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


class StoreCap12x(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="canary-c5-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_versions_12_6_to_12_8_registered_with_measured_counts(self):
        for v in ("2026.12.6", "2026.12.7", "2026.12.8"):
            self.assertEqual(cap.VERSION_SITE_COUNTS[v],
                             {"files": 13, "sites": {"const": 4, "alias": 0, "max_stores": 9,
                                                      "reserve": 18, "pending": 9}}, v)

    def test_fragment_patch_text_literal_and_const_forms(self):
        new, n, left = cap.patch_text(LITERAL_64, 200)
        self.assertEqual((new, n, left), (LITERAL_200, 4, 0))
        self.assertIn("maxStores:200}", new)
        self.assertNotIn("64", new)
        new, n, left = cap.patch_text(CONST_64, 200)
        self.assertEqual((new, n, left), (CONST_200, 1, 0))
        self.assertIn("MAX_STORES=200;", new)
        self.assertIn("maxStores:MAX_STORES}", new)  # reference follows the const, never rewritten

    def test_fragment_above_64_left_byte_identical(self):
        new, n, left = cap.patch_text(LITERAL_200, 200)
        self.assertEqual((new, n, left), (LITERAL_200, 0, 4))
        # a foreign value above 64 (512) is never lowered or churned
        big = LITERAL_64.replace("64", "512")
        new, n, left = cap.patch_text(big, 200)
        self.assertEqual((new, n, left), (big, 0, 4))

    def test_git_install_check_then_apply_then_check_ok(self):
        pkg, dist, root = build_git_install(self.tmp)
        args = ["--git-install", pkg, "--root", root]
        rc, out = run(args + ["--check"])
        self.assertEqual(rc, 10, out)
        self.assertIn("openclaw=2026.12.8", out)
        self.assertIn("cap=64", out)
        before = tree_hash(dist)
        rc, out = run(args + ["--check"])
        self.assertEqual(tree_hash(dist), before)  # --check writes nothing
        rc, out = run(args + ["--no-restart"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(open(os.path.join(dist, SHARED_REL)).read(), LITERAL_200)
        self.assertEqual(open(os.path.join(dist, CONST_REL)).read(), CONST_200)
        # byte-level: undoing only the number restores the stock fragments
        restored, _n, _l = cap.patch_text(LITERAL_200, 64, only_below=200)
        self.assertEqual(restored, LITERAL_64)
        rc, out = run(args + ["--check"])
        self.assertEqual(rc, 0, out)
        self.assertIn("status=ok", out)
        self.assertIn("cap=200", out)
        rc, out = run(args + ["--check", "--json"])
        j = json.loads(out)
        self.assertEqual((j["version"], j["cap"], j["needed"], j["status"]), ("2026.12.8", 200, 200, "ok"))
        self.assertEqual(j["install_kind"], "git")
        # second apply changes nothing (idempotent)
        snap = tree_hash(dist)
        rc, out = run(args + ["--no-restart"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(tree_hash(dist), snap)

    def test_prefix_accepts_git_install_package_dir(self):
        pkg, dist, root = build_git_install(self.tmp)
        rc, out = run(["--prefix", pkg, "--root", root, "--check"])
        self.assertEqual(rc, 10, out)
        self.assertIn("openclaw=2026.12.8", out)
        # and the git-install parent dir
        rc, out = run(["--prefix", os.path.join(self.tmp, ".openclaw", "git-install"),
                       "--root", root, "--check"])
        self.assertEqual(rc, 10, out)
        self.assertIn("openclaw=2026.12.8", out)

    def test_stale_npm_install_never_touched_when_git_install_is_live(self):
        # Dec 10 canary shape: stale npm-global 2026.12.5 beside live git-install 2026.12.8.
        # The running gateway installs the git-install; the fixer must patch that one only.
        _pkg, _dist, root = build_git_install(self.tmp)
        prefix, ndist, _nroot = build_npm_prefix(self.tmp)
        before_npm = tree_hash(ndist)
        rc, out = run(["--git-install", _pkg, "--root", root, "--no-restart"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(tree_hash(ndist), before_npm)
        self.assertEqual(open(os.path.join(_dist, SHARED_REL)).read(), LITERAL_200)

    def test_no_match_file_untouched_and_reported(self):
        pkg, dist, root = build_git_install(self.tmp)
        for rel in (SHARED_REL, CONST_REL):
            os.unlink(os.path.join(dist, rel))
        with open(os.path.join(dist, "something-else.mjs"), "w") as fh:
            fh.write("export const nothing = 1;\n")
        before = tree_hash(dist)
        rc, out = run(["--git-install", pkg, "--root", root, "--no-restart"])
        self.assertEqual(rc, 2, out)
        self.assertIn("ZERO store-cap sites", out)
        self.assertIn("REFUSED", out)
        self.assertEqual(tree_hash(dist), before)
        rc, out = run(["--git-install", pkg, "--root", root, "--check"])
        self.assertEqual(rc, 2, out)

    def test_finds_live_gateway_process(self):
        # The running gateway on this machine uses the git-install; the old
        # npm-only matcher returned [] so the fixer patched the stale install.
        hits = cap.running_gateway()
        # This assertion is environment-dependent: only meaningful where a
        # gateway process is actually running. Skip otherwise.
        if not hits:
            self.skipTest("no running gateway on this machine")
        self.assertTrue(any(k == "git" for _p, k, _v in hits), hits)
        self.assertTrue(all(os.path.isfile(os.path.join(v, "package.json")) for _p, _k, v in hits))

    def test_cli_resolution_prefers_git_install_package(self):
        pkg, _dist, _root = build_git_install(self.tmp)
        cli = cap.find_openclaw_cli(os.path.join(self.tmp, ".openclaw"), pkg)
        self.assertEqual(cli, os.path.join(pkg, "openclaw.mjs"))
        self.assertTrue(os.access(cli, os.X_OK))

    def test_resolve_root_from_git_install(self):
        pkg = os.path.join(self.tmp, ".openclaw", "git-install", "openclaw")
        self.assertEqual(cap.resolve_root(pkg), os.path.join(self.tmp, ".openclaw"))

    def test_marker_records_12_8(self):
        pkg, dist, root = build_git_install(self.tmp)
        rc, out = run(["--git-install", pkg, "--root", root, "--no-restart"])
        self.assertEqual(rc, 0, out)
        m = json.load(open(os.path.join(dist, cap.MARKER_NAME)))
        self.assertEqual(m["openclaw_version"], "2026.12.8")
        self.assertEqual(m["budget"], 200)
        self.assertEqual(m["previous_cap"], 64)
        modes = {rel: stat.S_IMODE(os.stat(os.path.join(dist, rel)).st_mode)
                 for rel in (SHARED_REL, CONST_REL)}
        self.assertEqual(set(modes.values()), {0o644})


if __name__ == "__main__":
    unittest.main(verbosity=2)
