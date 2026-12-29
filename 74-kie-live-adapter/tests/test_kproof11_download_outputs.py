"""K-proof statement 11: download checked, several outputs kept, no expiring link called finished.

Every test is offline: fake transport and fake KIE answers, no network, no key, no paid call.
"""
import os
import tempfile
import unittest

from fakes import K, MODEL, fx, make, slurp
from test_adapter_contract import info

PNG_A = b"\x89PNG\r\n\x1a\nAAAA"
PNG_B = b"\x89PNG\r\n\x1a\nBBBB"


class KProof11(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.empty_reg = os.path.join(self.tmp, "none.json")

    def adapter(self, routes, env=None):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"),
             "KIE_LIVE_MIN_SPACING": "0"}
        e.update(env or {})
        return make(self.tmp, routes, mode="active", extra_env=e)

    def test_several_outputs_kept(self):
        """Two or more valid result URLs: every file is saved on disk, not just the first."""
        two = info("success", response={"resultUrls": [
            "https://a.aiquickdraw.com/1.png", "https://b.aiquickdraw.com/2.png"]})
        a, tr, c = self.adapter([
            ["GET", "recordInfo", [two]],
            ["GET", "aiquickdraw.com", [(200, PNG_A)]],
        ])
        r = a.cmd_save("T1", os.path.join(self.tmp, "out"))
        self.assertEqual(r["state"], "success")
        self.assertEqual(len(r["saved_paths"]), 2, r["saved_paths"])
        self.assertEqual([os.path.basename(p) for p in r["saved_paths"]], ["T1_0.png", "T1_1.png"])
        for p in r["saved_paths"]:
            self.assertTrue(os.path.isfile(p), p)
        bodies = sorted(slurp(p, "rb") for p in r["saved_paths"])
        self.assertEqual(bodies, sorted([PNG_A, PNG_A]))

    def test_several_outputs_distinct_bytes(self):
        """Distinct URLs keep distinct bytes; nothing is overwritten by the second save."""
        two = info("success", response={"resultUrls": [
            "https://a.aiquickdraw.com/1.png", "https://b.aiquickdraw.com/2.png"]})
        a, tr, c = self.adapter([
            ["GET", "recordInfo", [two]],
            ["GET", "aiquickdraw.com/1.png", [(200, PNG_A)]],
            ["GET", "aiquickdraw.com/2.png", [(200, PNG_B)]],
        ])
        r = a.cmd_save("T1", os.path.join(self.tmp, "out"))
        self.assertEqual(r["state"], "success")
        self.assertEqual(tr.n("GET", "aiquickdraw.com/1.png") + tr.n("GET", "aiquickdraw.com/2.png"), 2)
        self.assertEqual([slurp(p, "rb") for p in r["saved_paths"]], [PNG_A, PNG_B])

    def test_expired_link_end_to_end_never_called_finished(self):
        """410 then 410 on refresh: full cmd_run ends fail, no file saved, never success/done."""
        routes = [
            ["GET", "/schema", [(200, fx("schema_image.json"))]],
            ["GET", "/api/v1/models", [(200, fx("catalog.json"))]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T9"}})]],
            ["GET", "recordInfo", [info("success", taskId="T9",
                                        response={"resultUrls": ["https://tf.example/o.png"]})]],
            ["GET", "tf.example", [(410, b"expired")]],
            ["GET", "fresh.example", [(410, b"expired")]],
            ["POST", "download-url", [(200, {"code": 200, "data": "https://fresh.example/n.png"})]],
        ]
        a, tr, c = self.adapter(routes)
        r = a.cmd_run({"model": MODEL, "input": {"prompt": "x"}}, os.path.join(self.tmp, "out"), timeout=20)
        self.assertEqual(r["state"], "fail")
        self.assertEqual(r["error"]["code"], "download_failed")
        self.assertEqual(r["saved_paths"], [])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "out")))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        self.assertEqual(tr.n("POST", "download-url"), 1)

    def test_expired_link_with_no_refresh_link_never_success(self):
        """A refresh that returns no link is a failure, never an empty success."""
        routes = [
            ["GET", "recordInfo", [info("success", response={"resultUrls": ["https://tf.example/o.png"]})]],
            ["GET", "tf.example", [(410, b"expired")]],
            ["POST", "download-url", [(200, {"code": 200, "data": None})]],
        ]
        a, tr, c = self.adapter(routes)
        r = a.cmd_save("T1", os.path.join(self.tmp, "out"))
        self.assertEqual(r["state"], "fail")
        self.assertEqual(r["error"]["code"], "bad_response")
        self.assertEqual(r["saved_paths"], [])
        self.assertEqual(tr.n("POST", "download-url"), 1)

    def test_two_urls_one_expired_refreshed_both_saved(self):
        """Several outputs where one link is expired: refresh once and keep both files."""
        two = info("success", response={"resultUrls": [
            "https://tf.example/1.png", "https://tf.example/2.png"]})
        a, tr, c = self.adapter([
            ["GET", "recordInfo", [two]],
            ["GET", "tf.example/1.png", [(410, b"expired")]],
            ["GET", "tf.example/2.png", [(200, PNG_B)]],
            ["POST", "download-url", [(200, {"code": 200, "data": "https://fresh.example/new1.png"})]],
            ["GET", "fresh.example", [(200, PNG_A)]],
        ])
        r = a.cmd_save("T1", os.path.join(self.tmp, "out"))
        self.assertEqual(r["state"], "success")
        self.assertEqual(len(r["saved_paths"]), 2)
        self.assertEqual([slurp(p, "rb") for p in r["saved_paths"]], [PNG_A, PNG_B])
        self.assertEqual(tr.n("POST", "download-url"), 1)
        self.assertTrue(all(os.path.isfile(p) for p in r["saved_paths"]))


if __name__ == "__main__":
    unittest.main()
