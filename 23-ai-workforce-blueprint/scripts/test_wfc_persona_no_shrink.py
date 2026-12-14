#!/usr/bin/env python3
"""test_wfc_persona_no_shrink.py -- Trevor's binding NO-SHRINK rule for personas.

No persona pool may be narrower than it was on ANY earlier ref. For EVERY team
key the selector knows, on EVERY task category, the Stage-B pool of the working
tree must be a SUPERSET of the Stage-B pool of:

  * d8887feba^   (before the Dec 4 specialty-coverage shrink)
  * fb93103a     (before PR #4028)
  * 76d23b461    (main with PR #4028 merged, before this fix)

Each old selector is loaded with `git archive` into a temp dir (its own sibling
helper modules come along), then its own `_category_filter` is run against the
shipped persona-categories.json. The P-01 gains are also asserted: a formerly
leadership-only craft team keeps a craft-sized pool.

Run:  python3 23-ai-workforce-blueprint/scripts/test_wfc_persona_no_shrink.py [--table]
Exit 0 pass, 1 fail. `--table` prints the per-team before/after markdown table.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SEL_REL = "23-ai-workforce-blueprint/scripts/persona-selector-v2.py"
REFS = [
    ("d8887feba^", "d8887feba^"),
    ("fb93103a", "fb93103a"),
    ("main-76d23b461", "76d23b461"),
]
CATS_PATH = REPO / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json"

failures: list = []


def check(ok: bool, msg: str) -> None:
    if not ok:
        failures.append(msg)
        print("FAIL: " + msg)


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True,
                                   stderr=subprocess.STDOUT)


def ensure_ref(ref: str) -> None:
    try:
        git("cat-file", "-e", ref + "^{commit}")
        return
    except subprocess.CalledProcessError:
        pass
    try:
        git("fetch", "--quiet", "origin", ref.rstrip("^"))
        git("cat-file", "-e", ref + "^{commit}")
    except subprocess.CalledProcessError:
        pass


def load_module(selector_path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(selector_path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_ref(label: str, ref: str, tmp: Path):
    ensure_ref(ref)
    dest = tmp / label.replace("^", "_caret")
    dest.mkdir(parents=True)
    tar = subprocess.run(
        ["git", "-C", str(REPO), "archive", ref, "23-ai-workforce-blueprint/scripts",
         "23-ai-workforce-blueprint/department-groups.json", "shared-utils"],
        capture_output=True)
    if tar.returncode != 0:
        check(False, "cannot archive ref %s: %s" % (ref, tar.stderr.decode()[:200]))
        return None
    subprocess.run(["tar", "-x", "-C", str(dest)], input=tar.stdout, check=True)
    return load_module(dest / SEL_REL, "sel_" + label.replace("^", "_c").replace("-", "_"))


def team_keys(mods: list) -> list:
    keys = set()
    for m in mods:
        keys |= set(getattr(m, "DEPT_DOMAIN_TAGS", {}))
    try:
        idx = json.loads((REPO / "23-ai-workforce-blueprint" / "department-groups.json")
                         .read_text(encoding="utf-8"))
        for dept_id, g in (idx.get("departments") or {}).items():
            keys.add(dept_id)
            for k in ("specialties", "library_only", "compatibility", "industry"):
                keys |= {x for x in (g.get(k) or []) if isinstance(x, str)}
    except Exception:
        pass
    try:
        ri = json.loads((REPO / "23-ai-workforce-blueprint" / "templates" / "role-library"
                         / "_index.json").read_text(encoding="utf-8"))
        deps = ri.get("departments") or []
        for d in (deps.values() if isinstance(deps, dict) else deps):
            s = d.get("slug") or d.get("id") if isinstance(d, dict) else d
            if isinstance(s, str):
                keys.add(s)
    except Exception:
        pass
    keys.add("a-brand-new-custom-team")  # an unknown team must stay unfiltered
    return sorted(keys)


def pool(mod, team: str, cat: str, cats: dict, allp: list) -> set:
    mod.infer_task_category = lambda _t, _c=cat: _c
    return set(mod._category_filter(list(allp), team, "task", cats))


def main() -> int:
    os.environ["HOME"] = tempfile.mkdtemp(prefix="nshome-")
    cats = json.loads(CATS_PATH.read_text(encoding="utf-8"))
    allp = sorted(cats["personas"])
    check(len(allp) >= 100, "persona catalog unexpectedly small: %d" % len(allp))
    new = load_module(HERE / "persona-selector-v2.py", "sel_new")
    tmp = Path(tempfile.mkdtemp(prefix="nsrefs-"))
    olds = [(lbl, load_ref(lbl, ref, tmp)) for lbl, ref in REFS]
    olds = [(l, m) for l, m in olds if m is not None]
    check(len(olds) == len(REFS), "not every reference selector could be loaded")
    keys = team_keys([new] + [m for _, m in olds])
    categories = sorted(set(getattr(new, "_CATEGORY_DOMAINS", {})) | {"general"})
    rows = []
    smaller = 0
    # ROW D3 (Trevor 2026-12-09, order D3): a DEPARTMENT HEAD picks from its
    # department's personas, never the generic pool. The ten department-group ids
    # did not exist when this rule was frozen, so their historical pool was the
    # unfiltered one only because Stage B did not know them. They are not teams
    # whose history must be preserved — they are the department level itself, and
    # Trevor's later order governs them. Specialty keys keep the full rule.
    # The selector's own constant, so the two can never drift. General is not in it:
    # its head's identifier is the existing "general-task" specialty key, and the bare
    # "general" group id is not something a head is ever dispatched with.
    dept_ids = set(getattr(new, "_DEPARTMENT_GROUP_IDS", frozenset()))

    for team in keys:
        worst = None
        sizes = {}
        for cat in categories:
            n = pool(new, team, cat, cats, allp)
            for lbl, om in olds:
                o = pool(om, team, cat, cats, allp)
                if cat == "general":
                    sizes[lbl] = len(o)
                # The department level is filtered by order, not by history.
                if team in dept_ids:
                    check(len(n) < len(allp) and len(n) > 0,
                          "department head %s [%s] must keep its department pool, "
                          "never the generic one (pool=%d of %d)"
                          % (team, cat, len(n), len(allp)))
                    continue
                if not o <= n:
                    check(False, "%s [%s]: pool is narrower than %s (lost %d, e.g. %s)"
                          % (team, cat, lbl, len(o - n), sorted(o - n)[:3]))
                    worst = team
        if worst:
            smaller += 1
        rows.append((team, sizes, len(pool(new, team, "general", cats, allp))))
    # P-01 gains kept.
    by = {t: s for t, _, s in rows}
    check(by.get("copywriting", 0) >= 86, "copywriting pool %s < 86" % by.get("copywriting"))
    leadership = {p for p, i in cats["personas"].items() if "leadership" in (i.get("domain") or [])}
    pr = pool(new, "public-relations", "general", cats, allp)
    check(pr != leadership and len(pr) > len(leadership),
          "public-relations is leadership-only (%d)" % len(pr))
    # Unknown team stays unfiltered.
    check(by["a-brand-new-custom-team"] == len(allp), "unknown team must keep the full pool")
    print("teams checked: %d, categories per team: %d, teams smaller: %d"
          % (len(keys), len(categories), smaller))
    if "--table" in sys.argv:
        print("| team | " + " | ".join(l for l, _ in olds) + " | new |")
        print("|---|" + "---|" * (len(olds) + 1))
        for t, s, n in rows:
            print("| %s | %s | %d |" % (t, " | ".join(str(s.get(l, "-")) for l, _ in olds), n))
    if failures:
        print("%d failure(s)" % len(failures))
        return 1
    print("PASS: no team pool narrower than d8887feba^, fb93103a or pre-fix main")
    return 0


if __name__ == "__main__":
    sys.exit(main())
