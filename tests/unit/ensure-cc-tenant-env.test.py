#!/usr/bin/env python3
"""ensure_cc_tenant_env: COMPANY_SLUG only when companies > 1, unset, and one company clearly owns the board; registry gaps are loud."""
import json, sqlite3, sys, tempfile, unittest
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import ensure_cc_tenant_env as E
from service_env import read_env


def box(td, companies=(("c1", "alpha"), ("c2", "beta")), ws=(("c1", None), ("c1", None), ("c2", None)), env="MC_API_TOKEN='x'\n", dotenv=None):
    app = Path(td) / "app"; app.mkdir()
    if env is not None:                                                      # env=None: a box with no .env.local at all
        (app / ".env.local").write_text(env)
    if dotenv is not None:                                                   # <app>/.env, which Next.js reads under .env.local
        (app / ".env").write_text(dotenv)
    con = sqlite3.connect(app / "mission-control.db")
    con.execute("create table companies(id text primary key, slug text)")
    con.execute("create table workspaces(id integer primary key, company_id text, archived_at text)")
    con.executemany("insert into companies values(?,?)", companies)
    con.executemany("insert into workspaces(company_id, archived_at) values(?,?)", ws)
    con.commit(); con.close()
    return app


class Slug(unittest.TestCase):
    def test_writes_owner_slug_once_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td)
            self.assertEqual(E.ensure_company_slug(app, True)[0], 3)         # --check: reports, writes nothing
            self.assertNotIn("COMPANY_SLUG", read_env(app / ".env.local"))
            self.assertEqual(E.ensure_company_slug(app)[0], 0)
            env = read_env(app / ".env.local")
            self.assertEqual((env["COMPANY_SLUG"], env["MC_API_TOKEN"]), ("alpha", "x"))
            before = (app / ".env.local").read_text()
            self.assertEqual(E.ensure_company_slug(app)[0], 0)
            self.assertEqual(before, (app / ".env.local").read_text())
    def test_existing_values_are_kept(self):
        for env in ("COMPANY_SLUG='beta'\n", "MC_ROUTE_COMPANY_ID='c2'\n"):
            with tempfile.TemporaryDirectory() as td:
                app = box(td, env=env)
                self.assertEqual(E.ensure_company_slug(app)[0], 0)
                self.assertEqual((app / ".env.local").read_text(), env)
        with tempfile.TemporaryDirectory() as td:                            # a stale slug is reported, never replaced
            app = box(td, env="COMPANY_SLUG='gone'\n")
            self.assertEqual(E.ensure_company_slug(app)[0], 3)
            self.assertEqual((app / ".env.local").read_text(), "COMPANY_SLUG='gone'\n")
    def test_undetermined_changes_nothing(self):
        cases = {"single company": dict(companies=(("c1", "alpha"),)),
                 "tie": dict(ws=(("c1", None), ("c2", None))),
                 "archived tie": dict(ws=(("c1", None), ("c1", "2026-01-01"), ("c1", "2026-01-01"), ("c2", None))),
                 "no workspaces": dict(ws=())}
        for name, kw in cases.items():
            with tempfile.TemporaryDirectory() as td:
                app = box(td, **kw)
                rc, msg = E.ensure_company_slug(app)
                self.assertEqual(rc, 0 if name == "single company" else 3, name)
                if rc == 3:
                    self.assertIn("CC_COMPANY_SLUG_UNDETERMINED", msg)
                self.assertNotIn("COMPANY_SLUG", read_env(app / ".env.local"), name)
    def test_archived_workspaces_do_not_count(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, ws=(("c1", None), ("c1", "2026-01-01"), ("c1", "2026-01-01"), ("c2", None), ("c2", None)))
            self.assertEqual(E.ensure_company_slug(app)[0], 0)
            self.assertEqual(read_env(app / ".env.local")["COMPANY_SLUG"], "beta")
    def test_values_set_only_in_dotenv_are_honoured(self):
        for dotenv in ("COMPANY_SLUG='beta'\n", "MC_ROUTE_COMPANY_ID='c2'\n"):
            with tempfile.TemporaryDirectory() as td:
                app = box(td, dotenv=dotenv)
                before = (app / ".env.local").read_text()
                self.assertEqual(E.ensure_company_slug(app)[0], 0, dotenv)
                self.assertEqual((app / ".env.local").read_text(), before, dotenv)   # nothing written over the .env value
                self.assertEqual((app / ".env").read_text(), dotenv)
    def test_unparseable_dotenv_stops_the_step_without_writing(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, dotenv="export COMPANY_SLUG=beta\n")                  # cannot be proven unset, so nothing is written
            before = (app / ".env.local").read_text()
            with self.assertRaises(ValueError):
                E.ensure_company_slug(app)
            self.assertEqual((app / ".env.local").read_text(), before)
            self.assertEqual(E.main(["--app", str(app)]), 3)                     # main() turns it into a loud rc 3, never a traceback
    def test_only_dotenv_box_is_checked_and_written_to_env_local_only(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=None, dotenv="MC_API_TOKEN='x'\n")
            self.assertEqual(E.ensure_company_slug(app)[0], 0)
            self.assertEqual(read_env(app / ".env.local")["COMPANY_SLUG"], "alpha")
            self.assertEqual((app / ".env").read_text(), "MC_API_TOKEN='x'\n")      # .env itself is never written
    def test_not_applicable_without_env_or_database(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, dotenv="MC_API_TOKEN='x'\n"); (app / "mission-control.db").unlink()
            self.assertEqual(E.ensure_company_slug(app)[0], 4)
            (app / ".env.local").unlink(); (app / ".env").unlink()               # neither env file: not applicable
            self.assertEqual(E.ensure_company_slug(app)[0], 4)
            self.assertEqual(E.check_tenant_registry(app)[0], 4)


class Registry(unittest.TestCase):
    def registry_env(self, registry):
        return "MC_TENANT_REGISTRY_JSON='%s'\n" % json.dumps(registry, separators=(",", ":"))
    def test_public_host_without_access_identity_is_loud(self):
        ident = dict(kind="self", tenantId="t", companyId="c1", installationId="i")
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=self.registry_env({"client.example.test": ident, "localhost": ident}))
            rc, msg = E.check_tenant_registry(app)
            self.assertEqual(rc, 3)
            self.assertTrue(msg.startswith("CC_TENANT_REGISTRY_ACCESS_MISSING"))
            self.assertIn("audience, issuer", msg)
            self.assertNotIn("subjects", msg)                                # an email list is no longer required
            self.assertNotIn("client.example.test", msg)                     # counts and field names only, never a host
    def test_registry_set_only_in_dotenv_is_checked_and_env_local_wins(self):
        ident = dict(kind="self", tenantId="t", companyId="c1", installationId="i")
        full = dict(ident, issuer="https://x.cloudflareaccess.com", audience="a", subjects=["o@example.test"])
        with tempfile.TemporaryDirectory() as td:                            # registry only in .env, no .env.local at all
            rc, msg = E.check_tenant_registry(box(td, env=None, dotenv=self.registry_env({"client.example.test": ident})))
            self.assertEqual(rc, 3); self.assertTrue(msg.startswith("CC_TENANT_REGISTRY_ACCESS_MISSING"))
        with tempfile.TemporaryDirectory() as td:                            # .env.local overrides .env, as Next.js does
            app = box(td, env=self.registry_env({"client.example.test": full}), dotenv=self.registry_env({"client.example.test": ident}))
            self.assertEqual(E.check_tenant_registry(app)[0], 0)
    def test_complete_or_absent_registry_is_quiet(self):
        full = dict(kind="self", tenantId="t", companyId="c1", installationId="i", issuer="https://x.cloudflareaccess.com", audience="a", subjects=["o@example.test"])
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(E.check_tenant_registry(box(td, env=self.registry_env({"client.example.test": full})))[0], 0)
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(E.check_tenant_registry(box(td, env="MC_API_TOKEN='x'\n"))[0], 0)

class TenantIdentity(unittest.TestCase):
    ENTRY = dict(kind="self", tenantId="tenant-1", companyId="company-1", installationId="install-1",
                 issuer="https://x.cloudflareaccess.com", audience="aud", subjects=["o@example.test"])
    EMPTY = "MC_TENANT_ID=\nMC_COMPANY_ID=''\nMC_INSTALLATION_ID=''\nMC_TENANT_PUBLIC_URL=''\nMC_TENANT_SESSION_SECRET=''\nMC_API_TOKEN='tok'\n"
    def env(self, registry, base=None):
        return (base if base is not None else self.EMPTY) + "MC_TENANT_REGISTRY_JSON='%s'\n" % json.dumps(registry, separators=(",", ":"))
    def test_operator_shape_fills_the_four_and_only_the_four(self):
        reg = {"client.example.test": self.ENTRY, "localhost": dict(self.ENTRY, tenantId="other"), "10.0.0.5": dict(self.ENTRY, tenantId="o2")}
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=self.env(reg))
            rc, msg = E.ensure_tenant_identity(app, True)                    # --check writes nothing
            self.assertEqual(rc, 3); self.assertEqual(read_env(app / ".env.local")["MC_TENANT_ID"], "")
            self.assertEqual(E.ensure_tenant_identity(app)[0], 0)
            got = read_env(app / ".env.local")
            self.assertEqual((got["MC_TENANT_ID"], got["MC_COMPANY_ID"], got["MC_INSTALLATION_ID"], got["MC_TENANT_PUBLIC_URL"]),
                             ("tenant-1", "company-1", "install-1", "https://client.example.test"))
            self.assertEqual((got["MC_TENANT_SESSION_SECRET"], got["MC_API_TOKEN"]), ("", "tok"))   # secret never invented
            self.assertEqual((app / ".env.local").read_text().count("MC_TENANT_ID"), 1)
            self.assertEqual(oct((app / ".env.local").stat().st_mode & 0o777), "0o600")
            self.assertNotIn("client.example.test", msg)
    def test_second_run_is_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=self.env({"client.example.test": self.ENTRY}))
            E.ensure_tenant_identity(app)
            before = (app / ".env.local").read_text()
            self.assertEqual(E.ensure_tenant_identity(app)[0], 0)
            self.assertEqual(before, (app / ".env.local").read_text())
    def test_zero_or_two_public_entries_refuse(self):
        for name, reg in {"zero": {"localhost": self.ENTRY, "foo.local": self.ENTRY, "c.example.test": dict(self.ENTRY, kind="peer")},
                          "two": {"a.example.test": self.ENTRY, "b.example.test": self.ENTRY}, "none": {}}.items():
            with tempfile.TemporaryDirectory() as td:
                app = box(td, env=self.env(reg))
                before = (app / ".env.local").read_text()
                rc, msg = E.ensure_tenant_identity(app)
                self.assertEqual(rc, 3, name); self.assertIn("CC_TENANT_IDS_UNDETERMINED", msg)
                self.assertEqual(before, (app / ".env.local").read_text(), name)
    def test_conflicting_existing_value_refuses_and_set_values_are_kept(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=self.env({"client.example.test": self.ENTRY}, base="MC_TENANT_ID='different'\nMC_COMPANY_ID=''\n"))
            before = (app / ".env.local").read_text()
            rc, msg = E.ensure_tenant_identity(app)
            self.assertEqual(rc, 3); self.assertIn("CC_TENANT_IDS_CONFLICT", msg)
            self.assertEqual(before, (app / ".env.local").read_text())
        with tempfile.TemporaryDirectory() as td:                            # a matching set value stays, the rest fill
            app = box(td, env=self.env({"client.example.test": self.ENTRY}, base="MC_TENANT_ID='tenant-1'\n"))
            self.assertEqual(E.ensure_tenant_identity(app)[0], 0)
            got = read_env(app / ".env.local")
            self.assertEqual((got["MC_TENANT_ID"], got["MC_COMPANY_ID"], got["MC_TENANT_PUBLIC_URL"]), ("tenant-1", "company-1", "https://client.example.test"))
    def test_nothing_invented_when_entry_lacks_a_value(self):
        with tempfile.TemporaryDirectory() as td:
            app = box(td, env=self.env({"client.example.test": dict(self.ENTRY, installationId="")}))
            before = (app / ".env.local").read_text()
            self.assertEqual(E.ensure_tenant_identity(app)[0], 3)
            self.assertEqual(before, (app / ".env.local").read_text())
    def test_all_set_is_untouched_and_main_runs_it(self):
        with tempfile.TemporaryDirectory() as td:
            full = "MC_TENANT_ID='a'\nMC_COMPANY_ID='b'\nMC_INSTALLATION_ID='c'\nMC_TENANT_PUBLIC_URL='https://z.example.test'\n"
            app = box(td, env=self.env({"client.example.test": self.ENTRY}, base=full))
            before = (app / ".env.local").read_text()
            self.assertEqual(E.ensure_tenant_identity(app)[0], 0)
            self.assertEqual(before, (app / ".env.local").read_text())
        with tempfile.TemporaryDirectory() as td:
            app = box(td, companies=(("c1", "alpha"),), env=self.env({"client.example.test": self.ENTRY}))
            E.main(["--app", str(app)])
            self.assertEqual(read_env(app / ".env.local")["MC_TENANT_ID"], "tenant-1")
class PrivateHosts(unittest.TestCase):
    ident = dict(kind="self", tenantId="t", companyId="c1", installationId="i")
    full = dict(ident, issuer="https://x.cloudflareaccess.com", audience="a", subjects=["o@example.test"])
    def env(self, registry):
        return "MC_TENANT_REGISTRY_JSON='%s'\n" % json.dumps(registry, separators=(",", ":"))
    def check(self, registry):
        with tempfile.TemporaryDirectory() as td:
            return E.check_tenant_registry(box(td, env=self.env(registry)))
    def test_monique_exact_shape_passes(self):
        reg = {"monique.example.test": self.full, "localhost": self.ident, "127.0.0.1": self.ident, "172.16.1.2": self.ident}
        self.assertEqual(self.check(reg)[0], 0)
    def test_public_host_missing_audience_still_fails(self):
        bad = dict(self.full); del bad["audience"]
        rc, msg = self.check({"monique.example.test": bad, "172.16.1.2": self.ident})
        self.assertEqual(rc, 3); self.assertTrue(msg.startswith("CC_TENANT_REGISTRY_ACCESS_MISSING"))
        self.assertIn("1 public host", msg)
    def test_every_private_form_is_skipped(self):
        for h in ("10.1.2.3", "192.168.1.5", "169.254.10.10", "fd00::1", "[fd00::1]", "[fe80::1]", "fe80::1", "box.local",
                  "svc.internal", "nas.lan", "172.16.1.2:4000", "172.31.255.1", "10.0.0.1:4000", "[::1]:4000", "0.0.0.0"):
            self.assertEqual(self.check({h: self.ident})[0], 0, h)
    def test_public_ip_and_borderline_ranges_still_checked(self):
        for h in ("203.0.113.5", "8.8.8.8", "172.32.0.1", "172.15.0.1", "203.0.113.5:4000", "[2001:4860::1]", "example.test"):
            self.assertEqual(self.check({h: self.ident})[0], 3, h)

if __name__ == "__main__":
    unittest.main()
