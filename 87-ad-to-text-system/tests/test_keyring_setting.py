"""Command Center must be given the keyring the receiver writes. No network access."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import owner_install
import owner_routes
import provision

HOST = "cc.example.org"
LINE = "+12025550100"


class KeyringSetting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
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
        lanes = {"writer": str(self.put("writer.json", {})), "backfill": str(self.put("backfill.json", {})),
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

    def test_bind_writes_the_pointer_that_provisioning_checks(self):
        profile, settings, keyring, state, lanes = self.install(True)
        board = self.root/"evidence/isolated-owner"
        board.mkdir(mode=0o700, parents=True)
        self.put("evidence/pilot-services.json", {k: profile[k] for k in
                 ("domain", "publicBase", "calendars", "permissionRevision")})
        self.put("evidence/portal-access.json", {"portalTokenId": "12345678-1234-1234-1234-123456789012"})
        plan = dict(requestedHost=HOST, tenantId="tenant-install", installationId="install1", port=4087,
                    python=sys.executable)
        who = {k: profile[k] for k in ("locationId", "companyId", "workspaceId", "ownerSubject",
               "ownerChatId", "companyName", "locationName", "lines", "pilotOnly", "pilotContactIds")}
        inputs = (plan, who, None, None, "direct.example.org",
                  dict(issuer="https://x.cloudflareaccess.com", audience="old"))
        database = self.root/"mission-control.db"
        with patch.object(owner_install, "prepared_inputs",
                          return_value=(inputs, board/"prepared.json", database)), \
                patch.object(owner_routes, "verify_routes", return_value="new"):
            for missing in (None, self.put("empty.json", {})):
                with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "AD_TO_TEXT_GHL_KEYRING"):
                    owner_install.bind(board.parent, board, state_dir=state, receiver_settings=missing)
                self.assertFalse((board/"registration").exists())
            old = provision.os.umask(0o077)
            self.addCleanup(provision.os.umask, old)
            owner_install.bind(board.parent, board, state_dir=state,
                               receiver_settings=Path(lanes["receiver"]))
        pointer = board/"registration/ghl-keyring-path.txt"
        self.assertEqual(pointer.read_text(), str(keyring) + "\n")
        self.assertEqual(pointer.stat().st_mode & 0o7777, 0o600)

        frozen = json.loads((board/"registration/profile-fields.json").read_text())
        line = self.put("line.json", {})
        config = self.config(frozen, board/"registration/command-center.env", state, lanes,
                             pilotLineFile=str(line), accessFiles={})
        with patch.object(provision, "verify_pilot_line"):
            self.assertTrue(provision.preflight(config)["ok"])
            pointer.write_text("/elsewhere/keyring.json\n")
            with self.assertRaisesRegex(ValueError, "owner_install.py bind"):
                provision.preflight(config)
            pointer.unlink()
            with self.assertRaisesRegex(ValueError, "owner_install.py bind"):
                provision.preflight(config)


if __name__ == "__main__":
    unittest.main()
