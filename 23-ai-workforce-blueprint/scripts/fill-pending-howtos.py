#!/usr/bin/env python3
"""fill-pending-howtos.py -- the scripted runner for SOP-NEEDED.json (and legacy PENDING-SOPS.md).

v25.4.0: the installer no longer writes PENDING stubs. A role-library miss now
produces a ROUTING how-to.md (work sent to the general-task department) plus a
machine-readable record in SOP-NEEDED.json. This script deterministically (no
model call) fills those routed roles:

  1. exact library match (the library may have gained the role since the build)
  2. nearest template by role title in the SAME library department
  3. nearest template by role title across the whole library (a department the
     library does not cover, e.g. a vertical pack's departments)

A match must clear the title-similarity cutoff (--cutoff 0.6 within the
department; the much stricter --library-cutoff 0.85 across departments, because a
loose cross-department match -- "Buyer Agent" -> a QC agent -- would plant the
wrong SOPs) and the same 3072-byte substance floor create_role_workspaces.try_library_fill enforces; otherwise
the role stays routed and is reported as needing authoring (author-missing-sops.py
queues it). Only a how-to.md that is STILL a routing notice is ever
written -- filled content is never touched. Idempotent.

Legacy: still fills old-style PENDING stubs left by pre-v25.4.0 installs
(the PENDING markers are detected the same way as before).

Usage:
  fill-pending-howtos.py [--departments-dir DIR] [--dept SLUG ...] [--cutoff 0.6]
                         [--library-cutoff 0.85] [--sop-needed PATH] [--apply]
Dry run by default. Exit 0 = nothing left open; 3 = roles still need authoring.
"""
import argparse
import difflib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import create_role_workspaces as crw  # noqa: E402
from department_layout import iter_specialties  # noqa: E402

PENDING_MARKERS = ("PENDING - FILL FROM LIBRARY", "how-to.md (stub)")
# v25.4.0: the routing notice written instead of a PENDING stub.
ROUTED_MARKER = "[ROUTED — WORK HANDLED BY GENERAL-TASK]"
MIN_BYTES = 3072  # same floor as create_role_workspaces.try_library_fill
SKIP_DIRS = {"memory", "devils-advocate"}


def is_pending(how_to):
    try:
        head = how_to.read_text(encoding="utf-8", errors="replace")[:600]
    except OSError:
        return False
    return any(m in head for m in PENDING_MARKERS)


def is_empty(how_to):
    """True for a 0-byte or whitespace-only how-to.md: no client text to lose, so it is a placeholder."""
    try:
        return not how_to.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False


def is_routed(how_to):
    """True when how-to.md is still the v25.4.0+ routing notice (not yet filled)."""
    try:
        head = how_to.read_text(encoding="utf-8", errors="replace")[:600]
    except OSError:
        return False
    return ROUTED_MARKER in head


def load_sop_needed(path):
    """Load SOP-NEEDED.json records, or [] when missing/unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    recs = data.get("records")
    return recs if isinstance(recs, list) else []


def save_sop_needed(path, records):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["records"] = records
    data["open_count"] = sum(1 for r in records if r.get("status") != "authored")
    tmp = Path(str(path) + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def role_title(role_dir):
    how_to = role_dir / "how-to.md"
    try:
        first = how_to.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        first = ""
    m = re.match(r"#\s*(.+?)\s+[-—]+\s+how-to\.md", first)
    if m:
        return m.group(1).strip()
    return re.sub(r"^\d+[-_]", "", role_dir.name).replace("-", " ").title()


def pending_roles(departments_dir, depts=None):
    out = []
    for _department, dept_slug, dept_dir in iter_specialties(departments_dir):
        if depts and dept_slug not in depts:
            continue
        for role_dir in sorted(p for p in dept_dir.iterdir() if p.is_dir() and p.name not in SKIP_DIRS):
            how_to = role_dir / "how-to.md"
            if how_to.is_file() and (is_pending(how_to) or is_empty(how_to)):
                out.append((dept_dir, role_dir))
    return out


# Words a library title may carry on top of the short role name a client's folder
# uses ("03-email-deliverability" -> "Email Deliverability Optimization Specialist").
_ALIAS_EXTRA_OK = {"specialist", "optimization", "phase", "phase2", "agent", "unit", "qc",
                   "independent", "manager", "dept", "department"}
_ALIAS_DROP = {"new", "v", "flagship", "role", "full", "time", "permanent"}


def _alias_tokens(text):
    """Tokens of a role name with decorations removed: parentheticals ("(NEW -- v12.1.0)"),
    version numbers, a leading folder number and employment words are not part of the role."""
    text = re.sub(r"\([^)]*\)", " ", str(text or ""))
    text = re.sub(r"(?i)\bv?\d+(\.\d+)+\b", " ", text)
    text = re.sub(r"^\s*\d+[-_ ]+", "", text)
    toks = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    return [t for t in toks if t not in _ALIAS_DROP and not t.isdigit()]


def alias_template(title, dept_slug, slug_hint=None, skill_dir=None, exact_only=False):
    """Match an on-disk role name that differs from the library title only by decoration.

    Candidates come from the how-to title AND the folder name. A library role matches when
    its own (title or slug) tokens equal the candidate, or contain it and add only words the
    library routinely appends (specialist, optimization, ...) or the department's own name
    ("brainstorming buddy" + video). Same-department roles win; across the library only a
    UNIQUE role matches. ``exact_only`` keeps just the folder name and demands token equality
    with a library role, so a folder called ``20-brainstorming-buddy-video`` is never pulled
    to the marketing Brainstorming Buddy by a loose title. Returns (entry, how) or (None, None). The size floor is NOT applied
    here: the caller refuses a template under MIN_BYTES, so a short template is reported as
    such, never silently filled.
    """
    skill_dir = skill_dir or crw._resolve_skill_dir()
    by_dept = crw._build_library_index(skill_dir)
    own = crw.normalize_dept(dept_slug)
    dept_words = set(re.sub(r"[^a-z0-9]+", " ", str(dept_slug).lower()).split())
    cands = [t for t in ((_alias_tokens(slug_hint),) if exact_only
                         else (_alias_tokens(title), _alias_tokens(slug_hint))) if len(t) >= 2]
    if not cands:
        return None, None
    entries = {}
    for dept in by_dept:
        for e in by_dept[dept].values():
            entries[(e.get("dept"), e.get("slug"))] = e

    def keysets(e):
        out = [set(_alias_tokens(e.get("slug", "").replace("-", " ")))]
        if e.get("title") and "{{" not in e["title"]:
            out.append(set(_alias_tokens(e["title"])))
        return [k for k in out if k]

    def score(e, cand):
        c = set(cand)
        best = None
        allowed = _ALIAS_EXTRA_OK | dept_words | set(re.sub(r"[^a-z0-9]+", " ", str(e.get("dept", "")).lower()).split())
        for k in keysets(e):
            if c <= k and (k - c) <= allowed and (not exact_only or k == c):
                extra = len(k - c)
                best = extra if best is None else min(best, extra)
        return best

    for scope in ("dept", "library"):
        hits = {}
        for key, e in entries.items():
            if scope == "dept" and crw.normalize_dept(e.get("dept", "")) != own:
                continue
            for cand in cands:
                sc = score(e, cand)
                if sc is not None:
                    hits[key] = min(sc, hits.get(key, sc))
        if not hits:
            continue
        low = min(hits.values())
        top = sorted(k for k, v in hits.items() if v == low)
        if len(top) == 1:
            return entries[top[0]], f"alias-{scope}"
        # several equally close roles: refuse to guess
    return None, None


def nearest_template(title, dept_slug, cutoff, library_cutoff=0.85, slug_hint=None, exact_only=False):
    """(doc_path, role_entry, how) for the nearest template, or (None, None, reason)."""
    doc, entry = crw.library_lookup(title, dept_slug)
    if doc:
        return doc, entry, "exact"
    skill_dir = crw._resolve_skill_dir()
    if slug_hint:
        entry, how = alias_template(title, dept_slug, slug_hint, skill_dir, exact_only=True)
        if entry is not None:
            doc = skill_dir / entry.get("path", "")
            if doc.is_file():
                return doc, entry, how
    if exact_only:
        # an empty how-to.md carries no role intent: a near match would hide a missing role behind another role's SOP
        return None, None, "no exact role-library template (empty how-to.md fills only from an exact one)"
    by_dept = crw._build_library_index(skill_dir)
    key = crw._clean_role_key(title, "and")

    def best(pool, floor):
        # pool: {normalized_key: role_entry}
        hit = difflib.get_close_matches(key, list(pool), n=1, cutoff=floor)
        return pool[hit[0]] if hit else None

    same = by_dept.get(crw.normalize_dept(dept_slug), {})
    entry, how = (best(same, cutoff), "nearest-in-dept") if same else (None, None)
    if entry is None:
        everything = {}
        for d in sorted(by_dept):
            for k, e in by_dept[d].items():
                everything.setdefault(k, e)
        entry, how = best(everything, library_cutoff), "nearest-in-library"
    if entry is None:
        entry, how = alias_template(title, dept_slug, slug_hint, skill_dir)
    if entry is None:
        return None, None, f"no comparable template (dept >= {cutoff}, library >= {library_cutoff})"
    doc = skill_dir / entry.get("path", "")
    if not doc.is_file():
        doc = skill_dir / "templates" / "role-library" / entry["dept"] / f"{entry['slug']}.md"
    return (doc, entry, how) if doc.is_file() else (None, None, "template file missing")


def fill_one(dept_dir, role_dir, cutoff, apply, library_cutoff=0.85, title=None):
    title = title or role_title(role_dir)
    doc, entry, how = nearest_template(title, dept_dir.name, cutoff, library_cutoff,
                                       slug_hint=role_dir.name, exact_only=is_empty(role_dir / "how-to.md"))
    if not doc:
        return False, how
    dept_name = dept_dir.name.replace("-", " ").title()
    filled = crw.fill_tokens(doc.read_text(encoding="utf-8"), title, dept_name, False, role_entry=entry)
    if len(filled.encode("utf-8")) < MIN_BYTES:
        return False, f"template {entry['dept']}/{entry['slug']} fills below {MIN_BYTES}B"
    header = (f"<!-- workforce-provenance: source=role-library role-slug={entry.get('slug', '?')} "
              f"dept={entry.get('dept', '?')} content_sha={entry.get('content_sha', 'sha256:UNKNOWN')} "
              f"content_version={entry.get('content_version', '?')} "
              f"instantiated={datetime.now(timezone.utc).strftime('%Y-%m-%d')} "
              f"generator=fill-pending-howtos.py match={how} filled-for={role_dir.name} -->\n")
    if apply:
        how_to = role_dir / "how-to.md"
        if not (is_pending(how_to) or is_routed(how_to) or is_empty(how_to)):
            # filled meanwhile: never overwrite real content
            return False, "no longer pending/routed"
        tmp = how_to.with_name(f".how-to.md.tmp-{os.getpid()}")
        tmp.write_text(header + filled, encoding="utf-8")
        os.replace(tmp, how_to)
    return True, f"{how}: {entry['dept']}/{entry['slug']}"


def routed_role_dirs(sop_needed_path, departments_dir, depts=None):
    """Yield (record, dept_dir, role_dir) for open SOP-NEEDED.json records.

    Resolves each record's role folder from the record's role_folder field,
    falling back to a slug glob under departments_dir.
    """
    records = load_sop_needed(sop_needed_path)
    if records is None:
        return [], []
    out = []
    for rec in records:
        if rec.get("status") == "authored":
            continue
        dept_slug = rec.get("department", "")
        if depts and dept_slug not in depts:
            continue
        role_dir = None
        rf = rec.get("role_folder", "")
        if rf and Path(rf).is_dir():
            role_dir = Path(rf)
        elif departments_dir:
            real = next((r for d, s, r in iter_specialties(departments_dir)
                         if s == dept_slug or d == dept_slug), None)
            cands = sorted(real.glob(
                f"*{crw.slugify(rec.get('role', ''))}*")) if real else []
            role_dir = cands[0] if cands else None
        if not role_dir:
            continue
        dept_dir = role_dir.parent
        how_to = role_dir / "how-to.md"
        if how_to.is_file() and is_routed(how_to):
            out.append((rec, dept_dir, role_dir))
    return out, records


def default_departments_dir():
    try:
        from detect_platform import get_openclaw_paths  # noqa: E402
        company = get_openclaw_paths().get("company_dir")
    except (Exception, SystemExit):
        company = None
    return Path(company) / "departments" if company else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--departments-dir")
    ap.add_argument("--dept", action="append", help="only these department folders (repeatable)")
    ap.add_argument("--cutoff", type=float, default=0.6)
    ap.add_argument("--library-cutoff", type=float, default=0.85)
    ap.add_argument("--sop-needed",
                    help="path to SOP-NEEDED.json (default: <company>/SOP-NEEDED.json)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    ddir = Path(a.departments_dir) if a.departments_dir else default_departments_dir()
    if not ddir or not ddir.is_dir():
        print("ERROR: departments dir not found (pass --departments-dir)", file=sys.stderr)
        return 2

    # v25.4.0: primary input is SOP-NEEDED.json (routed records).
    sop_needed_path = a.sop_needed
    if not sop_needed_path:
        _company = ddir.parent
        _cand = _company / "SOP-NEEDED.json"
        if _cand.is_file():
            sop_needed_path = str(_cand)
    routed, records = ([], [])
    if sop_needed_path and Path(sop_needed_path).is_file():
        routed, records = routed_role_dirs(sop_needed_path, ddir, set(a.dept or []))

    left = 0
    # Legacy PENDING stubs (pre-v25.4.0 installs) — unchanged behavior.
    roles = pending_roles(ddir, set(a.dept or []))
    for dept_dir, role_dir in roles:
        ok, why = fill_one(dept_dir, role_dir, a.cutoff, a.apply, a.library_cutoff)
        if not ok:
            left += 1
        verb = ("FILLED" if a.apply else "WOULD FILL") if ok else "STILL PENDING"
        print(f"[fill-pending-howtos] {verb} {dept_dir.name}/{role_dir.name} ({why})")

    # Routed records from SOP-NEEDED.json — fill + mark authored.
    for rec, dept_dir, role_dir in routed:
        ok, why = fill_one(dept_dir, role_dir, a.cutoff, a.apply,
                           a.library_cutoff, title=rec.get("role", ""))
        if not ok:
            left += 1
        else:
            if a.apply:
                rec["status"] = "authored"
                rec["authored_at"] = datetime.now(timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
                rec["authored_via"] = "deterministic-fill"
        verb = ("FILLED" if a.apply else "WOULD FILL") if ok else "STILL ROUTED"
        print(f"[fill-pending-howtos] {verb} {rec.get('id')} "
              f"{dept_dir.name}/{role_dir.name} ({why})")
    if a.apply and sop_needed_path and records:
        save_sop_needed(sop_needed_path, records)

    total = len(roles) + len(routed)
    print(f"[fill-pending-howtos] {total} open role(s) "
          f"({len(roles)} legacy-pending, {len(routed)} routed); "
          f"{total - left} {'filled' if a.apply else 'fillable'}; "
          f"{left} need authoring"
          + ("" if a.apply else " -- DRY RUN, nothing written (use --apply)"))
    return 3 if left else 0


if __name__ == "__main__":
    sys.exit(main())
