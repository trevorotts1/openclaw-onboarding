#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: multi_voice_tts.py tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: no Fish Audio request, no network, no temp
# audio. The module is imported directly and the env stores are pointed at an
# empty temp HOME.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_multi_voice_tts.py
# =============================================================================
"""Host voice, permission and credit behaviour of the multi-voice renderer."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_TARGET = _HERE.parent.parent / "multi_voice_tts.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("multi_voice_tts", str(_TARGET))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MV = _load_module()


class _EnvIsolated(unittest.TestCase):
    def setUp(self):
        self._saved = {}
        for name in MV.FISH_KEY_KEYS + MV.HOST_VOICE_KEYS + ("HOME",):
            self._saved[name] = os.environ.get(name)
        for name in MV.FISH_KEY_KEYS + MV.HOST_VOICE_KEYS:
            os.environ.pop(name, None)
        self.tmp = tempfile.TemporaryDirectory(prefix="mv-tts-test-")
        os.environ["HOME"] = self.tmp.name
        self._files = MV.SECRET_ENV_FILES
        self._openclaw = MV.OPENCLAW_CONFIG_FILES
        MV.SECRET_ENV_FILES = ()
        MV.OPENCLAW_CONFIG_FILES = ()

    def tearDown(self):
        MV.SECRET_ENV_FILES = self._files
        MV.OPENCLAW_CONFIG_FILES = self._openclaw
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()


class HostVoiceReferenceTest(_EnvIsolated):
    def test_host_voice_alias_accepted(self):
        os.environ["FISH_AUDIO_REFERENCE_ID"] = "voice-one"
        source = MV.check_host_reference("voice-one")
        self.assertEqual(source, "env:FISH_AUDIO_REFERENCE_ID")

    def test_host_voice_mismatch_refused(self):
        os.environ["FISH_AUDIO_VOICE_ID"] = "voice-one"
        with self.assertRaises(MV.UsageError) as cm:
            MV.check_host_reference("voice-two")
        self.assertIn("does not match the approved host voice", str(cm.exception))

    def test_host_voice_missing_refused(self):
        with self.assertRaises(MV.UsageError) as cm:
            MV.check_host_reference("voice-one")
        self.assertIn("no approved host voice setting", str(cm.exception))

    def test_fish_key_resolves_under_gate_alias(self):
        os.environ["FISH_API_KEY"] = "test-key-value"
        self.assertEqual(MV.resolve_fish_key(), "test-key-value")


class PermissionRecheckTest(_EnvIsolated):
    def test_every_guest_is_checked_before_join(self):
        run = object.__new__(MV.MultiVoiceRun)
        run.guests = [
            {"index": 1, "name": "Ann", "sample_id": "s1", "permission_id": "p1"},
            {"index": 2, "name": "Ben", "sample_id": "s2", "permission_id": "p2"},
        ]
        checked = []

        def fake_ready(guest):
            checked.append(guest["index"])
            if guest["index"] == 2:
                raise MV.PermissionRefused(
                    "guest 2 (Ben) permission is revoked, not active")
            return {}

        run._check_guest_ready = fake_ready
        problem = run._recheck_guests()
        self.assertEqual(checked, [1, 2])
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], MV.EXIT_PERMISSION)

    def test_use_permissions_precheck_stops_before_any_use_call(self):
        real = MV.run_state

        def forbidden(*_a, **_k):
            raise AssertionError("permission use was called before the precheck")

        MV.run_state = forbidden
        try:
            ok = MV.use_permissions(
                "db", "job", [{"permission_id": "p1", "index": 1, "name": "Ann"}],
                precheck=lambda: (MV.EXIT_PERMISSION, "revoked"))
        finally:
            MV.run_state = real
        self.assertFalse(ok)


class CreditAndCostTest(_EnvIsolated):
    def _bare_run(self):
        run = object.__new__(MV.MultiVoiceRun)
        run.cancel = threading.Event()
        run.stop = threading.Event()
        run.lock = threading.Lock()
        run.stop_kind = None
        run.results = {}
        run.max_tries = 2
        run.bytes_sent = 0
        run.retry_bytes = 0
        run.turns = []
        run.turns_done = 0
        run.generating_started = False
        run.job_dir = self.tmp.name
        run.api_key = "test-key"
        run.model = "drama-3"
        run.turns_raw_dir = self.tmp.name
        run.turns_wav_dir = self.tmp.name
        run.work_dir = self.tmp.name
        run.per_byte = 0.00005
        run.per_million = 50.0
        return run

    def test_402_stops_at_once_with_its_own_result(self):
        run = self._bare_run()
        run._build_request = lambda turn: (b"{}", "application/json")
        calls = []
        real_post = MV.fish_post

        def fake_post(*_a, **_k):
            calls.append(1)
            return 402, b"", "payment required"

        MV.fish_post = fake_post
        try:
            run._run_turn({"number": 1, "speaker": 0, "text": "hello"})
        finally:
            MV.fish_post = real_post
        self.assertEqual(len(calls), 1)
        self.assertEqual(run.stop_kind, "credit_out")
        self.assertEqual(run.results[1]["status"], "failed")
        self.assertIn("402", run.results[1]["reason"])

    def test_tts_precheck_and_record_use_real_price_model_key(self):
        run = self._bare_run()
        run.client_id = "client-1"
        run.job_id = "job-1"
        run.first_pass_bytes = 100
        captured = []
        real_ledger = MV.cost_ledger

        def fake_ledger(args):
            captured.append(list(args))
            return 0, ""

        MV.cost_ledger = fake_ledger
        try:
            self.assertIsNone(run._ledger_tts_precheck())
            run.bytes_sent = 1234
            run._ledger_tts_record()
        finally:
            MV.cost_ledger = real_ledger
        pre = captured[0]
        self.assertIn("precheck", pre)
        self.assertIn("--cost-model", pre)
        self.assertIn("tts", pre)
        self.assertEqual(pre[pre.index("--units") + 1], "200")
        self.assertEqual(pre[pre.index("--model") + 1], "fish-audio/drama-3")
        rec = captured[1]
        self.assertIn("record", rec)
        self.assertIn("--cost-model", rec)
        self.assertEqual(rec[rec.index("--units") + 1], "1234")
        self.assertEqual(rec[rec.index("--model") + 1], "fish-audio/drama-3")

    def test_real_ledger_records_tts_at_the_real_price(self):
        state = tempfile.mkdtemp(prefix="mv-ledger-")
        saved = os.environ.get("PODCAST_ENGINE_STATE_DIR")
        os.environ["PODCAST_ENGINE_STATE_DIR"] = state
        try:
            run = self._bare_run()
            override = run._tts_cost_model_path()
            rc, detail = MV.cost_ledger([
                "--cost-model", override, "record", "--client", "client-1",
                "--episode-id", "job-1", "--kind", "tts", "--units", "10000",
                "--model", "fish-audio/drama-3",
            ])
        finally:
            if saved is None:
                os.environ.pop("PODCAST_ENGINE_STATE_DIR", None)
            else:
                os.environ["PODCAST_ENGINE_STATE_DIR"] = saved
        self.assertEqual(rc, 0, detail)
        self.assertAlmostEqual(json.loads(detail)["recorded_usd"], 0.5)

    def test_tts_precheck_refusal_blocks_before_any_request(self):
        run = self._bare_run()
        run.client_id = "client-1"
        run.job_id = "job-1"
        run.first_pass_bytes = 100
        real_ledger = MV.cost_ledger
        MV.cost_ledger = lambda args: (10, "ceiling")
        try:
            self.assertEqual(run._ledger_tts_precheck(), MV.EXIT_BUDGET)
        finally:
            MV.cost_ledger = real_ledger

    def test_drama3_price_is_the_configured_real_price(self):
        per_byte, per_million, _source = MV.price_per_byte("drama-3")
        self.assertAlmostEqual(per_byte, 0.00005)
        self.assertAlmostEqual(per_million, 50.0)


if __name__ == "__main__":
    unittest.main()
