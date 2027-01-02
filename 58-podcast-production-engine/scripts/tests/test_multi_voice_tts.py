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
import os
import tempfile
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


if __name__ == "__main__":
    unittest.main()
