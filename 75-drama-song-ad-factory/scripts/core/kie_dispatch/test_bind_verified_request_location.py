"""The admitted-request snapshot never lands in the folder a process was started from.

``_bind_verified_request`` writes ``.kie-verified-<digest>.json`` and points the
Skill 74 subprocess at it. With no save folder named it used ``"."``, so a test
(or an operator) run from the repository root left the file in the checkout.
With no save folder the snapshot now sits beside the request it binds.
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                 # core/

from kie_dispatch import kie_dispatch as KD   # noqa: E402


def test_snapshot_sits_beside_the_request_when_no_save_dir_is_named():
    with tempfile.TemporaryDirectory(prefix="kie-bind-") as tmp:
        work, elsewhere = os.path.join(tmp, "work"), os.path.join(tmp, "cwd")
        os.makedirs(work)
        os.makedirs(elsewhere)
        request = {"model": "m", "input": {"prompt": "p"}}
        req_path = os.path.join(work, "req.json")
        with open(req_path, "w", encoding="utf-8") as fh:
            json.dump(request, fh)
        old = os.getcwd()
        os.chdir(elsewhere)
        try:
            args = KD._bind_verified_request(
                ["adapter.py", "submit", "--request", req_path], request,
                "0123456789abcdef0123", "")
        finally:
            os.chdir(old)
        snap = args[args.index("--request") + 1]
        assert os.path.dirname(snap) == work, snap
        assert os.path.basename(snap) == ".kie-verified-0123456789abcdef.json"
        assert json.load(open(snap, encoding="utf-8")) == request
        assert os.listdir(elsewhere) == [], "the snapshot leaked into the cwd"


def test_a_named_save_dir_still_wins():
    with tempfile.TemporaryDirectory(prefix="kie-bind-") as tmp:
        save = os.path.join(tmp, "save")
        request = {"model": "m"}
        req_path = os.path.join(tmp, "req.json")
        open(req_path, "w").write("{}")
        args = KD._bind_verified_request(
            ["a.py", "submit", "--request", req_path], request, "ab" * 10, save)
        assert os.path.dirname(args[-1]) == save


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
