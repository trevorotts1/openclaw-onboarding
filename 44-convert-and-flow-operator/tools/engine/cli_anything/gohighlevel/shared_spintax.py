"""Load shared-utils/ghl/spintax.py (the one word-choice resolver) by file path.

Skill 44 sits beside shared-utils in both layouts (``44-convert-and-flow-operator``
in onboarding, ``convert-and-flow-operator`` under ``.claude/skills`` in 999, and
the installed skills root), so the resolver is found by walking up to the folder
that holds ``shared-utils``. The installed shared-utils location is the fallback.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_NAME = "_ghl_shared_spintax"
_CACHE = None

def _path():
    override = os.environ.get("CAF_SHARED_UTILS_DIR", "").strip()
    candidates = []
    if override:
        candidates.append(Path(override) / "ghl" / "spintax.py")
    here = Path(__file__).resolve()
    candidates.extend(p / "shared-utils" / "ghl" / "spintax.py" for p in here.parents)
    candidates.append(Path.home() / ".openclaw" / "skills" / "shared-utils" / "ghl" / "spintax.py")
    for path in candidates:
        if path.is_file():
            return path
    raise RuntimeError(
        "shared-utils/ghl/spintax.py not found (looked in: %s). Set CAF_SHARED_UTILS_DIR."
        % ", ".join(str(p) for p in candidates))

def resolve_text(text):
    """Resolve {a|b|c} word choices with shared-utils/ghl/spintax.py."""
    global _CACHE
    if _CACHE is None:
        spec = importlib.util.spec_from_file_location(_NAME, str(_path()))
        module = importlib.util.module_from_spec(spec)
        sys.modules[_NAME] = module
        spec.loader.exec_module(module)
        _CACHE = module.resolve
    return _CACHE(text)
