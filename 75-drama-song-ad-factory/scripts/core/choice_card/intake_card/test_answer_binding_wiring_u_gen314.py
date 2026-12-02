"""U-GEN314 (finding S75-018, audit row C05): the snapshot-checked answer
reader is wired into production.

Before this unit ``answer_binding.bind_run`` had no caller anywhere in the
tree, so a resumed run with the old three-choice answers had nothing that read
its saved MUSIC answer through its own frozen question snapshot. Every test
here fails on that tree:

* the production import and the ``bind_run`` call site do not exist;
* the read-only production admission (``inspect_intake``, the one gate every
  resumed run passes) never resolves a ``music_style`` and admits a
  synthetic-marked music record as a human production fact. A digest-tampered
  record is refused in both trees by the earlier session check
  (``INTAKE_SESSION_UNREADABLE``); the direct ``bind_run`` refusal is asserted
  to pin the layer that owns the digest rule.

No provider, model, media or client-send call: the session is driven through
the real intake API with offline replies.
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

import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CORE = HERE.parent.parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

import production_process
from music_styles import catalog
from test_production_process import confirmed_run


class AnswerBindingWiredTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="u-gen314-")
        self.addCleanup(self.tmp.cleanup)
        self.run = Path(self.tmp.name) / "run"

    # -- the check that proves the wiring exists ---------------------------
    def test_the_production_import_and_the_bind_run_call_site_exist(self):
        source = Path(production_process.__file__).read_text(encoding="utf-8")
        imports, calls = [], []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module == "choice_card.intake_card":
                for alias in node.names:
                    if alias.name == "answer_binding":
                        imports.append("%s:%d import answer_binding from %s"
                                       % (production_process.__file__, node.lineno,
                                          node.module))
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "attr", None) or getattr(func, "id", None)
                if name == "bind_run":
                    calls.append("%s:%d call bind_run(...)"
                                 % (production_process.__file__, node.lineno))
        for line in imports + calls:
            print(line)
        self.assertEqual(len(imports), 1, "exactly one production import of answer_binding")
        self.assertEqual(len(calls), 1, "exactly one production call site of bind_run")

    # -- the resumed run resolves its style through the frozen snapshot ----
    def _confirmed(self):
        rid = confirmed_run(self.run)
        path = self.run / "control" / "intake-session.json"
        return rid, path, json.loads(path.read_text(encoding="utf-8"))

    def test_a_matching_snapshot_resolves_the_frozen_catalog_style(self):
        _, _, state = self._confirmed()
        record = state["answer_records"]["music"]
        label = record["option"]["label"]
        expected = [sid for sid in catalog.STYLE_IDS
                    if catalog.CATALOG[sid]["label"] == label]
        self.assertEqual(len(expected), 1, "the card offers one catalog row per label")

        admitted = production_process.inspect_intake(self.run)
        self.assertTrue(admitted["ok"], admitted)
        style = admitted["music_style"]
        self.assertEqual(style["style_id"], expected[0])
        self.assertEqual(style["style_label"], label)
        self.assertEqual(style["catalog_revision"], catalog.CATALOG_REVISION)
        self.assertEqual(style["definition_digest"], record["definition_digest"])
        self.assertEqual(style["question_digest"], record["question_digest"])
        self.assertEqual(style["number_shown"], record["option"]["number_shown"])
        self.assertTrue(style["production_fact"])
        self.assertFalse(style["test_only"])

    def test_a_changed_definition_digest_refuses_the_resumed_run(self):
        _, path, state = self._confirmed()
        record = state["answer_records"]["music"]
        record["definition_digest"] = "0" * 64
        path.write_text(json.dumps(state), encoding="utf-8")

        from choice_card.intake_card import answer_binding
        with self.assertRaises(answer_binding.BindingError) as raised:
            answer_binding.bind_run(self.run)
        self.assertEqual(raised.exception.code, "BINDING_DEFINITION_DIGEST_MISMATCH")

        admitted = production_process.inspect_intake(self.run)
        self.assertFalse(admitted["ok"], admitted)
        self.assertEqual(admitted["reason_code"], "INTAKE_SESSION_UNREADABLE")

    def test_a_synthetic_marked_music_record_is_not_a_production_fact(self):
        _, path, state = self._confirmed()
        record = state["answer_records"]["music"]
        record["origin"] = "synthetic_test_only"
        path.write_text(json.dumps(state), encoding="utf-8")

        from choice_card.intake_card import answer_binding
        bound = answer_binding.bind_run(self.run, allow_synthetic=True)
        self.assertFalse(bound["production_fact"])
        self.assertTrue(bound["test_only"])

        admitted = production_process.inspect_intake(self.run)
        self.assertFalse(admitted["ok"], admitted)
        self.assertEqual(admitted["reason_code"], "BINDING_SYNTHETIC_NOT_ALLOWED")


if __name__ == "__main__":
    unittest.main()
