#!/usr/bin/env python3
"""Weekly-update pre-flight contract: shared-utils/fleet_preflight.py, its wiring in
update-skills.sh and shared-utils/fleet_refresh_runner.py, and the rule that no
update step touches a skill folder the repo does not ship.

Hermetic: every box tree is a temp dir, the Telegram CLI is a stub on PATH, the
provider smoke checks are replaced, the clock is a seam (FLEET_PREFLIGHT_NOW).

    python3 tests/unit/fleet-preflight.test.py
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
for _k in ("FLEET_STANDING_GATE_URL", "FLEET_STANDING_GATE_SECRET", "FLEET_PREFLIGHT_NOW",
           "FLEET_PREFLIGHT_FREE_BYTES", "FLEET_PREFLIGHT_MEM_FREE_PCT", "FLEET_PREFLIGHT_MAC_LEVEL",
           "FLEET_PREFLIGHT_PSI_SOME", "FLEET_PREFLIGHT_PSI_FULL", "FLEET_PROVIDER_STANDING_FILE",
           "FLEET_PREFLIGHT_RUN_ID", "FLEET_PREFLIGHT_NO_SEND"):
    os.environ.pop(_k, None)
import fleet_preflight as fp  # noqa: E402
import fleet_refresh_runner as runner  # noqa: E402

ORIG_SMOKE = fp._repo_smoke   # Base replaces it with a fake; one test needs the real classifier

GIB = 1024 ** 3
OWNER = "424242424"


def standalone_call(name):
    """Match an exact shell invocation with optional horizontal indentation."""
    return re.compile(r"^[ \t]*" + re.escape(name) + r"[ \t]*$", re.MULTILINE)


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


class Box:
    """A throwaway OpenClaw root with an owner chat and a stub `openclaw` CLI."""

    def __init__(self, owner=OWNER, hold=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="fleet-preflight-"))
        self.root = self.tmp / ".openclaw"
        (self.root / "workspace").mkdir(parents=True)
        (self.root / "openclaw.json").write_text("{}")
        st = {"ownerChat": owner} if owner else {}
        if hold:
            st["ownerSendsHold"] = True
        (self.root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(st))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.sent = self.tmp / "sent.jsonl"
        cli = self.bin / "openclaw"
        cli.write_text(
            "#!/usr/bin/env python3\nimport json,sys\n"
            "a=sys.argv[1:]\n"
            "t=a[a.index('--target')+1]; m=a[a.index('--message')+1]\n"
            f"open({str(self.sent)!r},'a').write(json.dumps({{'to':t,'text':m}})+'\\n')\n"
            "print(json.dumps({'ok':True,'payload':{'ok':True,'messageId':'7','chatId':t,'channel':'telegram'}}))\n")
        cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
        self.env = mock.patch.dict(os.environ, {"PATH": f"{self.bin}:{os.environ['PATH']}"})
        self.env.start()

    def messages(self):
        return [json.loads(l) for l in self.sent.read_text().splitlines()] if self.sent.exists() else []

    def close(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.close)
        p = mock.patch.dict(os.environ, {}, clear=False)
        p.start(); self.addCleanup(p.stop)
        for k in ("FLEET_PREFLIGHT_NOW", "FLEET_PREFLIGHT_FREE_BYTES", "FLEET_PREFLIGHT_MEM_FREE_PCT",
                  "FLEET_PREFLIGHT_MAC_LEVEL", "FLEET_PREFLIGHT_PSI_SOME", "FLEET_PREFLIGHT_PSI_FULL"):
            os.environ.pop(k, None)
        os.environ["FLEET_PROVIDER_STANDING_FILE"] = str(self.box.root / "provider-standing.json")
        # No test may reach a real provider: the repo smoke checks are replaced, and
        # every network probe is refused by a fake transport (a real local Ollama on
        # the machine running the test would otherwise answer /api/tags and decide
        # the model-provider gate).
        m = mock.patch.object(fp, "_repo_smoke", return_value=None)
        m.start(); self.addCleanup(m.stop)
        m = mock.patch.object(fp, "_get_json", return_value=(0, None, "ConnectionRefusedError"))
        m.start(); self.addCleanup(m.stop)
        # Nor may it read this machine's real key stores: by default NO provider key
        # resolves, so a provider counts as configured only through its config or the
        # external read point -- which is what the assertions below describe.
        m = mock.patch.object(fp, "_resolve_key", return_value="")
        m.start(); self.addCleanup(m.stop)
        # Quiet memory by default so each test isolates one check.
        os.environ.update(FLEET_PREFLIGHT_MEM_FREE_PCT="60", FLEET_PREFLIGHT_MAC_LEVEL="1",
                          FLEET_PREFLIGHT_FREE_BYTES=str(50 * GIB))

    def run_pf(self, phase="checks", standing="unknown", rid="r1"):
        return fp.run(phase, self.box.root, standing, True, rid)


class Constants(unittest.TestCase):
    def test_enforce_date_is_the_named_constant_and_matches_the_shell_copy(self):
        self.assertEqual(fp.FLEET_PREFLIGHT_ENFORCE_FROM.isoformat(), "2026-11-05")
        sh = (REPO / "update-skills.sh").read_text()
        self.assertEqual(re.findall(r'^FLEET_PREFLIGHT_ENFORCE_FROM="([\d-]+)"', sh, re.M), ["2026-11-05"])

    def test_storage_minimum_is_captures_plus_installs_plus_margin(self):
        self.assertEqual(fp.STORAGE_MIN_FREE_BYTES, 4 * GIB)
        self.assertGreaterEqual(fp.STORAGE_MIN_FREE_BYTES,
                                fp.STORAGE_CAPTURES_MAX_BYTES + fp.STORAGE_SAFETY_MARGIN_BYTES)

    def test_every_client_facing_string_says_convert_and_flow_only(self):
        texts = [fp.GRACE_TEXT] + [fp.note_text(i, "OpenRouter", g) for i in ("storage", "memory", "standing", "provider")
                                   for g in (True, False)]
        for t in texts:
            self.assertNotRegex(t, r"(?i)gohighlevel|\bghl\b|high level")
        for t in texts[1:]:
            self.assertTrue(t.rstrip().endswith("- Steph, BlackCEO Fleet Manager"))


class Storage(Base):
    def test_enough_space_proceeds(self):
        self.assertEqual(self.run_pf()["status"], "proceed")

    def test_low_space_pauses_even_in_the_grace_week(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-10-30"
        os.environ["FLEET_PREFLIGHT_FREE_BYTES"] = str(fp.STORAGE_MIN_FREE_BYTES - 1)
        r = self.run_pf()
        self.assertEqual((r["status"], r["pause_reasons"]), ("paused-preflight", ["storage"]))
        self.assertEqual(r["checks"]["storage"]["required_bytes"], fp.STORAGE_MIN_FREE_BYTES)

    def test_exactly_the_minimum_proceeds(self):
        os.environ["FLEET_PREFLIGHT_FREE_BYTES"] = str(fp.STORAGE_MIN_FREE_BYTES)
        self.assertEqual(self.run_pf()["status"], "proceed")


class Memory(Base):
    def heavy(self, **env):
        os.environ.update(env)
        return self.run_pf(rid=env.get("rid", "r1"))

    def test_mac_warn_level_is_not_heavy_and_critical_is(self):
        # Trevor's only memory rule (DEC6:3108-3124): red ONLY above 90 percent pressure.
        # Level 2 is Apple's "warn" and sits lit on an idle Mac Mini (measured on the operator
        # Mac Dec 9 2026: level 2 with 44-57 percent free); pausing on it was the false red that
        # switched the update's own safety check off (status P12).
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "2"
        self.assertEqual(self.run_pf(rid="lvl2")["status"], "proceed")
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "4"
        self.assertEqual(self.run_pf(rid="lvl4")["pause_reasons"], ["memory pressure"])

    def test_normal_level_is_fine(self):
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "1"
        self.assertEqual(self.run_pf()["status"], "proceed")

    def test_operator_mac_readings_do_not_pause_the_update(self):
        # The exact P12 case: the operator Mac measured Dec 9 2026 reads pressure level 2
        # (Apple's "warn", lit on an idle Mac Mini) with 44-57 percent free. On main this
        # paused the update, which is why both Dec 8 rolls ran with the safety check bypassed.
        os.environ.update(FLEET_PREFLIGHT_MAC_LEVEL="2", FLEET_PREFLIGHT_MEM_FREE_PCT="44")
        self.assertEqual(self.run_pf(rid="p12")["status"], "proceed")
        os.environ["FLEET_PREFLIGHT_MEM_FREE_PCT"] = "57"
        self.assertEqual(self.run_pf(rid="p12b")["status"], "proceed")

    def test_low_free_percentage_is_heavy(self):
        os.environ["FLEET_PREFLIGHT_MEM_FREE_PCT"] = "9"
        self.assertEqual(self.run_pf()["status"], "paused-preflight")
        os.environ["FLEET_PREFLIGHT_MEM_FREE_PCT"] = "10"
        self.assertEqual(self.run_pf(rid="r2")["status"], "proceed")

    def test_linux_pressure_stall_thresholds(self):
        os.environ.update(FLEET_PREFLIGHT_PSI_SOME="26.0")
        self.assertEqual(self.run_pf(rid="a")["status"], "paused-preflight")
        os.environ.update(FLEET_PREFLIGHT_PSI_SOME="25.0", FLEET_PREFLIGHT_PSI_FULL="5.1")
        self.assertEqual(self.run_pf(rid="b")["status"], "paused-preflight")
        os.environ.update(FLEET_PREFLIGHT_PSI_SOME="25.0", FLEET_PREFLIGHT_PSI_FULL="5.0")
        self.assertEqual(self.run_pf(rid="c")["status"], "proceed")

    def test_retry_is_bounded_and_a_calm_run_resets_it(self):
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "4"
        outs = [self.run_pf(rid=f"run{i}")["status"] for i in range(fp.MEMORY_MAX_DEFERRALS + 1)]
        self.assertEqual(outs, ["paused-preflight"] * fp.MEMORY_MAX_DEFERRALS + ["proceed"])
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "1"
        self.assertEqual(self.run_pf(rid="calm")["status"], "proceed")
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "4"
        self.assertEqual(self.run_pf(rid="again")["status"], "paused-preflight")

    def test_two_phases_of_one_run_count_as_one_deferral(self):
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "4"
        self.run_pf("early", rid="same"); self.run_pf("checks", rid="same")
        n = json.loads((self.box.root / "fleet-preflight" / "memory-deferrals.json").read_text())["count"]
        self.assertEqual(n, 1)


class Standing(Base):
    def test_grace_week_warns_and_notifies_but_does_not_pause(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-04T23:59:59Z"
        r = self.run_pf("standing", "blocked")
        self.assertEqual((r["status"], r["grace_active"], r["checks"]["standing"]["status"]), ("proceed", True, "warn"))
        (msg,) = self.box.messages()
        self.assertIn(fp.GRACE_TEXT, msg["text"])
        self.assertEqual(msg["to"], OWNER)

    def test_from_the_enforce_date_it_pauses(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-05"
        r = self.run_pf("standing", "blocked")
        self.assertEqual((r["status"], r["pause_reasons"]), ("paused-preflight", ["account standing"]))
        self.assertNotIn(fp.GRACE_TEXT, self.box.messages()[0]["text"])

    def test_allowed_sends_nothing(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        self.assertEqual(self.run_pf("standing", "allowed")["status"], "proceed")
        self.assertEqual(self.box.messages(), [])


class Providers(Base):
    def standing_file(self, **entries):
        stamp = os.environ.get("FLEET_PREFLIGHT_NOW", "2026-11-06") + "T00:00:00Z"
        (self.box.root / "provider-standing.json").write_text(json.dumps(
            {k: {"status": v, "checked_at": stamp, "detail": "x"} for k, v in entries.items()}))

    def test_unconfigured_providers_are_skipped_and_never_block(self):
        """AMENDMENT 2026-12-06: a provider the box does not use (no key, not in its
        model config, no external result) is SKIPPED -- never a failure, never a pause.
        kie.ai is not a model provider for the OR gate and keeps its own gate."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_pf()
        pv = r["checks"]["providers"]
        for p in ("ollama", "agnes", "openrouter"):
            self.assertEqual(pv[p]["status"], "skipped", p)
            self.assertEqual(pv[p]["source"], "not-configured", p)
        self.assertEqual(pv["kie"]["status"], "external-check-not-wired")
        self.assertEqual(pv["gemini"]["status"], "not-configured")
        self.assertEqual(r["checks"]["model_provider_gate"]["status"], "skipped")
        self.assertEqual(r["status"], "proceed")

    def test_external_fail_pauses_after_the_enforce_date_and_only_warns_before(self):
        self.standing_file(kie="fail")
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        self.assertEqual(self.run_pf()["pause_reasons"], ["kie.ai standing"])
        shutil.rmtree(self.box.root / "fleet-preflight")
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-10-30"
        self.standing_file(kie="fail")
        r = self.run_pf()
        self.assertEqual((r["status"], r["checks"]["providers"]["kie"]["enforced"]), ("proceed", False))
        self.assertIn(fp.GRACE_TEXT, self.box.messages()[-1]["text"])

    def test_external_ok_is_consumed(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        self.standing_file(agnes="ok")
        self.assertEqual(self.run_pf()["checks"]["providers"]["agnes"]["status"], "ok")

    def test_a_stale_external_result_is_ignored(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        (self.box.root / "provider-standing.json").write_text(json.dumps(
            {"ollama": {"status": "fail", "checked_at": "2026-10-01T00:00:00Z"}}))
        r = self.run_pf()
        # A stale result is no evidence at all: ollama is not configured here, so it
        # is skipped and nothing pauses.
        self.assertEqual((r["status"], r["checks"]["providers"]["ollama"]["status"]), ("proceed", "skipped"))

    def test_repo_smoke_auth_failure_is_a_fail_and_a_network_blip_is_only_a_warn(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        with mock.patch.object(fp, "_repo_smoke", side_effect=lambda p, r: ("fail", "HTTP Error 429: quota") if p == "gemini" else None):
            r = self.run_pf()
            self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
            self.assertEqual(r["checks"]["providers"]["gemini"]["status"], "fail")
        shutil.rmtree(self.box.root / "fleet-preflight")
        with mock.patch.object(fp, "_repo_smoke", side_effect=lambda p, r: ("warn", "timed out") if p == "gemini" else None):
            r = self.run_pf()
            self.assertEqual((r["status"], r["checks"]["providers"]["gemini"]["status"]), ("proceed", "warn"))

    def test_gemini_fail_is_informational_and_never_pauses_or_notifies(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        with mock.patch.object(fp, "_repo_smoke", side_effect=lambda p, r: ("fail", "HTTP Error 402: Payment Required") if p == "gemini" else None):
            r = self.run_pf()
        g = r["checks"]["providers"]["gemini"]
        self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
        self.assertEqual((g["status"], g["enforced"], g["informational"]), ("fail", False, True))
        self.assertEqual(self.box.messages(), [])

    def test_the_smoke_classifier_never_calls_a_timeout_an_auth_failure(self):
        def eh(msg):
            return mock.Mock(load_openclaw_json=lambda r: {},
                             _smoke_embed_google=lambda k: (False, msg))
        for msg, want in (("smoke FAILED: TimeoutError: timed out", "warn"),
                          ("smoke FAILED: HTTPError: HTTP Error 402: Payment Required, insufficient credit", "fail"),
                          ("smoke FAILED: HTTPError: HTTP Error 403: Forbidden", "fail")):
            with mock.patch.dict(sys.modules, {"embedding_health": eh(msg)}):
                with mock.patch.object(fp, "_resolve_key", lambda p, c: "k" * 30):
                    self.assertEqual(ORIG_SMOKE("gemini", self.box.root)[0], want, msg)
        with mock.patch.dict(sys.modules, {"embedding_health": eh("x")}):
            with mock.patch.object(fp, "_resolve_key", lambda p, c: ""):
                self.assertIsNone(ORIG_SMOKE("gemini", self.box.root))


class OpenRouterStanding(Base):
    """OpenRouter standing is the KEY's standing (GET /api/v1/key), never its embeddings;
    and (AMENDMENT 2026-12-06) the model providers are weighed by an OR gate: the update
    proceeds while AT LEAST ONE of Ollama / OpenRouter / Agnes is in good standing. A pause
    needs all three of the box's configured ones to fail.
    Order: supervisor/ORDER-preflight-openrouter-false-pause.md (Trevor's words in its
    AMENDMENT section)."""

    KEY = "test-openrouter-key-" + "a1b2c3d4" * 3   # key-shaped; may never appear in any output

    def transport(self, routes):
        """A fake _get_json. `routes` maps a URL fragment -> (status, body, err), or the
        callable (url, key) -> (status, body, err). Matched by substring, first wins."""
        calls = []

        def fake(url, key=""):
            self.assert_not_leaked(url)
            calls.append((url, key))
            for frag, reply in routes.items():
                if frag in url:
                    return reply(url, key) if callable(reply) else reply
            return 0, None, "ConnectionRefusedError"
        fake.calls = calls
        return fake

    def keys(self, providers=("ollama", "openrouter", "agnes")):
        """A _resolve_key stand-in: a key resolves for exactly the named providers.
        Base stubs _resolve_key to "" so no real box store is read; every test in
        this class replaces that stub with this table."""
        wanted = set(providers)

        def resolve(provider, cfg):
            return self.KEY if provider in wanted else ""
        return resolve

    def eh(self, emb=(False, 'openrouter/text-embedding-3-small smoke FAILED: HTTPError: 401')):
        """embedding_health stand-in: the two smokes are fake; key resolution is not
        consulted here (see keys())."""
        return mock.Mock(
            load_openclaw_json=lambda r: {},
            _smoke_embed_openrouter=lambda k: emb,
            _smoke_embed_google=lambda k: (True, "gemini-embedding-2 smoke OK: 3072-dim vector"),
            _resolve_memory_search_provider=lambda cfg: "gemini")

    def assert_not_leaked(self, text):
        for chunk in (self.KEY, self.KEY[-24:]):
            self.assertNotIn(chunk, str(text), "an OpenRouter key reached output")

    def run_with(self, routes, providers=("ollama", "openrouter", "agnes"),
                 cfg=None):
        """Run the checks phase: a fake transport, a fake embedding_health, and a
        key table naming which providers this box has. No real key store is read."""
        eh = self.eh()
        eh.load_openclaw_json = lambda r: (cfg or {})
        with mock.patch.dict(sys.modules, {"embedding_health": eh}):
            with mock.patch.object(fp, "_repo_smoke", ORIG_SMOKE):   # Base stubs it out
                with mock.patch.object(fp, "_resolve_key", self.keys(providers)):
                    with mock.patch.object(fp, "_get_json", self.transport(routes)):
                        return fp.run("checks", self.box.root, "unknown", True, "r1")

    def prov(self, r, p="openrouter"):
        return r["checks"]["providers"][p]

    def gate(self, r):
        return r["checks"]["model_provider_gate"]

    OK_KEY = (200, {"data": {"label": "x", "limit": 1000, "limit_remaining": 747.42}}, "")
    OK_MODELS = (200, {"data": [{"id": "m"}]}, "")

    # ---- base order (2026-12-06 morning): /key decides, embeddings never pause ----

    def test_openrouter_key_200_plus_embeddings_401_is_not_paused(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": self.OK_KEY, "agnes-ai.com": self.OK_MODELS})
        self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
        p = self.prov(r)
        self.assertEqual((p["status"], p["source"]), ("ok", "repo-probe"))
        self.assertIn("embeddings not available for this key", p["detail"])
        self.assertIn("gemini", p["detail"])
        self.assert_not_leaked(json.dumps(r))

    def test_openrouter_key_401_alone_no_longer_pauses_when_agnes_is_ok(self):
        """The AMENDMENT changes this case from the base order: one failed model
        provider is not a pause while another is in good standing."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (401, None, ""), "agnes-ai.com": self.OK_MODELS})
        self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
        self.assertEqual(self.prov(r)["status"], "fail")
        self.assertEqual(self.gate(r)["status"], "ok")
        self.assertIn("401", self.prov(r)["detail"])
        self.assert_not_leaked(json.dumps(r))

    def test_openrouter_key_200_with_zero_remaining_still_fails_its_probe(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (200, {"data": {"limit": 1000, "limit_remaining": 0}}, ""),
                           "agnes-ai.com": self.OK_MODELS})
        self.assertEqual(self.prov(r)["status"], "fail")
        self.assertIn("limit_remaining", self.prov(r)["detail"])
        self.assertEqual(r["status"], "proceed")   # Agnes carries the gate
        self.assert_not_leaked(json.dumps(r))

    def test_openrouter_timeout_is_a_warn_not_a_fail(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (0, None, "TimeoutError")}, providers=())
        p = self.prov(r)
        self.assertEqual((p["status"], p["source"]), ("skipped", "not-configured"))   # no key -> skipped
        r2 = self.run_with({"openrouter.ai": (0, None, "TimeoutError"), "agnes-ai.com": self.OK_MODELS})
        p2 = self.prov(r2)
        self.assertEqual(p2["status"], "warn")
        self.assertIn("fail open", p2["detail"])
        self.assertEqual(r2["status"], "proceed")

    # ---- AMENDMENT (Trevor, 2026-12-06 ~4:45 AM): the OR gate ----

    def test_openrouter_401_with_ollama_ok_is_not_paused(self):
        """Trevor's first amendment case: OpenRouter 401 + Ollama ok -> NOT paused."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (401, None, ""), "ollama.com": self.OK_MODELS})
        self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
        self.assertEqual(self.prov(r)["status"], "fail")
        self.assertEqual(self.prov(r, "ollama")["status"], "ok")
        self.assertEqual(self.gate(r)["status"], "ok")
        self.assertEqual(self.gate(r)["configured"], ["ollama", "openrouter", "agnes"])

    def test_all_three_fail_pauses(self):
        """Second amendment case: every configured model provider fails -> paused."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (401, None, ""),
                           "ollama.com": (401, None, ""),
                           "agnes-ai.com": (401, None, "")})
        self.assertEqual(r["status"], "paused-preflight")
        self.assertEqual(r["pause_reasons"], ["model provider standing"])
        self.assertEqual(self.gate(r)["status"], "fail")
        self.assertEqual({p: self.prov(r, p)["status"] for p in fp.MODEL_PROVIDERS},
                         {"ollama": "fail", "openrouter": "fail", "agnes": "fail"})
        self.assert_not_leaked(json.dumps(r))

    def test_only_agnes_configured_and_ok_is_not_paused(self):
        """Third amendment case: only Agnes configured, and ok -> NOT paused. The other
        two are skipped (the client stopped using them), never failures."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"agnes-ai.com": self.OK_MODELS}, providers=("agnes",))
        self.assertEqual((r["status"], r["pause_reasons"]), ("proceed", []))
        self.assertEqual(self.prov(r, "agnes")["status"], "ok")
        for p in ("ollama", "openrouter"):
            self.assertEqual(self.prov(r, p)["status"], "skipped", p)
        self.assertEqual(self.gate(r)["status"], "ok")
        self.assertEqual(self.gate(r)["configured"], ["agnes"])

    def test_no_openrouter_key_configured_is_skipped_not_a_failure(self):
        """Fourth amendment case: no OpenRouter key -> OpenRouter skipped, not a failure,
        and it is not even probed (no request is made for it)."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        t = self.transport({"ollama.com": self.OK_MODELS})
        with mock.patch.dict(sys.modules, {"embedding_health": self.eh()}):
            with mock.patch.object(fp, "_repo_smoke", ORIG_SMOKE):
                with mock.patch.object(fp, "_resolve_key", self.keys(("ollama", "agnes"))):
                    with mock.patch.object(fp, "_get_json", t):
                        r = fp.run("checks", self.box.root, "unknown", True, "r1")
        self.assertEqual(self.prov(r)["status"], "skipped")
        self.assertEqual(self.prov(r)["source"], "not-configured")
        self.assertEqual([u for u, _k in t.calls if "openrouter.ai" in u], [],
                         "OpenRouter was probed although the box has no key for it")
        self.assertEqual(r["status"], "proceed")

    def test_one_request_per_provider_never_per_model(self):
        """The amendment's rule: ONE request per provider. Three probes, three calls."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        t = self.transport({"openrouter.ai": self.OK_KEY, "ollama.com": self.OK_MODELS,
                            "agnes-ai.com": self.OK_MODELS})
        with mock.patch.dict(sys.modules, {"embedding_health": self.eh()}):
            with mock.patch.object(fp, "_repo_smoke", ORIG_SMOKE):
                with mock.patch.object(fp, "_resolve_key", self.keys()):
                    with mock.patch.object(fp, "_get_json", t):
                        fp.run("checks", self.box.root, "unknown", True, "r1")
        hosts = sorted({u.split("/")[2] for u, _k in t.calls})
        self.assertEqual(hosts, ["apihub.agnes-ai.com", "ollama.com", "openrouter.ai"], t.calls)
        self.assertEqual(len(t.calls), 3, f"expected one request per provider, saw {t.calls}")

    def test_kie_and_gemini_keep_their_own_gates(self):
        """The OR gate covers Ollama/OpenRouter/Agnes only. A kie.ai external failure
        and a Gemini smoke failure still pause on their own, with their own reasons."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        (self.box.root / "provider-standing.json").write_text(json.dumps(
            {"kie": {"status": "fail", "checked_at": "2026-11-06T00:00:00Z", "detail": "402"}}))
        r = self.run_with({"openrouter.ai": self.OK_KEY})
        self.assertIn("kie.ai standing", r["pause_reasons"])
        self.assertNotIn("model provider standing", r["pause_reasons"])

    def test_the_gate_alone_names_the_pause_and_the_note_is_one_per_week(self):
        """All three fail: one pause reason, and at most one model-provider note."""
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-06"
        r = self.run_with({"openrouter.ai": (401, None, ""), "ollama.com": (401, None, ""),
                           "agnes-ai.com": (401, None, "")})
        self.assertEqual(r["pause_reasons"], ["model provider standing"])
        self.assertEqual(r["notices"].get("provider:model"), "sent")
        for p in fp.MODEL_PROVIDERS:
            self.assertNotIn(f"provider:{p}", r["notices"], "per-provider note alongside the gate note")

    def test_grace_week_warns_for_all_three_failing_without_pausing(self):
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-10-30"
        r = self.run_with({"openrouter.ai": (401, None, ""), "ollama.com": (401, None, ""),
                           "agnes-ai.com": (401, None, "")})
        self.assertEqual((r["status"], r["grace_active"]), ("proceed", True))
        self.assertEqual(self.gate(r)["status"], "fail")
        self.assertIn(fp.GRACE_TEXT, self.box.messages()[-1]["text"])


class Notices(Base):
    def storage_low(self):
        os.environ["FLEET_PREFLIGHT_FREE_BYTES"] = "1"

    def test_one_note_per_issue_per_week_through_the_clients_own_agent(self):
        self.storage_low()
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-02"   # Monday, ISO week 45
        r1 = self.run_pf(rid="a"); r2 = self.run_pf(rid="b")
        self.assertEqual((r1["notices"]["storage"], r2["notices"]["storage"]), ("sent", "already-noted-this-week"))
        self.assertEqual(len(self.box.messages()), 1)
        txt = self.box.messages()[0]["text"]
        self.assertIn("I'll let you know so your AI can help you free up space", txt)
        self.assertTrue(txt.endswith("- Steph, BlackCEO Fleet Manager"))
        os.environ["FLEET_PREFLIGHT_NOW"] = "2026-11-09"   # next ISO week: one more
        self.assertEqual(self.run_pf(rid="c")["notices"]["storage"], "sent")

    def test_memory_note_text(self):
        os.environ["FLEET_PREFLIGHT_MAC_LEVEL"] = "4"
        self.run_pf()
        t = self.box.messages()[0]["text"].lower()
        self.assertTrue("busy" in t and "waiting so nothing gets interrupted" in t and "try again" in t, t)

    def test_weekly_cap(self):
        self.storage_low()
        os.environ.update(FLEET_PREFLIGHT_MAC_LEVEL="4", FLEET_PREFLIGHT_NOW="2026-11-06")
        (self.box.root / "provider-standing.json").write_text(json.dumps(
            {"kie": {"status": "fail", "checked_at": "2026-11-06T00:00:00Z"}}))
        r = self.run_pf()
        self.assertEqual(sorted(r["notices"].values()), ["sent", "sent", "weekly-note-cap"])
        self.assertEqual(len(self.box.messages()), fp.NOTE_CAP_PER_WEEK)

    def test_an_operator_chat_is_refused(self):
        self.box.close(); self.box = Box(owner="6771245262"); self.addCleanup(self.box.close)
        os.environ["FLEET_PROVIDER_STANDING_FILE"] = str(self.box.root / "provider-standing.json")
        self.storage_low()
        self.assertEqual(self.run_pf()["notices"]["storage"], "refused-operator-chat")
        self.assertEqual(self.box.messages(), [])

    def test_owner_sends_hold_silences_the_note_but_not_the_pause(self):
        self.box.close(); self.box = Box(hold=True); self.addCleanup(self.box.close)
        os.environ["FLEET_PROVIDER_STANDING_FILE"] = str(self.box.root / "provider-standing.json")
        self.storage_low()
        r = self.run_pf()
        self.assertEqual((r["status"], r["notices"]["storage"]), ("paused-preflight", "owner-sends-hold"))
        self.assertEqual(self.box.messages(), [])

    def test_no_owner_chat_sends_nothing(self):
        self.box.close(); self.box = Box(owner=""); self.addCleanup(self.box.close)
        os.environ["FLEET_PROVIDER_STANDING_FILE"] = str(self.box.root / "provider-standing.json")
        self.storage_low()
        self.assertEqual(self.run_pf()["notices"]["storage"], "no-owner-chat")

    def test_a_failed_send_is_not_recorded_so_the_next_run_retries(self):
        self.storage_low()
        (self.box.bin / "openclaw").write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.run_pf(rid="a")["notices"]["storage"], "send-unverified")
        (self.box.bin / "openclaw").write_text(
            "#!/usr/bin/env python3\nimport json,sys\na=sys.argv[1:];t=a[a.index('--target')+1]\n"
            "print(json.dumps({'ok':True,'payload':{'ok':True,'messageId':'9','chatId':t,'channel':'telegram'}}))\n")
        self.assertEqual(self.run_pf(rid="b")["notices"]["storage"], "sent")


class Cli(Base):
    def cli(self, *a, **env):
        e = {**os.environ, **env, "OPENCLAW_ROOT": str(self.box.root)}
        return subprocess.run([sys.executable, str(REPO / "shared-utils/fleet_preflight.py"), *a, "--no-notify"],
                              capture_output=True, text=True, env=e)

    def test_exit_10_and_the_marker_line_when_paused(self):
        r = self.cli("--phase", "early", FLEET_PREFLIGHT_FREE_BYTES="1")
        self.assertEqual(r.returncode, 10)
        self.assertIn("FLEET-PREFLIGHT-PAUSED: storage", r.stdout)
        self.assertEqual(json.loads((self.box.root / "fleet-preflight/status.json").read_text())["status"], "paused-preflight")

    def test_exit_0_when_clear(self):
        self.assertEqual(self.cli("--phase", "early").returncode, 0)

    def test_an_internal_error_fails_open(self):
        with mock.patch.object(fp, "run", side_effect=RuntimeError("boom")):
            self.assertEqual(fp.main(["--phase", "early", "--root", str(self.box.root)]), 0)


class Wiring(unittest.TestCase):
    def assert_preflight_order(self, sh):
        calls = []
        for name in ("fleet_standing_gate", "fleet_preflight_checks"):
            match = standalone_call(name).search(sh)
            self.assertIsNotNone(match, f"Missing standalone {name} invocation")
            calls.append(match.start())
        extraction = sh.find('TEMP_EXTRACT="/tmp/openclaw-onboarding-update"')
        self.assertNotEqual(extraction, -1, "Missing update extraction boundary")
        self.assertLess(calls[0], calls[1])
        self.assertLess(calls[1], extraction)

    def test_wiring_accepts_top_level_and_function_body_indentation_only(self):
        for indent in ("", "  ", "\t"):
            sh = "main() {\n" + "\n".join(indent + line for line in (
                "fleet_standing_gate", "fleet_preflight_checks",
                'TEMP_EXTRACT="/tmp/openclaw-onboarding-update"')) + "\n}\n"
            with self.subTest(indent=indent):
                self.assert_preflight_order(sh)

    def test_wiring_still_refuses_missing_or_reordered_gate_preflight_and_extraction(self):
        lines = ["fleet_standing_gate", "fleet_preflight_checks",
                 'TEMP_EXTRACT="/tmp/openclaw-onboarding-update"']
        invalid = [lines[:index] + lines[index + 1:] for index in range(3)]
        invalid.extend(([lines[1], lines[0], lines[2]],
                        [lines[0], lines[2], lines[1]],
                        [lines[2], lines[0], lines[1]]))
        for lines_ in invalid:
            with self.subTest(lines=lines_), self.assertRaises(AssertionError):
                self.assert_preflight_order("\n".join("  " + line for line in lines_))

    def test_comments_definitions_and_longer_identifiers_are_not_call_evidence(self):
        for invalid in ("# fleet_standing_gate", "fleet_standing_gate() { :; }",
                        "fleet_standing_gate_extra"):
            sh = "\n".join((invalid, "  fleet_preflight_checks",
                            '  TEMP_EXTRACT="/tmp/openclaw-onboarding-update"'))
            with self.subTest(invalid=invalid), self.assertRaises(AssertionError):
                self.assert_preflight_order(sh)

    def test_runner_parses_the_marker_and_counts_client_skills_apart(self):
        self.assertEqual(runner._preflight_reasons("x\nFLEET-PREFLIGHT-PAUSED: storage, memory pressure\n"), "storage, memory pressure")
        self.assertEqual(runner._preflight_reasons("nothing"), "")
        t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, t, True)
        repo, skills = t / "repo", t / "skills"
        for d in ("01-a", "02-b-ARCHIVED"):
            (repo / d).mkdir(parents=True)
        for d in ("01-a", "02-b", "58-ghl-page-rebuild", "01-a.bak-roll-1", "not-a-skill"):
            (skills / d).mkdir(parents=True)
        self.assertEqual(runner._client_extra_skills(skills, repo), ["58-ghl-page-rebuild"])

    def test_runner_pauses_before_the_snapshot(self):
        t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, t, True)
        (t / "root").mkdir()
        res = runner.BoxResult("b", False)
        with mock.patch.dict(os.environ, {"FLEET_PREFLIGHT_FREE_BYTES": "1", "FLEET_PREFLIGHT_NO_SEND": "1",
                                          "FLEET_PREFLIGHT_MEM_FREE_PCT": "60", "FLEET_PREFLIGHT_MAC_LEVEL": "1"}):
            why = runner.step_preflight_early({"root": str(t / "root")}, REPO / "shared-utils", res)
        self.assertEqual(why, "storage")
        self.assertEqual(res.preflight["status"], "paused-preflight")

    def test_update_skills_runs_the_preflight_after_the_gate_and_before_install(self):
        sh = (REPO / "update-skills.sh").read_text()
        self.assert_preflight_order(sh)
        self.assertIn("FLEET-PREFLIGHT-PAUSED", (REPO / "shared-utils/fleet_preflight.py").read_text())


class ShellBlock(Base):
    """The FLEET-PREFLIGHT-V1 block of update-skills.sh, extracted and run for real."""

    def run_block(self, helper=True, **env):
        sh = (REPO / "update-skills.sh").read_text()
        blk = sh[sh.index("#=== BEGIN FLEET-PREFLIGHT-V1 ==="):sh.index("#=== END FLEET-PREFLIGHT-V1 ===")]
        # Keep a surrounding --help conditional syntactically valid while
        # replacing its call: this harness invokes the function exactly once.
        blk = standalone_call("fleet_preflight_checks").sub(":", blk, count=1)
        f = self.box.tmp / "blk.sh"
        f.write_text(blk + '\nfleet_preflight_checks\necho __AFTER__\n')
        if helper:
            (self.box.root / "skills").mkdir(exist_ok=True)
            link = self.box.root / "skills" / "shared-utils"
            if not link.exists():
                link.symlink_to(REPO / "shared-utils")
        e = {**os.environ, "OPENCLAW_ROOT": str(self.box.root), "OC_CONFIG": str(self.box.root),
             "HOME": str(self.box.tmp), "FLEET_PREFLIGHT_NO_SEND": "1", **env}
        return subprocess.run(["bash", str(f)], capture_output=True, text=True, env=e)

    def test_paused_box_prints_the_marker_exits_75_and_runs_nothing_after(self):
        r = self.run_block(FLEET_PREFLIGHT_FREE_BYTES="1")
        self.assertEqual(r.returncode, 75)   # EX_TEMPFAIL: paused is never "exit 0, update done"
        self.assertIn("FLEET-PREFLIGHT-PAUSED: storage", r.stdout)
        self.assertNotIn("__AFTER__", r.stdout)

    def test_clear_box_goes_on(self):
        r = self.run_block()
        self.assertEqual(r.returncode, 0)
        self.assertIn("__AFTER__", r.stdout)

    def test_missing_helper_fails_open(self):
        r = self.run_block(helper=False, FLEET_PREFLIGHT_FREE_BYTES="1")
        self.assertIn("proceeding (fail open)", r.stdout)
        self.assertIn("__AFTER__", r.stdout)

    def test_bypass(self):
        r = self.run_block(FLEET_PREFLIGHT_FREE_BYTES="1", FLEET_PREFLIGHT_BYPASS="1")
        self.assertIn("__AFTER__", r.stdout)
        self.assertEqual(r.stdout.count("[preflight] bypassed"), 1)


class ReleaseCopy(Base):
    """PREFLIGHT-FROM-RELEASE: no sibling shared-utils + a known release -> the release's
    pre-flight runs; a failed fetch -> the installed copy runs, with a note. Fake release over
    file:// (curl reads it), temp dirs only, no network."""

    FILES = "fleet_preflight.py embedding_health.py interview_invitation.py interview_completion.py resolve_db.py service_env.py".split()

    def stamp(self, dest, marker):
        dest.mkdir(parents=True, exist_ok=True)
        for f in self.FILES:
            txt = (REPO / "shared-utils" / f).read_text()
            if f == "fleet_preflight.py":
                txt = txt.replace("from __future__ import annotations\n",
                                  "from __future__ import annotations\nprint('%s')\n" % marker, 1)
            (dest / f).write_text(txt)

    def run_block(self, ref, release_files=True, bad_module=None, **env):
        sh = (REPO / "update-skills.sh").read_text()
        helper = sh[sh.index("FLEET_PF_RELEASE_FILES="):sh.index("fleet_standing_gate() {")]
        blk = sh[sh.index("#=== BEGIN FLEET-PREFLIGHT-V1 ==="):sh.index("#=== END FLEET-PREFLIGHT-V1 ===")]
        blk = standalone_call("fleet_preflight_checks").sub(":", blk, count=1)
        rel = self.box.tmp / "rel" / ref / "shared-utils"
        if release_files:
            self.stamp(rel, "RELEASE-COPY-RAN")
            if bad_module:
                (rel / bad_module).write_text("404: Not Found\\n")
        self.stamp(self.box.root / "skills" / "shared-utils", "INSTALLED-COPY-RAN")
        pin = 'RELEASE_REF="%s"\n_release_pin_root() { printf %%s "$OPENCLAW_ROOT"; }\n' % ref
        f = self.box.tmp / "blk.sh"
        f.write_text(pin + helper + blk + '\nfleet_preflight_checks\necho __AFTER__\n')
        e = {**os.environ, "OPENCLAW_ROOT": str(self.box.root), "OC_CONFIG": str(self.box.root),
             "HOME": str(self.box.tmp), "FLEET_PREFLIGHT_NO_SEND": "1",
             "FLEET_PREFLIGHT_RELEASE_BASE_URL": (self.box.tmp / "rel").as_uri(), **env}
        return subprocess.run(["bash", str(f)], capture_output=True, text=True, env=e)

    def test_no_sibling_and_release_known_runs_the_release_copy(self):
        r = self.run_block("a" * 40)
        self.assertIn("RELEASE-COPY-RAN", r.stdout)
        self.assertNotIn("INSTALLED-COPY-RAN", r.stdout)
        self.assertIn("running the pre-flight from release " + "a" * 40, r.stdout)
        self.assertIn("__AFTER__", r.stdout)
        self.assertEqual(list((self.box.root / "fleet-preflight").glob("release-copy.*")), [])

    def test_fetch_fails_falls_back_to_installed_copy_with_a_note(self):
        r = self.run_block("b" * 40, release_files=False)
        self.assertIn("INSTALLED-COPY-RAN", r.stdout)
        self.assertNotIn("RELEASE-COPY-RAN", r.stdout)
        self.assertIn("using the installed pre-flight copy", r.stdout)
        self.assertEqual(list((self.box.root / "fleet-preflight").glob("release-copy.*")), [])

    def test_invalid_python_from_the_release_falls_back(self):
        r = self.run_block("c" * 40, bad_module="service_env.py")
        self.assertIn("INSTALLED-COPY-RAN", r.stdout)
        self.assertIn("service_env.py", r.stdout)

    def test_opt_out_env_uses_installed_copy(self):
        r = self.run_block("d" * 40, FLEET_PREFLIGHT_NO_RELEASE_FETCH="1")
        self.assertIn("INSTALLED-COPY-RAN", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
