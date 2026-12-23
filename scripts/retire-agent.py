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
   enabled cron job, unless --force; refuse (rc3, even with --force) when a
   channel account serving this agent also serves a live agent (one named in
   agents.entries or in a legacy agents.list, U31), or when a removable
   account is its channel's defaultAccount (removal would leave a dangling
   default);
2. with --force (or when clean): export its cron jobs (plus the
   enabled flag as found) into the archive, remove them from the cron store,
   remove channel accounts serving only this agent (every channels.*
   accounts entry), remove its bindings and its agents.entries row from
   openclaw.json and both restorable twins, clear its deletion-journal row,
   then rename agents/<id>/ to agents-retired/<id>/. Nothing is deleted
   anywhere. Account removal lands before the entry drop. "retired" and exit 0
   are printed only when openclaw.json no longer names the agent.
3. write agents-retired/<id>/retire-receipt.json saying what was removed or
   moved where (channel-account rows token-redacted; full rows only in the
   archived channel-accounts export), and print the one undo line.

Gateway drop (P2C, MAC-RETIRE-CHECK-20261213 sec 3): the running gateway
still knows a retired id recreates an empty stub store in agents/<id>/.
So a retire first asks the gateway itself to forget the agent --
``openclaw gateway call agents.delete`` with ``{"agentId": id,
"deleteFiles": false}`` -- and poll-confirms the id is gone from
``agents list``. Order here is refuse-checks (incl. shared/defaultAccount
channel-account guards), then the gateway drop, then the config scrub
(entry + bindings + channel accounts), then the folder move, then the
stub sweep. If the gateway is unreachable the retire refuses rc2 with
nothing changed; ``--force`` overrides that one check loudly: it
proceeds, prints a restart instruction, and records
``gatewayDrop: "skipped-force"`` in the receipt.

Slow delete (U28): the CLI gives up on ``agents.delete`` after about 18s
while the gateway may need minutes. A reply that means "still being
processed" (shared-utils/gateway_delete_reply.py, the converter's list too)
is waited for up to 300s (OC_CONVERT_DELETE_POLL_SECONDS); a delete the
gateway refused keeps 60s. Still listed after that is PENDING, never
"unreachable": no scrub, no folder move, no undo, no second delete in that
run, exit 2. ``--force`` does not override a pending delete. Run the same
command again: once the agent is off the gateway list it finishes the retire
without a new delete; if the agent is still listed it sends at most one. A
channel account a live agent uses by then stays.
By then the gateway has taken the entry, the bindings, the allow-list
mentions and maybe the cron jobs out of its own stores, so everything the
retire and --undo need is saved BEFORE the delete is sent, in
agents-retired/.retire-pending-<id>.json (mode 0600: it holds full channel
account rows like the archived export; its content is never printed). It is
removed when the retire completes, or at once when the gateway refuses the
delete.

Stub sweep: after a confirmed drop (or under ``--force``), an
``agents/<id>/`` folder that is still present is removed ONLY when its
agent store proves empty. ``--cleanup-stubs`` runs the same drop+sweep
for an already-retired id (receipt-driven): no config entry, no folder
move -- the originals in agents-retired/ are never touched.

--undo is the exact reverse: folder back, entry + bindings + channel
accounts back (at their original positions), allow-list mentions the gateway
pruned back, cron jobs back as the exact rows exported, journal row back
when it existed, then a printed
note that the gateway must re-register the agent (config
reload/restart, or ``openclaw agents add``); it never calls the gateway.
openclaw.json, .bak and .last-good each get back what that file itself held.
Mentions inside other agents' legacy agents.list rows are put back by row id.
A file whose agents.list the gateway moved to agents.entries while deleting
(2026.8.35 does) keeps agents.entries: a roster in both shapes loses the list.
--cleanup-stubs is receipt-driven and one-way by design.

Retire after --undo (U30): --undo leaves its records in agents-retired/<id>/,
so that folder alone never means "retired". openclaw.json decides: an agent it
still names is retired in full, however often it was retired and restored; it is
never merged, deduped, stub-cleaned or undone a second time. The earlier records
are set aside in agents-retired/.retire-earlier-<id>/ while the retire runs (put
back when it is refused) and end up, unchanged, in
agents-retired/<id>/earlier-retire-*/.

Copy-era duplicates (agents/<id>/ left beside agents-retired/<id>/ by the
old copy-instead-of-move bug, the agent gone from openclaw.json) merge per
file by mtime: the newest content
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
live in openclaw.json / unreadable / gateway unreachable without --force / non-empty stub) or
pending (2, not 4: config and folder are untouched and the same command
finishes it, where 4 tells the operator to run --undo),
3 blocked by a binding, an enabled cron job, a removable channel account
(needs --force), or a shared channel account or a defaultAccount
candidate (blocks even --force), 4 failed mid-retire (receipt + journal
left consistent; rerun --undo to reverse what landed; a failed dedupe
leaves the source tree intact). A partial DB edit is reversed before rc4
is returned. A dedupe sweep returns 4 when any pair failed to merge. The
gateway drop is the one step with no local reverse (the gateway forgets
the id at our request); undo restores config + folder and prints the
re-register note.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The converter's own decision, so the two can never drift: the repo layout,
# then a box (<root>/scripts beside <root>/skills/shared-utils).
_HERE = Path(__file__).resolve().parent
for _su in (_HERE.parent / "shared-utils", _HERE.parent / "skills" / "shared-utils",
            Path.home() / ".openclaw" / "skills" / "shared-utils",
            Path("/data/.openclaw/skills/shared-utils")):
    if (_su / "gateway_delete_reply.py").is_file():
        sys.path.insert(0, str(_su))
        break
try:
    from gateway_delete_reply import delete_in_flight
except ImportError:  # not rolled yet: a failed delete is unknown, never refused
    def delete_in_flight(_out):
        return True

RECEIPT_NAME = "retire-receipt.json"
EXPORT_NAME = "cron-jobs-export.json"
ACCOUNTS_EXPORT_NAME = "channel-accounts-export.json"
RECORDS = (RECEIPT_NAME, EXPORT_NAME, ACCOUNTS_EXPORT_NAME, ".moved-at",
           "state-db-backup.sqlite", "openclaw.json.backup")
EARLIER = "earlier-retire-"  # a subfolder: what an earlier retire left
# ponytail: secret-ish field names redacted by substring, lowercased. Add a
# name here when a new channel secret field appears; shapes stay visible.
SECRET_KEY_HINTS = ("token", "secret", "password", "passwd", "privatekey",
                    "private_key", "apikey", "api_key", "auth")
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
GW_POLL_SECONDS = _env_seconds("OC_CONVERT_DELETE_POLL_SECONDS", 300)
GW_REFUSED_POLL_SECONDS = min(GW_POLL_SECONDS, 60.0)
GW_POLL_INTERVAL = _env_seconds("OC_CONVERT_DELETE_POLL_INTERVAL", 2)
GW_WAIT_SECONDS = _env_seconds("OC_CONVERT_GATEWAY_WAIT_SECONDS", 300)
GW_WAIT_INTERVAL = _env_seconds("OC_CONVERT_GATEWAY_WAIT_INTERVAL", 5)
CRON_INSERT_COLS = ("store_key", "job_id", "name", "enabled", "agent_id",
                    "payload_kind", "job_json", "sort_order", "updated_at")


def is_record(name):
    """A retire's own file in agents-retired/<id>/, not one of the agent's."""
    return name in RECORDS or name.startswith(EARLIER)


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
        if isinstance(row, dict) and row.get("id") and str(row["id"]).lower() == agent_id.lower():
            return str(row["id"]), row
    return None, None


def live_in(cfg, agent_id):
    """The one rule for "is this agent live": the config names it in
    agents.entries or in agents.list, in any letter case. An agents.entries
    key counts even when its row is no object."""
    return any(key.lower() == agent_id.lower() for key in entries_of(cfg)) \
        or entry_of(cfg, agent_id)[1] is not None


def drop_entry(cfg, agent_id):
    ent = entries_of(cfg)
    for key in list(ent):
        if key.lower() == agent_id.lower():
            del ent[key]
            return True
    lst = (cfg.get("agents") or {}).get("list")
    for i, row in enumerate(lst or []):
        if isinstance(row, dict) and row.get("id") and str(row["id"]).lower() == agent_id.lower():
            del lst[i]
            return True
    return False


def is_live(root, agent_id):
    """Does openclaw.json name the agent? Raises when that cannot be read:
    nothing in agents-retired/ is judged stale on a guess."""
    return live_in(load_json(Path(root) / "openclaw.json"), agent_id)


def put_entry(cfg, agent_id, entry, was_list, index=None):
    """Own row back at its old position, in the roster shape the file has now:
    a gateway or doctor may have moved agents.list to agents.entries since,
    and one that finds both ignores the list."""
    agents = cfg.setdefault("agents", {})
    ent = agents.get("entries")
    if was_list and not isinstance(ent, dict):
        lst = agents.setdefault("list", [])
        lst.insert(len(lst) if index is None else index, dict(entry))
        return
    if not isinstance(ent, dict):
        ent = agents["entries"] = {}
    row = {k: v for k, v in entry.items() if not (was_list and k == "id")}
    _insert_at(ent, index, agent_id, row)


def _is_secret_key(key):
    low = str(key).lower().replace("-", "_")
    return any(hint in low for hint in SECRET_KEY_HINTS)


def redacted_copy(value, key=None):
    """Deep copy with secret-looking fields replaced by 'REDACTED'.

    List values named allowFrom/allow_from keep their shape (chat ids are
    not tokens); any other secret-named field is redacted whatever its type.
    """
    if key is not None and _is_secret_key(key) \
            and str(key).lower() not in ("allowfrom", "allow_from"):
        return "REDACTED"
    if isinstance(value, dict):
        return {k: redacted_copy(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redacted_copy(v) for v in value]
    return value


def channel_accounts(cfg):
    """Every channels.<channel>.accounts entry as (channel, key, row, is_list, index).

    Dict shape (live): accounts is a mapping id -> row. List shape: rows
    carry their own id/accountId (no-id rows key by list index). Non-dict
    channels/accounts yield nothing.
    """
    out = []
    channels = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
    for channel, ch in channels.items():
        if not isinstance(ch, dict):
            continue
        accounts = ch.get("accounts")
        if isinstance(accounts, dict):
            for idx, (key, row) in enumerate(accounts.items()):
                out.append((channel, str(key), row, False, idx))
        elif isinstance(accounts, list):
            for i, row in enumerate(accounts):
                if isinstance(row, dict):
                    key = str(row.get("accountId") or row.get("id") or i)
                    out.append((channel, key, row, True, i))
    return out


def _account_agents(cfg, channel, key, row):
    """Live agent ids an account serves, via every known reference shape.

    Sources: bindings (match.channel + explicit match.accountId),
    account-row agentId/agent_id. All comparisons case-insensitive.
    Wildcard ('*') and channel-only bindings are fallbacks, not account
    ownership (live: main telegram '*' sits beside specific accounts), so
    they never make an account shared and never discover one.
    """
    found = []
    if isinstance(row, dict):
        for f in ("agentId", "agent_id", "agent"):
            if row.get(f):
                found.append(str(row[f]))
    bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else []
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        match = binding.get("match") if isinstance(binding.get("match"), dict) else {}
        if str(match.get("channel") or "").lower() != str(channel).lower():
            continue
        acct = match.get("accountId") or match.get("account")
        if acct is None or str(acct) == "*" or str(acct).lower() != str(key).lower():
            continue
        if binding.get("agentId"):
            found.append(str(binding["agentId"]))
    return found


def account_disposition(cfg, agent_id):
    """Classify accounts touching agent_id: (candidates, shared).

    Candidate: serves agent_id and no other live agent. Shared: serves
    agent_id plus at least one other live agent (live_in; owners that are
    not live are ignored). An account-key equal to agent_id (telegram
    claudecode-gr, buzz buzz-codebuddy live shapes) is a strong signal but
    never overrides explicit live co-owners via '*' or named bindings.
    """
    candidates, shared = [], []
    for channel, key, row, is_list, index in channel_accounts(cfg):
        owners = _account_agents(cfg, channel, key, row)
        owner_low = {o.lower() for o in owners}
        key_match = key.lower() == agent_id.lower()
        row_agent = isinstance(row, dict) and any(
            str(row.get(f) or "").lower() == agent_id.lower()
            for f in ("agentId", "agent_id", "agent"))
        if agent_id.lower() not in owner_low and not key_match and not row_agent:
            continue
        others = sorted({o for o in owners
                         if o.lower() != agent_id.lower() and live_in(cfg, o)})
        item = {"channel": channel, "accountId": key, "isList": is_list,
                "index": index, "row": row, "otherAgents": others}
        (shared if others else candidates).append(item)
    return candidates, shared


def _row_agent(row):
    row = row if isinstance(row, dict) else {}
    return str(row.get("agentId") or row.get("agent_id") or row.get("agent") or "").lower()


def drop_channel_accounts(cfg, items):
    """Remove classified account rows from one parsed config. Returns count."""
    removed = 0
    channels = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
    for item in items:
        ch = channels.get(item["channel"])
        if not isinstance(ch, dict):
            ch = next((v for k, v in channels.items()
                       if k.lower() == str(item["channel"]).lower()
                       and isinstance(v, dict)), None)
        if ch is None:
            continue
        accounts = ch.get("accounts")
        if item["isList"] and isinstance(accounts, list):
            # Match by original index first (no-id rows key by index in
            # channel_accounts); fall back to accountId/id so a row whose
            # position shifted in a twin copy still drops. Index is stable
            # across the 3 config copies of one retire.
            idx = item.get("index")
            keep = []
            for i, row in enumerate(accounts):
                has_id = isinstance(row, dict) and bool(
                    row.get("accountId") or row.get("id"))
                rk = str(row.get("accountId") or row.get("id") or "") \
                    if isinstance(row, dict) else ""
                hit = (i == idx and not has_id
                       and _row_agent(row) == _row_agent(item.get("row"))) or \
                    (has_id and rk.lower() == str(item["accountId"]).lower())
                if hit:
                    removed += 1
                else:
                    keep.append(row)
            ch["accounts"] = keep
        elif isinstance(accounts, dict):
            for key in list(accounts):
                if key.lower() == item["accountId"].lower():
                    del accounts[key]
                    removed += 1
    return removed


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

    Rows are dicts keyed by the REAL columns present (cron: every column, so
    undo puts back the exact row; journal: the live journal columns). The old
    code selected a `status` column the live table never had and crashed
    before writing anything.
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
            cols = _table_cols(con, "cron_jobs")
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
    cols = [c for c in present if c in CRON_INSERT_COLS or c in row]
    if "job_id" not in cols or "job_json" not in cols:
        raise ValueError("cron_jobs lacks job_id/job_json; refusing to guess")
    vals = []
    for col in cols:
        val = row.get(col) if isinstance(row, dict) else None
        if val is None and fallback is not None:
            val = fallback.get(col)
        if val is None and col not in row:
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


def scrub_configs(root, agent_id, account_items=()):
    """Drop the entry + bindings from every restorable config copy.

    Returns one result row per file, the live config first. The gateway may
    already have removed the entry itself, so the caller keeps its own snapshot.
    Copies that do not parse are left alone and reported, never guessed.
    All writes are tmp+rename; a failure raises and the caller reverses.
    """
    results = []
    for path in config_files(root):
        if not path.is_file():
            results.append({"file": path.name, "status": "absent"})
            continue
        try:
            cfg = load_json(path)
        except (OSError, ValueError) as exc:
            results.append({"file": path.name, "status": "unparsable: %s" % exc})
            continue
        bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else []
        mine = [b for b in bindings
                if isinstance(b, dict) and str(b.get("agentId") or "").lower() == agent_id.lower()]
        # Gateway drop order (P2c): channel accounts leave before the agent.
        acct_removed = drop_channel_accounts(cfg, account_items) if account_items else 0
        removed = False
        while drop_entry(cfg, agent_id):  # a file can name it in both roster shapes
            removed = True
        if mine:
            cfg["bindings"] = [b for b in bindings if not (
                isinstance(b, dict) and str(b.get("agentId") or "").lower() == agent_id.lower())]
        if removed or mine or acct_removed:
            write_json(path, cfg)
        results.append({"file": path.name,
                        "status": "scrubbed" if (removed or mine or acct_removed) else "clean",
                        "entryRemoved": bool(removed), "bindingsRemoved": len(mine),
                        "accountsRemoved": acct_removed})
    return results


def _same_id(a, b):
    """The gateway trims and lowercases an id before it compares."""
    return isinstance(a, str) and isinstance(b, str) and a.strip().lower() == b.strip().lower()


def agent_refs(cfg, agent_id):
    """Every other place the config names the agent (allow lists, hook rows,
    owner pointers). agents.delete prunes them; undo puts them back.
    Entry, bindings, channel accounts and cron jobs have their own export.
    A legacy agents.list row is named by its agent id, never its position.
    shortcut: rows inside any other list are not searched deeper; extend when
    the gateway prunes one."""
    refs = []

    def walk(node, path, followed_by=()):
        if isinstance(node, dict):
            keys = list(node)
            for i, (key, value) in enumerate(node.items()):
                if (not path and key in ("bindings", "channels", "cron")) or \
                        (path == ["agents", "entries"] and _same_id(key, agent_id)):
                    continue
                if path and key == "agentId" and _same_id(value, agent_id):
                    refs.append({"path": path, "followedBy": followed_by, "key": key,
                                 "keyFollowedBy": keys[i + 1:], "value": value})
                else:
                    walk(value, path + [key], keys[i + 1:])
        elif isinstance(node, list) and path == ["agents", "list"]:
            for row in node:
                if isinstance(row, dict) and row.get("id") and not _same_id(row["id"], agent_id):
                    walk(row, path + [{"id": str(row["id"])}])
        elif isinstance(node, list):
            for i, item in enumerate(node):
                if _same_id(item.get("agentId") if isinstance(item, dict) else item, agent_id):
                    refs.append({"path": path, "followedBy": followed_by, "index": i, "value": item,
                                 "others": [v for v in node if isinstance(v, str) and not _same_id(v, agent_id)]})
    walk(cfg, [])
    return refs


def _ref_node(cfg, path):
    """What a saved path leads to now, or None. A list row is looked up by
    agent id in either roster shape (see put_entry)."""
    node = cfg
    for key in path:
        if isinstance(key, dict):
            node = entry_of(cfg, key["id"])[1]
        else:
            node = node.get(key) if isinstance(node, dict) else None
    return node


def put_refs(cfg, refs):
    """Reverse of the gateway's prune. A parent or a row that is gone stays gone."""
    changed = False
    for path, group in itertools.groupby(refs, key=lambda r: r["path"]):
        group = list(group)
        node, held = _ref_node(cfg, path[:-1]), _ref_node(cfg, path)
        if held is None and (not isinstance(node, dict) or isinstance(path[-1], dict)):
            continue
        if "key" in group[0]:
            if held is None:
                held = {}
                _put_key(node, group[0].get("followedBy"), path[-1], held)
            for ref in group:
                if isinstance(held, dict) and ref["key"] not in held:
                    _put_key(held, ref.get("keyFollowedBy"), ref["key"], ref["value"])
                    changed = True
            continue
        if held is None:
            if any(v == "*" or live_in(cfg, v) for v in group[0].get("others") or ()):
                continue  # it named agents still live: an operator dropped it, not the gateway
            held = []
            _put_key(node, group[0].get("followedBy"), path[-1], held)
        if not isinstance(held, list):
            continue
        # Each mention there now answers for one saved mention, its own spelling first.
        now, missing = list(held), []
        for ref in group:
            if ref["value"] in now:
                now.remove(ref["value"])
            else:
                missing.append(ref)
        for ref in missing:
            twin = next((v for v in now if _same_id(v, ref["value"])), None)
            if twin is not None:
                now.remove(twin)
            else:
                held.insert(ref["index"], ref["value"])
                changed = True
    return changed


def _insert_at(mapping, index, key, value):
    items = list(mapping.items())
    if index is None or index < 0 or index >= len(items):
        mapping[key] = value
        return
    items.insert(index, (key, value))
    mapping.clear()
    mapping.update(items)


def _put_key(mapping, followed_by, key, value):
    """A key the gateway dropped goes back in front of the keys that followed it."""
    mapping.pop(key, None)
    _insert_at(mapping, next((i for i, k in enumerate(mapping) if k in (followed_by or ())), None), key, value)


def restore_channel_accounts(root, items, twins=None):
    """Put exported account rows back into every config copy that lacks them.
    ``twins`` holds the rows a .bak / .last-good had itself."""
    if not items:
        return 0
    restored = 0
    for path in config_files(root):
        if not path.is_file():
            continue
        try:
            cfg = load_json(path)
        except (OSError, ValueError):
            continue
        channels = cfg.get("channels") if isinstance(cfg.get("channels"), dict) else {}
        changed = False
        for item in (twins or {}).get(path.name, items):
            ch = channels.get(item.get("channel"))
            if ch is None:
                ch = next((v for k, v in channels.items()
                           if k.lower() == str(item.get("channel") or "").lower()
                           and isinstance(v, dict)), None)
            if not isinstance(ch, dict):
                continue
            row = item.get("row")
            if item.get("isList"):
                accounts = ch.get("accounts")
                if not isinstance(accounts, list):
                    accounts = ch["accounts"] = []
                have = {str(r.get("accountId") or r.get("id") or "").lower()
                        for r in accounts if isinstance(r, dict) and (r.get("accountId") or r.get("id"))}
                idx = item.get("index")
                has_id = isinstance(row, dict) and bool(row.get("accountId") or row.get("id"))
                already = has_id and str(item.get("accountId") or "").lower() in have
                if not already:
                    restored_row = json.loads(json.dumps(row)) if row is not None else {}
                    if isinstance(idx, int) and 0 <= idx <= len(accounts):
                        accounts.insert(idx, restored_row)
                    else:
                        accounts.append(restored_row)
                    changed = True
                    restored += 1
            else:
                accounts = ch.get("accounts")
                if not isinstance(accounts, dict):
                    accounts = ch["accounts"] = {}
                if not any(k.lower() == str(item.get("accountId") or "").lower()
                           for k in accounts):
                    _insert_at(accounts, item.get("index"),
                               item.get("accountId"),
                               json.loads(json.dumps(row)) if row is not None else {})
                    changed = True
                    restored += 1
        if changed:
            write_json(path, cfg)
    return restored


def restore_configs(root, agent_id, live, twins=None):
    """Put the agent back into every config copy as that copy held it.
    ``live`` is openclaw.json's agent_facts(); a copy without its own facts
    (absent or unreadable then, or an older receipt) gets the live ones."""
    for path in config_files(root):
        if not path.is_file():
            continue
        try:
            cfg = load_json(path)
        except (OSError, ValueError):
            continue
        facts = (twins or {}).get(path.name, live)
        positions = facts.get("positions") or {}
        _, existing = entry_of(cfg, agent_id)
        changed = False
        if existing is None and isinstance(facts["entry"], dict):
            put_entry(cfg, agent_id, facts["entry"], facts["was_list"], positions.get("entryIndex"))
            changed = True
        if facts["bindings"]:
            if not isinstance(cfg.get("bindings"), list):
                _put_key(cfg, positions.get("bindingsFollowedBy"), "bindings", [])
            current = cfg["bindings"]
            # Lowest index first: each row lands where it was, whatever sat between.
            placed = sorted(((r["index"], r["binding"])
                             for r in positions.get("bindings") or []), key=lambda r: r[0])
            for idx, binding in placed + [(len(current) + len(facts["bindings"]), b)
                                          for b in facts["bindings"]]:
                if binding not in current:
                    current.insert(idx, binding)
            changed = True
        if put_refs(cfg, facts["refs"]) or changed:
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


def gateway_drop(root, agent_id, before_delete=None):
    """Forget one agent in the running gateway, files kept (P2C).

    Same client/path as the converter's gateway_delete: ``gateway call
    agents.delete`` with deleteFiles:false, then poll ``agents list``
    until the id is gone or the poll budget ends. Returns
    (status, detail) with status in {"dropped", "absent", "pending",
    "unreachable"}: "absent" when the gateway does not list the id (already
    forgotten -- the goal state, nothing to drop), "pending" when the delete
    is still being processed after the full budget. ``before_delete`` runs
    right before the one delete is sent. The CLI env names the box root so a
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
    if before_delete:
        before_delete()
    code, out = _gw_run([exe, "gateway", "call", "agents.delete", "--params",
                         json.dumps({"agentId": agent_id, "deleteFiles": False})],
                        timeout=GW_DELETE_TIMEOUT, env=env)
    if code == 0:
        return "dropped", (out or "agents.delete")[-300:]
    detail = (out or "agents.delete")[-300:]
    # A timed-out call may still have landed server-side (converter
    # lesson): poll the list for the id to prove it either way. Only a real
    # refusal keeps the short budget (U25/U28).
    in_flight = delete_in_flight(out)
    if in_flight:
        print("retire-agent: the gateway is still processing the delete of %s;"
              " waiting up to %ds" % (agent_id, int(GW_POLL_SECONDS)), flush=True)
    deadline = time.monotonic() + (GW_POLL_SECONDS if in_flight else GW_REFUSED_POLL_SECONDS)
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
            return ("pending" if in_flight else "unreachable"), last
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


def agent_facts(cfg, agent_id):
    """How one config copy holds the agent, with positions, so --undo can put
    exactly that back into the same copy."""
    low = agent_id.lower()
    _, entry = entry_of(cfg, agent_id)
    ids = [k.lower() for k in entries_of(cfg)]
    was_list = entry is not None and low not in ids
    if was_list:
        ids = [str(r["id"]).lower() if isinstance(r, dict) and r.get("id") else "" for r in cfg["agents"]["list"]]
    rows = cfg.get("bindings") if isinstance(cfg.get("bindings"), list) else []
    mine = [{"index": i, "binding": b} for i, b in enumerate(rows)
            if isinstance(b, dict) and str(b.get("agentId") or "").lower() == low]
    return {"entry": entry, "was_list": was_list, "bindings": [m["binding"] for m in mine],
            "positions": {"entryIndex": ids.index(low) if low in ids else None, "bindings": mine,
                          "bindingsFollowedBy": list(cfg)[list(cfg).index("bindings") + 1:] if mine else [],
                          "cronJobs": {job_key(j): i for i, j in enumerate(cfg_cron_jobs(cfg))
                                       if isinstance(j, dict) and job_agent(j).lower() == low}},
            "refs": agent_refs(cfg, agent_id)}


def accounts_in(cfg, items):
    """The same accounts as another config copy holds them (drop_channel_accounts' rule)."""
    return [{"channel": channel, "accountId": key, "isList": is_list, "index": index, "row": row}
            for channel, key, row, is_list, index in channel_accounts(cfg)
            if any(channel.lower() == c["channel"].lower() and key.lower() == c["accountId"].lower()
                   and (not is_list or row.get("accountId") or row.get("id")
                        or _row_agent(row) == _row_agent(c["row"])) for c in items)]


def collect(root, agent_id):
    """Everything the retire decision needs, read before anything moves."""
    cfg = load_json(Path(root) / "openclaw.json")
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
    acct_candidates, acct_shared = account_disposition(cfg, agent_id)
    twins = {}
    for path in config_files(root)[1:]:
        try:
            copy = load_json(path)
        except (OSError, ValueError):
            continue
        twins[path.name] = dict(agent_facts(copy, agent_id), accounts=accounts_in(copy, acct_candidates))
    return {**agent_facts(cfg, agent_id), "cfg": cfg, "twins": twins,
            "db": db, "db_jobs": db_jobs, "cfg_jobs": cfg_jobs, "journal": journal_mine,
            "store_job_ids": ({r.get("job_id") for r in cron_rows} if db is not None
                              else {job_key(j) for j in cfg_cron_jobs(cfg) if isinstance(j, dict)}),
            "account_candidates": acct_candidates, "account_shared": acct_shared}


FORCE_PENDING = " (--force does not override a pending delete)"
# What a retire needs to finish, and --undo to reverse, once the gateway has
# removed the agent from its own stores.
PENDING_KEYS = ("entry", "was_list", "positions", "bindings", "refs", "db_jobs",
                "cfg_jobs", "journal", "account_candidates")


def pending_path(root, agent_id):
    return Path(root) / "agents-retired" / (".retire-pending-%s.json" % agent_id)


def load_pending(root, agent_id):
    """The snapshot an earlier run saved before its delete, or None."""
    path = pending_path(root, agent_id)
    if not path.is_file():
        return None
    try:
        saved = load_json(path)
    except ValueError as exc:
        raise ValueError("%s: %s" % (path, exc))
    if not isinstance(saved.get("entry"), dict) or any(k not in saved for k in PENDING_KEYS):
        raise ValueError("%s is not a complete saved retire" % path)
    return saved


def merge_pending(snap, saved):
    """Fill a fresh snapshot with what the gateway's delete removed since.

    The gateway drops entry, bindings and allow-list mentions in one config
    write, so the config part comes from the saved copy only once the entry is
    gone. Its cron and journal writes are separate: a saved job no longer in the
    store is ours to export, one now under another agent is not, and a journal
    row that appeared since is the gateway's own.
    """
    if snap["entry"] is None:
        late = [b for b in snap["bindings"] if b not in saved["bindings"]]
        for key in ("entry", "was_list", "positions", "bindings", "refs"):
            snap[key] = saved[key]
        snap["twins"] = saved.get("twins") or {}  # none in a record an older version saved
        snap["bindings"] = snap["bindings"] + late
    snap["journal"] = saved["journal"]
    snap["db_jobs"] += [j for j in saved["db_jobs"]
                        if j["row"].get("job_id") not in snap["store_job_ids"]]
    snap["cfg_jobs"] += [j for j in saved["cfg_jobs"]
                         if job_key(j) not in snap["store_job_ids"]]
    cfg = snap["cfg"]
    known = snap["account_candidates"] + snap["account_shared"]

    def named(is_list, row):  # a list row without an id is keyed by position only
        return not is_list or bool(row.get("accountId") or row.get("id"))
    for item in saved["account_candidates"]:
        ch, key, row = item["channel"], item["accountId"], item["row"]
        if any((k["channel"], k["accountId"].lower()) == (ch, key.lower())
               or (k["row"] == row and not named(item["isList"], row)) for k in known):
            continue
        held = [a["row"] for a in accounts_in(cfg, [item])]  # what would be removed now
        if any(live_in(cfg, o) for r in held for o in _account_agents(cfg, ch, key, r)):
            continue  # given to a live agent since: no longer this agent's
        snap["account_candidates"].append(dict(item, row=held[0] if held else row))
    # Undo reinserts by index, lowest first.
    snap["account_candidates"].sort(key=lambda c: (c["channel"], c["index"]))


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
        live = is_live(root, agent_id)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable receipt or config: %s" % exc)
        return 2
    if live:
        print("retire-agent: refused: %s is live in openclaw.json, not retired;"
              " nothing changed" % agent_id)
        return 2
    status, detail = gateway_drop(root, agent_id)
    if status == "pending":
        print("retire-agent: pending (rc2): the gateway is still processing the"
              " delete of %s (%s); no stub was touched. Run the same command"
              " again later%s." % (agent_id, detail, FORCE_PENDING if force else ""))
        return 2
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
    keep_names = {RECEIPT_NAME, EXPORT_NAME, ACCOUNTS_EXPORT_NAME}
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
    An agent live in openclaw.json is no duplicate, whatever --undo left in
    agents-retired/: the sweep skips it, a named one is refused (2).
    Returns 0 when every named pair merged, 4 when any failed.
    """
    root = Path(root)
    retired_root = root / "agents-retired"
    try:
        cfg = load_json(root / "openclaw.json")
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable config: %s; nothing changed" % exc)
        return 2
    if only_agent:
        ids = [only_agent]
    elif retired_root.is_dir():
        ids = sorted(p.name for p in retired_root.iterdir() if p.is_dir() and not p.name.startswith("."))
    else:
        ids = []
    failures = 0
    for agent_id in ids:
        src = root / "agents" / agent_id
        dest = retired_root / agent_id
        if not src.is_dir():
            print("dedupe: %s: no duplicate (agents/%s absent)" % (agent_id, agent_id))
            continue
        if live_in(cfg, agent_id):
            print("dedupe: %s: skipped, live in openclaw.json; nothing changed" % agent_id)
            if only_agent:
                return 2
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


def parked_path(root, agent_id):
    return Path(root) / "agents-retired" / (".retire-earlier-%s" % agent_id)


def file_earlier(root, agent_id):
    """File parked records under agents-retired/<id>/, where every reader of
    agents-retired/ still sees one folder per retired id. Returns it or None."""
    parked, archived = parked_path(root, agent_id), Path(root) / "agents-retired" / agent_id
    if not parked.is_dir():
        return None
    filed = tempfile.mkdtemp(prefix=EARLIER, dir=str(archived))
    os.rename(parked, filed)  # onto the new empty folder
    return filed


def park_earlier(root, agent_id):
    """Set aside what an earlier retire or its --undo left in
    agents-retired/<id>/, so this retire runs exactly like a first one. With no
    agents/<id>/ the files there are the live agent's own and stay put."""
    parked, archived = parked_path(root, agent_id), Path(root) / "agents-retired" / agent_id
    file_earlier(root, agent_id)  # a run that stopped between the two
    os.rename(archived, parked)
    if (Path(root) / "agents" / agent_id).is_dir():
        return
    for child in sorted(parked.iterdir()):
        if not is_record(child.name):
            archived.mkdir(exist_ok=True)
            os.rename(child, archived / child.name)
    if not any(parked.iterdir()):
        parked.rmdir()


def unpark_earlier(root, agent_id):
    """A refused retire leaves agents-retired/<id>/ as it found it."""
    parked, archived = parked_path(root, agent_id), Path(root) / "agents-retired" / agent_id
    if parked.is_dir():
        if archived.is_dir():
            for child in sorted(archived.iterdir()):
                os.rename(child, parked / child.name)
            archived.rmdir()
        os.rename(parked, archived)


def retire(root, agent_id, force):
    root = Path(root)
    archived = root / "agents-retired" / agent_id
    folder = root / "agents" / agent_id
    # A saved retire with no receipt yet is unfinished even when the folder is
    # already archived: the converter moves the folder of any id the gateway
    # dropped from the config.
    unfinished = pending_path(root, agent_id).is_file() and not (archived / RECEIPT_NAME).is_file()
    if not (root / "openclaw.json").is_file():
        print("retire-agent: refused: no openclaw.json under %s" % root)
        return 2
    try:
        live = is_live(root, agent_id)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable config: %s" % exc)
        return 2
    # Only an agent the config no longer names can be a stale copy or already
    # retired: --undo leaves its records in agents-retired/<id>/.
    if archived.is_dir() and folder.is_dir() and not unfinished and not live:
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
    if archived.is_dir() and not unfinished and not live:
        print("retire-agent: refused: %s already retired (%s); undo first"
              " (python3 retire-agent.py --agent %s --root %s --undo)"
              % (agent_id, archived, agent_id, root))
        return 2
    try:
        snap = collect(root, agent_id)
        saved = load_pending(root, agent_id)
        if saved:
            merge_pending(snap, saved)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable config: %s" % exc)
        return 2
    if not isinstance(snap["entry"], dict):
        print("retire-agent: refused: agent %s is not in agents.entries" % agent_id)
        return 2
    owned = [j["job"] for j in snap["db_jobs"]] + list(snap["cfg_jobs"])
    # DECISION (P3w): a shared account blocks even --force. Removing it would
    # cut a live agent's channel mid-retire with no undo path for that agent;
    # the operator must unbind/reassign the account first, then rerun.
    # Generalized #4507 guard (any channel, not telegram only): a candidate
    # that is its channel's defaultAccount blocks even --force; removing it
    # would leave a dangling default pointer. Matches by accountId/key.
    cfg0 = snap.get("cfg") or {}
    default_hits = ["%s/%s" % (c["channel"], c["accountId"])
                    for c in (snap.get("account_candidates") or [])
                    if str((cfg0.get("channels") or {}).get(c["channel"], {}).get("defaultAccount") or "").lower()
                    == str(c["accountId"]).lower()
                    and str(c["accountId"])]
    if default_hits:
        print("retire-agent: refused (rc3): channel account %s is its channel"
              " defaultAccount; refusing even with --force (would leave a"
              " dangling default). Nothing changed. Point defaultAccount"
              " elsewhere first." % ", ".join(default_hits))
        return 3
    shared = snap.get("account_shared") or []
    if shared:
        detail = "; ".join(
            "%s account %s also serves %s" % (s["channel"], s["accountId"],
                                              ", ".join(s["otherAgents"]) or "?")
            for s in shared)
        print("retire-agent: refused (rc3): %s; nothing changed. Unbind or "
              "reassign the shared account first (--force does not override "
              "a shared account)." % detail)
        return 3
    candidates = snap.get("account_candidates") or []
    blockers = []
    if snap["bindings"]:
        blockers.append("%d channel binding(s)" % len(snap["bindings"]))
    enabled = [j for j in owned if job_enabled(j)]
    if enabled:
        blockers.append("%d enabled cron job(s): %s"
                        % (len(enabled), ", ".join(job_key(j) or "?" for j in enabled)))
    if candidates:
        blockers.append("%d channel account(s) serving only %s: %s" % (
            len(candidates), agent_id,
            ", ".join("%s/%s" % (c["channel"], c["accountId"]) for c in candidates)))
    # An earlier run's --force already accepted these; its delete is on its way.
    accepted = bool(force or (saved or {}).get("forced"))
    if blockers and not accepted:
        print("retire-agent: refused (rc3): %s has %s; nothing changed."
              " Rerun with --force to retire anyway." % (agent_id, "; ".join(blockers)))
        return 3
    if archived.exists() and not archived.is_dir():
        print("retire-agent: refused: %s exists but is not a folder" % archived)
        return 2
    # Gateway drop BEFORE any config/folder change (P2C): a gateway that
    # still knows the id recreates an empty stub after the move. Unreachable
    # refuses rc2 with nothing changed; --force proceeds loudly (above).
    save_path = pending_path(root, agent_id)
    had_retired_dir = save_path.parent.is_dir()
    try:
        if archived.is_dir() and not unfinished:
            park_earlier(root, agent_id)
        drop_status, drop_detail = gateway_drop(root, agent_id, lambda: write_json(
            save_path, dict({k: snap[k] for k in PENDING_KEYS}, twins=snap["twins"],
                            agentId=agent_id, forced=accepted)))
    except (OSError, TypeError, ValueError) as exc:
        if not saved:
            unpark_earlier(root, agent_id)
        print("retire-agent: refused (rc2): cannot save what the retire needs"
              " to finish (%s); no delete was sent, nothing changed." % exc)
        return 2
    if drop_status == "pending":
        print("retire-agent: pending (rc2): the gateway is still processing the"
              " delete of %s (%s). This run changed no config, folder, cron job"
              " or channel account%s. Run the same command again later to finish:"
              % (agent_id, drop_detail, FORCE_PENDING if force else ""))
        print("python3 retire-agent.py --agent %s --root %s%s"
              % (agent_id, root, " --force" if force else ""))
        return 2
    if drop_status == "absent" and saved:
        drop_status, drop_detail = "dropped", "an earlier run's delete landed: %s" % drop_detail
    gateway_drop_record = {"status": drop_status, "detail": drop_detail,
                           "forced": bool(force)}
    if drop_status == "unreachable" and not force and not saved:
        # Refused, so nothing is on its way: leave no saved copy behind.
        save_path.unlink(missing_ok=True)
        unpark_earlier(root, agent_id)
        if not had_retired_dir:
            try:
                save_path.parent.rmdir()
            except OSError:  # never made, or no longer empty
                pass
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
        for job, row in [(j["job"], j["row"]) for j in snap["db_jobs"]] \
                + [(j, None) for j in snap["cfg_jobs"]]:
            kept = json.loads(json.dumps(job))
            exported.append({"job": kept, "enabledAsFound": job_enabled(job),
                             "sortOrder": (row or {}).get("sort_order"),
                             "index": None if row else (snap["positions"].get("cronJobs") or {}).get(job_key(job)),
                             "id": job_key(job), "name": str(job.get("name") or job_key(job)),
                             "row": row})
        write_json(staging / EXPORT_NAME, {"agentId": agent_id, "jobs": exported})
        # Full account rows live ONLY in this archived export (undo source).
        # The receipt and stdout carry redacted shapes, never token values.
        acct_export = [{"channel": c["channel"], "accountId": c["accountId"],
                        "isList": bool(c["isList"]), "index": c.get("index"),
                        "row": json.loads(json.dumps(c["row"])) if c["row"] is not None else None}
                       for c in candidates]
        write_json(staging / ACCOUNTS_EXPORT_NAME,
                   {"agentId": agent_id, "accounts": acct_export,
                    "twins": {name: facts["accounts"] for name, facts in snap["twins"].items()}})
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
        file_results = scrub_configs(root, agent_id, candidates)
        if file_results[0]["status"] not in ("scrubbed", "clean"):
            raise ValueError("live openclaw.json %s mid-retire" % file_results[0]["status"])
        moved_from = None
        dedupe_section = None
        if folder.is_dir() and archived.is_dir():
            # Destination appeared after the early check: newest-wins merge.
            # ponytail: failure here reversed by _reverse_partial (rc4).
            dedupe_section = dedupe_pair(root, agent_id)
            moved_from = str(folder)
            for name in (EXPORT_NAME, ACCOUNTS_EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        elif folder.is_dir():
            os.rename(folder, archived)  # move, same fs; never copytree
            if folder.exists() or not archived.is_dir():
                raise OSError("folder move failed: %s -> %s still present" % (folder, archived))
            moved_from = str(folder)
            for name in (EXPORT_NAME, ACCOUNTS_EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        else:
            if archived.is_dir():  # moved there since the delete was sent
                moved_from = str(folder)
            archived.mkdir(parents=True, exist_ok=True)
            for name in (EXPORT_NAME, ACCOUNTS_EXPORT_NAME, db_backup.name if db_backup else None):
                if name:
                    shutil.move(str(staging / name), str(archived / name))
        filed = file_earlier(root, agent_id)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        receipt = {
            "agentId": agent_id,
            "root": str(root),
            "entry": snap["entry"],
            "entryWasList": snap["was_list"],
            "bindingsRemoved": [json.loads(json.dumps(b)) for b in snap["bindings"]],
            "positions": snap.get("positions"),
            "references": snap["refs"],
            "twins": {name: {k: v for k, v in facts.items() if k != "accounts"}
                      for name, facts in snap["twins"].items()},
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
            "earlierRetire": filed,
            "forced": accepted,
            "channelAccountsRemoved": [
                {"channel": c["channel"], "accountId": c["accountId"],
                 "isList": bool(c["isList"]), "index": c.get("index"),
                 "row": redacted_copy(c["row"])}
                for c in candidates],
            "channelAccountsExportFile": ACCOUNTS_EXPORT_NAME if candidates else None,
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
        save_path.unlink(missing_ok=True)  # everything in it is archived now
    except (OSError, ValueError, sqlite3.Error) as exc:
        _reverse_partial(root, agent_id, db_done, db_backup, staging)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        print("retire-agent: failed (rc4): %s; partial work reversed where safe%s"
              % (exc, "; run the same command again to finish" if save_path.is_file() else ""))
        return 4
    try:
        back = "is in openclaw.json again" if is_live(root, agent_id) else ""
    except (OSError, ValueError) as exc:
        back = "may still be in openclaw.json (%s)" % exc
    if back:
        print("retire-agent: failed (rc4): %s %s: something rewrote the config during"
              " the retire. Reverse it, then retire it again:" % (agent_id, back))
        print("python3 retire-agent.py --agent %s --root %s --undo" % (agent_id, root))
        return 4
    print("retired: %s (folder: %s; cron exported: %d; bindings removed: %d;"
          " channel accounts removed: %d; gateway drop: %s; stub: %s)"
          % (agent_id, receipt["folderTo"] or "none", len(exported),
             len(snap["bindings"]), len(candidates),
             gateway_drop_record["status"], receipt["stubSweep"]["status"]))
    for c in candidates:
        print("  channel account removed: %s/%s (token REDACTED in receipt;"
              " full row in %s; re-enter the token on undo if the export"
              " was discarded)" % (c["channel"], c["accountId"], ACCOUNTS_EXPORT_NAME))
    if filed:
        print("  what an earlier retire left is kept in %s" % filed)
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
        if pending_path(root, agent_id).is_file():
            print("retire-agent: refused: the retire of %s is not finished; run the"
                  " retire command again to finish it, then --undo" % agent_id)
            return 2
        print("retire-agent: refused: %s is not retired (no %s)" % (agent_id, receipt_path))
        return 2
    if folder.exists():
        print("retire-agent: refused: %s already exists; nothing changed" % folder)
        return 2
    try:
        receipt = load_json(receipt_path)
        exported = load_json(archived / EXPORT_NAME).get("jobs") or []
        acct_items, acct_twins = [], {}
        acct_path = archived / ACCOUNTS_EXPORT_NAME
        if acct_path.is_file():
            acct_export = load_json(acct_path)
            acct_items, acct_twins = acct_export.get("accounts") or [], acct_export.get("twins")
        elif receipt.get("channelAccountsRemoved"):
            # Pre-P3w receipt: rows were token-redacted, never restored whole.
            print("retire-agent: warning: %s missing; channel accounts restored"
                  " from the redacted receipt shape (re-enter tokens)"
                  % ACCOUNTS_EXPORT_NAME)
            acct_items = receipt.get("channelAccountsRemoved") or []
        # Agent contents move home; retire records stay archived under
        # agents-retired/<id>/ as artifacts, never in agents/<id>/.
        home = [c for c in sorted(archived.iterdir()) if not is_record(c.name)]
        live = is_live(root, agent_id)
    except (OSError, ValueError) as exc:
        print("retire-agent: refused: unreadable receipt/export/config: %s" % exc)
        return 2
    # Older receipts carry no mark: with the agent live and nothing left to
    # bring home, their --undo already ran.
    if live and (receipt.get("undone") if "twins" in receipt else not home):
        print("retire-agent: refused: %s is live in openclaw.json, not retired;"
              " nothing changed" % agent_id)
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
                    rows.append(e["row"] if isinstance(e.get("row"), dict) else row)
            journal_back = [r for r in receipt.get("journalRowsRemoved") or []]
            # A slow delete can write its own journal row after the retire cleared it.
            db_apply(root, cron_insert=rows, journal_delete=[agent_id],
                     journal_insert=journal_back)
        else:
            cfg = load_json(root / "openclaw.json")
            raw = cfg.get("cron")
            jobs = (raw.get("jobs") if isinstance(raw, dict) else raw)
            if isinstance(jobs, list):
                have = {job_key(j) for j in jobs if isinstance(j, dict)}
                for e in exported:
                    job = e.get("job") if isinstance(e, dict) else None
                    if isinstance(job, dict) and job_key(job) not in have:
                        jobs.insert(e["index"] if isinstance(e.get("index"), int) else len(jobs), job)
                if isinstance(raw, dict):
                    raw["jobs"] = jobs
                else:
                    cfg["cron"] = jobs
                write_json(root / "openclaw.json", cfg)
        restore_channel_accounts(root, acct_items, acct_twins)
        restore_configs(root, agent_id, {
            "entry": receipt.get("entry"), "was_list": bool(receipt.get("entryWasList")),
            "bindings": receipt.get("bindingsRemoved") or [],
            "positions": receipt.get("positions"),
            "refs": receipt.get("references") or []}, receipt.get("twins"))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print("retire-agent: failed (rc4): undo stopped: %s" % exc)
        return 4
    try:
        if home or receipt.get("folderFrom"):  # an agent that never had one gets none
            folder.mkdir(parents=True, exist_ok=True)
        for child in home:
            shutil.move(str(child), str(folder / child.name))
        write_json(receipt_path, dict(receipt, undone=True))
    except OSError as exc:
        print("retire-agent: failed (rc4): folder restore stopped: %s" % exc)
        return 4
    print("restored: %s (folder: %s; cron restored: %d; bindings restored: %d;"
          " channel accounts restored: %d)"
          % (agent_id, folder if folder.is_dir() else "none", len(exported),
             len(receipt.get("bindingsRemoved") or []),
             len(acct_items)))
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
