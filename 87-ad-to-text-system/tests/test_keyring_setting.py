"""Command Center must be given the keyring the receiver writes. No network access."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL))
import owner_install
import owner_routes
import pilot_grant
import provision

HOST = "cc.example.org"
LINE = "+12025550100"
GUARD = "https://private.example.test/v1/guard"


class KeyringSetting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="")  # the socket path limit is 103 bytes
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def put(self, name, value):
        path = self.root/name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        path.chmod(0o600)
        return path

    def install(self, pilot):
        profile = dict(
            tenantId="tenant-install", installationId="install1", locationId="location1",
            companyId="owner", workspaceId="marketing", permissionRevision="1",
            ownerSubject="person@example.org", ownerChatId="34567", companyName="Pilot",
            locationName="Pilot", commandOrigin="https://" + HOST, domain="page.example.org",
            publicBase="https://relay.example.org/api/ad-to-text", lines=[LINE], calendars=[],
            pilotOnly=pilot)
        if pilot:
            profile["pilotContactIds"] = ["controlled"]
        db = self.root/"mission-control.db"
        con = sqlite3.connect(db)
        con.executescript("""CREATE TABLE companies(id); CREATE TABLE workspaces(id,company_id,archived_at);
            CREATE TABLE company_ghl_bindings(company_id,ghl_location_id);
            INSERT INTO companies VALUES('owner'); INSERT INTO workspaces VALUES('marketing','owner',NULL);
            INSERT INTO company_ghl_bindings VALUES('owner','location1');""")
        con.commit()
        con.close()
        db.chmod(0o600)
        entry = dict(kind="self", tenantId="tenant-install", companyId="owner", installationId="install1",
                     subjects=[profile["ownerSubject"]])
        _, settings = owner_install.host_settings(
            dict(requestedHost=HOST, tenantId="tenant-install", installationId="install1", port=4087),
            profile, dict(issuer="https://x.cloudflareaccess.com", audience="old"), db, "new")
        settings["AD_TO_TEXT_PILOT_ONLY"] = "1" if pilot else "0"
        settings["MC_TENANT_REGISTRY_JSON"] = json.dumps({HOST: entry}, separators=(",", ":"))
        keyring = self.put("keys/keyring.json", {"keys": {}})
        state = self.root/"s"
        state.mkdir(mode=0o700)
        receiver = dict(AD_TO_TEXT_GHL_KEYRING=str(keyring), AD_TO_TEXT_RECEIVER_SOCKET=str(state/"rx.sock"))
        lanes = {"writer": str(self.put("writer.json", {"AD_TO_TEXT_GUARD_URL": GUARD})), "backfill": str(self.put("backfill.json", {})),
                 "receiver": str(self.put("receiver.json", receiver))}
        return profile, settings, keyring, state, lanes

    def config(self, profile, env_file, state, lanes, **extra):
        return dict(centralOrigin="https://central.example.org", installationId="install1",
                    rosterFile=str(self.put("roster.json", [profile])), commandCenterEnvFile=str(env_file),
                    stateDir=str(state), settings=lanes,
                    registration=dict(kind="self", host=HOST, ownerSubject=profile["ownerSubject"],
                                      tenantId="tenant-install", companyId="owner",
                                      installationId="install1"), **extra)

    def test_client_settings_file_must_name_the_receiver_keyring(self):
        profile, settings, keyring, state, lanes = self.install(False)
        env = self.root/"command-center.env"
        config = self.config(profile, env, state, lanes)
        other = self.put("keys/other.json", {"keys": {}})
        for value in (None, str(other)):
            fields = dict(settings, **({"AD_TO_TEXT_GHL_KEYRING": value} if value else {}))
            self.put("command-center.env", owner_install.setting_text(fields))
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "commandCenterEnvFile"):
                provision.preflight(config)
        self.put("command-center.env", owner_install.setting_text(
            dict(settings, AD_TO_TEXT_GHL_KEYRING=str(keyring))))
        self.assertTrue(provision.preflight(config)["ok"])
        keyring.unlink()
        with self.assertRaisesRegex(ValueError, "receiver settings"):
            provision.preflight(config)

    def bound(self):
        """A bound pilot board with a reviewed grant. Nothing leaves this process."""
        profile, settings, keyring, state, lanes = self.install(True)
        board = self.root/"evidence/isolated-owner"
        board.mkdir(mode=0o700, parents=True)
        self.put("evidence/pilot-services.json", {k: profile[k] for k in
                 ("domain", "publicBase", "calendars", "permissionRevision")})
        self.put("evidence/portal-access.json", {"portalTokenId": "12345678-1234-1234-1234-123456789012"})
        self.put("evidence/pilot-scope.json", {})
        grant = self.put("grant/grant.json", {"expiresAt": 1}).parent
        plan = dict(requestedHost=HOST, tenantId="tenant-install", installationId="install1", port=4087,
                    python=sys.executable)
        who = {k: profile[k] for k in ("locationId", "companyId", "workspaceId", "ownerSubject",
               "ownerChatId", "companyName", "locationName", "lines", "pilotOnly", "pilotContactIds")}
        inputs = (plan, who, None, None, "direct.example.org",
                  dict(issuer="https://x.cloudflareaccess.com", audience="old"))
        self.patches = {
            "prepared": patch.object(owner_install, "prepared_inputs", return_value=(
                inputs, board/"prepared.json", self.root/"mission-control.db")),
            "routes": patch.object(owner_routes, "verify_routes", return_value="new"),
            "directory": patch.object(pilot_grant, "reviewed_directory", return_value=grant),
            "grant": patch.object(pilot_grant, "validate_candidate", return_value={"expiresAt": 1})}
        self.mocks = {name: item.start() for name, item in self.patches.items()}
        self.addCleanup(patch.stopall)
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)

        def bind(receiver=Path(lanes["receiver"])):
            owner_install.bind(board.parent, board, state_dir=state, receiver_settings=receiver)

        return profile, keyring, state, lanes, board/"registration", bind

    def test_a_bad_receiver_settings_file_is_named(self):
        *_, registration, bind = self.bound()
        broken = self.put("broken.json", {})
        broken.write_text("{")
        for receiver in (self.root/"absent.json", broken):
            with self.subTest(receiver=receiver.name), \
                    self.assertRaisesRegex(provision.SettingError, "--receiver-settings file"):
                bind(receiver)
            self.assertFalse(registration.exists())

    def test_a_relative_receiver_settings_path_asks_for_the_full_path(self):
        *_, registration, bind = self.bound()
        good = self.put("good.json", {})
        with self.assertRaisesRegex(provision.SettingError, "--receiver-settings.*full path"):
            bind(Path(os.path.relpath(good)))
        self.assertFalse(registration.exists())

    def test_changed_preparation_inputs_are_named(self):
        inputs = ({"installationId": "install1"}, {}, None, None, None, {})
        marker = self.put("board/prepared.json", dict(schema="ats.owner-prepared.v2", enabled=False,
            lineProofPending=False, registrationPending=True, installationId="install1",
            database=str(self.put("board/mission-control.db", {})), inputHash="0" * 64))
        with patch.object(owner_install, "collect", return_value=inputs), \
                self.assertRaisesRegex(provision.SettingError, "preparation inputs changed"):
            owner_install.prepared_inputs(self.root, marker.parent)

    def test_bind_writes_the_pointer_that_provisioning_checks(self):
        profile, keyring, state, lanes, registration, bind = self.bound()
        for missing in (None, self.put("empty.json", {})):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "AD_TO_TEXT_GHL_KEYRING"):
                bind(missing)
            self.assertFalse(registration.exists())
        bind()
        pointer = registration/"ghl-keyring-path.txt"
        good = (str(keyring) + "\n").encode()
        self.assertEqual(pointer.read_bytes(), good)
        self.assertEqual(pointer.stat().st_mode & 0o7777, 0o600)

        frozen = json.loads((registration/"profile-fields.json").read_text())
        line = self.put("line.json", {})
        config = self.config(frozen, registration/"command-center.env", state, lanes,
                             pilotLineFile=str(line), accessFiles={})
        refused = lambda: self.assertRaisesRegex(ValueError, "owner_install.py")
        with patch.object(provision, "verify_pilot_line"):
            self.assertTrue(provision.preflight(config)["ok"])
            for content in (b"/elsewhere/keyring.json\n", good[:-1], good[:-1] + b"\r\n", b""):
                pointer.write_bytes(content)
                with self.subTest(content=content), refused():
                    provision.preflight(config)
            pointer.write_bytes(good)
            pointer.chmod(0o400)
            with refused():
                provision.preflight(config)
            pointer.unlink()
            pointer.symlink_to(self.put("copy.txt", good.decode()))
            with refused():
                provision.preflight(config)
            pointer.unlink()
            with refused():
                provision.preflight(config)

    def test_rerun_of_bind_adds_only_the_missing_pointer(self):
        profile, keyring, state, lanes, registration, bind = self.bound()
        bind()
        pointer = registration/"ghl-keyring-path.txt"
        good = pointer.read_bytes()
        frozen = {p.name: p.read_bytes() for p in registration.iterdir() if p != pointer}
        # A pilot that has run since: used state, a leftover socket, an expired grant, no network.
        self.put("s/identity.json", {"used": True})
        self.put("s/rx.sock", "")
        self.mocks["grant"].side_effect = AssertionError("grant revalidated")
        self.mocks["routes"].side_effect = AssertionError("network used")
        pointer.unlink()
        self.put("evidence/isolated-owner/registration/.ghl-keyring-path.tmp", "cut off")
        bind()
        self.assertEqual({p.name: p.read_bytes() for p in registration.iterdir()},
                         {**frozen, pointer.name: good})
        bind()  # nothing left to do

        for content in (good[:10], b"", b"/elsewhere/keyring.json\n"):
            pointer.write_bytes(content)
            with self.subTest(content=content), self.assertRaisesRegex(provision.SettingError, "Remove that one file"):
                bind()
            self.assertEqual(pointer.read_bytes(), content)
        pointer.unlink()
        for name, content in frozen.items():
            path = registration/name
            path.write_bytes(content + b" ")
            with self.subTest(differs=name), self.assertRaisesRegex(provision.SettingError, name):
                bind()
            path.unlink()
            with self.subTest(missing=name), self.assertRaisesRegex(provision.SettingError, name):
                bind()
            path.write_bytes(content)
            self.assertFalse(pointer.exists())

    def test_keyring_must_be_a_private_file_the_launcher_accepts(self):
        keyring = self.put("keys/keyring.json", {"keys": {}})
        link = self.root/"link.json"
        link.symlink_to(keyring)
        loose = self.put("loose.json", {})
        loose.chmod(0o400)
        shared = self.put("shared.json", {})
        os.link(shared, self.root/"second-name.json")
        for value in (str(link), str(loose), str(shared), str(self.put("two\nlines.json", {})),
                      os.path.relpath(keyring), None, 5):
            with self.subTest(value=value), self.assertRaises(provision.SettingError):
                provision.keyring_path({"AD_TO_TEXT_GHL_KEYRING": value})
        self.assertEqual(provision.keyring_path({"AD_TO_TEXT_GHL_KEYRING": str(keyring)}), str(keyring))

    def run_cli(self, script, *args):
        return subprocess.run([sys.executable, "-B", str(SKILL/script), *map(str, args)],
                              capture_output=True, text=True, timeout=60)

    def test_command_lines_pass_the_settings_and_say_what_is_wrong(self):
        evidence = self.root/"evidence"
        evidence.mkdir(mode=0o700)
        done = self.run_cli("owner_install.py", "bind", evidence, evidence/"isolated-owner",
                            "--receiver-settings", self.put("empty.json", {}))
        self.assertEqual(done.returncode, 1)
        self.assertIn("Set AD_TO_TEXT_GHL_KEYRING", done.stderr)

        profile, settings, keyring, state, lanes = self.install(False)
        env = self.put("command-center.env", owner_install.setting_text(settings))
        config = self.put("input.json", self.config(profile, env, state, lanes))
        check = self.run_cli("provision.py", config, "--check")
        self.assertEqual(check.returncode, 2, check.stderr)
        self.assertIn("commandCenterEnvFile", json.loads(check.stdout)["detail"])
        staged = self.run_cli("provision.py", config, self.root/"staged")
        self.assertEqual(staged.returncode, 1)
        self.assertIn("commandCenterEnvFile", staged.stderr)


if __name__ == "__main__":
    unittest.main()
