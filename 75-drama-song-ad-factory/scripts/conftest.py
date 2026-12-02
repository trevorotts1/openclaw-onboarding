"""Skill 75 pytest collection hygiene (unit TESTHYG-75).

Every suite under this tree is script-style: `python3 <test>.py` with a
`sys.path.insert(0, HERE)` and a top-level import of its module by bare name
(`no_echo`, `catalog_calculator`, `weekly_step`, `lip_gate`...). Several
directories ship modules with the SAME top-level name (thin re-exports under
core/smp/), and some tests mutate their module at import (kie_dispatch's
forbid-real-runner patch). In one pytest process the first-imported copy wins
sys.modules, so later suites would silently judge the WRONG module -- exactly
the hiding the per-file CI loop masks.

Before pytest collects each test FILE this hook drops every skill-tree module
imported so far, so each suite binds its own sys.path / its own module file
exactly as a solo `python3 <test>.py` run does.

Two rules keep that from creating a SECOND copy of a module inside one suite:
  * only a file's own (Module) collector drops modules. Class/unittest
    collectors start AFTER the file was imported, and dropping then would
    orphan every module the file already bound.
  * pytest collects every file before running any, so by run time the modules
    a file imported are long gone from sys.modules. The ones it imported are
    snapshotted when its collection ends and put back before its first test,
    so a lazy `from pkg import mod` inside the code under test resolves to the
    SAME module object the test holds (assertRaises(mod.Error), patch.object
    (mod, ...) then act on the one real module, as in a solo run).

The hooks themselves now live in the skill-root conftest.py (so they cover
`shared-bridge/`, `tests/` and `package/` too). A run that names only
`scripts/` never loads that file, so this one installs the same hooks.
"""

import importlib.util
import os
import sys

import pytest


def pytest_configure(config):
    """Install the skill-root module hygiene when pytest did not load it."""
    name = "s75-module-hygiene"
    if config.pluginmanager.has_plugin(name):
        return
    root_conf = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "conftest.py")
    spec = importlib.util.spec_from_file_location("s75_root_conftest", root_conf)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["s75_root_conftest"] = mod
    spec.loader.exec_module(mod)
    mod.install_module_hygiene(config)


@pytest.fixture
def tmp():
    """The script-style suites (test_frame_text_f9.py) take a temp DIRECTORY
    path as their first argument; a plain `python3 <test>.py` run passes one
    from main(). Under pytest the name is read as a fixture request, so hand
    back a fresh empty directory path -- same contract, pytest-shaped."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="w75-tmp-") as d:
        yield d


def _load_isolation():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location(
        "s75_isolation_scripts", os.path.join(here, "tests", "s75_isolation.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ISOLATION = _load_isolation()


@pytest.fixture(autouse=True)
def s75_isolation_guard():
    """Same guard as the skill-root conftest, for a run that names only
    scripts/ (pytest never loads the root file then): no real network, no real
    key, an empty HOME. See ../tests/s75_isolation.py."""
    disarm = _ISOLATION.arm()
    try:
        yield
    finally:
        disarm()
