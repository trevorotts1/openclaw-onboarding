"""The one fixture for the F04 test folder (F04-A9). Every connection to a store is made here through
the store's own connector, and the one environment value UFA_STORE_TEST_DB chooses the database:
`sqlite`, the box's store, is the only one built in phase one."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import stand_ins  # noqa: E402
from ufa.core.store import StoreConnector  # noqa: E402

DATABASE = os.environ.get("UFA_STORE_TEST_DB", "sqlite")


def new_path():
    """A path for a new store, inside this test run's own scratch folder."""
    if DATABASE != "sqlite":
        raise RuntimeError(f"UFA_STORE_TEST_DB={DATABASE!r}: phase one runs the store tests on sqlite")
    folder = tempfile.mkdtemp(prefix="ufa-store-")
    return str(Path(folder) / "store.db")


def connect(path=None):
    """A new connection to the store at `path`, or to a new store when no path is given."""
    return StoreConnector().connect(path or new_path())


def connection(path=None):
    """A zero-argument function a test host's store_connection() calls."""
    return lambda: connect(path)


def connector():
    return StoreConnector()


def host(view="up", path=None):
    """A stand-in host whose store connection comes from this one fixture."""
    found = stand_ins.OpenClawHostStandIn(".", view=view)
    found.connect = connection(path)
    return found
