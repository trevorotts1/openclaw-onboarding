"""Skill 75 whole-tree pytest hygiene: one process-wide monkeypatch, undone.

`scripts/conftest.py` (TESTHYG-75) already rebinds the skill's MODULES per test
file. It sits under `scripts/`, so it governs that subtree only -- the sibling
`shared-bridge/checks/` suites never get its hooks. That is enough for modules
and not enough for `socket.socket`.

Several suites mock the network by rebinding the class at import:
`scripts/core/spoken_share_card_docs/test_share_card_docs.py`,
`scripts/core/choice_card/stl_voice_guard/test_stl_voice_guard.py` and
`scripts/core/smp/initial_questions/test_initial_questions.py` all do
`socket.socket = _NoNetwork` and never put it back. `scripts/` collects before
`shared-bridge/`, so in ONE pytest process every later suite -- including the
ones whose own stub server listens on 127.0.0.1 -- dies on
"network call during a mocked test". Solo `python3 <test>.py` runs never see it.

So: snapshot `socket.socket` where each file leaves it, restore the real class
before the next file is imported, and re-apply a file's own value before its
first test. Each guard stays armed for its own suite, exactly as a solo run
does, and leaks nowhere else. Same shape as the module snapshot in
`scripts/conftest.py`, at the level that can see both trees.

Module hygiene also lives here (moved from scripts/conftest.py, TESTHYG-75):
before pytest collects each test FILE every skill-tree module imported so far
is dropped, and the modules a file imported are put back before its first
test. Rooted HERE, it covers `scripts/`, `shared-bridge/`, `tests/` and
`package/` alike, so a one-process run over the whole tree no longer lets one
directory's `sys.modules` entries (a package `character_library`, a
`loud_failure`) leak into the next. Each file still binds its own modules
exactly as a solo `python3 <test>.py` run does. A run that names only
`scripts/` never loads this file, so scripts/conftest.py installs the same
hooks through `install_module_hygiene`.
"""
import importlib.util
import os
import socket
import sys

import pytest

_REAL_SOCKET = socket.socket   # before any test file rebinds it
_SOCKETS = {}                  # test file nodeid -> socket.socket it installed
_ACTIVE = [None]               # the test file whose socket is currently installed


def pytest_collectstart(collector):
    if not isinstance(collector, pytest.Module):
        return
    socket.socket = _REAL_SOCKET


def pytest_collectreport(report):
    nodeid = report.nodeid
    if nodeid.endswith(".py") and "::" not in nodeid:
        _SOCKETS[nodeid] = socket.socket


def pytest_runtest_setup(item):
    nodeid = item.nodeid.split("::", 1)[0]
    if _ACTIVE[0] == nodeid:
        return
    socket.socket = _SOCKETS.get(nodeid, _REAL_SOCKET)
    _ACTIVE[0] = nodeid


ROOT = os.path.dirname(os.path.abspath(__file__)) + os.sep   # the SKILL root
_MOD_KEEP = frozenset(sys.modules) | {"conftest", "sys", "os"}
_MOD_SNAPSHOTS = {}          # test file nodeid -> {module name: module} it imported
_MOD_ACTIVE = [None]         # the test file whose modules are currently installed


def _skill_modules():
    found = {}
    for name in list(sys.modules):
        if name in _MOD_KEEP or name.startswith("conftest"):
            continue
        mod = sys.modules.get(name)
        # Read __file__ from the module's OWN dict, never through getattr: a
        # stub module can define a module-level __getattr__ (PEP 562) that
        # answers EVERY missing name, so getattr(mod, "__file__") hands back a
        # lambda instead of a path. The fake `song_choices.overlap` in
        # core/song_choices/test_song_choices_c11_regions.py does exactly that,
        # and one-process runs then died in os.path.abspath on every later
        # test's setup. Only a real path can be inside ROOT; anything else is
        # not a skill module.
        f = getattr(mod, "__dict__", {}).get("__file__")
        if not isinstance(f, (str, os.PathLike)):
            continue
        try:
            if os.path.abspath(f).startswith(ROOT):
                found[name] = mod
        except (OSError, ValueError):
            pass
    return found


def _modules_collectstart(collector):
    if not isinstance(collector, pytest.Module):
        return
    for name in _skill_modules():
        del sys.modules[name]


def _modules_collectreport(report):
    nodeid = report.nodeid
    if nodeid.endswith(".py") and "::" not in nodeid:
        _MOD_SNAPSHOTS[nodeid] = _skill_modules()


def _modules_runtest_setup(item):
    nodeid = item.nodeid.split("::", 1)[0]
    if _MOD_ACTIVE[0] == nodeid or nodeid not in _MOD_SNAPSHOTS:
        return
    for name in _skill_modules():
        del sys.modules[name]
    sys.modules.update(_MOD_SNAPSHOTS[nodeid])
    _MOD_ACTIVE[0] = nodeid


class _ModuleHygiene:
    """The module snapshot/restore hooks, registered once per pytest run."""

    pytest_collectstart = staticmethod(_modules_collectstart)
    pytest_collectreport = staticmethod(_modules_collectreport)
    pytest_runtest_setup = staticmethod(_modules_runtest_setup)


HYGIENE_PLUGIN = "s75-module-hygiene"


def install_module_hygiene(config):
    """Register the module hooks once. Called from this file's own
    pytest_configure (whole-tree and multi-directory runs) and from
    scripts/conftest.py (a `pytest <skill>/scripts` run, where pytest's
    conftest cut-off sits at scripts/ and never loads this file)."""
    if not config.pluginmanager.has_plugin(HYGIENE_PLUGIN):
        config.pluginmanager.register(_ModuleHygiene(), HYGIENE_PLUGIN)


def pytest_configure(config):
    install_module_hygiene(config)


def _load_isolation():
    """tests/s75_isolation.py by file path (never through sys.modules, which the
    module hygiene above empties between test files)."""
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location(
        "s75_isolation_root", os.path.join(here, "tests", "s75_isolation.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ISOLATION = _load_isolation()


@pytest.fixture(autouse=True)
def s75_isolation_guard():
    """Every test in the tree: no real network, no real key, an empty HOME
    (what CI's HOME=$(mktemp -d) already gives). See tests/s75_isolation.py."""
    disarm = _ISOLATION.arm()
    try:
        yield
    finally:
        disarm()
