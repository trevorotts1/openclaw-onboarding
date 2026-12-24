"""U33: each Signature reader loads only the small signature_page_brief module.

Offline only: a fresh interpreter loads one reader, reads an empty folder,
and reports which modules ended up loaded.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[7]

CODE = (
    "import importlib.util, sys\n"
    "spec = importlib.util.spec_from_file_location('reader_under_test', sys.argv[1])\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
    "try:\n"
    "    mod.read_page_brief(sys.argv[2])\n"
    "    print('NO ERROR')\n"
    "except Exception as exc:\n"
    "    print('ERR ' + type(exc).__name__)\n"
    "print('signature', 'signature_page_brief' in sys.modules)\n"
    "print('page_brief', 'page_brief' in sys.modules)\n"
    "print('presentation_job', any(m == 'presentation_job' or m.startswith('presentation_job.') for m in sys.modules))\n"
)


@pytest.mark.parametrize("skill", [
    "71-blackceo-signature-page",
    "79-signature-order-form",
    "82-signature-thank-you",
])
def test_reader_loads_small_module_not_page_brief_or_presentation_job(skill, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    proc = subprocess.run(
        [sys.executable, "-I", "-c", CODE,
         str(ROOT / skill / "scripts" / "read_page_brief.py"), str(empty)],
        text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ERR BriefError" in proc.stdout
    assert "signature True" in proc.stdout
    assert "page_brief False" in proc.stdout
    assert "presentation_job False" in proc.stdout
