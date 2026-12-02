#!/usr/bin/env python3
"""U6/S75: a site given as ``url`` or ``cta_url`` is a protected name.

Failure this prevents: a brief carried the client's site under ``url`` or
``cta_url`` instead of ``website``, so the site's own words ("Bright Future
Now") were refused by the lyric spelling gate and the site never reached the
protected list. Zero paid calls; stdlib only.

    python3 test_protected_names_url_s75.py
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
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import protected_names as P  # noqa: E402  module under test

LINE = "Go to brightfuturenow dot org."

class SiteKeysAreProtected(unittest.TestCase):
    def test_url_protects_the_site(self):
        self.assertEqual(
            P.check_lyrics_spelling(LINE, P.protected_list({"url": "brightfuturenow.org"})),
            [])

    def test_cta_url_protects_the_site(self):
        self.assertEqual(
            P.check_lyrics_spelling(LINE, P.protected_list({"cta_url": "brightfuturenow.org"})),
            [])

    def test_empty_brief_still_refuses_the_site(self):
        errs = P.check_lyrics_spelling(LINE, P.protected_list({}))
        self.assertTrue(any("brightfuturenow" in e for e in errs), errs)

    def test_website_is_unchanged(self):
        self.assertEqual(P.protected_list({"website": "brightfuturenow.org"}),
                         ["brightfuturenow.org"])

    def test_both_site_keys_dedupe(self):
        self.assertEqual(
            P.protected_list({"website": "brightfuturenow.org",
                              "url": "brightfuturenow.org",
                              "cta_url": "brightfuturenow.org"}),
            ["brightfuturenow.org"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
