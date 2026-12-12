#!/usr/bin/env python3
"""B6: .pytest_cache inside skill06 must not change the content digest.

Root cause (final2 Mac logs, 2026-12-12): pass 1 verification gate runs
qc-ghl-install-pages.sh, which runs pytest inside the installed skill dir.
pytest writes .pytest_cache/{README.md,CACHEDIR.TAG,.gitignore,
v/cache/{nodeids,lastfailed}} into the skill tree (dest-only files:
5 files, 20,530 bytes; working/ already excluded, .wired-* excluded).
skill-content-hash.sh excluded */working/* and */__pycache__/* but NOT
*/.pytest_cache/*, so pass 2 CONTENT RECHECK dest digest != src digest
-> "trees DRIFTED: 06-ghl-install-pages" every run. The copy loop deleted
the cache, wiring+QC recreated it. Loop forever; pass 2 never a no-op.

Fix: exclude */.pytest_cache/* in skill-content-hash.sh (both sides,
same class as __pycache__/working) AND pass -p no:cacheprovider in the
QC pytest calls so new boxes stop writing it at all. Shipped content
stays hashed: a tampered shipped file must still change the digest.
"""
import pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]

def digest(root):
    out = subprocess.run(
        ["bash", str(ROOT / "scripts/skill-content-hash.sh"), str(root)],
        capture_output=True, text=True, timeout=120, check=True)
    return out.stdout

def test_cache_and_working_ignored():
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        clean = td / "clean/06-ghl-install-pages"
        dirty = td / "dirty/06-ghl-install-pages"
        for base in (clean, dirty):
            (base / "tools").mkdir(parents=True)
            (base / "tools/x.py").write_text("live\n")
            (base / "SKILL.md").write_text("# s\n")
        cache = dirty / ".pytest_cache/v/cache"
        cache.mkdir(parents=True)
        (dirty / ".pytest_cache/README.md").write_text("cache\n")
        (dirty / ".pytest_cache/CACHEDIR.TAG").write_text("tag\n")
        (dirty / ".pytest_cache/.gitignore").write_text("*\n")
        (cache / "nodeids").write_text('["tests/test_x.py::test_y"]\n')
        (cache / "lastfailed").write_text("{}\n")
        (dirty / "working").mkdir()
        (dirty / "working/skill6-capability.json").write_text("{}\n")
        assert digest(td / "clean") == digest(td / "dirty"), \
            ".pytest_cache/working dirtied the 06 digest"
        print("cache+working ignored: PASS")

def test_tamper_still_detected():
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        for name in ("clean", "dirty"):
            base = td / name / "06-ghl-install-pages"
            (base / "tools").mkdir(parents=True)
            (base / "tools/x.py").write_text("live\n")
        (td / "dirty/06-ghl-install-pages/tools/x.py").write_text("tampered\n")
        assert digest(td / "clean") != digest(td / "dirty"), \
            "tampered shipped file not detected"
        print("tamper detected: PASS")

def test_qc_no_cacheprovider():
    qc = (ROOT / "06-ghl-install-pages/qc-ghl-install-pages.sh").read_text()
    calls = [l for l in qc.splitlines() if "pytest -q" in l]
    assert calls and all("no:cacheprovider" in l for l in calls), \
        f"qc pytest calls must pass -p no:cacheprovider: {calls}"
    print("qc no:cacheprovider: PASS")

if __name__ == "__main__":
    test_cache_and_working_ignored()
    test_tamper_still_detected()
    test_qc_no_cacheprovider()
    print("final-b6-skill06-drift: ALL PASS")
    sys.exit(0)
