"""F50-A3, the tick script: what Command Center's job starts."""
import contextlib
import io
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f50_fixtures as fx  # noqa: E402
from ufa.operations.scheduler import tick  # noqa: E402

SCRIPT = Path(tick.__file__).resolve()


class TestTickScript(unittest.TestCase):
    def run_main(self, *argv, **more):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tick.main(list(argv), **more)
        return code, out.getvalue(), err.getvalue()

    def test_started_as_a_file_from_anywhere_it_says_why_it_cannot_run(self):
        done = subprocess.run([sys.executable, str(SCRIPT), "--client", "client-a"], cwd="/", env={}, capture_output=True, text=True, timeout=60)
        self.assertEqual((2, ""), (done.returncode, done.stdout))
        self.assertTrue(done.stderr.startswith("Nothing was run: the engine is not wired on this machine"), done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_it_ticks_the_scheduler_the_composition_gives_it(self):
        world = fx.World(self)
        world.tick()
        world.clock.forward(900)
        wired = types.ModuleType("ufa.campaign.composition")
        wired.scheduler = lambda: world.scheduler
        with mock.patch.dict(sys.modules, {"ufa.campaign": types.ModuleType("ufa.campaign"), "ufa.campaign.composition": wired}):
            code, out, err = self.run_main("--client", "client-a", "--client", "client-b")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["client-a: health_check run-a: 0 alerts changed.", "client-a: next due 2026-12-22T15:00:00Z", "client-b: no schedule"], out.splitlines())

    def test_one_clients_trouble_does_not_stop_the_next(self):
        class Troubled:
            def tick(self, client_id):
                if client_id == "client-a":
                    raise RuntimeError("key=do-not-repeat-7431")
        code, out, err = self.run_main("--client", "client-a", "--client", "client-b", scheduler=Troubled())
        self.assertEqual((1, "client-b: no schedule\n", "client-a: failed (RuntimeError)\n"), (code, out, err))

    def test_a_client_must_be_named(self):
        with self.assertRaises(SystemExit) as stopped:
            self.run_main()
        self.assertEqual(2, stopped.exception.code)


if __name__ == "__main__":
    unittest.main()
