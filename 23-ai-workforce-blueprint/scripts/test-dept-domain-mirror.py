#!/usr/bin/env python3
"""
test-dept-domain-mirror.py — persona↔matrix MIRROR-DRIFT lock (PRD §3).

Locks the invariant that persona-selector-v2.py `DEPT_DOMAIN_TAGS` (Stage-B dept
pre-qualifier) stays a faithful mirror of build-workforce.py `dept_to_domains`
(the persona-matrix / governing-personas pool author) and covers every live
department. This is the guard that stops the two sides silently re-diverging —
the failure mode that (a) left 18 canonical departments with raw_dept_tags=[]
before the 2026-07-03 coverage sync, and (b) left eight pre-canonical DEAD keys
(billing, operations, creative, hr, it, app-development, ceo, com) in the table.

WHY AST, NOT IMPORT:  the three inputs are extracted from the shipped source with
ast.literal_eval (never imported/executed), exactly like test-gate-scope-exemptions.py
extracts the real analyzer heredocs. So the test reads the SAME literals that run
in production and CANNOT drift from them — and it touches NO database, network, or
persona DB (a hard requirement: this suite must never read or write a live persona DB).

The looked-up key is ALWAYS a canonical slug: main() runs args.department through
canonical_dept_slug() before Stage B does DEPT_DOMAIN_TAGS.get(department, []), and
build-workforce resolves domains via dept_to_domains.get(dept_id, ["leadership"]) on
the same canonical dept_id. So both sides are modelled here as MAP.get(canonical_slug,
default) and compared per canonical slug.

ASSERTIONS (each also proven to FAIL on injected drift — the NO-WEAKENING block):
  T1 COVERAGE     every live _index.json department, canonicalised, resolves a
                  non-empty pool: its own DEPT_DOMAIN_TAGS entry, else the union
                  of its HOME department in department-groups.json (the same rule
                  persona-selector-v2._dept_tags() applies at runtime — P-01,
                  Fable review 2026-12-05).
  T2 NO-DEAD-KEYS every DEPT_DOMAIN_TAGS key is idempotent-canonical AND is the
                  canonical slug of some live department (no pre-canonical dead keys).
  T3 VOCAB        every tag normalises into the known domain vocabulary
                  (build-workforce's own domain set + the video-production extension).
  T4 LOCKSTEP     build-workforce's two dept_to_domains copies are byte-identical.
  T5 NO-NARROWING for every live dept, the selector pool is a SUPERSET of the matrix
                  pool — it never silently drops a domain the matrix authored — except
                  for a small, explicit, documented set of legacy divergences.
  T6 OVERLAP      for every live dept, the selector pool and the matrix pool share at
                  least one domain (the same department can never map to a fully
                  disjoint pool on the two sides).
  T7 DEPT-POOLS   each of the ten department-group identifiers and each of its
                  specialties resolves to a non-generic (non-empty) pool — a miss
                  falls to the generic [] and Stage B loses pre-qualification.
  T8 DEPT-UNION   each department identifier's pool is exactly the union of its
                  specialties' pools (Fable plan WF-07, SUP-1796414607).
  T9 GROUP-WALK   EVERY identity carried by department-groups.json (the ten ids plus
                  each group's specialties, library_only, compatibility and industry
                  lists) resolves a non-empty pool, and no identity outside
                  leadership-planning resolves to exactly ["leadership"] (P-01,
                  Fable review R-01/R-05 — the 38 leadership-only entries that
                  narrowed a craft team's pool to 36 personas).
  T10 ONE-SELECTOR every persona-selector-v2.py the repository tracks (git ls-files)
                  resolves to exactly ONE sha256 — the stale department copy F-09
                  removed can never come back and silently re-diverge.
T11 WS13-UNION  every one of the eleven department ids resolves a non-empty pool equal
                  to the union of its specialties' pools (WS13, Dec 8, order 5).
T12 FIVE-MAPS   ALL FIVE persona maps (both build-workforce dept_to_domains copies,
                  create_role_workspaces DEPT_DOMAIN_HINTS, the selector and its
                  vendored copy) carry a department row for every one of the eleven
                  ids, and that row is the union of that map's own specialties' tags.
                  WS13 item 1: "update all five persona maps in one row" — a map left
                  out is RED here, and the NO-WEAKENING block proves it.
T13 MAP-RESOLUTION every tracked persona-selector-v2.py RESOLVES its parent
                  department-groups.json (Z16, 2026-12-13). Byte-identical copies
                  passed T10 while the embedded one loaded no map at all and lost
                  every department lookup; this resolves the map per copy and
                  requires the same home answers as the canonical map.

EXIT: 0 = every assertion (incl. every NO-WEAKENING case) passed; 1 otherwise.
Usage:
  python3 test-dept-domain-mirror.py [REPO_ROOT]
"""
import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
SELECTOR = SCRIPTS / "persona-selector-v2.py"
BUILDER = SCRIPTS / "build-workforce.py"
CRW = SCRIPTS / "create_role_workspaces.py"
VENDORED_SELECTOR = (SCRIPTS.parent / "templates" / "role-library" / "presentations"
                     / "scripts" / "presentation_job" / "persona_service"
                     / "resources" / "scripts" / "persona-selector-v2.py")
INDEX = REPO / "23-ai-workforce-blueprint" / "templates" / "role-library" / "_index.json"
# The ten department identifiers and their specialties: department-groups.json is the
# single source department_layout.py reads (department_groups.OUTPUT).
GROUPS_JSON = REPO / "23-ai-workforce-blueprint" / "department-groups.json"

# canonical_dept_slug is the REAL identity contract used by the selector at runtime.
sys.path.insert(0, str(REPO / "shared-utils"))
from canonical_slug import canonical_dept_slug  # type: ignore  # noqa: E402

sys.path.insert(0, str(SCRIPTS))
import department_groups as _groups  # noqa: E402

# Where an identity's FOLDER lives when that is not its owning department
# (``general-task`` -> ``operations-delivery``). Read from the loader so this
# guard and every folder-touching reader share ONE definition.
PHYSICAL_HOME = dict(getattr(_groups, "PHYSICAL_HOME", {}))

PASS = 0
FAIL = 0


def ok(msg):
    global PASS
    PASS += 1
    print(f"  [PASS] {msg}")


def bad(msg):
    global FAIL
    FAIL += 1
    print(f"  [FAIL] {msg}")


# ── the SAME normalisation the selector applies (_norm_tag) ────────────────────
def norm(s: str) -> str:
    return re.sub(r"[/ _]+", "-", s.lower()).strip("-")


def normset(tags) -> set:
    return {norm(t) for t in (tags or [])}


# ── extract the REAL literals (no import / no execution / no DB) ────────────────
def extract_assign(path: Path, name: str):
    """Return a list of every top-level-or-nested `name = <literal>` value in path."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    found.append(ast.literal_eval(node.value))
    return found


def build_effective(BUILD: dict, slug: str) -> set:
    """Domains build-workforce assigns to canonical `slug` — a direct canonical-key
    lookup, else the HOME department entry (P-01 _dept_domains_with_home), with
    build-workforce's own ["leadership"] fallback."""
    if slug in BUILD:
        return normset(BUILD[slug])
    home = HOME_INDEX.get(slug)
    if home and home != slug and home in BUILD:
        return normset(BUILD[home])
    return normset(["leadership"])


def selector_effective(DEPT: dict, slug: str) -> set:
    """Domains persona-selector-v2._dept_tags() returns for `slug` — explicit
    entry wins, else the HOME department entry, else [] (the generic fallback)."""
    if slug in DEPT:
        return normset(DEPT[slug])
    home = HOME_INDEX.get(slug)
    if home and home != slug and home in DEPT:
        return normset(DEPT[home])
    return set()


# ── documented, tolerated legacy divergences (T5) ──────────────────────────────
# Each entry: canonical dept -> the set of matrix domains the selector intentionally
# does NOT carry. These predate the mirror doctrine (the selector reshaped one tag
# toward the craft framing) OR are deliberate selector-side reshapes:
#   web-development     — reshaped to the sales-funnel surface (U1 widen, A7-locked):
#                         added sales/copywriting/operations, dropped productivity-systems.
#   legal               — selector frames legal as ops/governance/leadership, not comms.
#   general-task        — catch-all swapped operations -> strategy-innovation.
#   communications      — swapped leadership -> copywriting (comms is copy-heavy).
#   personal-assistant  — swapped leadership -> communication (PA is comms-heavy).
# The check is `(matrix - selector) <= allowed`, so if any of these is later RECONCILED
# (the missing domain re-added) the test still passes; but any NEW dropped domain — or a
# new dept narrowing the matrix — is caught. Reconciling the VALUES is a coordinated
# selector+build change, out of scope for the dead-key reconciliation this test ships with.
ALLOWED_LEGACY_MISSING = {
    "communications":     {"leadership"},
    "general-task":       {"operations"},
    "legal":              {"communication"},
    "personal-assistant": {"leadership"},
    "web-development":     {"productivity-systems"},
}

# The eight pre-canonical keys reconciled out of DEPT_DOMAIN_TAGS. Named so their
# reappearance produces a crisp, self-documenting regression signal in T2.
LEGACY_DEAD_KEYS = {"billing", "operations", "creative", "hr", "it",
                    "app-development", "ceo", "com"}


# ── the six pure checks (return a list of human-readable problems) ─────────────
def check_coverage(DEPT, live):
    probs = []
    for s in live:
        if not selector_effective(DEPT, s):
            probs.append(f"live dept {s!r} resolves to NO pool (own entry absent, home "
                         f"department absent — Stage B loses pre-qualification)")
    return probs


def check_no_dead_keys(DEPT, live, group_ids):
    live_set = set(live)
    probs = []
    for k in DEPT:
        if canonical_dept_slug(k) != k:
            probs.append(f"key {k!r} is not idempotent-canonical "
                         f"(canonical_dept_slug -> {canonical_dept_slug(k)!r}); it is never looked up")
        elif k not in live_set and k not in group_ids:
            hint = " (pre-canonical dead key)" if k in LEGACY_DEAD_KEYS else ""
            probs.append(f"key {k!r} is not the canonical slug of any live _index.json dept "
                         f"and is not one of the ten department identifiers{hint}")
    return probs


def check_vocab(DEPT, known):
    probs = []
    for k, tags in DEPT.items():
        for t in normset(tags):
            if t not in known:
                probs.append(f"dept {k!r} uses unknown domain tag {t!r} (not in matrix vocab)")
    return probs


def check_no_narrowing(DEPT, BUILD, live, allowed):
    probs = []
    for s in live:
        sel = selector_effective(DEPT, s)
        matrix = build_effective(BUILD, s)
        missing = matrix - sel
        extra = missing - allowed.get(s, set())
        if extra:
            probs.append(f"dept {s!r} selector pool NARROWER than matrix: "
                         f"missing {sorted(extra)} (selector={sorted(sel)} matrix={sorted(matrix)})")
    return probs


def check_overlap(DEPT, BUILD, live):
    probs = []
    for s in live:
        sel = selector_effective(DEPT, s)
        matrix = build_effective(BUILD, s)
        if sel and matrix and not (sel & matrix):
            probs.append(f"dept {s!r} selector pool is DISJOINT from matrix "
                         f"(selector={sorted(sel)} matrix={sorted(matrix)})")
    return probs

def _dept_slug(dept_id):
    """The slug the selector looks up for a department id.

    persona-selector-v2 main() runs --department through canonical_dept_slug()
    BEFORE Stage B, so an id that is not idempotent-canonical (``general`` ->
    ``general-task``) is looked up under its canonical slug, never its own name.
    """
    return canonical_dept_slug(dept_id) or dept_id

def check_department_pools(DEPT, groups):
    """Every department identifier AND every one of its specialties resolves to a
    non-generic pool. The selector's generic fallback is [] (raw_dept_tags=[];
    Stage B loses pre-qualification)."""
    probs = []
    for dept_id, g in sorted(groups.items()):
        if not selector_effective(DEPT, _dept_slug(dept_id)):
            probs.append(f"department id {dept_id!r} falls to the GENERIC pool (no entry)")
        for spec in g.get("specialties") or []:
            slug = canonical_dept_slug(spec) or spec
            if not selector_effective(DEPT, slug):
                probs.append(f"department {dept_id!r} specialty {spec!r} falls to the GENERIC pool")
    return probs

def check_department_unions(DEPT, groups):
    """Each department identifier's pool is exactly the union of the pools it
    serves: its own specialties, plus every identity whose PHYSICAL_HOME is this
    department.

    The second half is what keeps this exact after CORE-02. General Task is the
    `general` department's specialty (it is General's work) but its FOLDER stays
    under operations-delivery on every box, so operations-delivery's pool still
    carries the domains General Task brings. Narrowing that pool to drop them
    would shrink the personas an operations-delivery task can reach — Trevor's
    no-shrink rule — so the union is taken over what the department really serves
    rather than over its specialties list alone.
    """
    probs = []
    for dept_id, g in sorted(groups.items()):
        expected = set()
        for spec in g.get("specialties") or []:
            expected |= selector_effective(DEPT, canonical_dept_slug(spec) or spec)
        for identity, home in PHYSICAL_HOME.items():
            if home == dept_id:
                expected |= selector_effective(DEPT, canonical_dept_slug(identity) or identity)
        actual = selector_effective(DEPT, _dept_slug(dept_id))
        if actual != expected:
            probs.append(f"department id {dept_id!r} pool {sorted(actual)} != "
                         f"union of specialties {sorted(expected)}")
    return probs


def check_group_walk(DEPT, groups):
    """T9 GROUP-WALK (P-01, Fable review R-01/R-05): EVERY identity carried by
    department-groups.json — the ten ids and each group's specialties,
    library_only, compatibility and industry lists — resolves a non-empty pool,
    and no identity outside leadership-planning resolves to exactly
    ["leadership"]. This is the check that would have caught the 38
    leadership-only entries that cut a craft team's pool from 104 to 36.
    """
    probs = []
    identities = set()
    for dept_id, g in sorted(groups.items()):
        identities.add(dept_id)
        if not isinstance(g, dict):
            continue
        for key in ("specialties", "library_only", "compatibility", "industry"):
            identities |= {i for i in (g.get(key) or []) if isinstance(i, str)}
    for ident in sorted(identities):
        # The selector canonicalises --department before lookup, so an identity
        # that is not idempotent-canonical (``general`` -> ``general-task``) is
        # looked up under its canonical slug. Model that, exactly as T7/T8 do.
        pool = selector_effective(DEPT, _dept_slug(ident))
        if not pool:
            probs.append(f"group identity {ident!r} resolves to the GENERIC pool (empty)")
        elif pool == {"leadership"} and HOME_INDEX.get(ident) != "leadership-planning":
            probs.append(f"group identity {ident!r} resolves to LEADERSHIP-ONLY "
                         f"(home {HOME_INDEX.get(ident)!r}) — craft pool would "
                         f"narrow to the leadership books")
    return probs


def _selector_union_answers(repo: Path):
    """Ask the SHIPPED selector's own `_dept_union_from_groups()` — the exact function
    `--pool-for` calls at runtime — what it answers, one child process per repository.

    The review (2026-12-08) proved this check was a false green: it recomputed the union
    from the DEPT_DOMAIN_TAGS literal and never called the generator, so the function
    that actually ships could answer nonsense while T11 reported clean. It is imported
    here the way it runs (same file, same cwd-independent path), and a selector that
    cannot be imported is a problem, never a pass.

    Returns ({dept_id: [tags]}, problems)."""
    import importlib.util
    probs = []
    sel = repo / "23-ai-workforce-blueprint" / "scripts" / "persona-selector-v2.py"
    if not sel.is_file():
        return {}, [f"selector missing at {sel}"]
    try:
        spec = importlib.util.spec_from_file_location("_mirror_probe_selector", sel)
        mod = importlib.util.module_from_spec(spec)
        old = sys.path[:]
        sys.path.insert(0, str(sel.parent))
        sys.path.insert(0, str(repo / "shared-utils"))
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = old
    except Exception as exc:  # noqa: BLE001 - any import failure is a problem, not a pass
        return {}, [f"could not import the shipped selector to call its generator: {exc}"]
    gen = getattr(mod, "_dept_union_from_groups", None)
    if not callable(gen):
        return {}, ["the selector has no callable _dept_union_from_groups()"]
    answers = {}
    for dept_id, g in sorted(((k, v) for k, v in GROUPS.items())):
        if not isinstance(g, dict):
            continue
        try:
            answers[dept_id] = list(gen(dept_id) or [])
        except Exception as exc:  # noqa: BLE001
            probs.append(f"department {dept_id!r}: the generator raised {exc!r}")
    return answers, probs


def check_ws13_generated_union(DEPT, groups, answers=None, problems=None):
    """WS13 (Dec 8, order 5): the five persona maps learn the eleven department ids in ONE
    change, generated from department-groups.json by persona-selector-v2._dept_union_from_groups.
    This check proves THE GENERATOR ITSELF — the function `--pool-for` calls at runtime, not
    a recomputation of its input table — answers, for every one of the eleven department ids,
    exactly the union of that department's specialties' pools (plus the PHYSICAL_HOME join,
    which T8 also proves), and never the bare generic pool.

    A department id that resolves to nothing, or to the bare generic pool, or to anything
    other than its specialties' union, fails. The union is computed INDEPENDENTLY here from
    the same DEPT_DOMAIN_TAGS literal and the same groups file, so a generator that reads a
    narrower or wider table than the shipped one is caught.
    """
    probs = list(problems or [])
    src = SELECTOR.read_text(encoding="utf-8")
    if "_dept_union_from_groups" not in src or "department-groups.json" not in src:
        return probs + ["the selector has no _dept_union_from_groups(): the departments cannot be generated from one place"]
    if "--pool-for" not in src:
        probs.append("the selector has no --pool-for CLI (checks R2/R3 cannot run)")
    if answers is None:
        # No caller-supplied probe: run it against THIS repository's selector.
        answers, more = _selector_union_answers(REPO)
        probs.extend(more)
    for dept_id, g in sorted(groups.items()):
        if not isinstance(g, dict):
            probs.append(f"department {dept_id!r} is not a group object")
            continue
        union = set()
        for spec in g.get("specialties") or []:
            union |= normset(DEPT.get(canonical_dept_slug(spec) or spec, []))
        # T8 already proves the PHYSICAL_HOME join; take it the same way here (General Task
        # is the General department's specialty but lives physically under operations-delivery,
        # so that department's pool legitimately carries its domains too).
        for identity, home in PHYSICAL_HOME.items():
            if home == dept_id:
                union |= normset(DEPT.get(canonical_dept_slug(identity) or identity, []))
        if not union:
            probs.append(f"department {dept_id!r}: its specialties resolve to no domain tag at all")
        if answers is None or dept_id not in answers:
            probs.append(f"department {dept_id!r}: the generator gave no answer")
            continue
        own = normset(answers[dept_id])
        if not own:
            probs.append(f"department {dept_id!r} resolves to no pool at all (the generator answered [])")
        elif own == {"leadership"}:
            probs.append(f"department {dept_id!r} fell to the bare generic pool ['leadership']")
        elif own != union:
            probs.append(f"department {dept_id!r} generator answer {sorted(own)} != union of its "
                         f"specialties {sorted(union)} (missing {sorted(union - own)}, "
                         f"extra {sorted(own - union)})")
    return probs


FIVE_MAP_NAMES = (
    "build-workforce.py dept_to_domains #1",
    "build-workforce.py dept_to_domains #2",
    "create_role_workspaces.py DEPT_DOMAIN_HINTS",
    "persona-selector-v2.py DEPT_DOMAIN_TAGS",
    "vendored persona-selector-v2.py DEPT_DOMAIN_TAGS",
)


def _five_maps():
    """The five persona maps, by name: both build-workforce dept_to_domains copies,
    create_role_workspaces DEPT_DOMAIN_HINTS, the selector and its vendored copy.
    A copy that is absent is returned as None so the caller reports it as LEFT OUT.
    """
    build = extract_assign(BUILDER, "dept_to_domains")
    crw = extract_assign(CRW, "DEPT_DOMAIN_HINTS")
    vendored = (extract_assign(VENDORED_SELECTOR, "DEPT_DOMAIN_TAGS")
                if VENDORED_SELECTOR.is_file() else [])
    return [
        ("build-workforce.py dept_to_domains #1", build[0] if len(build) > 0 else None),
        ("build-workforce.py dept_to_domains #2", build[1] if len(build) > 1 else None),
        ("create_role_workspaces.py DEPT_DOMAIN_HINTS", crw[0] if crw else None),
        ("persona-selector-v2.py DEPT_DOMAIN_TAGS", extract_assign(SELECTOR, "DEPT_DOMAIN_TAGS")[0]),
        ("vendored persona-selector-v2.py DEPT_DOMAIN_TAGS", vendored[0] if vendored else None),
    ]


def check_five_maps(groups, maps=None, canonical=None):
    """T12 FIVE-MAPS (WS13 item 1): all five persona maps carry a department row for
    every one of the eleven ids, and every one of those rows is the SAME union.

    The canonical union is computed ONE way — from the selector's DEPT_DOMAIN_TAGS
    specialty entries (the table the no-shrink rule pins) over the specialties
    department-groups.json assigns to each department, plus the PHYSICAL_HOME join
    (General Task lives under operations-delivery, so that department really serves
    its domains). Every map's department row must equal it. That is what "generated
    from department-groups.json by one function so the five cannot drift" means:
    the specialty entries stay byte-for-byte as they are and only the department row
    is derived — from ONE table, not from five differently-shaped ones.

    A map that is missing, or whose row for a department is absent or narrowed, is
    RED — "one of the five left out" is exactly the drift this test exists to catch.
    """
    probs = []
    maps = maps if maps is not None else _five_maps()
    canonical = canonical if canonical is not None else extract_assign(SELECTOR, "DEPT_DOMAIN_TAGS")[0]
    present = {name for name, _ in maps}
    for required in FIVE_MAP_NAMES:
        if required not in present:
            probs.append(f"{required}: map LEFT OUT — all five must carry the department rows")
    for dept_id, g in sorted(groups.items()):
        if not isinstance(g, dict):
            continue
        want = set()
        for spec in g.get("specialties") or []:
            want |= normset(canonical.get(canonical_dept_slug(spec) or spec, []))
        for identity, home in PHYSICAL_HOME.items():
            if home == dept_id:
                want |= normset(canonical.get(canonical_dept_slug(identity) or identity, []))
        for name, table in maps:
            if table is None:
                probs.append(f"{name}: map LEFT OUT (not found in the shipped source)")
                continue
            # A department row is keyed by the department ID. `general` is the one id
            # that canonicalises to a different slug (`general-task`), and that slug is
            # also General Task's OWN specialty entry, which stays byte-for-byte as it
            # is — so the department row is looked up by its literal id first, and only
            # an absent one falls back to the canonical slug.
            own = table.get(dept_id)
            if own is None:
                own = table.get(_dept_slug(dept_id))
            if own is None:
                probs.append(f"{name}: no department row for {dept_id!r}")
            elif normset(own) != want:
                probs.append(
                    f"{name}: department {dept_id!r} is {sorted(normset(own))}, not the union "
                    f"{sorted(want)} (missing {sorted(want - normset(own))}, "
                    f"extra {sorted(normset(own) - want)})")
    return probs


def check_one_selector_sha(repo: Path):
    """Every tracked persona-selector-v2.py resolves to ONE sha256.

    The 35-specialty DEPT_DOMAIN_TAGS work landed in the canonical
    23-ai-workforce-blueprint/scripts copy; the department-groups copy under the
    presentations tree had silently stayed stale (F-09). This pins the invariant
    that made that drift visible: one selector, one sha, at every tracked path.
    A copy that is a symlink to another tracked copy reads the SAME bytes and
    passes by construction; a real copy that drifts fails here.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "--", "*persona-selector-v2.py"],
            capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"could not list tracked persona-selector-v2.py files: {exc}"]
    rels = [r for r in out.splitlines() if r.strip()]
    if not rels:
        return ["git ls-files found no persona-selector-v2.py — the pin cannot hold"]
    by_sha = {}
    for rel in rels:
        p = repo / rel
        if not p.is_file():
            return [f"tracked persona-selector-v2.py is missing on disk: {rel}"]
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        by_sha.setdefault(digest, []).append(rel)
    if len(by_sha) != 1:
        detail = "; ".join(
            f"{sha[:12]}: {paths}" for sha, paths in sorted(by_sha.items()))
        return [f"{len(by_sha)} distinct sha256 across {len(rels)} tracked "
                f"persona-selector-v2.py files — {detail}"]
    return []


# One selector, one sha is NOT enough: the canonical copy resolves
# department-groups.json one folder up from scripts/, and the same bytes ship
# EMBEDDED under the presentation package where that folder holds no map. Both
# copies passed T10 byte-identical while the embedded one answered an empty
# department home index, so the department and the dashboard picked different
# coaching pools. T13 resolves the map the way each copy's own loader does.
_EXPECTED_HOME = (
    ("creative-media", "creative-media"),
    ("presentations", "creative-media"),
    ("graphics", "creative-media"),
    ("general-task", "general"),
)


def resolved_map(selector: Path) -> "Path | None":
    """The department-groups.json this selector's own loader would read."""
    src = selector.read_text(encoding="utf-8")
    m = re.search(r"^_DEPT_GROUPS_DIRS_UP\s*=\s*\(([^)]*)\)", src, re.MULTILINE)
    ups = ([int(t) for t in re.findall(r"\d+", m.group(1))] if m
           else [2])
    here = selector.resolve()
    for up in ups:
        candidate = here.parents[up - 1] / "department-groups.json"
        if candidate.is_file():
            return candidate
    return None


def check_selector_map_resolution(repo: Path):
    """T13 MAP-RESOLUTION: every tracked selector copy resolves the parent map.

    Fails when a copy finds no department-groups.json, or finds one whose
    department home answers disagree with the canonical map — the exact
    "packaged separately, lost a department lookup" defect Z16 names.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "--", "*persona-selector-v2.py"],
            capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"could not list tracked persona-selector-v2.py files: {exc}"]
    rels = [r for r in out.splitlines() if r.strip()]
    if not rels:
        return ["git ls-files found no persona-selector-v2.py — the pin cannot hold"]

    def homes(path: Path) -> dict:
        data = json.loads(path.read_text(encoding="utf-8"))
        index = {}
        for dept_id, group in (data.get("departments") or {}).items():
            if not isinstance(group, dict):
                continue
            index.setdefault(dept_id, dept_id)
            for key in ("specialties", "library_only", "compatibility", "industry"):
                for identity in (group.get(key) or []):
                    if isinstance(identity, str):
                        index.setdefault(identity, dept_id)
        return index

    canonical = next((r for r in rels if r.endswith("23-ai-workforce-blueprint/scripts/persona-selector-v2.py")), None)
    if canonical is None:
        return ["tracked selector list has no canonical 23-ai-workforce-blueprint/scripts copy"]
    canonical_map = resolved_map(repo / canonical)
    if canonical_map is None:
        return [f"the canonical selector {canonical} resolves no department-groups.json"]
    want = homes(canonical_map)
    probs = []
    for rel in rels:
        found = resolved_map(repo / rel)
        if found is None:
            probs.append(f"{rel}: resolves NO department-groups.json — every department "
                         f"lookup falls to the generic pool")
            continue
        got = homes(found)
        if got != want:
            miss = sorted(set(want) - set(got))
            probs.append(f"{rel}: map at {found.relative_to(repo.resolve()) if found.is_relative_to(repo.resolve()) else found} "
                         f"answers {len(got)} identities, canonical answers {len(want)} "
                         f"(lost e.g. {miss[:5]})")
    return probs

# ── load the real inputs ───────────────────────────────────────────────────────
print("=" * 70)
print("MIRROR-DRIFT LOCK — DEPT_DOMAIN_TAGS  vs  build-workforce dept_to_domains")
print("=" * 70)
print(f"selector: {SELECTOR}")
print(f"builder:  {BUILDER}")
print(f"index:    {INDEX}")

dept_literals = extract_assign(SELECTOR, "DEPT_DOMAIN_TAGS")
assert len(dept_literals) == 1, f"expected exactly one DEPT_DOMAIN_TAGS, found {len(dept_literals)}"
DEPT = dept_literals[0]

build_literals = extract_assign(BUILDER, "dept_to_domains")
assert build_literals, "no dept_to_domains found in build-workforce.py"
BUILD = build_literals[0]

idx = json.loads(INDEX.read_text(encoding="utf-8"))
raw_depts = list(idx["departments"].keys())
LIVE = sorted({canonical_dept_slug(d) for d in raw_depts})

GROUPS = json.loads(GROUPS_JSON.read_text(encoding="utf-8"))["departments"]
GROUP_IDS = set(GROUPS)
# The count is the committed fragments' count, never a typed constant: eleven
# since CORE-02 added `general` (General Task's owning department).
_FRAGMENTS = SCRIPTS.parent / "department-groups.d"
_EXPECTED_GROUPS = sum(
    1 for _p in sorted(_FRAGMENTS.glob("*.json"))
    if isinstance(json.loads(_p.read_text(encoding="utf-8")), dict)
    and json.loads(_p.read_text(encoding="utf-8")).get("id"))
assert _EXPECTED_GROUPS, f"no committed department fragments under {_FRAGMENTS}"
assert len(GROUP_IDS) == _EXPECTED_GROUPS, (
    f"expected {_EXPECTED_GROUPS} department identifiers (one per committed "
    f"fragment), found {sorted(GROUP_IDS)}")

# HOME_INDEX: identity -> home department, built from department-groups.json the
# same way persona-selector-v2._dept_home_index() does (P-01). Used by
# selector_effective()/build_effective() above and by T9 below.
HOME_INDEX: dict = {}
for _dept_id, _group in GROUPS.items():
    if not isinstance(_group, dict):
        continue
    HOME_INDEX.setdefault(_dept_id, _dept_id)
    for _key in ("specialties", "library_only", "compatibility", "industry"):
        for _identity in (_group.get(_key) or []):
            if isinstance(_identity, str):
                HOME_INDEX.setdefault(_identity, _dept_id)

# Known vocabulary = build-workforce's own domain set + the video-production extension
# (video/editing/montage/visual-storytelling — present in persona-categories.json for
# video personas and used by the selector's video dept + _CATEGORY_DOMAINS video-edit).
VIDEO_EXT = {"video", "editing", "montage", "visual-storytelling"}
KNOWN_DOMAINS = set()
for v in BUILD.values():
    KNOWN_DOMAINS |= normset(v)
KNOWN_DOMAINS |= VIDEO_EXT

print(f"\nlive raw depts: {len(raw_depts)}  ->  canonical slugs: {len(LIVE)}")
print(f"DEPT_DOMAIN_TAGS keys: {len(DEPT)}   build dept_to_domains keys: {len(BUILD)}")
print(f"known domain vocab ({len(KNOWN_DOMAINS)}): {sorted(KNOWN_DOMAINS)}")

# ── diagnostics: per-dept mirror relationship (informational only) ─────────────
rel = {"EQUAL": 0, "SUPERSET": 0, "DIVERGE": 0}
diverge = []
for s in LIVE:
    sel = normset(DEPT.get(s, []))
    matrix = build_effective(BUILD, s)
    if sel == matrix:
        rel["EQUAL"] += 1
    elif matrix <= sel:
        rel["SUPERSET"] += 1
    else:
        rel["DIVERGE"] += 1
        diverge.append(s)
print(f"\nmirror relationship: EQUAL={rel['EQUAL']} SUPERSET(widened)={rel['SUPERSET']} "
      f"DIVERGE(tolerated)={rel['DIVERGE']}")
if diverge:
    print(f"  tolerated divergences: {diverge}")

# ───────────────────────────── REAL DATA — must be clean ──────────────────────
print("-" * 70)
print("REAL DATA (must be clean)")
print("-" * 70)

for label, probs in [
    ("T1 COVERAGE", check_coverage(DEPT, LIVE)),
    ("T2 NO-DEAD-KEYS", check_no_dead_keys(DEPT, LIVE, GROUP_IDS)),
    ("T3 VOCAB", check_vocab(DEPT, KNOWN_DOMAINS)),
    ("T5 NO-NARROWING", check_no_narrowing(DEPT, BUILD, LIVE, ALLOWED_LEGACY_MISSING)),
    ("T6 OVERLAP", check_overlap(DEPT, BUILD, LIVE)),
    ("T7 DEPT-POOLS", check_department_pools(DEPT, GROUPS)),
    ("T8 DEPT-UNION", check_department_unions(DEPT, GROUPS)),
    ("T9 GROUP-WALK", check_group_walk(DEPT, GROUPS)),
    ("T10 ONE-SELECTOR", check_one_selector_sha(REPO)),
    ("T11 WS13-UNION", check_ws13_generated_union(DEPT, GROUPS)),
    ("T12 FIVE-MAPS", check_five_maps(GROUPS)),
    ("T13 MAP-RESOLUTION", check_selector_map_resolution(REPO)),
]:
    if not probs:
        ok(f"{label}: clean across all {len(LIVE)} live departments")
    else:
        bad(f"{label}: {len(probs)} problem(s)")
        for p in probs:
            print(f"          - {p}")

# T4 LOCKSTEP: build-workforce's two dept_to_domains copies must be identical.
if len(build_literals) >= 2 and all(b == build_literals[0] for b in build_literals):
    ok(f"T4 LOCKSTEP: all {len(build_literals)} build-workforce dept_to_domains copies identical")
elif len(build_literals) == 1:
    ok("T4 LOCKSTEP: single build-workforce dept_to_domains block (nothing to diverge)")
else:
    bad("T4 LOCKSTEP: build-workforce dept_to_domains copies DIVERGE from each other")

# ── NO-WEAKENING: prove each check FAILS on injected drift ─────────────────────
print("-" * 70)
print("NO-WEAKENING (each check must catch injected drift)")
print("-" * 70)


def expect_catches(label, probs):
    if probs:
        ok(f"{label} STILL catches injected drift ({len(probs)} problem(s))")
    else:
        bad(f"{label} did NOT catch injected drift — check is too weak")


# 1) drop a live dept AND its home department -> COVERAGE must fire. (A plain
#    single-key drop no longer empties the pool: P-01's home fallback covers it —
#    that is the fix working, so the injected drift must remove both paths.)
victim = "presentations" if "presentations" in DEPT else next(iter(DEPT))
_victim_home = HOME_INDEX.get(victim)
mutated = {k: v for k, v in DEPT.items()
           if k != victim and k != _victim_home}
expect_catches("COVERAGE", check_coverage(mutated, LIVE))

# 2) reintroduce a pre-canonical dead key -> NO-DEAD-KEYS must fire.
mutated = dict(DEPT); mutated["ceo"] = ["leadership"]
expect_catches("NO-DEAD-KEYS", check_no_dead_keys(mutated, LIVE, GROUP_IDS))

# 3) a typo'd / off-vocab tag -> VOCAB must fire.
mutated = dict(DEPT); mutated["marketing"] = list(DEPT["marketing"]) + ["markteing"]
expect_catches("VOCAB", check_vocab(mutated, KNOWN_DOMAINS))

# 4) silently narrow a dept below the matrix -> NO-NARROWING must fire.
#    engineering mirrors the matrix EXACTLY; drop one of its domains.
narrow = dict(DEPT); narrow["engineering"] = ["strategy-innovation"]  # was 3 domains
expect_catches("NO-NARROWING", check_no_narrowing(narrow, BUILD, LIVE, ALLOWED_LEGACY_MISSING))

# 5) make a dept disjoint from the matrix -> OVERLAP must fire.
disj = dict(DEPT); disj["engineering"] = ["marketing"]  # matrix has no marketing for engineering
expect_catches("OVERLAP", check_overlap(disj, BUILD, LIVE))

# 6) drop a department identifier -> DEPT-POOLS must fire (it falls to the generic []).
gmut = dict(DEPT); gmut.pop("technology-automation", None)
expect_catches("DEPT-POOLS", check_department_pools(gmut, GROUPS))

# 9) plant a second, different persona-selector-v2.py -> ONE-SELECTOR must fire.
import shutil, tempfile
_probe = Path(tempfile.mkdtemp(prefix="mirror-drift-"))
try:
    _rels = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--", "*persona-selector-v2.py"],
        capture_output=True, text=True, check=True).stdout.split()
    for _i, _rel in enumerate(_rels):
        _dst = _probe / "repo" / _rel
        _dst.parent.mkdir(parents=True, exist_ok=True)
        _dst.write_bytes((REPO / _rel).read_bytes())
        if _i == len(_rels) - 1:          # drift exactly one copy
            with open(_dst, "a", encoding="utf-8") as _fh:
                _fh.write("\n# injected drift\n")
    subprocess.run(["git", "-C", str(_probe / "repo"), "init", "-q"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(_probe / "repo"), "add", "-A"],
                   check=True, capture_output=True)
    expect_catches("ONE-SELECTOR", check_one_selector_sha(_probe / "repo"))

    # 11) remove the embedded map -> MAP-RESOLUTION must fire (the packaged-copy
    #     defect: the selector is byte-identical, its map is simply not there).
    #     The fixture above copies only the selectors, so plant the two maps the
    #     canonical and embedded copies resolve first, then remove the embedded one.
    _maprel = "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/persona_service/resources/department-groups.json"
    for _m in ("23-ai-workforce-blueprint/department-groups.json", _maprel):
        _dst = _probe / "repo" / _m
        _dst.parent.mkdir(parents=True, exist_ok=True)
        _dst.write_bytes((REPO / _m).read_bytes())
    subprocess.run(["git", "-C", str(_probe / "repo"), "add", "-A"],
                   check=True, capture_output=True)
    (_probe / "repo" / _maprel).unlink()
    expect_catches("MAP-RESOLUTION", check_selector_map_resolution(_probe / "repo"))
finally:
    shutil.rmtree(_probe, ignore_errors=True)

# 7) break a department union -> DEPT-UNION must fire.
umut = dict(DEPT); umut["finance-legal"] = ["finance"]  # union spans finance/legal
expect_catches("DEPT-UNION", check_department_unions(umut, GROUPS))

# 8) P-01 REGRESSION: re-introduce a leadership-only entry for a craft team that
#    is NOT in leadership-planning -> GROUP-WALK must fire. (This is exactly the
#    d8887feba defect: public-relations -> ["leadership"] cut its pool to 36.)
lmut = dict(DEPT); lmut["public-relations"] = ["leadership"]
expect_catches("GROUP-WALK(leadership-only craft team)", check_group_walk(lmut, GROUPS))
lmut = dict(DEPT); lmut["public-relations"] = ["leadership"]
expect_catches("GROUP-WALK(leadership-only craft team)", check_group_walk(lmut, GROUPS))

# 10) WS13 item 1: leave ONE of the five maps out -> FIVE-MAPS must fire. This is the
#     exact defect the check exists for ("update all five persona maps in one row").
five = _five_maps()
expect_catches("FIVE-MAPS(one map LEFT OUT)",
               check_five_maps(GROUPS, maps=five[:4]))
# and a map whose department row was NARROWED (not regenerated) must fire too.
narrowed = [(name, dict(tbl) if tbl else tbl) for name, tbl in five]
_n_name, _n_tbl = narrowed[2]                     # DEPT_DOMAIN_HINTS
if _n_tbl:
    _n_tbl["marketing-growth"] = ["marketing"]    # was the five-tag union
expect_catches("FIVE-MAPS(a department row NARROWED)", check_five_maps(GROUPS, maps=narrowed))

# 11) WS13-UNION must judge THE GENERATOR, not a copy of its input table. This is
#     the exact false green the 2026-12-08 review proved: mutate the generator so
#     one department answers a narrower set while DEPT_DOMAIN_TAGS is untouched.
#     The check must fire. A "probe" that ignores its answers is what made the old
#     check blind, so the answers are supplied exactly as the real function's would be.
_good_answers, _ = _selector_union_answers(REPO)
if _good_answers:
    _bad_answers = dict(_good_answers)
    _bad_answers["operations-delivery"] = ["operations"]      # generator lies; table is fine
    expect_catches("WS13-UNION(generator answers narrower than its table)",
                   check_ws13_generated_union(DEPT, GROUPS, answers=_bad_answers, problems=[]))
    _wide = dict(_good_answers)
    _wide["creative-media"] = list(_good_answers["creative-media"]) + ["mindset"]
    expect_catches("WS13-UNION(generator answers WIDER than its specialties' union)",
                   check_ws13_generated_union(DEPT, GROUPS, answers=_wide, problems=[]))
    expect_catches("WS13-UNION(generator falls to the bare generic pool)",
                   check_ws13_generated_union(
                       DEPT, GROUPS,
                       answers=dict(_good_answers, **{"finance-legal": ["leadership"]}),
                       problems=[]))
else:
    bad("WS13-UNION: the shipped selector's generator could not be probed — the mutation "
        "cases cannot be built and the check may be a false green")

print("=" * 70)
print(f"RESULTS: {PASS} passed, {FAIL} failed")
print("=" * 70)
sys.exit(0 if FAIL == 0 else 1)
