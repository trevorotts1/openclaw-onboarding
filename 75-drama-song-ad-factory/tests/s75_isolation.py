"""Skill 75 whole-tree test isolation: no real network, no real key, no real HOME.

This is the ONE shared isolation entry. Every Skill 75 test file passes through
it, however it is started:

* a test file opens with the ``s75 test isolation`` prelude, which loads this
  file by path and calls ``ensure_armed()`` -- so plain ``python3 <test>.py``,
  ``python3 -m pytest`` started from a test's own folder, and CI's empty-home
  loop are all covered;
* the skill-root ``conftest.py`` and ``scripts/conftest.py`` (a run that names
  only ``scripts/``) add one autouse fixture around ``arm()`` for pytest.

Child Python processes (the Skill 74 adapter a test spawns) are covered too:
the guard puts a ``sitecustomize`` on ``PYTHONPATH`` that arms the same socket
guard in every child that honours PYTHONPATH. A child started with
``python -I`` ignores PYTHONPATH by design, so the socket guard does NOT cover
it; such a child still has the credential variables stripped and an empty HOME
(both are inherited through the environment the test holds), and the six test
files that start one run local tools only. CI runs with ``HOME=$(mktemp -d)``, so a test that only passes
because a real key or a real network is within reach passes there and fails on
an operator box; this makes every box behave like CI.

While a test runs:

* a connect to a non-loopback address fails the test at once, and so does a
  DNS lookup of a host NAME that is not loopback (loopback, unix sockets and IP
  literals stay allowed: they never leave the machine);
* ``HOME`` points at a fresh empty folder, so ``~/.openclaw/.env``,
  ``~/.openclaw/secrets/.env``, ``~/clawd/secrets/.env`` and ``API docs.md``
  are not found;
* every environment variable that looks like a credential (name contains
  ``API_KEY``, ``SECRET``, ``TOKEN`` or ``PASSWORD``, or ends in ``_KEY``) is
  removed. A test that needs one sets its own fake inside the test.

``arm()`` returns an undo function. ``ensure_armed()`` arms once for the whole
process and keeps it armed (what a script-style run needs).

Set ``S75_ISOLATION_ATTEMPT_LOG`` to a file path and every refused connect or
lookup, in this process and in its children, is appended there as one JSON
line, so a test that swallows the refusal still shows the attempt.
"""
import atexit
import ipaddress
import json
import os
import socket
import tempfile

ATTEMPT_LOG_ENV = "S75_ISOLATION_ATTEMPT_LOG"
ENTRY_FILE_ENV = "S75_ISOLATION_FILE"


def _record(kind, target):
    path = os.environ.get(ATTEMPT_LOG_ENV)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "kind": kind,
                                "target": repr(target)[:200]}) + "\n")
    except OSError:
        pass


def _is_local_host(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host in (None, "", "localhost", "localhost.localdomain", "ip6-localhost"):
        return True
    try:
        ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False
    return True      # an IP literal needs no lookup; connect() judges it


def _is_local_address(address):
    if isinstance(address, (str, bytes)):          # AF_UNIX path
        return True
    try:
        host = address[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        return host in ("localhost", "") or ipaddress.ip_address(
            str(host).split("%")[0]).is_loopback
    except (TypeError, IndexError, ValueError):
        return False


def _looks_like_a_credential(name):
    up = name.upper()
    return (up.endswith("_KEY") or "API_KEY" in up or "SECRET" in up
            or "TOKEN" in up or "PASSWORD" in up)


def _socket_classes():
    found = {socket.socket}
    for cls in socket.SocketType.__subclasses__():
        if cls.__module__ == "socket" and cls.__name__ == "socket":
            found.add(cls)
    return [c for c in found if isinstance(c, type)]


def _refuse_connect(original):
    def guarded(self, address, *args, **kwargs):
        if _is_local_address(address):
            return original(self, address, *args, **kwargs)
        _record("connect", address)
        raise AssertionError("a real network connect to %r was attempted; "
                             "the test must use a fake transport"
                             % (address[0] if isinstance(address, tuple)
                                else address,))
    guarded._s75_guard = True
    return guarded


def _refuse_lookup(original):
    def guarded(host, *args, **kwargs):
        if _is_local_host(host):
            return original(host, *args, **kwargs)
        _record("lookup", host)
        raise AssertionError("a real DNS lookup of %r was attempted; the test "
                             "must use a fake transport" % (host,))
    guarded._s75_guard = True
    return guarded


def arm_sockets():
    """Install only the socket/DNS guard; -> list of (owner, name, original)."""
    undo = []
    for cls in _socket_classes():
        for name in ("connect", "connect_ex"):
            original = getattr(cls, name)
            if getattr(original, "_s75_guard", False):
                continue
            setattr(cls, name, _refuse_connect(original))
            undo.append((cls, name, original))
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        original = getattr(socket, name)
        if getattr(original, "_s75_guard", False):
            continue
        setattr(socket, name, _refuse_lookup(original))
        undo.append((socket, name, original))
    return undo


_CHILD_SITECUSTOMIZE = '''\
import importlib.util, os, sys
_entry = os.environ.get("%(entry_env)s")
if _entry and os.path.isfile(_entry):
    _spec = importlib.util.spec_from_file_location("s75_isolation_child", _entry)
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    _mod.arm_sockets()
_here = os.path.dirname(os.path.abspath(__file__))
_paths = [os.path.abspath(_p or ".") for _p in sys.path]
_after = _paths[_paths.index(_here) + 1:] if _here in _paths else []
for _p in _after:                  # only entries AFTER this one: never loops
    _cand = os.path.join(_p, "sitecustomize.py")
    if not os.path.isfile(_cand):
        continue
    _spec = importlib.util.spec_from_file_location("sitecustomize_chained", _cand)
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    break
''' % {"entry_env": ENTRY_FILE_ENV}


def arm():
    """Install the guard; -> an undo function. Safe to nest."""
    undo = arm_sockets()
    saved_env = {n: os.environ.pop(n) for n in list(os.environ)
                 if _looks_like_a_credential(n)}
    saved_home = os.environ.get("HOME")
    saved_child = {n: os.environ.get(n) for n in ("PYTHONPATH", ENTRY_FILE_ENV)}
    empty_home = tempfile.TemporaryDirectory(prefix="s75-nohome-")
    os.environ["HOME"] = empty_home.name
    # Children: a sitecustomize that arms the socket guard in every Python
    # process this one starts (the Skill 74 adapter, a nested test run).
    child_dir = os.path.join(empty_home.name, ".s75-child")
    os.makedirs(child_dir, exist_ok=True)
    with open(os.path.join(child_dir, "sitecustomize.py"), "w",
              encoding="utf-8") as f:
        f.write(_CHILD_SITECUSTOMIZE)
    os.environ[ENTRY_FILE_ENV] = os.path.abspath(__file__)
    old_path = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = (child_dir + os.pathsep + old_path
                                if old_path else child_dir)

    def disarm():
        for owner, name, original in undo:
            setattr(owner, name, original)
        # a test may have set its own fake credential; drop those too
        for n in [n for n in os.environ if _looks_like_a_credential(n)]:
            os.environ.pop(n, None)
        os.environ.update(saved_env)
        for n, v in saved_child.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        empty_home.cleanup()
    return disarm


_PROCESS_DISARM = []


def ensure_armed():
    """Arm once for the whole process and stay armed (script-style runs and a
    pytest run started from a test's own folder). Idempotent."""
    if _PROCESS_DISARM or getattr(socket.socket.connect, "_s75_guard", False):
        return
    _PROCESS_DISARM.append(arm())
    atexit.register(_PROCESS_DISARM[0])
