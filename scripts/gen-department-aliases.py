#!/usr/bin/env python3
"""Generate 23-ai-workforce-blueprint/department-aliases.json (Fable Dec 21 E1).

One alias file every Skill 23 reader loads instead of keeping its own table.
It is built from every name table in the repository:

  * department-groups.json `aliases`
  * department-naming-map.json (mandatory, vertical_packs, deprecated)
  * shared-utils/canonical_slug.py ALIAS_MAP (the Command Center
    src/lib/routing/canonical-slug.ts ALIAS_MAP mirror; the nine TS-only
    entries are listed in CC_ALIAS_EXTRAS below)
  * build-workforce.py CANONICAL_ID_ALIASES, CANONICAL_VARIANT_SLUGS,
    SEMANTIC_OVERLAP_KEYWORDS, SEMANTIC_OVERLAP_KEYWORDS_VERTICAL,
    LEGACY_DEPT_ALIASES
  * department-floor.py CANONICAL_VARIANT_SLUGS
  * create_role_workspaces.py _LIBRARY_DEPT_ALIASES
  * sop_boundary_gate.py _CANONICAL_ALIASES
  * core-company-convert.py _GOVERNING_ALIASES, _GOVERNING_SPEC_ALIASES
  * the names proven by the Dec 21 consolidation lessons (EVIDENCE below;
    box-free reasons only, no client names in shipped files)

Output shape (PLAN E1):
  version, strip_prefixes, strip_suffixes, strip_trailing_number,
  junk_names, junk_id_patterns, aliases, _source, _tables

  aliases  name -> specialty or group id (a name department_for_specialty does
           not already know; native names need no alias)
  _source  name -> box-free reason it is in the map
  _tables  the original script tables verbatim, so each script's old constant
           is a VIEW of this one file (callers do not change)

Usage:
  python3 scripts/gen-department-aliases.py           # write the file
  python3 scripts/gen-department-aliases.py --check   # exit 1 when stale
  python3 scripts/gen-department-aliases.py --stdout  # print the bytes
"""
import argparse
import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "23-ai-workforce-blueprint"
SCRIPTS = SKILL / "scripts"
OUTPUT = SKILL / "department-aliases.json"

STRIP_PREFIXES = ["dept-", "cc-", "healer-", "brainstorming-buddy-"]
STRIP_SUFFIXES = ["-dept"]
STRIP_TRAILING_NUMBER = True
JUNK_NAMES = ["departments", "company", "total-departments", "total-roles",
              "memory", "identity-archive", "no-custom-teams", "runs"]
JUNK_ID_PATTERNS = ["-bak(-|$)", "-backup(-|$)", "-copy(-|$)", "-old$",
                    "-v[0-9]+$", "[0-9]{8}"]

# Script tables kept verbatim for the legacy constants' views. Pre-conversion
# they are AST literals in the scripts; once the scripts are views of this file
# the committed _tables is authoritative.
SCRIPT_TABLES = [
    ("build-workforce:CANONICAL_ID_ALIASES", "build-workforce.py", "CANONICAL_ID_ALIASES"),
    ("build-workforce:CANONICAL_VARIANT_SLUGS", "build-workforce.py", "CANONICAL_VARIANT_SLUGS"),
    ("build-workforce:SEMANTIC_OVERLAP_KEYWORDS", "build-workforce.py", "SEMANTIC_OVERLAP_KEYWORDS"),
    ("build-workforce:SEMANTIC_OVERLAP_KEYWORDS_VERTICAL", "build-workforce.py",
     "SEMANTIC_OVERLAP_KEYWORDS_VERTICAL"),
    ("build-workforce:LEGACY_DEPT_ALIASES", "build-workforce.py", "LEGACY_DEPT_ALIASES"),
    ("department-floor:CANONICAL_VARIANT_SLUGS", "department-floor.py", "CANONICAL_VARIANT_SLUGS"),
    ("create_role_workspaces:_LIBRARY_DEPT_ALIASES", "create_role_workspaces.py",
     "_LIBRARY_DEPT_ALIASES"),
    ("sop_boundary_gate:_CANONICAL_ALIASES", "sop_boundary_gate.py", "_CANONICAL_ALIASES"),
    ("core-company-convert:_GOVERNING_ALIASES", "core-company-convert.py", "_GOVERNING_ALIASES"),
    ("core-company-convert:_GOVERNING_SPEC_ALIASES", "core-company-convert.py",
     "_GOVERNING_SPEC_ALIASES"),
]

# Entries only the Command Center src/lib/routing/canonical-slug.ts ALIAS_MAP
# carries (its Python mirror shared-utils/canonical_slug.py lacks these nine).
CC_ALIAS_EXTRAS = {
    "finance-accounting": "accounting",
    "bookkeeping": "accounting",
    "comms": "communications",
    "communication": "communications",
    "operations": "operations",
    "hr": "hr",
    "it": "it",
    "creative": "creative",
    "security": "security",
}

# Names proven by the Dec 21 consolidation lessons: name -> (target, box-free reason).
EVIDENCE = {
    "client-success": ("customer-support",
                       "variant slug of customer-support proven by department-floor"),
    "app": ("app-development",
            "short form of app-development recorded in a build state departmentRenames entry"),
    "web": ("web-development",
            "web-development variant named by the Command Center alias map and department-floor"),
    "tech": ("openclaw-maintenance",
             "recorded departmentRenames entry tech -> openclaw-maintenance"),
    "government-contracting": ("sales",
                               "contracting work folded into the sales & partnerships group"),
    "partnerships-bd": ("sales",
                        "partnerships / business-development work belongs to the sales group"),
    "finance-ops": ("billing-finance",
                    "variant slug of billing-finance"),
    "client-acquisition": ("sales",
                           "client acquisition is the sales department"),
    "marketing-support": ("marketing",
                          "marketing support work belongs to marketing"),
    "finance": ("billing-finance",
                "variant slug of billing-finance"),
    "web-funnel": ("web-development",
                   "recorded mappedLegacy web-funnel -> web-development"),
    "partnerships": ("sales",
                     "partnerships is the sales & partnerships group"),
    "content": ("marketing",
                "content work belongs to marketing"),
    "fish-audio": ("creative-media",
                   "skill folder name used as a department; audio lives in creative-media"),
    "facebook": ("social-media",
                 "shipped role turned into a department; social media owns it"),
    "financial": ("billing-finance",
                  "shipped role turned into a department; finance owns it"),
    "ghl": ("crm",
            "GoHighLevel automation is CRM / Convert-and-Flow work"),
    "agent-manager": ("operations-delivery",
                      "system word registered as a department; operations owns it"),
    "heartbeat": ("customer-success",
                  "system word registered as a department; routed to customer success"),
    "tax": ("billing-finance",
            "tax is a billing-finance overlap keyword"),
    "risk-compliance": ("legal",
                        "legal variant risk-compliance"),
    "client-coaches": ("operations-delivery",
                       "shipped vertical-pack id; operations-delivery owns it"),
    "course-creator": ("operations-delivery",
                       "shipped vertical-pack id; operations-delivery owns it"),
    "community-management": ("marketing-growth",
                             "shipped vertical-pack id; marketing-growth owns it"),
    "general-purpose": ("general-task",
                        "numbered general-purpose-N scaffolding ids belong to the general head"),
    "personal": ("personal-assistant",
                 "numbered personal-N scaffolding ids belong to the personal-assistant head"),
    "exec-leadership": ("leadership-planning",
                        "executive leadership belongs to leadership-planning"),
    "video-editing": ("video",
                      "video variant video-editing"),
    "client-experience": ("customer-support",
                          "customer-support overlap keyword client experience"),
    "deep-research": ("research",
                      "role-library deep research work belongs to the research specialty"),
    "web-design": ("web-development",
                   "role-library web design work belongs to web-development"),
    "content-creative": ("creative-media",
                         "content/creative work belongs to creative-media"),
    "delivery": ("operations-delivery",
                 "recorded custom slug folded into operations-delivery"),
    "leadership-strategy": ("leadership-planning",
                            "recorded custom slug folded into leadership-planning"),
}

# Table precedence when a name appears in several tables (plan rule order:
# department-groups and naming map first, build-workforce next, ...).
TABLE_ORDER = [
    "department-groups:aliases",
    "department-naming-map:mandatory",
    "department-naming-map:vertical_packs",
    "department-naming-map:deprecated",
    "build-workforce:CANONICAL_ID_ALIASES",
    "build-workforce:CANONICAL_VARIANT_SLUGS",
    "department-floor:CANONICAL_VARIANT_SLUGS",
    "create_role_workspaces:_LIBRARY_DEPT_ALIASES",
    "sop_boundary_gate:_CANONICAL_ALIASES",
    "core-company-convert:_GOVERNING_ALIASES",
    "core-company-convert:_GOVERNING_SPEC_ALIASES",
    "shared-utils:ALIAS_MAP",
    "cc:ALIAS_MAP",
    "build-workforce:SEMANTIC_OVERLAP_KEYWORDS",
    "build-workforce:SEMANTIC_OVERLAP_KEYWORDS_VERTICAL",
    "build-workforce:LEGACY_DEPT_ALIASES",
    "proven",
]
KIND_RANK = {"specialty": 0, "id": 1, "industry": 2, "library_only": 3,
             "compatibility": 4}


def _literal(path, name):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return ast.literal_eval(node.value)
    raise KeyError("%s not found in %s" % (name, path))


def _script_table(table_id, filename, attr):
    """The table's original value: AST literal, else the module's view."""
    path = SCRIPTS / filename
    try:
        return _literal(path, attr)
    except (KeyError, ValueError, SyntaxError):
        pass
    spec = importlib.util.spec_from_file_location(
        "gen_alias_" + re.sub(r"\W", "_", filename), str(path))
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCRIPTS))
    spec.loader.exec_module(module)
    return getattr(module, attr)


def _script_tables(existing):
    committed = (existing or {}).get("_tables") if isinstance(existing, dict) else None
    tables = {}
    for table_id, filename, attr in SCRIPT_TABLES:
        if isinstance(committed, dict) and table_id in committed:
            tables[table_id] = committed[table_id]
        else:
            tables[table_id] = _script_table(table_id, filename, attr)
    return tables


def _groups_table():
    return json.loads((SKILL / "department-groups.json").read_text(encoding="utf-8"))


def _raw_kind(groups, name):
    """(group id, canonical name, kind) for a name in department-groups alone.

    Follows the table's two verified aliases to the specialty they name.
    """
    low = str(name).strip().lower()
    for dept_id, dept in (groups.get("departments") or {}).items():
        if low == str(dept_id).lower():
            return dept_id, str(dept_id), "id"
        for key, kind in (("specialties", "specialty"), ("industry", "industry"),
                          ("library_only", "library_only"),
                          ("compatibility", "compatibility")):
            for candidate in dept.get(key) or []:
                if low == str(candidate).lower():
                    return dept_id, str(candidate), kind
    for alias, target in (groups.get("aliases") or {}).items():
        if low == str(alias).lower():
            return _raw_kind(groups, target)
    return None


def _canonical_value(raw):
    """A table value as a department name: strip the suggested-roles suffix."""
    value = str(raw).strip().lower()
    if value.endswith("-suggested-roles.md"):
        value = value[: -len("-suggested-roles.md")]
    return value


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")


def _sources(groups, naming, tables):
    """[(name, value, table_id)] every name table entry, in plan order."""
    pairs = []

    def add(name, value, table_id):
        name = str(name).strip().lower()
        if name:
            pairs.append((name, str(value).strip().lower(), table_id))

    for alias, target in (groups.get("aliases") or {}).items():
        add(alias, target, "department-groups:aliases")
    for key in naming.get("mandatory") or {}:
        add(key, key, "department-naming-map:mandatory")
    for pack, info in (naming.get("vertical_packs") or {}).items():
        for row in (info or {}).get("auto_add_departments") or []:
            if isinstance(row, dict) and row.get("id"):
                add(row["id"], row["id"], "department-naming-map:vertical_packs")
    for key in naming.get("deprecated") or {}:
        add(key, key, "department-naming-map:deprecated")
    # CANONICAL_ID_ALIASES and LEGACY_DEPT_ALIASES are keyed canonical -> legacy:
    # the alias side is the canonical id (swap direction for the name map).
    for canonical, legacy in tables["build-workforce:CANONICAL_ID_ALIASES"].items():
        add(legacy, canonical, "build-workforce:CANONICAL_ID_ALIASES")
    for canonical, variants in tables["build-workforce:CANONICAL_VARIANT_SLUGS"].items():
        for variant in variants:
            add(variant, canonical, "build-workforce:CANONICAL_VARIANT_SLUGS")
    for canonical, variants in tables["department-floor:CANONICAL_VARIANT_SLUGS"].items():
        for variant in variants:
            add(variant, canonical, "department-floor:CANONICAL_VARIANT_SLUGS")
    for key, library_dept in tables["create_role_workspaces:_LIBRARY_DEPT_ALIASES"].items():
        add(key, library_dept, "create_role_workspaces:_LIBRARY_DEPT_ALIASES")
    for key, target in tables["sop_boundary_gate:_CANONICAL_ALIASES"].items():
        add(key, target, "sop_boundary_gate:_CANONICAL_ALIASES")
    for table_id in ("core-company-convert:_GOVERNING_ALIASES",
                     "core-company-convert:_GOVERNING_SPEC_ALIASES"):
        for key, library_dept in tables[table_id].items():
            # the governing tables are dept -> library folder; the alias side
            # is the library folder (billing -> billing-finance, ...)
            add(library_dept, key, table_id)
            add(key, key, table_id)
    for key, canonical in _literal(REPO / "shared-utils" / "canonical_slug.py", "ALIAS_MAP").items():
        add(key, canonical, "shared-utils:ALIAS_MAP")
    for key, canonical in CC_ALIAS_EXTRAS.items():
        add(key, canonical, "cc:ALIAS_MAP")
    for canonical, keywords in tables["build-workforce:SEMANTIC_OVERLAP_KEYWORDS"].items():
        for keyword in keywords:
            add(keyword, canonical, "build-workforce:SEMANTIC_OVERLAP_KEYWORDS")
    for target, keywords in tables["build-workforce:SEMANTIC_OVERLAP_KEYWORDS_VERTICAL"].items():
        for keyword in keywords:
            add(keyword, target, "build-workforce:SEMANTIC_OVERLAP_KEYWORDS_VERTICAL")
    for legacy, filename in tables["build-workforce:LEGACY_DEPT_ALIASES"].items():
        add(legacy, _canonical_value(filename), "build-workforce:LEGACY_DEPT_ALIASES")
    for name, (target, _why) in EVIDENCE.items():
        add(name, target, "proven")
    return pairs


def _target(groups, value):
    """(group id, canonical name, kind) a table value resolves to, or None."""
    low = _canonical_value(value)
    if "-v[0-9]" in low:
        return None
    raw = _raw_kind(groups, low)
    if raw:
        return raw
    # library folder spellings that only a library alias knows (billing etc.)
    for alias, target in (groups.get("aliases") or {}).items():
        if low == str(alias).lower():
            return _raw_kind(groups, target)
    return None


def build():
    existing = None
    if OUTPUT.is_file():
        try:
            existing = json.loads(OUTPUT.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
    groups = _groups_table()
    naming = json.loads((SKILL / "department-naming-map.json").read_text(encoding="utf-8"))
    tables = _script_tables(existing)
    pairs = _sources(groups, naming, tables)

    # name -> {table_id: [targets]}
    by_name = {}
    order = {tid: i for i, tid in enumerate(TABLE_ORDER)}
    for name, value, table_id in pairs:
        by_name.setdefault(name, {}).setdefault(table_id, []).append(value)

    aliases = {}
    reasons = {}

    def resolved_options(name):
        out = []
        for table_id, values in by_name.get(name, {}).items():
            for value in values:
                got = _target(groups, value)
                if got is None:
                    raise SystemExit("alias source %s -> %r (%s) does not resolve"
                                     % (name, value, table_id))
                out.append((table_id, value, got))
        return out

    for name in sorted(by_name):
        options = resolved_options(name)
        groups_seen = {got[0] for _t, _v, got in options}
        native = _raw_kind(groups, name)
        if len(groups_seen) > 1:
            # A shipped department name (devops) outranks an overlap keyword
            # aimed at another group: department_for_specialty answers first.
            if native is None or native[0] not in groups_seen:
                raise SystemExit("alias %r maps to two groups: %s"
                                 % (name, sorted(groups_seen)))
            options = [opt for opt in options if opt[2][0] == native[0]]
            groups_seen = {native[0]}
        if native is not None and native[0] in groups_seen:
            # department_for_specialty already resolves this name to the same
            # group: the resolver never reaches the alias table for it.
            continue
        # choose the canonical target: highest-precedence source, then the
        # most specific kind (specialty before group id before compatibility).
        options.sort(key=lambda item: (order.get(item[0], 99),
                                       KIND_RANK.get(item[2][2], 9),
                                       item[2][1]))
        _tid, _val, (group_id, canonical, _kind) = options[0]
        for key in (name, _slug(name)):
            if not key:
                continue
            if _raw_kind(groups, key) is not None:
                continue  # never shadow a shipped name
            aliases.setdefault(key, canonical)
        # reason: evidence why first, else the originating table
        if name in EVIDENCE:
            reasons[name] = EVIDENCE[name][1]
        else:
            first = options[0]
            reasons[name] = "%s -> %s" % (first[0], first[2][1])
    # every alias key's value resolves; every key that is itself a known name
    # agrees with its group
    for key, value in aliases.items():
        got = _target(groups, value)
        if got is None:
            raise SystemExit("alias %r -> %r does not resolve" % (key, value))
        native = _raw_kind(groups, key)
        if native is not None and native[0] != got[0]:
            raise SystemExit("alias %r maps to two groups: %s vs %s"
                             % (key, native[0], got[0]))
    # _source covers every alias key plus every evidence name
    source = {}
    for key in sorted(set(aliases) | set(EVIDENCE) | set(reasons)):
        if key in EVIDENCE:
            source[key] = EVIDENCE[key][1]
        elif key in reasons:
            source[key] = reasons[key]
        elif key in aliases:
            source[key] = "alias of %s" % aliases[key]
    data = {
        "version": 1,
        "strip_prefixes": STRIP_PREFIXES,
        "strip_suffixes": STRIP_SUFFIXES,
        "strip_trailing_number": STRIP_TRAILING_NUMBER,
        "junk_names": JUNK_NAMES,
        "junk_id_patterns": JUNK_ID_PATTERNS,
        "aliases": dict(sorted(aliases.items())),
        "_source": source,
        "_tables": tables,
    }
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--stdout", action="store_true")
    args = parser.parse_args(argv)
    expected = build()
    if args.stdout:
        sys.stdout.buffer.write(expected)
        return 0
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_bytes() != expected:
            print("department-aliases.json is not current; run scripts/gen-department-aliases.py")
            return 1
        print("department-aliases.json is current")
        return 0
    OUTPUT.write_bytes(expected)
    print("wrote %s" % OUTPUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
