#!/usr/bin/env python3
"""CORE-05: the own files, short and strong (requirement 11).

Writes an agent's own files from the plan's templates (Fable 12.2 IDENTITY,
12.3 SOUL) and the department's ``soul`` card (CORE-02): IDENTITY.md (first
line is the roster name), SOUL.md, a new head's MEMORY.md index, and the CEO's
stamped SOUL block (owner goals <=500 characters, authority in five lines, the
morning report duty, the two tools).

Limits (7D.2, plan 12): IDENTITY 1,200; a head's SOUL 1,800; the CEO's SOUL
3,000 not counting its existing CEO rule block; a new head's MEMORY.md 1,500.
Create only if missing; later runs change only text between this module's own
markers, so client text outside them is byte-identical. No block appears in two
files. Fable item 8 (Trevor decision, Dec 12): those limits are warnings for
shipped text -- an over-limit rendered card is written whole into its span and
its overflow bytes are copied beside the file (never cut, never refused)
unless the card alone passes the gateway's real per-file truncation limit
(``agents.defaults.bootstrapMaxChars``, else 20,000), which alone may fail.
The name comes from ``core_roster.head_display_name`` (CORE-04): imported,
never copied.
"""

import hashlib
import importlib.util
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS_JSON = HERE.parent / "department-groups.json"

IDENTITY_LIMIT = 1200
HEAD_SOUL_LIMIT = 1800
CEO_SOUL_LIMIT = 3000
MEMORY_LIMIT = 1500
OWNER_GOALS_LIMIT = 500

# Fable item 8: the only hard size line for shipped text. Upstream gateway
# default per-file bootstrap truncation limit; fleet installs raise it in
# config, but this module renders without a box config, so the conservative
# default is the fail line. Soft-limit overage beside-files (see _overflow).
GATEWAY_BOOTSTRAP_DEFAULT = 20000

BLOCK = "<!-- CORE-05:BEGIN %s -->"
END = "<!-- CORE-05:END %s -->"
IDENTITY_BLOCK, SOUL_BLOCK, MEMORY_BLOCK, CEO_BLOCK = (
    "IDENTITY", "SOUL", "MEMORY", "CEO-SOUL")

# Trevor's existing CEO rule block (decision C9) does not count against the
# CEO's own-file budget.
CEO_RULE_REGION = re.compile(
    r"<!-- CEO_ORCHESTRATOR_RULE_V[\w.]+ -->.*?<!-- END CEO_ORCHESTRATOR_RULE_V[\w.]+ -->",
    re.S)

# Dec 19: every rewrite of an own file leaves a transformation record the ready
# check reads (<OpenClaw root>/state/sop-transformations.json): path, old/new
# whole-file sha, and the sha of the text OUTSIDE machine blocks before and
# after. The check accepts the rewrite only when those two outside shas match.
# Marker families must stay the same as ready-check.py _MOPEN/_MCLOSE.
_MB_OPEN = re.compile(r"<!--[ \t]*(?:(CORE-05|CORE-FILES):BEGIN[ \t]+([A-Za-z0-9_.\-]+)|BEGIN[ \t]+(dept-head-identity)|(CEO_ORCHESTRATOR_RULE_V[\w.]+))[ \t]*-->")
_MB_CLOSE = re.compile(r"<!--[ \t]*(?:(CORE-05|CORE-FILES):END[ \t]+([A-Za-z0-9_.\-]+)|END[ \t]+(dept-head-identity)|END[ \t]+(CEO_ORCHESTRATOR_RULE_V[\w.]+))[ \t]*-->")
_MB_ANY = re.compile(r"<!--.*?-->", re.S)
# The generated "# name" heading owned by a block: the role card's (any line)
# and CORE-05 IDENTITY's (line 1, see _replace_between). Same rule in ready-check.
_GEN_HEADING = re.compile(r"^# [^\n]*\n(?=<!-- CORE-FILES:BEGIN ROLE-CARD -->)|\A# [^\n]*\n(?=<!-- CORE-05:BEGIN IDENTITY -->)", re.M)


def outside_sha(text):
    """sha256 of the text outside balanced machine blocks, whitespace seams
    normalised (same rule as ready-check _norm_outside); an unbalanced or
    unknown marker hashes the whole text."""
    key = lambda m: "%s:%s" % (m.group(1), m.group(2)) if m.group(1) else (m.group(3) or m.group(4))  # noqa: E731
    whole = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    text = _GEN_HEADING.sub("", text)
    toks = sorted([(m.start(), m.end(), "o", key(m)) for m in _MB_OPEN.finditer(text)]
                  + [(m.start(), m.end(), "c", key(m)) for m in _MB_CLOSE.finditer(text)])
    spans, stack = [], []
    for a, b, kind, k in toks:
        if kind == "o":
            stack.append((a, k)); continue
        if not stack or stack[-1][1] != k:
            return whole
        spans.append((stack.pop()[0], b))
    if stack:
        return whole
    for m in _MB_ANY.finditer(text):
        if not re.search(r"\b(?:BEGIN|END)\b", m.group(0)) or any(a <= m.start() < b for a, b in spans):
            continue
        if not (_MB_OPEN.match(m.group(0)) or _MB_CLOSE.match(m.group(0))):
            return whole
    keep, pos = [], 0
    for a, b in spans:
        keep.append(text[pos:a]); pos = b
    keep.append(text[pos:])
    # whitespace seams where a block was added or removed are not client text
    body = re.sub(r"\n{3,}", "\n\n", "".join(keep)).strip()
    return hashlib.sha256(body.encode("utf-8", "surrogatepass")).hexdigest()


def _oc_root_of(path):
    """Nearest ancestor holding openclaw.json (the ready check's root), else None."""
    for parent in Path(path).resolve().parents:
        if (parent / "openclaw.json").is_file():
            return parent
    return None


def record_rewrite(path, before, after, root=None, run_id="", authority="core-05"):
    """Append one transformation row for a file just rewritten (str or bytes).
    No OpenClaw root found: no row, so the ready check still counts the old
    digest as missing (fails safe)."""
    root = Path(root) if root else _oc_root_of(path)
    if root is None:
        return
    b = before if isinstance(before, bytes) else before.encode("utf-8")
    a = after if isinstance(after, bytes) else after.encode("utf-8")
    row = {"sop_id": "%s:%s" % (authority, path), "authority": authority,
           "run_id": run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
           "path": str(path),
           "old_file_sha256": hashlib.sha256(b).hexdigest(), "new_file_sha256": hashlib.sha256(a).hexdigest(),
           "old_outside_sha256": outside_sha(b.decode("utf-8", "replace")),
           "new_outside_sha256": outside_sha(a.decode("utf-8", "replace"))}
    f = root / "state" / "sop-transformations.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["transformations"] = [r for r in (data.get("transformations") or []) if isinstance(r, dict)] + [row]
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(f))


class AgentFileTooLarge(ValueError):
    """A generated file or card is over its limit; the message names the file."""

    def __init__(self, path, size, limit):
        self.path, self.size, self.limit = str(path), size, limit
        super().__init__("%s is %d characters, over its %d limit" % (path, size, limit))

class DuplicateBlock(ValueError):
    """A block would land in two files (the 1,789-character operating-protocol defect)."""

def _roster():
    spec = importlib.util.spec_from_file_location("core05_roster", str(HERE / "core_roster.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def head_display_name(label, given_name=None):
    """CORE-04's one name function, imported (never copied)."""
    return _roster().head_display_name(label, given_name)

def department_table():
    return json.loads(GROUPS_JSON.read_text(encoding="utf-8"))

def library(dept, dept_dir=None):
    """Every specialty folder the box actually has, in one list.

    P4: the generic ``department-groups.json`` union named folders the box
    never had (``accounting`` for finance-legal) and missed real ones
    (``billing``, ``legal-compliance``; every custom department). When
    ``dept_dir`` (the head's own department folder) exists on disk, the
    list is its real child folders: shipped names first in table order,
    then remaining real folders sorted -- custom departments included,
    named by no shipped row. Director (``00-director-of-*``) and
    ``identity-archive`` folders are not library entries. With no
    directory on disk the table union stands, so a fresh build that has
    not laid its folders yet still renders its planned list.
    ``aliases`` in the table maps a real folder to its shipped name
    (``billing`` -> ``billing-finance``); the real folder name wins on
    disk, so the alias is only a fallback key, never printed.
    """
    shipped = []
    for key in ("specialties", "industry", "library_only", "compatibility"):
        for name in dept.get(key) or ():
            if str(name) not in shipped:
                shipped.append(str(name))
    if dept_dir is None:
        return shipped
    root = Path(dept_dir)
    if not root.is_dir():
        return shipped
    try:
        physical = sorted(
            entry.name for entry in root.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")
            and not entry.name.startswith("00-director-of-")
            and entry.name != "identity-archive")
    except OSError:
        return shipped
    if not physical:
        return shipped
    aliases = {}
    try:
        table = department_table()
        if isinstance(table, dict):
            aliases = {str(k): str(v) for k, v in (table.get("aliases") or {}).items()}
    except (OSError, ValueError):
        pass
    present = set(physical)
    names = [name for name in shipped if name in present]
    for alias, shipped_name in aliases.items():
        if shipped_name in present and alias not in names and shipped_name not in names:
            names.append(shipped_name)
    names.extend(name for name in physical if name not in names)
    return names

# ponytail: inline library names capped at 180 chars; overflow names stay
# whole in the head's MEMORY.md index (same library() list, one row each).
# Without the cap the two longest heads stack past IDENTITY_LIMIT once
# core_files appends its role card (marketing-growth 1232, operations-
# delivery 1306 on the Mac). Upgrade path: budget-aware cap if a third
# head ever crosses it.
LIBRARY_INLINE_LIMIT = 180

def _library_line(dept, dept_dir=None):
    """The My-library line: inline names within the cap, overflow in MEMORY.md."""
    names = library(dept, dept_dir)
    if not names:
        return "My library: none yet."
    joined = ", ".join(names)
    if len(joined) <= LIBRARY_INLINE_LIMIT:
        return "My library: %s." % joined
    kept, total = [], 0
    for name in names:
        add = len(name) + (2 if kept else 0)
        if total + add > LIBRARY_INLINE_LIMIT:
            break
        kept.append(name)
        total += add
    return "My library: %s, +%d more in MEMORY.md." % (
        ", ".join(kept), len(names) - len(kept))

def render_identity(display_name, dept, company="the company", dept_dir=None):
    """Fable 12.2: who I am. First line is the roster name."""
    lines = [
        "# %s" % display_name,
        BLOCK % IDENTITY_BLOCK,
        "I lead %s for %s. I report to the CEO. I never message the owner; the CEO does."
        % (str(dept.get("label") or dept.get("id") or "").strip(), company),
        "",
        "I own: %s." % str(dept.get("charter") or "").strip(),
        _library_line(dept, dept_dir),
        "My line: %s." % str(dept.get("boundary") or "").strip(),
        "",
        "I do not: start work that has no task card. Guess when there is no procedure.",
        "Do another department's work; I hand it to the CEO or to General.",
        END % IDENTITY_BLOCK,
    ]
    return "\n".join(lines) + "\n"

def render_head_soul(display_name, dept, owner_goal=None):
    """Fable 12.3: how I work, strengthened by the department's soul card."""
    soul = dept.get("soul") if isinstance(dept.get("soul"), dict) else {}
    lines = [
        BLOCK % SOUL_BLOCK,
        "# %s" % display_name,
        "Why I am here: %s" % str(owner_goal or dept.get("charter") or "").strip(),
        "",
        "For every task:",
        "1. Read the card. It names the specialty, the procedure and the persona.",
        "2. Open that specialty's folder. Pick the role. Read that specialty's MEMORY.md.",
        "3. One piece of work: do it by the role's how-to. Several: one subagent per piece, "
        "up to five at once.",
        "4. Check the result against the procedure.",
        "5. End with the four-line report. Notes go in the specialty's memory file.",
        "",
        "My three standards:",
    ]
    for standard in soul.get("standards") or ():
        if str(standard).strip():
            lines.append("- %s" % str(standard).strip())
    lines.append("My voice: %s" % str(soul.get("voice") or "").strip())
    lines.append(END % SOUL_BLOCK)
    return "\n".join(lines) + "\n"

def render_memory_index(dept, dept_dir):
    """A new head's MEMORY.md: an index, not a copy (13.5)."""
    rows = []
    for name in library(dept, dept_dir):
        path = Path(dept_dir) / name / "MEMORY.md"
        if path.is_file():
            stat = path.stat()
            rows.append("- %s/MEMORY.md - %d characters, changed %s" % (
                name, stat.st_size,
                datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")))
        else:
            rows.append("- %s/MEMORY.md - not written yet" % name)
    lines = [
        BLOCK % MEMORY_BLOCK,
        "# %s - memory index" % str(dept.get("label") or dept.get("id") or "").strip(),
        "Read a specialty's MEMORY.md before working in it. Write new lasting notes there.",
        "",
    ]
    lines.extend(rows or ["- no specialties yet"])
    lines.append(END % MEMORY_BLOCK)
    return "\n".join(lines) + "\n"

def render_ceo_soul_block(owner_goals, report_time="the morning report time",
                          heads=()):
    """The CEO's stamped block: goals, five lines of authority, duty, two tools.

    ``heads`` is the roster (``core_roster.roster()``); when given, the block
    lists the eleven departments and their heads by name, so the CEO sees who
    reports to it (WS19 requirement 5). Absent, the block says how to ask.
    """
    goals = " ".join(str(owner_goals or "").split())
    if len(goals) > OWNER_GOALS_LIMIT:
        raise AgentFileTooLarge("CEO SOUL owner goals", len(goals), OWNER_GOALS_LIMIT)
    lines = [
        BLOCK % CEO_BLOCK,
        "## My company (stamped by the core roll)",
        "",
        "**The owner's goals:** %s" % (goals or "none recorded yet"),
        "",
        "**What I can do:**",
        "1. Give work to any department: mc-route.sh task.",
        "2. Check any work: mc-route.sh existing status.",
        "3. Change or stop any work: mc-route.sh existing update, existing cancel.",
        '4. See and message any agent: tools.sessions.visibility "all", tools.agentToAgent.',
        "5. Hand work to a head with sessions_send and read its answer; I am the only voice to the owner.",
        "",
        "**The morning report:** once a day at %s, never twice in one day." % report_time,
        "**To add a department or name a leader, I use these two tools:** add-department.sh "
        "and core_roster.py --name-set.",
    ]
    rows = [(h.get("department"), h.get("name")) for h in (heads or ()) if isinstance(h, dict)]
    if rows:
        lines.extend(["", "**Every agent reports to me. My eleven departments and their heads:**"])
        for department, name in rows:
            lines.append("- %s: %s" % (department, name))
    lines.append(END % CEO_BLOCK)
    return "\n".join(lines) + "\n"

def ceo_soul_size(text):
    """CEO SOUL characters, not counting the existing CEO rule block (12.1)."""
    return len(CEO_RULE_REGION.sub("", str(text)))

def enforce(text, limit, path):
    """Fail only above the gateway truncation limit; soft limits warn.

    Fable item 8: ``limit`` (1,200/1,800/3,000/1,500) is a warning budget,
    enforced by the caller writing overflow beside the file -- never by
    raising here. A rendered card over ``GATEWAY_BOOTSTRAP_DEFAULT`` would
    be cut unseen by the gateway, so that alone raises, naming the file.
    """
    if len(text) > GATEWAY_BOOTSTRAP_DEFAULT:
        raise AgentFileTooLarge(path, len(text), GATEWAY_BOOTSTRAP_DEFAULT)
    return text


def _overflow(path, rendered, limit, span=None):
    """Shipped overflow bytes into a file beside the target; never cuts.

    ponytail: the beside copy is the whole rendered card (the part after the
    soft limit, verbatim) at ``<stem>.overflow.md`` next to the target, with
    a header naming the soft limit. ``span`` is unused: shipped spans are
    regenerated whole each run, so the rendered card IS the overflow source;
    client text outside spans never passes through here. Returns the beside
    path, or None at/under the soft limit. Idempotent: same bytes, same file.
    """
    if len(rendered) <= limit:
        return None
    path = Path(path)
    beside = path.with_name(path.stem + ".overflow.md")
    body = ("<!-- FABLE-F8 OVERFLOW: %s rendered %d chars over soft limit %d; "
            "full rendered card, nothing cut -->\n%s"
            % (path.name, len(rendered), limit, rendered))
    if not beside.is_file() or beside.read_text(encoding="utf-8") != body:
        beside.parent.mkdir(parents=True, exist_ok=True)
        beside.write_text(body, encoding="utf-8")
    return beside

def first_line(text):
    """The first line that is neither blank nor one of our markers."""
    for line in str(text).splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("<!-- CORE-05:"):
            return stripped
    return ""

def identity_first_line_is_name(text, display_name):
    return first_line(text) == "# %s" % display_name

def shared_text(rendered_pair):
    """Long lines that appear in two generated files (the protocol-in-both defect)."""
    seen, dupes = {}, []
    for path, text in rendered_pair:
        for line in str(text).splitlines():
            stripped = line.strip()
            if len(stripped) <= 60 or stripped.startswith("<!-- CORE-05:"):
                continue
            if stripped in seen and seen[stripped] != str(path):
                dupes.append("%s also in %s" % (seen[stripped], path))
            seen.setdefault(stripped, str(path))
    return dupes

def _replace_between(text, block, rendered):
    """Swap only our span; every byte outside it stays put.

    IDENTITY's span starts at line 1 (its ``# name`` heading) so a rename
    refreshes the name with it.
    """
    begin, end = BLOCK % block, END % block
    start, stop_ = text.find(begin), text.find(end)
    if start < 0 or stop_ < start:
        return None
    rendered = rendered.strip()
    if block == IDENTITY_BLOCK and text.startswith("# "):
        # Dec 19: only a lone "# name" line directly above the marker is ours;
        # client text between line 1 and the marker is carried over, never cut
        # (the file keeps its own first line, the card goes in without its heading).
        if re.fullmatch(r"# [^\n]*\n", text[:start]):
            start = 0
        else:
            rendered = re.sub(r"\A# [^\n]*\n", "", rendered)
    return text[:start] + rendered + text[stop_ + len(end):]


def apply(path, block, rendered, limit):
    """Create if missing; otherwise change only text between our own markers.

    Returns ``created``, ``updated``, ``unchanged``, or ``kept`` for an existing
    file with no markers of ours -- the client's, never touched.
    """
    path = Path(path)
    enforce(rendered, limit, path)
    _overflow(path, rendered, limit)
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return "created"
    current = path.read_text(encoding="utf-8")
    replaced = _replace_between(current, block, rendered)
    if replaced is None:
        return "kept"
    if replaced == current:
        return "unchanged"
    path.write_text(replaced, encoding="utf-8")
    record_rewrite(path, current, replaced)
    return "updated"

def head_files(dept, dept_dir, display_name, owner_goal=None):
    """(path, block, rendered, limit) for a head's IDENTITY, SOUL and MEMORY index."""
    dept_dir = Path(dept_dir)
    return [
        (dept_dir / "IDENTITY.md", IDENTITY_BLOCK,
         render_identity(display_name, dept, dept_dir=dept_dir), IDENTITY_LIMIT),
        (dept_dir / "SOUL.md", SOUL_BLOCK,
         render_head_soul(display_name, dept, owner_goal), HEAD_SOUL_LIMIT),
        (dept_dir / "MEMORY.md", MEMORY_BLOCK,
         render_memory_index(dept, dept_dir), MEMORY_LIMIT),
    ]

def write_head_files(dept, dept_dir, display_name, owner_goal=None):
    """Write a head's own files; one status word per file."""
    plan = head_files(dept, dept_dir, display_name, owner_goal)
    for path, block, rendered, limit in plan:
        enforce(rendered, limit, path)
        _overflow(path, rendered, limit)
        if block == IDENTITY_BLOCK and not identity_first_line_is_name(rendered, display_name):
            raise ValueError("%s first line is not the roster name %r" % (path, display_name))
    dupes = shared_text([(path.name, rendered) for path, _, rendered, _ in plan])
    if dupes:
        raise DuplicateBlock("same block in two files: %s" % "; ".join(dupes))
    return {str(path): apply(path, block, rendered, limit)
            for path, block, rendered, limit in plan}

def write_ceo_soul(soul_path, owner_goals, report_time="the morning report time", heads=()):
    """Stamp the CEO's block at the end of SOUL.md; nothing else in it changes."""
    rendered = render_ceo_soul_block(owner_goals, report_time, heads)
    soul_path = Path(soul_path)
    if not soul_path.is_file():
        soul_path.parent.mkdir(parents=True, exist_ok=True)
        enforce(rendered, CEO_SOUL_LIMIT, soul_path)
        soul_path.write_text(rendered, encoding="utf-8")
        return "created"
    current = soul_path.read_text(encoding="utf-8")
    merged = _replace_between(current, CEO_BLOCK, rendered)
    if merged is None:
        merged = current.rstrip("\n") + "\n\n" + rendered
    # Only the generated block is budgeted. Text the client already had is
    # never the reason the block is missing (order A8: "the CEO block was never
    # written" -- on a box whose own SOUL already runs past the limit, the old
    # max(limit, current) test refused every stamp, so the two owner tools were
    # never named). A SOUL already over its limit is reported with its own-text
    # size by core_files.py, exactly as an over-limit IDENTITY is; it is not
    # refused here and never cut.
    enforce(rendered, CEO_SOUL_LIMIT, soul_path)
    if merged == current:
        return "unchanged"
    soul_path.write_text(merged, encoding="utf-8")
    record_rewrite(soul_path, current, merged)
    return "updated"
