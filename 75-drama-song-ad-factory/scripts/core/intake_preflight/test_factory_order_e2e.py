"""C01 end-to-end order prover: the published `factory.py next` path must hand
out the twelve canonical stages in order, one at a time, and a planted skip
must be refused by name. Offline: synthetic local fixtures, no provider call.
"""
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
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CORE))
from intake_preflight import factory
import production_process
from batch_mode import batch as batch_mod
import final_recap
import spend_ledger
from test_production_process import (confirmed_run, complete_stage, approve_script,
                                     approve_storyboard)


def cli(*argv):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        code = factory.main(list(argv))
    return code, json.loads(out.getvalue())


def complete(run, stage, registry):
    """S75-002: complete through the signed step gate, never by hand.

    `registry` is kept in the signature because every call site passes it; the
    gate helper writes the registry's required artifacts itself.
    """
    complete_stage(run, stage)


def elect_song(run):
    song = run / "music" / "picked-song.mp3"
    song.parent.mkdir(parents=True, exist_ok=True)
    song.write_bytes(b"synthetic local picked song")
    pick = run / "song-choices" / "pick.json"
    pick.parent.mkdir(parents=True, exist_ok=True)
    pick.write_text(json.dumps({"pick": 1, "label": "fixture",
                                "sha256": hashlib.sha256(song.read_bytes()).hexdigest()}),
                    encoding="utf-8")


def recap_and_go(run, rid, work):
    ledger = run / "spend.sqlite3"
    if not ledger.exists():
        spend_ledger.init_run(str(ledger), rid, ceiling=50000, currency="USD")
    _, env = cli("final-recap", "--run-dir", str(run))
    go = work / "go.json"
    go.write_text(json.dumps({"schema": final_recap.GO_SCHEMA, "decision": "GO",
                              "operator": "offline-owner-fixture",
                              "at_utc": "2026-11-01T00:00:00Z",
                              "recap_digest": env["data"]["recap"]["recap_digest"]}),
                  encoding="utf-8")
    cli("production-go", "--run-dir", str(run), "--go", str(go))


class OrderEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="factory-order-e2e-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.graph, self.registry = production_process._graph()

    def test_three_order_sources_agree(self):
        canonical = list(factory.CANONICAL_STAGES)
        self.assertEqual(canonical, list(self.graph))
        self.assertEqual(canonical, [sid for sid, _ in batch_mod.STAGES])

    def test_next_walks_all_twelve_stages_in_order(self):
        run = self.work / "run"
        rid = confirmed_run(run)
        seen = []
        for stage in factory.CANONICAL_STAGES:
            if stage == "music":
                approve_script(run)
            if stage == "video-generation":
                recap_and_go(run, rid, self.work)
            _, env = cli("next", "--run-dir", str(run))
            data = env["data"]
            self.assertEqual(data.get("stage"), stage, "after %s" % seen)
            self.assertTrue(data.get("production_admitted"), stage)
            seen.append(data["stage"])
            # S75-002 D2: what ships is written BEFORE the stage seals. Sealing
            # first left the chain holding the stand-ins and the later election
            # / approval rewrote them (SEALED_ARTIFACT_CHANGED), and a re-seal
            # afterwards would break every seal downstream of it.
            if stage == "music":
                elect_song(run)
            if stage == "storyboard":
                approve_storyboard(run)
            complete(run, stage, self.registry)
        self.assertEqual(seen, list(factory.CANONICAL_STAGES))
        self.assertEqual(len(seen), len(set(seen)))

    def test_planted_skip_refused_by_name(self):
        run = self.work / "planted"
        confirmed_run(run)
        complete(run, "research", self.registry)
        code, env = cli("preflight", "--run-dir", str(run),
                        "--stage", "music", "--mode", "production")
        self.assertEqual(code, 2)
        self.assertEqual(env.get("reason_code"), "PRODUCTION_PREDECESSOR_INCOMPLETE")


if __name__ == "__main__":
    unittest.main()
