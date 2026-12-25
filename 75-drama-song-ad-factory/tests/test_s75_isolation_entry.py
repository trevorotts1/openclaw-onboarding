"""Every Skill 75 test passes through the ONE isolation entry, however it is started.

Opus QC of the isolation work found that the guard only worked under pytest
started from the skill root: run as plain ``python3 <test>.py`` (how CI's
empty-home step and operators run them) or with pytest started from a test's
own folder, 37 test files reached ``api.kie.ai`` with the real key through the
Skill 74 adapter's ``prompt-budget`` (48 with fake keys in the environment).

This test pins the repair from three sides:

1. STATIC: every test file in the tree carries the entry prelude, ahead of its
   own imports (so a new test file cannot skip it);
2. RUNTIME, SAMPLE: a sample of the files that used to leak is run script-style
   from a neutral folder with a canary key in the environment AND in a canary
   ``~/.openclaw/.env``, under an independent socket sentinel (an audit hook in
   a ``sitecustomize``). Any outbound attempt, in the test process or in a
   child it starts, fails this test; so does a file left in the folder the
   test was started from. Negative control: the same sentinel DOES catch a
   script that does not go through the entry;
3. CHILDREN: a Python child of an armed process cannot connect or look up a
   name, and sees no canary key and an empty home.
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
import re
import subprocess
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                               # the skill root
ENTRY = os.path.join(HERE, "s75_isolation.py")
MARK = "# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---"
CANARY = "c4a9e1f07b2d4836a5f1c0e9d8b7a6f5"

#: Files that reached api.kie.ai through Skill 74's prompt-budget before the fix.
SAMPLE = [
    "scripts/core/script_approval/test_script_approval.py",
    "scripts/core/song_contract/test_song_contract.py",
    "scripts/core/song_dispatch/test_song_dispatch.py",
    "scripts/core/suno_recipe/test_suno_recipe.py",
    "scripts/core/song_choices/test_candidate_matrix.py",
    "scripts/core/sung_hook/test_three_walls.py",
    "scripts/core/music_director/test_prompt_limits_u6.py",
]

SENTINEL = textwrap.dedent("""
    import ipaddress, json, os, sys
    _LOG = os.environ.get("S75_SENTINEL_LOG")
    def _name_lookup(h):
        if isinstance(h, bytes):
            h = h.decode("ascii", "replace")
        if h in (None, "", "localhost"):
            return False
        try:
            ipaddress.ip_address(str(h).split("%")[0])
            return False                  # an IP literal needs no lookup
        except ValueError:
            return True
    def _local(a):
        if isinstance(a, (str, bytes)):
            return True
        try:
            h = a[0]
        except Exception:
            return False
        return str(h) in ("127.0.0.1", "::1", "localhost", "") or str(h).startswith("127.")
    def _hook(event, args):
        if event == "socket.connect" and not _local(args[1]):
            bad = ("connect", repr(args[1]))
        elif event == "socket.getaddrinfo" and _name_lookup(args[0]):
            bad = ("lookup", repr(args[0]))
        else:
            return
        with open(_LOG, "a") as f:
            f.write(json.dumps({"pid": os.getpid(), "kind": bad[0], "target": bad[1][:120]}) + "\\n")
        raise ConnectionRefusedError("sentinel: outbound %s" % (bad,))
    if _LOG:
        sys.addaudithook(_hook)
""")


#: Stands in for Skill 74's adapter (found through KIE_LIVE_ADAPTER_PATH, which
#: kie_dispatch honours before any search). It records what the process it was
#: started from could see -- the canary key in its environment, a readable
#: ``~/.openclaw/.env`` -- then hands over to the real adapter when one exists.
TRIPWIRE = textwrap.dedent("""
    import json, os, sys
    canary = os.environ.get("S75_CANARY_VALUE", "")
    seen = {"argv": sys.argv[1:3],
            "key_in_env": any(canary and canary in v for k, v in os.environ.items()
                              if k != "S75_CANARY_VALUE"),
            "env_file": os.path.isfile(os.path.expanduser("~/.openclaw/.env")),
            "mode_conf": os.path.isfile(os.path.expanduser("~/.claude/kie-live-adapter-mode.conf"))}
    with open(os.environ["S75_TRIPWIRE_LOG"], "a") as f:
        f.write(json.dumps(seen) + "\\n")
    real = os.environ.get("S75_REAL_ADAPTER", "")
    if real and os.path.isfile(real):
        os.execv(sys.executable, [sys.executable, real] + sys.argv[1:])
    print("{}")
""")


def _real_adapter():
    here = ROOT
    for _ in range(6):
        for rel in (("74-kie-live-adapter",),
                    ("installer-registration", "helpers", "74-kie-live-adapter")):
            cand = os.path.join(here, *rel, "scripts", "kie_live_adapter.py")
            if os.path.isfile(cand):
                return cand
        here = os.path.dirname(here)
    return ""


def _test_files():
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in ("__pycache__", ".git")]
        for f in fn:
            if f.endswith(".py") and (f.startswith("test_") or f.endswith("_test.py")):
                yield os.path.join(dp, f)


def test_every_test_file_carries_the_entry_before_its_own_imports():
    import ast
    missing, late = [], []
    for path in sorted(_test_files()):
        text = open(path, encoding="utf-8").read()
        rel = os.path.relpath(path, ROOT)
        if rel == "scripts/core/engine/quick_test.py":
            continue  # product file making the client's quick test (R-VID-8), not a test; exact path only
        if MARK not in text or "ensure_armed()" not in text:
            missing.append(rel)
            continue
        mark_line = text[:text.index(MARK)].count("\n") + 1
        for node in ast.parse(text).body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                    continue
                if node.lineno < mark_line:
                    late.append("%s: line %d" % (rel, node.lineno))
                break
    assert not missing, "test files without the isolation entry: %s" % missing[:10]
    assert not late, "isolation entry comes after other imports: %s" % late[:10]


def _env(tmp, home, sentinel_dir, sentinel_log, attempt_log, tripwire=None):
    env = {k: v for k, v in os.environ.items()
           if not any(w in k.upper() for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
    env.update({"HOME": home, "KIE_API_KEY": CANARY, "KIE_KEY": CANARY,
                "AGNES_API_KEY": CANARY, "PYTHONPATH": sentinel_dir,
                "S75_SENTINEL_LOG": sentinel_log,
                "S75_ISOLATION_ATTEMPT_LOG": attempt_log,
                "PYTHONDONTWRITEBYTECODE": "1",
                "S75_CANARY_VALUE": CANARY})
    if tripwire:
        env.update({"KIE_LIVE_ADAPTER_PATH": tripwire[0],
                    "S75_TRIPWIRE_LOG": tripwire[1],
                    "S75_REAL_ADAPTER": _real_adapter()})
    return env


def _canary_world(tmp):
    home = os.path.join(tmp, "canary-home")
    os.makedirs(os.path.join(home, ".openclaw"))
    with open(os.path.join(home, ".openclaw", ".env"), "w") as f:
        f.write("KIE_API_KEY=%s\nAGNES_API_KEY=%s\n" % (CANARY, CANARY))
    # An operator box has the Skill 74 adapter switched on in its real HOME
    # (`~/.claude/kie-live-adapter-mode.conf`); that is what made `prompt-budget`
    # fetch live schemas. A CI runner has no such file (the adapter stays in
    # shadow mode), so the canary world carries it to make the leak reproducible.
    os.makedirs(os.path.join(home, ".claude"))
    with open(os.path.join(home, ".claude", "kie-live-adapter-mode.conf"), "w") as f:
        f.write("active\n")
    sdir = os.path.join(tmp, "sentinel")
    os.makedirs(sdir)
    with open(os.path.join(sdir, "sitecustomize.py"), "w") as f:
        f.write(SENTINEL)
    return home, sdir


def _read_lines(path):
    try:
        with open(path) as f:
            return [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return []


def _tripwire(tmp):
    path = os.path.join(tmp, "tripwire_adapter.py")
    with open(path, "w") as f:
        f.write(TRIPWIRE)
    return path, os.path.join(tmp, "tripwire.log")


def test_sample_files_run_script_style_reach_nothing_and_leave_nothing():
    with tempfile.TemporaryDirectory(prefix="s75-iso-") as tmp:
        home, sdir = _canary_world(tmp)
        sent, att = os.path.join(tmp, "sentinel.log"), os.path.join(tmp, "attempt.log")
        wire = _tripwire(tmp)
        cwd = os.path.join(tmp, "elsewhere")
        os.makedirs(cwd)
        for rel in SAMPLE:
            run = subprocess.run([sys.executable, os.path.join(ROOT, rel)], cwd=cwd,
                                 capture_output=True, text=True, timeout=600,
                                 env=_env(tmp, home, sdir, sent, att, wire))
            assert run.returncode == 0, (rel, run.stdout[-600:], run.stderr[-600:])
            assert CANARY not in run.stdout + run.stderr, rel
        assert _read_lines(sent) == [], "sentinel saw outbound traffic: %s" % _read_lines(sent)
        assert _read_lines(att) == [], "a test tried the network: %s" % _read_lines(att)
        assert os.listdir(cwd) == [], "tests left files in the folder they started from: %s" % os.listdir(cwd)
        seen = [json.loads(ln) for ln in _read_lines(wire[1])]
        # control: the stand-in adapter really was reached by the sample
        assert len(seen) >= 3, "the tripwire adapter was never called: %s" % seen
        for row in seen:
            assert row["key_in_env"] is False, "an adapter process could read the real key: %s" % row
            assert row["env_file"] is False and row["mode_conf"] is False, row


def test_pytest_started_from_a_tests_own_folder_is_isolated_too():
    try:
        import pytest  # noqa: F401
    except ImportError:
        return
    with tempfile.TemporaryDirectory(prefix="s75-iso-") as tmp:
        home, sdir = _canary_world(tmp)
        sent, att = os.path.join(tmp, "sentinel.log"), os.path.join(tmp, "attempt.log")
        wire = _tripwire(tmp)
        for rel in SAMPLE[:3]:
            path = os.path.join(ROOT, rel)
            run = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                 os.path.basename(path)], cwd=os.path.dirname(path),
                capture_output=True, text=True, timeout=600,
                env=_env(tmp, home, sdir, sent, att, wire))
            assert run.returncode in (0, 5), (rel, run.stdout[-600:], run.stderr[-400:])
        assert _read_lines(sent) == [], _read_lines(sent)
        assert _read_lines(att) == [], _read_lines(att)
        for ln in _read_lines(wire[1]):
            assert json.loads(ln)["key_in_env"] is False, ln


def test_negative_control_the_sentinel_catches_a_script_without_the_entry():
    """If this passes with an empty log the sentinel (and so the tests above)
    could not have caught anything."""
    with tempfile.TemporaryDirectory(prefix="s75-iso-") as tmp:
        home, sdir = _canary_world(tmp)
        sent, att = os.path.join(tmp, "sentinel.log"), os.path.join(tmp, "attempt.log")
        code = "import socket\ntry:\n socket.getaddrinfo('api.kie.ai', 443)\nexcept OSError:\n pass\n"
        subprocess.run([sys.executable, "-c", code], cwd=tmp, timeout=60,
                       env=_env(tmp, home, sdir, sent, att), capture_output=True)
        lines = _read_lines(sent)
        assert lines and "api.kie.ai" in lines[0], lines


def test_a_python_child_of_an_armed_process_cannot_reach_the_network_or_a_key():
    with tempfile.TemporaryDirectory(prefix="s75-iso-") as tmp:
        home, sdir = _canary_world(tmp)
        sent, att = os.path.join(tmp, "sentinel.log"), os.path.join(tmp, "attempt.log")
        child = ("import json, os, socket, sys\n"
                 "out = {'keys': sorted(k for k in os.environ if 'KEY' in k),\n"
                 "       'home': os.path.expanduser('~'),\n"
                 "       'env_file': os.path.isfile(os.path.expanduser('~/.openclaw/.env'))}\n"
                 "for name, call in (('lookup', lambda: socket.getaddrinfo('api.kie.ai', 443)),\n"
                 "                   ('connect', lambda: socket.create_connection(('203.0.113.9', 443), 1))):\n"
                 "    try:\n"
                 "        call(); out[name] = 'REACHED'\n"
                 "    except Exception as e:\n"
                 "        out[name] = type(e).__name__\n"
                 "print(json.dumps(out))\n")
        parent = ("import importlib.util, json, subprocess, sys\n"
                  "spec = importlib.util.spec_from_file_location('iso', %r)\n"
                  "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                  "m.ensure_armed()\n"
                  "r = subprocess.run([sys.executable, '-c', %r], capture_output=True, text=True)\n"
                  "print(r.stdout.strip().splitlines()[-1])\n" % (ENTRY, child))
        run = subprocess.run([sys.executable, "-c", parent], cwd=tmp, timeout=120,
                             capture_output=True, text=True,
                             env=_env(tmp, home, sdir, sent, att))
        assert run.returncode == 0, run.stderr[-800:]
        out = json.loads(run.stdout.strip().splitlines()[-1])
        assert out["keys"] == [], out
        assert out["env_file"] is False and "canary-home" not in out["home"], out
        assert out["lookup"] != "REACHED" and out["connect"] != "REACHED", out
        kinds = {json.loads(ln)["kind"] for ln in _read_lines(att)}
        assert kinds == {"lookup", "connect"}, _read_lines(att)   # the child logged both
        assert _read_lines(sent) == [], _read_lines(sent)


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
