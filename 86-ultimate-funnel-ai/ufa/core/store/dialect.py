"""The one file in the engine that names a database. The lines that differ by database live here and
nowhere else: opening the connection and its pragmas, starting the writing transaction, the lock that
keeps one writer for each client, creating the tables, checking whether a table exists, and the form of a
parameter. Phase one runs these tests on SQLite only; the Postgres branch of each function is proven in
phase two."""
from __future__ import annotations

import sqlite3

DDL = (
    """CREATE TABLE IF NOT EXISTS store_meta (
        meta_key TEXT PRIMARY KEY,
        meta_value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS records (
        client_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        record_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        run_id TEXT,
        text TEXT NOT NULL,
        PRIMARY KEY (client_id, kind, record_id, revision))""",
    "CREATE INDEX IF NOT EXISTS records_by_kind ON records (client_id, kind, seq)",
    """CREATE TABLE IF NOT EXISTS commands (
        client_id TEXT NOT NULL,
        request_key TEXT NOT NULL,
        seq INTEGER NOT NULL,
        run_id TEXT NOT NULL,
        digest TEXT NOT NULL,
        command_text TEXT NOT NULL,
        result_state TEXT,
        result_text TEXT,
        PRIMARY KEY (client_id, request_key))""",
    """CREATE TABLE IF NOT EXISTS events (
        client_id TEXT NOT NULL,
        event_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        seq INTEGER NOT NULL,
        given_text TEXT NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (client_id, event_id))""",
    """CREATE TABLE IF NOT EXISTS outbox (
        client_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        event_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        sent_at TEXT,
        PRIMARY KEY (client_id, seq))""",
    """CREATE TABLE IF NOT EXISTS jobs (
        client_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        request_key TEXT NOT NULL,
        run_id TEXT NOT NULL,
        doer TEXT NOT NULL,
        state TEXT NOT NULL,
        runner TEXT,
        claimed_until TEXT,
        seq INTEGER NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (client_id, job_id),
        UNIQUE (client_id, request_key))""",
    """CREATE TABLE IF NOT EXISTS leases (
        client_id TEXT NOT NULL,
        name TEXT NOT NULL,
        holder TEXT NOT NULL,
        epoch INTEGER NOT NULL,
        until TEXT NOT NULL,
        PRIMARY KEY (client_id, name))""",
)

# The one connection set-up function is the only place a pragma is run.
CONNECT_PRAGMAS = (
    "PRAGMA foreign_keys = ON",
    "PRAGMA journal_mode = WAL",
    "PRAGMA busy_timeout = 30000",
)

HAS_TABLE = "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?"

BEGIN_WRITE = "BEGIN IMMEDIATE"
COMMIT = "COMMIT"
ROLLBACK = "ROLLBACK"


def connect(path):
    """A new connection to the store kept at `path`, set up for writing; the file is made when missing."""
    conn = sqlite3.connect(path, isolation_level=None, timeout=30)
    conn.row_factory = sqlite3.Row
    for statement in CONNECT_PRAGMAS:
        conn.execute(statement)
    return conn


class StoreConnector:
    """The `store_connector` interface (F01): opens the database at the path the host names."""

    def connect(self, path):
        return connect(path)


def adapt(sql, values=()):
    """The one helper: statements are written with `?`; here they are turned into this database's own
    parameter form. SQLite takes `?` as it stands. Postgres's branch belongs in this function in phase two."""
    return sql, tuple(values)


def has_table(conn, name):
    return conn.execute(HAS_TABLE, (name,)).fetchone()[0] > 0


def create_tables(conn):
    for statement in DDL:
        conn.execute(statement)


def begin_write(conn):
    """Start the one writing transaction."""
    conn.execute(BEGIN_WRITE)


def lock_client(conn, client_id):
    """Keep one writer at a time for each client. SQLite's BEGIN IMMEDIATE already holds the database's
    one write lock, so there is nothing more to take here. Postgres takes an advisory lock for this client
    in this function when phase two runs the store's tests on it."""
    return None


def commit(conn):
    conn.execute(COMMIT)


def rollback(conn):
    conn.execute(ROLLBACK)
