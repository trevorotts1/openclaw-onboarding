"""Skill 44 sender calls carry Skill 87's own name, not a browser string."""
import contextlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from crm import skill44, token_read

SKILL44 = Path(__file__).resolve().parents[3] / "44-convert-and-flow-operator"


class SenderNameTests(unittest.TestCase):
    @staticmethod
    @contextlib.contextmanager
    def repo_engine():
        """Load this repo's Skill 44 engine, then put back whatever other tests had loaded."""
        def loaded():
            return [name for name in sys.modules if name.partition(".")[0] == "cli_anything"]

        saved = {name: sys.modules.pop(name) for name in loaded()}
        try:
            yield
        finally:
            for name in loaded():
                del sys.modules[name]
            sys.modules.update(saved)

    def test_load_engine_names_the_transport_as_skill_87(self):
        env = {"GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN": "synthetic-refresh",
               "AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)}
        with patch.dict(os.environ, env, clear=True), self.repo_engine():
            skill44.load_engine()
            from cli_anything.gohighlevel.internal import transport
            self.assertEqual(transport.CHROME_UA, token_read.USER_AGENT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
