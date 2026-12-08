#!/usr/bin/env python3
"""FLEETFIX ONB-SQLITECAP: tests for scripts/oc-sqlite-store-cap.py.

Fixtures are byte-for-byte copies (gzip, base64 text) of the 15 real OpenClaw 2026.12.5 broker files
(tests/fixtures/onb-sqlitecap/2026.12.5, sha256 manifest checked below). Every test builds a
throw-away fake npm prefix under a temp folder; nothing outside it is touched.

Run:  python3 -I tests/unit/oc-sqlite-store-cap.test.py
"""
import base64
import gzip
import hashlib
import http.server
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(REPO, "scripts", "oc-sqlite-store-cap.py")
FIX = os.path.join(REPO, "tests", "fixtures", "onb-sqlitecap", "2026.12.5")

spec = importlib.util.spec_from_file_location("cap", SCRIPT)
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)

MANIFEST = json.load(open(os.path.join(FIX, "manifest.json")))
RELS = sorted(MANIFEST["files"])


def read_fixture(rel):
    """Fixtures are text (base64 of gzip of the real file) so every repo guard can read them."""
    with open(os.path.join(FIX, rel + ".gz.b64")) as fh:
        return gzip.decompress(base64.b64decode(fh.read()))


def build_prefix(tmp, version="2026.12.5", agents=70):
    """A fake npm prefix + state root holding the real 2026.12.5 broker files."""
    prefix = os.path.join(tmp, "prefix")
    pkg = os.path.join(prefix, "lib", "node_modules", "openclaw")
    dist = os.path.join(pkg, "dist")
    for rel in RELS:
        dst = os.path.join(dist, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        raw = read_fixture(rel)
        with open(dst, "wb") as out:
            out.write(raw)
        os.chmod(dst, 0o644)
    # an unrelated dist file that must never change
    with open(os.path.join(dist, "unrelated.mjs"), "w") as fh:
        fh.write("export const x = 64; const MAX_OTHER = 64;\n")
    with open(os.path.join(pkg, "package.json"), "w") as fh:
        json.dump({"name": "openclaw", "version": version}, fh)
    root = os.path.join(tmp, "oc-root")
    for i in range(agents):
        os.makedirs(os.path.join(root, "agents", "a%03d" % i, "agent"))
    return prefix, dist, root


def tree_hash(dist, skip=()):
    out = {}
    for base, _d, files in os.walk(dist):
        for fn in files:
            if fn in skip:
                continue
            p = os.path.join(base, fn)
            out[os.path.relpath(p, dist)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def run(args, env=None):
    e = dict(os.environ)
    e.update({"OC_SQLITECAP_SETTLE_SECONDS": "0", "OC_SQLITECAP_POLL_SECONDS": "0.2",
              "OC_SQLITECAP_HEALTH_TIMEOUT": "3"})
    e.pop("OC_ROOT", None)
    e.pop("OPENCLAW_STATE_DIR", None)
    e.pop("OPENCLAW_NO_GATEWAY_RESTART", None)
    if env:
        e.update(env)
    p = subprocess.run([sys.executable, "-I", SCRIPT] + args, capture_output=True, text=True, env=e, timeout=120)
    return p.returncode, p.stdout + p.stderr


class Health:
    """Local /healthz that answers 200 only after `up()` is called."""

    def __init__(self):
        self.ok = False
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200 if outer.ok else 503)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sqlitecap-")
        self.prefix, self.dist, self.root = build_prefix(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def args(self, *more):
        return ["--prefix", self.prefix, "--root", self.root] + list(more)

    def sites(self):
        scan = cap.scan_dist(self.dist)
        return scan, {k: sum(i["counts"][k] for i in scan.values()) for k in cap.SITE_PATTERNS}


class FixtureTruth(Base):
    def test_fixtures_are_verbatim_copies_of_the_real_files(self):
        self.assertEqual(len(RELS), 15)
        for rel, meta in MANIFEST["files"].items():
            raw = read_fixture(rel)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), meta["sha256"], rel)
            self.assertEqual(len(raw), meta["bytes"], rel)

    def test_stock_files_carry_exactly_the_known_pattern_counts(self):
        scan, tot = self.sites()
        self.assertEqual(len(scan), 15)
        self.assertEqual(tot, {"const": 5, "max_stores": 10, "reserve": 20, "pending": 10})
        self.assertEqual(sum(1 for i in scan.values() if i["shape"] == "const"), 5)
        self.assertEqual(sum(1 for i in scan.values() if i["shape"] == "literal"), 10)
        self.assertEqual(cap.uniform_value(scan), 64)
        # the two unminified bundles carry "MAX_STORES = 64;" with spaces, three minified "MAX_STORES=64;"
        raw = open(os.path.join(self.dist, "managed-handoff-runtime.mjs")).read()
        self.assertIn("MAX_STORES = 64;", raw)

    def test_stock_files_fail_the_new_expectation_on_main(self):
        # This is the assertion that fails on main: main has no fixer and the stock cap is 64.
        self.assertTrue(os.path.isfile(SCRIPT))
        scan, _ = self.sites()
        self.assertGreater(cap.budget(70), cap.uniform_value(scan))
        self.assertEqual(cap.uniform_value(scan), 64)


class Budget(unittest.TestCase):
    def test_budget_is_exactly_200_whatever_the_agent_count(self):
        for n in (0, 1, 54, 64, 65, 70, 92, 500):
            self.assertEqual(cap.budget(n), 200)
        self.assertEqual(cap.TARGET_CAP, 200)

    def test_real_need_is_reported_not_applied(self):
        self.assertEqual(cap.real_need(70), 172)   # the operator Mac: 2 x 70 + 32
        self.assertEqual(cap.real_need(54), 140)
        self.assertEqual(cap.real_need(92), 216)   # above 200: reported only

    def test_agent_count_reads_folders_and_config(self):
        with tempfile.TemporaryDirectory() as t:
            for i in range(3):
                os.makedirs(os.path.join(t, "agents", "x%d" % i))
            with open(os.path.join(t, "openclaw.json"), "w") as fh:
                json.dump({"agents": {"list": [{"id": str(i)} for i in range(5)]}}, fh)
            self.assertEqual(cap.count_agents(t)[0], 5)
            self.assertEqual(cap.count_agents(t, 9)[0], 9)


class ApplyPatch(Base):
    def test_patches_every_site_exactly_and_nothing_else(self):
        before = tree_hash(self.dist)
        modes = {rel: stat.S_IMODE(os.stat(os.path.join(self.dist, rel)).st_mode) for rel in RELS}
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 0, out)
        scan, tot = self.sites()
        self.assertEqual(tot, {"const": 5, "max_stores": 10, "reserve": 20, "pending": 10})
        self.assertEqual(cap.uniform_value(scan), 200)
        self.assertEqual(sum(tot.values()), 45)
        after = tree_hash(self.dist, skip=(cap.MARKER_NAME,))
        self.assertEqual(after["unrelated.mjs"], before["unrelated.mjs"])
        self.assertEqual(set(after), set(before))
        # byte-level: undoing only the number restores the original exactly
        for rel in RELS:
            text = open(os.path.join(self.dist, rel), encoding="utf-8", errors="surrogateescape").read()
            restored, n = cap.patch_text(text, 64)
            self.assertEqual(hashlib.sha256(restored.encode("utf-8", "surrogateescape")).hexdigest(),
                             MANIFEST["files"][rel]["sha256"], rel)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dist, rel)).st_mode), modes[rel])
        # no temp files left behind
        left = [f for _b, _d, fs in os.walk(self.dist) for f in fs if f.startswith(".sqlitecap-")]
        self.assertEqual(left, [])

    def test_budget_is_200_for_a_small_box_and_a_huge_box(self):
        rc, _ = run(self.args("--no-restart", "--agents", "10"))
        self.assertEqual(rc, 0)
        self.assertEqual(cap.uniform_value(cap.scan_dist(self.dist)), 200)

    def test_box_needing_more_than_200_still_gets_exactly_200_and_a_warning(self):
        rc, out = run(self.args("--no-restart", "--agents", "100"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(cap.uniform_value(cap.scan_dist(self.dist)), 200)
        self.assertIn("above the fixed 200", out)

    def test_marker_records_version_budget_and_hashes(self):
        run(self.args("--no-restart"))
        m = json.load(open(os.path.join(self.dist, cap.MARKER_NAME)))
        self.assertEqual(m["openclaw_version"], "2026.12.5")
        self.assertEqual(m["budget"], 200)
        self.assertEqual(m["previous_cap"], 64)
        self.assertEqual(len(m["files"]), 15)
        for rel, h in m["files"].items():
            self.assertEqual(h["sha256_before"], MANIFEST["files"][rel]["sha256"])
            now = hashlib.sha256(open(os.path.join(self.dist, rel), "rb").read()).hexdigest()
            self.assertEqual(h["sha256_after"], now)
            self.assertNotEqual(h["sha256_after"], h["sha256_before"])

    def test_idempotent_second_run_changes_nothing(self):
        run(self.args("--no-restart"))
        snap = tree_hash(self.dist)
        mt = {rel: os.stat(os.path.join(self.dist, rel)).st_mtime_ns for rel in RELS}
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing changed", out)
        self.assertEqual(tree_hash(self.dist), snap)
        self.assertEqual({rel: os.stat(os.path.join(self.dist, rel)).st_mtime_ns for rel in RELS}, mt)

    def test_fewer_agents_later_does_not_lower_or_churn(self):
        run(self.args("--no-restart"))
        snap = tree_hash(self.dist)
        rc, _ = run(self.args("--no-restart", "--agents", "20"))
        self.assertEqual(rc, 0)
        self.assertEqual(tree_hash(self.dist), snap)

    def test_more_agents_later_does_not_change_the_number(self):
        run(self.args("--no-restart"))
        snap = tree_hash(self.dist)
        rc, _ = run(self.args("--no-restart", "--agents", "100"))
        self.assertEqual(rc, 0)
        self.assertEqual(tree_hash(self.dist), snap)
        self.assertEqual(cap.uniform_value(cap.scan_dist(self.dist)), 200)

    def test_check_mode_writes_nothing_and_reports(self):
        before = tree_hash(self.dist)
        rc, out = run(self.args("--check"))
        self.assertEqual(rc, 10, out)
        self.assertIn("cap=64", out)
        self.assertIn("needed=200", out)
        self.assertIn("need_over_200=false", out)
        self.assertEqual(tree_hash(self.dist), before)
        rc, out = run(self.args("--check", "--json"))
        j = json.loads(out)
        self.assertEqual((j["cap"], j["needed"], j["status"], j["agents"]), (64, 200, "needs-patch", 70))
        run(self.args("--no-restart"))
        rc, out = run(self.args("--check"))
        self.assertEqual(rc, 0, out)
        self.assertIn("status=ok", out)


class Refusals(Base):
    def refuse_and_unchanged(self, why):
        before = tree_hash(self.dist)
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 2, out)
        self.assertIn("REFUSED", out, why)
        self.assertEqual(tree_hash(self.dist), before, why)
        rc2, out2 = run(self.args("--check"))
        self.assertEqual(rc2, 2, out2)

    def test_unknown_version(self):
        with open(os.path.join(os.path.dirname(self.dist), "package.json"), "w") as fh:
            json.dump({"name": "openclaw", "version": "2026.12.6"}, fh)
        self.refuse_and_unchanged("unknown version")

    def test_one_site_missing(self):
        p = os.path.join(self.dist, "sqlite-worker-store-CdtkVVeH.mjs")
        t = open(p).read().replace("maxStores:MAX_STORES", "maxStores:MAX_STORES_X", 1)
        open(p, "w").write(t)
        self.refuse_and_unchanged("one maxStores site lost")

    def test_extra_broker_copy(self):
        src = os.path.join(self.dist, "sqlite-worker-store-CdtkVVeH.mjs")
        shutil.copy(src, os.path.join(self.dist, "another-broker-copy.mjs"))
        self.refuse_and_unchanged("an extra broker copy")

    def test_missing_broker_file(self):
        os.unlink(os.path.join(self.dist, "native-hook-relay", "sqlite-worker-store-BeUdDsQY.mjs"))
        self.refuse_and_unchanged("a broker file gone")

    def test_partially_patched_sites(self):
        p = os.path.join(self.dist, "infra", "git-operation.worker-openclaw-state-worker-store-DHUXaNma.mjs")
        t = open(p).read().replace("maxStores:64}", "maxStores:99}", 1)
        open(p, "w").write(t)
        self.refuse_and_unchanged("mixed numbers")

    def test_someone_elses_uniform_number_is_not_overwritten(self):
        for rel in RELS:
            p = os.path.join(self.dist, rel)
            t = open(p, encoding="utf-8", errors="surrogateescape").read()
            t, _ = cap.patch_text(t, 100)
            open(p, "w", encoding="utf-8", errors="surrogateescape").write(t)
        self.refuse_and_unchanged("foreign uniform value")

    def test_no_openclaw(self):
        rc, out = run(["--prefix", os.path.join(self.tmp, "nowhere"), "--root", self.root])
        self.assertEqual(rc, 4, out)


class SettingSupported(Base):
    def make_cli(self):
        log = os.path.join(self.tmp, "cli.log")
        state = os.path.join(self.tmp, "cli.value")
        cli = os.path.join(self.prefix, "bin", "openclaw")
        os.makedirs(os.path.dirname(cli))
        with open(cli, "w") as fh:
            fh.write("#!/bin/sh\necho \"$@\" >> '%s'\n"
                     "if [ \"$1 $2\" = 'config get' ]; then [ -f '%s' ] && cat '%s' || exit 1; exit 0; fi\n"
                     "if [ \"$1 $2\" = 'config set' ]; then echo \"$4\" > '%s'; exit 0; fi\nexit 0\n"
                     % (log, state, state, state))
        os.chmod(cli, 0o755)
        return log, state

    def test_uses_the_setting_and_patches_nothing(self):
        with open(os.path.join(self.dist, "config-schema-new.mjs"), "w") as fh:
            fh.write('const s={database:{sqlite:{maxStores:z.number().int().optional()}}};'
                     '// database.sqlite.maxStores\n')
        log, state = self.make_cli()
        before = tree_hash(self.dist)
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(tree_hash(self.dist), before)
        self.assertEqual(open(state).read().strip(), "200")
        self.assertIn("config set database.sqlite.maxStores 200", open(log).read())
        # second run: value already covers the need -> no set call
        open(log, "w").close()
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 0, out)
        self.assertNotIn("config set", open(log).read())

    def test_stock_2026_12_5_is_not_setting_supported(self):
        scan = cap.scan_dist(self.dist)
        self.assertFalse(cap.setting_supported(self.dist, list(scan)))


class Restart(Base):
    def test_restart_only_when_changed_and_healthz_must_answer(self):
        h = Health()
        try:
            log = os.path.join(self.tmp, "restart.log")
            env = {"OPENCLAW_GATEWAY_PORT": str(h.port),
                   "OC_SQLITECAP_RESTART_CMD": "echo restarted >> '%s'; touch '%s.up'" % (log, log)}
            h.ok = True
            rc, out = run(self.args(), env)
            self.assertEqual(rc, 0, out)
            self.assertIn("/healthz 200", out)
            self.assertEqual(open(log).read().count("restarted"), 1)
            # unchanged second run: no restart at all
            rc, out = run(self.args(), env)
            self.assertEqual(rc, 0, out)
            self.assertEqual(open(log).read().count("restarted"), 1)
        finally:
            h.close()

    def test_unhealthy_gateway_puts_files_back_and_restarts_again(self):
        h = Health()
        try:
            before = tree_hash(self.dist)
            log = os.path.join(self.tmp, "restart.log")
            env = {"OPENCLAW_GATEWAY_PORT": str(h.port), "OC_SQLITECAP_HEALTH_TIMEOUT": "2",
                   "OC_SQLITECAP_RESTART_CMD": "echo restarted >> '%s'" % log}
            h.ok = False
            rc, out = run(self.args(), env)
            self.assertEqual(rc, 3, out)
            self.assertIn("ROLLED BACK", out)
            self.assertEqual(open(log).read().count("restarted"), 2)
            self.assertEqual(tree_hash(self.dist), before)
            self.assertFalse(os.path.exists(os.path.join(self.dist, cap.MARKER_NAME)))
        finally:
            h.close()

    def test_container_defers_to_the_host_marker(self):
        h = Health()
        try:
            env = {"OPENCLAW_NO_GATEWAY_RESTART": "1", "OPENCLAW_GATEWAY_PORT": str(h.port)}
            rc, out = run(self.args(), env)
            self.assertEqual(rc, 0, out)
            self.assertIn("restart deferred", out)
            self.assertTrue(os.path.isfile(os.path.join(self.root, "fleet-refresh", "needs_host_restart")))
        finally:
            h.close()


NODE = shutil.which("node")


class FunctionalBroker(Base):
    """Run the REAL reserveSqliteWorkerClient from every broker file with the limit that file
    now passes at its call sites, and count how many stores it admits."""

    def setUp(self):
        super().setUp()
        self.assertIsNotNone(NODE, "node is required for the functional proof")

    def extract_function(self, text):
        i = text.index("function reserveSqliteWorkerClient(")
        j = text.index("{", i)
        depth = 0
        for k in range(j, len(text)):
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
                if depth == 0:
                    return text[i:k + 1]
        raise AssertionError("unbalanced")

    def admitted(self, rel):
        text = open(os.path.join(self.dist, rel), encoding="utf-8", errors="replace").read()
        fn = self.extract_function(text)
        err = re.search(r"throw new ([\w$]+)\(", fn).group(1)
        m = re.search(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*([\w$]+)\s*,", text)
        limit = m.group(1)
        if not limit.isdigit():
            limit = re.search(r"\bMAX_STORES\s*=\s*(\d+)", text).group(1)
        js = ("class %s extends Error{constructor(m,c){super(m);this.code=c}}\n%s\n"
              "const clients=new Set();let n=0,failed=null;\n"
              "for(let i=0;i<400;i++){try{if(reserveSqliteWorkerClient(clients,[],%s,{}))n++;}"
              "catch(e){failed=e.code;break}}\nconsole.log(JSON.stringify({n,failed}));\n") % (err, fn, limit)
        p = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_stock_broker_stops_at_64_and_patched_broker_admits_more(self):
        for rel in RELS:
            r = self.admitted(rel)
            self.assertEqual(r, {"n": 64, "failed": "overloaded"}, "stock " + rel)
        rc, out = run(self.args("--no-restart"))
        self.assertEqual(rc, 0, out)
        for rel in RELS:
            r = self.admitted(rel)
            self.assertEqual(r, {"n": 200, "failed": "overloaded"}, "patched " + rel)
            self.assertGreater(r["n"], 64)


if __name__ == "__main__":
    unittest.main(verbosity=2)
