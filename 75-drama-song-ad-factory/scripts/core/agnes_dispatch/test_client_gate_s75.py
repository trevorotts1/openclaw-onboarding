"""Gate 0 (client constraints) and the keyframe path rule of the Agnes door.

No network, no key (the conftest guard arms both), no spend."""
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

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agnes_dispatch.agnes_dispatch as A  # noqa: E402
from frame_support import frame_paths as FP  # noqa: E402


def _run(tmp_path, constraints=None):
    run = tmp_path / "run"
    (run / "control").mkdir(parents=True)
    if constraints is not None:
        (run / "control" / "client-constraints.json").write_text(json.dumps(constraints))
    return run


def _image(run, prompt, request=None, key="keyframe-seg-1-start"):
    save = run / "generation" / "segments" / "segment-1"
    return A.dispatch_image(request or {"segment": 1}, save_dir=str(save),
                            ledger_db=str(run / "spend.sqlite3"), run_id="r",
                            logical_key=key, attempt_id="a1", prompt=prompt,
                            run_dir=str(run), key="not-a-real-key")


def test_a_violating_prompt_is_refused_before_anything_is_reserved(tmp_path):
    run = _run(tmp_path, {"forbidden_people": ["daughter"]})
    env = _image(run, "Her daughter watches from the hall.")
    assert env["outcome"] == "rejected" and env["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
    assert env["evidence"]["generated"] is False
    assert env["evidence"]["problems"][0]["problem"] == "FORBIDDEN_TERM"
    assert not os.path.exists(run / "spend.sqlite3")      # the ledger was never touched


def test_a_run_with_no_constraints_file_is_not_stopped_by_gate_zero(tmp_path):
    run = _run(tmp_path)
    env = _image(run, "Her daughter watches from the hall.")
    assert env["reason_code"] != "CLIENT_CONSTRAINT_VIOLATED"


def test_a_malformed_constraints_file_refuses_by_name(tmp_path):
    run = _run(tmp_path, {"screens": {"nope": "tablet"}})
    env = _image(run, "x")
    assert env["reason_code"] == "CLIENT_CONSTRAINTS_INVALID"


def test_a_plate_prompt_must_carry_the_screen_block(tmp_path):
    run = _run(tmp_path, {"forbidden_terms": ["doorway"]})
    env = _image(run, "a phone in a hand", key="plate-seg-5-start",
                 request={"logical_key": "plate-seg-5-start"})
    assert env["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
    assert {p["problem"] for p in env["evidence"]["problems"]} == {"SCREEN_SPEC_MISSING"}


def test_inline_reference_pictures_are_not_read_for_placeholder_words():
    req = {"image": ["data:image/png;base64,AAAATODOBBBB", "https://x.invalid/a.png"],
           "prompt": "ok"}
    kept = A._without_data_uris(req)
    assert kept["image"] == ["https://x.invalid/a.png"]
    assert A._find_placeholder(kept) is None
    assert A._find_placeholder(req) is not None      # the scan would have tripped on the base64


@pytest.mark.parametrize("save,key,ok", [
    ("generation/segments/segment-3", "keyframe-seg-3-end", True),
    ("generation/segments/segment-3", "plate-seg-3-start", True),
    ("/runs/x/generation/segments/segment-3", "keyframe-seg-3-start-r2", True),
    ("generation/stills", "segment-3-start", False),
    ("generation/stills", "keyframe-seg-3-start", False),
    ("generation/segments/segment-4", "keyframe-seg-3-start", False),
    ("generation/segments", "keyframe-seg-3-start", False),
    ("generation/segments/segment-3", "segment-3-start", False),
])
def test_image_paths(save, key, ok):
    got = A.check_image_paths(save, key)
    assert (got is None) == ok
    if not ok:
        assert got[0] == "KEYFRAME_PATH_MISMATCH"


def test_cli_refuses_a_wrong_save_dir_before_the_ledger_and_the_right_one_passes(
        tmp_path, capsys):
    run = _run(tmp_path)
    req = tmp_path / "req.json"
    req.write_text("{}")
    base = ["image", "--request", str(req), "--ledger", str(run / "spend.sqlite3"),
            "--run-id", "r", "--attempt-id", "a1", "--prompt", "x", "--run-dir", str(run)]
    rc = A.main(base + ["--save-dir", str(run / "generation" / "stills"),
                        "--logical-key", "segment-1-start"])
    out = json.loads(capsys.readouterr().out)
    assert rc != 0 and out["reason_code"] == "KEYFRAME_PATH_MISMATCH"
    assert not os.path.exists(run / "spend.sqlite3")
    rc = A.main(base + ["--save-dir", str(run / "generation" / "segments" / "segment-1"),
                        "--logical-key", "keyframe-seg-1-start"])
    out = json.loads(capsys.readouterr().out)
    assert out["reason_code"] != "KEYFRAME_PATH_MISMATCH"


def test_a_retry_named_picture_is_still_found_by_frame_paths(tmp_path):
    seg = tmp_path / "generation" / "segments" / "segment-2"
    seg.mkdir(parents=True)
    (seg / "keyframe-seg-2-start-r2.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    assert FP.picture_path(str(tmp_path), 2, "start").endswith("keyframe-seg-2-start-r2.png")
