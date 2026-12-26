"""XT5001: the old governor reads the fish row of providers.yaml as numbers.

The fish row carried its comments on the same line as the two numbers:

    max_inflight: 5            # start width for the voice lane (R55); the ramp grows it
    ceiling_inflight: 50       # highest published plan cap (05 §7), read at run time

governor._load_yaml_subset keeps the trailing "# ..." in the value, so
governor.acquire("fish") died at governor.py:1554 with
ValueError: invalid literal for int() with base 10. The comments now sit on
their own lines above the keys; acquire("fish") reads 5 and 50.

No network, no key, no live state: governor state, store and log are pointed at
tmp_path.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from presentation_job import governor  # noqa: E402


@pytest.fixture
def gov_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE", "0")
    monkeypatch.setenv("PRESENTATION_GOVERNOR_DB", str(tmp_path / "governor_state.sqlite3"))
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PRESENTATION_CAPACITY_CONFIG_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    governor.set_log_path(str(tmp_path / "governor_log.jsonl"))
    with governor._lock:
        governor._state.clear()
    monkeypatch.setattr(governor._gstore, "_STORE", None)
    governor.reload_config()
    try:
        yield tmp_path
    finally:
        with governor._lock:
            governor._state.clear()
        governor.set_log_path("")
        governor.reload_config()


def test_fish_acquire_reads_max_inflight_and_ceiling_as_numbers(gov_env):
    # prefill the token bucket so the only thing under test is the in-flight read
    st = governor._state_for("fish")
    st.tokens = float(governor.provider_config("fish")["burst"])
    st.last_refill = time.time()

    lease = governor.acquire("fish", 1, timeout_s=5.0)
    assert lease is not None and lease.provider == "fish"
    governor.release(lease)

    cfg = governor.provider_config("fish")
    assert cfg["max_inflight"] == 5
    assert cfg["ceiling_inflight"] == 50
