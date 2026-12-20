#!/usr/bin/env python3
"""A Gemini 402 is a WARN: preflight never pauses, embedding-health never fails the update."""
import sys, unittest
from pathlib import Path
from unittest import mock
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import fleet_preflight as fp  # noqa: E402
import fleet_refresh_runner as fr  # noqa: E402


class Gemini402(unittest.TestCase):
    def test_preflight_gemini_402_is_warn_not_fail(self):
        with mock.patch.object(fp, "_repo_smoke", return_value=("fail", "HTTP Error 402: Payment Required")):
            out = fp.check_providers(Path("/nonexistent-root"), {"gemini"})
        self.assertEqual(out["gemini"]["status"], "warn")
        self.assertFalse(out["gemini"]["enforced"])

    def test_embedding_health_402_exception_is_warn(self):
        res = fr.BoxResult("t", dry_run=False)
        fake = mock.MagicMock(run_embedding_health=mock.Mock(side_effect=RuntimeError("HTTP Error 402: Payment Required")),
                              load_openclaw_json=mock.Mock(return_value={}))
        with mock.patch.dict(sys.modules, {"embedding_health": fake}):
            r = fr.step_embedding_health({"root": Path("/nonexistent")}, REPO / "shared-utils", res)
        self.assertEqual(r["overall"], "warn")
        self.assertTrue(res.steps["embedding-health"].startswith("warn:"))
        self.assertFalse(res.errors)


if __name__ == "__main__":
    unittest.main()
