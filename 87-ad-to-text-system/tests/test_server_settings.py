"""The installer supplies Command Center's guard and guide settings. Invented values, no network."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import provision
import test_keyring_setting as keyring  # the module, so its tests are not collected twice
from test_keyring_setting import GUARD, owner_install

URL_KEY = "AD_TO_TEXT_GUARD_URL"
FIELDS_KEY = "AD_TO_TEXT_GUARD_MESSAGE_FIELDS"
GUIDE_KEY = "AD_TO_TEXT_GUIDE_LIBRARY"
TAGS = {"messageId": "{{invented.message}}", "contactId": "{{invented.contact}}",
        "conversationId": "{{invented.conversation}}"}


class ServerSettings(unittest.TestCase):
    setUp, put, install, config = (keyring.KeyringSetting.setUp, keyring.KeyringSetting.put,
                                   keyring.KeyringSetting.install, keyring.KeyringSetting.config)

    def client(self, responder=None, writer_url=GUARD, extra=None, pilot=False, **config):
        profile, settings, key_file, state, lanes = self.install(pilot)
        if responder:
            profile["conversationResponder"] = responder
        common = dict(GOHIGHLEVEL_API_KEY="invented", GOHIGHLEVEL_LOCATION_ID="location1")
        writer = dict(common, **{k: "invented" for k in (
            "AD_TO_TEXT_CRM_CAPTURE_REGISTRY", "AD_TO_TEXT_CHROME_PROFILE", "GHL_MANAGED_CDP_URL",
            "LAUNCH_APPROVAL_STORE", "GHL_BROWSER_LOCK_DIR")})
        if writer_url is not None:
            writer[URL_KEY] = writer_url
        _, target = provision.identity(profile)
        sync = str(self.put("sync.json", []))
        receiver = json.loads(Path(lanes["receiver"]).read_text())
        receiver.update(common, AD_TO_TEXT_PROVIDER="ghl", AD_TO_TEXT_SYNC_SCOPES=sync,
                        AD_TO_TEXT_SOURCE_RETENTION_DAYS="30",
                        AD_TO_TEXT_GUARD_SECRET="1" * 32, AD_TO_TEXT_SOURCE_SECRET="2" * 32,
                        AD_TO_TEXT_GHL_ROUTES=str(self.put("routes.json", {"scope": target, "campaigns": []})))
        self.put("writer.json", writer)
        self.put("receiver.json", receiver)
        self.put("backfill.json", dict(AD_TO_TEXT_SYNC_SCOPES=sync, AD_TO_TEXT_SOURCE_RETENTION_DAYS="30"))
        env = self.put("command-center.env", owner_install.setting_text(
            dict(settings, AD_TO_TEXT_GHL_KEYRING=str(key_file), **(extra or {}))).rstrip("\n"))
        return self.config(profile, env, state, lanes, **config), env

    def stage(self, config):
        out = self.root/("stage" + str(len(list(self.root.glob("stage*")))))
        out.mkdir(mode=0o700)
        old = provision.os.umask(0o077)
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                provision.stage(config, out)
        finally:
            provision.os.umask(old)
        self.assertEqual(output.getvalue(), "")
        return out

    def value(self, env, name):
        rows = [r for r in env.read_text().splitlines() if r.startswith(name + "=")]
        self.assertLessEqual(len(rows), 1)
        return rows[0][len(name) + 2:-1] if rows else None

    def refused(self, config, env, name):
        before = env.read_bytes()
        for run in (provision.preflight, self.stage):
            with self.assertRaises(provision.SettingError) as caught:
                run(config)
            message = str(caught.exception)
            self.assertIn(name, message)
            for private_value in (GUARD, "other.example", "invented.", str(self.root)):
                self.assertNotIn(private_value, message)
        self.assertEqual(env.read_bytes(), before)

    def test_native_install_gets_the_writer_url_once_and_nothing_else(self):
        config, env = self.client("native_ghl")
        before = env.read_text()
        self.assertTrue(provision.preflight(config)["ok"])
        self.assertEqual(env.read_text(), before)
        out = self.stage(config)
        self.assertEqual(env.read_text(), before + "\n" + URL_KEY + "='" + GUARD + "'\n")
        self.assertEqual(json.loads((out/"writer.json").read_text())[URL_KEY], GUARD)
        self.assertNotIn(URL_KEY, json.loads((out/"server.json").read_text()))
        after = env.read_bytes()
        self.stage(config)
        self.assertEqual(env.read_bytes(), after)

    def test_external_install_gets_the_reviewed_fields_and_a_second_run_keeps_them(self):
        for responder in ("openclaw", "crm_sender_pro"):
            with self.subTest(responder=responder):
                self.setUp()
                config, env = self.client(responder, guardMessageFields=TAGS)
                self.stage(config)
                self.assertEqual(json.loads(self.value(env, FIELDS_KEY)), TAGS)
                self.assertEqual(self.value(env, URL_KEY), GUARD)
                after = env.read_bytes()
                self.stage(config)
                config.pop("guardMessageFields")
                self.stage(config)
                self.assertEqual(env.read_bytes(), after)

    def test_an_owner_value_in_another_key_order_is_kept(self):
        kept = json.dumps(dict(reversed(TAGS.items())))
        config, env = self.client("openclaw", extra={FIELDS_KEY: kept, URL_KEY: GUARD},
                                  guardMessageFields=TAGS)
        before = env.read_bytes()
        self.stage(config)
        self.assertEqual(env.read_bytes(), before)

    def test_missing_or_malformed_guard_url(self):
        for responder, url in [("native_ghl", None), ("native_ghl", "http://private.example.test/v1/guard"),
                               ("native_ghl", "https://private.example.test/other"),
                               ("openclaw", "https://private.example.test:8443/v1/guard"),
                               ("openclaw", "https://private.example.test/v1/guard?a=/v1/guard")]:
            with self.subTest(responder=responder, url=url):
                self.setUp()
                config, env = self.client(responder, url, guardMessageFields=TAGS)
                self.refused(config, env, URL_KEY)

    def test_external_fields_missing_or_malformed_have_no_default(self):
        bad = [None, "not-json", {}, dict(TAGS, extra="x"), dict(TAGS, contactId=" "),
               dict(TAGS, contactId=TAGS["messageId"]), dict(TAGS, contactId=7),
               dict(TAGS, contactId="$x"), dict(TAGS, contactId="it's")]
        for value in bad:
            with self.subTest(value=value):
                self.setUp()
                extra = {} if value is None else {"guardMessageFields": value}
                config, env = self.client("openclaw", **extra)
                self.refused(config, env, FIELDS_KEY)

    def test_native_install_refuses_guard_fields_in_the_input(self):
        config, env = self.client("native_ghl", guardMessageFields=TAGS)
        self.refused(config, env, "guardMessageFields")

    def test_a_different_or_broken_existing_value_is_never_overwritten(self):
        other = dict(TAGS, contactId="{{invented.other}}")
        for name, existing in [(URL_KEY, "https://other.example/v1/guard"), (URL_KEY, ""),
                               (FIELDS_KEY, json.dumps(other)), (FIELDS_KEY, "not-json")]:
            with self.subTest(name=name, existing=existing):
                self.setUp()
                config, env = self.client("openclaw", extra={name: existing}, guardMessageFields=TAGS)
                self.refused(config, env, name)

    def test_a_repeated_existing_line_is_refused(self):
        config, env = self.client("native_ghl", extra={URL_KEY: GUARD})
        env.write_text(env.read_text() + "export " + URL_KEY + "=" + GUARD + "\n")
        self.refused(config, env, URL_KEY)

    def library(self):
        manifest = self.put("guides/manifest.json", {"state": "approved"})
        return dict(guideRoot=str(manifest.parent),
                    guideSha256=hashlib.sha256(manifest.read_bytes()).hexdigest())

    def test_guide_library_is_unset_unless_the_server_serves_its_own_videos(self):
        config, env = self.client()
        self.stage(config)
        self.assertIsNone(self.value(env, GUIDE_KEY))
        library = self.library()
        config.update(library)
        self.stage(config)
        self.assertEqual(self.value(env, GUIDE_KEY), library["guideRoot"])
        config.pop("guideRoot")
        config.pop("guideSha256")
        after = env.read_bytes()
        self.stage(config)
        self.assertEqual(env.read_bytes(), after)

    def test_guide_library_missing_changed_or_different(self):
        for change in ("guideRoot", "guideSha256", "changed", "different"):
            with self.subTest(change=change):
                self.setUp()
                library = self.library()
                extra = {}
                if change == "changed":
                    self.put("guides/manifest.json", {"state": "edited"})
                elif change == "different":
                    extra = {GUIDE_KEY: "/other.example"}
                else:
                    library.pop(change)
                config, env = self.client(extra=extra, **library)
                self.refused(config, env, GUIDE_KEY)

    def test_pilot_settings_sit_beside_the_frozen_host_file(self):
        config, env = self.client("openclaw", pilot=True, guardMessageFields=TAGS,
                                  pilotLineFile="unused", accessFiles={})
        profile = json.loads(Path(config["rosterFile"]).read_text())[0]
        self.put("profile-fields.json", profile)
        self.put("service-access.json", {})
        self.put("state-paths.json", {"stateDir": config["stateDir"],
                                      "receiverSocket": config["stateDir"] + "/rx.sock"})
        key_file = json.loads(Path(config["settings"]["receiver"]).read_text())["AD_TO_TEXT_GHL_KEYRING"]
        self.put("ghl-keyring-path.txt", key_file + "\n")
        before = env.read_bytes()
        side = env.with_name("server-settings.json")
        with patch.object(provision, "verify_pilot_line"):
            provision.preflight(config)
            self.assertFalse(side.exists())
            self.stage(config)
            saved = json.loads(side.read_text())
            self.assertEqual(saved[URL_KEY], GUARD)
            self.assertEqual(json.loads(saved[FIELDS_KEY]), TAGS)
            self.assertEqual(set(saved), {URL_KEY, FIELDS_KEY})
            self.assertEqual(side.stat().st_mode & 0o7777, 0o600)
            config.pop("guardMessageFields")
            config.update(self.library())
            self.stage(config)
            self.assertEqual(json.loads(side.read_text()),
                             dict(saved, **{GUIDE_KEY: config["guideRoot"]}))
            config["guardMessageFields"] = dict(TAGS, contactId="{{invented.other}}")
            kept = side.read_bytes()
            with self.assertRaisesRegex(provision.SettingError, FIELDS_KEY):
                self.stage(config)
            self.assertEqual(side.read_bytes(), kept)
        self.assertEqual(env.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
