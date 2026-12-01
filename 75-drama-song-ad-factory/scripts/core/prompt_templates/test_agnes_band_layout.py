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
