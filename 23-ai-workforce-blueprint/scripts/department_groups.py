#!/usr/bin/env python3
"""Department group loader for the AI Workforce Blueprint.

Reads the eleven committed fragments in department-groups.d/ and exposes
department_of(identity) and specialties_of(department_id). The generated
department-groups.json is the single lookup source; --regen rebuilds it and
--check verifies the committed bytes.

Eleven departments: the ten consolidated ones plus ``general`` (CORE-02). Each
fragment also carries ``agent`` (its head's id) and ``soul`` (three standards
and one voice line) beside the charter and boundary lines.

``department_of`` answers the PHYSICAL question — which folder a specialty lives
in — because that is what every caller of it does (department_layout, the move
planner, the build's ensure_specialty_dirs). General Task belongs to the General
department in the table but its folder never moves: on an existing box it stays
at ``operations-delivery/general-task/``. PHYSICAL_HOME below says so once, so
the move planner sees zero moves and every old path keeps resolving.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRAGMENTS_DIR = ROOT / "department-groups.d"
# The main (CEO) agent is a top-level role ABOVE the departments, never one of
# them. Its fragment lives beside, not inside, the eleven department fragments.
CEO_FRAGMENT = FRAGMENTS_DIR / "top-level" / "ceo.json"
OUTPUT = ROOT / "department-groups.json"

# The two verified aliases resolve before lookup (master document section 2).
ALIASES = {
    "billing": "billing-finance",
    "legal-compliance": "legal",
}

LISTS = ("specialties", "industry", "library_only", "compatibility")

# Where a general identity's FOLDER lives when it differs from its department in
# the table. General Task is the General department's specialty in every reader
# that answers "who owns this work", and stays physically under
# operations-delivery on every box: CORE-02 adds no folder move, so a tree
# already in the ten-department layout has zero planned moves and an unchanged
# completion hash, and the existing dept-general-task agent is untouched.
PHYSICAL_HOME = {
    "general-task": "operations-delivery",
}

_groups = None


def _build():
    data = {"aliases": dict(ALIASES), "departments": {}}
    for path in sorted(FRAGMENTS_DIR.glob("*.json")):
        frag = json.loads(path.read_text(encoding="utf-8"))
        data["departments"][frag["id"]] = frag
    # The CEO routes to every department head: derived, so it cannot drift.
    ceo = json.loads(CEO_FRAGMENT.read_text(encoding="utf-8"))
    ceo["routes_to"] = sorted(d["agent"] for d in data["departments"].values())
    data["ceo"] = ceo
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


def normalise_identity(name):
    """The spelling-insensitive key for one folder/identity name.

    F-01: a client folder is named by people, not by the naming map. The same
    department arrives as ``Presentations``, ``sales-dept``, ``dept-sales`` or
    ``social_media``. Lower-case, ``_`` to ``-``, strip a trailing ``-dept`` and
    a leading ``dept-`` so every spelling resolves to its real department.
    """
    identity = str(name).strip().lower().replace("_", "-")
    if identity.endswith("-dept"):
        identity = identity[: -len("-dept")]
    if identity.startswith("dept-"):
        identity = identity[len("dept-"):]
    return identity


def department_of(identity):
    """Return the PHYSICAL department a specialty's folder lives in.

    "custom" when the identity is unknown. A general identity answers its
    PHYSICAL_HOME (operations-delivery) so no reader concludes the folder moved.
    """
    identity = ALIASES.get(identity, identity)
    identity = normalise_identity(identity)
    if identity in _groups_data()["departments"]:
        # A department id is its own department. Without this a build calling
        # department_of("sales-partnerships") got "custom" and moved the
        # department container into a custom/ folder (F-01 change 4).
        return identity
    return PHYSICAL_HOME.get(identity) or _lookup().get(identity, "custom")


def ceo_identities():
    """Identities the main (CEO) agent owns; their FOLDERS stay in physical_home."""
    return list(_groups_data().get("ceo", {}).get("identities", []))


def owner_of(identity):
    """Return the department that OWNS this identity's work, or "custom".

    The CEO's own identities (master-orchestrator, ai-ceo) answer "ceo": the
    work belongs to the main agent, not to Leadership & Planning.

    The table answer: General Task is owned by ``general``. department_of answers
    where the folder lives; this answers who is accountable for the work. Both
    are needed because the two differ for general-task only.
    """
    identity = ALIASES.get(identity, identity)
    identity = normalise_identity(identity)
    if identity in _groups_data()["departments"]:
        return identity
    if identity in ceo_identities():
        return "ceo"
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
