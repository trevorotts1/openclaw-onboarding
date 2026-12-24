"""U33: page_brief imports from the department folder alone.

Offline only: a fresh interpreter with only the department-groups
presentations scripts folder on the path imports page_brief from there.
page_brief imports signature_page_brief at module level, so the
department folder needs its own link to that file, like page_brief.py.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[7]
DEPARTMENT_SCRIPTS = (
    ROOT
    / "23-ai-workforce-blueprint/department-groups/creative-media"
    / "23-ai-workforce-blueprint/templates/role-library/presentations/scripts"
)

CODE = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import page_brief\n"
    "print(page_brief.__file__)\n"
    "print('signature', 'signature_page_brief' in sys.modules)\n"
    "print('OK')\n"
)


def test_page_brief_imports_from_department_folder_alone(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-I", "-c", CODE, str(DEPARTMENT_SCRIPTS)],
        cwd=str(tmp_path), text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert str(DEPARTMENT_SCRIPTS) in proc.stdout
    assert "signature True" in proc.stdout
    assert "OK" in proc.stdout
