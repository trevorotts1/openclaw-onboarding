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
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import sqlite3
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
def find_cc_db(root, state=None):
    """The board the running Command Center opens, by the repo's shared
    resolver (env, .env.local DATABASE_PATH, ~/data/mission-control.db); a
    0-byte layout file never wins. None when the resolver finds no file."""
    path = HERE.parent.parent / "shared-utils" / "resolve_db.py"
    if not path.is_file():
        return None
    found = _load_path("cer_resolve_db", path).resolve_cc_db()
    return found if str(found) not in ("", ".") and found.is_file() else None


def _cols(db, table_name):
    return [r[1] for r in db.execute("PRAGMA table_info(%s)" % table_name)]


RELEASE_REASON = "core-convert: head gone"  # stamped on the group row release_group archives
_CC_PLACEHOLDER_COMPANIES = frozenset({"default", "my-company", "your-company", "stephanie", "client",
                                       "your-company-name", "company", "example", "template"})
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
    an earlier pass, e.g. Star Bobatoon / Lyric Hawkins Mac), reactivate it the
    way the Command Center's own roster reconciliation does (is_active = 1) and
    return it: the runtime runs this live head, so its card is active."""
    return _card_for_head(db, _head_agent(group), group, company, live, ws_cols, ag_cols)


def _card_for_head(db, head_id, hint, company, live, ws_cols, ag_cols=None):
    """Active card bound to live ``head_id`` in one company (reactivated if inactive)."""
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
    card = str(card_id or "").strip().lower()
    card_slug = re.sub(r"^(?:da-agent-|head-agent-|dept-)", "", card)
    for kept_id in sorted(roster._kept_agent_ids(st)):
        k = str(kept_id).strip().lower()
        k_slug = k[5:] if k.startswith("dept-") else k
        if card == k or card_slug == k_slug:
            head = live_by.get(k) or live_by.get("dept-" + k_slug) or live_by.get(k_slug)
            return _card_for_head(db, head or kept_id, k_slug, company, live, ws_cols, ag_cols)
    slug_l = str(slug or "").lower()
    # U24: a live head (kept or custom) whose slug matches the card's workspace
    # answers for it; the alias map's group head is only the fallback.
    live_head = ""
    for cand in sorted({slug_l, card_slug} - {""}):
        head = live_by.get("dept-" + cand) or live_by.get(cand)
        if head:
            live_head = live_head or head
            card = _card_for_head(db, head, cand, company, live, ws_cols, ag_cols)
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
        # "Gov Contracting" declared without a slug matches workspace gov-contracting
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


def reconcile_cc(db_path, cfg, state, tbl=None):
    """Make the board match the live roster; never deletes a row.

    - every workspace row filed under an ours alias gets its ``department_group``
      (so the resolver reaches the live head); a declared custom keeps none;
    - a workspace row exists for every live head's department;
    - a card bound to a retired runtime id is UNBOUND (old value in ``was``),
      never rebound to the head: that is the duplicate the resolver calls
      ambiguous. A legacy card a workspace names as head first drops that link;
    - open tasks on inactive, unbound or dead-bound cards move to the
      same-company group head card (``tasks_moved`` for rollback; with no
      department_group a recorded keep's or custom head's card follows its live
      head, and an unresolved card is left and counted in ``tasks_left``);
    - the master (CEO) card carries the CEO name and the CEO's runtime id.
    Writes are restricted to the tenant company (``tenant``); other companies
    are reported in ``others`` and never changed. Returns a dict of counts
    (all zero on a reconciled board)."""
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
              "tasks_moved": [], "tasks_left": 0, "tenant": tenant, "others": []}
    was = result["was"] = {}  # agent row id -> runtime id it carried before we cleared it (first one wins)
    db = sqlite3.connect(str(db_path))
    try:
        ws_cols, ag_cols = _cols(db, "workspaces"), _cols(db, "agents")
        if not ws_cols:
            return result
        has_co = "company_id" in ws_cols
        has_oco = "openclaw_agent_id" in ag_cols
        has_active = "is_active" in ag_cols
        co_sql, co_args = (" AND company_id=?", (tenant,)) if tenant and has_co else ("", ())
        if tenant and has_co and has_oco:
            # other companies are reported (cards naming a non-live runtime id), never changed
            result["others"] = sorted(r[0] for r in db.execute(
                "SELECT a.id, a.openclaw_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE w.company_id IS NOT NULL AND w.company_id<>? AND COALESCE(a.openclaw_agent_id,'')<>''",
                (tenant,)) if str(r[1]).lower() not in low_live)
        with db:
            if "department_group" in ws_cols:
                where = " WHERE archived_at IS NULL" if "archived_at" in ws_cols else ""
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
                    if agent not in live or dept_id in existing:
                        continue
                    # the group's physical home already answers for it (group "general" lives in the
                    # general-task workspace): a second group row would split its head card in two
                    if db.execute("SELECT 1 FROM workspaces WHERE lower(slug)=? AND lower(department_group)=?%s" % (
                            " AND archived_at IS NULL" if "archived_at" in ws_cols else ""),
                            (agent[5:].lower(), dept_id.lower())).fetchone():
                        continue
                    cols = ["id", "name", "slug", "department_group"]
                    vals = ["dept-%s" % dept_id, str(dept.get("label") or dept_id), dept_id, dept_id]
                    if has_co and (tenant or company):
                        cols.append("company_id")
                        vals.append(tenant or company[0])
                    db.execute("INSERT OR IGNORE INTO workspaces (%s) VALUES (%s)" % (
                        ",".join(cols), ",".join("?" * len(cols))), vals)
                    result["head_rows"] += 1
            held = set()  # live heads whose group row an operator (or dedupe) archived: nothing is bound into it
            if "department_group" in ws_cols and "archived_at" in ws_cols:
                for dept_id, dept in sorted((tbl.get("departments") or {}).items()):
                    agent = str(dept.get("agent") or "dept-%s" % dept_id)
                    if agent not in live or agent == ceo:
                        continue
                    if "archived_reason" in ws_cols:
                        # only our own release comes back; an operator or dedupe archive stays archived
                        db.execute("UPDATE workspaces SET archived_at=NULL, archived_reason=NULL WHERE id=? "
                                   "AND archived_at IS NOT NULL AND archived_reason=?" + co_sql.replace("company_id", "company_id"),
                                   ("dept-%s" % dept_id, RELEASE_REASON) + co_args)
                    arch = " AND archived_at IS NOT NULL" + co_sql
                    if db.execute("SELECT 1 FROM workspaces WHERE slug=?" + arch, (dept_id,) + co_args).fetchone():
                        held.add(agent)
            result["held"] = sorted(held)
            if has_oco:
                sql = "SELECT a.id, a.openclaw_agent_id, a.is_master FROM agents a" \
                    if "is_master" in ag_cols else "SELECT a.id, a.openclaw_agent_id, 0 FROM agents a"
                args = ()
                if tenant and has_co:
                    sql += " JOIN workspaces w ON w.id=a.workspace_id AND w.company_id=?"
                    args = (tenant,)
                # U2: the CEO card of an older build was bound to the literal ``main``
                # (or dept-ceo) when the box's CEO is another agent: re-point it to the
                # live CEO (never leave it flagged as dead-bound). A card that is not
                # the master card is unbound, the same as any other retired binding;
                # the one-card-per-live-id dedupe below settles any duplicate.
                legacy_ceo = ("main", "dept-ceo")
                for aid, bound, is_master in db.execute(sql, args).fetchall():
                    if bound and bound.lower() in low_live:
                        continue
                    if not bound and aid in live:
                        db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=?", (aid, aid))
                        result["rebound"] += 1
                        continue
                    if not bound:
                        continue
                    if bound.lower() in legacy_ceo and ceo.lower() in low_live \
                            and int(is_master or 0) == 1:
                        was.setdefault(aid, bound)
                        db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=? AND openclaw_agent_id=?",
                                   (ceo, aid, bound))
                        result["ceo_card"] += 1
                        continue
                    was.setdefault(aid, bound)
                    if "head_agent_id" in ws_cols:
                        # G4a: drop a retired workspace's head link to this legacy card first
                        _drop_retired_ws_head(db, ws_cols, live, low_live, aid, tenant)
                    db.execute("UPDATE agents SET openclaw_agent_id='' WHERE id=? AND openclaw_agent_id=?", (aid, bound))
                    result["rebound"] += 1
                # a row per head: the runtime id and the workspace's head_agent_id
                if "department_group" in ws_cols:
                    for dept_id, dept in sorted((tbl.get("departments") or {}).items()):
                        agent = str(dept.get("agent") or "dept-%s" % dept_id)
                        if agent not in live or agent == ceo or agent in held:
                            continue
                        live_only = " AND archived_at IS NULL" if "archived_at" in ws_cols else ""
                        # an existing live head binding outranks picking a new workspace: a live workspace that
                        # names a card in itself bound to this head (e.g. head-agent-marketing in ws marketing)
                        # wins, then one naming any live-bound card, then the group's own row, then the lowest id.
                        live_ws = " AND wa.archived_at IS NULL" if "archived_at" in ws_cols else ""
                        own_card = any_card = ""
                        bound_args = (agent, agent)
                        if "head_agent_id" in ws_cols:
                            own_card = ("CASE WHEN COALESCE(w.head_agent_id,'')<>'' AND w.head_agent_id IN "
                                        "(SELECT a.id FROM agents a WHERE a.workspace_id=w.id AND lower(a.openclaw_agent_id)=lower(?)) "
                                        "THEN 0 ELSE 1 END, ")
                            any_card = ("CASE WHEN COALESCE(w.head_agent_id,'')<>'' AND w.head_agent_id IN "
                                        "(SELECT a.id FROM agents a JOIN workspaces wa ON wa.id=a.workspace_id "
                                        "WHERE lower(a.openclaw_agent_id)=lower(?)" + live_ws + ") THEN 0 ELSE 1 END, ")
                            bound_args = (agent, agent)
                        else:
                            bound_args = ()
                        # one head row per company that has cards in this department, not just the first company
                        if has_co:
                            wids = []
                            for (co,) in db.execute("SELECT DISTINCT company_id FROM workspaces WHERE department_group=? "
                                                    "AND company_id IS NOT NULL" + live_only + co_sql,
                                                    (dept_id,) + co_args).fetchall():
                                w = db.execute("SELECT w.id FROM workspaces w WHERE w.company_id=? AND w.department_group=?" +
                                               (" AND w.archived_at IS NULL" if "archived_at" in ws_cols else "") +
                                               " ORDER BY " + own_card + any_card +
                                               "(lower(w.slug)=lower(?)) DESC, (lower(w.id)=lower(?)) DESC, w.id LIMIT 1",
                                               (co, dept_id) + bound_args + (dept_id, dept_id)).fetchone()
                                if w:
                                    wids.append(w[0])
                        else:
                            got = db.execute("SELECT w.id FROM workspaces w WHERE (lower(w.department_group)=lower(?) "
                                             "OR lower(w.slug)=lower(?))" +
                                             (" AND w.archived_at IS NULL" if "archived_at" in ws_cols else "") +
                                             " ORDER BY " + own_card + any_card +
                                             "(lower(w.slug)=lower(?)) DESC, (lower(w.id)=lower(?)) DESC, w.id LIMIT 1",
                                             (dept_id, dept_id) + bound_args + (dept_id, dept_id)).fetchone()
                            wids = [got[0]] if got else []
                        for wid in wids:
                            # prefer the card this group row names, then a card any workspace names as head, so the
                            # unnamed duplicate is the one cleared below. Only cards in LIVE workspaces count.
                            live_card = ("SELECT a.id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                                         "WHERE lower(a.openclaw_agent_id)=lower(?) AND a.workspace_id=?" +
                                         (" AND w.archived_at IS NULL" if "archived_at" in ws_cols else ""))
                            row = db.execute(live_card +
                                             " ORDER BY (a.id=(SELECT head_agent_id FROM workspaces WHERE id=?)) DESC, "
                                             "(a.id IN (SELECT head_agent_id FROM workspaces WHERE COALESCE(head_agent_id,'')<>'')) DESC, a.id",
                                             (agent, wid, wid)).fetchone() \
                                or db.execute("SELECT a.id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                                              "WHERE a.id=? AND a.workspace_id=?" +
                                              (" AND w.archived_at IS NULL" if "archived_at" in ws_cols else ""),
                                              ("head-agent-%s" % wid, wid)).fetchone()
                            if row:
                                hid = row[0]
                            else:
                                hid = "head-agent-%s" % wid
                                db.execute("INSERT OR IGNORE INTO agents (id, workspace_id, name, role, is_master, "
                                           "openclaw_agent_id) VALUES (?,?,?,?,0,?)",
                                           (hid, wid, str((rows.get(agent) or {}).get("name") or dept.get("label")),
                                            "Head Of %s" % dept.get("label"), agent))
                                result["head_rows"] += 1
                            if db.execute("SELECT 1 FROM agents WHERE id=? AND workspace_id<>?", (hid, wid)).fetchone():
                                continue  # that head id sits in another workspace; never rebind it from here
                            _cur = (db.execute("SELECT openclaw_agent_id FROM agents WHERE id=?", (hid,)).fetchone() or [""])[0] or ""
                            if _cur and _cur.lower() in low_live and _cur.lower() != agent.lower():
                                continue  # already a live agent's head card: never rebind it to this department's agent
                            # The Command Center resolver holds a task when two live rows share one runtime id
                            # (or one rank answers twice): the head row owns the id, legacy rows are cleared.
                            db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=?", (agent, hid))
                            for other, other_bound in db.execute(
                                    "SELECT a.id, a.openclaw_agent_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                                    "WHERE lower(a.openclaw_agent_id)=lower(?) AND a.id<>?" + (
                                        " AND w.company_id IS (SELECT company_id FROM workspaces WHERE id=?)"
                                        if has_co else ""),
                                    (agent, hid) + ((wid,) if has_co else ())).fetchall():
                                if other_bound != agent:
                                    was.setdefault(other, other_bound)
                                if "head_agent_id" in ws_cols:
                                    # G4a: a legacy head card answered as its workspace's head; drop that link first
                                    _drop_retired_ws_head(db, ws_cols, live, low_live, other, tenant)
                                    if db.execute("SELECT 1 FROM workspaces WHERE head_agent_id=?", (other,)).fetchone():
                                        continue  # a live workspace's own agent still names this card: never clear it
                                db.execute("UPDATE agents SET openclaw_agent_id='' WHERE id=?", (other,))
                                result["rebound"] += 1
                            if "head_agent_id" in ws_cols:
                                # one answer per rank: only the group's own workspace names the head
                                _dead = ("(head_agent_id IS NULL OR head_agent_id='' OR head_agent_id NOT IN "
                                         "(SELECT id FROM agents WHERE COALESCE(openclaw_agent_id,'')<>''))")
                                db.execute("UPDATE workspaces SET head_agent_id=? WHERE id=? AND " + _dead, (hid, wid))
                                # folded old cards of this company+department keep no head unless a live agent answers for it.
                                # Never clear a LIVE workspace that names a head card: the live workspaces of a group
                                # legitimately share one head, and clearing them is what left board_unresolved=5.
                                _keep = " AND archived_at IS NOT NULL" if "archived_at" in ws_cols else ""
                                db.execute("UPDATE workspaces SET head_agent_id=NULL WHERE department_group=? AND id<>? "
                                           "AND (head_agent_id=? OR (head_agent_id IS NOT NULL AND head_agent_id<>'' AND head_agent_id NOT IN "
                                           "(SELECT id FROM agents WHERE COALESCE(openclaw_agent_id,'')<>'')))"
                                           + _keep
                                           + (" AND company_id IS (SELECT company_id FROM workspaces WHERE id=?)" if has_co else ""),
                                           (dept_id, wid, hid) + ((wid,) if has_co else ()))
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
                ceo_live = ceo.lower() in low_live
                for aid, name, bound in db.execute(
                        "SELECT id, name, %s FROM agents WHERE is_master=1" % (
                            "openclaw_agent_id" if has_oco else "''")).fetchall():
                    if want and roster.is_shipped_default_name(name, aid) and name != want:
                        db.execute("UPDATE agents SET name=? WHERE id=?", (want, aid))
                        result["ceo_card"] += 1
                    if has_oco and not bound:
                        db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=?", (ceo, aid))
                        result["ceo_card"] += 1
                # An older board never minted the master row (newer builds do): without it the CEO
                # card answers from nothing the board can prove. Make one in the CEO's own workspace.
                ceo_ws = db.execute("SELECT id FROM workspaces WHERE lower(slug)='ceo'%s" % (
                    " AND archived_at IS NULL" if "archived_at" in ws_cols else "")).fetchone()
                if ceo_ws and has_oco and ceo_live and not db.execute(
                        "SELECT 1 FROM agents WHERE lower(openclaw_agent_id)=lower(?)", (ceo,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO agents (id, workspace_id, name, role, is_master, "
                               "openclaw_agent_id) VALUES (?,?,?,?,1,?)",
                               ("ceo-agent-%s" % ceo_ws[0], ceo_ws[0], want, "CEO", ceo))
                    result["ceo_card"] += 1
            # U2: one card per live CEO id, per company (the head cards already do this in the
            # loop above: the Command Center resolver holds a task when two live rows share one
            # runtime id). The active/master/company-matching card keeps the id; every other
            # card carrying it is unbound (``was`` records what it held) - never deleted.
            if has_oco and ceo.lower() in low_live:
                co_sel = "COALESCE(w.company_id,'')" if has_co else "''"
                co_sql_card = " AND w.company_id=?" if tenant and has_co else ""
                rows_ceo = db.execute(
                    "SELECT a.id, a.openclaw_agent_id, COALESCE(%s,1), COALESCE(%s,0), a.workspace_id, "
                    "COALESCE(w.slug,''), %s "
                    "FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                    "WHERE lower(a.openclaw_agent_id)=lower(?)" % (
                        "a.is_active" if has_active else "1",
                        "a.is_master" if "is_master" in ag_cols else "0", co_sel) + co_sql_card,
                    ([ceo] + ([tenant] if tenant and has_co else []))).fetchall()
                groups = {}
                for aid, bound, active, is_master, wsid, slug, company in rows_ceo:
                    groups.setdefault(company, []).append(
                        (str(aid), str(bound), int(active or 0), int(is_master or 0), str(wsid), str(slug)))
                for _company, cards in groups.items():
                    if len(cards) < 2:
                        continue
                    # the owner keeps the id: active first, then the master CEO card, then a
                    # company-matching (non-default) workspace, then the workspace id.
                    keeper = max(cards, key=lambda c: (
                        c[2], c[3], 0 if c[5].lower() == "default" else 1, c[4]))
                    for c in cards:
                        if c[0] == keeper[0]:
                            continue
                        was.setdefault(c[0], c[1])
                        db.execute("UPDATE agents SET openclaw_agent_id='' WHERE id=? AND openclaw_agent_id=?",
                                   (c[0], c[1]))
                        result["rebound"] += 1
            # G2: open tasks on inactive, unbound or dead-bound cards move to the same-company group head
            if "department_group" in ws_cols and has_oco:
                _move_open_tasks(db, ws_cols, ag_cols, live, low_live, tenant, result,
                                 state=state, tbl=tbl)
    finally:
        db.close()
    return result


def _drop_retired_ws_head(db, ws_cols, live, low_live, card_id, tenant):
    """G4a: clear workspaces.head_agent_id naming ``card_id`` where that workspace's own
    agent (dept-<slug> / <slug>) is not live."""
    if "head_agent_id" not in ws_cols:
        return
    sql = "SELECT id, slug FROM workspaces WHERE head_agent_id=?"
    args = [card_id]
    if tenant and "company_id" in ws_cols:
        sql += " AND company_id=?"
        args.append(tenant)
    for wid, slug in db.execute(sql, args).fetchall():
        slug = str(slug or "").strip().lower()
        own = {x for x in ("dept-%s" % slug, slug) if x}
        if own & low_live:
            continue  # its own agent is live: an operator's head link stays
        db.execute("UPDATE workspaces SET head_agent_id=NULL WHERE id=?", (wid,))


def _move_open_tasks(db, ws_cols, ag_cols, live, low_live, tenant, result, state=None, tbl=None):
    """G2, inside reconcile_cc's transaction: move open tasks off inactive/unbound/dead-bound
    cards to the same-company group head card; compare-and-set on the old assignee."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone():
        return
    t_cols = _cols(db, "tasks")
    if not {"id", "assigned_agent_id", "status"} <= set(t_cols):
        return
    has_co = "company_id" in ws_cols
    has_active = "is_active" in ag_cols
    has_head = "head_agent_id" in ws_cols
    has_version = "assignment_version" in t_cols
    ph = ",".join("?" * len(_OPEN_TASK_EXCLUDED))
    sql = ("SELECT t.id, t.assigned_agent_id, a.id, COALESCE(a.openclaw_agent_id,''), COALESCE(%s,1), "
           "w.company_id, COALESCE(w.department_group,''), COALESCE(w.slug,'') "
           "FROM tasks t JOIN agents a ON a.id=t.assigned_agent_id "
           "JOIN workspaces w ON w.id=a.workspace_id "
           "WHERE COALESCE(t.assigned_agent_id,'')<>'' "
           "AND lower(COALESCE(t.status,'')) NOT IN (%s)" % (
               "a.is_active" if has_active else "1", ph))
    args = list(_OPEN_TASK_EXCLUDED)
    if "archived_at" in t_cols:
        sql += " AND COALESCE(t.archived_at,'')=''"
    if tenant and has_co:
        sql += " AND w.company_id=?"
        args.append(tenant)
    for tid, assigned, aid, bound, active, company, group, slug in db.execute(sql + " ORDER BY t.id", args).fetchall():
        stale = (has_active and int(active or 0) == 0) or not bound or bound.lower() not in low_live
        if not stale:
            continue
        group = str(group or "").strip()
        if group:
            target = _head_card_for(db, group, company, live, ws_cols, ag_cols)
        else:
            target = _no_group_card_for(db, aid, slug, company, state, tbl, live, ws_cols, ag_cols)
        if not target or target == aid:
            result["tasks_left"] += 1
            continue
        sets, vals = ["assigned_agent_id=?"], [target]
        if has_version:
            cur = db.execute("SELECT COALESCE(assignment_version,0) FROM tasks WHERE id=?", (tid,)).fetchone()
            sets.append("assignment_version=?")
            vals.append(int((cur or [0])[0] or 0) + 1)
        n = db.execute("UPDATE tasks SET " + ", ".join(sets) +
                       " WHERE id=? AND assigned_agent_id=? AND lower(COALESCE(status,'')) NOT IN (%s)" % ph,
                       vals + [tid, assigned] + list(_OPEN_TASK_EXCLUDED)).rowcount
        if n:
            if has_head and bound:
                # G4a: a workspace naming this legacy card as its head drops that link
                _drop_retired_ws_head(db, ws_cols, live, low_live, aid, tenant)
            result["tasks_moved"].append({"task": tid, "from": assigned, "to": target})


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
                if got and old in live and str(got[0] or "") not in live:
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


def cc_stale_refs(db_path, cfg, state=None, tenant=None):
    """Board references that no longer reach a runnable agent, scoped per company.

    - dead_bound: [[company, card id, bound id]] - a card bound to a runtime id that is not live;
    - tasks_on_dead_cards: [[company, task id, card id]] - an OPEN task assigned to a card that is
      inactive (is_active=0), unbound, or bound to a non-live id;
    - live_id_on_two_cards: [[company, runtime id, [card ids]]] - one live runtime id on two cards.
    All empty means the board agrees with the live roster."""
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
        dead_bound, two = [], {}
        for aid, bound, company in db.execute(
                "SELECT a.id, a.openclaw_agent_id, w.company_id FROM agents a JOIN workspaces w ON w.id=a.workspace_id "
                "WHERE COALESCE(a.openclaw_agent_id,'')<>''" + co_sql + " ORDER BY w.company_id, a.id",
                co_args).fetchall():
            low = str(bound).lower()
            if low not in low_live:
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
                       "WHERE COALESCE(t.assigned_agent_id,'')<>'' AND COALESCE(w.archived_at,'')='' "
                       "AND lower(COALESCE(t.status,'')) NOT IN (%s)" % (
                           "a.is_active" if has_active else "1", ph))
                if "archived_at" in t_cols:
                    sql += " AND COALESCE(t.archived_at,'')=''"
                sql += co_sql + " ORDER BY w.company_id, t.id"
                for company, tid, aid, bound, active in db.execute(sql, list(_OPEN_TASK_EXCLUDED) + list(co_args)).fetchall():
                    if (has_active and int(active or 0) == 0) or not bound or bound.lower() not in low_live:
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
        # resolver rank 2: a live workspace of the group must name the head. A group row archived
        # by someone else leaves the head with no workspace to answer from.
        group_named = "head_agent_id" in cols and "department_group" in cols
        named = {str(r[0] or "").lower() for r in db.execute(
            "SELECT department_group FROM workspaces%s%s head_agent_id IS NOT NULL AND head_agent_id<>''" % (
                where, " AND" if where else " WHERE"), co_args)} if group_named else set()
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


def unify_shared(root, cfg, state, tbl=None, dry=False):
    """One canonical AGENTS.md / TOOLS.md / USER.md (the CEO workspace's); every
    other shipped agent workspace holds a SYMLINK to it (Trevor, Dec 15 2026), never
    a copy, and keeps its own real MEMORY.md / SOUL.md / IDENTITY.md (never touched).

    When the installed workspace guard rejects links (``guard_accepts_links``) a
    link would blind the agent, so the same call keeps byte-identical real copies
    instead and turns any link there back into a copy. A differing real file is kept
    beside as ``<name>.bak-unify-<sha8>`` first. Every registered agent with a
    workspace is covered. Returns changed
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
    # Every registered agent that has a workspace (client agents and subagents
    # included): Trevor, Dec 15 2026, "all of her agents, subagents included".
    ids = set(_rows(cfg))
    # A workspace two agents share (a second agent on the CEO's own folder, or
    # two on one folder) is handled once, and the canonical folder never.
    done = {os.path.realpath(ws)}
    for aid in sorted(ids):
        # the agent's WORKSPACE (what core_files.py --check reads), not agents/<id>
        folder = head_workspace(cfg, aid)
        if folder is None or os.path.realpath(folder) in done:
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
                     "/opt/mission-control", "/app")


def cc_app_dir(db):
    """The folder holding the Command Center's own ``.env.local``: CC_APP_DIR,
    the board's folder, then the same checkout list update-skills.sh walks (the
    board can live in ``~/data`` while the app runs from ``~/projects/mission-control``).
    None when no checkout has one."""
    cands = [os.environ.get("CC_APP_DIR") or "", str(Path(db).parent)] + list(CC_APP_CANDIDATES)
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
    db = find_cc_db(root, state)
    report["cc"] = reconcile_cc(db, cfg, state, tbl) if db else {"skipped": "no Command Center database"}
    if db:
        report["persona_context"] = persona_context(db, root)
    return report
