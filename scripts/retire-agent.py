#!/usr/bin/env python3
"""Retire ONE named agent on an operator's request (ORDER-RETIRED-AGENTS R2).

    retire-agent.py --agent <id> [--root ROOT] [--force]
    retire-agent.py --agent <id> [--root ROOT] --undo
    retire-agent.py --agent <id> [--root ROOT] [--force] --cleanup-stubs
    retire-agent.py --dedupe-agents-retired [--root ROOT] [--agent <id>]

Operator-invoked only. The updater and the converter never call this file:
fleet code must never retire a custom agent by itself (Trevor's agents are
custom; the converter's own retire phase stays the converter's).

What a retire does, in one step so the gateway never sees a half-retired
agent (the Dec 10-11 lesson: an id listed anywhere the gateway reads --
openclaw.json, .bak, .last-good, deletion-journal rows (phase /
cleanup_completed) -- makes the gateway refuse to start):

1. refuse (rc3, nothing changed) when the agent has a channel binding or an
   enabled cron job, unless --force;
2. with --force (or when clean): export its cron jobs (plus the
   enabled flag as found) into the archive, remove them from the cron store,
   remove its bindings and its agents.entries row from openclaw.json and
   both restorable twins, clear its deletion-journal row, then rename
   agents/<id>/ to agents-retired/<id>/. Nothing is deleted anywhere.
3. write agents-retired/<id>/retire-receipt.json saying what was removed or
   moved where, and print the one undo line.

Gateway drop (P2C, MAC-RETIRE-CHECK-20261213 sec 3): the running gateway
still knowns a retired id recreates an empty stub store in agents/<id>/.
So a retire first asks the gateway itself to forget the agent --
``openclaw gateway call agents.delete`` with ``{"agentId": id,
"deleteFiles": false}`` (the converter's ``gateway_delete`` pattern in
core-company-convert.py; the ``openclaw agents delete`` subcommand is
never used because it sends deleteFiles:true) -- and poll-confirms the
id is gone from ``agents list``. Order here is refuse-checks, then the
gateway drop, then the config scrub, then the folder move, then the stub
sweep. The converter folds the other way (bindings/jobs move, gateway
delete, journal finish, backup scrub, folder archive) because it must
move live work to a head before the id may vanish; this operator retire
moves no work, so dropping first is what stops the stub recreation, and
the config scrub after the drop matches the converter's own proof that
the entry is gone from the roster (``_fold_one``). Failures between the
drop and the folder move leave the gateway-forgotten agent restorable by
config + folder (undo re-adds both; the gateway re-registers from
config on its next reload/restart -- printed on every undo).

If the gateway is unreachable the retire refuses rc2 with nothing
changed. ``--force`` overrides that one check loudly: it proceeds,
prints a restart instruction, and records ``gatewayDrop: "skipped-force"``
in the receipt -- under ``--force`` the operator, not the tool, owns the
restart that proves no stub comes back.

Stub sweep: after a confirmed drop (or under ``--force``), an
``agents/<id>/`` folder that is still present is removed ONLY when its
agent store proves empty: ``memory_chunks`` and ``sources`` row counts
are both 0 (the facts probe the verdict used; a missing ``sources``
table reads as 0, a missing ``memory_chunks`` table refuses unless the
folder holds no database at all). A non-empty store refuses rc2 and the
folder stays. ``--cleanup-stubs`` runs the same drop+sweep for an
already-retired id (receipt-driven): no config entry, no folder move --
the originals in agents-retired/ are never touched.

--undo is the exact reverse: folder back, entry + bindings back, cron jobs
back with their exported enabled state, journal row back when it existed,
then a printed note that the gateway must re-register the agent (config
reload/restart, or ``openclaw agents add``); it never calls the gateway.

--cleanup-stubs is receipt-driven and one-way by design: it drops the id
from the gateway (same unreachable/--force rules) and removes only a
proven-empty stub. It refuses rc2 when there is no retire receipt or the
stub store is non-empty.

Copy-era duplicates (agents/<id>/ left beside agents-retired/<id>/ by the
old copy-instead-of-move bug) merge per file by mtime: the newest content
wins at the canonical agents-retired/ copy, source-only files move in,
dest-only files stay, and the source tree is removed only after every kept
file hash-verifies against its winner. Deduping runs as part of a retire
for that id (and as the whole job when the agent is already retired), or
for every pair at once with --dedupe-agents-retired. The receipt gains a
dedupe section listing what was kept newer, what moved in, and conflicts.

Root resolution (K1/K3 pin chain, same as update-skills.sh): --root, else
OPENCLAW_ROOT, else OC_ROOT, else OC_CONFIG, else /data/.openclaw when it
exists, else $HOME/.openclaw.

Cron store: the state DB (cron_jobs.job_json under the box root, canonical
candidate order) is the store; a config-file cron.jobs list is honoured when
no DB store exists, and is edited in the same step. When both exist the DB
wins and the config list is left alone (the gateway's own store is the DB).

Exit codes: 0 done, 2 refused (unknown / already-retired / not-retired /
unreadable / gateway unreachable without --force / non-empty stub),
3 blocked by a binding or an enabled cron job, 4 failed
mid-retire (receipt + journal left consistent; rerun --undo to reverse what
landed). A partial DB edit is reversed before rc4 is returned. The gateway
drop is the one step with no local reverse (the gateway forgets the id at
our request); undo restores config + folder and prints the re-register note.
landed; a failed dedupe leaves the source tree intact). A partial DB edit
is reversed before rc4 is returned. A dedupe sweep returns 4 when any
pair failed to merge.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RECEIPT_NAME = "retire-receipt.json"
EXPORT_NAME = "cron-jobs-export.json"
DB_CANDIDATES = ("state/openclaw.sqlite", "state.sqlite", "data/openclaw.sqlite",
                 "data/state.sqlite", "openclaw.sqlite")
# Live state-DB shape (read-only from a real box, 2026-12-13): the journal
# has NO status column -- in-flight means cleanup_completed=0 / phase set.
# Column lists are intersected with PRAGMA table_info at runtime, so a box
# without `phase` (or an older journal) still reads and restores whole rows.
JOURNAL_COLS = ("agent_id", "operation_id", "agent_dir", "workspace_dir",
                "sessions_dir", "database_paths_json", "cleanup_paths_json",
                "created_at", "cleanup_completed", "delete_files", "phase")
AGENT_DB_RELS = ("agent/openclaw-agent.sqlite", "openclaw-agent.sqlite")
# ponytail: env knobs mirror the converter's OC_CONVERT_* names so an
# operator who already tuned the converter tunes both with one env.
def _env_seconds(name, default, floor=0.05):
    try:
        return max(float(os.environ.get(name) or default), floor)
    except (TypeError, ValueError):
        return float(default)


GW_DELETE_TIMEOUT = _env_seconds("OC_CONVERT_DELETE_TIMEOUT", 120)
GW_POLL_SECONDS = _env_seconds("OC_CONVERT_DELETE_POLL_SECONDS", 60)
GW_POLL_INTERVAL = _env_seconds("OC_CONVERT_DELETE_POLL_INTERVAL", 2)
GW_WAIT_SECONDS = _env_seconds("OC_CONVERT_GATEWAY_WAIT_SECONDS", 300)
GW_WAIT_INTERVAL = _env_seconds("OC_CONVERT_GATEWAY_WAIT_INTERVAL", 5)
CRON_READ_COLS = ("store_key", "job_id", "job_json", "agent_id", "sort_order")
CRON_INSERT_COLS = ("store_key", "job_id", "name", "enabled", "agent_id",
                    "payload_kind", "job_json", "sort_order", "updated_at")


def resolve_root(explicit):
    if explicit:
        return Path(explicit).expanduser().resolve()
    for name in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return Path(value).expanduser().resolve()
    if Path("/data/.openclaw").is_dir():
        return Path("/data/.openclaw")
    return (Path.home() / ".openclaw").resolve()


def load_json(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("not a JSON object: %s" % path)
    return value


def write_json(path, value):
    """Atomic tmp+rename write keeping the file's indent and permissions."""
    path = Path(path)
    try:
        indent, mode = _indent_of(path.read_bytes()), path.stat().st_mode & 0o7777
    except OSError:
        indent, mode = 2, 0o600
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=indent, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _indent_of(raw):
    for line in raw.splitlines()[1:]:
        stripped = line.lstrip(b" ")
        if stripped != line:
            return len(line) - len(stripped)
        if line.strip():
            return 0
    return 2


def entries_of(cfg):
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    ent = agents.get("entries")
    return ent if isinstance(ent, dict) else {}


def entry_of(cfg, agent_id):
    for key, row in entries_of(cfg).items():
        if key.lower() == agent_id.lower() and isinstance(row, dict):
            return key, row
    for row in (cfg.get("agents") or {}).get("list") or []:
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            return str(row.get("id")), row
    return None, None


def drop_entry(cfg, agent_id):
    ent = entries_of(cfg)
    for key in list(ent):
        if key.lower() == agent_id.lower():
            del ent[key]
            return True
    lst = (cfg.get("agents") or {}).get("list")
    for i, row in enumerate(lst or []):
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            del lst[i]
            return True
    return False


def put_entry(cfg, agent_id, entry, was_list):
    if was_list:
        lst = cfg["agents"].setdefault("list", [])
        row = {"id": agent_id}
        row.update(entry)
        lst.append(row)
        return
    agents = cfg.setdefault("agents", {})
    ent = agents.get("entries")
    if not isinstance(ent, dict):
        ent = agents["entries"] = {}
    ent[agent_id] = dict(entry)


def job_agent(job):
    for key in ("agent", "agentId"):
        if job.get(key):
            return str(job[key])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    return str(payload.get("agent") or payload.get("agentId") or "")


def job_key(job):
    return str(job.get("id") or job.get("uuid") or job.get("name") or "")


def job_enabled(job):
    return job.get("enabled") is True


def db_path(root):
    for rel in DB_CANDIDATES:
        cand = Path(root) / rel
        if cand.is_file() and cand.stat().st_size:
            return cand
    return None


def _table_cols(con, table):
    return [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]


def _present(cols, needed):
    return [c for c in needed if c in cols]


def read_db(root):
    """(db, cron_rows, journal_rows) or (None, [], []) when no store exists.

    Rows are dicts keyed by the REAL columns present (cron: store_key,
    job_id, job_json, agent_id, sort_order; journal: the live journal
    columns). The old code selected a `status` column the live table never
    had and crashed before writing anything.
    """
    db = db_path(root)
    if db is None:
        return None, [], []
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        cron, journal = [], []
        if "cron_jobs" in tables:
            cols = _present(_table_cols(con, "cron_jobs"), CRON_READ_COLS)
            if "job_id" in cols and "job_json" in cols:
                sql = "SELECT %s FROM cron_jobs" % ", ".join(cols)
                if "sort_order" in cols:
                    sql += " ORDER BY sort_order"
                cron = [dict(zip(cols, r)) for r in con.execute(sql).fetchall()]
        if "agent_deletion_journal" in tables:
            cols = _present(_table_cols(con, "agent_deletion_journal"), JOURNAL_COLS)
            if "agent_id" in cols:
                sql = "SELECT %s FROM agent_deletion_journal" % ", ".join(cols)
                journal = [dict(zip(cols, r)) for r in con.execute(sql).fetchall()]
    finally:
        con.close()
    return db, cron, journal


def _cron_insert_sql(cols):
    return "INSERT INTO cron_jobs (%s) VALUES (%s)" % (
        ", ".join(cols), ", ".join("?" * len(cols)))


def _cron_row_values(con, row, fallback=None):
    """(cols, values) for one full cron row dict, real-cols intersected."""
    present = _table_cols(con, "cron_jobs")
    cols = [c for c in CRON_INSERT_COLS if c in present]
    if "job_id" not in cols or "job_json" not in cols:
        raise ValueError("cron_jobs lacks job_id/job_json; refusing to guess")
    vals = []
    for col in cols:
        val = row.get(col) if isinstance(row, dict) else None
        if val is None and fallback is not None:
            val = fallback.get(col)
        if val is None:
            if col == "store_key":
                val = "main"
            elif col == "name":
                val = str(row.get("job_id") or "job")
            elif col == "enabled":
                val = 1
            elif col == "payload_kind":
                val = "command"
            elif col == "updated_at":
                val = int(time.time() * 1000)
            elif col == "sort_order":
                val = 0
            else:
                val = ""
        vals.append(val)
    return cols, tuple(vals)


def _journal_insert_values(con, row):
    """(cols, values) for one whole journal row dict (undo restore)."""
    present = _table_cols(con, "agent_deletion_journal")
    cols = [c for c in JOURNAL_COLS if c in present and c in row]
    if "agent_id" not in cols:
        raise ValueError("journal row without agent_id: %r" % (row,))
    if "created_at" in present and "created_at" not in cols:
        cols.append("created_at")
    vals = []
    for col in cols:
        val = row.get(col)
        if val is None and col == "created_at":
            val = int(time.time() * 1000)
        vals.append(val)
    return cols, tuple(vals)


def db_apply(root, cron_delete=(), cron_insert=(), journal_delete=(), journal_insert=()):
    """One transaction: delete/insert cron + journal rows. Raises on failure.

    cron_delete / cron_insert rows are full row dicts (or bare job ids,
    deleted via the store_key from the matching stored row). journal
    mirrors the converter's _journal_clear: delete WHERE
    lower(agent_id)=?; inserts carry whole real-schema rows.
    """
    db = db_path(root)
    if db is None:
        raise ValueError("state DB missing")
    con = sqlite3.connect(str(db))
    try:
        con.execute("BEGIN IMMEDIATE")
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "cron_jobs" in tables:
            for item in cron_delete:
                if isinstance(item, dict) and item.get("store_key") is not None:
                    con.execute("DELETE FROM cron_jobs WHERE store_key=? AND job_id=?",
                                (item["store_key"], item.get("job_id")))
                elif isinstance(item, dict):
                    con.execute("DELETE FROM cron_jobs WHERE job_id=?", (item.get("job_id"),))
                else:
                    con.execute("DELETE FROM cron_jobs WHERE job_id=?", (item,))
            for row in cron_insert:
                if isinstance(row, dict):
                    cols, vals = _cron_row_values(con, row)
                    con.execute(_cron_insert_sql(cols), vals)
                else:  # legacy 4-tuple (job_id, job_json, agent_id, sort_order)
                    cols, vals = _cron_row_values(con, {
                        "job_id": row[0], "job_json": row[1],
                        "agent_id": row[2], "sort_order": row[3]})
                    con.execute(_cron_insert_sql(cols), vals)
        if "agent_deletion_journal" in tables:
            for agent_id in journal_delete:
                con.execute("DELETE FROM agent_deletion_journal WHERE lower(agent_id)=lower(?)",
                            (agent_id,))
            for row in journal_insert:
                if isinstance(row, dict):
                    cols, vals = _journal_insert_values(con, row)
                else:  # legacy (agent_id, second) receipt rows: agent_id only
                    cols, vals = ["agent_id"], (row[0],)
                    if "agent_dir" in _table_cols(con, "agent_deletion_journal"):
                        aid = str(row[0])
                        cols += ["agent_dir", "workspace_dir", "sessions_dir", "created_at"]
                        vals += ("", "", "", int(time.time() * 1000))
                con.execute("INSERT INTO agent_deletion_journal (%s) VALUES (%s)"
                            % (", ".join(cols), ", ".join("?" * len(cols))), vals)
        con.commit()
    except Exception:
        try:
            con.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        con.close()


def config_files(root):
    base = Path(root) / "openclaw.json"
    return [base, Path(str(base) + ".bak"), Path(str(base) + ".last-good")]


def scrub_configs(root, agent_id):
    """Drop the entry + bindings from every restorable config copy.

    Returns (file_results, entry, bindings, was_list) for the LIVE config;
    twins are scrubbed the same way and their own removed rows recorded.
    Copies that do not parse are left alone and reported, never guessed.
    All writes are tmp+rename; a failure raises and the caller reverses.
    """
    results, live_entry, live_bindings, was_list = [], None, [], False
    for path in config_files(root):
        if not path.is_file():
            results.append({"file": path.name, "status": "absent"})
            continue
        try:
            cfg = load_json(path)
        except (OSError, ValueError) as exc:
            results.append({"file": path.name, "status": "unparsable: %s" % exc})
            continue
        key, entry = entry_of(cfg, agent_id)
        bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else []
        mine = [json.loads(json.dumps(b)) for b in bindings
                if isinstance(b, dict) and str(b.get("agentId") or "").lower() == agent_id.lower()]
        is_list_entry = key is not None and key not in entries_of(cfg)
        removed = drop_entry(cfg, agent_id)
        if mine:
            cfg["bindings"] = [b for b in bindings if not (
                isinstance(b, dict) and str(b.get("agentId") or "").lower() == agent_id.lower())]
        if removed or mine:
            write_json(path, cfg)
        results.append({"file": path.name, "status": "scrubbed" if (removed or mine) else "clean",
                        "entryRemoved": bool(removed), "bindingsRemoved": len(mine)})
        if path.name == "openclaw.json":
            live_entry, live_bindings = entry, mine
            was_list = bool(is_list_entry and entry is not None)
    return results, live_entry, live_bindings, was_list


def _insert_at(mapping, index, key, value):
    items = list(mapping.items())
    if index is None or index < 0 or index >= len(items):
        mapping[key] = value
        return
    items.insert(index, (key, value))
    mapping.clear()
    mapping.update(items)


def restore_configs(root, agent_id, entry, bindings, was_list, positions=None):
    for path in config_files(root):
        if not path.is_file():
            continue
        try:
            cfg = load_json(path)
        except (OSError, ValueError):
            continue
        _, existing = entry_of(cfg, agent_id)
        changed = False
        if existing is None and isinstance(entry, dict):
            if was_list:
                put_entry(cfg, agent_id, entry, True)
            else:
                agents = cfg.setdefault("agents", {})
                ent = agents.get("entries")
                if not isinstance(ent, dict):
                    ent = agents["entries"] = {}
                _insert_at(ent, (positions or {}).get("entryIndex"), agent_id, dict(entry))
            changed = True
        if bindings:
            current = cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else []
            present = {json.dumps(b, sort_keys=True) for b in current if isinstance(b, dict)}
            placed = []
            for binding in bindings:
                if json.dumps(binding, sort_keys=True) not in present:
                    placed.append(json.loads(json.dumps(binding)))
                    present.add(json.dumps(binding, sort_keys=True))
            for binding in reversed(placed):
                current.append(binding)
            for rec in sorted((positions or {}).get("bindings") or [],
                              key=lambda r: r.get("index", 0), reverse=True):
                binding = rec.get("binding") if isinstance(rec, dict) else None
                idx = rec.get("index") if isinstance(rec, dict) else None
                if isinstance(binding, dict) and isinstance(idx, int) and 0 <= idx <= len(current):
                    bumped = current.pop()
                    current.insert(idx, bumped)
            cfg["bindings"] = current
            changed = True
        if changed:
            write_json(path, cfg)


def _gw_run(args, timeout=120, env=None):
    """(rc, text) like the converter's _run: stdout clean, stderr tail on
    failure, the CLI retry notice dropped. rc127 on spawn/timeout."""
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    out = (proc.stdout or b"").decode(errors="replace")
    err = (proc.stderr or b"").decode(errors="replace")
    err = "\n".join(line for line in err.splitlines()
                    if not line.startswith("openclaw: Retrying with"))
    if err and (proc.returncode != 0 or not out):
        return proc.returncode, (out + err) if out else err
    return proc.returncode, out


def _gw_agents(exe, env=None):
    """{id: row} from ``agents list --json``, or None when unreadable."""
    code, out = _gw_run([exe, "agents", "list", "--json"], timeout=30, env=env)
    if code != 0:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    rows = data.get("agents") if isinstance(data, dict) else data
    if isinstance(rows, dict):
        return {str(k): v for k, v in rows.items() if isinstance(v, dict)}
    if not isinstance(rows, list):
        return None
    found = {}
    for row in rows:
        if isinstance(row, dict):
            aid = str(row.get("id") or row.get("agentId") or "")
            if aid:
                found[aid] = row
        elif isinstance(row, str) and row:
            found[row] = {}
    return found


def gateway_drop(root, agent_id):
    """Forget one agent in the running gateway, files kept (P2C).

    Same client/path as the converter's gateway_delete: ``gateway call
    agents.delete`` with deleteFiles:false, then poll ``agents list``
    until the id is gone or the poll budget ends. Returns
    (status, detail) with status in {"dropped", "absent", "unreachable"}:
    "absent" when the gateway never listed the id (already forgotten --
    the goal state, nothing to drop). The CLI env names the box root so a
    Docker /data box resolves its own gateway (converter _cron_env).
    """
    exe = shutil.which("openclaw")
    if not exe:
        return "unreachable", "openclaw-unavailable"
    env = dict(os.environ)
    env.setdefault("OPENCLAW_STATE_DIR", str(root))
    cfg_path = Path(root) / "openclaw.json"
    if cfg_path.is_file():
        env.setdefault("OPENCLAW_CONFIG_PATH", str(cfg_path))
    env.setdefault("OPENCLAW_HOME", str(Path(root).parent))
    agents = _gw_agents(exe, env)
    if agents is None:
        # One bounded readability wait, then honest unreachable.
        deadline = time.monotonic() + GW_WAIT_SECONDS
        while agents is None and time.monotonic() < deadline:
            time.sleep(min(GW_WAIT_INTERVAL, max(deadline - time.monotonic(), 0.0)))
            agents = _gw_agents(exe, env)
        if agents is None:
            return "unreachable", "gateway list unreadable after %ds wait" % int(GW_WAIT_SECONDS)
    if agent_id not in agents:
        return "absent", "%s not on the gateway list" % agent_id
    code, out = _gw_run([exe, "gateway", "call", "agents.delete", "--params",
                         json.dumps({"agentId": agent_id, "deleteFiles": False})],
                        timeout=GW_DELETE_TIMEOUT, env=env)
    if code == 0:
        return "dropped", (out or "agents.delete")[-300:]
    detail = (out or "agents.delete")[-300:]
    # A timed-out call may still have landed server-side (converter
    # lesson): poll the list for the id to prove it either way.
    deadline = time.monotonic() + GW_POLL_SECONDS
    last = "still on the gateway list; last error: %s" % detail
    while True:
        agents = _gw_agents(exe, env)
        if agents is not None:
            if agent_id not in agents:
                return "dropped", "delete confirmed by agents list after %s" % detail
            last = "still on the gateway list; last error: %s" % detail
        else:
            last = "gateway list unreadable; last error: %s" % detail
        if time.monotonic() >= deadline:
            return "unreachable", last
        time.sleep(min(GW_POLL_INTERVAL, max(deadline - time.monotonic(), 0.0)))


def agent_db_path(folder):
    for rel in AGENT_DB_RELS:
        cand = Path(folder) / rel
        if cand.is_file():
            return cand
    return None


def stub_counts(folder):
    """(memory_chunks, sources) row counts for a stub folder, or None.

    The verdict's facts probe: a recreated stub reads 0/0 (schema rows
    and empty search tables only) where the retired original reads
    hundreds. A missing ``sources`` table reads 0; a missing
    ``memory_chunks`` table makes the verdict unknown (None) -- only a
    folder with no database at all proves empty by this probe.
    """
    db = agent_db_path(folder)
    if db is None:
        return (0, 0)
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    except sqlite3.Error:
        return None
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "memory_chunks" not in tables:
            return None
        chunks = con.execute("SELECT count(*) FROM memory_chunks").fetchone()[0]
        sources = 0
        if "sources" in tables:
            sources = con.execute("SELECT count(*) FROM sources").fetchone()[0]
        return (int(chunks), int(sources))
    except sqlite3.Error:
        return None
    finally:
        con.close()


def sweep_stub(root, agent_id):
    """Remove a proven-empty agents/<id>/ stub. Returns (status, detail).

    status: "gone" (was absent), "removed", "nonempty" (refused; folder
    stays), "unknown" (no readable verdict; folder stays).
    """
    folder = Path(root) / "agents" / agent_id
    if not folder.exists():
        return "gone", "no stub folder"
    counts = stub_counts(folder)
    if counts is None:
        return "unknown", "stub store unreadable; folder kept: %s" % folder
    if counts != (0, 0):
        return "nonempty", ("stub store is NOT empty (memory_chunks=%d, sources=%d);"
                            " folder kept: %s" % (counts[0], counts[1], folder))
    shutil.rmtree(folder)
    return "removed", "empty stub removed (memory_chunks=0, sources=0): %s" % folder


def cfg_cron_jobs(cfg):
    raw = cfg.get("cron")
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw
    return jobs if isinstance(jobs, list) else []


def collect(root, agent_id):
    """Everything the retire decision needs, read before anything moves."""
    cfg_path = Path(root) / "openclaw.json"
    cfg = load_json(cfg_path)
    _, entry = entry_of(cfg, agent_id)
    was_list = entry is not None and not any(
        k.lower() == agent_id.lower() for k in entries_of(cfg))
    bindings = [b for b in (cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else [])
                if isinstance(b, dict)
                and str(b.get("agentId") or "").lower() == agent_id.lower()]
    db, cron_rows, journal_rows = read_db(root)
    db_jobs = []
    if db is not None and cron_rows:
        for row in cron_rows:
            try:
                job = json.loads(row.get("job_json") or "")
            except ValueError:
                continue
            if isinstance(job, dict) and job_agent(job).lower() == agent_id.lower():
                db_jobs.append({"row": row, "job": job})
    cfg_jobs = []
    if db is None:
        for job in cfg_cron_jobs(cfg):
            if isinstance(job, dict) and job_agent(job).lower() == agent_id.lower():
                cfg_jobs.append(job)
    journal_mine = [r for r in journal_rows
                    if str(r.get("agent_id") or "").lower() == agent_id.lower()]
    entry_index = next((i for i, k in enumerate(entries_of(cfg))
                        if k.lower() == agent_id.lower()), None)
    binding_rows = [b for b in (cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else [])]
    binding_positions = [{"index": i, "binding": binding_rows[i]} for i, b in enumerate(binding_rows)
                         if isinstance(b, dict)
                         and str(b.get("agentId") or "").lower() == agent_id.lower()]
    positions = {"entryIndex": entry_index, "bindings": binding_positions}
    return {"cfg": cfg, "entry": entry, "was_list": was_list, "positions": positions, "bindings": bindings,
            "db": db, "db_jobs": db_jobs, "cfg_jobs": cfg_jobs,
            "journal": journal_mine}


def cleanup_stubs(root, agent_id, force):
    """Drop-if-needed + proven-empty stub sweep for an already-retired id."""
    root = Path(root)
    archived = root / "agents-retired" / agent_id
    receipt_path = archived / RECEIPT_NAME
    if not receipt_path.is_file():
        print("retire-agent: refused: %s is not retired (no %s); nothing to clean"
              % (agent_id, receipt_path))
        return 2
    try:
        receipt = load_json(receipt_path)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable receipt: %s" % exc)
        return 2
    status, detail = gateway_drop(root, agent_id)
    drop_record = {"status": status, "detail": detail, "forced": bool(force)}
    if status == "unreachable" and not force:
        print("retire-agent: refused (rc2): gateway unreachable (%s);"
              " nothing changed. Rerun with --force to clean the stub anyway,"
              " then restart the gateway and re-run to prove no stub returns."
              % detail)
        return 2
    if status == "unreachable":
        drop_record["status"] = "skipped-force"
        print("retire-agent: WARNING --force: gateway drop skipped (%s)."
              " Restart the gateway after this cleanup and re-run"
              " --cleanup-stubs to prove 0 stubs come back." % detail)
    sweep_status, sweep_detail = sweep_stub(root, agent_id)
    receipt["gatewayDropCleanup"] = drop_record
    receipt["stubCleanup"] = {"status": sweep_status, "detail": sweep_detail}
    try:
        write_json(receipt_path, receipt)
    except OSError as exc:
        print("retire-agent: failed (rc4): stub cleanup done (%s) but receipt"
              " write failed: %s" % (sweep_detail, exc))
        return 4
    if sweep_status in ("nonempty", "unknown"):
        print("retire-agent: refused (rc2): %s; nothing removed" % sweep_detail)
        return 2
    print("stub-cleaned: %s (gateway: %s; stub: %s)"
          % (agent_id, drop_record["status"], sweep_detail))
    return 0
def _file_sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_files(base):
    """Relative posix paths of regular files (and symlinks) under base."""
    base = Path(base)
    found = {}
    for path in sorted(base.rglob("*")):
        if path.is_symlink() or path.is_file():
            found[path.relative_to(base).as_posix()] = path
    return found


def dedupe_pair(root, agent_id):
    """Merge agents/<id>/ into agents-retired/<id>/, newest file wins.

    Returns a receipt section dict. Raises OSError/ValueError on any
    hash mismatch; the caller must then leave the source tree intact.
    The source tree is removed only after every winner hash-verifies at
    the destination. Retire artifacts (receipt/export/db backup) at the
    destination are never touched; a same-named source file always loses.
    """
    src = Path(root) / "agents" / agent_id
    dest = Path(root) / "agents-retired" / agent_id
    if not src.is_dir() or not dest.is_dir():
        raise ValueError("dedupe needs both %s and %s as folders" % (src, dest))
    keep_names = {RECEIPT_NAME, EXPORT_NAME}
    try:
        receipt_names = {RECEIPT_NAME, EXPORT_NAME, (load_json(dest / RECEIPT_NAME).get("cronDbBackup") or "")}
    except (OSError, ValueError):
        receipt_names = keep_names
    src_files = _tree_files(src)
    dest_files = _tree_files(dest)
    section = {"agentId": agent_id, "keptNewerFromSource": [],
               "keptNewerFromDest": [], "movedIn": [], "identical": [],
               "sourceRemoved": False}
    winners = {}  # rel -> sha256 expected at dest after the merge
    for rel in sorted(set(src_files) | set(dest_files)):
        if "/" not in rel and rel in receipt_names:
            winners[rel] = _file_sha(dest_files[rel])
            continue
        in_src, in_dest = rel in src_files, rel in dest_files
        if in_src and in_dest:
            s_path, d_path = src_files[rel], dest_files[rel]
            s_sha, d_sha = _file_sha(s_path), _file_sha(d_path)
            if s_sha == d_sha:
                section["identical"].append(rel)
                winners[rel] = s_sha
                continue
            s_newer = s_path.lstat().st_mtime >= d_path.lstat().st_mtime
            section["keptNewerFromSource" if s_newer else "keptNewerFromDest"].append(rel)
            winner = s_path if s_newer else d_path
            winners[rel] = s_sha if s_newer else d_sha
            if s_newer:
                os.rename(s_path, d_path)  # same-fs move; replaces loser
                if _file_sha(d_path) != winners[rel]:
                    raise ValueError("kept file hash mismatch after move: %s" % rel)
        elif in_src:
            s_path, d_path = src_files[rel], dest / rel
            d_path.parent.mkdir(parents=True, exist_ok=True)
            section["movedIn"].append(rel)
            winners[rel] = _file_sha(s_path)
            os.rename(s_path, d_path)
            if _file_sha(d_path) != winners[rel]:
                raise ValueError("moved file hash mismatch: %s" % rel)
        else:
            section["keptNewerFromDest"].append(rel)
            winners[rel] = _file_sha(dest_files[rel])
    for rel, sha in sorted(winners.items()):
        dest_path = dest / rel
        if not dest_path.is_file() and not dest_path.is_symlink():
            raise ValueError("dest file missing after merge: %s" % rel)
        if _file_sha(dest_path) != sha:
            raise ValueError("dest hash mismatch after merge: %s" % rel)
    shutil.rmtree(src)
    if src.exists():
        raise OSError("source tree still present after merge: %s" % src)
    section["sourceRemoved"] = True
    return section


def dedupe_sweep(root, only_agent=None):
    """--dedupe-agents-retired: merge every duplicate pair (or one id).

    Receipts: an existing receipt gains a dedupe section (previous sections
    kept); a pair with no receipt gets one recording only the dedupe.
    Returns 0 when every named pair merged, 4 when any failed.
    """
    root = Path(root)
    retired_root = root / "agents-retired"
    if only_agent:
        ids = [only_agent]
    elif retired_root.is_dir():
        ids = sorted(p.name for p in retired_root.iterdir() if p.is_dir())
    else:
        ids = []
    failures = 0
    for agent_id in ids:
        src = root / "agents" / agent_id
        dest = retired_root / agent_id
        if not src.is_dir():
            print("dedupe: %s: no duplicate (agents/%s absent)" % (agent_id, agent_id))
            continue
        if not dest.is_dir():
            print("dedupe: %s: no agents-retired/%s; nothing to merge into" % (agent_id, agent_id))
            failures += 1
            continue
        try:
            section = dedupe_pair(root, agent_id)
        except (OSError, ValueError) as exc:
            failures += 1
            print("dedupe: %s: FAILED (source left intact): %s" % (agent_id, exc))
            continue
        receipt_path = dest / RECEIPT_NAME
        try:
            receipt = load_json(receipt_path) if receipt_path.is_file() else {
                "agentId": agent_id, "root": str(root), "dedupeOnly": True}
        except (OSError, ValueError):
            receipt = {"agentId": agent_id, "root": str(root), "dedupeOnly": True}
        receipt["dedupe"] = section
        write_json(receipt_path, receipt)
        print("deduped: %s (kept newer from source: %d; from dest: %d; moved in: %d; identical: %d; source removed: %s)"
              % (agent_id, len(section["keptNewerFromSource"]), len(section["keptNewerFromDest"]),
                 len(section["movedIn"]), len(section["identical"]), section["sourceRemoved"]))
    return 4 if failures else 0


def _valid_agent_id(agent_id):
    return bool(agent_id) and "/" not in agent_id and "\\" not in agent_id and agent_id not in (".", "..")


def retire(root, agent_id, force):
    root = Path(root)
    archived = root / "agents-retired" / agent_id
    folder = root / "agents" / agent_id
    if archived.is_dir() and folder.is_dir():
        # Copy-era duplicate: merge newest-wins, record in the receipt.
        try:
            section = dedupe_pair(root, agent_id)
        except (OSError, ValueError) as exc:
            print("retire-agent: dedupe failed (source left intact): %s" % exc)
            return 4
        receipt_path = archived / RECEIPT_NAME
        try:
            receipt = load_json(receipt_path) if receipt_path.is_file() else {
                "agentId": agent_id, "root": str(root), "dedupeOnly": True}
        except (OSError, ValueError):
            receipt = {"agentId": agent_id, "root": str(root), "dedupeOnly": True}
        receipt["dedupe"] = section
        write_json(receipt_path, receipt)
        print("deduped: %s (source removed; receipt updated)" % agent_id)
        return 0
    if archived.is_dir():
        print("retire-agent: refused: %s already retired (%s); undo first"
              " (python3 retire-agent.py --agent %s --root %s --undo)"
              % (agent_id, archived, agent_id, root))
        return 2
    if not (root / "openclaw.json").is_file():
        print("retire-agent: refused: no openclaw.json under %s" % root)
        return 2
    try:
        snap = collect(root, agent_id)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable config: %s" % exc)
        return 2
    if not isinstance(snap["entry"], dict):
        print("retire-agent: refused: agent %s is not in agents.entries" % agent_id)
        return 2
    owned = [j["job"] for j in snap["db_jobs"]] + list(snap["cfg_jobs"])
    blockers = []
    if snap["bindings"]:
        blockers.append("%d channel binding(s)" % len(snap["bindings"]))
    enabled = [j for j in owned if job_enabled(j)]
    if enabled:
        blockers.append("%d enabled cron job(s): %s"
                        % (len(enabled), ", ".join(job_key(j) or "?" for j in enabled)))
    if blockers and not force:
        print("retire-agent: refused (rc3): %s has %s; nothing changed."
              " Rerun with --force to retire anyway." % (agent_id, "; ".join(blockers)))
        return 3
    if archived.exists():
        print("retire-agent: refused: %s exists but is not a folder" % archived)
        return 2
    # Gateway drop BEFORE any config/folder change (P2C): a gateway that
    # still knows the id recreates an empty stub after the move. Unreachable
    # refuses rc2 with nothing changed; --force proceeds loudly (above).
    drop_status, drop_detail = gateway_drop(root, agent_id)
    gateway_drop_record = {"status": drop_status, "detail": drop_detail,
                           "forced": bool(force)}
    if drop_status == "unreachable" and not force:
        print("retire-agent: refused (rc2): gateway unreachable (%s);"
              " nothing changed. Retry when the gateway is up, or rerun"
              " with --force to retire anyway (restart the gateway after"
              " and re-run --cleanup-stubs to prove no stub returns)."
              % drop_detail)
        return 2
    if drop_status == "unreachable":
        gateway_drop_record["status"] = "skipped-force"
        print("retire-agent: WARNING --force: gateway drop skipped (%s)."
              " Nothing was dropped; restart the gateway after this retire"
              " and re-run --cleanup-stubs to prove 0 stubs come back."
              % drop_detail)
    (root / "agents-retired").mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".retire-%s-" % agent_id, dir=str(root / "agents-retired")))
    db_backup = None
    db_done = False
    try:
        exported = []
        order_by_key = {job_key(j["job"]): (j["row"].get("sort_order") if isinstance(j["row"], dict) else None)
                        for j in snap["db_jobs"]}
        for job in owned:
            kept = json.loads(json.dumps(job))
            exported.append({"job": kept, "enabledAsFound": job_enabled(job),
                             "sortOrder": order_by_key.get(job_key(job)),
                             "id": job_key(job), "name": str(job.get("name") or job_key(job))})
        write_json(staging / EXPORT_NAME, {"agentId": agent_id, "jobs": exported})
        if snap["db"] is not None:
            src = Path(snap["db"])
            db_backup = staging / ("state-db-backup" + src.suffix)
            shutil.copy2(src, db_backup)
            db_apply(root, cron_delete=[j["row"] for j in snap["db_jobs"]],
                     journal_delete=[agent_id])
            db_done = True
        else:
            db_backup = staging / "openclaw.json.backup"
            shutil.copy2(root / "openclaw.json", db_backup)
            cfg = load_json(root / "openclaw.json")
            before = [j for j in cfg_cron_jobs(cfg)
                      if not (isinstance(j, dict)
                              and job_agent(j).lower() == agent_id.lower())]
            raw = cfg.get("cron")
            if isinstance(raw, dict):
                raw["jobs"] = before
            elif isinstance(raw, list):
                cfg["cron"] = before
            write_json(root / "openclaw.json", cfg)
            db_done = True
        file_results, live_entry, _, was_list = scrub_configs(root, agent_id)
        if not isinstance(live_entry, dict):
            raise ValueError("live entry vanished mid-retire: %s" % agent_id)
        moved_from = None
        dedupe_section = None
        if folder.is_dir() and archived.is_dir():
            # Destination appeared after the early check: newest-wins merge.
            # ponytail: failure here reversed by _reverse_partial (rc4).
            dedupe_section = dedupe_pair(root, agent_id)
            moved_from = str(folder)
            for name in (EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        elif folder.is_dir():
            os.rename(folder, archived)  # move, same fs; never copytree
            if folder.exists() or not archived.is_dir():
                raise OSError("folder move failed: %s -> %s still present" % (folder, archived))
            moved_from = str(folder)
            for name in (EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        else:
            archived.mkdir(parents=True)
            for name in (EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        receipt = {
            "agentId": agent_id,
            "root": str(root),
            "entry": live_entry,
            "entryWasList": was_list,
            "bindingsRemoved": [json.loads(json.dumps(b)) for b in snap["bindings"]],
            "positions": snap.get("positions"),
            "cronJobsExported": [{"id": e["id"], "name": e["name"],
                                  "enabledAsFound": e["enabledAsFound"]} for e in exported],
            "cronExportFile": EXPORT_NAME,
            "cronStore": ("state-db:%s" % snap["db"]) if snap["db"] is not None else "config:cron.jobs",
            "cronDbBackup": db_backup.name if db_backup else None,
            "journalRowsRemoved": [dict(r) if isinstance(r, dict) else list(r)
                                   for r in snap["journal"]],
            "configFiles": file_results,
            "folderFrom": moved_from,
            "folderTo": str(archived) if moved_from else None,
            "dedupe": dedupe_section,
            "forced": bool(force),
            "gatewayDrop": gateway_drop_record,
        }
        # Stub sweep (P2C): a gateway that raced the move may have recreated
        # agents/<id>/. Remove it only when the store proves empty; a
        # non-empty store was never a stub this retire may delete, so it is
        # recorded and left for --cleanup-stubs instead of failing rc4 here
        # (the retire itself already landed safely in agents-retired/).
        stub_status, stub_detail = sweep_stub(root, agent_id)
        receipt["stubSweep"] = {"status": stub_status, "detail": stub_detail}
        write_json(archived / RECEIPT_NAME, receipt)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _reverse_partial(root, agent_id, db_done, db_backup, staging)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        print("retire-agent: failed (rc4): %s; partial work reversed where safe" % exc)
        return 4
    print("retired: %s (folder: %s; cron exported: %d; bindings removed: %d;"
          " gateway drop: %s; stub: %s)"
          % (agent_id, receipt["folderTo"] or "none", len(exported),
             len(snap["bindings"]), gateway_drop_record["status"],
             receipt["stubSweep"]["status"]))
    if gateway_drop_record["status"] == "skipped-force":
        print("next: restart the gateway, then prove no stub returns:"
              " python3 retire-agent.py --agent %s --root %s --cleanup-stubs --force"
              % (agent_id, root))
    print("python3 retire-agent.py --agent %s --root %s --undo" % (agent_id, root))
    return 0


def _reverse_partial(root, agent_id, db_done, db_backup, staging):
    # ponytail: folder rename is the last step and never reached on failure
    # before it; a failure after the rename leaves folder + receipt to undo.
    try:
        archived = Path(root) / "agents-retired" / agent_id
        if (archived / RECEIPT_NAME).is_file():
            return
        receipt_entry = None
        export_path = staging / EXPORT_NAME
        if db_done and export_path.is_file():
            exported = load_json(export_path).get("jobs") or []
            db, cron_rows, _ = read_db(root)
            if db is not None:
                jobs = [e["job"] for e in exported if isinstance(e, dict) and "job" in e]
                rows = [{"job_id": job_key(j), "job_json": json.dumps(j),
                         "agent_id": agent_id, "sort_order": 0} for j in jobs]
                db_apply(root, cron_insert=rows)
            else:
                cfg = load_json(Path(root) / "openclaw.json")
                raw = cfg.get("cron")
                jobs = (raw.get("jobs") if isinstance(raw, dict) else raw) or []
                have = {job_key(j) for j in jobs if isinstance(j, dict)}
                for e in exported:
                    job = e.get("job") if isinstance(e, dict) else None
                    if isinstance(job, dict) and job_key(job) not in have:
                        jobs.append(job)
                if isinstance(raw, dict):
                    raw["jobs"] = jobs
                elif isinstance(raw, list):
                    cfg["cron"] = jobs
                write_json(Path(root) / "openclaw.json", cfg)
        if db_backup is not None and Path(db_backup).is_file() and Path(db_backup).name != "openclaw.json.backup":
            shutil.copy2(db_backup, db_path(root) or (Path(root) / "openclaw.sqlite"))
    except Exception:  # noqa: BLE001 - best-effort reverse; rc4 already reported
        pass


def undo(root, agent_id):
    root = Path(root)
    archived = root / "agents-retired" / agent_id
    receipt_path = archived / RECEIPT_NAME
    folder = root / "agents" / agent_id
    if not receipt_path.is_file():
        print("retire-agent: refused: %s is not retired (no %s)" % (agent_id, receipt_path))
        return 2
    if folder.exists():
        print("retire-agent: refused: %s already exists; nothing changed" % folder)
        return 2
    try:
        receipt = load_json(receipt_path)
        exported = load_json(archived / EXPORT_NAME).get("jobs") or []
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable receipt/export: %s" % exc)
        return 2
    # Cron back first (enabled state as exported), then configs, then folder.
    try:
        db, cron_rows, _ = read_db(root)
        if db is not None:
            have = {r.get("job_id") for r in cron_rows}
            rows = []
            top = max([r.get("sort_order") or 0 for r in cron_rows], default=-1)
            for e in exported:
                job = e.get("job") if isinstance(e, dict) else None
                if isinstance(job, dict) and job_key(job) and job_key(job) not in have:
                    saved = e.get("sortOrder") if isinstance(e, dict) else None
                    row = {"store_key": "main", "job_id": job_key(job),
                           "job_json": json.dumps(job), "agent_id": agent_id,
                           "name": str(job.get("name") or job_key(job)),
                           "enabled": 1 if job_enabled(job) else 0,
                           "payload_kind": "command",
                           "sort_order": saved if isinstance(saved, int) else None,
                           "updated_at": int(time.time() * 1000)}
                    if row["sort_order"] is None:
                        top += 1
                        row["sort_order"] = top
                    rows.append(row)
            journal_back = [r for r in receipt.get("journalRowsRemoved") or []]
            db_apply(root, cron_insert=rows, journal_insert=journal_back)
        else:
            cfg = load_json(root / "openclaw.json")
            raw = cfg.get("cron")
            jobs = (raw.get("jobs") if isinstance(raw, dict) else raw)
            if isinstance(jobs, list):
                have = {job_key(j) for j in jobs if isinstance(j, dict)}
                for e in exported:
                    job = e.get("job") if isinstance(e, dict) else None
                    if isinstance(job, dict) and job_key(job) not in have:
                        jobs.append(job)
                if isinstance(raw, dict):
                    raw["jobs"] = jobs
                else:
                    cfg["cron"] = jobs
                write_json(root / "openclaw.json", cfg)
        restore_configs(root, agent_id, receipt.get("entry"),
                        receipt.get("bindingsRemoved") or [],
                        bool(receipt.get("entryWasList")),
                        receipt.get("positions"))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print("retire-agent: failed (rc4): undo stopped: %s" % exc)
        return 4
    # Folder back: archived/agent contents move home; retire artifacts stay
    # archived under agents-retired/<id>/ as artifacts, never in agents/<id>/.
    try:
        folder.mkdir(parents=True, exist_ok=True)
        keep = {RECEIPT_NAME, EXPORT_NAME, receipt.get("cronDbBackup") or ""}
        for child in sorted(archived.iterdir()):
            if child.name in keep:
                continue
            shutil.move(str(child), str(folder / child.name))
    except OSError as exc:
        print("retire-agent: failed (rc4): folder restore stopped: %s" % exc)
        return 4
    print("restored: %s (folder: %s; cron restored: %d; bindings restored: %d)"
          % (agent_id, folder, len(exported), len(receipt.get("bindingsRemoved") or [])))
    if isinstance(receipt.get("gatewayDrop"), dict):
        print("note: the gateway was asked to forget %s at retire time; config +"
              " folder are back, but the gateway re-registers from config on"
              " its next reload/restart (or run: openclaw agents add --agent %s)"
              % (agent_id, agent_id))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Retire one named agent (operator-invoked only).")
    parser.add_argument("--agent", default=None, help="agent id exactly as in agents.entries (omit only with --dedupe-agents-retired sweep)")
    parser.add_argument("--root", default=None, help="box root (default: K1/K3 pin chain)")
    parser.add_argument("--force", action="store_true",
                        help="retire despite a channel binding / enabled cron job")
    parser.add_argument("--undo", action="store_true", help="reverse a previous retire")
    parser.add_argument("--cleanup-stubs", action="store_true",
                        help="for an already-retired id: drop it from the gateway"
                             " (if needed) and remove a proven-empty agents/<id>/ stub")
    parser.add_argument("--dedupe-agents-retired", action="store_true",
                        help="merge copy-era duplicates (newest file wins) for --agent, or every pair without it")
    args = parser.parse_args(argv)
    root = resolve_root(args.root)
    agent_id = (args.agent or "").strip()
    if args.dedupe_agents_retired:
        if args.undo or args.force:
            print("retire-agent: --undo/--force have no meaning with --dedupe-agents-retired; ignored")
        if agent_id and not _valid_agent_id(agent_id):
            print("retire-agent: refused: bad --agent value")
            return 2
        return dedupe_sweep(root, agent_id or None)
    if not _valid_agent_id(agent_id):
        print("retire-agent: refused: bad --agent value")
        return 2
    if args.undo:
        if args.force:
            print("retire-agent: --force has no meaning with --undo; ignored")
        if args.cleanup_stubs:
            print("retire-agent: --cleanup-stubs has no meaning with --undo; ignored")
        return undo(root, agent_id)
    if args.cleanup_stubs:
        return cleanup_stubs(root, agent_id, args.force)
    return retire(root, agent_id, args.force)


if __name__ == "__main__":
    sys.exit(main())
