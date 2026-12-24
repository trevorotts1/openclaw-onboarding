"""Offline test fixtures for U15: the OCR engine is absent in the helper, recorded the same way."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import prompt_gate  # noqa: E402


@pytest.fixture
def quiet_ocr(monkeypatch):
    """The offline helper has no pytesseract: make the absence deterministic and recorded."""
    monkeypatch.setattr(prompt_gate, "ocr_engine_diagnostic", lambda: {
        "available": False, "engine": None, "reason": "pytesseract-import-failed", "detail": "offline"})
    return prompt_gate
