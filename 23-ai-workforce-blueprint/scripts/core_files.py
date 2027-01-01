#!/usr/bin/env python3
"""WS19 CORE-FILES: CEO control, Head Of names, General, subagents, short own files.

One tool, three modes:

    core_files.py --check      # default: read-only plan, prints every own file
    core_files.py --apply      # make the files short and set the CEO's control
    core_files.py --rollback   # put every byte back from the archive

Working from the roster (``core_roster.py --json`` on the box it runs on).

Limits (build document 7D.1 requirement 11, plan 12)::

    IDENTITY.md         1,200 characters
    head SOUL.md        1,800
    CEO SOUL.md         3,000 outside the CEO_ORCHESTRATOR_RULE block
    a new head's MEMORY.md 1,500

``--check`` prints one row per registered agent and ends with::

    CORE-FILES: over=<n> missing=<n> not_shared=<n>

Counters, defined once so nobody has to guess:

* ``over``       every own file over its soft limit, across EVERY registered
                 agent. WARNING ONLY (Fable item 8): never a ``--check``
                 failure below the gateway limit, and never trimmed. A
                 non-department agent or a custom department's agent is
                 measured and reported here but is NEVER changed.
* ``over_hard``  own files over the gateway's real per-file truncation limit
                 (``agents.defaults.bootstrapMaxChars``, else 20,000). These
                 DO fail ``--check``: the gateway would cut them unseen.
* ``missing``    a required own file absent for an agent this tool is
                 responsible for (the CEO, each department head, General).
                 Measured-only agents do not count: their gaps are the client's.
* ``not_shared`` shared-file pairs (agent x AGENTS.md/TOOLS.md/USER.md) that are
                 not byte-identical to the box's canonical copy.
* ``over_total`` agent payloads over the gateway's real AGGREGATE truncation
                 limit for the six bootstrap files together
                 (``agents.defaults.bootstrapTotalMaxChars``, else 400,000).
                 These DO fail ``--check``: the set would be cut unseen, even
                 when every single file is under the per-file cap. The
                 ``PAYLOAD`` row names each file's share, so the budget is
                 attributed rather than guessed. Measured by ``payload_rows``,
                 the same six files and the same counting unit (characters)
                 as ``scripts/bootstrap-payload.py``.

Z31 B4 -- intended load order and budget, one line per file (source: the six
``BOOTSTRAP_FILES`` OpenClaw loads before an agent's first turn, the order
``scripts/bootstrap-payload.py`` L53 names; caps from the box's
``openclaw.json`` ``agents.defaults``, never invented here)::

    #  file         hard cap (source below)                     soft (this tool)
    1  AGENTS.md    bootstrapMaxChars, else 20,000              keep byte-identical
    2  TOOLS.md     bootstrapMaxChars, else 20,000              keep byte-identical
    3  USER.md      bootstrapMaxChars, else 20,000              keep byte-identical
    4  MEMORY.md    bootstrapMaxChars, else 20,000              1,500 (new head)
    5  SOUL.md      bootstrapMaxChars, else 20,000              1,800 head / 3,000 CEO
    6  IDENTITY.md  bootstrapMaxChars, else 20,000              1,200
       ALL SIX      bootstrapTotalMaxChars, else 400,000        no soft line

Per-row source (every row above): ``bootstrapMaxChars`` /
``bootstrapTotalMaxChars`` read from ``openclaw.json`` ``agents.defaults``
(``gateway_bootstrap_limit`` / ``gateway_bootstrap_total_limit`` below);
this tool's fallbacks are 20,000 / 400,000 (``GATEWAY_BOOTSTRAP_DEFAULT``
L139, ``GATEWAY_BOOTSTRAP_TOTAL_DEFAULT`` L148). Fleet installs set
200,000 / 400,000 instead (``install.sh`` L3962-3963), which is also
``scripts/bootstrap-payload.py`` L54-58 ``DEFAULT_PER_FILE`` /
``DEFAULT_TOTAL``. Soft limits are this tool's constants below (L129-132).
Note ``docs/COMPACT-CORE-SOP.md`` L24-33 lists a different lean-target
order (MEMORY.md before USER.md); the table order follows
``scripts/bootstrap-payload.py`` L53 / ``BOOTSTRAP_FILES`` L149.

No size above is a measurement of any live box: the caps are read from config
or the upstream default, and nothing here claims a runtime load figure. The
requirements that must never be dropped to fit: the CEO (head of every agent),
a head's own IDENTITY and SOUL, the seven subagent tools, and MEMORY.md's
accessible index -- all four are budgeted above, and client text is never
trimmed to satisfy any row; an over-budget agent is reported with its per-file
shares and a retrieval path (the archive), not shortened.

Exit: 0 clean (a soft-limit overage alone is a warning, still 0), 1 ``--check``
found work (missing/not_shared, a file over the gateway per-file limit, or an
agent over the aggregate limit), 2 refused (a safety proof failed, nothing
written), 4 failed (a write could not be verified; bytes put back where
possible).

Shrinking a bloated IDENTITY.md (requirement 2), and nothing else::

  (a) the whole file is copied byte for byte to
      ``<workspace>/identity-archive/IDENTITY.<stamp>.md`` and its sha256 goes in
      the receipt -- beside the agent's own content, not a system backup;
  (b) only blocks byte-identical to a block in the box's shared AGENTS.md,
      TOOLS.md or USER.md are removed, and repeated copies of the same marker
      block keep the first;
  (c) what remains above the generated section is the agent's own text and is
      kept whole, even when that leaves the file over -- then the row reads
      ``OVER (own text <n> characters)`` and nothing more is cut;
  (d) the generated section between this tool's markers is the short role card.

The cause of the bloat (found, not fixed here): ``update-skills.sh`` and
``install.sh``'s shared-files unify step appends "unique" blocks from a divergent
shared file into that agent's IDENTITY.md.  ``--check --json`` reports the exact
file and line in ``cause``; ``--apply`` never edits either updater (WS20 owns
update-skills.sh, and install.sh is Trevor's).

The completion verdict survives ``--apply`` (PR 4218 F1): the digest the
completion tool hashes moves when own files are rewritten, so each apply that
changed a file re-derives it (through ``workforce_completion.py``'s
``chain_digest_stamp``) and records it in its receipt under ``coreFiles``;
``workforce_completion.finalize`` re-stamps the box's verification from that
row. One same-build receipt, the version lockstep every other tool of this
build keeps -- the digest version itself is never lowered.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS_JSON = HERE.parent / "department-groups.json"

IDENTITY_LIMIT = 1200
HEAD_SOUL_LIMIT = 1800
CEO_SOUL_LIMIT = 3000
MEMORY_LIMIT = 1500

# Fable item 8 (Trevor decision, Dec 12): IDENTITY_LIMIT / HEAD_SOUL_LIMIT are
# warnings only -- reported, never a --check failure, never a reason to trim
# anyone's own text. The only hard size line is the gateway's real per-file
# bootstrap truncation limit: agents.defaults.bootstrapMaxChars from the box
# config, else the upstream default 20,000 (fleet installs set 200,000).
GATEWAY_BOOTSTRAP_DEFAULT = 20000

# Z31 B1: the SAME config has a second hard line, the aggregate one. Six files
# each under bootstrapMaxChars still get truncated as a set past
# bootstrapTotalMaxChars (install.sh writes 200000/400000; OpenClaw's own
# default, scripts/bootstrap-payload.py DEFAULT_TOTAL, is 400000). Nothing in
# this tool chain read it, so a short generated card could coexist with a long
# shared file and the set was cut with no row naming the file that consumed it.
# Same rule as the per-file line: report and fail, never trim client text.
GATEWAY_BOOTSTRAP_TOTAL_DEFAULT = 400000
BOOTSTRAP_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "SOUL.md", "IDENTITY.md")


def gateway_bootstrap_limit(config=None):
    """The gateway's real per-file truncation limit, in characters."""
    if isinstance(config, dict):
        agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
        defaults = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
        value = defaults.get("bootstrapMaxChars")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return GATEWAY_BOOTSTRAP_DEFAULT


def gateway_bootstrap_total_limit(config=None):
    """The gateway's real per-agent truncation limit for the six files together."""
    if isinstance(config, dict):
        agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
        defaults = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
        value = defaults.get("bootstrapTotalMaxChars")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return GATEWAY_BOOTSTRAP_TOTAL_DEFAULT


def payload_rows(config, live):
    """(rows, over_total) for every agent whose six bootstrap files exceed the set cap.

    Read-only, same counting unit as the gateway and bootstrap-payload.py:
    characters (``len(text)``) of the six files an agent loads before its first
    turn. A workspace several agents share is measured once. ``breakdown``
    names each file's share so the row says WHICH file consumed the budget --
    the per-file line cannot answer that. Never writes, never guesses: an
    unreadable file is left out of the sum and named in ``unread``.
    """
    if not isinstance(config, dict):
        return [], 0
    cap = gateway_bootstrap_total_limit(config)
    by_real, rows, over_total = {}, [], 0
    for agent_id, entry in live:
        ws = workspace_of(entry)
        if ws is None:
            continue
        try:
            real = ws.resolve()
        except OSError:
            real = ws
        key = str(real)
        if key not in by_real:
            sizes, unread, total = [], [], 0
            for name in BOOTSTRAP_FILES:
                path = real / name
                if not path.is_file():
                    sizes.append({"file": name, "chars": 0})
                    continue
                text = read_text(path)
                if text is None:
                    sizes.append({"file": name, "chars": None})
                    unread.append(str(path))
                    continue
                sizes.append({"file": name, "chars": len(text)})
                total += len(text)
            by_real[key] = (sizes, unread, total)
        sizes, unread, total = by_real[key]
        row = {"agent": agent_id, "workspace": key, "chars": total,
               "breakdown": sizes, "unread": unread}
        if total > cap:
            row["over_total"] = True
            over_total += 1
        rows.append(row)
    return rows, over_total

# The seven subagent tools every head (and General) must be able to use. The
# same list build-workforce.py's CORE-08 writes; a hard per-agent allow list
# removes every tool it does not name, so a head without these cannot fan out.
SUBAGENT_TOOLS = ("sessions_spawn", "sessions_yield", "subagents",
                  "sessions_list", "sessions_history", "memory_search", "memory_get")

BLOCK = "<!-- CORE-FILES:BEGIN %s -->"
END = "<!-- CORE-FILES:END %s -->"
ROLE_CARD = "ROLE-CARD"

# Trevor's CEO rule block does not count against the CEO's own-file budget.
CEO_RULE_REGION = re.compile(
    r"<!-- CEO_ORCHESTRATOR_RULE_V[\w.]+ -->.*?<!-- END CEO_ORCHESTRATOR_RULE_V[\w.]+ -->",
    re.S)

# A marker block, same convention as the rest of this repo: an opening HTML
# comment naming the block and a matching END. Our own markers are never treated
# as removable duplicates.
MARKER_BLOCK = re.compile(
    r"<!--[ \t]*(?!END\b)([A-Za-z0-9_.\-]+)[ \t]*-->[\s\S]*?<!--[ \t]*END[ \t]*\1[ \t]*-->")

SHARED_NAMES = ("AGENTS.md", "TOOLS.md", "USER.md")
OWN_FILES = ("IDENTITY.md", "SOUL.md", "MEMORY.md")
RECEIPT_NAME = ".core-files.receipt.json"

# WS19-b (DEC8 addendum Part B, status rows A4, A8): one chain of command.
# The generated sections of every own file must end naming the CEO and no other
# top agent; a reference in the agent's own text is only reported, never changed.
LEGACY_BEGIN = "<!-- BEGIN dept-head-identity -->"
LEGACY_END = "<!-- END dept-head-identity -->"
CORE05_BLOCK = re.compile(r"<!-- CORE-05:BEGIN ([A-Za-z0-9_-]+) -->")
CORE05_BEGIN = "<!-- CORE-05:BEGIN %s -->"
CORE05_END = "<!-- CORE-05:END %s -->"
REPLACEMENT = "the CEO"
# "OldPersona (AI CEO)", "OldPersona (AI CEO, #34)".
TAGGED_TOP = re.compile(
    r"([A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3})\s*\(AI\s+CEO[^)]*\)")
# "You are OldPersona, the AI CEO."
SELF_TOP = re.compile(
    r"\b(?:You are|I am)\s+([A-Z][\w.'’-]*),?\s+the\s+AI\s+CEO\b")

# Where the bloat comes from. Anchor by symbol/content, never a raw line
# number: files grow and the pin rots (item 7a). --check reports this;
# --apply never edits either file.
CAUSE = {
    "step": "shared-files unify (link_shared_core_files) used to append a divergent "
            "shared file's unique blocks into that agent's own IDENTITY.md; ROW A15 "
            "archives them to identity-archive/PRESERVED.<stamp>.md instead",
    "rule": "repo AGENTS.md rule N29",
    "update-skills.sh": "shared-files PRESERVE block (link_shared_core_files; "
                        "'<!-- PRESERVED FROM' archive marker -> "
                        "identity-archive/PRESERVED.<stamp>.md, never IDENTITY.md)",
    "install.sh": "the same block (link_shared_core_files; "
                  "'<!-- PRESERVED FROM' archive marker, ROW A15)",
    "measured_operator_mac": "dept-ai-ceo/IDENTITY.md: 386,546 characters; 13 PRESERVED "
                             "markers; 384,451 characters follow the first one",
}


class Refused(Exception):
    """A precondition or safety proof failed; nothing was changed."""


class Failed(Exception):
    """A write could not be verified."""


def _module(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    # The sibling modules import each other by bare name (workforce_completion
    # imports workforce_state); under ``python3 -I`` sys.path does not carry
    # this folder, so lend it for the load and hand sys.path back unchanged.
    added = str(HERE) not in sys.path
    if added:
        sys.path.insert(0, str(HERE))
    try:
        spec.loader.exec_module(module)
    finally:
        if added:
            try:
                sys.path.remove(str(HERE))
            except ValueError:
                pass
    return module


def _roster():
    return _module("cf_roster", "core_roster.py")


def ceo_id_of(config):
    """The agent the owner's channel reaches (core_roster.resolve_ceo_id), else main."""
    try:
        return _roster().resolve_ceo_id(config if isinstance(config, dict) else {})
    except Exception:  # noqa: BLE001 - unreadable roster keeps the legacy id
        return "main"


def _templates():
    """CORE-05's templates: the role card's memory index and the name function."""
    return _module("cf_templates", "core_agent_files.py")


# --------------------------------------------------------------------------
# Paths and settings files
# --------------------------------------------------------------------------
def load_state(explicit=None):
    roster = _roster()
    path = roster._state_path(explicit)          # the same candidates core_roster uses
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def config_path(explicit=None):
    roster = _roster()
    return roster._config_path(explicit)


def load_config_strict(path):
    """The settings file, or Refused. Never reads a broken file as empty."""
    path = Path(path)
    if not path.is_file():
        raise Refused("openclaw.json not found at %s" % path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise Refused("openclaw.json is unreadable: %s" % exc)
    if raw.startswith(b"\xef\xbb\xbf"):
        raise Refused("openclaw.json starts with a byte-order mark")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Refused("openclaw.json is not strict JSON: %s" % exc)
    if not isinstance(data, dict):
        raise Refused("openclaw.json is not a JSON object")
    return data


def _indent_of(raw):
    match = re.search(r"\n(\s+)\S", raw)
    return match.group(1) if match else "  "


def write_settings(path, before_bytes, expected):
    """Atomic write that keeps the file's indent; verify, restore on any change."""
    path = Path(path)
    stat = path.stat()
    indent = _indent_of(before_bytes.decode("utf-8", "replace"))
    text = json.dumps(expected, indent=len(indent), ensure_ascii=False) + "\n"
    tmp = path.with_name("." + path.name + ".core-files.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, stat.st_mode & 0o7777)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise Failed("settings write failed: %s" % exc)
    verify = load_config_strict(path)
    if verify != expected:
        path.write_bytes(before_bytes)
        raise Failed("settings write could not be verified; original bytes restored")


def _get(container, keys):
    """(present, value) walking nested dicts."""
    node = container
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return False, None
        node = node[key]
    return True, node


# --------------------------------------------------------------------------
# Roster and workspaces
# --------------------------------------------------------------------------
def load_roster(config, state=None, table=None):
    roster = _roster()
    table = table if table is not None else roster.department_table()
    live = roster.read_live_roster(config)
    plan = roster.roster(state if state is not None else {}, live=live,
                         config=config, table=table)
    heads = {h["id"]: h for h in plan["heads"]}
    custom = {h["id"]: h for h in plan["custom_heads"]}
    return plan, heads, custom, table, live


def entry_of(config, agent_id):
    """The live entry for an id, both roster shapes, matched case-insensitively."""
    roster = _roster()
    for real_id, entry in roster.read_live_roster(config):
        if real_id.lower() == agent_id.lower():
            return real_id, entry
    return agent_id, None


def workspace_of(entry):
    if not isinstance(entry, dict):
        return None
    raw = entry.get("workspace") or entry.get("agentDir")
    if not raw:
        return None
    return Path(os.path.expanduser(str(raw)))


def resolve_root(state, explicit=None, heads=(), live=()):
    """The box's workspace root: where the departments tree's parent lives."""
    if explicit:
        return Path(os.path.expanduser(explicit))
    if isinstance(state.get("companyRoot"), str) and state["companyRoot"]:
        return Path(os.path.expanduser(state["companyRoot"]))
    if os.environ.get("ZERO_HUMAN_COMPANY_DIR"):
        return Path(os.environ["ZERO_HUMAN_COMPANY_DIR"])
    for _, entry in list(live) + [(h, None) for h in heads]:
        ws = workspace_of(entry)
        if ws is not None and ws.parent.name == "departments":
            return ws.parent.parent
    return None


def canonical_shared(root, config):
    """The box's canonical shared files: the CEO workspace's, else each agent's."""
    out = {}
    real_id, entry = entry_of(config, ceo_id_of(config))
    # Same chain as the converter's _ceo_workspace (which the repair syncs to):
    # the CEO entry, then agents.defaults.workspace, then <root>/workspace.
    ws = workspace_of(entry)
    if ws is None:
        defaults = (config.get("agents") or {}).get("defaults") if isinstance(config, dict) else None
        raw = defaults.get("workspace") if isinstance(defaults, dict) else None
        ws = Path(os.path.expanduser(str(raw))) if raw else (Path(root) / "workspace" if root else None)
    if ws is not None:
        for name in SHARED_NAMES:
            path = ws / name
            if path.is_file():
                out[name] = path
    for name in SHARED_NAMES:
        if name in out:
            continue
        for _, row in _roster().read_live_roster(config):
            cand = workspace_of(row)
            if cand is not None and (cand / name).is_file():
                out[name] = cand / name
                break
    return out


def _custom_agent_shared_skip(agent_id, workspace, config):
    """True for a custom agent (registered, not a department: "not sure = custom"):
    it keeps its own AGENTS/TOOLS/USER, so those are never counted not_shared."""
    aid = str(agent_id or "").lower()
    if aid.startswith("dept-") or aid in ("main", "ceo"):
        return False
    if workspace is None:
        return False
    try:
        rp = os.path.realpath(str(workspace)).replace(os.sep, "/").rstrip("/")
    except OSError:
        rp = str(workspace).replace(os.sep, "/").rstrip("/")
    cands = []
    ag = config.get("agents") if isinstance(config, dict) and isinstance(config.get("agents"), dict) else {}
    dfl = ag.get("defaults") if isinstance(ag.get("defaults"), dict) else {}
    raw = dfl.get("workspace")
    if isinstance(raw, str) and raw.strip():
        cands.append(os.path.expanduser(raw.strip()))
    _, entry = entry_of(config, ceo_id_of(config))
    cws = workspace_of(entry)
    if cws is not None:
        cands.append(str(cws))
    for c in cands:
        try:
            if rp == os.path.realpath(c).replace(os.sep, "/").rstrip("/"):
                return False
        except OSError:
            pass
    if "/departments/" in rp + "/" or "/workspaces/command-center/" in rp + "/":
        return False
    return True

def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# --------------------------------------------------------------------------
# Block surgery (requirement 2b/c)
# --------------------------------------------------------------------------
def blocks_of(text):
    """Blank-line-delimited blocks, in file order, each without its trailing blank."""
    out, current = [], []
    for line in str(text).splitlines():
        if line.strip() == "":
            if current:
                out.append("\n".join(current))
                current = []
        else:
            current.append(line)
    if current:
        out.append("\n".join(current))
    return out


def shared_block_set(shared_paths):
    """Every block of every shared file, stripped -- the exact removal test."""
    out = set()
    for path in shared_paths.values():
        text = read_text(path)
        if text is None:
            continue
        for block in blocks_of(text):
            if block.strip():
                out.add(block.strip())
    return out


def remove_shared_blocks(text, shared):
    """Drop only blocks byte-identical to a shared-file block. Own text stays whole.

    Returns ``(text, removed_count)``. When nothing is removed the input comes
    back exactly as it came in -- a second pass can never re-normalise blank
    lines between blocks that the first pass left alone (that was a real 12-byte
    drift per extra blank line on run two).
    """
    removed = 0
    kept = []
    for block in blocks_of(text):
        if block.strip() and block.strip() in shared:
            removed += 1
            continue
        kept.append(block)
    if not removed:
        return text, 0
    return "\n\n".join(kept) + ("\n" if kept else ""), removed


# FINAL P1: an OLDER copy of a shared file appended into IDENTITY.md by a
# pre-A15 updater roll. The append block is the only provenance ever recorded;
# everything from the first PRESERVED marker to EOF is that appended copy
# (ROW A15: the real own identity sits above it). Written shapes, both from
# the updater's own code: the live marker carries ``blocks=<hash>`` (the
# pre-A15 writer hashed only blocks not already in the THEN canonical file,
# so OLDER shared blocks sit here verbatim, unmatchable against TODAY's
# shared set), and a bare marker with no hash list. A tail whose blocks are
# byte-identical to TODAY's shared set is the plain-copy shape ROW A15
# measured (one 127,000-character append per roll) and needs no marker rule:
# remove_shared_blocks already drops those blocks, marker line included.
PRESERVED_MARKER = re.compile(r"^[ \t]*<!-- PRESERVED FROM [^\n]*-->[ \t]*$", re.M)


def preserved_tail(text, shared):
    """(head, tail) split at the first PRESERVED marker, or (text, "").

    The tail is returned only when it carries older shared text: blocks
    byte-identical to a block in a ``.bak-unify-<ts>`` sibling (a divergent
    shared copy this box backed up before overwriting it with canonical --
    the exact bytes the old writer appended from), or when the file is
    over the identity limit and every non-blank block of the tail is
    byte-identical to a block in TODAY's shared set. Anything else is the
    agent's own text: the file is returned whole, so nothing is ever cut
    on a guess.
    """
    match = PRESERVED_MARKER.search(str(text))
    if not match:
        return text, ""
    head, tail = text[:match.start()], text[match.start():]
    blocks = [b.strip() for b in blocks_of(tail) if b.strip()]
    if not blocks:
        return text, ""
    if any(block in shared for block in blocks):
        return head, tail
    if len(text) <= IDENTITY_LIMIT:
        return text, ""
    non_shared = [b for b in blocks if b not in shared]
    if non_shared and all(b in shared for b in non_shared):
        return head, tail
    return text, ""


def strip_preserved_tail(text, shared, archived_blocks):
    """Head before the first PRESERVED marker, when the tail is an older
    shared copy. ``shared`` is today's canonical block set; ``archived_blocks``
    is the set from this workspace's .bak-unify siblings. The tail goes only
    when a non-marker block is byte-identical to an archived (older) block,
    or -- over the limit -- when every tail block is in today's set. Nothing
    removed means the input back byte for byte."""
    match = PRESERVED_MARKER.search(str(text))
    if not match:
        return text, 0
    head, tail = text[:match.start()], text[match.start():]
    blocks = [b.strip() for b in blocks_of(tail)
              if b.strip() and not PRESERVED_MARKER.fullmatch(b.strip())]
    if not blocks:
        return text, 0
    older = set(archived_blocks)
    if any(block in older for block in blocks):
        pass
    elif len(text) > IDENTITY_LIMIT and all(block in shared for block in blocks):
        pass
    else:
        return text, 0
    body = head.rstrip("\n")
    return (body + "\n" if body else ""), len(blocks_of(tail))


PRESERVED_BLOCKS = re.compile(r"blocks=([0-9a-f,]+)")


def verified_preserved_tail(text):
    """(head, tail) when every PRESERVED segment is provably an old append.

    The pre-A15 writer hashed each appended block (sha256 of the stripped
    block, first 16 hex) into its ``blocks=`` marker list. A segment counts
    as appended only when every block under its marker hashes into that
    segment's own list. Fable F2 (2026-12-12): grown boxes carry such tails
    whose blocks match neither today's shared set nor surviving .bak-unify
    siblings (pruned to 3), so the shared/archived rules alone stay over
    forever. A fake or bare marker, or any unverified block, returns the
    text whole -- own text is never cut on a guess.
    """
    first = PRESERVED_MARKER.search(str(text))
    if not first:
        return text, ""
    segments = list(PRESERVED_MARKER.finditer(str(text)))
    for pos, marker in enumerate(segments):
        listed = PRESERVED_BLOCKS.search(marker.group(0))
        if not listed:
            return text, ""
        allowed = set(listed.group(1).split(","))
        if not allowed:
            return text, ""
        stop = (segments[pos + 1].start() if pos + 1 < len(segments)
                else len(text))
        for block in blocks_of(text[marker.end():stop]):
            if not block.strip():
                continue
            digest = hashlib.sha256(
                block.strip().encode("utf-8")).hexdigest()[:16]
            if digest not in allowed:
                return text, ""
    return text[:first.start()], text[first.start():]


def move_verified_tail(text, ws, stamp):
    """Cut a verified append tail to a reference file beside the agent.

    Returns the reference path when a tail was moved, else None. ``text``
    is the in-memory candidate (shared blocks already removed in memory);
    the caller still cuts from that same candidate, so the bytes moved
    are exactly the bytes the cut removes. The whole original is already
    archived byte-for-byte by _archive_one before any write, so nothing
    is lost either way.
    """
    _head, tail = verified_preserved_tail(text)
    if not tail:
        return None
    archive_dir = Path(ws) / "identity-archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / ("PRESERVED-tail.%s.md" % stamp)
    n = 1
    while target.exists() and target.read_bytes() != tail.encode("utf-8"):
        target = archive_dir / ("PRESERVED-tail.%s-%d.md" % (stamp, n))
        n += 1
    if not target.exists():
        target.write_bytes(tail.encode("utf-8"))
        if target.read_bytes() != tail.encode("utf-8"):
            raise Failed("reference copy is not byte-identical: %s" % target)
    return target


def archived_block_set(workspace):
    """Blocks of this workspace's ``.bak-unify-<ts>`` siblings: the older
    divergent shared copies the box itself kept. Only archival files named
    <SHARED>.bak-unify-<digits>-<digits> count; a live shared file never
    matches that shape."""
    out = set()
    workspace = Path(workspace)
    if not workspace.is_dir():
        return out
    pattern = re.compile(r"^(?:AGENTS|TOOLS|USER)\.md\.bak-unify-\d{8}-\d{6}(?:-\d+)?$")
    for path in sorted(workspace.glob("*.bak-unify-*")):
        if not pattern.match(path.name) or not path.is_file():
            continue
        text = read_text(path)
        if text is None:
            continue
        for block in blocks_of(text):
            if block.strip():
                out.add(block.strip())
    return out


def dedupe_marker_blocks(text):
    """Repeated copies of the same marker block: keep the first identical body only.

    When nothing is removed the input comes back byte-for-byte (the same
    no-drift rule as ``remove_shared_blocks``).
    """
    seen = {}          # marker name -> set of body hashes already kept
    out = []
    last = 0
    removed = 0
    for match in MARKER_BLOCK.finditer(text):
        name, body = match.group(1), match.group(0)
        if name.startswith("CORE-FILES:"):
            continue
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if digest in seen.setdefault(name, set()):
            out.append(text[last:match.start()])
            last = match.end()
            removed += 1
            continue
        seen[name].add(digest)
    if not removed:
        return text
    out.append(text[last:])
    return "".join(out)


def find_section(text):
    """(start, end) of this tool's role-card span, or None.

    The span starts at the card's own ``# name`` heading when that heading sits
    directly above our begin marker (the shape ``role_card`` writes), so a
    rename refreshes the heading with the span instead of stacking a second one.
    """
    begin, end = BLOCK % ROLE_CARD, END % ROLE_CARD
    start = text.find(begin)
    stop = text.find(end)
    if start < 0 or stop < start:
        return None
    # The card opens with its ``# name`` heading on the line ABOVE the marker;
    # include it, so a rename refreshes the heading with the span.
    marker_line = text.rfind("\n", 0, start) + 1
    if marker_line > 0:
        heading_line = text.rfind("\n", 0, marker_line - 1) + 1
        if text[heading_line:marker_line].startswith("# "):
            start = heading_line
    return start, stop + len(end)


def put_section(text, rendered):
    """Replace our span, or append it; every byte outside it is untouched."""
    span = find_section(text)
    body = rendered.strip()
    if span is None:
        prefix = text.rstrip("\n")
        return (prefix + "\n\n" if prefix else "") + body + "\n"
    return text[:span[0]] + body + text[span[1]:]


def own_text_of(text):
    """Everything except this tool's own generated span -- what a limit measures."""
    span = find_section(text)
    body = text if span is None else text[:span[0]] + text[span[1]:]
    return body.strip()


# --------------------------------------------------------------------------
# WS19-b: one chain of command (A4, A8)
# --------------------------------------------------------------------------
def generated_spans(text):
    """(start, end) ranges of every generated section, both marker families."""
    spans = []
    start = text.find(LEGACY_BEGIN)
    while start >= 0:
        stop = text.find(LEGACY_END, start + len(LEGACY_BEGIN))
        if stop < 0:
            break
        spans.append((start, stop + len(LEGACY_END)))
        start = text.find(LEGACY_BEGIN, stop + len(LEGACY_END))
    for match in CORE05_BLOCK.finditer(text):
        end_marker = CORE05_END % match.group(1)
        stop = text.find(end_marker, match.start())
        if stop >= 0:
            spans.append((match.start(), stop + len(end_marker)))
    span = find_section(text)
    if span is not None:                      # this tool's own role card
        spans.append(span)
    spans.sort()
    return spans


def _inside(offset, spans):
    return any(start <= offset < stop for start, stop in spans)


def _ceo_names(state=None, plan=None):
    """Every spelling that means the current CEO, from the state and roster."""
    names = {"ceo", "the ceo", "main"}
    recorded = None
    if isinstance(state, dict):
        company = state.get("company")
        if isinstance(company, dict):
            recorded = (company.get("agentNames") or {}).get("ceo")
    if not recorded and isinstance(plan, dict):
        recorded = (plan.get("ceo") or {}).get("name")
    if recorded:
        names.add(" ".join(str(recorded).lower().split()))
    return names


def _ceo_given_names(ceo_names):
    out = set()
    for ceo in ceo_names:
        if ceo.startswith("ceo"):
            given = ceo[3:].strip(" -")
            if given:
                out.add(given)
    return out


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
        return True
    if name == "ceo" or name.startswith("ceo ") or name.startswith("ceo -"):
        return True
    return name in _ceo_given_names(ceo_names)


def chain_hits(text, ceo_names):
    """Every old-chain reference, as dicts with offset, line and text."""
    hits = []
    for pattern in (TAGGED_TOP, SELF_TOP):
        for match in pattern.finditer(text):
            if is_ceo_token(match.group(1), ceo_names):
                continue
            hits.append({"offset": match.start(), "end": match.end(),
                         "line": text.count("\n", 0, match.start()) + 1,
                         "text": match.group(0)})
    hits.sort(key=lambda hit: hit["offset"])
    return hits


def split_chain_hits(text, hits):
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


def _chain_ceo_names(state, plan):
    return _ceo_names(state, plan)


def _chain_fix_file(path, ceo_names, stamp):
    """Rewrite old-chain lines inside generated spans only; report the rest.

    Returns ``(edited, generated_hits, own_hits)``. The whole file is archived
    byte for byte beside the agent's own content before any write.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    hits = chain_hits(text, ceo_names)
    if not hits:
        return False, [], []
    generated, own = split_chain_hits(text, hits)
    if not generated:
        return False, [], own
    updated = rewrite_generated(text, generated)
    if updated == text:
        return False, generated, own
    archive = path.parent / "identity-archive" / ("CHAIN-%s" % stamp)
    archive.mkdir(parents=True, exist_ok=True)
    backup = archive / path.name
    backup.write_bytes(path.read_bytes())
    path.write_text(updated, encoding="utf-8")
    _templates().record_rewrite(path, text, updated, run_id=stamp, authority="core-files")
    return True, generated, own


def chain_scan(config, state, plan, custom):
    """Per own file: generated and own chain hits, and whether --apply may touch it.

    Only the CEO, a standard department's head and a kept shipped agent are
    writable; a custom head and any agent outside the roster are reported. The
    operator rescue desk (``dept-rescue-rangers``, its ``rr-*`` jobs and its own
    folder) is the operator's and is NEVER written by any workstream, whatever
    the roster says about it.
    """
    roster = _roster()
    ceo_names = _chain_ceo_names(state, plan)
    plan_rows, heads, custom_heads, table, live = load_roster(config, state)
    writable = {ceo_id_of(config)}
    writable |= {head["id"] for head in (plan_rows.get("heads") or ())}
    writable |= {row["id"] for row in (plan_rows.get("kept") or ())
                 if row.get("kind") == "agent"}
    rows = []
    for real_id, entry in live:
        ws = workspace_of(entry)
        if ws is None:
            continue
        allowed = str(real_id) in writable
        if roster.is_operator_desk(real_id) or is_desk_folder(ws):
            allowed = False
        for name in OWN_FILES:
            path = ws / name
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            hits = chain_hits(text, ceo_names)
            if not hits:
                continue
            generated, own = split_chain_hits(text, hits)
            rows.append({"agent": real_id, "path": path,
                         "mode": "apply" if allowed else "report",
                         "generated": generated, "own": own})
    return rows, ceo_names


def _role_card_reports_to_ceo(templates):
    """The generated role card says "I report to the CEO." (A4)."""
    table = templates.department_table()["departments"]
    offenders = []
    for dept in table.values():
        card = templates.render_identity("Head Of Card", dept)
        if "I report to the CEO." not in card:
            offenders.append("role card lacks 'I report to the CEO.'")
        return not offenders, offenders
    return True, []


def role_card_says_ceo(templates=None):
    """WS19-b entry point: the role card reports to the CEO and no other top agent."""
    templates = templates or _templates()
    ok, offenders = _role_card_reports_to_ceo(templates)
    if ok:
        table = templates.department_table()["departments"]
        for dept in table.values():
            card = templates.render_identity("Head Of Card", dept)
            if chain_hits(card, _ceo_names()):
                return False, ["role card names another top agent"]
            break
    return ok, offenders


def ceo_block_status(templates=None):
    """WS19-b entry point: the CEO's stamped block names the two owner tools (A8)."""
    templates = templates or _templates()
    block = templates.render_ceo_soul_block("check")
    missing = [tool for tool in ("add-department.sh", "--name-set", "core_roster.py")
               if tool not in block]
    return not missing, missing


def ceo_block_on_box(config):
    """A8: does the CEO's LIVE SOUL carry the stamped block that names the two
    owner tools? "The CEO block was never written" is the audit's own finding,
    so it must be measurable on any box, not a claim.

    Returns (state, path, present_tools) where state is "written", "incomplete"
    (the block is there but a tool name is missing) or "not-written" (no SOUL,
    or no span), and present_tools lists the owner tools the file does name.
    """
    _, entry = entry_of(config, ceo_id_of(config))
    ws = workspace_of(entry)
    if ws is None:
        return "not-written", None, []
    soul = Path(ws) / "SOUL.md"
    if not soul.is_file():
        return "not-written", soul, []
    text = soul.read_text(encoding="utf-8", errors="replace")
    has_span = (("<!-- CORE-05:BEGIN CEO-SOUL -->" in text)
                or ("<!-- END CORE-05 -->" in text and "My company (stamped" in text))
    present = [tool for tool in ("add-department.sh", "--name-set", "core_roster.py")
               if tool in text]
    if not has_span:
        return "not-written", soul, present
    missing = [tool for tool in ("add-department.sh", "--name-set", "core_roster.py")
               if tool not in present]
    return ("written" if not missing else "incomplete"), soul, present


# --------------------------------------------------------------------------
# The role card (requirement 2d)
# --------------------------------------------------------------------------
def role_card(kind, dept, display_name):
    """The short generated card: name line, the report line, the department's card."""
    lines = ["# %s" % display_name, BLOCK % ROLE_CARD]
    if kind == "ceo":
        lines.append("I am the CEO. Every agent reports to me. I never message on a "
                     "department's behalf; the head does.")
    else:
        lines.append("I report to the CEO. I never message the owner.")
    soul = dept.get("soul") if isinstance(dept, dict) else None
    if isinstance(soul, dict):
        lines.append("")
        lines.append("My three standards:")
        for standard in soul.get("standards") or ():
            if str(standard).strip():
                lines.append("- %s" % str(standard).strip())
        voice = str(soul.get("voice") or "").strip()
        if voice:
            lines.append("My voice: %s" % voice)
    lines.append(END % ROLE_CARD)
    return "\n".join(lines) + "\n"


def ceo_soul_size(text):
    return len(CEO_RULE_REGION.sub("", str(text)))


def _owner_goals(state):
    """The owner's goals as the CEO's SOUL states them: whatever the build recorded."""
    answers = state.get("interviewAnswers") if isinstance(state.get("interviewAnswers"), dict) else {}
    for source in (state.get("ownerGoals"), answers.get("goals")):
        if isinstance(source, str) and source.strip():
            return " ".join(source.split())
    return ""


def _report_time(state):
    """The recorded morning report time, else the plan's default wording."""
    value = state.get("morningReportTime") or state.get("reportTime")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "the morning report time"


# --------------------------------------------------------------------------
# Measurement (requirement 1)
# --------------------------------------------------------------------------
def file_limit(kind, name, agent_id):
    if name == "IDENTITY.md":
        return IDENTITY_LIMIT
    if name == "SOUL.md":
        return CEO_SOUL_LIMIT if kind == "ceo" else HEAD_SOUL_LIMIT
    return MEMORY_LIMIT


def size_of(kind, name, text):
    return ceo_soul_size(text) if (kind == "ceo" and name == "SOUL.md") else len(text)


def measure_agent(agent_id, kind, dept, workspace, shared):
    """(rows, over_count, missing_count) for one agent. Never writes."""
    rows, over, missing = [], 0, 0
    eligible = kind in ("ceo", "head")
    if workspace is None:
        # Not registered on this box yet (WS1 registers the heads): no files to
        # measure, and nothing this tool may call missing.
        return rows, over, missing
    for name in OWN_FILES:
        limit = file_limit(kind, name, agent_id)
        path = (workspace / name) if workspace is not None else None
        if path is None or not path.is_file():
            state = "MISSING"
            rows.append({"agent": agent_id, "file": name, "limit": limit,
                         "size": None, "state": state, "eligible": eligible})
            # A head's MEMORY.md is written by --apply when absent (the index); a
            # client's agent's gaps are the client's, so only the CEO's and heads'
            # required files (IDENTITY, SOUL) count toward `missing`.
            if eligible and name != "MEMORY.md":
                missing += 1
            continue
        text = read_text(path) or ""
        size = size_of(kind, name, text)
        state = "OK" if size <= limit else "OVER"
        if state == "OVER":
            over += 1
        row = {"agent": agent_id, "file": name, "limit": limit,
               "size": size, "state": state, "eligible": eligible,
               "path": str(path)}
        if state == "OVER" and name == "IDENTITY.md":
            # How much of it is the agent's own text: what --apply can never cut.
            # FINAL P1: a tail that is only older shared copies is not own
            # text -- report it apart, so --check never calls it persona loss.
            own_text = own_text_of(text)
            row["own_text"] = len(own_text)
            _head, _tail = preserved_tail(
                text, set(shared) | archived_block_set(workspace))
            if _tail:
                row["preserved_tail_chars"] = len(_tail.strip())
                row["own_text"] = len(_head.strip())
        rows.append(row)
    return rows, over, missing


def classify(config, plan, heads, custom):
    """agent id -> (kind, department row, entry). kind in ceo|head|custom|other.

    A head always wins over a custom head: ``core_roster.roster`` also emits
    ``dept-general-task`` as a custom head on a box whose build state recorded a
    ``general-task`` department, and General is a real head (requirement 3), not
    a client's agent.
    """
    rows = {}
    ceo_id = ceo_id_of(config)
    _, ceo_entry = entry_of(config, ceo_id)
    rows[ceo_id] = ("ceo", None, ceo_entry)
    for agent_id, head in heads.items():
        _, entry = entry_of(config, agent_id)
        rows[agent_id] = ("head", head, entry)
    for agent_id, head in custom.items():
        if agent_id in rows:
            continue
        _, entry = entry_of(config, agent_id)
        rows[agent_id] = ("custom", head, entry)
    for real_id, entry in _roster().read_live_roster(config):
        rows.setdefault(real_id, ("other", None, entry))
    return rows


def department_row(table, head):
    if not isinstance(head, dict):
        return None
    return (table.get("departments") or {}).get(head.get("department"))


# --------------------------------------------------------------------------
# The three modes
# --------------------------------------------------------------------------
def run_check(args):
    config = load_config_strict(args.config_path)
    state = load_state(args.state)
    plan, heads, custom, table, live = load_roster(config, state)
    root = resolve_root(state, args.root, heads=list(heads), live=live)
    shared_paths = canonical_shared(root, config)
    shared = shared_block_set(shared_paths)

    kinds = classify(config, plan, heads, custom)
    rows, over, missing = [], 0, 0
    for agent_id in sorted(kinds):
        kind, head, entry = kinds[agent_id]
        dept = department_row(table, head)
        ws = workspace_of(entry)
        agent_rows, agent_over, agent_missing = measure_agent(
            agent_id, kind, dept, ws, shared)
        for row in agent_rows:
            row["kind"] = kind
        rows.extend(agent_rows)
        over += agent_over
        missing += agent_missing

    # Shared files, byte-identical in every registered agent's workspace.
    canonical = {}
    for name, path in shared_paths.items():
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        canonical[name] = digest
    not_shared, shared_rows = 0, []
    for real_id, entry in _roster().read_live_roster(config):
        ws = workspace_of(entry)
        if ws is None or _custom_agent_shared_skip(real_id, ws, config):
            continue
        for name in SHARED_NAMES:
            path = ws / name
            if not path.is_file():
                not_shared += 1
                shared_rows.append({"agent": real_id, "file": name, "state": "MISSING"})
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if canonical.get(name) and digest != canonical[name]:
                not_shared += 1
                shared_rows.append({"agent": real_id, "file": name, "state": "DIFFERS"})

    subagent_list, open_lists = subagent_rows(config)
    # Fable item 8: soft-limit overage warns; only over the gateway's real
    # per-file truncation limit fails --check. Measured size uses core_files
    # rules (CEO SOUL excludes its rule block), same as row["size"].
    hard_limit = gateway_bootstrap_limit(config)
    over_hard = sum(1 for row in rows
                    if row.get("size") is not None and row["size"] > hard_limit)
    # Z31 B1/B2: the aggregate line. Six files under the per-file cap still get
    # cut as a set, so it is measured and reported per agent, with each file's
    # share named -- the per-file rows cannot say which file ate the budget.
    payload, over_total = payload_rows(config, _roster().read_live_roster(config))
    total_limit = gateway_bootstrap_total_limit(config)
    result = {
        "mode": "check", "root": str(root) if root else None,
        "rows": rows, "shared_rows": shared_rows,
        "over": over, "over_hard": over_hard, "gateway_limit": hard_limit,
        "payload": payload, "over_total": over_total,
        "gateway_total_limit": total_limit,
        "missing": missing, "not_shared": not_shared,
        "cause": CAUSE,
        "ceo_control": ceo_control_state(config),
        "subagents": subagent_list, "subagents_without_hard_list": open_lists,
        "counts": {"agents": len(kinds), "heads": len(heads), "custom": len(custom)},
    }
    chain_rows, _names = chain_scan(config, state, plan, custom)
    chain_gen = sum(len(row["generated"]) for row in chain_rows)
    chain_own = sum(len(row["own"]) for row in chain_rows)
    ok_card, card_notes = _role_card_reports_to_ceo(_templates())
    block_ok, block_missing = ceo_block_status(_templates())
    block_state, block_path, block_present = ceo_block_on_box(config)
    if args.json:
        result["chain"] = {"generated": chain_gen, "own": chain_own,
                           "rows": [{"agent": row["agent"], "path": str(row["path"]),
                                     "mode": row["mode"],
                                     "generated": row["generated"],
                                     "own": row["own"]} for row in chain_rows],
                           "role_card_ok": ok_card,
                           "ceo_block": {"tools_ok": block_ok,
                                         "tools_missing": block_missing,
                                         "on_box": block_state,
                                         "path": str(block_path) if block_path else None}}
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("%-30s %-12s %9s %7s  %s" % ("AGENT", "FILE", "SIZE", "LIMIT", "STATE"))
        for row in rows:
            size = "-" if row["size"] is None else str(row["size"])
            state_word = row["state"]
            if row["state"] == "OVER" and row["eligible"]:
                state_word = "OVER (own text %d characters)" % row.get("own_text", 0)
            elif row["state"] == "OVER":
                state_word = "OVER (measured only; not a head, never changed)"
            print("%-30s %-12s %9s %7d  %s" % (row["agent"], row["file"], size,
                                               row["limit"], state_word))
        for row in shared_rows:
            print("%-30s %-12s %9s %7s  %s" % (row["agent"], row["file"],
                                               "-", "-", "SHARED " + row["state"]))
        print("cause: %s (%s)" % (CAUSE["step"], CAUSE["rule"]))
        print("  update-skills.sh: %s" % CAUSE["update-skills.sh"])
        print("  install.sh: %s" % CAUSE["install.sh"])
        control = result["ceo_control"]
        for name in ("subagents.allowAgents", "tools.sessions.visibility",
                     "tools.agentToAgent"):
            print("ceo control %-28s %s" % (name, control["checks"][name]["state"]))
        print("subagents hard lists: %d listed, %d open (no hard list)"
              % (len(subagent_list), open_lists))
        for row in subagent_list:
            print("subagents %-28s %s" % (row["agent"], row["state"]))
        for row in chain_rows:
            if row["generated"]:
                tag = "APPLY" if row["mode"] == "apply" else row["mode"].upper()
                print("OLD-CHAIN %s generated=%d mode=%s"
                      % (row["path"], len(row["generated"]), tag))
                for hit in row["generated"]:
                    print("  line %d: %s" % (hit["line"], hit["text"]))
            if row["own"]:
                print("OWN-TEXT %s own=%d mode=report-untouched"
                      % (row["path"], len(row["own"])))
                for hit in row["own"]:
                    print("  line %d: %s" % (hit["line"], hit["text"]))
        if not ok_card:
            for note in card_notes:
                print("ROLE-CARD %s" % note)
        print("CEO-BLOCK tools=%s" % ("ok" if block_ok else
                                      "missing=" + ",".join(block_missing)))
        print("CEO-BLOCK-ON-BOX %s %s" % (
            block_state, block_path if block_path else "(no CEO workspace)"))
        for row in payload:
            if row.get("over_total"):
                share = ", ".join("%s %d" % (s["file"], s["chars"])
                                  for s in row["breakdown"]
                                  if s.get("chars"))
                print("PAYLOAD %-28s %d > total-%d  (per file: %s)"
                      % (row["agent"], row["chars"], total_limit, share))
            for item in row["unread"]:
                print("PAYLOAD UNREAD %s" % item)
    print("CORE-FILES: chain_gen=%d chain_own=%d" % (chain_gen, chain_own))
    print("CORE-FILES: over=%d over_hard=%d gateway_limit=%d missing=%d not_shared=%d"
          % (over, over_hard, hard_limit, missing, not_shared))
    print("CORE-FILES: over_total=%d gateway_total_limit=%d"
          % (over_total, total_limit))
    # Fable item 8: `over` (soft 1,200/1,800) alone never fails --check.
    # Z31: over the AGGREGATE cap fails too -- the set would be cut unseen.
    return 1 if (over_hard or over_total or missing or not_shared or chain_gen
                 or chain_own or not ok_card) else 0


def ceo_control_state(config):
    """(path, state) for the CEO's three control settings. Read-only."""
    checks = {}

    _ceo = ceo_id_of(config)
    _, entry = entry_of(config, _ceo)
    present, value = _get(entry or {}, ("subagents", "allowAgents"))
    checks["subagents.allowAgents"] = {
        "state": "OK" if present and isinstance(value, list) and "*" in value else "MISSING",
        "where": [["agents", "entries", _ceo, "subagents", "allowAgents"]],
    }
    present, value = _get(config, ("tools", "sessions", "visibility"))
    checks["tools.sessions.visibility"] = {
        "state": "OK" if present and value == "all" else ("MISSING" if not present else "DIFFERENT"),
        "where": [["tools", "sessions", "visibility"]],
    }
    present, value = _get(config, ("tools", "agentToAgent"))
    checks["tools.agentToAgent"] = {
        "state": "OK" if present and isinstance(value, dict) else ("MISSING" if not present else "DIFFERENT"),
        "where": [["tools", "agentToAgent"]],
    }
    return {"state": "OK" if all(c["state"] == "OK" for c in checks.values()) else "MISSING",
            "checks": checks}


def subagent_rows(config):
    """Every registered agent whose HARD tool list lacks sessions_spawn.

    An agent with no hard list (the default: every tool is available) is not in
    scope and is counted, not listed -- the spec asks for hard lists only.
    """
    out, open_lists = [], 0
    for real_id, entry in _roster().read_live_roster(config):
        tools = (entry or {}).get("tools")
        allow = tools.get("allow") if isinstance(tools, dict) else None
        if not isinstance(allow, list):
            open_lists += 1
            continue
        missing = [tool for tool in SUBAGENT_TOOLS if tool not in allow]
        out.append({"agent": real_id,
                    "state": "OK" if "sessions_spawn" in allow else "HARD LIST WITHOUT sessions_spawn",
                    "missing": missing})
    return out, open_lists


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

# Dec 19: a rewrite of an own file (IDENTITY/SOUL) leaves a transformation record
# the ready check reads. One implementation, in CORE-05's module (its writers
# record too); here the OpenClaw root is the config file's folder.
def outside_sha(text):
    return _templates().outside_sha(text)


def record_rewrite(config_path, stamp, path, before, after):
    """Append one transformation row for a file this tool just rewrote (str or bytes)."""
    _templates().record_rewrite(path, before, after, root=Path(config_path).parent,
                                run_id=stamp, authority="core-files")



# --------------------------------------------------------------------------
# WS19-a: the own files every registered agent must have (status A14)
# --------------------------------------------------------------------------
# CREATE ONLY. An existing file is never changed; every file created here goes
# into the receipt's ``created`` list, so ``--rollback`` removes exactly those.
# Agents that share one workspace are reported, never split.

MEMORY_INDEX_NEUTRAL = (
    "# %s - memory index\n"
    "Read what you need before you work. Write new lasting notes here.\n"
    "- no notes yet\n"
)

SOUL_NEUTRAL = (
    "# %s\n"
    "I work for the owner of this box, and I report to the CEO.\n"
    "I read the card before I work, and I finish what I start.\n"
)

MISSING_OWN = ("MEMORY.md", "SOUL.md")


def department_of_shipped(table, agent_id):
    """The department whose shipped lists name this id, or None."""
    bare = str(agent_id)
    if bare.lower().startswith("dept-"):
        bare = bare[5:]
    for _dept_id, dept in sorted((table.get("departments") or {}).items()):
        if str(dept.get("agent") or "") == str(agent_id):
            return dept
        for key in ("specialties", "industry", "library_only", "compatibility"):
            if bare in [str(row) for row in dept.get(key) or ()]:
                return dept
    for alias, target in sorted((table.get("aliases") or {}).items()):
        if alias == bare:
            return (table.get("departments") or {}).get(target)
    return None


def display_name_of(agent_id, plan, head, entry=None):
    """The roster name for an agent, for the first line of a created file."""
    if isinstance(head, dict) and head.get("name"):
        return str(head["name"])
    if isinstance(entry, dict) and entry.get("name"):
        return str(entry["name"])
    if isinstance(plan.get("ceo"), dict) and agent_id == str(plan["ceo"].get("id") or "main"):
        return str(plan["ceo"].get("name") or "CEO")
    return agent_id


def created_text_for(agent_id, name, kind, dept, display_name, shipped, templates,
                     workspace=None):
    """The text of a file this tool CREATES. Never called for an existing file.

    MEMORY.md is a short index; a head's is built from CORE-05's template (its
    specialties and their MEMORY.md files), everyone else's is three lines.
    SOUL.md comes from the role card when the agent is shipped, and is a
    three-line neutral one when it is not.
    """
    if name == "MEMORY.md":
        if kind == "head" and dept is not None:
            try:
                rendered = templates.render_memory_index(dept, workspace or Path("."))
            except Exception:                       # noqa: BLE001 - never block on a card
                rendered = None
            if rendered and len(rendered) <= MEMORY_LIMIT:
                return rendered
        return MEMORY_INDEX_NEUTRAL % display_name
    if kind == "ceo":
        return role_card("ceo", None, display_name)
    if agent_id in shipped and dept is not None:
        try:
            return templates.render_head_soul(display_name, dept)
        except Exception:                           # noqa: BLE001 - never block on a card
            pass
    return SOUL_NEUTRAL % display_name


def shared_workspaces_of(live):
    """workspace path -> [agent ids] for every workspace more than one agent uses."""
    owners = {}
    for agent_id, entry in live:
        ws = workspace_of(entry)
        if ws is not None:
            owners.setdefault(str(ws), []).append(str(agent_id))
    return {path: sorted(ids) for path, ids in sorted(owners.items()) if len(ids) > 1}


# The operator rescue desk's own folder (spec "never in any workstream"). The
# desk AGENT is ``dept-rescue-rangers`` (skipped by id above); this path guard
# additionally protects the desk folder itself, wherever it is registered from.
DESK_PATH = "/departments/quality-reliability/rescue-rangers/"


def is_desk_folder(workspace):
    """True when a resolved workspace is the operator rescue desk's own folder."""
    if workspace is None:
        return False
    path = str(workspace).replace("\\", "/").rstrip("/") + "/"
    return DESK_PATH in path


def receipt_path(root):
    return Path(root) / RECEIPT_NAME


CONVERT_RECEIPT_NAME = ".core-company-convert.receipt.json"


def _convert_receipt_for(starts):
    """The converter's receipt beside any of these paths, or None."""
    seen = set()
    for start in starts:
        if not start:
            continue
        for parent in [Path(start)] + list(Path(start).parents):
            if str(parent) in seen:
                continue
            seen.add(str(parent))
            for cand in (parent / CONVERT_RECEIPT_NAME,
                         parent / "workspace" / CONVERT_RECEIPT_NAME):
                if cand.is_file():
                    return cand
    return None


SCOPE_IDENTITY_SPAN = re.compile(
    r"\n*<!-- CORE-05:BEGIN SCOPE-IDENTITY -->.*?<!-- CORE-05:END SCOPE-IDENTITY -->\n*",
    re.S)


# A machine block with the "# name" heading line directly above it (the shape
# role_card writes), and the converter's own scope span.
CORE_FILES_SPAN = re.compile(
    r"(?:^# [^\n]*\n)?<!-- CORE-FILES:BEGIN ([A-Za-z0-9_-]+) -->.*?<!-- CORE-FILES:END \1 -->",
    re.S | re.M)
SCOPE_SPAN = re.compile(
    r"<!-- CORE-05:BEGIN SCOPE-IDENTITY -->.*?<!-- CORE-05:END SCOPE-IDENTITY -->", re.S)


MACHINE_MARKER = re.compile(
    r"<!-- (?:CORE-FILES|CORE-05):(?:BEGIN|END) [^\s>]+ -->|<!-- (?:BEGIN|END) dept-head-identity -->")


def _markers_like_ours(text):
    """Every machine marker sits on a line of its own, CORE-FILES names only the
    ROLE-CARD (the one block this tool writes), and that card appears once."""
    for m in MACHINE_MARKER.finditer(text):
        if m.start() and text[m.start() - 1] != "\n":
            return False
        if text[m.end():m.end() + 1] not in ("", "\n"):
            return False
        if "CORE-FILES:" in m.group(0) and not m.group(0).endswith(" %s -->" % ROLE_CARD):
            return False
    return text.count(BLOCK % ROLE_CARD) <= 1 and text.count(END % ROLE_CARD) <= 1


def _without_spans(text, spans, sep):
    """``text`` minus ``spans``; ``sep`` None leaves the blank lines around each
    cut alone, else the seam is re-joined with exactly ``sep``.

    A writer appends its span with its own blank lines around it, so a plain cut
    leaves more blank lines than the converter recorded; the seam join is what
    makes the bytes the converter saw come back.
    """
    out, pos = [], 0
    for start, stop in sorted(spans):
        if start >= pos:
            out.append(text[pos:start])
            pos = stop
    out.append(text[pos:])
    if sep is None:
        return "".join(out)
    result = out[0]
    for piece in out[1:]:
        tail = piece.lstrip("\n")
        result = result.rstrip("\n") + sep + tail if tail else result.rstrip("\n") + "\n"
    return result


def outside_digest(text):
    """sha256 of ``text`` with every generated span cut out, or None when the
    markers are not shaped like our writers' (a forged marker never counts)."""
    if not _markers_like_ours(text):
        return None
    return hashlib.sha256(_without_spans(text, generated_spans(text), None).encode("utf-8")).hexdigest()


def writer_reductions(text):
    """Digests of ``text`` with the spans our own writers add taken back out.

    A legitimate writer (this tool's ROLE-CARD, the converter's CORE-05 spans)
    only ADDS marked spans; take them out and the bytes are what the converter
    recorded. A hand edit lives outside those spans, so no reduction matches it.
    A file whose markers are not shaped like our writers' output (a marker
    mid-line, a CORE-FILES name we never write, a second role card) is never
    reduced: a forged marker cannot hide text added around or inside it.
    """
    if not _markers_like_ours(text):
        return {hashlib.sha256(v.encode("utf-8")).hexdigest()
                for v in (text, text.rstrip() + "\n", text.rstrip())}
    bases = []
    role = find_section(text)
    no_role = text[:role[0]] + text[role[1]:] if role else text
    bases.append(no_role)
    bases.append(SCOPE_IDENTITY_SPAN.sub("", no_role))
    cf = [m.span() for m in CORE_FILES_SPAN.finditer(text)]
    scope = [m.span() for m in SCOPE_SPAN.finditer(text)]
    span_sets = [cf, scope, cf + scope, generated_spans(text)]
    for spans in span_sets:
        if spans:
            for sep in (None, "\n\n", "\n"):
                bases.append(_without_spans(text, spans, sep))
    digests = set()
    for b in bases:
        for v in (b, b.rstrip() + "\n", b.rstrip()):
            digests.add(hashlib.sha256(v.encode("utf-8")).hexdigest())
    return digests


_writer_reductions = writer_reductions


def client_text(text):
    """``text`` with every generated span cut out (the role card's own "# name"
    heading is part of its span, see find_section) and each seam re-joined with
    one blank line; every other byte is kept. None when the markers are not
    shaped like ours."""
    if not _markers_like_ours(text):
        return None
    return _without_spans(text, generated_spans(text), "\n\n").strip("\n")


def matches_archived_prior(path, live_text, digests):
    """True when an archived copy beside ``path`` (identity-archive/<stem>.*.md)
    hashes to a recorded digest and has the same client text as the live file,
    both sides with generated spans removed. Any client edit still differs."""
    live = client_text(live_text)
    if live is None:
        return False
    for arch in sorted((Path(path).parent / "identity-archive").glob(
            "%s.*.md" % Path(path).stem)):
        try:
            data = arch.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() in digests:
            prior = client_text(data.decode("utf-8", "replace"))
            if prior is not None and prior == live:
                return True
    return False


def _moved_snapshot(root, live):
    """(receipt, its moved-file digests before any write, writer-output digests) for the C3 sync."""
    starts = [root] + [workspace_of(entry) for _, entry in live]
    path = _convert_receipt_for(starts)
    if path is None:
        return None, None, {}, {}
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None, {}, {}
    moved = receipt.get("moved_hashes") if isinstance(receipt, dict) else None
    if not isinstance(moved, dict):
        return None, None, {}, {}
    before, reduced = {}, {}
    for raw in receipt.get("files_moved") or ():
        p = Path(str(raw))
        try:
            if p.is_file():
                data = p.read_bytes()
                before[p.resolve()] = hashlib.sha256(data).hexdigest()
                if p.name in OWN_FILES:
                    reduced[p.resolve()] = _writer_reductions(data.decode("utf-8", "replace"))
        except OSError:
            continue
    return path, receipt, before, reduced


def _sync_convert_digests(snapshot, changes, config):
    """C3: a file core_files rewrote keeps its converter moved digest in step.

    The converter records a head's IDENTITY.md in moved_hashes and its proof
    fails when any later step rewrites it (the ROLE-CARD append). Update the
    recorded digest for a file this run wrote only when its bytes still
    matched the record before the write; a file another writer changed keeps
    its old digest and the proof still fails.
    """
    path, receipt, before, reduced = snapshot
    if path is None or not isinstance(receipt, dict):
        return
    moved = receipt.get("moved_hashes")
    if not isinstance(moved, dict):
        return
    written = set()
    for row in changes or ():
        name = str((row or {}).get("file") or "")
        if not name:
            continue
        p = Path(name)
        if p.is_absolute():
            written.add(p)
            continue
        _rid, entry = entry_of(config, str((row or {}).get("agent") or ""))
        ws = workspace_of(entry)
        if ws is not None:
            written.add(ws / name)
    # HEAL (Dec 19): an IDENTITY.md a legitimate writer already changed after
    # its digest was recorded is checked even when this run did not write it.
    ours = {p.resolve() for p in written}
    written |= {rp for rp in reduced if rp not in ours}
    updated = False
    for p in written:
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp not in before:
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        now = hashlib.sha256(data).hexdigest()
        names = {str(p).replace(os.sep, "/"), str(rp).replace(os.sep, "/")}
        keys = []
        for k in moved:
            ks = str(k)
            if ks in names:
                keys.append(k)
                continue
            kp = Path(ks)
            if kp.is_absolute():
                try:
                    if kp.resolve() == rp:
                        keys.append(k)
                except OSError:
                    continue
            elif any(n.endswith("/" + ks.replace(os.sep, "/")) for n in names):
                keys.append(k)
        if not keys:
            continue
        recorded = {moved[k] for k in keys}
        if rp not in ours and now != before[rp]:
            continue  # changed during this run by something other than this run
        if recorded == {before[rp]}:
            if now == before[rp]:
                continue
        elif not (recorded & reduced.get(rp, set())):
            continue  # changed by something that is not one of our writers
        elif now in recorded:
            continue
        for k in keys:
            moved[k] = now
        outs = receipt.get("moved_hashes_outside")
        if isinstance(outs, dict):  # a receipt from before the field keeps today's proof
            try:
                od = outside_digest(data.decode("utf-8"))
            except UnicodeDecodeError:
                od = None
            if od:
                outs[now] = od
        updated = True
    if updated:
        tmp = path.with_name("." + path.name + ".core-files.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(receipt, indent=2, sort_keys=True,
                                        ensure_ascii=False) + "\n")
            os.replace(tmp, path)
        except OSError as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise Failed("converter receipt write failed: %s" % exc)


def _archive_one(path, workspace, stamp):
    """Copy the whole file byte for byte beside the agent's own content."""
    archive_dir = Path(workspace) / "identity-archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / ("IDENTITY.%s.md" % stamp)
    n = 1
    while target.exists():
        target = archive_dir / ("IDENTITY.%s-%d.md" % (stamp, n))
        n += 1
    shutil.copyfile(str(path), str(target))
    if Path(target).read_bytes() != Path(path).read_bytes():
        raise Failed("archive copy is not byte-identical: %s" % target)
    return target, hashlib.sha256(Path(target).read_bytes()).hexdigest()


def run_apply(args):
    config = load_config_strict(args.config_path)
    state = load_state(args.state)
    plan, heads, custom, table, live = load_roster(config, state)
    root = resolve_root(state, args.root, heads=list(heads), live=live)
    if root is None:
        raise Refused("no workspace root: pass --root")
    shared_paths = canonical_shared(root, config)
    shared = shared_block_set(shared_paths)
    kinds = classify(config, plan, heads, custom)
    templates = _templates()

    stamp = _stamp()
    receipt = {"version": 1, "stamp": stamp, "mode": "apply", "root": str(root),
               "files": {}, "created": [], "settings": [], "completed": False}
    changes = []
    moved_snapshot = _moved_snapshot(root, live)

    # WS19-b: one chain of command, BEFORE any shrink, so the CHAIN archive
    # holds the bytes as they were and a rollback returns the file to them.
    # Only the generated sections of the CEO's, a head's and a kept shipped
    # agent's own files are rewritten; a reference in the agent's own text is
    # reported and left byte-identical.
    chain_rows, chain_names = chain_scan(config, state, plan, custom)
    chain_changes = []
    for row in chain_rows:
        if row["mode"] != "apply" or not row["generated"]:
            continue
        edited, generated, own = _chain_fix_file(row["path"], chain_names, stamp)
        if not edited:
            continue
        backup = (row["path"].parent / "identity-archive"
                  / ("CHAIN-%s" % stamp) / row["path"].name)
        chain_changes.append(
            {"agent": row["agent"], "file": str(row["path"]), "action": "chain-rewritten",
             "generated_rewritten": len(generated), "own_reported": len(own),
             "backup": str(backup),
             "sha256": hashlib.sha256(backup.read_bytes()).hexdigest()})

    # WS19-a: a second --apply must not lose what the first created. Carry the
    # earlier receipt forward for the same root so --rollback still removes
    # exactly the files this tool made, and nothing else.
    prior = receipt_path(root)
    if prior.is_file():
        try:
            earlier = json.loads(prior.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            earlier = None
        if isinstance(earlier, dict) and earlier.get("root") == str(root):
            receipt["created"] = list(earlier.get("created") or [])
            receipt["files"] = dict(earlier.get("files") or {})
            receipt["settings"] = list(earlier.get("settings") or [])
            # PR 4218 F2: carry the chain list forward too. An earlier run's
            # CHAIN archive is the only copy of the file before its generated
            # chain line was rewritten; this run's rows go FIRST, so the
            # OLDEST backup restores LAST and wins in rollback's forward loop
            # -- the same rule the files map below keeps.
            earlier_chain = [row for row in (earlier.get("chain") or [])
                             if isinstance(row, dict)]
            chain_changes = earlier_chain + chain_changes
    receipt["chain"] = chain_changes
    changes.extend(chain_changes)

    # Own files. Only the CEO, each head and General are ever changed.
    # FINAL P1: KEPT_THREE are kept non-head agents inside expected_agents
    # (core_roster ``kept``, kind agent, reason kept by name) -- their
    # bloated IDENTITY files are covered too, under strip-only rules.
    # Operator desk is excluded below by id and by folder, always.
    kept_ids = {row.get("id") for row in (plan.get("kept") or ())
                if isinstance(row, dict) and row.get("kind") == "agent"
                and row.get("reason") == "kept by name"}
    for agent_id in sorted(kinds):
        kind, head, entry = kinds[agent_id]
        if kind not in ("ceo", "head"):
            # FINAL P1 strip-only pass for kept non-head agents (below the
            # head loop's shared-workspace guard); custom/other/desk never.
            if kind != "other" or agent_id not in kept_ids:
                continue
            ws = workspace_of(entry)
            if ws is None or _roster().is_operator_desk(agent_id) \
                    or is_desk_folder(ws):
                continue
            if str(ws) in shared_workspaces_of(live):
                continue
            identity = ws / "IDENTITY.md"
            if not identity.is_file():
                continue
            original = identity.read_bytes()
            text = original.decode("utf-8", "replace")
            if len(text) <= IDENTITY_LIMIT:
                continue
            stripped, _removed = remove_shared_blocks(text, shared)
            stripped = dedupe_marker_blocks(stripped)
            # Fable F2: a hash-verified append tail moves to a reference
            # file beside the agent (no loss) before the shared/archived
            # rules run; unverified tails stay whole.
            _moved_tail = None
            _vhead, _vtail = verified_preserved_tail(stripped)
            if _vtail and len(text) > IDENTITY_LIMIT:
                _moved_tail = move_verified_tail(stripped, ws, stamp)
                if _moved_tail is not None:
                    _body = _vhead.rstrip("\n")
                    stripped = (_body + "\n" if _body else "")
            stripped, _dropped = strip_preserved_tail(
                stripped, shared, archived_block_set(ws))
            if stripped == text:
                continue
            archive, digest = _archive_one(identity, ws, stamp)
            receipt["files"][str(identity)] = {
                "archive": str(archive), "sha256": digest,
                "size_before": len(original), "size_after": len(stripped)}
            if _moved_tail is not None:
                receipt["files"][str(identity)]["preserved_tail"] = str(_moved_tail)
            identity.write_text(stripped, encoding="utf-8")
            if identity.read_bytes() != stripped.encode("utf-8"):
                identity.write_bytes(original)
                raise Failed("write could not be verified: %s" % identity)
            record_rewrite(args.config_path, stamp, identity, original, stripped)
            changes.append({"agent": agent_id, "file": "IDENTITY.md",
                            "action": "shrunk-kept",
                            "size_before": len(text),
                            "size_after": len(stripped),
                            "over_own_text": len(stripped) > IDENTITY_LIMIT,
                            "own_text": len(own_text_of(stripped))})
            continue
        ws = workspace_of(entry)
        if ws is None:
            continue
        dept = department_row(table, head)
        display = ((head or {}).get("name")) or (
            "CEO" if kind == "ceo" else templates.head_display_name(
                (dept or {}).get("label") or agent_id, None))
        workspace_card = role_card(kind, dept, display)

        identity = ws / "IDENTITY.md"
        if not identity.is_file():
            identity.parent.mkdir(parents=True, exist_ok=True)
            identity.write_text(workspace_card, encoding="utf-8")
            receipt["created"].append(str(identity))
            changes.append({"agent": agent_id, "file": "IDENTITY.md", "action": "created",
                            "size_after": len(workspace_card)})
        else:
            original = identity.read_bytes()
            text = original.decode("utf-8", "replace")
            size = size_of(kind, "IDENTITY.md", text)
            stripped, _removed = remove_shared_blocks(text, shared)
            stripped = dedupe_marker_blocks(stripped)
            # Fable item 8 (F2 seam): hash-verified append tail -> reference
            # file beside the agent first (no loss); the shared/archived
            # rule below still governs unverified tails exactly as before.
            _moved_tail = None
            _vhead, _vtail = verified_preserved_tail(stripped)
            if _vtail and len(text) > IDENTITY_LIMIT:
                _moved_tail = move_verified_tail(stripped, ws, stamp)
                if _moved_tail is not None:
                    _body = _vhead.rstrip("\n")
                    stripped = (_body + "\n" if _body else "")
            # FINAL P1: drop an appended older-shared-copy tail (from the
            # first PRESERVED marker) BEFORE the role card is put back, so
            # the card never sits inside the cut span. The whole original
            # is archived below before any write.
            stripped, _dropped = strip_preserved_tail(
                stripped, shared, archived_block_set(ws))
            updated = put_section(stripped, workspace_card)
            # B8 F1: a stale CORE-05 IDENTITY block (pre-H11 library line)
            # keeps a head over 1,200 forever: the role card is the only
            # span this tool refreshed. When still over, swap our own
            # CORE-05 span for a fresh render (client text outside the
            # span untouched; no span = client file, never touched).
            if len(updated) > IDENTITY_LIMIT and dept is not None:
                try:
                    _fresh = templates.render_identity(display, dept, dept_dir=ws)
                    _swap = templates._replace_between(updated, templates.IDENTITY_BLOCK, _fresh)
                except Exception:
                    _swap = None
                if _swap is not None and len(_swap) < len(updated):
                    updated = put_section(_swap, workspace_card)
            own = own_text_of(updated)
            after = len(updated)
            if updated != text:
                archive, digest = _archive_one(identity, ws, stamp)
                receipt["files"][str(identity)] = {"archive": str(archive),
                                                   "sha256": digest,
                                                   "size_before": len(original),
                                                   "size_after": after}
                if _moved_tail is not None:
                    receipt["files"][str(identity)]["preserved_tail"] = str(_moved_tail)
                identity.write_text(updated, encoding="utf-8")
                if identity.read_bytes() != updated.encode("utf-8"):
                    identity.write_bytes(original)
                    raise Failed("write could not be verified: %s" % identity)
                record_rewrite(args.config_path, stamp, identity, original, updated)
                changes.append({"agent": agent_id, "file": "IDENTITY.md", "action": "shrunk",
                                "size_before": size, "size_after": after,
                                "over_own_text": after > IDENTITY_LIMIT,
                                "own_text": len(own)})
            else:
                # Not shrunk: still over, and the own text is what --check reports.
                # The own-text figure is the file minus our own generated card.
                own_now = len(own_text_of(updated))
                changes.append({"agent": agent_id, "file": "IDENTITY.md", "action": "unchanged",
                                "size_after": after,
                                "over_own_text": after > IDENTITY_LIMIT,
                                "own_text": own_now})

        # A head's missing MEMORY.md: the index, never over its limit.
        memory = ws / "MEMORY.md"
        if kind == "head" and not memory.is_file() and dept is not None:
            try:
                rendered = templates.render_memory_index(dept, ws)
            except Exception:                       # noqa: BLE001 - never block on a card
                rendered = None
            if rendered and len(rendered) <= MEMORY_LIMIT:
                memory.write_text(rendered, encoding="utf-8")
                receipt["created"].append(str(memory))
                changes.append({"agent": agent_id, "file": "MEMORY.md", "action": "created",
                                "size_after": len(rendered)})

        # B8 F1: a head SOUL over 1,800 whose overage sits in our own
        # CORE-05 span (stale template text) is healed by swapping only
        # that span for a fresh render; client text outside stays, and a
        # SOUL with no CORE-05 span is never touched.
        if kind == "head" and dept is not None:
            _soul = ws / "SOUL.md"
            if _soul.is_file():
                _stext = _soul.read_text(encoding="utf-8", errors="replace")
                if len(_stext) > HEAD_SOUL_LIMIT:
                    try:
                        _fresh_soul = templates.render_head_soul(display, dept)
                        _sswap = templates._replace_between(_stext, templates.SOUL_BLOCK, _fresh_soul)
                    except Exception:
                        _sswap = None
                    if _sswap is not None and _sswap != _stext and len(_sswap) < len(_stext):
                        _archive_one(_soul, ws, stamp)
                        receipt["files"].setdefault(str(_soul), {})
                        _soul.write_text(_sswap, encoding="utf-8")
                        if _soul.read_text(encoding="utf-8") != _sswap:
                            _soul.write_text(_stext, encoding="utf-8")
                            raise Failed("write could not be verified: %s" % _soul)
                        record_rewrite(args.config_path, stamp, _soul, _stext, _sswap)
                        changes.append({"agent": agent_id, "file": "SOUL.md",
                                        "action": "healed",
                                        "size_before": len(_stext),
                                        "size_after": len(_sswap)})
        # The CEO's SOUL carries the stamped block naming every department and
        # its head (requirement 5). Only our own span changes.
        if kind == "ceo":
            soul = ws / "SOUL.md"
            heads_rows = list(heads.values()) + list(custom.values())
            try:
                before = soul.read_text(encoding="utf-8") if soul.is_file() else None
                outcome = templates.write_ceo_soul(
                    soul,
                    _owner_goals(state),
                    _report_time(state),
                    heads=heads_rows)
            except Exception as exc:                # noqa: BLE001 - reported, never fatal
                changes.append({"agent": agent_id, "file": "SOUL.md", "action": "kept",
                                "why": str(exc)})
            else:
                if outcome != "unchanged":
                    if before is not None:
                        # write_ceo_soul (CORE-05) already left the transformation record
                        receipt["files"].setdefault(str(soul), {}).update(
                            {"size_before": len(before),
                             "size_after": len(soul.read_text(encoding="utf-8"))})
                    changes.append({"agent": agent_id, "file": "SOUL.md",
                                    "action": outcome,
                                    "size_after": len(soul.read_text(encoding="utf-8"))})

    # WS19-a: every registered agent gets its own MEMORY.md and SOUL.md.
    # CREATE ONLY -- an existing file is never read, written or renamed here,
    # and every file created goes in the receipt so --rollback removes it.
    # One workspace shared by several agents is reported, never split.
    shared_ws = shared_workspaces_of(live)
    roster = _roster()
    shipped = roster.shipped_agent_ids(table)
    reported = []
    for real_id, entry in live:
        ws_agent = workspace_of(entry)
        if ws_agent is None:
            reported.append({"agent": real_id, "why": "no workspace registered"})
            continue
        if str(ws_agent) in shared_ws:
            if real_id == shared_ws[str(ws_agent)][0]:
                reported.append({"agent": ", ".join(shared_ws[str(ws_agent)]),
                                 "why": "agents share one workspace: %s (not split)"
                                        % ws_agent})
            continue
        if roster.is_operator_desk(real_id) or is_desk_folder(ws_agent):
            reported.append({"agent": real_id, "why": "operator rescue desk (never touched)"})
            continue
        kind, head, _entry = kinds.get(real_id, ("other", None, entry))
        dept = department_row(table, head) or department_of_shipped(table, real_id)
        display = display_name_of(real_id, plan, head, entry)
        for name in MISSING_OWN:
            target = ws_agent / name
            if target.is_file():
                continue                       # CREATE ONLY: never changed
            text = created_text_for(real_id, name, kind, dept, display, shipped, templates,
                                    workspace=ws_agent)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            if target.read_text(encoding="utf-8") != text:
                raise Failed("created file could not be verified: %s" % target)
            receipt["created"].append(str(target))
            changes.append({"agent": real_id, "file": name, "action": "created",
                            "size_after": len(text)})
    receipt["shared_workspaces"] = reported

    # CEO control: each setting only when missing (requirement 5).
    raw = Path(args.config_path).read_bytes()
    before = load_config_strict(args.config_path)
    expected = json.loads(raw.decode("utf-8"))
    settable = []

    _ceo = ceo_id_of(expected)
    _, main_entry = entry_of(expected, _ceo)
    if main_entry is not None:
        present, _ = _get(main_entry, ("subagents", "allowAgents"))
        if not present:
            container = main_entry.setdefault("subagents", {})
            if isinstance(container, dict):
                container["allowAgents"] = ["*"]
                settable.append({"path": ["agents", "entries", _ceo, "subagents",
                                          "allowAgents"], "before": None, "after": ["*"]})

    present, _ = _get(expected, ("tools", "sessions", "visibility"))
    if not present:
        node = expected.setdefault("tools", {})
        if isinstance(node, dict):
            sessions = node.setdefault("sessions", {})
            if isinstance(sessions, dict):
                sessions["visibility"] = "all"
                settable.append({"path": ["tools", "sessions", "visibility"],
                                 "before": None, "after": "all"})
    present, _ = _get(expected, ("tools", "agentToAgent"))
    if not present:
        node = expected.setdefault("tools", {})
        if isinstance(node, dict):
            node["agentToAgent"] = {"enabled": True, "allow": ["*"]}
            settable.append({"path": ["tools", "agentToAgent"], "before": None,
                             "after": {"enabled": True, "allow": ["*"]}})

    if settable:
        write_settings(args.config_path, raw, expected)
        receipt["settings"] = settable

    # Subagent tools: a head's or General's hard list only (requirement 6).
    config = load_config_strict(args.config_path)
    raw = Path(args.config_path).read_bytes()
    before = json.loads(raw.decode("utf-8"))
    expected = json.loads(raw.decode("utf-8"))
    tool_adds = []
    for agent_id, (kind, head, _entry) in kinds.items():
        if kind != "head":
            continue
        real_id, entry = entry_of(expected, agent_id)
        if entry is None:
            continue
        tools = entry.get("tools")
        allow = tools.get("allow") if isinstance(tools, dict) else None
        if not isinstance(allow, list):
            continue
        missing = [tool for tool in SUBAGENT_TOOLS if tool not in allow]
        if not missing:
            continue
        allow.extend(missing)
        tool_adds.append({"agent": real_id, "added": missing})
    if tool_adds:
        write_settings(args.config_path, raw, expected)

    _sync_convert_digests(moved_snapshot, changes, config)
    receipt["subagents"] = tool_adds
    receipt["changes"] = changes
    receipt["completed"] = True
    receipt["cause"] = CAUSE
    # PR 4218 F1: ONE unconditional stamp before the receipt is written, after
    # every write this run makes. A clean box whose settings are already in
    # place writes no setting and still rewrote own files; the stamp is not a
    # settings branch's business. Writes nothing when this run changed nothing.
    _stamp_receipt_verdict(root, state, changes or chain_changes or tool_adds,
                           receipt=receipt)
    path = receipt_path(root)
    # --rollback must restore the ORIGINAL bytes, so the EARLIEST archive for a
    # file always wins: a later run's entry is kept beside it as later_archive,
    # never in place of it. (The defect this closes, measured on three real
    # IDENTITY files: a second --apply overwrote the receipt and the rollback
    # then restored the twice-shrunk file, not the original.)
    if path.is_file():
        try:
            earlier = json.loads(path.read_text(encoding="utf-8")).get("files") or {}
        except (OSError, ValueError):
            earlier = {}
        for target, old in earlier.items():
            new = receipt["files"].get(target)
            if not isinstance(old, dict):
                continue
            if not isinstance(new, dict):
                receipt["files"][target] = old
                continue
            merged = dict(old)
            merged["size_after"] = new.get("size_after", old.get("size_after"))
            if new.get("archive") and new.get("archive") != old.get("archive"):
                merged["later_archive"] = new.get("archive")
                merged["later_sha256"] = new.get("sha256")
            receipt["files"][target] = merged
    path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps({"mode": "apply", "receipt": str(path), "changes": changes,
                          "settings": settable, "subagents": tool_adds}, indent=2,
                         sort_keys=True))
    else:
        for row in changes:
            extra = ""
            if row.get("over_own_text"):
                extra = "  OVER (own text %d characters)" % row.get("own_text", 0)
            print("%-30s %-12s %-9s %s%s" % (row["agent"], row["file"], row["action"],
                                             row.get("size_after", "-"), extra))
        for row in settable:
            print("ceo control %s -> set" % ".".join(row["path"][-2:]))
        for row in tool_adds:
            print("subagents %-28s +%d tools" % (row["agent"], len(row["added"])))
        print("receipt: %s" % path)
    return _final_counters(args)


def _final_counters(args):
    """Recompute the CORE-FILES line without an exit-1 for applied work."""
    config = load_config_strict(args.config_path)
    state = load_state(args.state)
    plan, heads, custom, table, live = load_roster(config, state)
    root = resolve_root(state, args.root, heads=list(heads), live=live)
    shared_paths = canonical_shared(root, config)
    shared = shared_block_set(shared_paths)
    kinds = classify(config, plan, heads, custom)
    over = missing = 0
    hard_limit = gateway_bootstrap_limit(config)
    over_hard = 0
    for agent_id in sorted(kinds):
        kind, head, entry = kinds[agent_id]
        agent_rows, agent_over, agent_missing = measure_agent(
            agent_id, kind, department_row(table, head), workspace_of(entry), shared)
        over += agent_over
        over_hard += sum(1 for row in agent_rows
                         if row.get("size") is not None and row["size"] > hard_limit)
        missing += agent_missing
    canonical = {name: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                 for name, p in shared_paths.items()}
    not_shared = 0
    for _real, entry in _roster().read_live_roster(config):
        ws = workspace_of(entry)
        if ws is None or _custom_agent_shared_skip(_real, ws, config):
            continue
        for name in SHARED_NAMES:
            path = ws / name
            if not path.is_file() or (canonical.get(name) and
                                      hashlib.sha256(path.read_bytes()).hexdigest() != canonical[name]):
                not_shared += 1
    print("CORE-FILES: over=%d over_hard=%d gateway_limit=%d missing=%d not_shared=%d"
          % (over, over_hard, hard_limit, missing, not_shared))
    payload, over_total = payload_rows(config, _roster().read_live_roster(config))
    for row in payload:
        if row.get("over_total"):
            share = ", ".join("%s %d" % (s["file"], s["chars"])
                              for s in row["breakdown"] if s.get("chars"))
            print("PAYLOAD %-28s %d > total-%d  (per file: %s)"
                  % (row["agent"], row["chars"],
                     gateway_bootstrap_total_limit(config), share))
    print("CORE-FILES: over_total=%d gateway_total_limit=%d"
          % (over_total, gateway_bootstrap_total_limit(config)))
    return 0


def _stamp_receipt_verdict(root, state, changes, receipt=None):
    """Record in THIS run's receipt how the completion verdict must read the box.

    PR 4218 F1: ``core_files.py --apply`` rewrites own files the completion
    digest hashes, and the box's settled verification receipt (and with it the
    closeout) would otherwise go pending on the next resume tick. The verdict's
    digest is versioned, so the fix is not to lower that version: run_apply
    re-derives the SAME digest the completion tool's own
    ``workforce_completion.chain_digest_stamp`` entry point produces, and writes
    it into the receipt. ``workforce_completion.finalize`` then re-stamps the
    verification with a receipt row that names the artifact root exactly as the
    tool left it. Fail-closed: the digest is recomputed against the FINAL bytes
    (a refusal or a mid-run crash leaves no receipt), one call per apply, and
    the stamp is never written from stale evidence.
    """
    if not changes:
        return None
    try:
        verifier = _module("cf_verifier", "workforce_completion.py")
    except Exception:                               # noqa: BLE001 - never fatal
        return None
    state = state if isinstance(state, dict) else {}
    evidence = state.get("buildArtifactVerification") or {}
    if not evidence.get("digest"):
        return None
    # artifact_digest imports its sibling ``department_layout`` by bare name;
    # under ``python3 -I`` that import fails unless this folder is on the path
    # for the call itself (module load alone is not enough). Without it the
    # container test falls back to the marker file and the stamp would hash a
    # different file set than finalize does -- a digest that never matches.
    added = str(HERE) not in sys.path
    if added:
        sys.path.insert(0, str(HERE))
    try:
        root_hint, stamp = verifier.chain_digest_stamp(
            evidence.get("root") or Path(root).parent / "departments")
    finally:
        if added:
            try:
                sys.path.remove(str(HERE))
            except ValueError:
                pass
    if root_hint is None:
        return None
    row = {
        "root": root_hint,
        "artifactDigest": stamp["digest"],
        "digestVersion": stamp["digestVersion"],
        "appliedBy": "core_files.py",
        "appliedAt": datetime.now(timezone.utc).isoformat(),
        "reason": ("core_files.py --apply rewrote own files this build also "
                   "hashes; one same-build receipt row so the settled "
                   "verification survives the tool"),
    }
    if receipt is not None:
        receipt["coreFiles"] = row
    return row


def run_rollback(args):
    config = load_config_strict(args.config_path)
    state = load_state(args.state)
    plan, heads, custom, table, live = load_roster(config, state)
    root = resolve_root(state, args.root, heads=list(heads), live=live)
    if root is None:
        raise Refused("no workspace root: pass --root")
    path = receipt_path(root)
    if not path.is_file():
        raise Refused("no receipt at %s: nothing to roll back" % path)
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused("receipt is unreadable: %s" % exc)

    restored, removed, failed = [], [], []
    for target, row in sorted((receipt.get("files") or {}).items()):
        archive = row.get("archive")
        if not archive or not Path(archive).is_file():
            failed.append({"file": target, "why": "archive missing"})
            continue
        digest = hashlib.sha256(Path(archive).read_bytes()).hexdigest()
        if digest != row.get("sha256"):
            failed.append({"file": target, "why": "archive sha256 does not match the receipt"})
            continue
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(archive, target)
        if hashlib.sha256(Path(target).read_bytes()).hexdigest() != row["sha256"]:
            failed.append({"file": target, "why": "restore could not be verified"})
        else:
            restored.append(target)
    for target in receipt.get("created") or []:
        try:
            Path(target).unlink()
            removed.append(target)
        except FileNotFoundError:
            removed.append(target)
        except OSError as exc:
            failed.append({"file": target, "why": "could not remove: %s" % exc})

    # WS19-b: restore every file a CHAIN archive recorded, verify its sha256.
    # The list is OLDEST LAST, so the last restore for a file wins in the
    # rebuilt map below (a second --apply prepends its rows and carries the
    # first run's forward; the files map needs the same rule as the loop).
    chain_restored, chain_failed = {}, {}
    for row in receipt.get("chain") or ():
        target = row.get("file")
        backup = row.get("backup")
        if not target or not backup or not Path(backup).is_file():
            chain_failed[target or "(no target)"] = {"file": target,
                                                     "why": "chain backup missing"}
            continue
        data = Path(backup).read_bytes()
        if hashlib.sha256(data).hexdigest() != row.get("sha256"):
            chain_failed[target] = {"file": target, "why": "chain backup sha256 differs"}
            continue
        data_written = Path(target).write_bytes(data)
        if (data_written == len(data)
                and hashlib.sha256(Path(target).read_bytes()).hexdigest() == row.get("sha256")):
            chain_restored[target] = backup
        else:
            chain_failed[target] = {"file": target, "why": "chain restore could not be verified"}
    restored.extend(chain_restored.keys())
    failed.extend(chain_failed.values())

    if receipt.get("settings"):
        raw = Path(args.config_path).read_bytes()
        expected = json.loads(raw.decode("utf-8"))
        changed = False
        for row in receipt["settings"]:
            keys = row["path"]
            node = expected
            for key in keys[:-1]:
                if not isinstance(node, dict) or key not in node:
                    node = None
                    break
                node = node[key]
            if isinstance(node, dict) and keys[-1] in node and row.get("before") is None:
                node.pop(keys[-1], None)
                changed = True
        if changed:
            write_settings(args.config_path, raw, expected)

    if failed:
        print(json.dumps({"mode": "rollback", "restored": restored, "removed": removed,
                          "failed": failed}, indent=2, sort_keys=True))
        print("CORE-FILES: over=0 missing=0 not_shared=0")
        raise Failed("rollback could not be verified for %d file(s)" % len(failed))

    if args.json:
        print(json.dumps({"mode": "rollback", "restored": restored,
                          "removed": removed}, indent=2, sort_keys=True))
    else:
        for target in restored:
            print("restored %s" % target)
        for target in removed:
            print("removed  %s (created by the last --apply)" % target)
    return _final_counters(args)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="WS19 CORE-FILES: short own files, CEO control, subagents.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="read-only plan (default)")
    mode.add_argument("--apply", action="store_true", help="make the changes")
    mode.add_argument("--rollback", action="store_true", help="restore from the archive")
    parser.add_argument("--root", help="workspace root (holds the departments tree)")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", dest="config_path", help="openclaw.json path")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    if not args.config_path:
        args.config_path = config_path()
    try:
        if args.rollback:
            return run_rollback(args)
        if args.apply:
            return run_apply(args)
        return run_check(args)
    except Refused as exc:
        print("CORE-FILES: refused reason=%s" % exc, file=sys.stderr)
        print("CORE-FILES: over=0 missing=0 not_shared=0")
        return 2
    except Failed as exc:
        print("CORE-FILES: failed reason=%s" % exc, file=sys.stderr)
        print("CORE-FILES: over=0 missing=0 not_shared=0")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
