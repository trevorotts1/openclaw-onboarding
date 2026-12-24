"""A fake OpenClaw-side runner for AT36: it finishes some pieces, starts another, then sits until
the parent process kills it."""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402


def units():
    def make(n):
        def work(given):
            if n == 2:
                time.sleep(300)  # stays half done until the parent process kills this child
            return given.save(given.writer.write("You write one slide.", f"Slide {n}").text)

        return Unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json", work)

    return [make(1), make(2), make(3)]


def main(run_dir):
    runner = Runner(run_dir, modules=[F.lane(units())], writer=F.FakeWriter(), provider_limit=10,
                    safe_width=F.FakeRoom(100), money=MoneyGuard(100.0))
    runner.run()


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--run-dir") + 1])
