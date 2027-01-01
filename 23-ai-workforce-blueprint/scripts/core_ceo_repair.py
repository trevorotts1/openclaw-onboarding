#!/usr/bin/env python3
"""Consolidation repair: the CEO role, one name per agent, delegation, memory,
per-head files and the Command Center board, all idempotent.

The converter (``core-company-convert.py``) calls these on every convert and on
``--apply --phase repair``. Every function is safe to run twice and on a box
that is already half converted. None of them registers a retired agent again,
deletes a folder, or writes outside the markers it owns.

The CEO is a ROLE above the eleven departments: the agent the owner's channel
reaches (``core_roster.resolve_ceo_id``), not the literal id ``main``.
"""
import datetime
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import sqlite3
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


roster = _load("cer_roster", "core_roster.py")
files = _load("cer_files", "core_agent_files.py")

CARRY_BEGIN = "<!-- CORE-05:BEGIN CARRIED:%s -->"
CARRY_END = "<!-- CORE-05:END CARRIED:%s -->"
INLINE_LIMIT = 4000          # bigger carried files keep an excerpt + a full copy
EXCERPT = 1500
KEPT_IDS = tuple(roster.KEPT_LABELS)
GENERAL_HEAD = roster.GENERAL_ID
MAIN_LABEL = "Main Agent"   # ``main`` once it is no longer the CEO


def table():
    return roster.department_table()


def _rows(cfg):
    return dict(roster.read_live_roster(cfg))


def _names(state):
    return roster._agent_names(state if isinstance(state, dict) else {})


def head_map(tbl=None):
    """{agent id: department row} for the shipped eleven heads."""
    tbl = tbl or table()
    return {str(d.get("agent") or "dept-%s" % k): d
            for k, d in (tbl.get("departments") or {}).items()}


# ─── names and delegation (criteria 1, 5, 6) ───────────────────────────────
def desired_names(cfg, state, tbl=None):
    """{id: name} the live shipped-default names should read as. Client names win."""
    tbl = tbl or table()
    rows = _rows(cfg)
    ceo = roster.resolve_ceo_id(cfg)
    names = _names(state)
    want = {}

    def live(aid):
        entry = rows.get(aid)
        return str(entry.get("name") or "") if isinstance(entry, dict) else ""

    if ceo in rows:
        want[ceo] = roster._effective_name(roster.ceo_display_name(names.get("ceo")), live(ceo), ceo)
    for key, dept in (tbl.get("departments") or {}).items():
        aid = str(dept.get("agent") or "dept-%s" % key)
        if aid in rows and aid != ceo:
            computed = roster.head_display_name(dept.get("label") or key, names.get(key))
            want[aid] = roster._effective_name(computed, live(aid), aid)
    for aid, label in roster.KEPT_LABELS.items():
        # A kept specialist is renamed only off a shipped placeholder: the
        # head's own "Head Of ..." label (the duplicate), its bare id, or a
        # blank. A client's own name stands.
        # is_shipped_default_name also covers "CEO / Master Orchestrator" left on
        # a kept agent by the older build (it would duplicate the CEO's name).
        if aid in rows and aid != ceo and roster.is_shipped_default_name(live(aid), aid):
            want[aid] = roster._effective_name(label, live(aid), aid)
    # The old converter named ``main`` the CEO. Once the CEO is another agent,
    # main must not keep that name (two agents on one name).
    if "main" in rows and ceo != "main" and _carries_ceo_name(live("main")):
        want["main"] = roster._effective_name(MAIN_LABEL, live("main"), "main")
    return want


def owned_ids(ceo, tbl=None):
    """Ids this repair may rename: the CEO, the eleven heads, the kept three and
    ``main`` (the old converter's CEO, which may still hold the CEO name)."""
    return {ceo, "main"} | set(head_map(tbl)) | set(KEPT_IDS)


def _carries_ceo_name(name):
    return str(name or "").strip().lower().startswith(roster.CEO_DISPLAY_NAME.lower())


def _fill_delegation(entry):
    """True when allowAgents was added. Never narrows or rewrites an existing one."""
    sub = entry.get("subagents")
    if sub is None:
        entry["subagents"] = {"allowAgents": ["*"]}
        return True
    if isinstance(sub, dict) and "allowAgents" not in sub:
        sub["allowAgents"] = ["*"]
        return True
    return False


def repair_cfg(cfg, state, tbl=None):
    """Mutate ``cfg``: CEO and head names, unique kept labels, allowAgents for
    every head. Returns the sorted ids it changed (the converter proves them)."""
    tbl = tbl or table()
    rows = _rows(cfg)
    ceo = roster.resolve_ceo_id(cfg)
    changed = set()
    for aid, name in desired_names(cfg, state, tbl).items():
        entry = rows.get(aid)
        if isinstance(entry, dict) and name and str(entry.get("name") or "") != name:
            entry["name"] = name
            changed.add(aid)
    # The owner's channel must have one default agent: the CEO, unless a
    # client already chose another default (never taken from them).
    # A box with explicit surface owners (agents.ownership) names the owner by
    # binding; a default marker there is a legacy key the gateway rejects.
    # The gateway rejects any default marker inside agents.entries, so only the list shape gets one.
    legacy = ((cfg.get("agents") or {}).get("ownership") != "explicit"
              and not isinstance((cfg.get("agents") or {}).get("entries"), dict))
    if legacy and isinstance(rows.get(ceo), dict) and not any(
            isinstance(e, dict) and e.get("default") is True for e in rows.values()):
        rows[ceo]["default"] = True
        changed.add(ceo)
    for aid in {ceo} | set(head_map(tbl)) | set(KEPT_IDS):
        entry = rows.get(aid)
        if isinstance(entry, dict) and _fill_delegation(entry):
            changed.add(aid)
    if _rebind_owner_channel(cfg, ceo, rows, tbl, state):
        changed.add(ceo)
    return sorted(changed)


def _state_dict(state):
    """Build state as a dict; a callable (e.g. box.st) is called, anything else is {}."""
    if callable(state):
        try:
            state = state()
        except Exception:  # noqa: BLE001 - an unreadable state carries no keep evidence
            return {}
    return state if isinstance(state, dict) else {}


def _kept_ids(state):
    """Lower-cased ids recorded as named keeps in build state keptAgents (D3),
    both in their stored form and with/without the dept- prefix (the roster's
    kept-id contract)."""
    out = set()
    for key in roster._kept_agent_ids(_state_dict(state)):
        key = str(key).strip().lower()
        if key:
            out.add(key)
            out.add(key[5:] if key.startswith("dept-") else "dept-" + key)
    return out


def _kept_owner_binding(cfg, rows, state):
    """The owner-channel binding that reaches a kept client front door, or None.

    A no-peer, wildcard-account binding (the _rebind_owner_channel account
    filter; a route-type wildcard counts — the client's front door is one)
    whose target is live and recorded in keptAgents."""
    kept = _kept_ids(state)
    if not kept:
        return None
    live = {str(k).lower() for k in rows}
    for b in (cfg.get("bindings") or ()):
        if not isinstance(b, dict) or not isinstance(b.get("match"), dict):
            continue
        match = b["match"]
        if any(match.get(k) for k in ("peer", "guildId", "teamId")):
            continue
        if str(match.get("accountId") or "*").lower() not in ("*", "default"):
            continue
        aid = str(b.get("agentId") or "").lower()
        if aid and aid in kept and aid in live:
            return b
    return None


def _rebind_owner_channel(cfg, ceo, rows, tbl, state=None):
    """A bound specialty that folded had its binding moved to a head, so no
    channel reaches the CEO: point the first account-level binding (Telegram
    first) back at the CEO. Only a binding naming a shipped head or kept id is
    touched; a client's own agent and a named keep in keptAgents never are."""
    if ceo not in rows:
        return False
    owner = [(0 if str((b.get("match") or {}).get("channel") or "").lower() == "telegram" else 1, i, b)
             for i, b in enumerate(cfg.get("bindings") or ())
             if isinstance(b, dict) and isinstance(b.get("match"), dict)
             and not any(b["match"].get(k) for k in ("peer", "guildId", "teamId"))
             and b.get("type") != "route"
             and str(b["match"].get("accountId") or "*").lower() in ("*", "default")]
    if not owner or any(str(b.get("agentId")) == ceo for _r, _i, b in owner):
        return False
    first = min(owner, key=lambda r: (r[0], r[1]))[2]
    if str(first.get("agentId") or "").lower() in _kept_ids(state):
        return False  # a named keep is the client's front door: never re-point it
    if str(first.get("agentId")) not in (set(head_map(tbl)) | set(KEPT_IDS)):
        return False
    first["agentId"] = ceo
    return True


def duplicate_names(cfg):
    seen = {}
    for aid, entry in _rows(cfg).items():
        name = str(entry.get("name") or "").strip().lower() if isinstance(entry, dict) else ""
        if name:
            seen.setdefault(name, []).append(aid)
    return sorted((n, sorted(ids)) for n, ids in seen.items() if len(ids) > 1)


def completion_path(cfg, head_id, state=None):
    """(ok, why): can ``head_id`` hand a finished task to the CEO, and does the
    CEO reach the owner? Owner channel -> CEO -> head and head -> CEO.
    A kept client front door (keptAgents) on an owner-channel binding is the
    owner reach, the same as a binding straight to the CEO."""
    rows = _rows(cfg)
    ceo = roster.resolve_ceo_id(cfg)
    if ceo not in rows:
        return False, "no CEO agent is registered"
    if head_id not in rows:
        return False, "%s is not registered" % head_id
    tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else {}
    a2a = tools.get("agentToAgent") if isinstance(tools.get("agentToAgent"), dict) else {}
    allow = a2a.get("allow")
    sessions = tools.get("sessions") if isinstance(tools.get("sessions"), dict) else {}
    if a2a.get("enabled") is not True:
        return False, "tools.agentToAgent is not enabled"
    if isinstance(allow, list) and "*" not in allow and not {ceo, head_id} <= set(map(str, allow)):
        return False, "agentToAgent.allow excludes the CEO or %s" % head_id
    if sessions.get("visibility") != "all":
        return False, "tools.sessions.visibility is not all"

    def allows(src, dst):
        sub = rows[src].get("subagents") if isinstance(rows[src].get("subagents"), dict) else {}
        listed = sub.get("allowAgents")
        return isinstance(listed, list) and ("*" in listed or dst in listed)

    if not allows(ceo, head_id):
        return False, "the CEO may not delegate to %s" % head_id
    if not allows(head_id, ceo):
        return False, "%s may not report to the CEO" % head_id
    owner = [b for b in (cfg.get("bindings") or ())
             if isinstance(b, dict) and not (b.get("match") or {}).get("peer")]
    if owner and not any(str(b.get("agentId")) == ceo for b in owner) \
            and _kept_owner_binding(cfg, rows, state) is None:
        return False, "no owner-channel binding reaches the CEO %s" % ceo
    return True, "ok"


def completion_messages(cfg, head_id, card, state=None):
    """The messages a head's finished card produces, from the box's own wiring.

    One into the CEO's session (``agent:<ceo>:main``, the shape Command Center's
    requester-session uses) and one to the owner on the channel the CEO's
    owner-binding reaches. Empty if ``completion_path`` fails: a head that may not
    report produces nothing, never a second or a misrouted message. A model of
    the delivery graph, not a live send (that needs a gateway and Command Center).
    """
    ok, _why = completion_path(cfg, head_id, state=state)
    if not ok:
        return []
    ceo = roster.resolve_ceo_id(cfg)
    owner = [b for b in (cfg.get("bindings") or ())
             if isinstance(b, dict) and not (b.get("match") or {}).get("peer")]
    bind = next((b for b in owner if str(b.get("agentId")) == ceo), None)
    via = ceo
    if bind is None:
        bind = _kept_owner_binding(cfg, _rows(cfg), state) or {}
        via = str(bind.get("agentId") or ceo)
    match = bind.get("match") or {}
    return [
        {"to": "ceo-session", "session": "agent:%s:main" % ceo, "from": head_id, "card": card},
        {"to": "owner", "channel": match.get("channel"), "account": match.get("accountId"),
         "via": via, "from": head_id, "card": card},
    ]


def problems(cfg, state, tbl=None):
    """Everything that stops the marker: [] means the converted state is consistent."""
    tbl = tbl or table()
    rows = _rows(cfg)
    ceo = roster.resolve_ceo_id(cfg)
    out = []
    if ceo not in rows:
        return ["no CEO agent registered"]
    if not str(rows[ceo].get("name") or "").strip() or str(rows[ceo].get("name")).strip() == ceo:
        out.append("ceo-unnamed:%s" % ceo)
    elif roster.is_shipped_default_name(rows[ceo].get("name"), ceo) and not _carries_ceo_name(rows[ceo].get("name")):
        # e.g. the "Master Orchestrator Desk" or "Head Of ..." label on the agent the owner talks to
        out.append("ceo-label:%s" % ceo)
    for name, ids in duplicate_names(cfg):
        # Only ids this repair owns (the CEO, the eleven heads, the kept three)
        # can be renamed; a client's own agent never is, so a clash with one is
        # reported by duplicate_names() but never blocks the marker.
        owned = owned_ids(ceo, tbl)
        if all(i in owned for i in ids) and any(
                roster.is_shipped_default_name((rows.get(i) or {}).get("name"), i) for i in ids):
            out.append("duplicate-name:%s:%s" % (name, ",".join(ids)))
    for aid in sorted(head_map(tbl)):
        if aid in rows and aid != ceo:
            ok, why = completion_path(cfg, aid, state=state)
            if not ok:
                out.append("completion-path:%s:%s" % (aid, why))
    for aid in sorted(set(KEPT_IDS) | {ceo}):
        entry = rows.get(aid)
        sub = entry.get("subagents") if isinstance(entry, dict) else None
        if isinstance(entry, dict) and (sub is None or (isinstance(sub, dict) and "allowAgents" not in sub)):
            out.append("delegation-missing:%s" % aid)
    return out


# ─── carry folded agents' memory into the right head's MEMORY.md (criterion 9) ─
def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ─── one resolver (unit E2); local fallback until core_roster.resolve_ours lands ─
_CC_PREFIXES = ("dept-", "cc-", "healer-", "brainstorming-buddy-")
_CC_SUFFIXES = ("-dept",)
_CC_JUNK_NAMES = frozenset({"departments", "company", "total-departments", "total-roles",
                            "memory", "identity-archive", "no-custom-teams", "runs"})
_CC_JUNK_RES = tuple(re.compile(p) for p in (
    r"-bak(-|$)", r"-backup(-|$)", r"-copy(-|$)", r"-old$", r"-v[0-9]+$", r"[0-9]{8}"))
# Names proven on the Dec 21 boxes; unit E's department-aliases.json owns the full map.
CC_ALIASES = {
    "tech": "quality-reliability", "it-tech": "quality-reliability",
    "app": "technology-automation", "web": "technology-automation",
    "webdev": "web-development", "appdev": "app-development",
    "partnerships-bd": "sales-partnerships", "government-contracting": "sales-partnerships",
    "tax": "finance-legal", "risk-compliance": "finance-legal", "finance-ops": "finance-legal",
    "client-success": "customer-success", "exec-leadership": "leadership-planning",
}


def _standard_agent_ids(tbl):
    return {"main", "dept-ceo", "remote-rescue", roster.DESK_AGENT, GENERAL_HEAD} \
        | set(KEPT_IDS) | set(head_map(tbl))


def _ours_local(agent_id, tbl, aliases=None):
    """E2's contract: {"kind": standard|old|junk|None, "group": id|None, "name": normalised}."""
    raw = str(agent_id or "").strip().lower()

    def junk(name):
        return name in _CC_JUNK_NAMES or any(rx.search(name) for rx in _CC_JUNK_RES)

    if junk(raw):
        return {"kind": "junk", "group": "general", "name": raw}
    name = raw
    for prefix in _CC_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    for suffix in _CC_SUFFIXES:
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    name = re.sub(r"-\d+$", "", name)
    if junk(name):
        return {"kind": "junk", "group": "general", "name": name}
    if raw in _standard_agent_ids(tbl) or name in _standard_agent_ids(tbl):
        return {"kind": "standard", "group": None, "name": name}
    found = roster.department_for_specialty(name, tbl)
    if found:
        return {"kind": "old", "group": found[0], "name": name}
    alias = dict(CC_ALIASES)
    if isinstance(aliases, dict):
        alias = {str(k).lower(): str(v).lower() for k, v in aliases.items()}
    target = alias.get(name) or alias.get(raw)
    if target:
        tgt = str(target).strip().lower()
        for prefix in _CC_PREFIXES:
            if tgt.startswith(prefix):
                tgt = tgt[len(prefix):]
                break
        found = roster.department_for_specialty(tgt, tbl)
        if found:
            return {"kind": "old", "group": found[0], "name": name}
        if tgt in (tbl.get("departments") or {}):
            return {"kind": "old", "group": tgt, "name": name}
    return {"kind": None, "group": None, "name": name}


def _resolve_ours(agent_id, tbl=None, aliases=None):
    """core_roster.resolve_ours when that (unit E2) exists; otherwise the same contract locally."""
    tbl = tbl or table()
    fn = getattr(roster, "resolve_ours", None)
    if callable(fn):
        try:
            try:
                info = fn(agent_id, table=tbl, aliases=aliases)
            except TypeError:
                info = fn(agent_id)
        except Exception:  # noqa: BLE001 - a broken resolver falls back to ours
            info = None
        if isinstance(info, dict) and "kind" in info:
            return {"kind": info.get("kind"), "group": info.get("group"), "name": info.get("name")}
    return _ours_local(agent_id, tbl, aliases)


def _head_for(agent_id, tbl):
    """The head a retired/old id folds into (one resolver, Fable Dec 21 E2).

    Calls core_roster.resolve_ours via core_roster._head_for so a fold and the
    Command Center reconcile can never disagree (a patched converter _head_for
    did not reach this module before)."""
    sid = str(agent_id)
    if sid in KEPT_IDS or sid in head_map(tbl):
        return ""
    info = _resolve_ours(sid, tbl)
    if info.get("kind") == "standard":
        return ""
    group = info.get("group")
    if not group:
        return GENERAL_HEAD if info.get("kind") == "junk" else ""
    if group == "general":
        return GENERAL_HEAD
    return str((head_map(tbl).get(group) or {}).get("agent") or ("dept-%s" % group))


def _memory_files(src):
    out = []
    for path in sorted(Path(src).rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(src)
        if path.name == "MEMORY.md" or ("memory" in rel.parts[:-1] and path.suffix in (".md", ".txt")):
            out.append((str(rel), path))
    return out


def retired_sources(root, cfg, receipt=None):
    """{agent id: folder} for folded agents whose own folder still holds memory:
    agents-retired/<id>, plus a receipt-retired id's agents/<id> that is not live."""
    root = Path(root)
    live = {k.lower() for k in _rows(cfg)}
    found = {}
    base = root / "agents-retired"
    if base.is_dir():
        for child in sorted(base.iterdir()):
            if child.is_dir() and not child.is_symlink() and not child.name.startswith("."):
                found[child.name] = child
    for row in ((receipt or {}).get("retired") or ()):
        aid = str(row.get("id") or "") if isinstance(row, dict) else ""
        folder = root / "agents" / aid
        if aid and aid.lower() not in live and aid not in found and folder.is_dir() and not folder.is_symlink():
            found[aid] = folder
    return found


# The converter installs these so every write stays under the given root
# (a copy's config may still name the live home's absolute workspace).
HEAD_WS = None   # callable(head_id) -> Path | None
CEO_WS = None    # callable() -> Path | None


def head_workspace(cfg, head_id):
    if HEAD_WS is not None:
        path = HEAD_WS(head_id)
        return Path(path) if path else None
    entry = _rows(cfg).get(head_id)
    ws = entry.get("workspace") if isinstance(entry, dict) else None
    return Path(os.path.expanduser(str(ws))) if ws else None


def carry_block(agent_id, head_label, items):
    lines = [CARRY_BEGIN % agent_id,
             "## Carried memory: %s (folded into %s)" % (agent_id, head_label)]
    for rel, digest, body, copy in items:
        lines.append("### %s (sha256 %s)" % (rel, digest[:16]))
        if copy:
            lines.append("Full copy: %s" % copy)
        lines.append(body.rstrip())
    lines.append(CARRY_END % agent_id)
    return "\n".join(lines) + "\n"


def _put_block(path, begin, end, rendered):
    """Create, replace between our markers, or append. Text outside never changes.
    Returns created|updated|appended|unchanged."""
    path = Path(path)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return "created"
    current = path.read_text(encoding="utf-8", errors="replace")
    start, stop = current.find(begin), current.find(end)
    if start >= 0 and stop > start:
        merged = current[:start] + rendered.strip() + current[stop + len(end):]
        status = "updated"
    else:
        merged = current.rstrip("\n") + "\n\n" + rendered if current.strip() else rendered
        status = "appended"
    if merged == current:
        return "unchanged"
    path.write_text(merged, encoding="utf-8")
    files.record_rewrite(path, current, merged)
    return status


def carry_memories(root, cfg, state, receipt=None, tbl=None):
    """Write every retired agent's memory into its head's MEMORY.md carried block.
    Returns [{id, head, files}] for what is now carried (all of it, idempotent)."""
    tbl = tbl or table()
    root = Path(root)
    done = []
    for agent_id, folder in retired_sources(root, cfg, receipt).items():
        head = _head_for(agent_id, tbl)
        ws = head_workspace(cfg, head) if head else None
        memory_files = _memory_files(folder)
        if not head or ws is None or not ws.is_dir() or not memory_files:
            continue
        label = str(head_map(tbl).get(head, {}).get("label") or head)
        items = []
        for rel, path in memory_files:
            text = path.read_text(encoding="utf-8", errors="replace")
            copy = ""
            if len(text) > INLINE_LIMIT:
                dst = root / "workspace" / "memory" / "r1-carry" / head / agent_id / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.is_file() or dst.read_bytes() != path.read_bytes():
                    shutil.copyfile(str(path), str(dst))
                copy = str(dst)
                body = text[:EXCERPT].rstrip() + "\n[excerpt; the full text is the copy above]"
            else:
                body = text
            items.append((rel, _sha(text), body, copy))
        rendered = carry_block(agent_id, label, items)
        _put_block(ws / "MEMORY.md", CARRY_BEGIN % agent_id, CARRY_END % agent_id, rendered)
        done.append({"id": agent_id, "head": head, "files": [i[0] for i in items]})
    return done


def memory_carried(root, cfg, agent_id, folder=None, tbl=None):
    """True when every memory file of retired ``agent_id`` is in its head's MEMORY.md.
    No memory to carry also reads True. This is the sweep's gate (criterion 9)."""
    tbl = tbl or table()
    folder = Path(folder) if folder else Path(root) / "agents-retired" / agent_id
    memory_files = _memory_files(folder) if folder.is_dir() else []
    if not memory_files:
        return True
    head = _head_for(agent_id, tbl)
    ws = head_workspace(cfg, head) if head else None
    if ws is None or not (ws / "MEMORY.md").is_file():
        return False
    text = (ws / "MEMORY.md").read_text(encoding="utf-8", errors="replace")
    if CARRY_BEGIN % agent_id not in text:
        return False
    return all(("sha256 %s" % _sha(p.read_text(encoding="utf-8", errors="replace"))[:16]) in text
               for _rel, p in memory_files)


# ─── per-head and CEO files (criterion 8) ──────────────────────────────────
SCOPE = "SCOPE"


def _scope_markers(kind):
    return ("<!-- CORE-05:BEGIN %s-%s -->" % (SCOPE, kind), "<!-- CORE-05:END %s-%s -->" % (SCOPE, kind))


def _scope_text(kind, dept, display, ceo_name, peers, library):
    folded = ", ".join(str(x) for x in (dept.get("specialties") or ())) or "none"
    lines = []
    if kind == "IDENTITY":
        lines += ["## Scope (consolidated)",
                  "Departments folded into mine: %s." % folded,
                  "I report to %s. I never message the owner; the CEO does." % ceo_name,
                  "Hand-offs: work outside my scope goes to the CEO, who routes it to: %s." % peers]
    elif kind == "SOUL":
        lines += ["## How I work with what I own",
                  "SOPs, roles and libraries I own: %s." % library,
                  "Each specialty folder holds its procedures; I open the folder, pick the role, follow its how-to.",
                  "When a task is finished I report the result to %s, not to the owner." % ceo_name]
    else:
        lines += ["## Scope index",
                  "Folded departments: %s." % folded,
                  "Memory carried from folded agents is in the CARRIED sections of this file."]
    return "\n".join(lines) + "\n"


def regenerate_files(root, cfg, state, tbl=None):
    """Rewrite each live head's IDENTITY/SOUL/MEMORY from the table plus its folded
    departments; the CEO's three files list all heads and scopes. AGENTS/TOOLS/USER
    are never touched here: they stay ONE shared copy. Returns {path: word}."""
    tbl = tbl or table()
    rows = _rows(cfg)
    ceo = roster.resolve_ceo_id(cfg)
    names = desired_names(cfg, state, tbl)
    live_name = lambda aid: str((rows.get(aid) or {}).get("name") or names.get(aid) or aid)  # noqa: E731
    ceo_name = names.get(ceo) or live_name(ceo)
    heads = head_map(tbl)
    peers = ", ".join("%s (%s)" % (d.get("label"), live_name(a)) for a, d in sorted(heads.items()) if a in rows)
    out = {}
    for aid, dept in sorted(heads.items()):
        ws = head_workspace(cfg, aid)
        if aid not in rows or aid == ceo or ws is None or not ws.is_dir():
            continue
        display = names.get(aid) or live_name(aid)
        # General's workspace is the real general-task specialty folder: its
        # MEMORY.md is client memory under the moved-digest proof, never stamped.
        general = aid == GENERAL_HEAD
        try:
            out.update(files.write_head_files(dept, ws, display))
        except Exception as exc:  # noqa: BLE001 - named, never silent
            out[str(ws)] = "error: %s" % exc
            continue
        library = ", ".join(files.library(dept, ws)) or "none yet"
        for kind, fname in (("IDENTITY", "IDENTITY.md"), ("SOUL", "SOUL.md"), ("MEMORY", "MEMORY.md")):
            if general and kind == "MEMORY":
                continue
            begin, end = _scope_markers(kind)
            body = begin + "\n" + _scope_text(kind, dept, display, ceo_name, peers, library) + end + "\n"
            out[str(ws / fname) + "#scope"] = _put_block(ws / fname, begin, end, body)
    ws = Path(CEO_WS()) if CEO_WS is not None and CEO_WS() else head_workspace(cfg, ceo)
    if ws is not None and ws.is_dir():
        scopes = "\n".join("- %s (%s): %s" % (d.get("label"), live_name(a), d.get("charter"))
                           for a, d in sorted(heads.items()) if a in rows)
        for kind, fname in (("IDENTITY", "IDENTITY.md"), ("SOUL", "SOUL.md"), ("MEMORY", "MEMORY.md")):
            begin, end = _scope_markers(kind)
            body = "\n".join([begin, "## %s: my departments" % ceo_name,
                              "I am the CEO / Master Orchestrator, above the departments. The heads and scopes:",
                              scopes, end]) + "\n"
            if fname == "IDENTITY.md" and not (ws / fname).is_file():
                body = "# %s\n\n%s" % (ceo_name, body)
            out[str(ws / fname)] = _put_block(ws / fname, begin, end, body)
        # An already-stamped CEO SOUL block is refreshed (it once claimed a spawn
        # tool the CEO's allow list never carried); one never stamped is left to
        # core_files, which owns first stamping.
        soul = ws / "SOUL.md"
        text = soul.read_text(encoding="utf-8", errors="replace") if soul.is_file() else ""
        if files.BLOCK % files.CEO_BLOCK in text:
            goals = re.search(r"\*\*The owner's goals:\*\* (.*)", text)
            when = re.search(r"once a day at (.*?), never twice", text)
            goal_text = goals.group(1).strip() if goals else ""
            try:
                out[str(soul) + "#ceo-block"] = files.write_ceo_soul(
                    soul, "" if goal_text == "none recorded yet" else goal_text,
                    when.group(1) if when else "the morning report time",
                    [{"department": d.get("id"), "name": live_name(a)}
                     for a, d in sorted(heads.items()) if a in rows])
            except Exception as exc:  # noqa: BLE001 - named, never silent
                out[str(soul) + "#ceo-block"] = "error: %s" % exc
    return out


# ─── Command Center board (criterion 4) ────────────────────────────────────
class BoardUnproven(RuntimeError):
    """More than one board could be the live one and nothing says which: none may be written."""

# Where a board nobody names has been found on a box, besides resolve_db.py's own layouts.
_BOARD_SPOTS = ("~/.openclaw/data/mission-control.db", "~/.openclaw/data/openclaw.db",
                "~/.openclaw/workspace/mission-control.db", "~/.openclaw/workspace/openclaw.db",
                "~/command-center/data/mission-control.db")
_BOARD_TABLES = {"workspaces", "agents", "tasks"}
_APP_NAMES = ("mission-control", "command-center", "blackceo-command-center")  # package.json names of the app
_APP_OF = {}        # real board path -> the install dir that opened or named it
_OPEN_BOARDS = {}   # (home, root) -> (when, boards, working directories): one scan serves a run's many lookups
# Where a service that starts at boot is registered: this account's folders, then the whole machine's.
_UNIT_DIRS = ("~/Library/LaunchAgents", "~/.config/systemd/user",
              "/Library/LaunchAgents", "/Library/LaunchDaemons", "/etc/systemd/system")
_CC_NAMED = re.compile(r"(?<![a-z0-9])(?:%s|watchdog-cc)(?![a-z0-9])" % "|".join(_APP_NAMES), re.I)
# commandCenter* build-state fields written BEFORE an install lands anything: the address asked for
# (interview-launch.py seeds it with the identity), the product name, why an install failed, pm2 installed.
_CC_NOT_YET = ("commandCenterUrl", "commandCenterName", "commandCenterFailureReason", "commandCenterPhase1Done")

def _at(root, raws):
    """Each ``~/`` path under this HOME and under the root's own home (/data on a container box)."""
    homes = list(dict.fromkeys([Path.home(), Path(root).parent]))
    return list(dict.fromkeys(p for raw in raws for p in (
        [h / raw[2:] for h in homes] if raw.startswith("~/") else [Path(raw)])))

def _has_tables(path, want):
    try:
        if not path.is_file() or not path.stat().st_size:
            return False
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            return want <= {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            db.close()
    except (OSError, sqlite3.Error):
        return False

def _stat(path):
    """os.stat, or None when nothing is there. A place that cannot be read raises: never "nothing"."""
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        if os.path.islink(path):
            raise OSError("a link to something that is not there")
        return None

def _app_sign(folder):
    """Which file says ``folder`` is the Command Center app, or "". A file any program can have counts
    by its content; by its name alone only in a folder called after the app that no other program's
    package.json claims. So a container's own /app is not it."""
    def read(name):
        return Path(folder, name).read_text(encoding="utf-8", errors="replace") if _stat(Path(folder, name)) else None

    package = json.loads(read("package.json") or "{}")
    name = package.get("name") if isinstance(package, dict) else None
    if name in _APP_NAMES:
        return "package.json"
    if re.search(r"(?m)^\s*url\s*=.*blackceo-command-center", read(".git/config") or ""):
        return "git remote"
    for file, own in (("ecosystem.config.cjs", _CC_NAMED), (".env.local", re.compile(r"(?m)^\s*(?:export\s+)?MC_[A-Z]"))):
        text = read(file)
        if text is not None and (own.search(text) or (not name and Path(folder).name in _APP_NAMES)):
            return file
    return ""

def _app_dirs(root):
    """The Command Center install dirs on this box: a known folder holding the app's own files."""
    def ours(d):
        try:
            return bool(_app_sign(d))
        except (OSError, ValueError):  # not readable: still a candidate, the board decides
            return any((d / f).is_file() for f in ("package.json", "ecosystem.config.cjs", ".env.local"))
    return [d for d in _at(root, CC_APP_CANDIDATES) if ours(d)]

def _lsof(*args):
    tool = shutil.which("lsof") or "/usr/sbin/lsof"
    out = subprocess.run([tool, "-a", "-nP", "-Fpn"] + list(args), capture_output=True, text=True, timeout=20).stdout
    pid = ""
    for line in out.splitlines():
        if line[:1] == "p":
            pid = line[1:]
        elif line[:1] == "n":
            yield pid, line[1:]

def _cwds():
    """{pid: working directory} of every process this account can read."""
    if not os.path.isdir("/proc/self/fd"):
        return dict(_lsof("-u", str(os.getuid()), "-d", "cwd"))
    rows = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            rows[pid] = os.readlink("/proc/%s/cwd" % pid)
        except OSError:
            continue  # it just ended; or, shortcut: another account's, seen only by its folder, service file or record
    return rows

def _open_boards(root):
    """[(board, pid, install dir)] the RUNNING Command Center holds open. A process counts by its
    working directory (an install dir of the app under this box's home), never by its name: the
    OpenClaw gateway is another process with databases of its own. Read-only; an unreadable process
    list is an empty answer here, and never proof that no app runs (``cc_presence``)."""
    key = (str(Path.home()), str(root))
    if key in _OPEN_BOARDS and time.monotonic() - _OPEN_BOARDS[key][0] < 20:
        return _OPEN_BOARDS[key][1]
    known = {os.path.realpath(d) for d in _app_dirs(root)}
    homes = [os.path.realpath(h) + os.sep for h in (Path.home(), Path(root).parent)]

    def is_app(cwd):
        cwd = os.path.realpath(cwd)
        if cwd in known:
            return any(os.path.isfile(os.path.join(cwd, f)) for f in ("package.json", "ecosystem.config.cjs"))
        try:
            return any(cwd.startswith(h) for h in homes) and json.loads(
                Path(cwd, "package.json").read_text(encoding="utf-8")).get("name") in _APP_NAMES
        except (OSError, ValueError, AttributeError):
            return False

    found, cwds = [], {}
    try:
        cwds = _cwds()
        apps = {pid: cwd for pid, cwd in cwds.items() if is_app(cwd)}
        if os.path.isdir("/proc/self/fd"):
            for pid, cwd in apps.items():
                try:
                    found += [(pid, cwd, os.readlink("/proc/%s/fd/%s" % (pid, fd)))
                              for fd in os.listdir("/proc/%s/fd" % pid)]
                except OSError:
                    continue  # it just ended, or its files are another user's
        elif apps:
            found = [(pid, apps.get(pid, ""), name) for pid, name in _lsof("-p", ",".join(sorted(apps)))]
    except (OSError, AttributeError, subprocess.SubprocessError):
        found = []
    rows = {}
    for pid, cwd, name in found:
        path = Path(name)
        if name.startswith("/") and os.path.realpath(name) not in rows and _has_tables(path, _BOARD_TABLES):
            rows[os.path.realpath(name)] = (path, pid, Path(cwd))
    _OPEN_BOARDS[key] = (time.monotonic(), list(rows.values()), cwds)
    return _OPEN_BOARDS[key][1]

def board_choice(root):
    """{"path", "rule", "also"}: the board the running Command Center opened, and how we know; None
    when this box has none. ``also`` lists the other boards seen. The file's NAME decides nothing.

    In order: DASHBOARD_DB_PATH / DATABASE_PATH in our own environment; the file a running Command
    Center holds open; the app's own configuration (an install dir's .env.local, then the default
    its ecosystem.config.cjs starts it on); the one populated board in the known layouts. Two boards
    nothing tells apart raise BoardUnproven: a stale copy is never written. Boards are compared by
    real path, so a symlink and its target are one."""
    shared = HERE.parent.parent / "shared-utils" / "resolve_db.py"
    if not shared.is_file():
        return None
    res, real = _load_path("cer_resolve_db", shared), os.path.realpath
    for key in ("DASHBOARD_DB_PATH", "DATABASE_PATH"):
        path = Path(os.path.expanduser(os.environ.get(key, "").strip()))
        if str(path) != "." and path.is_file():
            return {"path": path, "rule": "environment %s" % key, "also": []}
    dirs, board = _app_dirs(root), {"workspaces"}
    open_now = {real(p): (p, "open in the running Command Center (pid %s)" % pid, app)
                for p, pid, app in _open_boards(root)}
    told, usual, seen = {}, {}, {}
    for d in dirs:
        path = res._env_local_db(d)
        if path and path.is_file():
            told.setdefault(real(path), (path, "%s/.env.local" % d, d))
        path = d.parent / "data" / "mission-control.db"
        if not _has_tables(path, board) and not (d / "ecosystem.config.cjs").is_file():
            path = d / "mission-control.db"  # started without the ecosystem file the app opens its own folder's
        if _has_tables(path, board):
            usual.setdefault(real(path), (path, "the default of %s" % d, d))
    for path in [b() for b in res._LAYOUT_CANDIDATES] + _at(root, _BOARD_SPOTS) + [d / "mission-control.db" for d in dirs]:
        for p in (path, path.with_name("openclaw.db")):
            if _has_tables(p, board):
                seen.setdefault(real(p), (p, "the only board on this box", next((d for d in dirs if d == p.parent), None)))
    everything = {**seen, **usual, **told, **open_now}
    picks = open_now or told or usual or seen
    if len(picks) > 1 and set(picks) & set(told):
        picks = {k: v for k, v in picks.items() if k in told}  # two open boards: the configured one is the app's
    if picks is usual:  # nobody NAMED it: a board called openclaw.db beside it may be the live one
        picks = {**usual, **{k: v for k, v in seen.items()
                             if v[0].name == "openclaw.db" and any(v[0].parent == u[0].parent for u in usual.values())}}
    if len(picks) > 1:
        raise BoardUnproven("%d Command Center boards and nothing says which one the app opened: %s"
                            % (len(picks), ", ".join(sorted(str(v[0]) for v in picks.values()))))
    if not picks:
        path = res.resolve_cc_db()  # a Command Center that has not migrated yet
        return {"path": path, "rule": "install layout", "also": []} \
            if str(path) not in ("", ".") and path.is_file() else None
    (key, (path, rule, app)), = picks.items()
    if app is not None:
        _APP_OF[key] = app
    return {"path": path, "rule": rule, "also": sorted(str(v[0]) for k, v in everything.items() if k != key)}

def cc_presence(root):
    """Which case this box is in: {"case", "why", "choice", "looked", "empty"}.

    board     ``board_choice`` identified one board (``choice``).
    none      this box has no Command Center. That needs positive proof of ALL of these: no app folder at
              any place this repository knows, no service (a process working in one, a launchd or systemd
              unit, a pm2 app), no non-empty database file at any board place, and no record of an install,
              here or outside this container. ``looked`` says what was read.
    unproven  anything else, a place that could not be read included. ``why`` names every reason.

    ``empty`` lists 0-byte database files: not databases, but named. Read-only: files only, no pm2 or
    launchctl command, nothing created. It stays inside this box's own home and root, as ``_open_boards``
    does. From pm2's files only app names are taken, from .env.local only which keys exist."""
    out = {"case": "unproven", "why": "", "choice": None, "looked": "", "empty": []}
    shared = HERE.parent.parent / "shared-utils" / "resolve_db.py"
    if not shared.is_file():
        out["why"] = "%s is missing, so the places a board can be in are not known" % shared
        return out
    try:
        out["choice"] = board_choice(root)
    except Exception as exc:  # noqa: BLE001 - a lookup that failed proves nothing
        out["why"] = "board lookup failed: %s" % exc
        return out
    if out["choice"]:
        out["case"] = "board"
        return out
    res, root, real, said = _load_path("cer_resolve_db", shared), Path(root), os.path.realpath, []
    homes = tuple(real(h) + os.sep for h in (Path.home(), root.parent))
    layouts = [b() for b in tuple(res._LAYOUT_CANDIDATES) + tuple(res._LATER_LAYOUTS)]
    pins = {k: Path(os.path.expanduser(os.environ[k].strip()))
            for k in ("CC_APP_DIR", "BLACKCEO_COMMAND_CENTER_ROOT") if os.environ.get(k, "").strip()}
    places = list(dict.fromkeys(list(pins.values()) + _at(root, CC_APP_CANDIDATES)
                                + [root / "command-center", root / "workspaces" / "command-center"]
                                + [d() for d in res._CC_APP_DIRS + res._LATER_APP_DIRS] + [p.parent for p in layouts]))

    def attempt(what, look):
        """One look. A place that cannot be read is said, never taken for "nothing there"."""
        try:
            return look()
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            said.append("%s could not be read (%s)" % (what, exc))
            return None

    # 1. an app folder
    signs = {d: attempt(d, lambda: _stat(d) and _app_sign(d)) for d in places}
    said += ["an app folder is at %s (%s)" % (d, s) for d, s in signs.items() if s]
    said += ["%s names %s and no app is there" % (k, d) for k, d in pins.items() if not signs[d]]

    # 2. a database file
    boards = layouts + _at(root, _BOARD_SPOTS) + [p for d in places for p in (
        d / "mission-control.db", d / "data" / "mission-control.db", d.parent / "data" / "mission-control.db")]
    boards = list(dict.fromkeys(q for p in boards for q in (p, p.with_name("openclaw.db"))))
    for path in boards:
        there = attempt(path, lambda: _stat(path))
        if there and there.st_size:
            said.append("a database file is left at %s" % path)
        elif there:
            out["empty"].append(str(path))

    # 3. a service: a process in an app folder, a boot service file, a pm2 app
    _open_boards(root)
    cwds = _OPEN_BOARDS[(str(Path.home()), str(root))][2]
    if str(os.getpid()) not in cwds:  # the control: our own process is on every list that was read
        said.append("the process list could not be read")
    known = {real(d) for d in places if d.name in _APP_NAMES}
    for cwd, pid in {real(re.sub(r" \(deleted\)$", "", c)): p for p, c in cwds.items()}.items():
        if cwd not in known and not cwd.startswith(homes):
            continue
        try:
            sign = _app_sign(cwd) if os.path.isdir(cwd) else "a folder that is gone" if cwd in known else ""
        except (OSError, ValueError) as exc:  # some other program's folder, unless its path names the app
            sign = str(exc) if _CC_NAMED.search(cwd) else ""
        if sign:
            said.append("process %s works in the app folder %s (%s)" % (pid, cwd, sign))
    import pwd
    try:
        login = real(pwd.getpwuid(os.getuid()).pw_dir) + os.sep
    except KeyError:  # a container account with no entry: HOME is all there is
        login = homes[0]
    units = 0
    for d in _at(root, _UNIT_DIRS):
        mine = real(d).startswith(homes)
        for file in attempt(d, lambda: sorted(os.listdir(d)) if _stat(d) else ()) or ():
            if not file.endswith((".plist", ".service")):
                continue
            units += 1
            try:
                text = (d / file).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                text = ""  # a machine-wide unit only root may read is judged by its name
                if mine:
                    said.append("the service file %s could not be read (%s)" % (d / file, exc))
            # a machine-wide unit is this box's when it points into it, or when this is the account's real home
            if _CC_NAMED.search(file + "\n" + text) and (
                    mine or login in homes or any(h in text for h in homes)):
                said.append("the service file %s is the Command Center's" % (d / file))
    pm2_homes = [Path(os.environ["PM2_HOME"])] if os.environ.get("PM2_HOME") else []
    for d in dict.fromkeys(pm2_homes + _at(root, ("~/.pm2", "~/.openclaw/.pm2")) + [root / ".pm2"]):
        def names():  # names only: the dump also holds every app's environment
            got = {re.sub(r"-\d+\.pid$", "", f) for f in (os.listdir(d / "pids") if _stat(d / "pids") else ())}
            if _stat(d / "dump.pm2"):
                got |= {app.get("name") for app in json.loads((d / "dump.pm2").read_text(encoding="utf-8"))}
            return sorted(got & set(_APP_NAMES))
        said += ["pm2 lists the app %s (%s)" % (n, d) for n in attempt("pm2's list in %s" % d, names) or ()]

    # 4. a record of an install, here or on another machine
    said += ["%s names a database that is not there" % k for k in ("DASHBOARD_DB_PATH", "DATABASE_PATH")
             if os.environ.get(k, "").strip()]

    def marker():  # update-skills.sh writes it: state=absent when it finds no checkout
        path = root / "skills" / ".command-center-state"
        row = dict(x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x) \
            if _stat(path) else {"state": "absent"}
        if not (row.get("state") or row.get("dir")):
            raise ValueError("neither state= nor dir=")
        if row.get("state") != "absent":
            said.append("the updater's marker says one is installed (state=%s dir=%s)" % (row.get("state"), row.get("dir")))

    def build_state():  # run-full-install.sh writes these fields as it installs
        path = root / "workspace" / ".workforce-build-state.json"
        state = json.loads(path.read_text(encoding="utf-8")) if _stat(path) else {}
        claims = sorted(k for k, v in state.items() if k.startswith("commandCenter") and v and k not in _CC_NOT_YET
                        and (k, v) not in (("commandCenterStatus", "pending"), ("commandCenterStatus", "failed")))
        if claims:
            said.append("the build state says one is %s (%s)" % (
                "hosted on another machine" if state.get("commandCenterHosting") == "remote" else "installed", ", ".join(claims)))

    attempt("the updater's marker .command-center-state", marker)
    attempt("the build state .workforce-build-state.json", build_state)
    out["looked"] = ("%d app folders, %d database places, %d running processes, %d service files, pm2's saved list, "
                     "the updater's marker, the build state" % (len(places), len(boards), len(cwds), units))
    out["case"], out["why"] = ("unproven", "; ".join(dict.fromkeys(said))) if said else ("none", "")
    return out

def find_cc_db(root, state=None):
    """The board the running Command Center opens (``board_choice``), or None when there is none.
    Raises BoardUnproven when two boards cannot be told apart."""
    found = board_choice(root)
    return found["path"] if found else None

def _cols(db, table_name):
    return [r[1] for r in db.execute("PRAGMA table_info(%s)" % table_name)]


RELEASE_REASON = "core-convert: head gone"  # stamped on the group row release_group archives
_CC_PLACEHOLDER_COMPANIES = frozenset({"default", "my-company", "your-company", "stephanie", "client",
                                       "your-company-name", "company", "example", "template",
                                       "command-center"})
_OPEN_TASK_EXCLUDED = ("done", "completed", "cancelled", "canceled")


def _cc_env_company(db_path):
    """MC_COMPANY_ID from the process env, else the Command Center's own .env.local."""
    value = os.environ.get("MC_COMPANY_ID", "").strip()
    if not value:
        app = cc_app_dir(db_path)
        if app is not None:
            try:
                for line in (Path(app) / ".env.local").read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if line.startswith("export "):
                        line = line[7:].lstrip()
                    if line.startswith("MC_COMPANY_ID="):
                        value = line.split("=", 1)[1].strip().strip("'\"")
            except OSError:
                value = ""
    return value.strip()


def _tenant_company(db_path, state):
    """The tenant company once: CC env MC_COMPANY_ID, else build state companyId.
    A seed placeholder ('default') is not a tenant: keep looking, else None (all companies)."""
    cands = [_cc_env_company(db_path)]
    if isinstance(state, dict):
        cands.append(str(state.get("companyId") or "").strip())
    for value in cands:
        if value and value.lower() not in _CC_PLACEHOLDER_COMPANIES:
            return value
    return None


def _head_card_for(db, group, company, live, ws_cols, ag_cols=None):
    """The group head card in one company: bound to the live head id, active first.

    G2: an inactive head card is never a landing spot for an open task. When the
    head has several cards, pick the active one that carries the live runtime id;
    when the only matching card is inactive (a box whose card was deactivated by
    an earlier pass, e.g. a client Mac), reactivate it the
    way the Command Center's own roster reconciliation does (is_active = 1) and
    return it: the runtime runs this live head, so its card is active."""
    return _card_for_head(db, _head_agent(group), group, company, live, ws_cols, ag_cols)


def _card_for_head(db, head_id, hint, company, live, ws_cols, ag_cols=None, protect=()):
    """Active card bound to live ``head_id`` in one company (reactivated if inactive).

    ``protect`` (D2): lower-cased kept/front-door/custom agent ids whose own
    card is never reactivated here; an inactive protected card yields "" (the
    caller leaves the task and the proof names the card)."""
    if not head_id or head_id.lower() not in {x.lower() for x in live}:
        return ""
    ag = set(ag_cols) if ag_cols is not None else set(_cols(db, "agents"))
    has_active = "is_active" in ag
    active_expr = "COALESCE(a.is_active,1)" if has_active else "1"
    sql = ("SELECT a.id, a.workspace_id, %s FROM agents a "
           "JOIN workspaces w ON w.id=a.workspace_id "
           "WHERE lower(a.openclaw_agent_id)=lower(?)" % active_expr)
    args = [head_id]
    if "archived_at" in ws_cols:
        sql += " AND w.archived_at IS NULL"  # a card in an archived workspace is never a live head
    if company is not None and "company_id" in ws_cols:
        sql += " AND w.company_id=?"
        args.append(company)
    sql += " ORDER BY %s DESC, (lower(w.slug)=lower(?) OR lower(w.id)=lower(?)) DESC, a.id" % active_expr
    args += [hint or "", hint or ""]
    row = db.execute(sql + " LIMIT 1", args).fetchone()
    if not row:
        return ""
    card = row[0]
    if has_active and int(row[2] or 0) == 0 and head_id.lower() in protect:
        return ""  # D2: leave a kept agent's inactive card alone; the proof names it
    if has_active and int(row[2] or 0) == 0:
        # the live head runs; reactivate its card the way the Command Center's
        # own roster reconciliation does (is_active = 1), never a new row
        db.execute("UPDATE agents SET is_active=1 WHERE id=? AND COALESCE(is_active,0)=0", (card,))
    return card


def _head_agent(group, tbl=None):
    g = str(group or "").strip().lower()
    if not g:
        return ""
    if g == "general":
        return GENERAL_HEAD
    dept = ((head_map(tbl) if tbl is not None else head_map()).get(g) or {})
    return str(dept.get("agent") or ("dept-%s" % g))


def _no_group_card_for(db, card_id, slug, company, state, tbl, live, ws_cols, ag_cols):
    """U18: target card for a stale task on a workspace with no department_group.
    A recorded keep (keptAgents, or its da-agent-<slug> alias) lands on the live kept
    agent's active card; a custom head whose name the alias map folds into a live
    shipped group lands on that group's head card. "" when nothing resolves."""
    live_by = {str(x).lower(): str(x) for x in live}
    st = _state_dict(state)
    try:
        _labels = roster._custom_departments(st, tbl or table())
    except Exception:  # noqa: BLE001 - a broken state never blocks the board
        _labels = {}
    protect = _kept_ids(state) | {k.lower() for k in KEPT_IDS} | set(_labels) | {"dept-%s" % k for k in _labels}
    card = str(card_id or "").strip().lower()
    card_slug = re.sub(r"^(?:da-agent-|head-agent-|dept-)", "", card)
    for kept_id in sorted(roster._kept_agent_ids(st)):
        k = str(kept_id).strip().lower()
        k_slug = k[5:] if k.startswith("dept-") else k
        if card == k or card_slug == k_slug:
            head = live_by.get(k) or live_by.get("dept-" + k_slug) or live_by.get(k_slug)
            return _card_for_head(db, head or kept_id, k_slug, company, live, ws_cols, ag_cols, protect)
    slug_l = str(slug or "").lower()
    # U24: a live head (kept or custom) whose slug matches the card's workspace
    # answers for it; the alias map's group head is only the fallback.
    live_head = ""
    for cand in sorted({slug_l, card_slug} - {""}):
        head = live_by.get("dept-" + cand) or live_by.get(cand)
        if head:
            live_head = live_head or head
            card = _card_for_head(db, head, cand, company, live, ws_cols, ag_cols, protect)
            if card:
                return card
    if live_head:
        return ""
    names = [slug, card_slug]
    try:
        labels = roster._custom_departments(st, tbl or table())
    except Exception:  # noqa: BLE001 - a broken state never blocks the board
        labels = {}

    def abbrev(key):
        # an abbreviated custom department name matches the workspace slug
        kt, wt = key.split("-"), slug_l.split("-")
        return key != slug_l and len(kt) == len(wt) and all(
            x == y or (min(len(x), len(y)) >= 2 and (x.startswith(y) or y.startswith(x)))
            for x, y in zip(kt, wt))

    for key, label in labels.items():
        k = str(key).lower()
        if k in (slug_l, "dept-" + slug_l) or k == card_slug or abbrev(k):
            names.append(label)
    # the build-state department row carries the client's display name
    for row in st.get("departments") or ():
        if isinstance(row, dict) and str(row.get("slug") or row.get("id") or "").lower() == str(slug or "").lower():
            names.append(row.get("name") or row.get("label") or "")
    seen = set()
    for name in names:
        s = roster._slugify(name)
        if not s or s in seen:
            continue
        seen.add(s)
        info = _resolve_ours(s, tbl)
        group = info.get("group") if info.get("kind") in ("old", "junk") else None
        if not group:
            detail = roster.department_for_specialty(s, tbl)
            group = detail[0] if detail else None
        if group:
            return _card_for_head(db, _head_agent(group, tbl), group, company, live, ws_cols, ag_cols)
    return ""


def reconcile_cc(db_path, cfg, state, tbl=None, receipt=None):
    """Make the board match the live roster; never deletes a row.

    - every workspace row filed under an ours alias gets its ``department_group``
      (so the resolver reaches the live head); a declared custom keeps none;
    - a workspace row exists for every live head's department, in the client's
      company (a row an older build filed under the placeholder moves there);
    - a card bound to a retired runtime id is UNBOUND (old value in ``was``),
      never rebound to the head: that is the duplicate the resolver calls
      ambiguous. A legacy card a workspace names as head first drops that link;
    - a card no live agent answers and nothing proves ours (``_proven_ours``, which reads the
      converter's ``receipt``) keeps its binding, its switch and its open tasks;
    - ``_settle_board`` (U26): one active card per live agent, every live
      workspace headed by one, open tasks on that card;
    - the master (CEO) card carries the CEO name and the CEO's runtime id.
    Writes stay inside the client's company and the placeholder rows
    (``_company_scope``); a second real company is reported in ``others`` and
    never changed. ``changes`` is the before/after journal the converter keeps
    for rollback. Returns a dict of counts (all zero on a reconciled board)."""
    tbl = tbl or table()
    rows = _rows(cfg)
    live = {k for k in rows}
    low_live = {k.lower() for k in live}
    ceo = roster.resolve_ceo_id(cfg)
    tenant = _tenant_company(db_path, state)
    custom = set()
    if isinstance(state, dict):
        try:
            custom = {str(s).lower() for s in roster._custom_departments(state, tbl)}
        except Exception:  # noqa: BLE001 - a broken state never blocks the board
            custom = set()
    result = {"grouped": 0, "head_rows": 0, "rebound": 0, "ceo_card": 0,
              "headed": 0, "rehomed": 0, "cards_made": 0, "cards_retired": 0, "tasks_assigned": 0,
              "tasks_moved": [], "tasks_left": 0, "tenant": tenant, "others": []}
    was = result["was"] = {}  # agent row id -> runtime id it carried before we cleared it (first one wins)
    db = sqlite3.connect(str(db_path))
    try:
        ws_cols, ag_cols = _cols(db, "workspaces"), _cols(db, "agents")
        if not ws_cols:
            return result
        has_co = "company_id" in ws_cols
        has_oco = "openclaw_agent_id" in ag_cols
        scope, client, result["company_note"] = _company_scope(db, db_path, ws_cols, tenant)
        co_sql, co_args = ("", ()) if scope is None else (
            " AND COALESCE(company_id,'') IN (%s)" % (",".join("?" * len(scope)) or "NULL"), tuple(scope))
        if scope is not None and has_oco:
            # other companies are reported (cards naming a non-live runtime id), never changed
            result["others"] = sorted(r[0] for r in db.execute(
                "SELECT a.id, a.openclaw_agent_id, w.company_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE COALESCE(a.openclaw_agent_id,'')<>''")
                if str(r[2] or "") not in scope and str(r[1]).lower() not in low_live)
        before = _board_state(db, ws_cols, ag_cols)
        proven = _proven_ours(tbl, receipt, was)
        with db:
            if client:
                for dept_id in (tbl.get("departments") or {}):
                    for wid, co in db.execute("SELECT id, company_id FROM workspaces WHERE id=?" + (
                            " AND archived_at IS NULL" if "archived_at" in ws_cols else ""),
                            ("dept-%s" % dept_id,)).fetchall():
                        if _placeholder_company(co):
                            db.execute("UPDATE workspaces SET company_id=? WHERE id=?", (client, wid))
                            result["rehomed"] += 1
            if "department_group" in ws_cols:
                where = " WHERE archived_at IS NULL" if "archived_at" in ws_cols else " WHERE 1=1"
                for wid, slug, group in db.execute(
                        "SELECT id, slug, department_group FROM workspaces" + where + co_sql, co_args).fetchall():
                    if str(group or "").strip():
                        continue
                    if str(slug or "").lower() in custom or ("dept-%s" % str(slug or "").lower()) in custom:
                        continue  # a declared client department keeps an empty group and its own head
                    ours = _resolve_ours(slug, tbl)
                    found = ours.get("group") if ours.get("kind") in ("old", "junk") else None
                    if not found:
                        detail = roster.department_for_specialty(ours.get("name") or slug, tbl)
                        found = detail[0] if detail else None
                    if found:
                        db.execute("UPDATE workspaces SET department_group=? WHERE id=?", (found, wid))
                        result["grouped"] += 1
                existing = {str(r[0] or "").lower() for r in db.execute(
                    "SELECT slug FROM workspaces" + where + co_sql, co_args)}
                company = db.execute("SELECT company_id FROM workspaces WHERE company_id IS NOT NULL LIMIT 1").fetchone() \
                    if has_co else None
                for dept_id, dept in sorted((tbl.get("departments") or {}).items()):
                    agent = str(dept.get("agent") or "dept-%s" % dept_id)
                    if agent not in live or dept_id in existing or scope == []:
                        continue
                    # the group's physical home already answers for it (group "general" lives in the
                    # general-task workspace): a second group row would split its head card in two
                    if db.execute("SELECT 1 FROM workspaces WHERE lower(slug)=? AND lower(department_group)=?%s" % (
                            " AND archived_at IS NULL" if "archived_at" in ws_cols else ""),
                            (agent[5:].lower(), dept_id.lower())).fetchone():
                        continue
                    cols = ["id", "name", "slug", "department_group"]
                    vals = ["dept-%s" % dept_id, str(dept.get("label") or dept_id), dept_id, dept_id]
                    if has_co and (client or tenant or company):
                        cols.append("company_id")
                        vals.append(client or tenant or company[0])  # never the first id found when the client is known
                    result["head_rows"] += max(0, db.execute("INSERT OR IGNORE INTO workspaces (%s) VALUES (%s)" % (
                        ",".join(cols), ",".join("?" * len(cols))), vals).rowcount)
            held = set()  # live heads whose group row an operator (or dedupe) archived: nothing is bound into it
            if "department_group" in ws_cols and "archived_at" in ws_cols:
                for dept_id, dept in sorted((tbl.get("departments") or {}).items()):
                    agent = str(dept.get("agent") or "dept-%s" % dept_id)
                    if agent not in live or agent == ceo:
                        continue
                    if "archived_reason" in ws_cols:
                        # only our own release comes back; an operator or dedupe archive stays archived
                        db.execute("UPDATE workspaces SET archived_at=NULL, archived_reason=NULL WHERE id=? "
                                   "AND archived_at IS NOT NULL AND archived_reason=?" + co_sql,
                                   ("dept-%s" % dept_id, RELEASE_REASON) + co_args)
                    arch = " AND archived_at IS NOT NULL" + co_sql
                    if db.execute("SELECT 1 FROM workspaces WHERE slug=?" + arch, (dept_id,) + co_args).fetchone():
                        held.add(agent)
            result["held"] = sorted(held)
            if has_oco:
                # U2: the CEO card of an older build was bound to the literal ``main``
                # (or dept-ceo) when the box's CEO is another agent: re-point it to the
                # live CEO (never leave it flagged as dead-bound). A card that is not
                # the master card is unbound, the same as any other retired binding;
                # _settle_board below settles any duplicate.
                legacy_ceo = ("main", "dept-ceo")
                rows_by_id = {c["id"]: c for c in _read_board(db)[1]}
                for aid, bound, is_master, co in db.execute(
                        "SELECT a.id, a.openclaw_agent_id, %s, %s FROM agents a LEFT JOIN workspaces w ON w.id=a.workspace_id" % (
                            "a.is_master" if "is_master" in ag_cols else "0",
                            "w.company_id" if has_co else "NULL")).fetchall():
                    if not bound or bound.lower() in low_live or (scope is not None and str(co or "") not in scope):
                        continue
                    if aid not in live and not proven(rows_by_id[aid]):
                        continue  # U35: a client's own card keeps the agent it names
                    was.setdefault(aid, bound)
                    if bound.lower() in legacy_ceo and ceo.lower() in low_live \
                            and int(is_master or 0) == 1:
                        db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=? AND openclaw_agent_id=?",
                                   (ceo, aid, bound))
                        result["ceo_card"] += 1
                        continue
                    if "head_agent_id" in ws_cols:
                        # G4a: drop a retired workspace's head link to this legacy card first
                        _drop_retired_ws_head(db, ws_cols, low_live, aid, co_sql, co_args)
                    db.execute("UPDATE agents SET openclaw_agent_id='' WHERE id=? AND openclaw_agent_id=?", (aid, bound))
                    result["rebound"] += 1
            # persona assignments keyed to a retired department follow it to the group
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='persona_assignment'").fetchone():
                pa = _cols(db, "persona_assignment")
                if "department_id" in pa:
                    cat = "task_category" in pa
                    for pid, dept_key, category in db.execute(
                            "SELECT id, department_id, %s FROM persona_assignment" % ("task_category" if cat else "''")).fetchall():
                        found = roster.department_for_specialty(str(dept_key or "").replace("dept-", "", 1), tbl)
                        if not found or found[0] == dept_key:
                            continue
                        clash = db.execute("SELECT 1 FROM persona_assignment WHERE department_id=?%s" % (
                            " AND task_category=?" if cat else ""), (found[0], category) if cat else (found[0],)).fetchone()
                        if not clash:
                            db.execute("UPDATE persona_assignment SET department_id=? WHERE id=?", (found[0], pid))
                            result["personas"] = result.get("personas", 0) + 1
            if "is_master" in ag_cols:
                want = desired_names(cfg, state, tbl).get(ceo) or str(rows[ceo].get("name") or "")
                for aid, name in db.execute("SELECT id, name FROM agents WHERE is_master=1").fetchall():
                    if want and roster.is_shipped_default_name(name, aid) and name != want:
                        db.execute("UPDATE agents SET name=? WHERE id=?", (want, aid))
                        result["ceo_card"] += 1
            if scope != []:
                _settle_board(db, ws_cols, ag_cols, cfg, state, tbl, custom, held, scope, client, result, proven)
            after = _board_state(db, ws_cols, ag_cols)
            if len(after["tasks"]) != len(before["tasks"]):  # raising here undoes the whole pass
                raise RuntimeError("open task count changed: %d -> %d" % (len(before["tasks"]), len(after["tasks"])))
            result["changes"] = _board_diff(before, after)
    finally:
        db.close()
    return result


def _drop_retired_ws_head(db, ws_cols, low_live, card_id, co_sql, co_args):
    """G4a: clear workspaces.head_agent_id naming ``card_id`` where that workspace's own
    agent (dept-<slug> / <slug>) is not live."""
    if "head_agent_id" not in ws_cols:
        return
    for wid, slug in db.execute("SELECT id, slug FROM workspaces WHERE head_agent_id=?" + co_sql,
                                (card_id,) + co_args).fetchall():
        slug = str(slug or "").strip().lower()
        own = {x for x in ("dept-%s" % slug, slug) if x}
        if own & low_live:
            continue  # its own agent is live: an operator's head link stays
        db.execute("UPDATE workspaces SET head_agent_id=NULL WHERE id=?", (wid,))


# ─── U26: every live workspace is headed by a live agent's one active card ──
# The Command Center app is the other writer of these rows, so every choice here
# has to survive its next pass. Its rules, ported from blackceo-command-center:
#   src/lib/agents/roster-reconcile.ts   one ACTIVE row per registered id over the
#       WHOLE table: in table order the first row whose id, else openclaw_agent_id,
#       is that id; a shipped seed card with no registered id is retired;
#   src/lib/jobs/heal-phantom-assignments.ts   a task on an inactive or missing
#       card loses its assignee, then department-router.ts gives it to a card of
#       the workspace named by tasks.department (is_active is not read there);
#   src/lib/jobs/intake-advance-sweep.ts   an assigned task starts only when its
#       card sits in the task's own workspace.
_WS_READ = ("id", "slug", "name", "company_id", "department_group", "head_agent_id", "archived_at", "archived_reason")
_CARD_READ = ("id", "workspace_id", "name", "role", "role_type", "openclaw_agent_id", "is_active", "is_master", "description")
_CEO_SLUGS = ("ceo", "master-orchestrator", "ceo-com")
_CATCH_ALL_SLUGS = _CEO_SLUGS + ("default", "general", "general-task")
_ENGINE_SOURCES = ("build_deck", "build_deck_phase", "podcast-engine", "ad-campaign")  # the engine owns these cards
_SEED_ID = re.compile(r"^(head-agent|qc-agent|research-agent|da-agent|dept)-")
_SEED_IDS = ("podcast-editor", "podcast-producer", "show-notes-writer")
_SEED_ROLES = ("healer", "deep-research")
# add-department.sh and lib-trio-quad-rows.py: a 16-hex id with one of these role types, or named
# "<role> -- <department>" where the board had no role_type. A bare title is not enough: the app's
# "add a role" button (add-role.sh) mints a 16-hex id for a client's role too.
_TRIO_ROLES = ("QC Specialist", "Deep Research Specialist", "Devil's Advocate", "Healer")
_TRIO_TYPES = ("qc", "research", "deep-research", "devils-advocate", "healer")
# src/lib/db/seed.ts: a uuid like a client's own card, known by the exact role and description it writes
_SEED_TEXT = frozenset((
    ("Team Lead & Orchestrator", "The master orchestrator who coordinates all agents and manages the mission queue"),
    ("Code & Automation", "Writes code, creates automations, handles technical tasks"),
    ("Research & Analysis", "Gathers information, analyzes data, provides insights"),
    ("Content & Documentation", "Creates content, writes documentation, handles communications"),
    ("Creative & Design", "Handles visual design, UX decisions, creative work")))
# the only id shape the app's own doors write: api/agents/route.ts (a client's "create an agent", which
# can tick "master") and api/tasks/[id]/subagent/route.ts
_DOOR_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
# canonical-slug.ts entries shared-utils/canonical_slug.py does not carry
_APP_ALIASES = {"finance-accounting": "accounting", "bookkeeping": "accounting",
                "comms": "communications", "communication": "communications",
                "billing": "billing-finance", "legal-compliance": "legal"}
_APP_SLUGS = frozenset((
    "master-orchestrator marketing sales billing-finance customer-support web-development app-development "
    "graphics video audio research communications crm openclaw-maintenance legal social-media "
    "paid-advertisement presentations client-coaches course-creator podcast community-management "
    "personal-assistant general-task engineering funnels").split())

def _placeholder_company(company):
    value = str(company or "").strip().lower()
    return not value or value in _CC_PLACEHOLDER_COMPANIES

def _company_scope(db, db_path, ws_cols, tenant):
    """(ours, client, note): whose rows may be written, resolved the way the app picks its
    company (branding-seed.ts resolveSeedingCompanyId: the installed identity, else the first
    real ``companies`` row). ``ours`` is None when the board holds at most one real company (every
    row is this client's), [] when it cannot be told; ``client`` is the one real company, set only
    when there is exactly one and the app is not pinned to another."""
    if "company_id" not in ws_cols:
        return None, None, ""
    every = sorted({str(r[0] or "") for r in db.execute("SELECT DISTINCT company_id FROM workspaces")})
    real = [c for c in every if not _placeholder_company(c)]
    pinned = _cc_env_company(db_path)
    if len(real) <= 1:
        if real and not _placeholder_company(pinned) and pinned != real[0]:
            return None, None, "the app is pinned to company %s, the board's rows belong to %s" % (pinned, real[0])
        return None, (real or [None])[0], "" if real else "no client company on the board"
    if tenant not in real:
        tenant = next((r[0] for r in db.execute("SELECT id FROM companies ORDER BY rowid") if r[0] in real), None) \
            if _cols(db, "companies") else None
    if not tenant:
        return [], None, "%d client companies on the board and none is named as this box's" % len(real)
    return [c for c in every if c == tenant or _placeholder_company(c)], None, \
        "%d client companies on the board" % len(real)

def _read_board(db):
    """(workspaces, cards) as dicts, None where this board has no such column. Cards stay in
    TABLE order, the order the app's own pass reads: ``n`` is that position."""
    out = []
    for name, want in (("workspaces", _WS_READ), ("agents", _CARD_READ)):
        have = _cols(db, name)
        out.append([dict(zip(want, r)) for r in db.execute("SELECT %s FROM %s" % (
            ", ".join(c if c in have else "NULL" for c in want), name)).fetchall()] if have else [])
    for n, card in enumerate(out[1]):
        card["n"], card["is_active"] = n, 0 if card["is_active"] == 0 else 1  # no column or NULL reads active, as in the app
    return out

def _claim(card, live):
    """The live runtime id this card stands for, or None (the app's registeredIdForRow)."""
    return card["id"] if card["id"] in live.values() else live.get(str(card["openclaw_agent_id"] or "").lower())

def _app_group(row, tbl):
    """departments.config.ts departmentGroupForWorkspaceRow: the shipped department one
    workspace row belongs to; None for a client's own team and for a department's own row."""
    alias, home = dict(_APP_ALIASES), {}
    path = HERE.parent.parent / "shared-utils" / "canonical_slug.py"
    if path.is_file():
        alias.update(_load_path("cer_canonical_slug", path).ALIAS_MAP)
    departments = tbl.get("departments") or {}
    for gid, dept in departments.items():
        for key in roster.SHIPPED_LISTS:
            home.update({str(i): gid for i in dept.get(key) or ()})
    for raw in (row["slug"], row["id"], row["name"]):
        name = re.sub(r"[\s_]+", "-", re.sub(r"^dept-", "", str(raw or "").strip().lower()))
        name = re.sub(r"^dept-", "", name)
        bare = name[:-5] if name.endswith("-dept") else name
        if name in alias:
            name = alias[name]
        elif name not in _APP_SLUGS and (bare in alias or bare in _APP_SLUGS):
            name = alias.get(bare, bare)
        if name and name not in departments and name in home:
            return home[name]
    return None

def _client_teams(ws, cards, tbl):
    """Workspace ids the app treats as a client's own team: their cards are never retired."""
    teams = {w["id"] for w in ws if _app_group(w, tbl) is None}
    return teams | {c["workspace_id"] for c in cards if c["workspace_id"] and not _app_seed(c) and (
        str(c["role"] or "").endswith("Department Head") or str(c["role"] or "").startswith("Head Of "))}

def _app_seed(card):
    """isShippedSeedRow: a card the shipped seeders wrote, never a client's own agent."""
    return bool(_SEED_ID.match(card["id"])) or card["id"] in _SEED_IDS or card["role_type"] in _SEED_ROLES or (
        bool(re.fullmatch(r"[0-9a-f]{16}", card["id"])) and str(card["role"] or "").endswith("Department Head"))

def _app_retires(card, teams):
    """True when the app's own pass would set this card, which no live agent answers, inactive."""
    if card["workspace_id"] is None:
        return _app_seed(card)
    return card["workspace_id"] not in teams or card["role_type"] in _SEED_ROLES

def _proven_ours(tbl, receipt=None, was=None):
    """U35: the one test ``_settle_board`` and the proof share. Returns f(card), True only when the
    card is PROVABLY ours: written by a shipped seeder, by provisioning or by the converter, or
    standing for an agent the role library ships or the converter folded (its receipt's rows).
    ``was``: bindings this pass cleared; the receipt's ``cc_rebound`` holds those of earlier passes.

    Where the card sits, that no live agent answers it, and its name alone prove nothing. The app's
    own doors leave a uuid (``_DOOR_ID``) and no role_type: such a card counts only by the exact agent
    id it is bound to. So does an agent-sync.ts or roster-reconcile.ts card, which mirrors a registered
    agent, a client's too. Missing evidence reads unknown."""
    rc = receipt if isinstance(receipt, dict) else {}
    agents = {str(i).lower() for i in roster.shipped_agent_ids(tbl) | _standard_agent_ids(tbl)}
    agents |= {str(r["id"]).lower() for r in rc.get("retired") or ()
               if isinstance(r, dict) and r.get("id") and r.get("done") and not r.get("restored")}
    made = {k for k, d in ((rc.get("cc_board") or {}).get("agents") or {}).items() if d.get("made")}
    was, before = {} if was is None else was, rc.get("cc_rebound") or {}

    def ours(card):
        cid, role = card["id"], card["role"]
        stands_for = {str(i or "").lower() for i in (cid, card["openclaw_agent_id"], was.get(cid), before.get(cid))}
        return bool(
            _app_seed(card) or cid.startswith("legacy-agent-") or cid in made or stands_for & agents
            or re.fullmatch(r"[0-9a-f]{16}", cid) and (card["role_type"] in _TRIO_TYPES or (
                role in _TRIO_ROLES and str(card["name"] or "").startswith(role + " -- ")))
            or (role, card["description"]) in _SEED_TEXT)
    return ours

def _bare_slug(w):
    return re.sub(r"^dept-", "", str(w["slug"] or w["id"]).strip().lower())

def _settle_board(db, ws_cols, ag_cols, cfg, state, tbl, custom, held, ours, client, result, proven):
    """One active card per live agent, every live workspace headed by one, open tasks on it.

    - each live agent keeps ONE bound card in the whole table (a department head's in the
      department's own workspace); its other cards are unbound and set inactive, never deleted;
      an agent with no card gets one in the row shape the app itself would mint;
    - a live workspace is headed by its OWN live agent's card, else by its department head's.
      A folded specialty is re-headed, never archived: with the row archived the app sends work
      addressed to the old slug to General Task, not to the department (company-scope.ts
      resolveWorkspaceId and department-router.ts comDispatch read live rows only);
    - the CEO row, 'default' and a declared custom department keep any head that already is an
      active card of a live agent; nothing resolvable means nothing is changed;
    - an active card no live agent answers is set inactive only where the app would do it too and
      only when it is ``proven`` ours; any other is a client's and stays as it is."""
    rows = _rows(cfg)
    live = {k.lower(): k for k in rows}
    ceo = roster.resolve_ceo_id(cfg)
    was = result["was"]
    ws, cards = _read_board(db)
    by_ws, by_card = {w["id"]: w for w in ws}, {c["id"]: c for c in cards}
    # D2: a named keep, a shipped kept department (podcast/presentations/…) or a
    # declared custom department's own card is never written. The app's roster
    # pass (roster-reconcile.ts) reactivates the first card claiming a live id,
    # so an inactive kept card is left for it and named by the proof instead.
    protected = _kept_ids(state) | {k.lower() for k in KEPT_IDS} | set(custom) | {"dept-%s" % c for c in custom}
    protected.discard(ceo.lower())  # the CEO's own card is the converter's to settle, never a keep
    heads = {str(d.get("agent") or "dept-%s" % k): k for k, d in (tbl.get("departments") or {}).items()}
    claimed = {c["id"]: _claim(c, live) for c in cards}  # before anything is settled

    def mine(company):
        return ours is None or str(company or "") in ours

    def company_of(card):
        return (by_ws.get(card["workspace_id"]) or {}).get("company_id")

    # the client's own rows first: they outrank a placeholder row of the same slug
    open_ws = sorted((w for w in ws if w["archived_at"] is None and mine(w["company_id"])),
                     key=lambda w: _placeholder_company(w["company_id"]))
    open_ids = {w["id"] for w in open_ws}
    my_cards = [c for c in cards if c["workspace_id"] not in by_ws or mine(company_of(c))]

    def find(*names):
        return next((w for n in names for w in open_ws if n and n in (_bare_slug(w), w["id"].lower())), None)

    def put(card, **new):
        new = {k: v for k, v in new.items() if k in ag_cols and (card[k] or "") != (v or "")}
        if not new:
            return
        db.execute("UPDATE agents SET %s WHERE id=?" % ", ".join("%s=?" % k for k in new), list(new.values()) + [card["id"]])
        card.update(new)
        if "openclaw_agent_id" in new:
            result["ceo_card" if ceo in (new["openclaw_agent_id"], claimed.get(card["id"])) else "rebound"] += 1

    def mint(agent, place, spot):
        dept = (tbl["departments"][heads[agent]] if agent in heads else {})
        cid = "head-agent-%s" % place["id"] if dept and place and "openclaw_agent_id" in ag_cols else agent
        cid = agent if cid in by_card else cid
        if cid in by_card:
            return  # that id is another company's card: named by the proof, never taken
        name = str(rows[agent].get("name") or dept.get("label") or agent)
        master = next((live[x] for x in ("main", "master-orchestrator", "main-agent") if x in live), ceo)
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        row = {"id": cid, "name": name, "role": "Head Of %s" % dept["label"] if dept.get("label") else name,
               "description": "Synced from the OpenClaw registry (%s)." % agent, "avatar_emoji": "\U0001F916",
               "status": "standby", "is_master": int(agent == master), "workspace_id": spot["id"],
               "specialist_type": "permanent", "created_at": now, "updated_at": now, "is_active": 1,
               "openclaw_agent_id": agent}
        row = {k: v for k, v in row.items() if k in ag_cols}
        db.execute("INSERT INTO agents (%s) VALUES (%s)" % (",".join(row), ",".join("?" * len(row))), list(row.values()))
        by_card[cid] = dict({k: row.get(k) for k in _CARD_READ}, n=len(cards), is_active=1)
        cards.append(by_card[cid])
        my_cards.append(by_card[cid])
        keepers[agent] = cid
        result["cards_made"] += 1

    keepers = {}  # live agent -> the one card that answers for it
    for agent in sorted(rows):
        gid = heads.get(agent)
        place = find(gid, agent[5:]) if gid else find(_bare_slug({"slug": agent}), *(_CEO_SLUGS if agent == ceo else ()))
        spot = place or find("default", *_CEO_SLUGS) or next(iter(open_ws), None)
        if spot is None:
            continue
        own = [c for c in my_cards if _claim(c, live) == agent]
        if "openclaw_agent_id" in ag_cols:
            # an unbound card already seeded for this very seat is reused before one is made
            seat = by_card.get("head-agent-%s" % place["id"]) if gid and place else None
            # (the CEO's: a master card, but never one a client made through the app's own door)
            spare = [seat] if seat else [c for c in my_cards if agent == ceo and c["is_master"] and (
                proven(c) or not _DOOR_ID.fullmatch(c["id"]))] if not own else []
            own += [c for c in spare if c in my_cards and _claim(c, live) is None]
        itself = by_card.get(agent)
        if itself in own:  # its id can never be unbound: only a card the app reads before it can stay the active one
            own = [c for c in own if c["n"] <= itself["n"]]
        if not own:
            mint(agent, place, spot)
            continue
        at, named = (place or spot)["id"], (place or {}).get("head_agent_id")
        rank = (lambda c: (c["workspace_id"] not in open_ids, c["workspace_id"] != at, c["id"] != named,
                           not c["is_active"], c["n"])) if gid else \
               (lambda c: (c["workspace_id"] not in open_ids, not c["is_active"], c["id"] != named,
                           c["workspace_id"] != at, not c["is_master"], c["n"]))
        card = min(own, key=rank)
        keepers[agent] = card["id"]
        new = {"openclaw_agent_id": agent, "is_active": 1}
        if card["workspace_id"] not in open_ids or (place and (gid or agent == ceo) and (
                company_of(card) != place["company_id"] if agent == ceo else not _placeholder_company(
                    place["company_id"]) or _placeholder_company(company_of(card)))):
            new["workspace_id"] = spot["id"]  # never out of the client's company into a placeholder row
        for c in [card] + [c for c in my_cards if c is not card and _claim(c, live) == agent]:
            if agent.lower() in protected and (_claim(c, live) == agent and (c is card or c["id"].lower() == agent.lower())):
                continue  # D2: never write a kept/front-door/custom agent's own card
            old = str(c["openclaw_agent_id"] or "")
            if old and (c is not card or old.lower() != agent.lower()):
                was.setdefault(c["id"], old)
            # unbound here, set inactive below where the app would; a card whose id IS the agent stays its row
            put(c, **(new if c is card else {"openclaw_agent_id": "", "is_active": 0} if c is itself else {"openclaw_agent_id": ""}))
            if c is not card and "head_agent_id" in ws_cols and "archived_at" in ws_cols:
                db.execute("UPDATE workspaces SET head_agent_id=NULL WHERE head_agent_id=? AND archived_at IS NOT NULL", (c["id"],))

    def own_agent(w):
        slug = _bare_slug(w)
        return None if slug == "default" else live.get("dept-" + slug) or live.get(slug)

    def is_custom(w):
        return _bare_slug(w) in custom or "dept-" + _bare_slug(w) in custom

    def group_head(w):
        """The live head agent of the department this row is filed under, or None."""
        gid = str(w["department_group"] or "").strip().lower()
        if not gid and "department_group" not in ws_cols and not is_custom(w):
            info = _resolve_ours(_bare_slug(w), tbl)
            found = roster.department_for_specialty(info.get("name") or _bare_slug(w), tbl)
            gid = info.get("group") or (found[0] if found else "")
        return live.get(_head_agent(gid, tbl).lower()) if gid else None

    def folded(w):
        """A shipped specialty whose own agent is gone and whose department head is live."""
        return not own_agent(w) and _bare_slug(w) not in _CEO_SLUGS + ("default",) \
            and not is_custom(w) and group_head(w) is not None

    def answer(w, card_id=""):
        """The card that answers for this workspace row, or "" when nothing resolves (never a guess)."""
        slug, scope = _bare_slug(w), None if ours is None else w["company_id"]
        card_id = "" if re.fullmatch(r"[0-9a-f-]{16,36}", card_id) else card_id  # a generated id is no name to resolve
        if own_agent(w):
            return keepers.get(own_agent(w), "")
        named = _no_group_card_for(db, card_id, slug, scope, state, tbl, live.values(), ws_cols, ag_cols) \
            if "openclaw_agent_id" in ag_cols and (card_id or not (folded(w) or slug in _CEO_SLUGS + ("default",))) \
            and not folded(w) else ""
        if named:
            return named
        if slug in _CEO_SLUGS:
            return keepers.get(ceo, "")
        if slug == "default":  # the app's catch-all: General Task's worker, else the CEO
            return keepers.get(GENERAL_HEAD) or keepers.get(ceo, "")
        head = group_head(w)
        if not head or head in held:
            return ""  # an operator archived the department's own row: nothing answers for it
        if ours is None or "openclaw_agent_id" not in ag_cols:
            return keepers.get(head, "")
        return _head_card_for(db, w["department_group"], scope, live.values(), ws_cols, ag_cols)

    fixed = set()
    for w in (open_ws if "head_agent_id" in ws_cols else ()):
        now = by_card.get(w["head_agent_id"] or "")
        agent = _claim(now, live) if now and now["is_active"] else None
        # a kept or custom department never answers through a shipped group head
        if agent and not folded(w) and not (own_agent(w) and own_agent(w) not in heads and agent in heads):
            continue
        card = answer(w, w["head_agent_id"] or "")
        if card and card != w["head_agent_id"]:
            db.execute("UPDATE workspaces SET head_agent_id=? WHERE id=?", (card, w["id"]))
            w["head_agent_id"] = card
            fixed.add(w["id"])
            result["headed"] += 1
    if "is_active" in ag_cols:
        teams = _client_teams(ws, cards, tbl)
        for c in my_cards:
            w = by_ws.get(c["workspace_id"])
            # D2/U35: decided by the card's own claim, never by its workspace: a kept agent's card is claimed,
            # so it is never written; an unclaimed seed duplicate beside it retires, as cc_head_gaps demands.
            if c["is_active"] and not _claim(c, live) and _app_retires(c, teams) and proven(c) \
                    and not (w and group_head(w) in held):
                put(c, is_active=0)
                result["cards_retired"] += 1
    if _cols(db, "tasks"):
        _move_open_tasks(db, by_ws, by_card, live, claimed, keepers, open_ids, mine, fixed, folded, answer, tbl, result, proven)

def _move_open_tasks(db, by_ws, by_card, live, claimed, keepers, open_ids, mine, fixed, folded, answer, tbl, result, proven):
    """G2, inside reconcile_cc's transaction: every open task on an inactive, unbound, dead-bound or
    missing card goes to the live head; compare-and-set on the old assignee. An active card that is
    not ``proven`` ours and that no live agent answered keeps its tasks (U35).

    A task in a folded specialty's workspace moves to the head's own workspace and department with it:
    the app starts an assigned task only from its card's workspace, and re-routes an unassigned one by
    tasks.department, which is how a moved task came back to the dead card. The task's company and
    status never change. Where this run corrected a department's head, its other open tasks go to that
    head too, unassigned ones included: the app picks a card out of the workspace, never the
    workspace's head, so it would pick the dead one. The CEO, default and General Task lanes hold work
    for everybody: what sits there on a live card, or on none, is the app's to route."""
    t_cols = _cols(db, "tasks")
    if not {"id", "assigned_agent_id", "status"} <= set(t_cols):
        return
    want = ("id", "assigned_agent_id", "workspace_id", "assignment_version", "killed_at", "source")
    closed = " lower(COALESCE(status,'')) NOT IN (%s)" % ",".join("?" * len(_OPEN_TASK_EXCLUDED))
    for tid, assigned, twid, version, killed, source in db.execute(
            "SELECT %s FROM tasks WHERE" % ", ".join(c if c in t_cols else "NULL" for c in want) + closed + (
                " AND COALESCE(archived_at,'')=''" if "archived_at" in t_cols else "") + " ORDER BY id",
            _OPEN_TASK_EXCLUDED).fetchall():
        assigned, lane, card = str(assigned or ""), by_ws.get(twid), by_card.get(assigned)
        home = by_ws.get(card["workspace_id"]) if card else None
        if not all(mine(w["company_id"]) for w in (lane, home) if w):
            continue
        to = assigned
        if card and card["is_active"] and not (claimed.get(assigned) or _claim(card, live) or proven(card)):
            continue
        if assigned and not (card and card["is_active"] and _claim(card, live)):
            to = keepers.get(live.get(assigned.lower())) or (answer(home, assigned) if home else "") or (
                answer(lane, assigned) if lane else "") or keepers.get(claimed.get(assigned)) or keepers.get(
                _head_for(re.sub(r"^(?:da|qc|research|head)-agent-", "", assigned), tbl), "")
            if not to or to == assigned:
                result["tasks_left"] += 1
                continue
        elif twid in fixed and not killed and source not in _ENGINE_SOURCES and _bare_slug(lane) not in _CATCH_ALL_SLUGS:
            to = answer(lane)
        if not to:
            continue
        new = {"assigned_agent_id": to} if to != assigned else {}
        dest = by_ws.get(by_card[to]["workspace_id"])
        if lane and dest and lane is not dest and {twid, dest["id"]} <= open_ids and folded(lane) \
                and to == answer(lane) and str(lane["company_id"] or "") == str(dest["company_id"] or ""):
            new.update(workspace_id=dest["id"], department=dest["slug"])
        if new and "assignment_version" in t_cols:
            new["assignment_version"] = int(version or 0) + 1
        if "assigned_agent_id" in new:
            new["routing_reason"] = None  # the app's own trigger: a new assignee starts with no old reason
        new = {k: v for k, v in new.items() if k in t_cols}
        if not new:
            continue
        done = db.execute("UPDATE tasks SET %s WHERE id=? AND COALESCE(assigned_agent_id,'')=? AND" % ", ".join(
            "%s=?" % k for k in new) + closed, list(new.values()) + [tid, assigned] + list(_OPEN_TASK_EXCLUDED)).rowcount
        if done and to != assigned:
            if assigned:
                result["tasks_moved"].append({"task": tid, "from": assigned, "to": to})
            else:
                result["tasks_assigned"] += 1

# ─── U26: the before/after journal --rollback replays ──────────────────────
_JOURNAL = {"workspaces": ("head_agent_id", "company_id", "department_group", "archived_at", "archived_reason"),
            "agents": ("openclaw_agent_id", "is_active", "workspace_id", "name"),
            "tasks": ("assigned_agent_id", "workspace_id", "department")}

def _board_state(db, ws_cols, ag_cols):
    """{table: {row id: {column: value}}} of what a reconcile may write; tasks: the open ones."""
    out = {}
    for name, want in _JOURNAL.items():
        have = _cols(db, name)
        cols = [c for c in want if c in have]
        sql, args = "SELECT id%s FROM %s" % ("".join(", " + c for c in cols), name), ()
        if name == "tasks":
            if "status" not in have:
                out[name] = {}
                continue
            sql, args = sql + " WHERE lower(COALESCE(status,'')) NOT IN (%s)" % ",".join(
                "?" * len(_OPEN_TASK_EXCLUDED)), _OPEN_TASK_EXCLUDED
        out[name] = {r[0]: dict(zip(cols, r[1:])) for r in db.execute(sql, args)} if have else {}
    return out

def _board_diff(before, after):
    """{table: {row id: {column: [old, new]}}}; a row this pass made is {"made": True}."""
    out = {}
    for name, rows in after.items():
        for rid, new in rows.items():
            old = before[name].get(rid)
            diff = {"made": True} if old is None else {c: [old[c], v] for c, v in new.items() if old[c] != v}
            if diff:
                out.setdefault(name, {})[rid] = diff
    return out

def merge_changes(kept, new):
    """Fold one run's journal into the receipt's: the first old value and the newest one win. A value
    somebody else wrote in between becomes the old value: a rollback returns to the last state not ours."""
    for name, rows in (new or {}).items():
        for rid, diff in rows.items():
            row = kept.setdefault(name, {}).setdefault(rid, {})
            for col, pair in diff.items():
                if col == "made":
                    row["made"] = True
                elif not row.get("made"):
                    first = row[col][0] if col in row and row[col][1] == pair[0] else pair[0]
                    row[col] = [first, pair[1]]
                    if first == pair[1]:
                        del row[col]
            if not row:
                del kept[name][rid]
    return kept

def undo_changes(db_path, changes, cfg, only=None):
    """Put back exactly the rows the journal names, and only where they still hold what the reconcile
    wrote. ``only`` (an agent id) limits it to that agent's cards, its workspace and its tasks. A card
    this converter made is never deleted: it stays while its agent is live, else it is unbound and set
    inactive. Returns (rows put back, the journal that is left)."""
    live = {k.lower() for k in _rows(cfg)}
    n, left = 0, {}
    agents = changes.get("agents") or {}
    cards = {rid for rid, d in agents.items() if only and only.lower() in (
        rid.lower(), str((d.get("openclaw_agent_id") or [""])[0] or "").lower())}
    slug = re.sub(r"^dept-", "", str(only or "").lower())
    db = sqlite3.connect(str(db_path))
    try:
        with db:
            for name in ("tasks", "workspaces", "agents"):
                have = _cols(db, name)
                for rid, diff in sorted((changes.get(name) or {}).items()):
                    row = db.execute("SELECT * FROM %s WHERE id=?" % name, (rid,)).fetchone() if have else None
                    row = dict(zip(have, row)) if row else None
                    if only and not (rid in cards if name == "agents" else
                                     (diff.get("assigned_agent_id") or [None])[0] in cards | {only} if name == "tasks"
                                     else row and _bare_slug({"id": rid, "slug": row.get("slug")}) == slug):
                        left.setdefault(name, {})[rid] = diff
                        continue
                    if row is None:
                        continue
                    if diff.get("made"):
                        new = {"openclaw_agent_id": "", "is_active": 0} if name == "agents" and str(
                            row.get("openclaw_agent_id") or rid).lower() not in live else {}
                    elif name == "tasks" and row.get("assigned_agent_id") not in (
                            diff.get("assigned_agent_id") or [row.get("assigned_agent_id")]):
                        continue  # reassigned since: a later edit owns it
                    else:
                        new = {c: pair[0] for c, pair in diff.items() if row.get(c) == pair[1]}
                    if name == "tasks" and new and "assignment_version" in have:
                        new["assignment_version"] = int(row.get("assignment_version") or 0) + 1
                    new = {c: v for c, v in new.items() if c in have and row.get(c) != v}
                    if new:
                        n += db.execute("UPDATE %s SET %s WHERE id=?" % (name, ", ".join("%s=?" % c for c in new)),
                                        list(new.values()) + [rid]).rowcount
    finally:
        db.close()
    return n, left

def cc_head_gaps(db_path, cfg, tbl=None, receipt=None):
    """Proof condition 9: where the board does not match the live roster. EVERY company counts.

    - heads: [[slug, company, why]] - a live workspace with no head, or whose head is no card, an
      inactive card, or a card bound to no live agent;
    - no_card: [[agent, why]] - a live agent with no active card;
    - two_cards: [[agent, [card ids]]] - one live agent on two cards, anywhere in the table;
    - two_workspace_cards: [[agent, [[slug, company, card id, is_active]]]] - two or more live
      workspaces naming DIFFERENT cards of one live agent (the app keeps one active card per
      agent, so one of those workspaces ends headed by an inactive card; read from what the
      workspaces name, so it is still found after the app switched one card off);
    - retire: [card id] - an active card no live agent answers that the app itself would retire and
      that is provably ours (``_proven_ours`` with the converter's ``receipt``, as _settle_board has it);
    - unknown_cards: [card id] - a WARNING, never a gap: the cards no live agent answers that nothing
      proves ours and that would fail 5 or 9 if they were (active where the app retires, bound to an
      agent that is not live, or active with an open task)."""
    tbl = tbl or table()
    live = {k.lower(): k for k in _rows(cfg)}
    db = sqlite3.connect(str(db_path))
    try:
        ws_cols, ag_cols = _cols(db, "workspaces"), _cols(db, "agents")
        if not ws_cols or not ag_cols:
            raise RuntimeError("no workspaces/agents tables in %s" % db_path)
        ws, cards = _read_board(db)
        t_cols = _cols(db, "tasks")
        busy = {r[0] for r in db.execute(
            "SELECT assigned_agent_id FROM tasks WHERE lower(COALESCE(status,'')) NOT IN (%s)%s" % (
                ",".join("?" * len(_OPEN_TASK_EXCLUDED)),
                " AND COALESCE(archived_at,'')=''" if "archived_at" in t_cols else ""),
            _OPEN_TASK_EXCLUDED)} if {"assigned_agent_id", "status"} <= set(t_cols) else set()
    finally:
        db.close()
    by_card = {c["id"]: c for c in cards}
    rows = [w for w in ws if w["archived_at"] is None]
    out = {"workspaces": len(rows), "agents": len(live), "cards": sum(c["is_active"] for c in cards),
           "companies": len({w["company_id"] for w in rows}), "heads": [], "no_card": [], "two_cards": [],
           "two_workspace_cards": [], "retire": [], "unknown_cards": [],
           "note": "" if "head_agent_id" in ws_cols else "this board has no head_agent_id column: heads not checked"}
    for w in (rows if "head_agent_id" in ws_cols else ()):
        card = by_card.get(w["head_agent_id"])
        why = "no head" if not w["head_agent_id"] else "head %s is no card" % w["head_agent_id"] if card is None else \
            "head %s is inactive" % card["id"] if not card["is_active"] else \
            "head %s is bound to no live agent" % card["id"] if not _claim(card, live) else ""
        if why:
            out["heads"].append([w["slug"] or w["id"], w["company_id"], why])
    named = {}
    for w in rows if "head_agent_id" in ws_cols else ():
        card = by_card.get(w["head_agent_id"])
        agent = _claim(card, live) if card else None
        if agent:
            named.setdefault(agent, []).append(
                [w["slug"] or w["id"], w["company_id"], card["id"], 1 if card["is_active"] else 0])
    out["two_workspace_cards"] = [[agent, entries] for agent, entries in sorted(named.items())
                                  if len({e[2] for e in entries}) > 1]
    for low, agent in sorted(live.items()):
        answers = [c["id"] for c in cards if _claim(c, live) == agent]
        active = [i for i in answers if by_card[i]["is_active"]]
        bound = [c["id"] for c in cards if str(c["openclaw_agent_id"] or "").lower() == low]
        if not active:
            out["no_card"].append([agent, "card %s is inactive" % answers[0] if answers else "no card"])
        if len(active) > 1 or len(bound) > 1:
            out["two_cards"].append([agent, sorted(set(active) | set(bound))])
    teams, proven = _client_teams(ws, cards, tbl), _proven_ours(tbl, receipt)
    for c in sorted((c for c in cards if not _claim(c, live)), key=lambda c: c["id"]):
        # an older board records no retirement: every card there reads active
        retires = "is_active" in ag_cols and c["is_active"] and _app_retires(c, teams)
        if proven(c):
            if retires:
                out["retire"].append(c["id"])
        elif retires or c["openclaw_agent_id"] or c["is_active"] and c["id"] in busy:
            out["unknown_cards"].append(c["id"])
    return out

def release_group(db_path, cfg, group, head, was):
    """The head of ``group`` cannot come back, so its old agents did: bind every agent row
    reconcile_cc moved (``was``: row id -> old runtime id) back to its live old agent, and
    release the converter-made group row (archived; head cleared where there is no archive
    column). Never deletes a row. Returns the number of rows changed."""
    live = set(_rows(cfg))
    n = 0
    db = sqlite3.connect(str(db_path))
    try:
        with db:
            for aid, old in sorted((was or {}).items()):
                got = db.execute("SELECT openclaw_agent_id FROM agents WHERE id=?", (aid,)).fetchone()
                if got and old in live and str(got[0] or "") not in live and not db.execute(
                        "SELECT 1 FROM agents WHERE lower(openclaw_agent_id)=lower(?)", (old,)).fetchone():
                    db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=?", (old, aid))
                    n += 1
            cols = _cols(db, "workspaces")
            gid = "dept-%s" % group
            # a specialty row of the group whose old agent is live but carries no agent row gets one
            rows = _rows(cfg)
            arch = " AND archived_at IS NULL" if "archived_at" in cols else ""
            for wid, slug in (db.execute("SELECT id, slug FROM workspaces WHERE lower(department_group)=lower(?) "
                                         "AND id<>?" + arch, (group, gid)).fetchall()
                              if "department_group" in cols else ()):
                old = next((x for x in ("dept-%s" % slug, str(slug)) if x in live), None)
                if old and not db.execute(
                        "SELECT 1 FROM agents a JOIN workspaces w ON w.id=a.workspace_id WHERE lower(a.openclaw_agent_id)=lower(?)"
                        + arch.replace("archived_at", "w.archived_at"), (old,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO agents (id, workspace_id, name, role, is_master, openclaw_agent_id) "
                               "VALUES (?,?,?,?,0,?)", ("legacy-agent-%s" % old, wid,
                                                        str((rows.get(old) or {}).get("name") or old), "Specialist", old))
                    n += 1
            if "archived_at" in cols:
                stamp = ", archived_reason='%s'" % RELEASE_REASON if "archived_reason" in cols else ""
                n += db.execute("UPDATE workspaces SET archived_at=datetime('now')%s WHERE id=? AND archived_at IS NULL"
                                % stamp, (gid,)).rowcount
            if "head_agent_id" in cols:
                n += db.execute("UPDATE workspaces SET head_agent_id=NULL WHERE id=? AND head_agent_id IS NOT NULL",
                                (gid,)).rowcount
    finally:
        db.close()
    return n


def _tenant_scope(db, ws_cols, tenant, live):
    """Companies _ambiguous_groups and board_unresolved look at: the tenant alone when one is
    known; else every company on the board (a board with no tenant named, e.g. a fixture)."""
    if tenant and "company_id" in ws_cols:
        return [tenant]
    if "company_id" not in ws_cols:
        return [None]
    return [r[0] for r in db.execute("SELECT DISTINCT company_id FROM workspaces WHERE company_id IS NOT NULL")]


def _ambiguous_groups(db, ws_cols, live, heads, tenant=None):
    """The Command Center resolver (resolveDepartmentHead) holds a task when a rank
    answers twice. Replays its three ranks per company and group: runtime-id binding,
    group head, slug head. Returns ["<group>:ambiguous"] for each group held."""
    ag = _cols(db, "agents")
    if not {"company_id", "department_group", "head_agent_id"} <= set(ws_cols) or "openclaw_agent_id" not in ag:
        return []
    live_w = " AND w.archived_at IS NULL" if "archived_at" in ws_cols else ""
    out = []
    low_live = {str(x).lower() for x in live}
    companies = _tenant_scope(db, ws_cols, tenant, live)
    # the app never answers for the placeholder company once a client's own is on the board
    companies = [c for c in companies if not _placeholder_company(c)] or companies
    for co in companies:
        for rid, dept in sorted(heads.items()):
            if rid.lower() not in low_live:
                continue
            gid = dept.get("id")
            ranks = (
                ("SELECT a.id FROM agents a JOIN workspaces w ON w.id=a.workspace_id WHERE lower(a.openclaw_agent_id)=? "
                 "AND w.company_id=?" + live_w + " LIMIT 2", (rid.lower(), co)),
                ("SELECT a.id FROM workspaces w JOIN agents a ON a.id=w.head_agent_id WHERE w.company_id=?" + live_w +
                 " AND lower(w.department_group)=? LIMIT 3", (co, str(gid).lower())),
                ("SELECT a.id FROM workspaces w JOIN agents a ON a.id=w.head_agent_id WHERE w.company_id=?" + live_w +
                 " AND (lower(w.slug)=? OR lower(w.id)=?) LIMIT 3", (co, str(gid).lower(), str(gid).lower())))
            for sql, args in ranks:
                got = db.execute(sql, args).fetchall()
                if len(got) == 1:
                    break
                if len(got) > 1:
                    out.append("%s:ambiguous" % gid)
                    break
    return out


def group_row_archived(db_path, group):
    """True when the group's own workspace row is archived (an operator's call, or a dedupe)."""
    db = sqlite3.connect(str(db_path))
    try:
        if "archived_at" not in _cols(db, "workspaces"):
            return False
        return bool(db.execute("SELECT 1 FROM workspaces WHERE slug=? AND archived_at IS NOT NULL", (group,)).fetchone())
    finally:
        db.close()


def cc_stale_refs(db_path, cfg, state=None, tenant=None, receipt=None):
    """Board references that no longer reach a runnable agent, scoped per company.

    - dead_bound: [[company, card id, bound id]] - a card bound to a runtime id that is not live;
    - tasks_on_dead_cards: [[company, task id, card id]] - an OPEN task assigned to a card that is
      inactive (is_active=0), unbound, or bound to a non-live id;
    - live_id_on_two_cards: [[company, runtime id, [card ids]]] - one live runtime id on two cards.
    All empty means the board agrees with the live roster. A card no live agent answers and nothing
    proves ours (U35) is left out while active, its dead binding always: the converter never changes
    it, and cc_head_gaps lists it in ``unknown_cards``."""
    tbl = table()
    live = _rows(cfg)
    low_live = {k.lower() for k in live}
    db = sqlite3.connect(str(db_path))
    try:
        ws_cols, ag_cols = _cols(db, "workspaces"), _cols(db, "agents")
        if not {"id", "company_id"} <= set(ws_cols) or "openclaw_agent_id" not in ag_cols:
            return {"dead_bound": [], "tasks_on_dead_cards": [], "live_id_on_two_cards": []}
        if tenant is None:
            tenant = _tenant_company(db_path, state)
        co_sql, co_args = (" AND w.company_id=?", (tenant,)) if tenant else ("", ())
        has_active = "is_active" in ag_cols
        by_low, proven = {k.lower(): k for k in live}, _proven_ours(tbl, receipt)
        theirs = {c["id"]: c["is_active"] for c in _read_board(db)[1] if not _claim(c, by_low) and not proven(c)}
        dead_bound, two = [], {}
        for aid, bound, company in db.execute(
                "SELECT a.id, a.openclaw_agent_id, w.company_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE COALESCE(a.openclaw_agent_id,'')<>''" + co_sql + " ORDER BY w.company_id, a.id",
                co_args).fetchall():
            low = str(bound).lower()
            if low not in low_live:
                if aid not in theirs:
                    dead_bound.append([company, aid, bound])
            else:
                two.setdefault((company, low, bound), []).append(aid)
        two_list = [[co, rid, ids] for (co, _low, rid), ids in sorted(two.items()) if len(ids) > 1]
        tasks = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
            t_cols = _cols(db, "tasks")
            if {"id", "assigned_agent_id", "status"} <= set(t_cols):
                ph = ",".join("?" * len(_OPEN_TASK_EXCLUDED))
                sql = ("SELECT w.company_id, t.id, a.id, COALESCE(a.openclaw_agent_id,''), COALESCE(%s,1) "
                       "FROM tasks t JOIN agents a ON a.id=t.assigned_agent_id "
                       "JOIN workspaces w ON w.id=a.workspace_id "
                       "WHERE COALESCE(t.assigned_agent_id,'')<>'' AND COALESCE(%s,'')='' "
                       "AND lower(COALESCE(t.status,'')) NOT IN (%s)" % (
                           "a.is_active" if has_active else "1",
                           "w.archived_at" if "archived_at" in ws_cols else "NULL", ph))
                if "archived_at" in t_cols:
                    sql += " AND COALESCE(t.archived_at,'')=''"
                sql += co_sql + " ORDER BY w.company_id, t.id"
                for company, tid, aid, bound, active in db.execute(sql, list(_OPEN_TASK_EXCLUDED) + list(co_args)).fetchall():
                    if ((has_active and int(active or 0) == 0) or not bound or bound.lower() not in low_live) \
                            and not theirs.get(aid):
                        tasks.append([company, tid, aid])
        return {"dead_bound": dead_bound, "tasks_on_dead_cards": tasks, "live_id_on_two_cards": two_list}
    finally:
        db.close()


def board_unresolved(db_path, cfg, tbl=None, state=None, tenant=None):
    """Workspace rows no live agent answers: [slug]. Mirrors the Command Center
    resolver: its own agent, else the live head of its department_group. Scoped to
    the tenant company once (``tenant``; else the env/build-state company; else the
    companies holding a live-bound card)."""
    tbl = tbl or table()
    live = set(_rows(cfg))
    low_live = {x.lower() for x in live}
    heads = head_map(tbl)
    db = sqlite3.connect(str(db_path))
    try:
        cols = _cols(db, "workspaces")
        if tenant is None:
            tenant = _tenant_company(db_path, state)
        companies = _tenant_scope(db, cols, tenant, live)
        co_sql, co_args = (" AND company_id=?", (tenant,)) if tenant and "company_id" in cols else ("", ())
        where = (" WHERE archived_at IS NULL" if "archived_at" in cols else "") + co_sql
        out = _ambiguous_groups(db, cols, live, heads, tenant)
        # the resolver's first rank: an agents row carrying the runtime id (None: board has no such column)
        bound = {str(r[0] or "").lower() for r in db.execute(
            "SELECT a.openclaw_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id" +
            (where.replace("archived_at", "w.archived_at") if where else " WHERE 1=1"), co_args)} \
            if "openclaw_agent_id" in _cols(db, "agents") else None
        # head card id -> the live agent it answers for (None: this board has no binding column to read)
        answers = None if bound is None else {r[0]: str(r[1] or r[0]).lower() for r in db.execute(
            "SELECT id, openclaw_agent_id FROM agents") if str(r[1] or r[0]).lower() in low_live}
        # resolver rank 2: a live workspace of the group must name the head. A group row archived
        # by someone else leaves the head with no workspace to answer from. A kept department of the
        # group is headed by its own agent: that does not name the group's head.
        group_named = "head_agent_id" in cols and "department_group" in cols
        heads_on = [(r[0], str(r[1] or "").lower(), r[2]) for r in db.execute(
            "SELECT slug, %s, head_agent_id FROM workspaces%s" % ("department_group" if group_named else "NULL", where),
            co_args) if r[2]] if "head_agent_id" in cols else []
        named = {g for _s, g, c in heads_on if answers is None or answers.get(c) == _head_agent(g, tbl).lower()}
        sql = "SELECT slug, %s, company_id FROM workspaces%s" % (
            "department_group" if "department_group" in cols else "NULL", where) \
            if "company_id" in cols else "SELECT slug, %s, NULL FROM workspaces%s" % (
                "department_group" if "department_group" in cols else "NULL", where)
        for slug, group, company in db.execute(sql, co_args):
            slug = str(slug or "")
            if slug == "default":
                continue
            if slug.lower() == "ceo" and roster.resolve_ceo_id(cfg) in live and (
                    bound is None or roster.resolve_ceo_id(cfg).lower() in bound):
                continue  # the CEO card is bound to the live CEO (no department group on older boards)
            if "department_group" not in cols:
                # Older board: the group is the department the slug's specialty belongs to
                # (what migration 182 fills), not the slug itself.
                ours = _resolve_ours(slug, tbl)
                group = ours.get("group")
                if not group:
                    detail = roster.department_for_specialty(ours.get("name") or slug, tbl)
                    group = detail[0] if detail else None
            own = [x for x in ("dept-%s" % slug, slug) if x in live]
            if own and (bound is None or {x.lower() for x in own} & bound):
                continue
            head = _head_agent(group) if group else ""
            if head and head.lower() in low_live and (not group_named or str(group or "").lower() in named):
                continue
            if not own and not head and answers and any(s == slug and c in answers for s, _g, c in heads_on):
                continue  # a client's own team with no agent of its own, headed by a live agent's card
            out.append(slug)
        return sorted(out)
    finally:
        db.close()


# ─── one home per specialty (SOP placement) ────────────────────────────────
PHYSICAL_HOME = {"general-task": "operations-delivery"}


def repoint_links(root, old, new, depts=None, exact=None):
    """After ``old`` is renamed to ``new``, repoint every symlink in the workspace (and in
    ``depts`` when that tree lives outside it) that targeted it (or something under it),
    keeping relative links relative. ``exact`` maps an old file path to where its bytes
    really landed (a differing duplicate kept as ``<name>.from-<group>-<sha8>``). Records each
    change in state/department-link-repoints.json. Never raises: a link it cannot swap is
    printed and left as it was. Returns [(link, was, now)]."""
    old, new, rows = os.path.normpath(str(old)), os.path.normpath(str(new)), []
    # old is gone, so realpath resolves its parent only: an absolute link spelled through
    # another path (/var vs /private/var, a symlinked home) still matches on the second pass.
    old_real, new_real = os.path.realpath(old), os.path.realpath(new)
    exact = {k2: v2 for k, v in (exact or {}).items()
             for k2, v2 in ((os.path.normpath(k), os.path.normpath(v)), (os.path.realpath(k), os.path.realpath(v)))}
    tops = [Path(root) / "workspace"]
    if depts and not os.path.realpath(depts).startswith(os.path.realpath(tops[0]) + os.sep):
        tops.append(Path(depts))
    links = []
    for top in tops:
        for here, dirs, files in os.walk(top):  # followlinks=False: never walks into a link
            dirs[:] = [d for d in dirs if d not in (".consolidated-duplicates", "node_modules", ".git")]
            links += [os.path.join(here, n) for n in dirs + files if os.path.islink(os.path.join(here, n))]

    def moved(tgt, o, n):
        return None if tgt != o and not tgt.startswith(o + os.sep) else exact.get(tgt, n + tgt[len(o):])

    def swap(link, raw, fresh):
        tmp = "%s.repoint-%s" % (link, uuid.uuid4().hex[:8])  # fresh name: a stale temp never blocks the swap
        try:
            os.symlink(fresh, tmp)
            os.replace(tmp, link)  # atomic: the link is never missing
            rows.append((link, raw, fresh))
        except OSError as exc:
            print("link not repointed: %s (%s)" % (link, exc))
            if os.path.lexists(tmp):
                os.unlink(tmp)

    later = []
    for link in links:
        try:
            raw = os.readlink(link)
        except OSError:
            continue
        here = os.path.dirname(link)
        fresh = moved(os.path.normpath(raw if os.path.isabs(raw) else os.path.join(here, raw)), old, new)
        if fresh is None:
            later.append((link, raw, here))
        else:
            swap(link, raw, fresh if os.path.isabs(raw) else os.path.relpath(fresh, here))
    for link, raw, here in later:  # after the first pass: a link reached through a repointed one already resolves
        if os.path.exists(link):
            continue
        fresh = moved(os.path.realpath(os.path.join(here, raw)), old_real, new_real)
        if fresh is not None:
            swap(link, raw, fresh if os.path.isabs(raw) else os.path.relpath(fresh, os.path.realpath(here)))
    if rows:
        rec = Path(root) / "state" / "department-link-repoints.json"
        try:
            have = json.loads(rec.read_text()).get("repoints", []) if rec.is_file() else []
            rec.parent.mkdir(parents=True, exist_ok=True)
            rec.write_text(json.dumps({"repoints": have + [{"link": a, "was": b, "now": c} for a, b, c in rows]}, indent=1))
        except (OSError, ValueError) as exc:
            print("link-repoint record not written: %s" % exc)
    return rows


def dangling_department_links(depts_root):
    """Top-level department symlinks whose target is gone: [(link, target)]."""
    depts = Path(depts_root)
    if not depts.is_dir():
        return []
    return [(str(p), os.readlink(p)) for p in sorted(depts.iterdir()) if p.is_symlink() and not p.exists()]


def consolidate_homes(root, depts_root, tbl=None):
    """Every shipped specialty folder lives under exactly one group.

    A half-converted box: presentations under four groups, ``billing`` beside
    ``billing-finance``, ``legal`` beside ``legal-compliance``. A duplicate is
    merged into the home folder without losing a byte (missing files copied,
    a differing file kept beside as ``<name>.from-<group>-<sha8>``) and the
    emptied duplicate is MOVED to ``workspace/.consolidated-duplicates``,
    never deleted. A folder that names no shipped specialty (a client's own)
    is never touched. Returns [(from, to)].

    F1 (RC1): a list of trees consolidates each tree in place (never a
    folder moved across trees); a single tree behaves exactly as before.
    """
    tbl = tbl or table()
    if isinstance(depts_root, (list, tuple)):
        _moves = []
        for _one in depts_root:
            _moves.extend(consolidate_homes(root, Path(_one), tbl))
        return _moves
    depts = Path(depts_root)
    groups = set((tbl.get("departments") or {}))
    aliases = {str(k): str(v) for k, v in (tbl.get("aliases") or {}).items()}
    archive = Path(root) / "workspace" / ".consolidated-duplicates"
    moves = []
    if not depts.is_dir():
        return moves
    for group in sorted(g for g in groups if (depts / g).is_dir() and not (depts / g).is_symlink()):
        for folder in sorted((depts / group).iterdir()):
            if not folder.is_dir() or folder.is_symlink() or folder.name.startswith("."):
                continue
            name = aliases.get(folder.name, folder.name)
            found = roster.department_for_specialty(name, tbl)
            if not found or name in groups:
                continue
            home = PHYSICAL_HOME.get(name, found[0])
            target = depts / home / name
            if folder == target:
                continue
            if not target.exists():
                if not (depts / home).is_dir():
                    continue
                # Record every file BEFORE the rename: the old paths vanish with it and
                # ready-check proves a move only from this record (billing -> billing-finance).
                _rows = []
                for _f in sorted(folder.rglob("*")):
                    if _f.is_symlink() or not _f.is_file():
                        continue
                    try:
                        _rows.append({"old_path": str(_f), "new_path": str(target / _f.relative_to(folder)),
                                      "sha256": hashlib.sha256(_f.read_bytes()).hexdigest()})
                    except OSError:
                        pass
                folder.rename(target)
                try:
                    _load("cer_migrate", "migrate-departments-to-ten.py").record_fold_moves(root, _rows)
                except Exception as exc:  # noqa: BLE001 - no record means ready-check still flags it: fail-safe
                    print("fold-moves record not written: %s" % exc)
                repoint_links(root, folder, target, depts)
                moves.append((str(folder), str(target)))
                continue
            fold_rows = []  # old path -> the home copy holding the same bytes (ready-check reads it)
            for path in sorted(folder.rglob("*")):
                if path.is_symlink() or not path.is_file():
                    continue
                rel = path.relative_to(folder)
                dst = target / rel
                data = path.read_bytes()
                row = {"old_path": str(path), "new_path": str(dst), "sha256": hashlib.sha256(data).hexdigest()}
                if dst.is_symlink() and folder.resolve() in dst.resolve().parents:
                    # A link back into the folder being archived is not a second copy: it dangles once the folder moves.
                    dst.unlink()
                if dst.is_file() and dst.read_bytes() == data:
                    fold_rows.append(row)
                    continue
                if dst.exists():
                    dst = dst.with_name("%s.from-%s-%s%s" % (dst.stem, group, hashlib.sha256(data).hexdigest()[:8], dst.suffix))
                    if dst.exists():
                        continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                fold_rows.append(dict(row, new_path=str(dst)))
            try:
                _load("cer_migrate", "migrate-departments-to-ten.py").record_fold_moves(root, fold_rows)
            except Exception as exc:  # noqa: BLE001 - no record means ready-check still flags it: fail-safe
                print("fold-moves record not written: %s" % exc)
            keep = archive / ("%s-%s" % (group, folder.name))
            keep.parent.mkdir(parents=True, exist_ok=True)
            n = 1
            while keep.exists():
                n += 1
                keep = archive / ("%s-%s-%d" % (group, folder.name, n))
            shutil.move(str(folder), str(keep))
            repoint_links(root, folder, target, depts, {r["old_path"]: r["new_path"] for r in fold_rows})
            moves.append((str(folder), str(target)))
    return moves


# ─── the CEO's intent routing table names the eleven heads ─────────────────
ROUTE_BEGIN, ROUTE_END = "<!-- SKILL_INTENT_ROUTING_REFLEX_V1 -->", "<!-- END SKILL_INTENT_ROUTING_REFLEX_V1 -->"
_ROUTE_CELL = re.compile(r"\|\s*`([a-z0-9-]+)`\s*\|\s*$")


def routing_text(cfg, tbl=None, dry=False):
    """Rewrite the retired department names in the CEO's intent-routing table
    (the ``Route to department`` column of AGENTS.md) to the head that now owns
    them: `graphics` becomes `Creative & Media` (graphics). Only that column,
    only inside the routing block, only slugs the department table folds.
    Returns the lines changed; ``dry=True`` only lists them."""
    tbl = tbl or table()
    owner = {str(spec): d.get("label") or k for k, d in (tbl.get("departments") or {}).items()
             for spec in d.get("specialties") or ()}
    ceo = roster.resolve_ceo_id(cfg)
    ws = Path(CEO_WS()) if CEO_WS is not None and CEO_WS() else head_workspace(cfg, ceo)
    path = ws / "AGENTS.md" if ws is not None else None
    if path is None or not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    a, b = text.find(ROUTE_BEGIN), text.find(ROUTE_END)
    if a < 0 or b < a:
        a, b = 0, len(text)  # block missing (older stamp): only table rows ending in a folded slug change
    out, hits = [], []
    for line in text[a:b].split("\n"):
        m = _ROUTE_CELL.search(line)
        if m and m.group(1) in owner and line.lstrip().startswith("|"):
            hits.append(m.group(1))
            line = line[:m.start()] + "| `%s` (%s) |" % (owner[m.group(1)], m.group(1))
        out.append(line)
    if hits and not dry:
        real = Path(os.path.realpath(path))
        real.write_text(text[:a] + "\n".join(out) + text[b:], encoding="utf-8")
    return hits


# ─── one shared copy of AGENTS.md / TOOLS.md / USER.md ─────────────────────
SHARED = ("AGENTS.md", "TOOLS.md", "USER.md")


_GUARD_PROBE = """
import { openRootFile } from %s;
import path from "node:path";
const [ws, link] = process.argv.slice(1);
const r = await openRootFile({ absolutePath: path.join(ws, link), rootPath: ws, boundaryLabel: "workspace root" });
process.exit(r.ok ? 0 : 3);
"""
_GUARD_CACHE = {}


def guard_accepts_links():
    """True only when the installed gateway's own workspace read guard (fs-safe
    ``openRootFile``, what bootstrap reads call) opens a symlink whose target lies
    outside the reader's workspace. Proven live: on OpenClaw 2026.12.8 it rejects
    every final-component symlink, so agents would read AGENTS/TOOLS/USER as missing.
    Any doubt (no gateway, no node, probe error) answers False and copies are used.
    ``OC_REPAIR_LINK_GUARD=accept|reject`` forces the answer (tests)."""
    forced = os.environ.get("OC_REPAIR_LINK_GUARD")
    if forced in ("accept", "reject"):
        return forced == "accept"
    if "v" in _GUARD_CACHE:
        return _GUARD_CACHE["v"]
    ok = False
    exe, node = shutil.which("openclaw"), shutil.which("node")
    if exe and node:
        pkg = Path(os.path.realpath(exe)).parent
        while pkg != pkg.parent and not (pkg / "node_modules" / "@openclaw" / "fs-safe" / "dist" / "advanced.js").is_file():
            pkg = pkg.parent
        mod = pkg / "node_modules" / "@openclaw" / "fs-safe" / "dist" / "advanced.js"
        if mod.is_file():
            import subprocess
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                ws, canon = Path(tmp) / "ws", Path(tmp) / "canon"
                ws.mkdir(), canon.mkdir()
                (canon / "AGENTS.md").write_text("x")
                os.symlink(canon / "AGENTS.md", ws / "AGENTS.md")
                try:
                    ok = subprocess.run([node, "--input-type=module", "-e", _GUARD_PROBE % json.dumps(mod.as_uri()),
                                         str(ws), "AGENTS.md"], capture_output=True, timeout=30).returncode == 0
                except (OSError, subprocess.SubprocessError):
                    ok = False
    _GUARD_CACHE["v"] = ok
    return ok


def _custom_head_ids(state, cfg, tbl):
    """Lower-cased registered ids of roster custom departments (origin client)."""
    try:
        plan = roster.roster(state if isinstance(state, dict) else {},
                             config=cfg if isinstance(cfg, dict) else {}, table=tbl, jobs=[])
    except Exception:  # noqa: BLE001 - roster degraded: no custom-head evidence
        return set()
    out = set()
    head_ids = {str(h.get("id") or "").lower()
                for h in (plan or {}).get("heads") or [] if isinstance(h, dict)}
    for head in (plan or {}).get("custom_heads") or []:
        if isinstance(head, dict) and head.get("id") and str(head.get("origin") or "client") == "client":
            hid = str(head["id"]).lower()
            if hid not in head_ids:      # a real head always wins over a custom row
                out.add(hid)
    return out

def _is_department_workspace(agent_id, folder, canon_ws):
    """True when this registered agent is a managed department workspace (or the
    canonical CEO folder). A CUSTOM agent -- anything not provably a department
    ("not sure = custom", 2026-12-31: unify replaced a custom agent's own
    AGENTS.md with the shared core) -- keeps its own AGENTS/TOOLS/USER."""
    aid = str(agent_id or "").lower()
    if aid.startswith("dept-"):
        return True
    if folder is None:
        return False
    try:
        rp = os.path.realpath(str(folder)).replace(os.sep, "/").rstrip("/")
        cp = os.path.realpath(str(canon_ws)).replace(os.sep, "/").rstrip("/") if canon_ws else ""
    except OSError:
        rp = str(folder).replace(os.sep, "/").rstrip("/")
        cp = str(canon_ws or "").replace(os.sep, "/").rstrip("/")
    if cp and rp == cp:
        return True
    if "/departments/" in rp + "/" or "/workspaces/command-center/" in rp + "/":
        return True
    return False

def unify_shared(root, cfg, state, tbl=None, dry=False):
    """One canonical AGENTS.md / TOOLS.md / USER.md (the CEO workspace's); every
    other department agent workspace holds a SYMLINK to it (Trevor, Dec 15 2026),
    never a copy, and keeps its own real MEMORY.md / SOUL.md / IDENTITY.md (never
    touched). Custom agents (not a department) and custom department heads keep
    their own AGENTS/TOOLS/USER -- never overwritten ("not sure = custom").

    When the installed workspace guard rejects links (``guard_accepts_links``) a
    link would blind the agent, so the same call keeps byte-identical real copies
    instead and turns any link there back into a copy. A differing real file is kept
    beside as ``<name>.bak-unify-<sha8>`` first. Returns changed
    paths; ``dry=True`` only lists them (drift).
    """
    tbl = tbl or table()
    ceo = roster.resolve_ceo_id(cfg)
    cands = [Path(CEO_WS()) if CEO_WS is not None and CEO_WS() else None,
             head_workspace(cfg, ceo), Path(root) / "agents" / ceo]
    ws = next((c for c in cands if c is not None and c.is_dir() and all(
        (c / n).is_file() and not (c / n).is_symlink() and (c / n).stat().st_size > 0 for n in SHARED)), None)
    if ws is None:
        return []
    link = guard_accepts_links()
    changed = []
    custom_heads = _custom_head_ids(state, cfg, tbl)
    # Every registered DEPARTMENT agent that has a workspace. Custom agents
    # (not a department) and custom department heads are never written.
    ids = set(_rows(cfg))
    # A workspace two agents share (a second agent on the CEO's own folder, or
    # two on one folder) is handled once, and the canonical folder never.
    done = {os.path.realpath(ws)}
    for aid in sorted(ids):
        if str(aid).lower() in custom_heads:
            continue
        # the agent's WORKSPACE (what core_files.py --check reads), not agents/<id>
        folder = head_workspace(cfg, aid)
        if folder is None or os.path.realpath(folder) in done:
            continue
        if not _is_department_workspace(aid, folder, ws):
            continue
        done.add(os.path.realpath(folder))
        if not dry:
            folder.mkdir(parents=True, exist_ok=True)
        for name in SHARED:
            mine, canon = folder / name, ws / name
            if mine.is_symlink():
                if link and os.path.realpath(mine) == os.path.realpath(canon):
                    continue
                changed.append(str(mine))
                if not dry:
                    mine.unlink()   # never write through a link
            elif mine.is_file():
                if not link and mine.read_bytes() == canon.read_bytes():
                    continue
                changed.append(str(mine))
                if not dry:
                    data = mine.read_bytes()
                    if data != canon.read_bytes():
                        mine.with_name("%s.bak-unify-%s" % (name, hashlib.sha256(data).hexdigest()[:8])).write_bytes(data)
                    mine.unlink()
            else:
                changed.append(str(mine))
            if not dry:
                if link:
                    os.symlink(os.path.realpath(canon), mine)
                else:
                    mine.write_bytes(canon.read_bytes())
    return changed


def shared_drift(root, cfg, state=None, tbl=None):
    """Paths whose AGENTS/TOOLS/USER copy differs from (or is missing against) the
    CEO's canonical one. Read-only; the converter treats drift as repair-due and
    the repair re-links (or, when the guard rejects links, re-copies) it on every
    updater run, and drift is checked after the marker lands (Trevor, 2026-12-15)."""
    return unify_shared(root, cfg, state or {}, tbl, dry=True)


# ─── SOP placement proof, reindex, persona context ────────────────────────
def sop_placement_gap(depts_root, tbl=None):
    """Specialties that do not sit under exactly one group (or under a retired
    alias name): [(specialty, [groups])]. Empty means the placement gap is 0.

    F1 (RC1): a list of trees joins every tree's gap (deduped rows)."""
    tbl = tbl or table()
    if isinstance(depts_root, (list, tuple)):
        _all = []
        for _one in depts_root:
            for _row in sop_placement_gap(Path(_one), tbl):
                if _row not in _all:
                    _all.append(_row)
        return _all
    depts = Path(depts_root)
    groups = set((tbl.get("departments") or {}))
    aliases = {str(k) for k in (tbl.get("aliases") or {})}
    seen, gap = {}, []
    for group in sorted(g for g in groups if (depts / g).is_dir() and not (depts / g).is_symlink()):
        for child in sorted((depts / group).iterdir()):
            if child.is_dir() and not child.is_symlink() and not child.name.startswith("."):
                seen.setdefault(child.name, []).append(group)
    for name, where in sorted(seen.items()):
        known = roster.department_for_specialty(name, tbl)
        if known and (len(where) > 1 or name in aliases or where[0] != PHYSICAL_HOME.get(name, known[0])):
            gap.append((name, where))
    return gap


def reindex_after_moves(depts_root, moved):
    """Re-index the departments tree once SOP folders moved or merged, via the
    migration tool's own command (``OC_REPAIR_REINDEX_CMD`` overrides, with
    ``{path}``). Returns {"ran", "rc", "reason", "pending"}; a failure leaves
    ``pending`` so the next repair run tries again."""
    if not moved:
        return {"ran": False, "pending": False}
    # F1 (RC1): every tree that had a move is re-indexed once; a failure in
    # any tree leaves the whole step pending, never a silent pass.
    _trees = [Path(_t) for _t in depts_root] if isinstance(depts_root, (list, tuple)) else [Path(depts_root)]
    try:
        migrate = _load("cer_migrate", "migrate-departments-to-ten.py")
        rc, reason = 0, ""
        for _one in _trees:
            rc, reason = migrate.run_reindex_once(os.environ.get("OC_REPAIR_REINDEX_CMD") or None, path=str(_one))
            if rc != 0:
                break
    except Exception as exc:  # noqa: BLE001 - recorded, retried next run
        return {"ran": True, "rc": 127, "reason": str(exc), "pending": True}
    return {"ran": True, "rc": rc, "reason": reason, "pending": rc != 0}


CC_APP_CANDIDATES = ("~/projects/command-center", "/data/projects/command-center",
                     "~/projects/blackceo-command-center", "/data/projects/blackceo-command-center",
                     "~/projects/mission-control", "~/blackceo-command-center",
                     "/opt/mission-control", "/app",
                     "~/.openclaw/command-center", "~/.openclaw/workspaces/command-center", "~/command-center")


def cc_app_dir(db):
    """The folder holding the Command Center's own ``.env.local``: CC_APP_DIR,
    the board's folder, then the same checkout list update-skills.sh walks (the
    board can live in ``~/data`` while the app runs from ``~/projects/mission-control``).
    None when no checkout has one."""
    cands = [os.environ.get("CC_APP_DIR") or "", str(_APP_OF.get(os.path.realpath(db)) or ""),
             str(Path(db).parent)] + list(CC_APP_CANDIDATES)
    for raw in cands:
        if raw and (Path(os.path.expanduser(raw)) / ".env.local").is_file():
            return Path(os.path.expanduser(raw))
    return None


def persona_context(db, root=None):
    """Write/verify MC_PERSONA_COMPANY_CONTEXTS_JSON for every company id the board
    uses (including ``default``) with the fleet's own tool. (rc, message). A box
    whose Command Center has no ``.env.local`` anywhere has nothing to write: rc 0."""
    app = cc_app_dir(db)
    if app is None:
        return 0, "not applicable: no Command Center .env.local on this box"
    for base in (HERE.parent.parent / "shared-utils", HERE.parent / "shared-utils"):
        if (base / "ensure_persona_contexts.py").is_file():
            sys.path.insert(0, str(base))
            try:
                tool = _load_path("cer_persona_ctx", base / "ensure_persona_contexts.py")
                oc = Path(root or os.environ.get("OPENCLAW_ROOT") or Path.home() / ".openclaw")
                return tool.run(app, oc)
            finally:
                sys.path.remove(str(base))
    return 4, "ensure_persona_contexts.py not installed"


def _load_path(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ─── the one call the converter makes ──────────────────────────────────────
def finish(root, cfg, state, receipt=None, tbl=None, depts_root=None):
    """Non-config steps of the repair (the config step is ``repair_cfg`` inside the
    converter's own locked write): memory carry, per-head files, CC board."""
    tbl = tbl or table()
    report = {"carried": carry_memories(root, cfg, state, receipt, tbl)}
    report["files"] = regenerate_files(root, cfg, state, tbl)
    report["routing"] = routing_text(cfg, tbl)
    report["shared_drift"] = shared_drift(root, cfg, state, tbl)   # reported, then re-synced
    report["shared"] = unify_shared(root, cfg, state, tbl)
    report["shared_mode"] = "link" if guard_accepts_links() else "copy"
    if depts_root:
        report["homes"] = consolidate_homes(root, depts_root, tbl)
        retry = bool(((receipt or {}).get("repair") or {}).get("reindex", {}).get("pending"))
        report["reindex"] = reindex_after_moves(depts_root, report["homes"] or retry)
        report["sop_gap"] = sop_placement_gap(depts_root, tbl)
        report["dangling_links"] = [d for r in (depts_root if isinstance(depts_root, (list, tuple)) else [depts_root]) for d in dangling_department_links(r)]
    try:
        db = find_cc_db(root, state)
        report["cc"] = reconcile_cc(db, cfg, state, tbl, receipt) if db else {"skipped": "no Command Center database"}
    except BoardUnproven as exc:
        db, report["cc"] = None, {"skipped": str(exc)}
    if db:
        report["persona_context"] = persona_context(db, root)
    return report
