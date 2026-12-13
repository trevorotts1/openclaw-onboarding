#!/usr/bin/env python3
"""Retire ONE named agent on an operator's request (ORDER-RETIRED-AGENTS R2).

    retire-agent.py --agent <id> [--root ROOT] [--force]
    retire-agent.py --agent <id> [--root ROOT] --undo

Operator-invoked only. The updater and the converter never call this file:
fleet code must never retire a custom agent by itself (Trevor's agents are
custom; the converter's own retire phase stays the converter's).

What a retire does, in one step so the gateway never sees a half-retired
agent (the Dec 10-11 lesson: an id listed anywhere the gateway reads --
openclaw.json, .bak, .last-good, deletion-journal rows (phase /
cleanup_completed) -- makes the gateway refuse to start):

1. refuse (rc3, nothing changed) when the agent has a channel binding, a
   Telegram account bound to it, or an enabled cron job, unless --force;
2. with --force (or when clean): export its cron jobs (plus the
   enabled flag as found) into the archive, remove them from the cron store,
   remove its bindings and its agents.entries row from openclaw.json and
   both restorable twins, remove its Telegram account entry the same way,
   clear its deletion-journal row, then rename
   agents/<id>/ to agents-retired/<id>/. Nothing is deleted anywhere.
3. write agents-retired/<id>/retire-receipt.json saying what was removed or
   moved where, and print the one undo line.

Telegram account mapping (live shape, read-only 2026-12-13): accounts dict
key = accountId; a binding pins {agentId, match:{channel, accountId}};
account rows carry no agentId ({botToken, dmPolicy, allowFrom, ...}).
An account belongs to the retiring agent when ANY holds: (a) a binding of
the agent pins match.accountId == account key (never wildcard "*"),
(b) the account row's agentId/agent equals the agent id, or (c) the
account key itself equals the agent id (case-insensitive). Rule (c) alone
covers a box where the binding was already removed -- the canary7 miss.
An account named as channels.telegram.defaultAccount is never removed:
that retire refuses rc3 even with --force, so no dangling default pointer.

Token handling -- DECIDED, honest undo: receipt stores the removed entry
with botToken replaced by "REDACTED" (shape only). Token values are never
printed and never written to the receipt. Undo restores the entry shape;
operator must re-enter the real bot token. A gateway restart (existing
restart/updater flow) is required for the removal to stop the account
polling -- the retire command itself never restarts the gateway.

--undo is the exact reverse: folder back, entry + bindings back, Telegram
account entry shape back (token REDACTED, re-enter required), cron jobs
back with their exported enabled state, journal row back when it existed.

Root resolution (K1/K3 pin chain, same as update-skills.sh): --root, else
OPENCLAW_ROOT, else OC_ROOT, else OC_CONFIG, else /data/.openclaw when it
exists, else $HOME/.openclaw.

Cron store: the state DB (cron_jobs.job_json under the box root, canonical
candidate order) is the store; a config-file cron.jobs list is honoured when
no DB store exists, and is edited in the same step. When both exist the DB
wins and the config list is left alone (the gateway's own store is the DB).

Exit codes: 0 done, 2 refused (unknown / already-retired / not-retired /
unreadable), 3 blocked by a binding, a Telegram account, or an enabled
cron job (also the defaultAccount guard: an account that is the channel
default is refused rc3 even with --force), 4 failed
mid-retire (receipt + journal left consistent; rerun --undo to reverse what
landed). A partial DB edit is reversed before rc4 is returned.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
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


TOKEN_PLACEHOLDER = "REDACTED"


def telegram_accounts(cfg):
    channels = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
    tg = channels.get("telegram") if isinstance(channels.get("telegram"), dict) else {}
    accounts = tg.get("accounts") if isinstance(tg.get("accounts"), dict) else {}
    return tg, accounts


def telegram_account_names(cfg, agent_id):
    """Account keys bound to agent_id. Never '*' wildcard; never a guess."""
    _, accounts = telegram_accounts(cfg)
    if not accounts:
        return []
    own = set()
    for binding in cfg.get("bindings") or []:
        if not (isinstance(binding, dict)
                and str(binding.get("agentId") or "").lower() == agent_id.lower()):
            continue
        match = binding.get("match") if isinstance(binding.get("match"), dict) else {}
        account_id = str(match.get("accountId") or "")
        if account_id and account_id != "*":
            own.add(account_id.lower())
    names = []
    for name, row in accounts.items():
        lowered = str(name).lower()
        row_agent = ""
        if isinstance(row, dict):
            row_agent = str(row.get("agentId") or row.get("agent") or "").lower()
        if lowered in own or lowered == agent_id.lower() or row_agent == agent_id.lower():
            names.append(name)
    return names


def redact_telegram_entry(row):
    kept = json.loads(json.dumps(row)) if isinstance(row, dict) else {}
    if isinstance(kept, dict) and "botToken" in kept:
        kept["botToken"] = TOKEN_PLACEHOLDER
    return kept


def config_files(root):
    base = Path(root) / "openclaw.json"
    return [base, Path(str(base) + ".bak"), Path(str(base) + ".last-good")]


def scrub_configs(root, agent_id):
    """Drop entry + bindings + Telegram account(s) from every config copy.

    Returns (file_results, entry, bindings, was_list, live_accounts) for the
    LIVE config; twins are scrubbed the same way and their own removed rows
    recorded. live_accounts is receipt-shaped: botToken REDACTED, never the
    real value. Copies that do not parse are left alone and reported, never
    guessed. All writes are tmp+rename; a failure raises, caller reverses.
    """
    results, live_entry, live_bindings, was_list = [], None, [], False
    live_accounts = []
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
        # Resolve accounts BEFORE any mutation: rule (a) reads bindings.
        _, accounts_before = telegram_accounts(cfg)
        acct_names = telegram_account_names(cfg, agent_id)
        removed = drop_entry(cfg, agent_id)
        if mine:
            cfg["bindings"] = [b for b in bindings if not (
                isinstance(b, dict) and str(b.get("agentId") or "").lower() == agent_id.lower())]
        acct_rows = [{"account": n, "entry": redact_telegram_entry(accounts_before.get(n)),
                      "index": list(accounts_before).index(n)}
                     for n in acct_names if n in accounts_before]
        acct_removed = 0
        if acct_names:
            _, accounts_now = telegram_accounts(cfg)
            for name in acct_names:
                if name in accounts_now:
                    del accounts_now[name]
                    acct_removed += 1
        if removed or mine or acct_removed:
            write_json(path, cfg)
        results.append({"file": path.name,
                        "status": "scrubbed" if (removed or mine or acct_removed) else "clean",
                        "entryRemoved": bool(removed), "bindingsRemoved": len(mine),
                        "telegramAccountsRemoved": acct_removed})
        if path.name == "openclaw.json":
            live_entry, live_bindings = entry, mine
            live_accounts = acct_rows
            was_list = bool(is_list_entry and entry is not None)
    return results, live_entry, live_bindings, was_list, live_accounts


def _insert_at(mapping, index, key, value):
    items = list(mapping.items())
    if index is None or index < 0 or index >= len(items):
        mapping[key] = value
        return
    items.insert(index, (key, value))
    mapping.clear()
    mapping.update(items)


def restore_configs(root, agent_id, entry, bindings, was_list, positions=None,
                    telegram_accounts_removed=None):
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
        for rec in telegram_accounts_removed or []:
            if not isinstance(rec, dict):
                continue
            name, row = rec.get("account"), rec.get("entry")
            if not name or not isinstance(row, dict):
                continue
            channels = cfg.setdefault("channels", {})
            if not isinstance(channels, dict):
                continue
            tg = channels.get("telegram")
            if not isinstance(tg, dict):
                tg = channels["telegram"] = {}
            accounts = tg.get("accounts")
            if not isinstance(accounts, dict):
                accounts = tg["accounts"] = {}
            if name not in accounts:
                _insert_at(accounts, rec.get("index"), name,
                           json.loads(json.dumps(row)))
                changed = True
        if changed:
            write_json(path, cfg)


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
    tg, accounts = telegram_accounts(cfg)
    acct_names = telegram_account_names(cfg, agent_id)
    telegram_accounts_found = [
        {"account": n, "entry": redact_telegram_entry(accounts.get(n)),
         "index": list(accounts).index(n)}
        for n in acct_names if n in accounts]
    return {"cfg": cfg, "entry": entry, "was_list": was_list, "positions": positions, "bindings": bindings,
            "db": db, "db_jobs": db_jobs, "cfg_jobs": cfg_jobs,
            "journal": journal_mine,
            "telegramAccounts": telegram_accounts_found,
            "telegramDefaultAccount": tg.get("defaultAccount")}


def retire(root, agent_id, force):
    root = Path(root)
    archived = root / "agents-retired" / agent_id
    folder = root / "agents" / agent_id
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
    tg_found = snap.get("telegramAccounts") or []
    default_acct = snap.get("telegramDefaultAccount")
    default_hit = [r["account"] for r in tg_found
                   if default_acct and str(r["account"]).lower() == str(default_acct).lower()]
    if default_hit:
        print("retire-agent: refused (rc3): telegram account(s) %s is the channel"
              " defaultAccount; refusing even with --force (would leave a dangling"
              " default). Nothing changed. Point defaultAccount elsewhere first."
              % ", ".join(default_hit))
        return 3
    blockers = []
    if snap["bindings"]:
        blockers.append("%d channel binding(s)" % len(snap["bindings"]))
    if tg_found:
        blockers.append("%d telegram account(s): %s"
                        % (len(tg_found), ", ".join(r["account"] for r in tg_found)))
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
        file_results, live_entry, _, was_list, tg_removed = scrub_configs(root, agent_id)
        if not isinstance(live_entry, dict):
            raise ValueError("live entry vanished mid-retire: %s" % agent_id)
        moved_from = None
        if folder.is_dir():
            folder.rename(archived)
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
            "telegramAccountsRemoved": tg_removed,
            "telegramTokenNote": ("Removed Telegram account entries keep botToken"
                                  " REDACTED in this receipt (shape only). Undo restores"
                                  " the shape; operator must re-enter the real bot token."
                                  if tg_removed else None),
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
            "forced": bool(force),
        }
        write_json(archived / RECEIPT_NAME, receipt)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _reverse_partial(root, agent_id, db_done, db_backup, staging)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        print("retire-agent: failed (rc4): %s; partial work reversed where safe" % exc)
        return 4
    print("retired: %s (folder: %s; cron exported: %d; bindings removed: %d;"
          " telegram accounts removed: %d)"
          % (agent_id, receipt["folderTo"] or "none", len(exported),
             len(snap["bindings"]), len(tg_removed)))
    if tg_removed:
        print("note: telegram account removal takes effect on gateway restart;"
              " the existing restart/updater flow must restart the gateway --"
              " this command does not restart it, and the account keeps polling"
              " until then. Receipt stores botToken REDACTED; undo restores the"
              " entry shape, operator must re-enter the real bot token.")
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
                        receipt.get("positions"),
                        receipt.get("telegramAccountsRemoved") or [])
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
    print("restored: %s (folder: %s; cron restored: %d; bindings restored: %d;"
          " telegram accounts restored: %d)"
          % (agent_id, folder, len(exported), len(receipt.get("bindingsRemoved") or []),
             len(receipt.get("telegramAccountsRemoved") or [])))
    if receipt.get("telegramAccountsRemoved"):
        print("note: telegram account shape restored with botToken REDACTED;"
              " operator must re-enter the real bot token. Removal/restore takes"
              " effect on gateway restart via the existing restart flow.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Retire one named agent (operator-invoked only).")
    parser.add_argument("--agent", required=True, help="agent id exactly as in agents.entries")
    parser.add_argument("--root", default=None, help="box root (default: K1/K3 pin chain)")
    parser.add_argument("--force", action="store_true",
                        help="retire despite a channel binding, telegram account,"
                             " or enabled cron job")
    parser.add_argument("--undo", action="store_true", help="reverse a previous retire")
    args = parser.parse_args(argv)
    agent_id = (args.agent or "").strip()
    if not agent_id or "/" in agent_id or "\\" in agent_id or agent_id in (".", ".."):
        print("retire-agent: refused: bad --agent value")
        return 2
    root = resolve_root(args.root)
    if args.undo:
        if args.force:
            print("retire-agent: --force has no meaning with --undo; ignored")
        return undo(root, agent_id)
    return retire(root, agent_id, args.force)


if __name__ == "__main__":
    sys.exit(main())
