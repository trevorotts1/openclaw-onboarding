#!/usr/bin/env bash
# memory-index-check.sh — READ-ONLY report of memory-index identity drift.
# It never reindexes, never re-embeds, never writes to an agent DB. Repair is an
# operator decision: `openclaw memory index --agent <id> --force` re-embeds that
# agent through the paid embedding provider.
#
# WHY THIS EXISTS
# ---------------
# OpenClaw stamps each agent's memory index with a providerKey: a sha256 of the
# embedding provider's cacheKeyData ({provider, baseUrl, model,
# outputDimensionality, headers}; the API key is NOT part of it). An upgrade can
# change the SHAPE of that object — on 2026.7.1 outputDimensionality started
# resolving for gemini-embedding-2 — so the hash moves. Any index still stamped
# with the old key gets "Vector search: paused until memory is rebuilt" and
# silently degrades to keyword search, with no error anywhere. One box had 96 of
# 137 agents in that state for weeks. This check makes that state visible.
#
# The live key is the one the default agent (main) carries, falling back to the
# most common key across agents when main has none.
#
# E6 (DEC 8): "The memory-search index is built for each agent." This check used
# to treat an agent with zero chunks as healthy and never looked at an agent the
# box registers but has no store for, so it could exit 0 while an agent had no
# index. It now reads the box's own roster (agents.entries / agents.list in
# openclaw.json) and names every REGISTERED agent whose index is not built.
# Reads are read-only sqlite, so it works while the gateway holds the store
# (the `openclaw memory status` CLI refuses then: "exclusive offline state
# ownership"). When the roster is not on disk it reports registered-agent
# coverage as unknown instead of implying it checked them.
#
# Usage:  memory-index-check.sh
# Env:    OPENCLAW_STATE_DIR, OPENCLAW_AGENTS_DIR, OPENCLAW_CONFIG,
#         MEMORY_PRUNE_LOG_DIR
# Exit:   0 healthy, 1 drift or an unbuilt registered agent (the cron shows the
#         run as failed), 2 cannot run (no python3, no usable providerKey).

set -uo pipefail

command -v python3 >/dev/null 2>&1 || { echo "memory-index-check: python3 not found" >&2; exit 2; }

exec python3 - "$@" <<'PYEOF'
import collections, glob, json, os, sqlite3, sys, time

root = os.environ.get("OPENCLAW_STATE_DIR") or (
    "/data/.openclaw" if os.path.isdir("/data/.openclaw") else os.path.expanduser("~/.openclaw"))
agents_dir = os.environ.get("OPENCLAW_AGENTS_DIR")
log_dir = os.environ.get("MEMORY_PRUNE_LOG_DIR") or os.path.join(root, "logs")
# The roster must belong to the same box as the stores being read: an explicit
# OPENCLAW_AGENTS_DIR with no OPENCLAW_CONFIG means the stores are a fixture, so
# the roster is UNKNOWN rather than this machine's own openclaw.json.
if not agents_dir:
    agents_dir = os.path.join(root, "agents")
    config_path = os.environ.get("OPENCLAW_CONFIG") or os.path.join(root, "openclaw.json")
else:
    config_path = os.environ.get("OPENCLAW_CONFIG")
os.makedirs(log_dir, exist_ok=True)

def registered_agents(path):
    """The box's own roster: agents.entries (dict) plus agents.list (list).
    Returns a set of ids, or None when the config is absent/unreadable — None
    means registered-agent coverage is UNKNOWN, never 'none missing'."""
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return None
    agents = cfg.get("agents") if isinstance(cfg, dict) else None
    if not isinstance(agents, dict):
        return None
    ids = set()
    entries = agents.get("entries")
    if isinstance(entries, dict):
        ids |= {str(k) for k in entries}
    lst = agents.get("list")
    if isinstance(lst, list):
        for item in lst:
            if isinstance(item, dict) and item.get("id"):
                ids.add(str(item["id"]))
            elif isinstance(item, str):
                ids.add(item)
    return ids

roster = registered_agents(config_path)

stores = {}
for db in sorted(glob.glob(os.path.join(agents_dir, "*", "agent", "openclaw-agent.sqlite"))):
    agent = db.split(os.sep)[-3]
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=15)
        row = con.execute(
            "select value from memory_index_meta where key='memory_index_meta_v1'").fetchone()
        chunks = con.execute("select count(*) from memory_index_chunks").fetchone()[0]
        con.close()
        meta = json.loads(row[0]) if row else {}
        stores[agent] = (meta, chunks)
    except (sqlite3.Error, ValueError):
        stores[agent] = (None, 0)  # unreadable store; reported below

if not stores:
    # E6: no agent store at all. With a roster that names agents, every one of
    # them is unbuilt — a named failure (exit 1), not the silent exit 0 this
    # used to give. With no roster either, nothing can be said: exit 2.
    if roster:
        for agent in sorted(roster):
            print(f"  UNBUILT {agent} — registered but has no agent memory store   "
                  f"(repair: openclaw memory index --agent {agent} --force)")
        print(f"no agent stores found under {agents_dir} — 0 of {len(roster)} registered agents indexed")
        sys.exit(1)
    print(f"no agent stores found under {agents_dir} and no roster at {config_path} — cannot say whether an index exists")
    sys.exit(2)

indexed = sum(1 for _, (_, chunks) in stores.items() if chunks > 0)
if not indexed:
    # E6: nothing is built, so there is no index to compare and no honest green.
    # Exit 1 (a named failure), not 2: "no index" is a determinate answer.
    for agent in sorted(stores):
        print(f"  UNBUILT {agent} — the store holds 0 index chunks   "
              f"(repair: openclaw memory index --agent {agent} --force)")
    print(f"no agent has a memory index yet (0 of {len(stores)} stores hold chunks)")
    with open(os.path.join(log_dir, "memory-index-check.jsonl"), "a") as fh:
        fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             "total": len(stores), "indexed": 0,
                             "registered": len(roster) if roster is not None else None,
                             "drifted": 0, "unbuilt": sorted(stores), "no_store": [],
                             "agents": []}) + "\n")
    sys.exit(1)

live = (stores.get("main", ({}, 0))[0] or {}).get("providerKey")
if not live:
    keys = [m.get("providerKey") for m, _ in stores.values() if m and m.get("providerKey")]
    live = collections.Counter(keys).most_common(1)[0][0] if keys else None
if not live:
    print("cannot determine the live providerKey (no agent has an index stamp)")
    sys.exit(2)

drift = []
unbuilt = []
for agent, (meta, chunks) in stores.items():
    if meta is None:
        drift.append((agent, "unreadable"))
    elif chunks == 0:
        # E6: an agent whose store holds no chunks has NO index. Before this
        # check skipped it silently and the run still exited 0.
        unbuilt.append(agent)
    elif meta.get("providerKey") != live:
        drift.append((agent, f"providerKey-drift({str(meta.get('providerKey'))[:12]})"))
    elif "vectorDims" not in meta:
        drift.append((agent, "missing-vectorDims"))

no_store = sorted(roster - set(stores)) if roster is not None else []

print(f"live providerKey: {live[:12]}…   agent stores: {len(stores)}   "
      f"indexed: {indexed}   drifted: {len(drift)}   unbuilt: {len(unbuilt)}")
if roster is None:
    print(f"  registered agents: UNKNOWN (no usable roster at {config_path}) — "
          f"cannot tell whether a registered agent has no store")
else:
    print(f"  registered agents: {len(roster)}   with no store: {len(no_store)}")
for agent, why in drift:
    print(f"  DRIFT {agent} — {why}   (vector search paused; repair: openclaw memory index --agent {agent} --force)")
for agent in unbuilt:
    print(f"  UNBUILT {agent} — the store holds 0 index chunks   "
          f"(repair: openclaw memory index --agent {agent} --force)")
for agent in no_store:
    print(f"  UNBUILT {agent} — registered but has no agent memory store   "
          f"(repair: openclaw memory index --agent {agent} --force)")

bad = bool(drift or unbuilt or no_store)
with open(os.path.join(log_dir, "memory-index-check.jsonl"), "a") as fh:
    fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                         "total": len(stores), "indexed": indexed,
                         "registered": len(roster) if roster is not None else None,
                         "drifted": len(drift), "unbuilt": unbuilt,
                         "no_store": no_store,
                         "agents": [a for a, _ in drift]}) + "\n")
sys.exit(1 if bad else 0)
PYEOF
