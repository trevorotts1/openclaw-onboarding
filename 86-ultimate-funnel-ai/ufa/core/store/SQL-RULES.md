# SQL rules for the store

Every statement in `queries.py` and every table definition in `dialect.py` keeps these rules, so the same
store code and the same tests can run on the box's SQLite store (phase one) and on the cloud app's
database (phase two). `tests/F04/test_sql_rules.py` reads every statement in the store and fails on a
forbidden word, and fails on any database word outside `dialect.py`.

1. **Ids are made in code, as text.** No `AUTOINCREMENT`, no `SERIAL`, no `rowid`. Insertion order is a
   `seq` integer that the store computes inside the writing transaction (`MAX(seq) + 1` for that client).
2. **Times are UTC text in one format**, `2026-12-22T14:30:00Z`, made by `records.time_text`. Never
   `CURRENT_TIMESTAMP`, `NOW()`, `datetime()` or `strftime`.
3. **Structured values are JSON text**, made by `records.encode` and read by `records.decode`. No
   database JSON functions or operators.
4. **"Insert or update" is written with `ON CONFLICT`**: `INSERT ... ON CONFLICT (...) DO UPDATE SET ...`
   or `DO NOTHING`. Never `INSERT OR REPLACE`, `INSERT OR IGNORE` or `OR REPLACE`.
5. **No `PRAGMA` outside the one connection set-up function**, `dialect.connect`.
6. **Parameters are written one way, `?`**, and turned into the database's own form by the one helper,
   `dialect.adapt`. No `%s`, no `:name`, no f-string or `%` formatting of values into SQL.
7. **The lines that differ by database are in `dialect.py` only**: opening the connection and its
   pragmas, starting the writing transaction, the lock that keeps one writer for each client, creating
   the tables, checking whether a table exists, and the parameter form. No other store file names a
   database, `BEGIN IMMEDIATE`, `sqlite_master` or `FOR UPDATE`.
8. **Every statement a store method runs is a module-level plain string**: in `queries.py`, or in
   `dialect.py` when it differs by database. No `RETURNING`, `VACUUM`, `ATTACH`, `ILIKE`, `::` casts or
   other words only one database knows.
9. **Names are lower-case snake_case**; keywords are upper case. One statement, one purpose.
10. **Every read and every write carries the client's id** in its `WHERE` clause or its row, so two
    clients' rows in one store never meet (`F04-A7`).
