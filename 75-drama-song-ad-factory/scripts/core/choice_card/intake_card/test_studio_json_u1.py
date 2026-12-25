#!/usr/bin/env python3
"""``--format studio-json`` prints mini-app/ui/questions.json and nothing else.

The mini app's questions are written once, in that file (U17, R-INT-5). The
export used to build its own headings, examples and conditions from this card,
a second copy that drifted from the file; it is retired. A file that cannot be
read still makes the export refuse: a non-zero exit and nothing on stdout, never
a half file.

Run: python3 core/choice_card/intake_card/test_studio_json_u1.py
"""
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
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from choice_card.intake_card import intake_card as IC  # noqa: E402

SCRIPT = os.path.join(HERE, "intake_card.py")
FILE = os.path.join(HERE, *[os.pardir] * 4, "mini-app", "ui", "questions.json")

def _cli(**env):
    return subprocess.run([sys.executable, SCRIPT, "--format", "studio-json"],
                          capture_output=True, text=True, env=dict(os.environ, **env))

def test_the_export_is_the_one_questions_file_in_its_own_order():
    p = _cli()
    assert p.returncode == 0, p.stderr
    with open(FILE, encoding="utf-8") as fh:
        text = fh.read()
    assert json.dumps(json.loads(p.stdout)) == json.dumps(json.loads(text))   # key order too
    assert IC.studio_json() == json.loads(text)

def test_a_changed_word_in_the_file_is_in_the_export_with_no_code_edit(tmp_path=None):
    import tempfile
    with open(FILE, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["questions"][0]["question"] = "What should we make for you today?"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(str(tmp_path or tmp), "questions.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        p = _cli(DS_QUESTIONS_FILE=path)
    assert p.returncode == 0 and json.loads(p.stdout) == doc

def test_a_file_that_cannot_be_read_refuses_loudly():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        broken = os.path.join(tmp, "broken.json")
        with open(broken, "w", encoding="utf-8") as fh:
            fh.write('{"questions": [')
        for path in (broken, os.path.join(tmp, "missing.json")):
            p = _cli(DS_QUESTIONS_FILE=path)
            assert p.returncode == 1 and p.stdout == "" and "studio-json:" in p.stderr, (path, p)

if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    print("ALL PASS" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)
