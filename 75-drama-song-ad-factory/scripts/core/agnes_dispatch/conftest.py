"""Agnes dispatch tests: no real network, no real key (autouse guard).

Every test here must run on a box that HAS a real Agnes key. Two things keep it
honest:

* any real ``socket`` connect fails the test at once (loopback and unix
  sockets stay allowed; they never leave the machine), so a test that forgets
  to hand the door a fake transport cannot reach ``apihub.agnes-ai.com``;
* the key lookup cannot find a real key: the two Agnes environment variables
  are removed and ``HOME`` points at an empty folder, so ``API docs.md`` is not
  found either.

``python3 test_agnes_dispatch.py`` (the script-style run) arms the same guard
through ``arm()``.
"""
import ipaddress
import os
import socket
import tempfile

try:
    import pytest
except ImportError:          # a script-style run has no pytest
    pytest = None

_KEY_ENV = ("AGNES_AI_API_KEY", "AGNES_API_KEY")


def _classes():
    """The real Python socket class(es): hygiene hooks may rebind socket.socket."""
    found = {socket.socket}
    for cls in socket.SocketType.__subclasses__():
        if cls.__module__ == "socket" and cls.__name__ == "socket":
            found.add(cls)
    return [c for c in found if isinstance(c, type)]


def _is_local(address):
    if isinstance(address, (str, bytes)):          # AF_UNIX path
        return True
    try:
        host = address[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        return host in ("localhost", "") or ipaddress.ip_address(
            host.split("%")[0]).is_loopback
    except (TypeError, IndexError, ValueError):
        return False


def _refuse(original):
    def guarded(self, address, *args, **kwargs):
        if _is_local(address):
            return original(self, address, *args, **kwargs)
        raise AssertionError("a real network connect to %r was attempted; the "
                             "Agnes tests must use a fake transport"
                             % (address[0] if isinstance(address, tuple)
                                else address,))
    return guarded


def arm():
    """Install the guard; -> an undo function. Safe to call twice."""
    undo = []
    for cls in _classes():
        for name in ("connect", "connect_ex"):
            original = getattr(cls, name)
            if getattr(original, "_agnes_guard", False):
                continue
            wrapper = _refuse(original)
            wrapper._agnes_guard = True
            setattr(cls, name, wrapper)
            undo.append((cls, name, original))
    saved_env = {n: os.environ.pop(n) for n in _KEY_ENV if n in os.environ}
    saved_home = os.environ.get("HOME")
    empty_home = tempfile.TemporaryDirectory(prefix="agnes-nohome-")
    os.environ["HOME"] = empty_home.name

    def disarm():
        for cls, name, original in undo:
            setattr(cls, name, original)
        os.environ.update(saved_env)
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        empty_home.cleanup()
    return disarm


if pytest is not None:
    @pytest.fixture(autouse=True)
    def no_real_network_and_no_real_key():
        disarm = arm()
        try:
            yield
        finally:
            disarm()
