"""K7 proof statement 13 (order 2026-12-25): all existing guards still pass.

Runs the deterministic offline Kie-related guards as subprocesses and fails if any
one fails. No Docker, no network, no key, no paid call.

Left out, with reason:
  * tests/unit/kie-prompt-enforcer-and-gates.test.py is RED on main before this
    change (1 of 26: two undeclared band modules; see X/kie/K8-PREP.md) and is
    fixed on XMAS-KTEST-ENFORCER-GATES. Not a Kie regression.
  * 07-kie-setup/tests/test_official_docs_port.py has 2 pre-existing pin failures
    on main (same K8-PREP note).
  * fast-guards.d shells that pip install or need apt (skill75-*, installer-*):
    not offline-deterministic on a bare Mac.
  * tests/unit/check-kie-image-defaults.test.sh runs the guard 4x (81 s); the
    guard itself (24 s) is run instead.
  * qc-74 runs unittest discover over this folder, so this whole class skips
    when one of its ancestors is that discover (or qc-74): no recursion.
"""
import os
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))


def _ancestors():
    out, pid = [], os.getpid()
    while pid and pid > 1:
        p = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True)
        line = p.stdout.strip()
        if not line:
            break
        ppid, _, cmd = line.partition(" ")
        out.append(cmd)
        try:
            pid = int(ppid)
        except ValueError:
            break
    return out


def _inside_discover():
    return any("unittest discover" in c or "qc-74-kie-live-adapter" in c for c in _ancestors())


def _env(**extra):
    e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GITHUB_WORKSPACE=REPO)
    e.update(extra)
    return e


def _run(cmd, env=None, timeout=600):
    return subprocess.run(cmd, cwd=REPO, env=env or _env(), capture_output=True, text=True, timeout=timeout)


GUARDS = [
    ("46 qc-kie-callback-relay", ["bash", "46-kie-callback-relay/qc-kie-callback-relay.sh"]),
    ("75 qc-no-direct-kie", ["bash", "75-drama-song-ad-factory/scripts/qc-no-direct-kie.sh"]),
    ("75 kie_dispatch tests", [sys.executable, "-I", "-B", "75-drama-song-ad-factory/scripts/core/kie_dispatch/test_kie_dispatch.py"]),
    ("kie prompt owner cap", [sys.executable, "-I", "-B", "tests/unit/kie-owner-cap-2-6.test.py"]),
    ("kie prompt enforcer copy lock", [sys.executable, "-I", "-B", "tests/unit/kie-prompt-enforcer-embedded-lock.test.py"]),
    ("kie prompt adapter resolution", [sys.executable, "-I", "-B", "tests/unit/kie-prompt-adapter-resolution.test.py"]),
    ("kie image defaults", [sys.executable, "-I", "-B", "scripts/check-kie-image-defaults.py"]),
    ("owner prompt cap script", [sys.executable, "-I", "-B", "scripts/check-owner-prompt-cap.py"]),
    ("default image model price", [sys.executable, "-I", "-B", "74-kie-live-adapter/scripts/check_default_image_model.py"]),
    ("enforcer embedded copies check", [sys.executable, "-I", "-B", "scripts/embed-kie-prompt-enforcer.py", "--check"]),
]


@unittest.skipIf(_inside_discover(), "inside qc-74 unittest discover (no recursion)")
class ExistingKieGuardsStillPass(unittest.TestCase):
    def test_kproof13_existing_kie_guards_still_pass(self):
        for name, cmd in GUARDS:
            with self.subTest(guard=name):
                p = _run(cmd)
                self.assertEqual(p.returncode, 0,
                                 "%s failed rc=%s\n%s\n%s" % (name, p.returncode, p.stdout[-2000:], p.stderr[-2000:]))

    def test_kproof13_qc74_install_qc_passes(self):
        p = _run(["bash", "74-kie-live-adapter/qc-74-kie-live-adapter.sh"])
        self.assertEqual(p.returncode, 0, "qc-74 failed rc=%s\n%s\n%s" % (p.returncode, p.stdout[-2000:], p.stderr[-2000:]))


if __name__ == "__main__":
    unittest.main()
