"""The runner process the U21 hard-stop test kills while a chat send is in flight.

Runs the real runner (runner/runner.py) with the U21 fakes. `fresh` makes the run; `resume` starts a
second runner on the same folder, the way the watchdog twin starts one after the runner dies.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("u21_harness", HERE / "harness.py")
H = importlib.util.module_from_spec(spec)
sys.modules["u21_harness"] = H
spec.loader.exec_module(H)

from runner import deliver  # noqa: E402


def _outside(tmp: Path) -> None:
    """The stand-ins for everything but the chat sender: the real gateway sender stays."""
    deliver.library_is_connected = lambda: False
    deliver.this_is_a_mac = lambda: True
    deliver.downloads_folder = lambda: tmp / "home" / "Downloads"
    deliver.send_to_page = lambda given, view: None


def _run(tmp: Path, fresh: bool):
    run = object.__new__(H.Run)
    run.tmp, run.asked, run.made, run.broken = tmp, ("infographic",), {}, {}
    run.dir = tmp / "run"
    run.lock = threading.Lock()
    if fresh:
        H.RunFolder.create(run.dir, run="run-1", title=H.u20.TITLE, asked=list(run.asked))
    run.outline = dict(H.u20.outline(steps=3), minutes=H.MINUTES, motion_slides=[1, 4])
    run.plan = {"outline": run.outline, "offer": dict(H.u20.offer(), call_to_action="Get the course")}
    if fresh:
        intake = {"deck_slug": H.u18.SLUG, "title": H.u20.TITLE, "audience": H.u18.AUDIENCE, "goal": "Buy my offer",
                  "offer_name": H.u18.OFFER, "final_price": H.u18.PRICE, "duration_min": H.MINUTES,
                  "cta_action": "Get the course", "brand_primary": "#1a2b6d", "company": H.u18.COMPANY,
                  "client_name": "Test Client"}
        (run.dir / "plan" / "intake.json").write_text(json.dumps(intake))
    return run


def main(argv) -> int:
    tmp, mode = Path(argv[1]), argv[2]
    _outside(tmp)
    run = _run(tmp, fresh=mode == "fresh")
    run.start()
    run.thread.join()
    summary = run.box.get("summary") or {}
    return 0 if summary.get("state") in ("done", "stopped_by_you") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
