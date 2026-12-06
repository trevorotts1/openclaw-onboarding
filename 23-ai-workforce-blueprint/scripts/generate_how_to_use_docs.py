#!/usr/bin/env python3
"""
generate_how_to_use_docs.py - write a "How to Use This Department" guide into
EVERY department in templates/role-library/.

These committed artifacts are the canonical, fully-tokenized templates: company
fields stay as {{COMPANY_NAME}} / {{GENERATION_DATE}} so there are NO client
names in the repo. The specialist content is derived from each department's REAL
roles (suggested-roles markdown), so each guide matches the specialists that
actually exist in that department.

At build time, build-workforce.py imports how_to_use_department.render_how_to_use
and writes a personalized copy (company tokens filled) into each client's
departments/<dept>/ folder.

Usage:
  python3 generate_how_to_use_docs.py            # write all departments
  python3 generate_how_to_use_docs.py --check     # verify all present + current
  python3 generate_how_to_use_docs.py <dept>      # write one department
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
ROLE_LIBRARY = os.path.join(SKILL_DIR, "templates", "role-library")
DOC_NAME = "how-to-use-this-department.md"
GROUPS_JSON = os.path.join(SKILL_DIR, "department-groups.json")

sys.path.insert(0, HERE)
import how_to_use_department as htu  # noqa: E402

try:
    import department_groups as _groups  # G-11 loader (same directory)
except ImportError:
    _groups = None

_groups_data_cache = None


def _groups_data():
    global _groups_data_cache
    if _groups_data_cache is None:
        try:
            with open(GROUPS_JSON, encoding="utf-8") as f:
                _groups_data_cache = json.load(f)
        except (OSError, ValueError):
            _groups_data_cache = {}
    return _groups_data_cache


def _department_of(dept):
    if _groups is not None:
        return _groups.department_of(dept)
    data = _groups_data()
    identity = data.get("aliases", {}).get(dept, dept)
    for dept_id, group in data.get("departments", {}).items():
        for key in ("specialties", "industry", "library_only", "compatibility"):
            if identity in group.get(key, []):
                return dept_id
    return "custom"


def _department_line(dept):
    group = _groups_data().get("departments", {}).get(_department_of(dept))
    if not group:
        return ""
    return "Part of the %s department" % group["label"]

# Departments whose how-to-use guide is authored as a static seed file rather
# than rendered from the specialist index. These departments exist in the role
# library and MUST have a guide committed (the --check gate enforces this), but
# their roster is either entirely internal-hygiene roles (healer), a routing
# layer rather than a client-facing specialist pool (master-orchestrator), or an
# operator-only escalation channel whose folder mixes real role files with
# non-role documentation (rescue-rangers: CHANGELOG-RESCUE-DEPT.md and
# RELAY-BRAIN-PATCH.md are build-log/runbook docs, not specialists, but they are
# indexed with role_type "specialist" and the renderer has no way to tell them
# apart from a real role file) -- so the renderer's output is degenerate for all
# three. Their guides are hand-crafted to be accurate and owner-facing.
# --check verifies EXISTENCE only for these departments.
STATIC_SEED_DEPTS = {
    "healer",
    "master-orchestrator",
    "rescue-rangers",
}


def _dept_folders():
    out = []
    for entry in sorted(os.listdir(ROLE_LIBRARY)):
        full = os.path.join(ROLE_LIBRARY, entry)
        if not os.path.isdir(full):
            continue
        if entry.startswith("_") or entry.startswith("."):
            continue
        out.append(entry)
    return out


def _expected_text(dept, meta_table):
    """The one canonical body for a rendered guide.

    Both the writer and --check go through this function, so the department
    label can never be present in a written guide and absent from the text
    --check compares against (Fable SF-2 / R-04).
    """
    md = htu.render_how_to_use(dept, meta_table=meta_table)
    line = _department_line(dept)
    if line:
        title, newline, rest = md.partition("\n")
        md = title + newline + newline + line + newline + rest
    return md

PREVIOUS_WORDING_MARK = "\n## Previous wording (kept word for word, not current)\n"


def _split_previous_wording(text):
    """Split a guide into (generated body, kept 'Previous wording' tail).

    The tail holds SOP lines that were superseded but must never be lost. The
    generator neither compares it nor overwrites it.
    """
    i = text.find(PREVIOUS_WORDING_MARK)
    if i < 0:
        return text, ""
    return text[:i], text[i:]


def _write_one(dept, meta_table):
    md = _expected_text(dept, meta_table)
    path = os.path.join(ROLE_LIBRARY, dept, DOC_NAME)
    if os.path.isfile(path):
        with open(path) as f:
            _, tail = _split_previous_wording(f.read())
        md = md + tail
    with open(path, "w") as f:
        f.write(md)
    return path, md


def main(argv):
    check = "--check" in argv
    positional = [a for a in argv if not a.startswith("--")]
    meta_table = htu._dept_metadata()

    depts = [positional[0]] if positional else _dept_folders()

    if check:
        missing = []
        stale = []
        unlabeled = []
        for dept in _dept_folders():
            path = os.path.join(ROLE_LIBRARY, dept, DOC_NAME)
            if not os.path.isfile(path):
                missing.append(dept)
                continue
            # Static-seed departments: existence + department-label check only.
            # Their guides are hand-crafted (the renderer produces degenerate
            # specialist sections for them) and must not be overwritten by
            # --write. A committed file is current as long as it is present,
            # non-empty, and carries the department label when it has one.
            if dept in STATIC_SEED_DEPTS:
                with open(path) as f:
                    content = f.read()
                if not content.strip():
                    missing.append(dept)
                elif _department_line(dept) and _department_line(dept) not in content:
                    unlabeled.append(dept)
                continue
            expected = _expected_text(dept, meta_table=meta_table)
            with open(path) as f:
                actual, _tail = _split_previous_wording(f.read())
            # A guide committed before the department line existed is still current:
            # release one does not regenerate the committed guides (row R-04).
            if actual not in (expected,
                              htu.render_how_to_use(dept, meta_table=meta_table)):
                stale.append(dept)
        if missing or stale or unlabeled:
            if missing:
                print("MISSING how-to-use-this-department.md:", file=sys.stderr)
                for d in missing:
                    print(f"  - {d}", file=sys.stderr)
            if unlabeled:
                print("MISSING department label (static-seed):", file=sys.stderr)
                for d in unlabeled:
                    print(f"  - {d}", file=sys.stderr)
            if stale:
                print("STALE (regenerate needed):", file=sys.stderr)
                for d in stale:
                    print(f"  - {d}", file=sys.stderr)
            print("\nFIX: python3 23-ai-workforce-blueprint/scripts/"
                  "generate_how_to_use_docs.py", file=sys.stderr)
            return 1
        all_depts = _dept_folders()
        static_count = sum(1 for d in all_depts if d in STATIC_SEED_DEPTS)
        rendered_count = len(all_depts) - static_count
        print(f"OK: all {len(all_depts)} departments have a current "
              f"{DOC_NAME} ({rendered_count} rendered, "
              f"{static_count} static-seed).")
        return 0

    written = 0
    for dept in depts:
        if dept in STATIC_SEED_DEPTS:
            path = os.path.join(ROLE_LIBRARY, dept, DOC_NAME)
            if not os.path.isfile(path):
                print(f"[how-to-use] WARNING: static-seed dept {dept} has no "
                      f"guide -- seed it from feat/how-to-use-this-department-docs "
                      f"or author one; renderer produces degenerate output for it.",
                      file=sys.stderr)
                continue
            # Keep the hand-crafted body; only ensure the department label is
            # present, inserted after the title exactly as _expected_text does.
            line = _department_line(dept)
            with open(path) as f:
                content = f.read()
            if line and line not in content:
                title, newline, rest = content.partition("\n")
                content = title + newline + newline + line + newline + rest
                with open(path, "w") as f:
                    f.write(content)
                print(f"[how-to-use] added department label to static-seed {dept}")
            else:
                print(f"[how-to-use] skipping static-seed dept {dept} "
                      f"(hand-crafted guide already present and labeled)")
            continue
        path, _ = _write_one(dept, meta_table)
        print(f"[how-to-use] wrote {path}")
        written += 1
    print(f"\n[how-to-use] {written} department guide(s) written.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
