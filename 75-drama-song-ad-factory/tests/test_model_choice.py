"""Skill 75 must never pin a model and must state that the user's choice wins."""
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
import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
PIN = re.compile(r"fable|opus-chain|sonnet-chain|haiku-chain|ANTHROPIC_DEFAULT_\w+_MODEL", re.I)


class ModelChoice(unittest.TestCase):
    def test_skill_md_states_user_choice_wins(self):
        t = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("the user's choice wins", t)
        self.assertIn("never silently swap", t.lower().replace("silently swap in", "silently swap"))
        self.assertIn("fail silently", t)

    def test_no_model_pin_in_skill_docs(self):
        for f in [SKILL / "SKILL.md", *SKILL.glob("adapters/*/README.md"), *SKILL.glob("references/*.md")]:
            self.assertIsNone(PIN.search(f.read_text(encoding="utf-8")), str(f))


if __name__ == "__main__":
    unittest.main()
