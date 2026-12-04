#!/usr/bin/env python3
"""Department group loader for the AI Workforce Blueprint.

Reads the ten committed fragments in department-groups.d/ and exposes
department_of(identity) and specialties_of(department_id). The generated
department-groups.json is the single lookup source; --regen rebuilds it and
--check verifies the committed bytes.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRAGMENTS_DIR = ROOT / "department-groups.d"
OUTPUT = ROOT / "department-groups.json"

# The two verified aliases resolve before lookup (master document section 2).
ALIASES = {
    "billing": "billing-finance",
    "legal-compliance": "legal",
}

LISTS = ("specialties", "industry", "library_only", "compatibility")

_groups = None


def _build():
    data = {"aliases": dict(ALIASES), "departments": {}}
    for path in sorted(FRAGMENTS_DIR.glob("*.json")):
        frag = json.loads(path.read_text(encoding="utf-8"))
        data["departments"][frag["id"]] = frag
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _groups_data():
    global _groups
    if _groups is None:
        _groups = json.loads(OUTPUT.read_text(encoding="utf-8"))
    return _groups


def _lookup():
    table = {}
    for dept_id, dept in _groups_data()["departments"].items():
        for name in LISTS:
            for identity in dept.get(name, []):
                if identity in table and table[identity] != dept_id:
                    raise ValueError(
                        "identity %r has two homes: %s and %s"
                        % (identity, table[identity], dept_id)
                    )
                table[identity] = dept_id
    return table


def department_of(identity):
    """Return the department id, or "custom" when the identity is unknown."""
    identity = ALIASES.get(identity, identity)
    return _lookup().get(identity, "custom")


def specialties_of(dept_id):
    """Return the department's standard specialties (empty when unknown)."""
    dept = _groups_data()["departments"].get(dept_id)
    return list(dept["specialties"]) if dept else []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--regen", action="store_true", help="rebuild department-groups.json")
    group.add_argument("--check", action="store_true", help="verify the committed file")
    args = parser.parse_args(argv)

    expected = _build()

    if args.regen:
        OUTPUT.write_bytes(expected)
        print("wrote %s" % OUTPUT)
        return 0

    if not OUTPUT.exists():
        print("missing %s" % OUTPUT)
        return 1
    actual = OUTPUT.read_bytes()
    if actual != expected:
        print("department-groups.json is not current; run --regen")
        return 1
    print("department-groups.json is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
