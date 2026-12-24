"""The kill test (U36-AT4). Run it on a host leg:

    python tests/test_kill.py                 # this host's leg: mac, linux or docker
    pytest tests/test_kill.py                 # the same test through pytest
    pytest tests/U36                          # the acceptance test and its fast checks

The Mac leg runs on the operator Mac. The plain Linux leg and the Docker leg need operator-owned
test hosts (open decision B4); until Trevor names them they are listed NOT DONE under OWNER_TESTS.
Every leg runs on fake providers only: no network, no key, no paid call.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
U36 = HERE / "U36"
if str(U36) not in sys.path:
    sys.path.insert(0, str(U36))

import kill_harness as H  # noqa: E402


def test_kill_on_this_host(tmp_path):
    leg = H.host_leg()
    if leg not in ("mac", "linux", "docker"):
        pytest.skip(f"no kill-test leg for this system: {leg}")
    report = H.run_kill_scenario(tmp_path, leg)
    assert report["leg"] == leg
    assert report["kills"] == 20
    assert report["max_restart_seconds"] <= 60.0
    assert report["done_twice"] == 0
    assert report["silent_lost"] == 1 and report["silent_done"] == 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Hard-kill the presentation runner 20 times in one run, on fake providers.")
    parser.add_argument("--seed", type=int, default=H.DEFAULT_SEED)
    parser.add_argument("--work-dir", default=None)
    args = parser.parse_args(argv)
    if args.work_dir:
        work = Path(args.work_dir)
        work.mkdir(parents=True, exist_ok=True)
        report = H.run_kill_scenario(work, H.host_leg(), seed=args.seed)
    else:
        with tempfile.TemporaryDirectory(prefix="kill-test-") as folder:
            report = H.run_kill_scenario(Path(folder), H.host_leg(), seed=args.seed)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
