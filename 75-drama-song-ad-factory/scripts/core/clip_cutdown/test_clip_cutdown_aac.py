"""FU-AAC-FINAL-MUX: clip cutdowns are AAC 48 kHz + faststart."""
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

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)
from clip_cutdown import clip_cutdown as C  # noqa: E402


class T(unittest.TestCase):
    def test_argv(self):
        a = C.build_argv("m.mp4", {"start_s": 0, "duration_s": 10, "name": "c"}, "o")
        self.assertEqual(a[a.index("-c:a") + 1], "aac")
        self.assertEqual(a[a.index("-ar") + 1], "48000")
        self.assertEqual(a[a.index("-movflags") + 1], "+faststart")


if __name__ == "__main__":
    unittest.main()
