#!/usr/bin/env python3
"""repair-placeholder-sops.py -- remove installer placeholder how-to.md files from an EXISTING box.

Before v25.4.0 the Skill 23 installer silently wrote "[PENDING -- FILL FROM LIBRARY]"
stub how-to.md files (and, since v25.4.0, a ROUTED notice when no library template
matched). A role with a placeholder has no executable playbook. This script walks the
box's departments tree and, for every role how-to.md that is pure installer
boilerplate:

  1. FILL from the role library when a template exists (same matcher, token fill and
     3072-byte substance floor as fill-pending-howtos.py). If the role has an open
     SOP-NEEDED.json record it is marked "authored".
  2. Otherwise HAND OFF to authoring: the stub becomes the standard ROUTED notice and
     the role gets an open record in <company>/SOP-NEEDED.json. Then run
     author-missing-sops.py --apply, which authors the SOP with the BOX'S OWN default
     model. This script never calls a model and never picks one.
  3. DELETE aggregate department-level stubs: a stub how-to.md sitting directly in a
     department folder or in a non-role container folder (sops/, scripts/, ...). Those
     belong to no role and nothing reads them. ONLY when the file is byte-for-byte what the
     installer's own writer produces (installer_stub_tokens); any other placeholder file there
     is left untouched and reported as "needs manual review".
  3b. INSTALLER LEFTOVERS: old installers also augmented folders that are not roles (a director's own
     SOP/ folder, a sops/ or roles/ container at any depth, intake/, the runtime's media/ staging folder).
     A stub how-to.md there is deleted only when its RAW BYTES (read_bytes, no decode, no newline translation) equal what the installer itself wrote (the
     installer's writer is run again with the values read from the file; in a folder named exactly
     master-orchestrator only the CEO persona wording is tried, in every other folder only the standard and
     legacy wordings), together with the role scaffold beside it that is byte-for-byte installer output
     (IDENTITY.md, SOUL.md, MEMORY.md, HEARTBEAT.md, the SOP/00-INDEX.md of the installer-made nested SOP/).
     A stub how-to.md that differs by one byte (a stub header over real text) is left byte-identical and reported
     as "needs manual review". A scaffold file that differs by one byte (one someone added to) is left
     byte-identical, logged "KEEP", counted in scaffold_files_kept AND in needs_manual_review (once per file), so the run
     exits 3. Every open SOP-NEEDED.json record that resolves to a deleted how-to.md or to its folder, and no other, is
     withdrawn (a dry run: WOULD WITHDRAW), matched by RESOLVED REAL PATH on both sides, whatever path string the
     record was stored under (a top-level link path or the real path), in the leftover pass and for a deleted aggregate
     stub in the main loop. A stored absolute path is never rebased onto this tree when it exists or lies in another
     departments tree that exists (that tree's record stays); only a path from a box that is gone is rebased. After every run a final check
     fails loudly (exit 3, "ERROR orphan SOP-NEEDED record", counted as orphan_records) if any open record's
     how_to_path (resolved) no longer exists. A 0-byte SOP/00-INDEX.md is rebuilt (never removed) from the SOP
     files beside it with regenerate-sop-index.py's table; with none it says the folder has no SOPs yet.
  4. CONTAINERS OF ROLE DOCUMENTS: a folder named roles--from-<old-department> (what an old
     department merge left behind) is treated exactly like roles/: a folder of flat role
     documents (<role>.md) beside the old department's scaffold files, never a role folder of
     its own. Nothing is moved, hidden, archived or retired. Each role document inside is
     checked for placeholder text and the 3072-byte floor; one that fails is given the real
     content of the same-named library template. The old text is never lost: when it is not
     already the start of the template it is kept in full under a "kept from the original"
     heading. A stub how-to.md directly inside such a folder is deleted only when byte-verified as the installer's own.

  5. DEVILS-ADVOCATE: a devils-advocate/ folder is not a role (the installer, verify-wiring.sh and
     the library gate all agree), so it never gets a role-style repair. The rule is: NO BYTE OF THE
     ORIGINAL FILE IS EVER LOST. The original is handled as raw bytes (CRLF, lone CR and invalid
     UTF-8 are preserved exactly); the 3072-byte floor is measured on the on-disk byte length.
     EXACT RULE: a file at or above 3072 bytes on disk is left byte-identical and counted as "needs
     manual review", whatever its title says (a ROUTED title included). Below 3072 bytes a file is
     filled UNLESS it is "a placeholder signature AND more than 3 residual lines (lines that are not
     known installer boilerplate)"; that combination is likewise left byte-identical and reviewed.
     Every other sub-floor file (pure stub, ROUTED notice, thin text with or without a signature) is
     filled from the library devils-advocate template when the library ships one for the department
     (28 do), and its whole original, header included, is appended byte-for-byte under
     "## Kept from the original file (verbatim)". No template for the department: untouched.
     Role how-to.md behaviour is unchanged.

WHICH TREE: with no --departments-dir the repair works on the SAME tree the health gate checks,
decided by the one shared rule in scripts/health/departments_tree.py (the updater front door
runs this script with no arguments). Only if that file cannot be found does it fall back to the
older detect_platform company_dir/departments, and it says so on a line of its own.

Safety, exactly what is deleted, rewritten and reported:
  DELETED: only files that are byte-for-byte what the installer wrote, in folders that are not roles: the stub
    how-to.md (steps 3, 3b and 4), and beside a deleted stub in a step 3b folder its IDENTITY.md, SOUL.md,
    MEMORY.md, HEARTBEAT.md and SOP/00-INDEX.md, then that SOP/ folder when it is left empty. Each file is
    re-verified byte for byte right before it is deleted. Before any how-to.md deletion a byte copy is kept beside it under .retired-howto/ (F5A); a failed copy aborts that delete. Nothing else is ever deleted or moved.
  REWRITTEN: a role how-to.md filled from the library (step 1) or handed off as a ROUTED notice (step 2; never when
    it holds text that is not the installer's, see below); a thin role document or devils-advocate how-to.md
    (steps 4 and 5); a 0-byte SOP/00-INDEX.md (rebuilt); <company>/SOP-NEEDED.json (records opened, marked authored
    or withdrawn).
  REPORTED and left byte-identical ("needs manual review", exit 3): any placeholder how-to.md that is not
    provably the installer's, a HAND OFF candidate that holds client text (a line added or changed, a persona
    section that is not an installer wording, a ROUTED notice with added text), and any scaffold file that is not
    the installer's bytes.
A ROLE how-to.md is touched only when it is content-verified as boilerplate (stub
signature in its title line, under the 3072-byte substance floor, no real body text);
devils-advocate files follow step 5 instead.
A role file that merely mentions a signature, or has real content under a stub header, is
reported as "needs manual review" and left alone; a devils-advocate file is never shortened (step 5). Symlinked how-to.md files are never
touched. No heuristic delete at any depth; openclaw.json is never read or written. Idempotent: a second run changes nothing.

Usage:
  repair-placeholder-sops.py [--departments-dir DIR] [--dept SLUG ...]
                             [--sop-needed PATH] [--dry-run] [--json]
Default applies the repair; --dry-run reports what would change and writes nothing
(--apply is accepted as the explicit form of the default).

EXIT CODES: 0 = no placeholder left; 3 = roles still need authoring (run
author-missing-sops.py --apply), need manual review, a write failed, or an open SOP-NEEDED record points at a file that no longer exists; 2 = departments dir not found.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

S23 = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(S23))
import create_role_workspaces as crw  # noqa: E402

_spec = importlib.util.spec_from_file_location("fill_pending_howtos", S23 / "fill-pending-howtos.py")
fpm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fpm)

TAG = "[repair-placeholder-sops]"
CUTOFF, LIBRARY_CUTOFF = 0.6, 0.85  # same matcher floors fill-pending-howtos.py ships
# Both signatures every stub writer ever emitted (dash-free tail shared by all PENDING
# headers) -- the same two verify-wiring.sh STUB_MARKERS test.
GATE_SIG = re.compile(  # the library gate's own signatures (scripts/health/library-gate-check.sh SIG)
    r"PENDING\W{0,4}FILL FROM LIBRARY|how-to\.md \(stub\)|to be personalized based on research"
    r"|\[\s*step\s+\d+\s*[-\u2013\u2014]\s*to be personalized|\[ROUTED\W{1,6}WORK HANDLED BY GENERAL-TASK\]",
    re.IGNORECASE)
STUB_SIG = re.compile(r"FILL FROM LIBRARY|how-to\.md \(stub\)")
# Folders that hold no role: a stub how-to.md directly inside one is an aggregate stub.
CONTAINERS = {"_archive", "_index", "_compliance_audit", "_pending_rewrite", "_stage1_drafts",
              "sops", "scripts", "roles", "_drafts", "artifacts", "templates", "assets", "intake",
              "runs", "fish-audio", "release-matrix", "contract"}
NOT_ROLES = {"memory", "devils-advocate"}  # never roles; their how-to.md is library content
CARRY_STORE_NAMES = {"r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"}  # Z10 D1: retired-memory store, never a department
CEO_DEPTS = {"ai-ceo", "master-orchestrator"}
# Stub sections / lines that are boilerplate by construction (see the four legacy writers).
BOILER_SECTIONS = ("persona governance override", "sops (read-first)", "what this role does")
BOILER_LINE = re.compile(r"^(#|>|\(|\*\*(Department|Company|Industry|Status|Generated|Staffing|"
                         r"Owner request):\*\*|\d+\.\s+(Read|Check|Consult)\b)")
DEFAULT_DESC = re.compile(r"^\(.*\)$|^Owner-requested specialist in the .*Materialized as a build decision",
                          re.S)



def _archive_howto_copy(how_to):
    """F5A: keep a byte copy beside the deletion so no generated stub vanishes.

    Dec 12: 11 generated how-to.md stubs were removed with no copy (content
    survived only in DB rows). Copy to <folder>/.retired-howto/<name>.<stamp>.md
    BEFORE unlink. Returns the copy path, or None on failure (caller must
    still delete only after a copy exists -- a failed copy aborts the delete
    and is left for manual review, never a silent loss)."""
    try:
        raw = how_to.read_bytes()
    except OSError:
        return None
    dest_dir = how_to.parent / ".retired-howto"
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = dest_dir / (how_to.name + "." + stamp + ".md.bak")
        n = 0
        while dest.exists():
            n += 1
            dest = dest_dir / (how_to.name + "." + stamp + "." + str(n) + ".md.bak")
        dest.write_bytes(raw)
        return dest
    except OSError:
        return None

def log(msg):
    print(f"{TAG} {msg}")


def _shared_tree_rule():
    """The module holding the ONE departments-tree rule (scripts/health/departments_tree.py), or None.
    Repo layout: <repo>/scripts/health; installed layout: <root>/scripts/health (the updater's _OC_SCRIPTS_DEST),
    with this skill at <root>/skills/23-ai-workforce-blueprint, so S23 is <root>/skills/23-.../scripts and
    <root> is S23.parent.parent.parent; $OPENCLAW_ROOT and /data/.openclaw are also tried."""
    env_root = (os.environ.get("OPENCLAW_ROOT") or "").strip()
    bases = [S23.parent, S23.parent.parent, S23.parent.parent.parent]  # <skill>, <root>/skills, <root>
    if env_root:
        bases.append(Path(env_root))
    if Path("/data/.openclaw").is_dir():
        bases.append(Path("/data/.openclaw"))
    for base in bases:
        cand = base / "scripts" / "health" / "departments_tree.py"
        if cand.is_file():
            try:
                spec = importlib.util.spec_from_file_location("departments_tree", cand)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:  # a broken copy must not stop the repair; the fallback is announced
                return None
    return None


def default_tree():
    """(departments dir or None, manifest dir or None, source) when no --departments-dir is given.
    The same tree the library gate checks; the old detect_platform default only as an announced fallback."""
    rule = _shared_tree_rule()
    if rule is not None:
        found = rule.resolve()
        company = None
        try:
            from detect_platform import get_openclaw_paths  # noqa: E402
            company = get_openclaw_paths().get("company_dir")
        except (Exception, SystemExit):
            pass
        # SOP-NEEDED.json stays where author-missing-sops.py reads it (the company folder)
        return found["departments_dir"], (Path(company) if company else None), f"gate rule ({found['source']})"
    log("WARNING: scripts/health/departments_tree.py not found; falling back to detect_platform's "
        "company_dir/departments, which may NOT be the tree the health gate checks")
    return fpm.default_departments_dir(), None, "detect_platform fallback"


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def write_atomic(path, text):
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_atomic_bytes(path, data):
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# --- classification ----------------------------------------------------------

def residual_list(text):
    """The body lines that are NOT known installer boilerplate."""
    skip, out = False, []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            skip = any(k in s.lower() for k in BOILER_SECTIONS)
            continue
        if skip or not s or BOILER_LINE.match(s):
            continue
        out.append(s)
    return out


def residual_lines(text):
    """Count body lines that are NOT known installer boilerplate."""
    return len(residual_list(text))


def _persona_section(text):
    """The body of the '## ... Persona Governance Override' section, whitespace-normalised ('' when absent)."""
    m = re.search(r"^#+[^\n]*persona governance override[^\n]*\n(.*?)(?=^#|\Z)", text, re.I | re.M | re.S)
    return " ".join(m.group(1).split()) if m else ""


def handoff_may_rewrite(raw, role_dir, ddir):
    """True only when HAND OFF may rewrite this how-to.md without losing client text: its raw bytes are exactly an
    installer stub (installer_stub_tokens), or it is byte for byte the legacy PENDING stub the installer wrote
    (_legacy_pending_stub with one of the installer's own persona wordings; only the role, department and
    stamp are free). A line added, changed or removed anywhere, a persona section that is not an installer
    wording, and a routed notice with added text are all left byte-identical and reported."""
    if raw is None:
        return False
    if installer_stub_tokens(raw, role_dir, ddir) is not None:
        return True
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    m = _PENDING_TITLE.match(text)
    dept, generated = _field(text, "Department"), _field(text, "Generated")
    roles, depts = _installer_names(role_dir, ddir)
    # the Generated stamp, the role and the department fed back into the writer must be values the installer
    # itself could have produced, or the match below would accept client words sitting in those fields
    if m and dept is not None and generated is not None and _installer_timestamp(generated) \
            and m.group(1) in roles and dept in depts and any(
            _legacy_pending_stub(m.group(1), dept, generated, d).encode("utf-8") == raw
            for d in (crw.STANDARD_DEFERRAL, _LEGACY_STANDARD_DEFERRAL, crw.CEO_DEFERRAL)):
        return True
    return _only_installer_lines(text, depts)


def _persona_lines():
    out = set()
    for w in (crw.STANDARD_DEFERRAL, _LEGACY_STANDARD_DEFERRAL, crw.CEO_DEFERRAL, "Defer to the governing persona."):
        out.update(x.strip() for x in w.splitlines() if x.strip())
    return out


# Every line the installer's older stub writers (the PENDING stubs, the owner-requested role stub, the
# add-role stub) put in a how-to.md, apart from the title, the role, department, stamp and owner-request lines.
_STATIC_LINES = set()
_STATIC_LINES.update({
    "**Status:** PENDING — no pre-written library doc matched this role.",
    "**Status:** PENDING - no role-library template matched this role.",
    "**Status:** PENDING - owner-requested custom role.",
    "**Status:** PENDING — fill this file with the role's SOPs before assigning work.",
    "## 3-19. Pending fill — read the one-shot instruction.",
    "## 3-19. Pending fill — read the one-shot instruction at the top of this file.",
    "## What This Role Does", "## Quick-start", "## Responsibilities",
    "1. Read IDENTITY.md to understand who this role is.",
    "2. Read SOUL.md to understand the mission and values.",
    "(Fill from role-library template or write from interview)",
})
_STUB_TITLE_LINE = re.compile(r"^# (.+?) (?:\u2014|-) how-to\.md(?: \(stub\))?  \[PENDING (?:\u2014|-) "
                              r"(?:OWNER-REQUESTED CUSTOM ROLE (?:\u2014|-) )?FILL FROM LIBRARY\]$")


def _only_installer_lines(text, depts):
    """True when every non-blank line of a PENDING stub is a line the installer's stub writers wrote, so that a
    HAND OFF cannot lose any client text: the title, '<role> in <department>.', the Department, Generated and
    Owner request fields (the owner description is carried into the SOP-NEEDED record) and the allowed lines, compared whole and exactly. A line added or changed anywhere makes this False."""
    lines = text.splitlines()
    first = next((l for l in lines if l.strip()), "")
    m = _STUB_TITLE_LINE.match(first)
    if not m:
        return False
    role, dept = m.group(1), _field(text, "Department")
    owner = _field(text, "Owner request")
    # at most one Department line, exactly '**Department:** <name>' with a name the installer derives from the
    # folders; any other Department line (extra, edited, with text added) is client text and makes this False
    dept_lines = [l for l in lines if l.lstrip().startswith("**Department:**")]
    if len(dept_lines) > 1 or (dept_lines and not (dept in depts and dept_lines[0] == f"**Department:** {dept}")):
        return False
    allowed = set(_STATIC_LINES) | _persona_lines()
    for d in (crw.STANDARD_DEFERRAL, _LEGACY_STANDARD_DEFERRAL, crw.CEO_DEFERRAL):
        allowed.update(x.strip() for x in _legacy_pending_stub(role, dept or "", "", d).splitlines() if x.strip())
    in_what = False
    for line in lines[lines.index(first) + 1:]:
        s = line.strip()
        if s.startswith("#"):
            in_what = s == "## What This Role Does"
        if not s or s in allowed:
            continue
        if s.startswith("**Department:**"):
            continue   # already vetted above: exactly one, exactly the installer's wording
        if (s.startswith("**Generated:**") and _installer_timestamp(s[14:].strip())):
            continue
        if dept and s == f"{role} in {dept}." or (s.startswith("**Owner request:**") and owner):
            continue
        if in_what and owner and s == owner.strip():
            continue
        return False
    return True


def classify(text):
    """'stub' | 'routed' | 'review' | None (real content, not ours to touch)."""
    title = next((l for l in text.splitlines() if l.startswith("#")), "")
    if fpm.ROUTED_MARKER in title:
        return "routed"
    if STUB_SIG.search(title):
        # ponytail: content verify = signature in the title + under the substance floor +
        # <=3 non-boilerplate body lines. Upgrade to a full line diff against the four
        # legacy templates if hand-edited stubs show up in the field.
        pure = len(text.encode("utf-8")) < fpm.MIN_BYTES and residual_lines(text) <= 3
        return "stub" if pure else "review"
    return None  # signature only in body prose (authored docs discuss it): real content


def owner_description(text):
    """Owner-supplied role description inside a stub -- real content we must not lose."""
    parts = []
    m = re.search(r"^\*\*Owner request:\*\*\s*(.+)$", text, re.M)
    if m:
        parts.append(m.group(1).strip())
    m = re.search(r"^## What This Role Does\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if m:
        parts.append(m.group(1).strip())
    return "\n\n".join(dict.fromkeys(p for p in parts if p and not DEFAULT_DESC.match(p)))


# --- SOP-NEEDED.json ---------------------------------------------------------

class Manifest:
    def __init__(self, path):
        self.path, self.dirty = Path(path), False
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data.get("records"), list):
                raise ValueError("no records list")
        except (OSError, ValueError):
            self.data = {"records": []}
        self.records = self.data["records"]
        self.would_withdraw = set()   # ids a dry run names as WOULD WITHDRAW (nothing is removed)

    def find(self, role_dir, title, dept):
        for r in self.records:
            if r.get("role_folder") == str(role_dir) or (
                    r.get("role", "").lower() == title.lower() and r.get("department") == dept):
                return r
        return None

    def next_id(self):
        nums = [int(m.group(1)) for r in self.records
                if (m := re.fullmatch(r"sop-needed-(\d+)", str(r.get("id", ""))))]
        return f"sop-needed-{max(nums, default=0) + 1:04d}"

    def open_record(self, role_dir, how_to, title, dept, desc):
        """Existing record reopened, or a new open one; returns the record."""
        rec = self.find(role_dir, title, dept)
        if rec is None:
            rec = {"id": self.next_id(), "role": title, "department": dept,
                   "role_folder": str(role_dir), "how_to_path": str(how_to),
                   "reason": "placeholder how-to.md found on an existing box; no role-library template",
                   "routed_to": crw.GENERAL_TASK_DEPT_SLUG, "status": crw.SOP_NEEDED_ROUTED,
                   "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "role_description": desc}
            self.records.append(rec)
            self.dirty = True
        elif rec.get("status") == crw.SOP_NEEDED_AUTHORED:  # claimed authored, file says otherwise
            rec["status"] = crw.SOP_NEEDED_ROUTED
            rec.pop("authored_at", None)
            self.dirty = True
        return rec

    def mark_authored(self, role_dir, title, dept):
        rec = self.find(role_dir, title, dept)
        if rec and rec.get("status") != crw.SOP_NEEDED_AUTHORED:
            rec.update(status=crw.SOP_NEEDED_AUTHORED, authored_via="repair-placeholder-sops",
                       authored_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            self.dirty = True

    def orphans(self, ddir):
        """Open records whose how_to_path (resolved, any path string it was stored under) no longer exists.
        A record a dry run would withdraw is not counted: the dry run reports what the real run leaves."""
        out = []
        for r in self.records:
            if r.get("status") == crw.SOP_NEEDED_AUTHORED or r.get("id") in self.would_withdraw:
                continue
            value = r.get("how_to_path")
            if not isinstance(value, str) or not value:
                continue
            if not any(c.exists() for c in _record_real_paths(ddir, value)):
                out.append(r)
        return out

    def save(self):
        if not self.dirty:
            return
        self.data["open_count"] = sum(1 for r in self.records if r.get("status") != crw.SOP_NEEDED_AUTHORED)
        self.data["record_count"] = len(self.records)
        self.data.setdefault("generator", "repair-placeholder-sops.py")
        self.data["generated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.path, json.dumps(self.data, indent=2))


# --- the repair --------------------------------------------------------------

def library_fill(dept_dir, title, desc, role_dir=None, exact_only=False):
    """(text, why) from the nearest library template (only an exact one when exact_only), or (None, reason)."""
    doc, entry, how = fpm.nearest_template(title, dept_dir.name, CUTOFF, LIBRARY_CUTOFF,
                                           slug_hint=role_dir.name if role_dir else None, exact_only=exact_only)
    if not doc:
        return None, how
    dept_name = dept_dir.name.replace("-", " ").title()
    is_ceo = dept_dir.name.lower() in CEO_DEPTS
    filled = crw.fill_tokens(doc.read_text(encoding="utf-8"), title, dept_name, is_ceo, role_entry=entry)
    if len(filled.encode("utf-8")) < fpm.MIN_BYTES:
        return None, f"template {entry['dept']}/{entry['slug']} fills below {fpm.MIN_BYTES}B"
    header = (f"<!-- workforce-provenance: source=role-library role-slug={entry.get('slug', '?')} "
              f"dept={entry.get('dept', '?')} content_sha={entry.get('content_sha', 'sha256:UNKNOWN')} "
              f"content_version={entry.get('content_version', '?')} "
              f"instantiated={datetime.now(timezone.utc).strftime('%Y-%m-%d')} "
              f"generator=repair-placeholder-sops.py match={how} -->\n")
    keep = f"\n## Role description (kept from the original placeholder)\n\n{desc}\n" if desc else ""
    return header + filled + keep, f"{how}: {entry['dept']}/{entry['slug']}"


ROLES_FROM = re.compile(r"^roles--from-.+", re.IGNORECASE)
DEVILS_ADVOCATE = "devils-advocate"


def is_container(name):
    """A folder that holds no role of its own: a named container or a roles--from-* merge folder."""
    return name.lower() in CONTAINERS or bool(ROLES_FROM.match(name))


def iter_candidates(ddir, depts):
    """(dept_dir, kind, how_to_path); kind is 'role' or 'aggregate'."""
    for dept in sorted(p for p in ddir.iterdir() if p.is_dir() and not p.name.startswith(".")
                       and ".bak" not in p.name and p.name.lower() not in CARRY_STORE_NAMES):
        if depts and dept.name not in depts:
            continue
        if dept.is_symlink() and ROLE_PREFIX.match(dept.resolve().name) and dept.resolve().parent != ddir.resolve():
            continue   # a top-level link to a director's / role's own folder (00-director-of-<dept>): a role, not a department; its how-to.md is the role's working document
        yield dept, "aggregate", dept / "how-to.md"
        for sub in sorted(p for p in dept.iterdir() if p.is_dir() and not p.name.startswith(".")
                          and ".bak" not in p.name and p.name.lower() not in NOT_ROLES
                          and p.name.lower() not in CARRY_STORE_NAMES):
            yield dept, ("aggregate" if is_container(sub.name) or is_runtime_media_dir(sub) or is_own_sop_folder(sub) else "role"), sub / "how-to.md"


SCAFFOLD = {"AGENTS.md", "TOOLS.md", "USER.md", "IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md",
            "DREAMS.md", "ROSTER.md", "how-to.md"}


def iter_role_documents(ddir, depts):
    """(department, roles--from-* folder, role document) for every flat role document, in the flat
    layout (one level inside a department) and the container layout (two levels inside)."""
    def visible_dirs(parent):
        return sorted(p for p in parent.iterdir() if p.is_dir() and not p.is_symlink()
                      and not p.name.startswith(".") and ".bak" not in p.name
                      and p.name.lower() not in CARRY_STORE_NAMES)
    folders = []
    for dept in visible_dirs(ddir):
        if depts and dept.name not in depts:
            continue
        for sub in visible_dirs(dept):
            if ROLES_FROM.match(sub.name):
                folders.append((dept, sub))
            else:
                folders += [(sub, leaf) for leaf in visible_dirs(sub) if ROLES_FROM.match(leaf.name)]
    for dept, folder in folders:
        for f in sorted(folder.glob("*.md")):
            if f.is_file() and not f.is_symlink() and f.name not in SCAFFOLD:
                yield dept, folder, f


def role_doc_problem(path):
    """Why a role document is not real content (same tests as library-gate-check.sh), or None."""
    size = path.stat().st_size
    head = path.read_bytes()[:600].decode("utf-8", "ignore")
    if size == 0 or not head.strip():
        return "empty"
    if GATE_SIG.search(head):
        return "placeholder text"
    if size < fpm.MIN_BYTES:
        return f"thin ({size} bytes)"
    return None


def library_doc_for(stem, dept_name):
    """The role-library template whose slug is this document's name, or None."""
    skill_dir = crw._resolve_skill_dir()
    hits = [e for by_key in crw._build_library_index(skill_dir).values() for e in by_key.values()
            if e.get("slug") == stem]
    hits.sort(key=lambda e: crw.normalize_dept(e.get("dept", "")) != crw.normalize_dept(dept_name))
    for e in hits:
        doc = skill_dir / e.get("path", "")
        if not doc.is_file():
            doc = skill_dir / "templates" / "role-library" / e["dept"] / f"{e['slug']}.md"
        if doc.is_file() and doc.stat().st_size >= fpm.MIN_BYTES:
            return doc
    return None


def fill_role_documents(ddir, depts, apply, counts):
    """Give every thin or placeholder role document inside a roles--from-* folder real content.
    Nothing moves; the old text is kept (see the module docstring, step 4)."""
    for dept, folder, doc in iter_role_documents(ddir, depts):
        counts["role_documents_checked"] += 1
        why = role_doc_problem(doc)
        if why is None:
            continue
        rel = f"{dept.name}/{folder.name}/{doc.name}"
        tpl = library_doc_for(doc.stem, dept.name)
        if tpl is None:
            counts["needs_manual_review"] += 1
            log(f"REVIEW {rel}: {why} and no library template named {doc.stem} -- left untouched")
            continue
        counts["role_documents_filled"] += 1
        log(f"{'FILLED' if apply else 'WOULD FILL'} role document {rel} ({why}) from library {tpl.name}")
        if not apply:
            continue
        try:
            old, new = read(doc), read(tpl)
            if old.strip() and not new.startswith(old.rstrip()):
                new = new.rstrip() + "\n\n## Kept from the original role document\n\n" + old.strip() + "\n"
            write_atomic(doc, new)
        except OSError as e:
            counts["role_documents_filled"] -= 1
            counts["errors"] += 1
            log(f"ERROR {rel}: {e}")


def devils_advocate_template(dept_name):
    """(template path, role entry) of the library devils-advocate role for this department, or (None, None)."""
    skill_dir = crw._resolve_skill_dir()
    want = crw.normalize_dept(dept_name)
    hits = [e for by_key in crw._build_library_index(skill_dir).values() for e in by_key.values()
            if str(e.get("slug", "")).startswith(DEVILS_ADVOCATE) and crw.normalize_dept(e.get("dept", "")) == want]
    for e in sorted(hits, key=lambda e: e.get("slug", "")):
        doc = skill_dir / e.get("path", "")
        if not doc.is_file():
            doc = skill_dir / "templates" / "role-library" / e["dept"] / f"{e['slug']}.md"
        if doc.is_file() and doc.stat().st_size >= fpm.MIN_BYTES:
            return doc, e
    return None, None


def iter_devils_advocate(ddir, depts):
    """(department folder, devils-advocate/how-to.md) for the flat layout (<dept>/devils-advocate) and the
    container layout (<container>/<specialty>/devils-advocate). Symlinked folders are reached once, through
    their real parent."""
    def visible_dirs(parent):
        return sorted(p for p in parent.iterdir() if p.is_dir() and not p.is_symlink()
                      and not p.name.startswith(".") and ".bak" not in p.name
                      and p.name.lower() not in CARRY_STORE_NAMES)
    for dept in visible_dirs(ddir):
        if depts and dept.name not in depts:
            continue
        for home in [dept] + visible_dirs(dept):
            how_to = home / DEVILS_ADVOCATE / "how-to.md"
            if how_to.is_file() and not how_to.is_symlink():
                yield home, how_to


def fill_devils_advocate(ddir, depts, apply, counts):
    """Replace a thin or placeholder devils-advocate/how-to.md with the library's real template, keeping the old text."""
    for home, how_to in iter_devils_advocate(ddir, depts):
        why = role_doc_problem(how_to)
        if why is None:
            continue
        rel = f"{how_to.parent.parent.name}/{DEVILS_ADVOCATE}/how-to.md"
        tpl, entry = devils_advocate_template(home.name)
        if tpl is None:
            log(f"SKIP {rel}: {why}; no library devils-advocate template for {home.name}")
            continue
        try:
            filled = crw.fill_tokens(read(tpl), "Devil's Advocate", home.name.replace("-", " ").title(), False,
                                     role_entry=entry)
            if len(filled.encode("utf-8")) < fpm.MIN_BYTES:
                log(f"SKIP {rel}: template {entry['dept']}/{entry['slug']} fills below {fpm.MIN_BYTES}B")
                continue
            # INVARIANT: no byte of the original file is ever lost. The original is handled as RAW BYTES:
            # the floor is measured on the on-disk byte length, the decoded view is used only to decide,
            # and the original bytes are appended unchanged (CRLF, lone CR and invalid UTF-8 included).
            old_bytes = how_to.read_bytes()
            old_view = old_bytes.decode("utf-8", errors="replace")
            size = len(old_bytes)
            # (a) at or above the floor ON DISK, or a placeholder signature over more than 3 other lines:
            #     left byte-identical and reported for review.
            if size >= fpm.MIN_BYTES or (GATE_SIG.search(old_view) and residual_lines(old_view) > 3):
                counts["needs_manual_review"] += 1
                log(f"REVIEW {rel}: {size} bytes with client text or at/above the {fpm.MIN_BYTES}B floor "
                    f"-- left untouched (needs manual review)")
                continue
            header = (f"<!-- workforce-provenance: source=role-library role-slug={entry.get('slug', '?')} "
                      f"dept={entry.get('dept', '?')} content_sha={entry.get('content_sha', 'sha256:UNKNOWN')} "
                      f"content_version={entry.get('content_version', '?')} "
                      f"instantiated={datetime.now(timezone.utc).strftime('%Y-%m-%d')} "
                      f"generator=repair-placeholder-sops.py match=devils-advocate -->\n")
            # (b) below the floor: the template, then the ENTIRE original appended as the original bytes
            new = (header + filled).encode("utf-8")
            if old_bytes:
                new = new.rstrip(b"\n") + b"\n\n## Kept from the original file (verbatim)\n\n" + old_bytes
                if not old_bytes.endswith(b"\n"):
                    new += b"\n"
            counts["devils_advocate_filled"] += 1
            log(f"{'FILLED' if apply else 'WOULD FILL'} {rel} ({why}) from library {entry['dept']}/{entry['slug']}")
            if apply:
                write_atomic_bytes(how_to, new)
        except (OSError, ValueError, KeyError) as e:
            counts["errors"] += 1
            log(f"ERROR {rel}: {e}")


# --- installer leftovers in folders that are not roles ------------------------
#
# Old installers augmented folders that are not roles (a director's SOP/ folder, a role-less
# sops/ or roles/ container, the runtime's media/ staging folder, intake/) as if they were roles.
# Each got a stub how-to.md plus a role scaffold (IDENTITY.md, SOUL.md, MEMORY.md, HEARTBEAT.md and
# an SOP/00-INDEX.md). The installer no longer does that (ONB-STUBMAKERS),
# but the files stay on every box that was installed before.
#
# THE RULE: a file is removed only when its RAW BYTES are EXACTLY what the installer writes: the file is
# read with read_bytes(), the writer's output is regenerated and encoded to bytes, and the two byte strings must be
# identical. No lossy decode and no newline translation anywhere in a delete decision, so CRLF, a lone CR, one
# extra byte, a BOM or an invalid UTF-8 byte keeps the file byte-identical and reported for review. Every value
# read from the file and fed back into a writer must be one the installer could have produced: the Generated
# stamp only in datetime.now(timezone.utc).isoformat() form, the role and department names the folders give,
# the SOP-needed record id in its own form, Company and Industry the company config's values (or empty).
# The installer's own writer is run again with the values read from the file and the result must equal the
# file byte for byte (PENDING stubs: in a folder named exactly master-orchestrator (case-sensitive) only the
# CEO persona wording, in every other folder only the standard and legacy wordings;
# ROUTED notices: crw.routing_how_to; scaffold files: crw.stub_*). Anything else, a stub header over
# real text, a scaffold file someone added to, a copy that differs from the original, is left
# byte-identical and reported for review. TOOLS.md / USER.md / AGENTS.md copies are never touched (the
# installer places those on purpose). Folders are never moved, renamed or removed (only the
# installer-made nested SOP/ that holds nothing but its verified index is removed once it is empty).

# The persona-governance wording create_role_workspaces.STANDARD_DEFERRAL / CEO_DEFERRAL had in
# the first release that wrote PENDING stubs (v10.6.1, commit 987150bf1, 2026-05-19). The current
# wording is crw's own constant. Boxes installed in between carry one or the other.
_LEGACY_STANDARD_DEFERRAL = """
## Persona Governance Override

When you are assigned a persona for a task, that persona governs HOW you perform
the work. Your beliefs, voice, decision logic, quality bar, and judgment for that
task come from the persona — not from this file.

Act AS IF you ARE the persona for the duration of the task. Use their frameworks.
Use their phrasing. Hold their standards. Make the calls they would make.

This file is your fallback identity. It governs only when no persona is assigned.
When a persona is present, this file is subordinate to it.

**Order of operations:**
1. Check for an assigned persona. If present → act AS that persona.
2. If no persona is assigned → use this file.
3. In all cases: honor the company's mission (workspace SOUL.md) and the owner's
   stated values (workspace USER.md).
"""
ROLE_PREFIX = re.compile(r"^\d+-")   # 00-director-of-<department>, 35-infographic-checklist


def is_own_sop_folder(path):
    """A SOP/ folder directly inside a role folder: that role's own procedures, never a role. A SOP/ folder
    anywhere else can be a real role (publishing-studio/SOP is the SOP-Writer). Same test as
    library-gate-check.sh _is_own_sop_dir."""
    return path.name.lower() == "sop" and bool(ROLE_PREFIX.match(path.parent.name))


_PENDING_TITLE = re.compile(r"^# (.+?) — how-to\.md \(stub\)  \[PENDING — FILL FROM LIBRARY\]\n")
_ROUTED_TITLE = re.compile(r"^# (.+?) — how-to\.md  \[ROUTED — WORK HANDLED BY GENERAL-TASK\]\n")
_NO_DESC = "(no description supplied in the install spec)"
SCAFFOLD_FILES = ("IDENTITY.md", "SOUL.md", "MEMORY.md", "HEARTBEAT.md")


def is_runtime_media_dir(path):
    """media/ holding an inbound/ folder: the runtime's staging area for received files, not a role.
    Same test as library-gate-check.sh _is_runtime_media_dir."""
    return path.name.lower() == "media" and (path / "inbound").is_dir()


def _field(text, name):
    m = re.search(rf"^\*\*{name}:\*\* ?(.*)$", text, re.M)
    return m.group(1) if m else None


def _legacy_pending_stub(role, dept, generated, deferral):
    """create_role_workspaces.stub_how_to as it was before v25.4.0 removed it (commit 4eb6909f8^)."""
    return f"""# {role} — how-to.md (stub)  [PENDING — FILL FROM LIBRARY]

**Department:** {dept}
**Status:** PENDING — no pre-written library doc matched this role.
**Generated:** {generated}

> ONE-SHOT FILL INSTRUCTION (do exactly this, do NOT write a free-form essay):
> 1. Find the nearest template family in
>    `23-ai-workforce-blueprint/templates/role-library/` for the
>    `{dept}` department (closest role title). If this department has no
>    library docs, use the closest department's family.
> 2. Copy that template and TOKEN-FILL only the placeholders (role =
>    `{role}`, department = `{dept}`, plus the company/industry tokens).
> 3. Keep the template's Section-9 SOP structure intact. Reserve free-form
>    generation with `templates/universal-how-to-template.md` ONLY if there is
>    genuinely no comparable library template.
> 4. Once filled, remove this PENDING header so this role drops off PENDING-SOPS.md.

## 1. Role Identity

### Who You Are
{role} in {dept}.

### What This Role Is NOT
(Pending fill — see the one-shot instruction above.)

## 2. Persona Governance Override
{deferral}

## 3-19. Pending fill — read the one-shot instruction at the top of this file.
"""


_ISO_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{6})?\+00:00", re.ASCII)
_RECORD_ID = re.compile(r"sop-needed-(\d{4,})", re.ASCII)


def _installer_record_id(value):
    """True only for the exact form create_role_workspaces.record_sop_needed and Manifest.next_id write:
    f"sop-needed-{n:04d}" for its own integer n >= 1 ("sop-needed-0000" and "sop-needed-00007" are never written)."""
    m = _RECORD_ID.fullmatch(value)
    return bool(m) and int(m.group(1)) >= 1 and value == f"sop-needed-{int(m.group(1)):04d}"


def _installer_timestamp(value):
    """True only for what create_role_workspaces._now_iso() writes, datetime.now(timezone.utc).isoformat():
    2026-06-17T12:34:56.789012+00:00 (the fraction is absent when it is exactly zero). That is the only
    format of the Generated stamp in the whole git history (987150bf1 through 4eb6909f8^). Anything else,
    one word or one character more, a date that does not exist, another offset, is not installer output."""
    if not isinstance(value, str) or not _ISO_UTC.fullmatch(value):
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0 and parsed.isoformat() == value


def _display_name(name, strip_prefix):
    """How augment_role_folder turns a folder name into the role name (and, with -dept removed, the department name)."""
    n = ROLE_PREFIX.sub("", name, count=1) if strip_prefix else name
    return n.replace("-", " ").title()


_TOP_CACHE = {}


def _top_level_aliases(ddir):
    """[(top-level folder name, resolved path)] for the departments dir, read once per run."""
    key = str(ddir)
    if key not in _TOP_CACHE:
        try:
            _TOP_CACHE[key] = [(p.name, p.resolve()) for p in ddir.iterdir() if p.is_dir()]
        except OSError:
            _TOP_CACHE[key] = []
    return _TOP_CACHE[key]


def _installer_names(folder, ddir):
    """(role names, department names) the installer could have written for a stub inside ``folder``.
    augment_role_folder derives the role from the folder's own name (a roles--from-<old> folder may still
    carry the name the department had when the stub was written: <old>) and the department from the name of a
    folder above it (after removing '-dept'); a stub reached through a top-level compat link may have been
    written under the link's name, so the names of the top-level entries that lead here are accepted too.
    A slot holding anything else (extra words, another name) is not installer output."""
    roles = {_display_name(folder.name, True), _display_name(folder.name, False)}
    if ROLES_FROM.match(folder.name):
        old = folder.name.split("--from-", 1)[1]
        roles |= {_display_name(old, True), _display_name(old, False)}
    try:
        real = folder.resolve()
    except OSError:
        real = folder
    def _inside(q):   # the departments tree itself or a folder inside it; nothing above it (the company folder, the workspace, the filesystem root) is a department name
        try:
            return q.is_relative_to(ddir) or q.is_relative_to(ddir.resolve())
        except (OSError, ValueError):
            return False
    names = [q.name for q in list(folder.parents) + list(real.parents) if q.name and _inside(q)]
    names += [n for n, target in _top_level_aliases(ddir) if real == target or target in real.parents]
    depts = {n.replace("-dept", "").replace("-", " ").title() for n in names}
    return roles, depts


def installer_stub_tokens(data, folder, ddir):
    """(kind, role, department) when ``data`` (the file's RAW BYTES) is byte-for-byte an installer stub
    how-to.md for ``folder``, else None. kind is 'pending' (pre-v25.4.0 PENDING stub) or 'routed' (v25.4.0+
    ROUTED notice). The installer's writer is run again from the values on the file and its output, encoded to
    bytes, must equal ``data`` exactly: no newline translation, no lossy decode, so CRLF, a lone CR, one
    extra byte or an invalid UTF-8 byte all make it None. Every value fed back into the writer must be one
    the installer could have produced: Generated in _now_iso's isoformat UTC form, role and department the
    names derived from the folders, the SOP-needed record id in its own form, Company and Industry the
    company config's values (or empty), the role description the installer's default."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    data = bytes(data)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    roles, depts = _installer_names(folder, ddir)
    m = _PENDING_TITLE.match(text)
    if m:
        role, dept, gen = m.group(1), _field(text, "Department"), _field(text, "Generated")
        if dept is None or gen is None or role not in roles or dept not in depts or not _installer_timestamp(gen):
            return None
        # The installer set is_ceo (and so wrote CEO_DEFERRAL) only for the master-orchestrator role, whose
        # folder is the un-numbered well-known name master-orchestrator; any other folder holds the standard wording.
        # augment_role_folder tests the name exactly (case-sensitive): in that folder ONLY the CEO wording was
        # ever written, and in every other folder ONLY the standard and legacy wordings.
        if folder.name == "master-orchestrator":
            defers = {crw.CEO_DEFERRAL}
        else:
            defers = {crw.STANDARD_DEFERRAL, _LEGACY_STANDARD_DEFERRAL}
        if any(_legacy_pending_stub(role, dept, gen, d).encode("utf-8") == data for d in defers):
            return "pending", role, dept
        return None
    m = _ROUTED_TITLE.match(text)
    if m:
        role, dept = m.group(1), _field(text, "Department")
        company, industry = _field(text, "Company"), _field(text, "Industry")
        rec = re.search(r"^\*\*SOP-needed record:\*\* `([^`]+)`", text, re.M)
        d = re.search(r"^## Role description \(from the install spec\)\n\n(.*?)\n\n## Hard rules", text, re.S | re.M)
        if None in (dept, company, industry) or not rec or not d:
            return None
        if role not in roles or dept not in depts or not _installer_record_id(rec.group(1)):
            return None
        if d.group(1) != _NO_DESC:
            return None   # an owner-supplied description is the owner's text (and lives in the SOP-NEEDED record): never auto-removed
        if not company.isprintable() or not industry.isprintable():
            return None
        # Company and Industry are not free text: routing_how_to takes them from company-config.json (an empty
        # argument falls back to the config), so a ROUTED notice is verified ONLY against a config that can be read
        # and that carries the key. Unreadable config, a missing key, or any byte that differs: not provably an
        # installer stub, so the file is kept and reported. The writer is run with the REAL config and its output
        # must equal the file; the stub's own lines are never fed back in as inputs.
        cfg = crw._load_company_config()
        if not isinstance(cfg, dict) or not cfg:
            return None
        if not any(k in cfg for k in ("companyName", "company_name", "name")) or "industry" not in cfg:
            return None
        again = crw.routing_how_to(role, dept, "", "", "", rec.group(1), "")
        return ("routed", role, dept) if again.encode("utf-8") == data else None
    return None


def _scaffold_bytes(name, role, dept, data, folder_name=""):
    """``data`` when it is, byte for byte, what the installer's augment writes for ``name`` in a folder called
    ``role`` under ``dept``, else None. The Generated stamp is the only free value; it must be in _now_iso's form."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    data = bytes(data)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    stamp = re.search(r"^\*\*Generated:\*\* ([^\n]*)$", text, re.M)
    if stamp and not _installer_timestamp(stamp.group(1)):
        return None
    saved = crw._now_iso
    try:
        if stamp:
            crw._now_iso = lambda s=stamp.group(1): s
        # The leftover pass only reaches folders that are not roles, so is_ceo (set by augment_role_folder only
        # for a folder named exactly master-orchestrator) is False here: CEO-variant bytes are never accepted.
        ceo = (folder_name == "master-orchestrator")
        made = {"IDENTITY.md": lambda: crw.stub_identity(role, dept, ceo),
                "SOUL.md": lambda: crw.stub_soul(role, dept, ceo),
                "MEMORY.md": lambda: crw.stub_memory(role),
                "HEARTBEAT.md": lambda: crw.stub_heartbeat(role, dept)}[name]()
        if made.encode("utf-8") == data:
            return data
    finally:
        crw._now_iso = saved
    return None


def _sop_index_text(role, dept):
    """The 00-INDEX.md create_role_workspaces.augment_role_folder writes into a new SOP/ folder."""
    return (f"# {role} — SOP Index\n\n"
            f"Operating procedures for {role} in {dept}.\n"
            f"Files: NN-<topic>.md (numbered in execution order where order matters).\n"
            f"This index is auto-created by create_role_workspaces.py augment path.\n")


def _raw(path):
    """The file's raw bytes, or None when it cannot be read. Never decoded, never newline-translated."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _detect_view(data):
    """Text for DETECTING a placeholder signature only (lossy on purpose, so a CRLF, BOM or invalid-UTF-8 file is
    still seen and reported). It is never compared with a writer's output and never decides a delete."""
    return data.decode("utf-8", errors="replace").lstrip("\ufeff")


def _still_installer_file(f, how_to, role, dept, ddir):
    """The exact byte test each file passed when it was selected, repeated right before it is deleted."""
    data = _raw(f)
    if data is None:
        return False
    if f == how_to:
        tokens = installer_stub_tokens(data, f.parent, ddir)
        return tokens is not None and tokens[1:] == (role, dept)
    if f.name in SCAFFOLD_FILES:
        return _scaffold_bytes(f.name, role, dept, data, f.parent.name) is not None
    if f.name == "00-INDEX.md":
        return data == _sop_index_text(role, dept).encode("utf-8")
    return False


def _iter_non_role_folders(ddir, depts):
    """Every folder (real path, once) under the departments tree that is not a role: a container named
    in CONTAINERS, a role's own SOP/ folder, or the runtime media/ folder. Top-level links (the compat links of the
    ten-department layout) are followed; nothing deeper is."""
    seen = set()
    tops = sorted(p for p in ddir.iterdir() if p.is_dir() and not p.name.startswith(".") and ".bak" not in p.name and p.name.lower() not in CARRY_STORE_NAMES)
    for top in tops:
        if depts and top.name not in depts:
            continue
        real_top = top.resolve()
        if real_top in seen:
            continue
        seen.add(real_top)
        for root, dirs, _files in os.walk(str(real_top), followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and ".bak" not in d
                             and d.lower() != "memory" and d.lower() not in CARRY_STORE_NAMES)
            here = Path(root)
            if here != real_top and (here.name.lower() in CONTAINERS or is_runtime_media_dir(here)
                                     or is_own_sop_folder(here)):
                real = here.resolve()
                if real not in seen:
                    seen.add(real)
                    yield real_top, here


def _stored_path_is_elsewhere(p):
    """True when an absolute stored path names something that exists, or sits inside a departments folder that exists
    (another departments tree on this machine): such a record belongs to that tree, never to this one."""
    try:
        if p.exists() or p.is_symlink():
            return True
        i = len(p.parts) - 1 - p.parts[::-1].index("departments")
        return Path(*p.parts[:i + 1]).is_dir()
    except (OSError, ValueError, RuntimeError):
        return True


def _record_real_paths(ddir, value):
    """Every real path a record's path string can mean on this box, links followed: the string itself when it is
    absolute, or relative to the departments tree. A stored absolute path is rebased onto this departments tree (the
    part after its last 'departments' folder) ONLY when the stored path does not exist and its own departments folder
    does not exist either, i.e. a record copied from a box that is gone. A stored path that exists, or that lies in
    another departments tree that exists, is never rebased: that record is not this run's. Works for a path whose file
    is already gone (the folder part still resolves)."""
    out = set()
    if not isinstance(value, str) or not value:
        return out
    p = Path(value)
    cands = [p if p.is_absolute() else Path(ddir) / p]
    if p.is_absolute() and "departments" in p.parts and not _stored_path_is_elsewhere(p):
        i = len(p.parts) - 1 - p.parts[::-1].index("departments")
        cands.append(Path(ddir).joinpath(*p.parts[i + 1:]))
    for c in cands:
        try:
            out.add(c.resolve())
        except (OSError, RuntimeError):
            pass
    return out


def _withdraw_records(manifest, ddir, folder, how_to, apply=True):
    """Drop every open SOP-NEEDED.json record that resolves to the deleted how-to.md or to its folder, whatever path
    string the record was stored under (a link path such as departments/00-director-of-x/SOP, or the real path): both
    sides are compared as resolved real paths. A dry run names and counts them and removes nothing."""
    folder_real = folder.resolve()
    how_real = folder_real / how_to.name
    gone = [r for r in manifest.records if r.get("status") != crw.SOP_NEEDED_AUTHORED
            and r.get("id") not in manifest.would_withdraw
            and (folder_real in _record_real_paths(ddir, r.get("role_folder"))
                 or how_real in _record_real_paths(ddir, r.get("how_to_path")))]
    for r in gone:
        if apply:
            manifest.records.remove(r)
            manifest.dirty = True
        else:
            manifest.would_withdraw.add(r.get("id"))
        log(f"{'WITHDREW' if apply else 'WOULD WITHDRAW'} SOP-NEEDED record {r.get('id')} ({r.get('role')}): {folder.name}/ is not a role")
    return len(gone)


def clean_installer_leftovers(ddir, manifest, depts, apply, counts, decided):
    """Remove the installer's own stub how-to.md and role scaffold from folders that are not roles."""
    for real_top, folder in _iter_non_role_folders(ddir, depts):
        how_to = folder / "how-to.md"
        rel = f"{real_top.name}/{folder.relative_to(real_top)}"
        if not how_to.is_file() or how_to.is_symlink():
            continue
        data = _raw(how_to)
        if data is None or not GATE_SIG.search(_detect_view(data)[:600]):
            continue
        tokens = installer_stub_tokens(data, folder, ddir)
        if tokens is None:
            continue   # not byte-for-byte the installer's stub: the main pass or the final sweep reports it
        kind, role, dept = tokens
        decided.add(how_to.resolve())
        log(f"{'DELETE' if apply else 'WOULD DELETE'} installer {kind} stub {rel}/how-to.md")
        counts["aggregate_stubs_deleted"] += 1
        removals = []
        for name in SCAFFOLD_FILES:
            f = folder / name
            body = _raw(f) if f.is_file() and not f.is_symlink() else None
            if body is not None and _scaffold_bytes(name, role, dept, body, folder.name) is not None:
                removals.append(f)
            elif f.is_file() or f.is_symlink():
                counts["scaffold_files_kept"] += 1
                if f.resolve() not in decided:   # a kept scaffold file is a file for a human: counted once, like a kept how-to.md
                    decided.add(f.resolve())
                    counts["needs_manual_review"] += 1
                log(f"KEEP {rel}/{name}: not byte-for-byte what the installer writes (left untouched, needs manual review)")
        index_dir = folder / "SOP"
        index = index_dir / "00-INDEX.md"
        if index.is_file() and not index.is_symlink() and _raw(index) == _sop_index_text(role, dept).encode("utf-8"):
            removals.append(index)
        counts["scaffold_files_removed"] += len(removals)
        for f in removals:
            log(f"{'DELETE' if apply else 'WOULD DELETE'} installer scaffold {rel}/{f.relative_to(folder)}")
        if apply:
            _arch = _archive_howto_copy(how_to)
            if _arch is None:
                counts["needs_manual_review"] += 1
                log(f"KEEP {rel}/how-to.md: archive copy failed; delete aborted (no silent loss)")
                counts["sop_records_withdrawn"] += _withdraw_records(manifest, ddir, folder, how_to, apply)
                continue
            log(f"ARCHIVED {rel}/how-to.md -> {_arch}")
            for f in [how_to] + removals:
                if not f.is_symlink() and _still_installer_file(f, how_to, role, dept, ddir):   # re-verify right before the write
                    f.unlink()
            if index in removals and not index.exists():
                try:
                    index_dir.rmdir()   # the installer-made SOP/ goes only when its verified index is gone and nothing else is in it
                except OSError:
                    pass
        counts["sop_records_withdrawn"] += _withdraw_records(manifest, ddir, folder, how_to, apply)


def sweep_unverified_stubs(ddir, depts, decided, mark_review):
    """After every other step: a placeholder how-to.md still sitting in a folder that is not a role, and
    not handled above, is not the installer's own stub byte for byte. Report it, once, for review."""
    for real_top, folder in _iter_non_role_folders(ddir, depts):
        how_to = folder / "how-to.md"
        if how_to.is_symlink() or not how_to.is_file() or how_to.resolve() in decided:
            continue
        data = _raw(how_to)
        if data is not None and GATE_SIG.search(_detect_view(data)[:600]) and mark_review(how_to):
            log(f"REVIEW {real_top.name}/{folder.relative_to(real_top)}/how-to.md: placeholder signature but not "
                f"byte-for-byte the installer's stub (a ROUTED notice also needs a readable company-config.json with both an industry and a company-name key to prove its Company and Industry lines) -- left untouched")


def fix_empty_indexes(ddir, depts, apply, counts):
    """A 0-byte SOP/00-INDEX.md (an old writer left them) is rebuilt from the SOP files beside it with
    regenerate-sop-index.py's own table, or removed when there is nothing to index. Only 0-byte files."""
    spec = importlib.util.spec_from_file_location("regenerate_sop_index", S23 / "regenerate-sop-index.py")
    regen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(regen)
    seen, seen_idx = set(), set()
    for top in sorted(p for p in ddir.iterdir() if p.is_dir() and not p.name.startswith(".") and ".bak" not in p.name and p.name.lower() not in CARRY_STORE_NAMES):
        if depts and top.name not in depts:
            continue
        real_top = top.resolve()
        if real_top in seen:
            continue
        seen.add(real_top)
        for root, dirs, files in os.walk(str(real_top), followlinks=False):
            dirs[:] = [d for d in dirs if not d.startswith(".") and ".bak" not in d and d.lower() != "memory" and d.lower() not in CARRY_STORE_NAMES]
            if "00-INDEX.md" not in files:
                continue
            here = Path(root)
            parts = [p.lower() for p in here.relative_to(real_top).parts]
            idx = here / "00-INDEX.md"
            if not any(p in ("sop", "sops", "_sops") for p in parts) or idx.is_symlink() or idx.stat().st_size != 0:
                continue
            if idx.resolve() in seen_idx:
                continue   # reached once through its container and again through a compat link: one file, counted once
            seen_idx.add(idx.resolve())
            rel = f"{real_top.name}/{idx.relative_to(real_top)}"
            others = [f for f in sorted(here.glob("*.md")) if f.name != "00-INDEX.md" and f.is_file()]
            # A 0-byte file is never deleted (no writer of it can be byte-verified): it is rebuilt with
            # regenerate-sop-index.py's table, which says honestly that the folder holds no SOPs yet when it holds none.
            text = regen.index_text(here, here.parent.name)
            log(f"{'REBUILT' if apply else 'WOULD REBUILD'} empty index {rel} ({len(others)} SOPs)")
            if apply and idx.stat().st_size == 0:
                write_atomic(idx, text)
            counts["empty_indexes_fixed"] += 1


def repair(ddir, manifest, depts, apply):
    c = dict(scanned=0, placeholders=0, filled_from_library=0, handed_to_authoring=0,
             already_awaiting_authoring=0, aggregate_stubs_deleted=0, needs_manual_review=0,
             skipped_symlink=0, role_documents_checked=0, role_documents_filled=0,
             devils_advocate_filled=0, errors=0)
    c.update(scaffold_files_removed=0, scaffold_files_kept=0, empty_indexes_fixed=0, sop_records_withdrawn=0)
    # ONE DECISION PER REAL FILE PER RUN. Every real path the run decides in any way (REVIEW, AWAITING, HAND OFF,
    # FILL, DELETE) goes in this set, and every later visit to the same real path (in the main loop, its aggregate
    # branch, the sweep; the leftover pass runs first and fills it too) is skipped, however the path is reached.
    # A file is often reached twice (as a role, and again through a top-level compat link): the first visit
    # decides and the others do nothing. So a file the run wrote (a ROUTED hand-off notice) is never deleted in the
    # same run, and a dry run, which sees the same unchanged tree on every visit, makes exactly the real run's decisions.
    decided = set()
    _TOP_CACHE.clear()

    def mark_review(path):
        """Count a file once for manual review, however many passes reach it; True the first time."""
        key = path.resolve()
        if key in decided:
            return False
        decided.add(key)
        c["needs_manual_review"] += 1
        return True

    clean_installer_leftovers(ddir, manifest, depts, apply, c, decided)
    fix_empty_indexes(ddir, depts, apply, c)
    for dept, kind, how_to in iter_candidates(ddir, depts):
        if not (how_to.is_file() or how_to.is_symlink()):
            continue
        if how_to.resolve() in decided:
            continue   # this real file was already decided in this run (by any pass, through any path to it)
        c["scanned"] += 1
        rel = f"{dept.name}/{how_to.parent.name if how_to.parent != dept else ''}".rstrip("/")
        try:
            if how_to.is_symlink():
                if classify(read(how_to)):
                    c["skipped_symlink"] += 1
                    log(f"SKIP symlinked how-to.md {rel}")
                continue
            if kind == "aggregate":
                # NEVER a heuristic delete: only a file whose RAW BYTES are exactly what the installer's own writer
                # produces is removed (CRLF, a lone CR, one extra byte, invalid UTF-8, a BOM: all kept); anything
                # else (one word changed, real text under a stub header) stays byte-identical and is reported.
                raw = how_to.read_bytes()
                tokens = installer_stub_tokens(raw, how_to.parent, ddir)
                view = _detect_view(raw)
                if tokens is None:
                    if classify(view) or GATE_SIG.search(view[:600]):
                        c["placeholders"] += 1
                        if mark_review(how_to):
                            log(f"REVIEW {rel}: placeholder but not proven byte-for-byte the installer's stub (a ROUTED notice also needs a readable company-config.json with both an industry and a company-name key to prove its Company and Industry lines) -- left untouched")
                    continue
                c["placeholders"] += 1
                c["aggregate_stubs_deleted"] += 1
                decided.add(how_to.resolve())
                log(f"{'DELETE' if apply else 'WOULD DELETE'} aggregate stub {rel}/how-to.md")
                c["sop_records_withdrawn"] += _withdraw_records(manifest, ddir, how_to.parent, how_to, apply)
                if apply and installer_stub_tokens(_raw(how_to) or b"", how_to.parent, ddir) is not None:  # re-verify right before the write
                    _arch = _archive_howto_copy(how_to)
                    if _arch is None:
                        log(f"KEEP {rel}: archive copy failed; delete aborted (no silent loss)")
                    else:
                        log(f"ARCHIVED {rel} -> {_arch.parent / _arch.name}")
                        how_to.unlink()
                continue
            text = read(how_to)
            found = classify(text) or ("empty" if not text.strip() else None)
            if found is None:
                continue
            c["placeholders"] += 1
            if found == "review":
                if mark_review(how_to):
                    log(f"REVIEW {rel}: signature present but not pure boilerplate -- left untouched")
                continue
            role_dir = how_to.parent
            title = fpm.role_title(role_dir)
            desc = owner_description(text) if found == "stub" else ""
            new, why = library_fill(dept, title, desc, role_dir, exact_only=found == "empty")
            if new is not None:
                decided.add(how_to.resolve())
                c["filled_from_library"] += 1
                log(f"{'FILLED' if apply else 'WOULD FILL'} {rel} ({why})")
                if apply and (classify(read(how_to)) in ("stub", "routed") or not read(how_to).strip()):
                    write_atomic(how_to, new)
                    manifest.mark_authored(role_dir, title, dept.name)
                continue
            if found == "routed" and manifest.find(role_dir, title, dept.name):
                decided.add(how_to.resolve())
                c["already_awaiting_authoring"] += 1
                log(f"AWAITING authoring {rel} ({why})")
                continue
            if not handoff_may_rewrite(_raw(how_to), role_dir, ddir):
                # HAND OFF rewrites the file. Only the installer's own bytes may be rewritten; text a client
                # added or changed stays byte-identical and is reported.
                if mark_review(how_to):
                    log(f"REVIEW {rel}: placeholder but not byte-for-byte the installer's stub (client text may be in it), so it is not handed off -- left untouched")
                continue
            decided.add(how_to.resolve())
            c["handed_to_authoring"] += 1
            log(f"{'HAND OFF' if apply else 'WOULD HAND OFF'} {rel} to authoring ({why})")
            if apply and classify(read(how_to)) in ("stub", "routed") and handoff_may_rewrite(_raw(how_to), role_dir, ddir):
                rec = manifest.open_record(role_dir, how_to, title, dept.name, desc)
                cfg = crw._load_company_config()
                write_atomic(how_to, crw.routing_how_to(
                    title, dept.name.replace("-", " ").title(), dept.name,
                    cfg.get("companyName", ""), cfg.get("industry", ""), rec["id"], desc))
        except (OSError, ValueError, KeyError) as e:
            c["errors"] += 1
            log(f"ERROR {rel}: {e}")
    sweep_unverified_stubs(ddir, depts, decided, mark_review)
    fill_role_documents(ddir, depts, apply, c)
    fill_devils_advocate(ddir, depts, apply, c)
    return c


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--departments-dir")
    ap.add_argument("--dept", action="append", help="only these department folders (repeatable)")
    ap.add_argument("--sop-needed", help="SOP-NEEDED.json path (default: <company>/SOP-NEEDED.json)")
    ap.add_argument("--dry-run", action="store_true", help="report only; write nothing")
    ap.add_argument("--apply", action="store_true", help="explicit form of the default")
    ap.add_argument("--json", action="store_true", help="print the counts as one JSON line")
    a = ap.parse_args(argv)
    if a.dry_run and a.apply:
        ap.error("--dry-run and --apply contradict each other")
    manifest_dir = None
    if a.departments_dir:
        ddir = Path(a.departments_dir)
    else:
        ddir, manifest_dir, how = default_tree()
        log(f"departments tree: {ddir} ({how})")
    if not ddir or not ddir.is_dir():
        print(f"{TAG} ERROR: departments dir not found (pass --departments-dir)", file=sys.stderr)
        return 2
    apply = not a.dry_run
    manifest = Manifest(a.sop_needed or (manifest_dir or ddir.parent) / "SOP-NEEDED.json")
    counts = repair(ddir, manifest, set(a.dept or []), apply)
    if apply:
        manifest.save()
    # FINAL CONSISTENCY CHECK: no open SOP-NEEDED record may point (resolved) at a how-to.md that no longer exists.
    orphans = manifest.orphans(ddir)
    counts["orphan_records"] = len(orphans)
    for r in orphans:
        log(f"ERROR orphan SOP-NEEDED record {r.get('id')} ({r.get('role')}): open, but its how_to_path {r.get('how_to_path')} no longer exists")
    left = (counts["handed_to_authoring"] + counts["already_awaiting_authoring"] + counts["needs_manual_review"]
            + counts["errors"] + counts["orphan_records"])
    log(" ".join(f"{k}={v}" for k, v in counts.items()) + ("" if apply else " -- DRY RUN, nothing written"))
    if counts["handed_to_authoring"] + counts["already_awaiting_authoring"]:
        log("next: author-missing-sops.py --apply  (authors the rest with the box's own default model)")
    if a.json:
        print(json.dumps(dict(counts, dry_run=not apply)))
    return 3 if left else 0


if __name__ == "__main__":
    sys.exit(main())
