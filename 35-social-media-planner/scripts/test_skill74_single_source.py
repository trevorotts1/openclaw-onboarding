#!/usr/bin/env python3
"""Offline test: Skill 35 reads its GPT Image default from Skill 74 (fake adapter answer)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter_bridge  # noqa: E402
import kie_media_plan as kmp  # noqa: E402
import pregen_prompt_gate as gate  # noqa: E402

SUN_T2I = "gpt-image-2-6/sunburst-text-to-image"
SUN_I2I = "gpt-image-2-6/sunburst-image-to-image"
NEW_T2I = "gpt-image-3-aurora-text-to-image"
NEW_I2I = "gpt-image-3-aurora-image-to-image"
FAKE_ANSWER = {"state": "success", "data": {"family": "gpt-image", "source": "live", "changed": True,
                                            "routes": {"Text to Image": NEW_T2I, "Image to Image": NEW_I2I}}}


def _fake_adapter(d):
    script = Path(d) / "kie_live_adapter.py"
    (Path(d) / "answer.json").write_text(json.dumps(FAKE_ANSWER))
    script.write_text("import os, sys\nsys.stdout.write(open(os.path.join(os.path.dirname(__file__), 'answer.json')).read())\n")
    return str(script)


SKILL_57 = HERE.parents[1] / "57-social-media-in-a-box" / "scripts"
BOTH_IN_ONE_PROCESS = """
import sys
def skill57():
    sys.path.insert(0, sys.argv[1])
    import preflight_gate as pg
    pg._get_secret = lambda cfg, field, env: "synthetic-not-a-key"
    assert pg._live_kie_credits({}) == 1234, pg._live_kie_credits({})
def skill35():
    sys.path.insert(0, sys.argv[2])
    import kie_media_plan, pregen_prompt_gate
    for part in (kie_media_plan, pregen_prompt_gate):
        part._DEFAULT_MEMO.clear()
        assert part.default_image_models()[0] == sys.argv[3], part.default_image_models()
for turn in (sys.argv[4:] * 2):
    {"57": skill57, "35": skill35}[turn]()
"""

def _gate_model(prompt_file):
    """The model `check` judges the prompt against when the caller names none."""
    with mock.patch.object(gate, "check_prompt", wraps=gate.check_prompt) as judged, \
            contextlib.redirect_stderr(io.StringIO()):
        gate.main(["check", "--prompt-file", prompt_file])
    return judged.call_args.kwargs["model"]

class Skill74DefaultTests(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        kmp._DEFAULT_MEMO.clear()
        gate._DEFAULT_MEMO.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved
        kmp._DEFAULT_MEMO.clear()
        gate._DEFAULT_MEMO.clear()

    def test_default_follows_skill74_answer(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = _fake_adapter(d)
            self.assertEqual(kmp.default_image_models(), (NEW_T2I, NEW_I2I))
            plan = kmp.build_plan(None, None, d, d)
            self.assertEqual(plan["image"]["text_to_image"], NEW_T2I)
            self.assertEqual(plan["image"]["image_to_image"], NEW_I2I)
            self.assertEqual(plan["violations"], [])
            self.assertEqual(gate.default_image_models(), (NEW_T2I, NEW_I2I))
            self.assertEqual(_gate_model(__file__), NEW_T2I)
            self.assertIn(adapter_bridge.find_adapter(), (os.environ["KIE_LIVE_ADAPTER_PATH"],))

    def test_adapter_absent_falls_back_to_defined_pin(self):
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        self.assertEqual(kmp.default_image_models(), (SUN_T2I, SUN_I2I))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(kmp.build_plan(None, None, d, d)["image"]["text_to_image"], SUN_T2I)
        self.assertEqual(gate.default_image_models(), (SUN_T2I, SUN_I2I))
        self.assertEqual(_gate_model(__file__), SUN_T2I)

    def test_skill74_is_asked_only_when_the_default_is_needed(self):
        with mock.patch.object(adapter_bridge, "latest_family", return_value=None) as asked, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for argv in (["--help"], ["check", "--help"], ["check"]):
                with self.assertRaises(SystemExit):
                    gate.main(argv)
            gate.main(["check", "--prompt-file", str(HERE / "no-such-file")])
            gate.main(["check", "--prompt-file", __file__, "--model", SUN_T2I])
            asked.assert_not_called()
            gate.main(["check", "--prompt-file", __file__])
            asked.assert_called_once()

    @unittest.skipUnless(SKILL_57.is_dir(), "Skill 57 is not beside this skill")
    def test_skill35_and_skill57_work_in_one_process_in_either_order(self):
        with tempfile.TemporaryDirectory() as d:
            adapter = Path(d) / "kie_live_adapter.py"
            adapter.write_text("import json, sys\nprint(json.dumps({'state': 'success', 'data': {'credits': 1234}}\n"
                               "      if sys.argv[1] == 'credits' else %r))\n" % FAKE_ANSWER)
            for order in (["57", "35"], ["35", "57"]):
                p = subprocess.run([sys.executable, "-c", BOTH_IN_ONE_PROCESS, str(SKILL_57), str(HERE), NEW_T2I] + order,
                                   capture_output=True, text=True, cwd=d,
                                   env=dict(os.environ, KIE_LIVE_ADAPTER_PATH=str(adapter), PYTHONDONTWRITEBYTECODE="1"))
                self.assertEqual(p.returncode, 0, "%s: %s" % (order, p.stderr))


if __name__ == "__main__":
    unittest.main(verbosity=2)
