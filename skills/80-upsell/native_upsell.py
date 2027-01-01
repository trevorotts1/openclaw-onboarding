"""Re-export shim (no logic): native_upsell now lives at 80-signature-upsell/components/binding/native_upsell.py.

Old path kept so nothing that imports or runs it breaks. Run the self-check at
the real location. ponytail: the impl is loaded under its own module name, so
classes here are the impl's classes only when callers import via this shim.
"""
import importlib.util
import sys
from pathlib import Path

_IMPL_REL = "80-signature-upsell/components/binding/native_upsell.py"
_SKILLS = Path(__file__).resolve().parents[1]  # installed: flat skills root; repo: <repo>/skills
_IMPL = (_SKILLS / _IMPL_REL) if (_SKILLS / _IMPL_REL).is_file() else (_SKILLS.parent / _IMPL_REL)
_NAME = "_impl_native_upsell"
_mod = sys.modules.get(_NAME)
if _mod is None:
    _spec = importlib.util.spec_from_file_location(_NAME, _IMPL)
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules[_NAME] = _mod
    _spec.loader.exec_module(_mod)
globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})

if __name__ == "__main__":
    raise SystemExit(_mod._self_check())
