"""FIX-PLAN Item 10: a wait the intake driver records says who owes the answer.

The park rules this file used to pin lived in the removed old engine. What stays is the intake
driver's own configuration_pending event.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent  # .../presentations/scripts
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


def _load_driver():
    path = _SCRIPTS_DIR / "deck-intake-driver.py"
    spec = importlib.util.spec_from_file_location("deck_intake_driver", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_driver_configuration_pending_event_carries_the_park_class(tmp_path):
    """PRES-006's configuration_pending event is the intake driver's
    park-writing surface: the wait it records is owed by the CLIENT (the
    resource-plan answer), so the event now carries the Item 10 class at
    write time, alongside every field existing readers use."""
    driver = _load_driver()
    run_dir = tmp_path / "pres-i10-driver"
    events = driver._emit_configuration_pending(
        run_dir, ["ollama-cloud"], "plan tier", "sess-i10")
    assert len(events) == 1, events
    ev = events[0]
    assert ev["park_class"] == "client_action", ev
    assert ev["waiting_on"] == "client", ev
    assert ev["event"] == "configuration_pending", ev
    assert ev["owner"] == "presentation-intake", ev
    on_disk = [json.loads(l) for l in
               (run_dir / "working" / "events" /
                "configuration_events.jsonl").read_text().splitlines()]
    assert on_disk[0]["park_class"] == "client_action", on_disk
