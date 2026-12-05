#!/usr/bin/env python3
"""BATCH-5 member A (999 twin): factory reads a WAL store it cannot write.

Both stores are WAL mode. A reader whose directory it cannot write cannot
attach the -wal/-shm sidecars, and `mode=ro` then raises "unable to open
database file" -- `next` reported a healthy run as state-unreadable. The
reader now falls back to a private temp copy; the run's own files are never
written.

The fixture keeps the -wal frames on purpose: a WAL db whose sidecars are
merely deleted opens fine on this SQLite and would prove nothing.

stdlib only, no spend.

Run from the skill root: python3 scripts/core/intake_preflight/test_wal_ro_b5.py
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
import importlib
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

F = importlib.import_module("intake_preflight.factory")
SS = importlib.import_module("state_store")

FAILS = []


def check(name, got, want):
    if got == want:
        print("ok %s" % name)
    else:
        print("FAIL %s: got %r want %r" % (name, got, want))
        FAILS.append(name)


def main():
    FAILS.clear()
    tmp = tempfile.mkdtemp(prefix="b5-wal-")
    run = Path(tmp) / "run"
    (run / "control").mkdir(parents=True)
    db = run / "control" / "state.sqlite3"
    with SS.Store(db) as st:
        st.init_run("run-wal", list(F._stages()))
        st.transition("run-wal", "research", "READY", "w1")

    # The public next entrypoint needs the real confirmed intake as well as
    # a readable database. Keep this run's existing identity and READY row.
    from test_production_process import confirmed_run
    confirmed_id = confirmed_run(run)
    assert confirmed_id == "run-wal"

    # seal the store: frames in -wal, no -shm, directory not writable
    con = sqlite3.connect(str(db))
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("UPDATE stages SET state='READY' WHERE stage='research'")
    con.commit()
    sealed = Path(tmp) / "sealed"
    (sealed / "control").mkdir(parents=True)
    # Carry the actual confirmation, answers and model bindings into the
    # read-only copy; leave SQLite sidecars to the deliberate WAL fixture.
    for source in run.rglob("*"):
        if source.is_file() and not source.name.startswith("state.sqlite3"):
            target = sealed / source.relative_to(run)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    for suf in ("", "-wal"):
        src = Path(str(db) + suf)
        if src.exists():
            shutil.copy2(str(src), str(sealed / "control" / "state.sqlite3") + suf)
    con.close()
    # ONB core writes the step-gate seal under <run>/control/gates (U-A14).
    # Point that directory at a writable target so the condition under test
    # stays exact: the DATABASE directory is unwritable and SQLite cannot
    # attach -wal/-shm, while the gate has somewhere legal to write.
    gates_target = Path(tmp) / "gates-writable"
    gates_target.mkdir()
    (sealed / "control" / "gates").symlink_to(gates_target)
    sdb = sealed / "control" / "state.sqlite3"
    os.chmod(sealed / "control", 0o555)
    try:
        # Root ignores directory mode bits (CAP_DAC_OVERRIDE), so chmod 0o555
        # cannot reproduce CANTOPEN as root. Guard the uid-dependent fixture
        # control and assertions rather than fail on a wall root walks through;
        # the fallback itself is proven wherever this runs as a normal user.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            print("SKIP: unwritable-dir WAL fixture needs a non-root uid "
                  "(root bypasses chmod; not a false pass)")
        else:
            try:
                sqlite3.connect("file:%s?mode=ro" % sdb, uri=True,
                                timeout=5).execute(
                    "PRAGMA schema_version").fetchone()
                raise AssertionError("fixture does not reproduce the failure")
            except sqlite3.Error:
                pass                    # control: the raw open really fails

            check("1: the fallback reads the store",
                  F._ro_connect(sdb).execute(
                      "SELECT state FROM stages WHERE stage='research'"
                  ).fetchone(), ("READY",))

            with F._ro_connect(sdb) as reader:
                try:
                    reader.execute("UPDATE stages SET state='DONE' WHERE stage='research'")
                except sqlite3.OperationalError as exc:
                    assert exc.sqlite_errorcode & 0xff == sqlite3.SQLITE_READONLY, str(exc)
                else:
                    raise AssertionError("read-only fallback allowed a database write")

            env = F.cmd_next(type("A", (), {"run_dir": str(sealed),
                                            "method": None, "run_id": "run-wal"})())
            check("2: next is not state-unreadable",
                  env["reason_code"] == "state-unreadable", False)
            check("3: next answers the real next stage",
                  env.get("data", {}).get("stage") or env.get("stage"), "research")
    finally:
        os.chmod(sealed / "control", 0o755)

    print()
    if FAILS:
        print("%d FAILED: %s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("ALL PASS")
    return 0


def test_unwritable_wal_store_reads_without_allowing_writes():
    assert main() == 0, FAILS


if __name__ == "__main__":
    sys.exit(main())
