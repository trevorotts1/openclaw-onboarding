#!/usr/bin/env python3
"""Round-6 M4: RR-261210-015 / RR-261211-032 loop_common cadence fix landed.

Bug: fires_per_day_bound ignored dom/mon/dow, so weekly/monthly crons read
as daily and the D4 silence test false-alarmed. Rescue Rangers patched the
installed file on boxes twice; the fix must live in the repo copy.

Also: skill-content-hash.sh must exclude RR repair backups (*.bak-*) and
__pycache__/*.pyc so a stale .pyc or RR backup can never fail the A3 gate,
and skill 61 version markers must agree.
"""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL = ROOT / "61-loop-protection-system"


def load_loop_common():
    spec = importlib.util.spec_from_file_location(
        "loop_common", SKILL / "scripts" / "loop_common.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cadence():
    m = load_loop_common()
    # Weekly / monthly crons shrink: the RR bug read both as 1.0/day.
    assert abs(m.fires_per_day_bound("0 3 * * 0") - 1.0 / 7.0) < 1e-9
    assert abs(m.fires_per_day_bound("0 2 * * 0") - 1.0 / 7.0) < 1e-9
    assert abs(m.fires_per_day_bound("0 5 1 * *") - 1.0 / 31.0) < 1e-9
    # Open fields: byte-identical to pre-fix behavior.
    assert m.fires_per_day_bound("0 9 * * *") == 1.0
    assert m.fires_per_day_bound("*/15 * * * *") == 96.0
    assert m.fires_per_day_bound("@daily") == 1.0
    # Six-field (seconds) form honors the same day fields.
    assert abs(m.fires_per_day_bound("0 0 3 * * 0") - 1.0 / 7.0) < 1e-9
    print("cadence case: PASS")


def test_content_hash_exclusions():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        clean = root / "clean" / "61-loop-protection-system" / "scripts"
        dirty = root / "dirty" / "61-loop-protection-system" / "scripts"
        cache = dirty / "__pycache__"
        for d in (clean, dirty, cache):
            d.mkdir(parents=True)
        for d in (clean, dirty):
            (d / "loop_common.py").write_text("live\n")
        (dirty / "loop_common.py.bak-rr-261211-032-20261211T233740Z").write_text("bak\n")
        (dirty / "loop_common.py.bak-RR-261210-015-20261210T234016Z").write_text("bak\n")
        (cache / "loop_common.cpython-312.pyc").write_bytes(b"stale")
        script = str(ROOT / "scripts" / "skill-content-hash.sh")
        digests = {}
        for name in ("clean", "dirty"):
            out = subprocess.run(
                ["bash", script, str(root / name)],
                capture_output=True, text=True, timeout=120, check=True)
            digests[name] = out.stdout
        assert digests["clean"] == digests["dirty"], (
            "RR backup / __pycache__ must not change the skill digest:\n"
            + digests["dirty"])
        print("content-hash exclusion case: PASS")


def test_version_markers():
    ver = (SKILL / "skill-version.txt").read_text().strip()
    front = None
    for line in (SKILL / "SKILL.md").read_text().splitlines()[:8]:
        if line.startswith("version:"):
            front = line.split(":", 1)[1].strip()
    assert front == ver, f"SKILL.md version {front!r} != skill-version.txt {ver!r}"
    print("version-marker case: PASS")


if __name__ == "__main__":
    test_cadence()
    test_content_hash_exclusions()
    test_version_markers()
    print("canary-r6-m4-loop-common: ALL PASS")
    sys.exit(0)
