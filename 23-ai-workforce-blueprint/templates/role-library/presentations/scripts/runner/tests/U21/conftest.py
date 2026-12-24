"""Each unit's tests have a file called harness.py. Load this folder's one under its own name."""
import importlib.util
import sys
from pathlib import Path

if "u21_harness" not in sys.modules:
    spec = importlib.util.spec_from_file_location("u21_harness", Path(__file__).with_name("harness.py"))
    sys.modules["u21_harness"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules["u21_harness"])
