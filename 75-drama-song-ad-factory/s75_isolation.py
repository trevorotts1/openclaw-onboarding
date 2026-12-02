"""Skill 75 whole-tree test isolation: no real network, no real key, no real HOME.

Loaded by the skill-root ``conftest.py`` and by ``scripts/conftest.py`` (a run
that names only ``scripts/``), which each expose one autouse fixture around
``arm()``. CI runs with ``HOME=$(mktemp -d)``, so a test that only passes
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

``arm()`` returns an undo function.
"""
import ipaddress
import os
import socket
import tempfile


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
        raise AssertionError("a real DNS lookup of %r was attempted; the test "
                             "must use a fake transport" % (host,))
    guarded._s75_guard = True
    return guarded


def arm():
    """Install the guard; -> an undo function. Safe to nest."""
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
    saved_env = {n: os.environ.pop(n) for n in list(os.environ)
                 if _looks_like_a_credential(n)}
    saved_home = os.environ.get("HOME")
    empty_home = tempfile.TemporaryDirectory(prefix="s75-nohome-")
    os.environ["HOME"] = empty_home.name

    def disarm():
        for owner, name, original in undo:
            setattr(owner, name, original)
        # a test may have set its own fake credential; drop those too
        for n in [n for n in os.environ if _looks_like_a_credential(n)]:
            os.environ.pop(n, None)
        os.environ.update(saved_env)
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        empty_home.cleanup()
    return disarm
