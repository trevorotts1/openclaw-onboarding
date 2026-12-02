#!/usr/bin/env python3
"""Tests for the SMP thin re-export of the D15 spoken-share rule (manual L1).

The rule itself is implemented once in ``core/spoken_share/spoken_share.py``.
``core/smp/spoken_share/spoken_share.py`` is a thin re-export so imports under
``core/smp/`` keep resolving. These tests prove: the file is thin, every
exported name is the core module's own object, the owner's numbers and rules
behave through the re-export (rap counts as spoken, first real singing
targeted at 15% of runtime with the 5/10 band), and the source carries no transport, spend path or operator path.

Dual-mode -- plain python3 and pytest:

    python3 core/smp/spoken_share/test_spoken_share.py
    python3 -m pytest core/smp/spoken_share/
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:                                   # pytest imports this dir as the
    from spoken_share import spoken_share as M  # noqa: E402  PACKAGE (it has
except ImportError:                    # __init__.py); a script run binds
    import spoken_share as M           # noqa: E402  the module file. Bind the
                                       # re-export module in both modes.

OWNED_DIR = HERE
MODULE_SRC = os.path.join(OWNED_DIR, "spoken_share.py")
INIT_SRC = os.path.join(OWNED_DIR, "__init__.py")
CORE_PATH = os.path.abspath(os.path.join(
    HERE, "..", "..", "spoken_share", "spoken_share.py"))
MEDIA_EXT = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac",
             ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".mov",
             ".webm", ".srt")
_OPERATOR_HOME = "/" + "Users/"
FORBIDDEN_SOURCE = (
    "urllib", "requests", "http.client", "socket", "subprocess", "ftplib",
    "telnetlib", "websocket", "spend_ledger", "openai", "kie.ai", "api.kie",
    "pm2", "expanduser", "/users/", "/home/", ".openclaw",
    _OPERATOR_HOME, "os.environ",
)
THIN_MAX_LINES = 20


def load_core():
    """The core module instance the re-export bound itself to (one execution).

    Loading the file a second time would make equal-but-distinct objects and
    break identity; the re-export caches its load under this exact name.
    """
    cached = sys.modules.get("_smp_core_spoken_share")
    if cached is not None:
        return cached
    import importlib.util
    spec = importlib.util.spec_from_file_location("_core_spoken_share",
                                                  CORE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CORE = load_core()


def seg(delivery, seconds, start=None):
    """One timing segment in the core module's record shape."""
    out = {"delivery": delivery, "seconds": seconds}
    if start is not None:
        out["start"] = start
    return out


def in_band_ad():
    """22.5% spoken-style, 77.5% sung of voice, first sung at 15.0s (15%) -- all targets exact."""
    return [
        seg("spoken", 15, 0.0),
        seg("sung", 55, 15.0),
        seg("spoken", 7.5, 70.0),
        seg("sung", 22.5, 77.5),
    ], 100.0


class ThinnessTests(unittest.TestCase):
    def test_module_is_under_twenty_lines(self):
        with open(MODULE_SRC, "r", encoding="utf-8") as handle:
            count = sum(1 for _ in handle)
        self.assertLess(count, THIN_MAX_LINES, "module is %d lines" % count)

    def test_every_exported_name_is_the_core_objects_own(self):
        # plain run binds spoken_share.py (the re-export module); pytest binds
        # the package, which re-exports a subset -- names absent on M are
        # allowed unless the core package's __all__ demands them.
        demanded = set(getattr(CORE, "__all__", ()))
        for name in CORE.__dict__:
            if name.startswith("_"):
                continue
            if not hasattr(M, name):
                if name in demanded:
                    self.fail("core package exports %r; smp does not" % name)
                continue
            self.assertIs(getattr(M, name), getattr(CORE, name), name)

    def test_implementation_lives_in_core_not_here(self):
        self.assertIn("spoken_share/spoken_share.py",
                      M.check_share.__code__.co_filename)
        self.assertNotIn(os.path.join("smp", "spoken_share"),
                         M.check_share.__code__.co_filename)
        self.assertIn("spoken_share/spoken_share.py",
                      M.check_first_sung.__code__.co_filename)


class ConstantsTests(unittest.TestCase):
    def test_owner_numbers_are_exact(self):
        self.assertEqual(M.SPOKEN_TARGET_PCT, 22.5)
        self.assertEqual(M.SPOKEN_MIN_PCT, 12.5)
        self.assertEqual(M.SPOKEN_MAX_PCT, 32.5)
        self.assertEqual(M.SUNG_TARGET_PCT, 77.5)
        self.assertEqual(M.FIRST_SUNG_TARGET_PCT, 15)
        self.assertFalse(hasattr(M, "FIRST_SUNG_WITHIN_SECONDS"))

    def test_band_is_floor_then_ceiling(self):
        self.assertEqual(M.FLOOR, 0.125)
        self.assertEqual(M.CAP, 0.325)
        self.assertEqual(M.TARGET, 0.225)
        self.assertEqual(M.TARGET, M.SPOKEN_TARGET_PCT / 100.0)
        self.assertEqual(M.FLOOR, M.SPOKEN_MIN_PCT / 100.0)
        self.assertEqual(M.CAP, M.SPOKEN_MAX_PCT / 100.0)

    def test_rap_counts_as_spoken_and_never_as_sung(self):
        self.assertIn("rap", M.SPOKEN_STYLE_DELIVERIES)
        self.assertIn("spoken", M.SPOKEN_STYLE_DELIVERIES)
        self.assertEqual(M.SPOKEN_STYLE_DELIVERIES, frozenset({"spoken",
                                                               "rap"}))
        self.assertNotIn("rap", [d for d in M.DELIVERIES if d != "rap"
                                 and d == "sung"])
        self.assertEqual(M.DELIVERIES, ("spoken", "rap", "sung"))
        self.assertTrue(M.is_spoken_style("  RAP "))
        self.assertTrue(M.is_spoken_style("Spoken"))
        self.assertFalse(M.is_spoken_style("sung"))

    def test_rule_identity_and_source(self):
        self.assertEqual(M.SCHEMA_VERSION, "blackceo.spoken-share/v1")
        self.assertEqual(M.TOOL_NAME, "spoken_share")
        self.assertIn("Decision log 37", M.SOURCE)
        self.assertIn("2026-10-07", M.SOURCE)

    def test_one_band_for_every_length_and_style(self):
        band = M.band()
        self.assertEqual(band["applies_to"],
                         "every length and every music style")
        self.assertIs(band["rap_counts_as_spoken"], True)
        self.assertEqual(band["floor_pct"], 12.5)
        self.assertEqual(band["cap_pct"], 32.5)
        # the same fractions for 60 s and 600 s -- nothing keyed by length
        self.assertEqual(M.seconds_for(60)["target_s"], 13.5)
        self.assertEqual(M.seconds_for(600)["target_s"], 135.0)
        self.assertEqual(M.seconds_for(60)["floor_s"], 7.5)
        self.assertEqual(M.seconds_for(60)["cap_s"], 19.5)


class MeasurementTests(unittest.TestCase):
    def test_spoken_and_rap_both_count_sung_does_not(self):
        lines = [seg("spoken", 10), seg("rap", 5), seg("sung", 80)]
        self.assertEqual(M.measure_share(lines, "planned")["spoken_style_seconds"], 15.0)

    def test_share_is_a_percent_of_runtime_at_one_decimal(self):
        lines, _duration = in_band_ad()
        self.assertEqual(M.measure_share(lines, "planned")["share_pct"], 22.5)
        self.assertEqual(M.measure_share(
            [seg("spoken", 1), seg("sung", 3)], "planned")["share_pct"], 25.0)
        self.assertEqual(M.measure_share(
            [seg("spoken", 1), seg("sung", 2)], "planned")["share_pct"], 33.3)

    def test_fail_closed_measurements(self):
        with self.assertRaises(M.SpokenShareError) as ctx:
            M.measure_share(["not a segment"])
        self.assertEqual(ctx.exception.code, "BAD_SEGMENT")
        with self.assertRaises(M.SpokenShareError) as ctx:
            M.measure_share([{"delivery": "yodel", "seconds": 3}])
        self.assertEqual(ctx.exception.code, "BAD_DELIVERY")
        with self.assertRaises(M.SpokenShareError) as ctx:
            M.measure_share([{"delivery": "spoken"}])
        self.assertEqual(ctx.exception.code, "BAD_SEGMENT")
        with self.assertRaises(M.SpokenShareError) as ctx:
            M.measure_share([])
        self.assertEqual(ctx.exception.code, "BAD_SEGMENTS")

    def test_error_message_carries_the_code(self):
        try:
            M.measure_share([{"delivery": "spoken"}])
        except M.SpokenShareError as exc:
            self.assertIn("BAD_SEGMENT", str(exc))
        else:  # pragma: no cover
            self.fail("expected a refusal")


class FirstSungTests(unittest.TestCase):
    def test_no_sung_line_returns_fail(self):
        out = M.check_first_sung([seg("spoken", 10), seg("rap", 10)])
        self.assertEqual(out["verdict"], "FAIL")
        self.assertIsNone(out["first_sung_start_s"])
        self.assertTrue(any("no real singing" in r for r in out["reasons"]),
                        out["reasons"])

    def test_rap_never_satisfies_the_rule(self):
        out = M.check_first_sung([seg("rap", 20, 0.0)])
        self.assertEqual(out["verdict"], "FAIL")
        self.assertIsNone(out["first_sung_start_s"])

    def test_first_sung_is_the_earliest_sung_start(self):
        lines = [seg("spoken", 9, 0.0), seg("sung", 10, 9.0),
                 seg("sung", 6, 40.0), seg("spoken", 35, 46.0)]
        out = M.check_first_sung(lines)
        self.assertEqual(out["verdict"], "PASS", out["reasons"])
        self.assertEqual(out["first_sung_start_s"], 9.0)

    def test_start_falls_back_to_the_running_cursor(self):
        out = M.check_first_sung([seg("spoken", 9), seg("sung", 51)])
        self.assertEqual(out["first_sung_start_s"], 9.0)
        self.assertEqual(out["band"], "ACCEPT")

    def test_band_edges_follow_the_owner_rule(self):
        # 60 s ad, target 15% = 9 s. 5 points = 3 s, 10 points = 6 s.
        def at(first):
            return M.check_first_sung([seg("spoken", first),
                                       seg("sung", 60 - first)])
        self.assertEqual(at(6)["band"], "ACCEPT")    # 10%
        self.assertEqual(at(12)["band"], "ACCEPT")   # 20%
        self.assertEqual(at(3)["band"], "FLAG")      # 5%, 10 pts off
        self.assertEqual(at(15)["band"], "FLAG")     # 25%, 10 pts off
        self.assertEqual(at(15)["verdict"], "FLAG")
        self.assertTrue(at(15)["flags"])
        self.assertEqual(at(18)["band"], "REDO")     # 30%, 15 pts off
        self.assertEqual(at(18)["verdict"], "FAIL")

    def test_late_hook_is_redone(self):
        late = M.check_first_sung([seg("spoken", 40), seg("sung", 20)])
        self.assertEqual(late["verdict"], "FAIL")
        self.assertEqual(late["band"], "REDO")
        self.assertTrue(any("redo" in r for r in late["reasons"]),
                        late["reasons"])

    def test_bad_input_is_refused(self):
        with self.assertRaises(M.SpokenShareError):
            M.check_first_sung([])
        with self.assertRaises(M.SpokenShareError):
            M.check_first_sung("not a list")


class ShareCheckTests(unittest.TestCase):
    def test_in_band_share_passes(self):
        out = M.check_share(0.225)
        self.assertEqual(out["verdict"], "PASS", out["reasons"])
        self.assertEqual(out["reasons"], [])
        self.assertEqual(out["share_pct"], 22.5)

    def test_band_boundaries_are_inclusive(self):
        self.assertEqual(M.check_share(0.175)["verdict"], "PASS")
        self.assertEqual(M.check_share(0.275)["verdict"], "PASS")
        self.assertEqual(M.check_share(0.325)["verdict"], "FLAG")   # H8 band

    def test_below_the_floor_fails(self):
        out = M.check_share(0.10)
        self.assertEqual(out["verdict"], "FAIL")
        self.assertEqual(len(out["reasons"]), 1, out["reasons"])
        self.assertIn("redo", out["reasons"][0])

    def test_above_the_ceiling_fails(self):
        out = M.check_share(0.40)
        self.assertEqual(out["verdict"], "FAIL")
        self.assertEqual(len(out["reasons"]), 1, out["reasons"])
        self.assertIn("redo", out["reasons"][0])

    def test_rag_is_counted_so_a_rap_heavy_ad_is_not_under_the_floor(self):
        # 5 spoken + 15 rap + 5 spoken = 25% spoken-style: in band
        lines = [seg("spoken", 5, 0.0), seg("sung", 40, 5.0),
                 seg("rap", 15, 45.0), seg("spoken", 5, 60.0),
                 seg("sung", 35, 65.0)]
        measured = M.measure_share(lines, "planned")
        self.assertEqual(measured["spoken_style_seconds"], 25.0)
        self.assertEqual(measured["share_pct"], 25.0)
        self.assertEqual(M.check_share(measured["share"])["verdict"], "PASS")
        # the identical ad with rap counted as sung measures 5%: under the band
        no_rap = [lines[0], lines[1],
                  {"delivery": "sung", "seconds": 15, "start": 45},
                  lines[3], lines[4]]
        below = M.check_share(M.measure_share(no_rap, "planned")["share"])
        self.assertEqual(below["verdict"], "FAIL")
        self.assertTrue(any("redo" in r for r in below["reasons"]),
                        below["reasons"])

    def test_refusal_text_is_compact_and_empty_when_passing(self):
        self.assertEqual(M.refusal(0.225), "")
        self.assertTrue(M.refusal(0.40).startswith("REFUSED"))

    def test_check_share_refuses_a_malformed_share(self):
        with self.assertRaises(M.SpokenShareError):
            M.check_share("long")
        with self.assertRaises(M.SpokenShareError):
            M.check_share(None)

    def test_check_share_is_deterministic(self):
        import json
        first = json.dumps(M.check_share(0.225), sort_keys=True)
        second = json.dumps(M.check_share(0.225), sort_keys=True)
        self.assertEqual(first, second)


class PlanTests(unittest.TestCase):
    def test_in_band_plan_passes(self):
        lines, duration = in_band_ad()
        out = M.check_plan(duration, lines)
        self.assertEqual(out["verdict"], "PASS", out["reasons"])
        self.assertEqual(out["share_pct"], 22.5)
        self.assertEqual(out["length_s"], 100.0)

    def test_plan_fails_on_band_and_on_the_hook_together(self):
        # 90% spoken: over the ceiling *and* the hook arrives at 90s
        lines = [seg("spoken", 90, 0.0), seg("sung", 10, 90.0)]
        out = M.check_plan(100.0, lines)
        self.assertEqual(out["verdict"], "FAIL")
        # spoken band, late first singing, and sung-of-voice all fail (SPK001)
        self.assertEqual(len(out["reasons"]), 3, out["reasons"])

    def test_plan_refusal_is_compact_and_empty_when_passing(self):
        lines, duration = in_band_ad()
        self.assertEqual(M.plan_refusal(duration, lines), "")
        self.assertTrue(M.plan_refusal(100.0, [seg("spoken", 100)]).startswith(
            "REFUSED"))

    def test_seconds_for_refuses_a_bad_length(self):
        for bad in (0, -1, "long"):
            with self.assertRaises(M.SpokenShareError):
                M.seconds_for(bad)


class ZeroSpendTests(unittest.TestCase):
    def test_no_network_even_with_socket_mocked_broken(self):
        with mock.patch("socket.socket",
                        side_effect=AssertionError("network call")):
            lines, duration = in_band_ad()
            self.assertEqual(M.check_plan(duration, lines)["verdict"], "PASS")
            self.assertEqual(M.check_share(0.225)["verdict"], "PASS")

    def test_mocked_socket_is_actually_armed(self):
        with mock.patch("socket.socket",
                        side_effect=AssertionError("network call")):
            with self.assertRaises(AssertionError):
                import socket  # noqa: F401
                socket.socket()

    def test_module_source_carries_no_transport_no_spend_no_operator_path(self):
        with open(MODULE_SRC, "r", encoding="utf-8") as handle:
            source = handle.read()
        for needle in FORBIDDEN_SOURCE:
            self.assertNotIn(needle, source, "source contains %r" % needle)
        self.assertNotIn("import " + "socket", source)

    def test_package_source_carries_no_transport(self):
        with open(INIT_SRC, "r", encoding="utf-8") as handle:
            source = handle.read()
        for needle in FORBIDDEN_SOURCE:
            self.assertNotIn(needle, source, "init contains %r" % needle)

    def test_module_never_opens_a_file_for_writing(self):
        with open(MODULE_SRC, "r", encoding="utf-8") as handle:
            source = handle.read()
        self.assertIsNone(re.search(r"open\(\s*['\"]w", source),
                          "module opens a file for writing")

    def test_owned_dir_holds_no_media_files(self):
        for name in sorted(os.listdir(OWNED_DIR)):
            self.assertFalse(name.lower().endswith(MEDIA_EXT),
                             "media file in owned dir: %s" % name)

    def test_owned_dir_holds_only_this_package(self):
        # .pytest_cache / __pycache__ are the runners' own artifacts.
        allowed = {"__init__.py", "spoken_share.py", "test_spoken_share.py",
                   "__pycache__", ".pytest_cache", "README.md"}
        unexpected = [n for n in sorted(os.listdir(OWNED_DIR))
                      if n not in allowed]
        self.assertEqual(unexpected, [], unexpected)

    def test_shipped_files_carry_no_operator_path(self):
        for path in (MODULE_SRC, INIT_SRC):
            with open(path, "r", encoding="utf-8") as handle:
                source = handle.read()
            for needle in (_OPERATOR_HOME, "/home/", ".openclaw",
                           "expanduser"):
                self.assertNotIn(needle, source,
                                 "%s contains %r" % (path, needle))

    def test_zero_paid_calls_helper_surface_is_pure(self):
        # the numbers this planner reads are arithmetic, not a quote
        self.assertEqual(M.seconds_for(120)["target_s"], 27.0)
        self.assertEqual(M.SPOKEN_TARGET_PCT, 22.5)


class ImportTests(unittest.TestCase):
    def test_import_from_another_working_directory(self):
        code = ("import sys; sys.path.insert(0, %r); import spoken_share as M;"
                "print(M.SPOKEN_TARGET_PCT, M.SPOKEN_MIN_PCT,"
                "M.SPOKEN_MAX_PCT, M.FIRST_SUNG_TARGET_PCT)" % HERE)
        proc = subprocess.run([sys.executable, "-c", code],
                              cwd=tempfile.gettempdir(),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout.strip(), "22.5 12.5 32.5 15")

    def test_package_exports_every_name_the_core_package_hands_out(self):
        core_init = os.path.abspath(os.path.join(
            HERE, "..", "..", "spoken_share", "__init__.py"))
        with open(core_init, "r", encoding="utf-8") as handle:
            text = handle.read()
        exported = re.findall(r'^\s{4}([A-Z][A-Z0-9_a-z]*),?\s*$', text,
                              re.M)
        exported += re.findall(r'^\s{4}([a-z][a-z0-9_]*),?\s*$', text, re.M)
        for name in exported:
            self.assertIn(name, M.__dict__, name)
            self.assertIn(name, M.__all__, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)