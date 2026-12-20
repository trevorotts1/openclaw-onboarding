"""Every test here runs with a throwaway HOME and no OpenClaw root pin, so no
test can reach the operator's real ~/.openclaw (Dec 16-19 state-file leak)."""
import pytest


@pytest.fixture(autouse=True)
def _isolated_openclaw_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    for key in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG", "OC_MIGRATE_STATE_DB"):
        monkeypatch.delenv(key, raising=False)
