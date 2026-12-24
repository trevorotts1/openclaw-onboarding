"""The runner process the kill test hard-kills.

It runs the real runner (runner/runner.py) with the fake lane and fake providers, writes its
process number, and starts the real twin watchdog (runner/watchdog.py) when no twin is alive.
It holds the run lock while it runs; a hard kill frees the lock and the twin starts it again.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import watchdog  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunBusy  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Answer  # noqa: E402
import fake_lane  # noqa: E402


class FakeWriter:
    def __init__(self, delay):
        self.delay = float(delay)

    def write(self, shared, own, pictures=()):
        time.sleep(self.delay)
        return Answer(f"{shared} {own}".strip())


class FakeWidth:
    """A pretend computer with room for a fixed number of units at once."""

    def __init__(self, width):
        self.width = int(width)

    def room(self, in_flight):
        return max(0, self.width - int(in_flight))

    def heavy_fits(self, kind, in_flight):
        return True


def main(run_dir):
    run_dir = Path(run_dir).resolve()
    plan = json.loads((run_dir / "plan" / "outline.json").read_text(encoding="utf-8"))
    if watchdog.runner_alive(run_dir):
        return 0  # another runner already has this run
    outcome = {}

    def work():
        try:
            scale = float(plan["clock_scale"])

            def clock():
                return time.monotonic() * scale

            runner = Runner(run_dir, modules=[fake_lane], writer=FakeWriter(plan["bulk_s"]),
                            provider_limit=None, safe_width=FakeWidth(plan["width"]),
                            money=MoneyGuard(0.0), clock=clock)
            outcome["summary"] = runner.run()
        except RunBusy:
            outcome["busy"] = True
        except BaseException as exc:  # noqa: BLE001 -- record why this runner stopped
            outcome["error"] = repr(exc)
            print(f"runner stopped: {exc}", file=sys.stderr, flush=True)

    thread = threading.Thread(target=work, name="runner-main", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while thread.is_alive() and not watchdog.runner_alive(run_dir) and time.monotonic() < deadline:
        time.sleep(0.005)
    if outcome.get("busy"):
        return 0
    if not watchdog.runner_alive(run_dir):
        return 1
    watchdog.write_runner_pid(run_dir)
    if not watchdog.twin_alive(run_dir):
        watchdog.start_twin(run_dir,
                            runner_argv=[sys.executable, str(Path(__file__).resolve()),
                                         "--run-dir", str(run_dir)],
                            python=sys.executable, check_seconds=float(plan["twin_check_s"]))
    thread.join()
    summary = outcome.get("summary") or {}
    return 0 if summary.get("state") in ("done", "stopped_by_you") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[sys.argv.index("--run-dir") + 1]))
