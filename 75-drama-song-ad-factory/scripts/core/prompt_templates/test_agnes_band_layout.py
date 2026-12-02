#!/usr/bin/env python3
"""The Agnes picture band loader finds 63-agnes-image/models.json in the
onboarding layout AND in the 999-setup layout (installer-registration/helpers/).

Run: python3 -m pytest scripts/core/prompt_templates/test_agnes_band_layout.py
stdlib only; no network, $0 spend.
"""
import os
import sys
import tempfile
from pathlib import Path

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)
from prompt_templates import prompt_builder as PB  # noqa: E402


def _tree(base, rel_models):
    models = Path(base, rel_models, "63-agnes-image")
    models.mkdir(parents=True)
    (models / "models.json").write_text("{}", encoding="utf-8")
    fake = Path(base, "skill", "scripts", "core", "prompt_templates", "prompt_builder.py")
    fake.parent.mkdir(parents=True)
    fake.write_text("", encoding="utf-8")
    return fake, models


def test_999_layout_is_found():
    with tempfile.TemporaryDirectory() as d:
        fake, models = _tree(d, os.path.join("installer-registration", "helpers"))
        assert PB._agnes_skill_dir(fake).samefile(models)


def test_onboarding_layout_is_found():
    with tempfile.TemporaryDirectory() as d:
        fake, models = _tree(d, "")
        assert PB._agnes_skill_dir(fake).samefile(models)


def test_nothing_installed_is_none():
    with tempfile.TemporaryDirectory() as d:
        fake = Path(d, "skill", "scripts", "core", "prompt_templates", "prompt_builder.py")
        fake.parent.mkdir(parents=True)
        fake.write_text("", encoding="utf-8")
        assert PB._agnes_skill_dir(fake) is None


class _Enforcer:
    @staticmethod
    def budget_for(model):
        return {"target_min": 1800, "max": 2500}


def _no_manifest_band(monkeypatch):
    """A manifest that carries no picture_prompt_band, an enforcer that answers."""
    monkeypatch.setattr(PB.PT, "load", lambda *a, **k: {})
    monkeypatch.setattr(PB, "_load_enforcer", lambda: _Enforcer)
    monkeypatch.setattr(PB, "_picture_model", lambda *a, **k: "example-image-model")


def test_band_source_names_the_enforcer_when_it_answered(monkeypatch):
    _no_manifest_band(monkeypatch)
    lo, hi, _target, source = PB._band()
    assert (lo, hi) == (1800, 2500)
    assert "enforcer" in source and "budget_for" in source
    assert "manifest" not in source


def test_band_source_names_the_manifest_when_it_answered(monkeypatch):
    monkeypatch.setattr(PB.PT, "load",
                        lambda *a, **k: {"picture_prompt_band": {"floor": 1000, "cap": 2000}})
    lo, hi, _target, source = PB._band()
    assert (lo, hi) == (1000, 2000)
    assert source == "manifest picture_prompt_band"


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
