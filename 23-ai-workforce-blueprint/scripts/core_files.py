#!/usr/bin/env python3
"""CORE-FILES: the own files of every agent, and one chain of command (WS19).

This file carries WS19-b (DEC8 addendum Part B; status rows A4 and A8):

  * the generated role card says "I report to the CEO." and no generated text
    names any other top agent;
  * ``--check`` lists every own file (IDENTITY.md, SOUL.md, MEMORY.md) that
    still names a different top agent as ``OLD-CHAIN <path>``;
  * ``--apply`` rewrites that reference only inside generated sections, and a
    reference in the agent's own text is only reported (``OWN-TEXT``), never
    changed;
  * the CEO's stamped block names the two owner tools: ``add-department.sh``
    and ``core_roster.py --name-set``.

Generated sections, both marker families found on the operator Mac:

  ``<!-- BEGIN dept-head-identity -->`` .. ``<!-- END dept-head-identity -->``
  ``<!-- CORE-05:BEGIN <NAME> -->``      .. ``<!-- CORE-05:END <NAME> -->``

Scope of ``--apply``: the CEO, a standard department's head and a kept shipped
agent. A custom department's head and any agent outside the roster are measured
and reported, never changed (spec WS19 item 2; the build's never-touch rule).

Every edited file is copied byte for byte to
``<workspace>/identity-archive/CHAIN-<stamp>/<name>`` before the write, and the
copy is recorded in ``<workspace>/identity-archive/CHAIN-<stamp>.json``;
``--rollback`` restores each recorded file and verifies its sha256.

CLI::

    core_files.py [--check] [--state PATH] [--config PATH]
    core_files.py --apply   [--state PATH] [--config PATH]
    core_files.py --rollback [--state PATH] [--config PATH]

Exit codes: 0 nothing found; 1 findings (check) or edits made (apply);
2 unreadable input, or a rollback that could not verify a restore.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARCHIVE_DIRNAME = "identity-archive"
OWN_FILES = ("IDENTITY.md", "SOUL.md", "MEMORY.md")

LEGACY_BEGIN = "<!-- BEGIN dept-head-identity -->"
LEGACY_END = "<!-- END dept-head-identity -->"
CORE_BEGIN = "<!-- CORE-05:BEGIN %s -->"
CORE_END = "<!-- CORE-05:END %s -->"
CORE_BLOCK = re.compile(r"<!-- CORE-05:BEGIN ([A-Za-z0-9_-]+) -->")

# "Stephanie (AI CEO)", "Stefanie (AI CEO, #34)", "CEO (AI CEO)".
TAGGED_TOP = re.compile(
    r"([A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3})\s*\(AI\s+CEO[^)]*\)")
# "You are Stephanie, the AI CEO."
SELF_TOP = re.compile(
    r"\b(?:You are|I am)\s+([A-Z][\w.'’-]*),?\s+the\s+AI\s+CEO\b")

REPLACEMENT = "the CEO"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def generated_spans(text):
    """(start, end) character ranges of every generated section, in order."""
    spans = []
    start = text.find(LEGACY_BEGIN)
    while start >= 0:
        stop = text.find(LEGACY_END, start + len(LEGACY_BEGIN))
        if stop < 0:
            break
        spans.append((start, stop + len(LEGACY_END)))
        start = text.find(LEGACY_BEGIN, stop + len(LEGACY_END))
    for match in CORE_BLOCK.finditer(text):
        begin = CORE_BEGIN % match.group(1)
        end = CORE_END % match.group(1)
        stop = text.find(end, match.start())
        if stop >= 0:
            spans.append((match.start(), stop + len(end)))
    spans.sort()
    return spans


def _inside(offset, spans):
    return any(start <= offset < stop for start, stop in spans)


def _ceo_names(state_name=None, roster_name=None):
    """Every spelling that is the current CEO and not an old top agent."""
    names = {"ceo", "the ceo", "main"}
    for raw in (state_name, roster_name):
        if raw:
            names.add(" ".join(str(raw).lower().split()))
    return names


def is_ceo_token(token, ceo_names):
    """A name that means the current CEO, in any spelling the box records."""
    name = " ".join(str(token).lower().split())
    if name in ceo_names:
        return True
    core = name
    for prefix in ("ceo - ", "ceo-", "ceo "):
        if core.startswith(prefix):
            core = core[len(prefix):].strip()
            break
    if core != name and (not core or core in ceo_names):
        return True  # "CEO - Tom" when the box says the CEO is Tom
    if name == "ceo" or name.startswith("ceo ") or name.startswith("ceo -"):
        return True  # the CEO's own spelling, whatever the given name
    return name in _ceo_given_names(ceo_names)


def _ceo_given_names(ceo_names):
    """The given names the box records for its CEO ("CEO - Tom" -> "tom")."""
    out = set()
    for ceo in ceo_names:
        if ceo.startswith("ceo"):
            given = ceo[3:].strip(" -")
            if given:
                out.add(given)
    return out


def chain_hits(text, ceo_names):
    """Every old-chain reference, as dicts with offset, line and replacement."""
    hits = []
    for pattern in (TAGGED_TOP, SELF_TOP):
        for match in pattern.finditer(text):
            if is_ceo_token(match.group(1), ceo_names):
                continue
            hits.append({
                "offset": match.start(),
                "end": match.end(),
                "line": text.count("\n", 0, match.start()) + 1,
                "text": match.group(0),
            })
    hits.sort(key=lambda hit: hit["offset"])
    return hits


def split_hits(text, hits):
    """(generated, own) hit lists, by whether the hit sits in a generated span."""
    spans = generated_spans(text)
    generated, own = [], []
    for hit in hits:
        (generated if _inside(hit["offset"], spans) else own).append(hit)
    return generated, own


def rewrite_generated(text, hits):
    """Replace every hit with "the CEO"; every byte outside the hits stays put."""
    out, cursor = [], 0
    for hit in sorted(hits, key=lambda h: h["offset"]):
        if hit["offset"] < cursor:
            continue
        out.append(text[cursor:hit["offset"]])
        out.append(REPLACEMENT)
        cursor = hit["end"]
    out.append(text[cursor:])
    return "".join(out)


def _roster_module():
    spec = importlib.util.spec_from_file_location("core19_roster", str(HERE / "core_roster.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_json(path):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit("core-files: unreadable %s" % path)


def registry(config):
    """(agent_id, workspace Path) for every registered agent, in config order."""
    agents = (config or {}).get("agents") if isinstance(config, dict) else None
    if not isinstance(agents, dict):
        return []
    out, seen = [], set()
    entries = agents.get("entries")
    for key, row in (entries.items() if isinstance(entries, dict) else ()):
        if isinstance(row, dict) and row.get("workspace") and key not in seen:
            out.append((str(key), Path(row["workspace"])))
            seen.add(key)
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id") and row.get("workspace") \
                and str(row["id"]) not in seen:
            out.append((str(row["id"]), Path(row["workspace"])))
            seen.add(str(row["id"]))
    return out


def workspaces_by_file(agents):
    """{Path: [agent ids]} -- one entry per file, shared workspaces named."""
    out = {}
    for agent_id, workspace in agents:
        for name in OWN_FILES:
            path = workspace / name
            if path.is_file():
                out.setdefault(path, []).append(agent_id)
    return out


def plan(agents, state, config, roster_module):
    """The roster split: which agent ids --apply may change, which it may not."""
    table = roster_module.department_table()
    data = roster_module.roster(state or {}, config=config or {}, table=table)
    ceo_names = _ceo_names(
        ((state or {}).get("company") or {}).get("agentNames", {}).get("ceo")
        if isinstance((state or {}).get("company"), dict) else None,
        (data.get("ceo") or {}).get("name"))
    custom = {head["id"] for head in data.get("custom_heads") or ()}
    expected = {(data.get("ceo") or {}).get("id") or "main"}
    expected |= {head["id"] for head in data.get("heads") or ()}
    expected |= {head["id"] for head in data.get("custom_heads") or ()}
    expected |= {row["id"] for row in data.get("kept") or () if row.get("kind") == "agent"}
    writable = expected - custom
    return ceo_names, writable, custom, data


def scan(agents, state, config, roster_module):
    """The full picture: per file, generated and own old-chain hits."""
    ceo_names, writable, custom, data = plan(agents, state, config, roster_module)
    rows = []
    for path, owner_ids in sorted(workspaces_by_file(agents).items()):
        text = path.read_text(encoding="utf-8", errors="replace")
        hits = chain_hits(text, ceo_names)
        generated, own = split_hits(text, hits) if hits else ([], [])
        primary = owner_ids[0]
        if primary in writable:
            mode = "apply"
        elif primary in custom:
            mode = "custom"
        else:
            mode = "report"
        rows.append({"path": path, "agents": owner_ids, "mode": mode,
                     "generated": generated, "own": own, "text": text})
    return rows, ceo_names, writable, custom, data


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _archive_change(path, stamp):
    """Copy the file byte for byte beside it; return the receipt entry."""
    archive = path.parent / ARCHIVE_DIRNAME / ("CHAIN-%s" % stamp)
    archive.mkdir(parents=True, exist_ok=True)
    copy = archive / path.name
    copy.write_bytes(path.read_bytes())
    return {"file": str(path), "backup": str(copy), "sha256": _sha256(path)}


def _write_atomic(path, text):
    temp = path.with_name(".%s.core-files.%d" % (path.name, os.getpid()))
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def apply_rows(rows, state=None):
    """Rewrite generated old-chain lines in writable files; report the rest."""
    stamp = _stamp()
    receipts, changed = {}, []
    for row in rows:
        path, generated = row["path"], row["generated"]
        if generated and row["mode"] == "apply":
            receipts.setdefault(str(path.parent), []).append(_archive_change(path, stamp))
            text = rewrite_generated(row["text"], generated)
            if text != row["text"]:
                _write_atomic(path, text)
                changed.append(path)
    for workspace, entries in receipts.items():
        receipt = Path(workspace) / ARCHIVE_DIRNAME / ("CHAIN-%s.json" % stamp)
        receipt.write_text(json.dumps({"stamp": stamp, "edited": entries},
                                      indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return changed


def rollback(agents):
    """Restore every file a CHAIN receipt recorded; verify each sha256."""
    restored, failed = [], []
    for path, _ in sorted(workspaces_by_file(agents).items()):
        archive = path.parent / ARCHIVE_DIRNAME
        for receipt in sorted(archive.glob("CHAIN-*.json")):
            try:
                data = json.loads(receipt.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                failed.append("%s: unreadable receipt" % receipt)
                continue
            for entry in data.get("edited") or ():
                backup = Path(entry.get("backup") or "")
                target = Path(entry.get("file") or "")
                if not backup.is_file() or not target.is_file():
                    failed.append("%s: backup or target missing" % target)
                    continue
                data_bytes = backup.read_bytes()
                if hashlib.sha256(data_bytes).hexdigest() != entry.get("sha256"):
                    failed.append("%s: backup sha256 differs" % backup)
                    continue
                target.write_bytes(data_bytes)
                if _sha256(target) == entry.get("sha256"):
                    restored.append("%s <- %s" % (target, backup.name))
                else:
                    failed.append("%s: restore did not match" % target)
    return restored, failed


def ceo_block_status(roster_source=None):
    """The CEO stamped block names the two owner tools (A8)."""
    source = roster_source if roster_source is not None else (HERE / "core_agent_files.py")
    spec = importlib.util.spec_from_file_location("core19_files", str(source))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    block = module.render_ceo_soul_block("check")
    missing = [tool for tool in ("add-department.sh", "--name-set", "core_roster.py")
               if tool not in block]
    return not missing, missing


def ceo_block_on_box(agents, data):
    """(written, note) for the CEO's own SOUL.md on this box (A8: never written).

    Report only: writing the stamp is WS19 item 5 / ``core_agent_files.write_ceo_soul``.
    """
    ceo_id = (data.get("ceo") or {}).get("id") or "main"
    for agent_id, workspace in agents:
        if agent_id != ceo_id:
            continue
        soul = workspace / "SOUL.md"
        if not soul.is_file():
            return False, "no SOUL.md at %s" % soul
        text = soul.read_text(encoding="utf-8", errors="replace")
        if "CORE-05:BEGIN CEO-SOUL" in text:
            return True, str(soul)
        if "add-department.sh" in text and "--name-set" in text:
            return True, str(soul)
        return False, str(soul)
    return False, "the CEO (%s) has no registered workspace" % ceo_id


def role_card_says_ceo(roster_source=None):
    """The generated role card says "I report to the CEO." and names no other."""
    source = roster_source if roster_source is not None else (HERE / "core_agent_files.py")
    spec = importlib.util.spec_from_file_location("core19_files_rc", str(source))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    table = module.department_table()["departments"]
    offenders = []
    for dept in table.values():
        card = module.render_identity("Head Of Card", dept)
        if "I report to the CEO." not in card:
            offenders.append("role card lacks 'I report to the CEO.'")
        if chain_hits(card, _ceo_names()):
            offenders.append("role card names another top agent: %r"
                             % chain_hits(card, _ceo_names())[0]["text"])
        break  # one department's card is the shape for all of them
    return not offenders, offenders


def main(argv=None):
    parser = argparse.ArgumentParser(description="CORE-FILES: own files, one chain of command (WS19).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true", help="rewrite generated old-chain lines")
    mode.add_argument("--rollback", action="store_true", help="restore files a CHAIN receipt recorded")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", help="openclaw.json path")
    args = parser.parse_args(argv)

    roster_module = _roster_module()
    state = _read_json(args.state) if args.state else _read_json(roster_module._state_path(None))
    config = _read_json(args.config) if args.config else _read_json(roster_module._config_path(None))
    if config is None:
        print("core-files: no openclaw.json found; unread")
        return 2
    agents = registry(config)
    if not agents:
        print("core-files: no registered agent with a workspace; unread")
        return 2

    if args.rollback:
        restored, failed = rollback(agents)
        for line in restored:
            print("RESTORED %s" % line)
        for line in failed:
            print("ROLLBACK-FAILED %s" % line)
        return 2 if failed else 0

    rows, ceo_names, writable, custom, data = scan(agents, state, config, roster_module)

    if args.apply:
        changed = apply_rows(rows)
        for path in changed:
            print("EDITED %s" % path)
        rows, ceo_names, writable, custom, data = scan(agents, state, config, roster_module)

    generated_total = own_total = 0
    for row in rows:
        shared = "" if len(row["agents"]) == 1 else " shared-by=%s" % ",".join(row["agents"])
        if row["generated"]:
            tag = "APPLY" if row["mode"] == "apply" else row["mode"].upper()
            print("OLD-CHAIN %s generated=%d mode=%s%s"
                  % (row["path"], len(row["generated"]), tag, shared))
            for hit in row["generated"]:
                print("  line %d: %s" % (hit["line"], hit["text"]))
        if row["own"]:
            print("OWN-TEXT %s own=%d mode=%s%s"
                  % (row["path"], len(row["own"]), "report-untouched", shared))
            for hit in row["own"]:
                print("  line %d: %s" % (hit["line"], hit["text"]))
        generated_total += len(row["generated"])
        own_total += len(row["own"])

    ok_card, card_notes = role_card_says_ceo()
    ok_block, block_missing = ceo_block_status()
    written, where = ceo_block_on_box(agents, data)
    if not ok_card:
        for note in card_notes:
            print("ROLE-CARD %s" % note)
    if not ok_block:
        print("CEO-BLOCK missing=%s" % ",".join(block_missing))
    else:
        print("CEO-BLOCK tools=ok")
    if not written:
        print("CEO-BLOCK-ON-BOX not-written %s" % where)
    else:
        print("CEO-BLOCK-ON-BOX written %s" % where)

    print("CORE-FILES: old_chain_gen=%d old_chain_own=%d files=%d"
          % (generated_total, own_total, len(rows)))
    return 0 if (generated_total == 0 and own_total == 0 and ok_card and ok_block) else 1


if __name__ == "__main__":
    sys.exit(main())
