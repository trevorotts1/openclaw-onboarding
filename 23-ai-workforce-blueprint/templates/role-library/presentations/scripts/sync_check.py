#!/usr/bin/env python3
"""
sync_check.py — SOP <-> Python LOCKSTEP DETECTOR for the Presentations department.

================================================================================
SOP-LOCKED DEPARTMENT. This is the mechanism that makes the repo *know* — and
FAIL LOUD — when the Python renderer (build_deck.py) and the SOP/role/gate stack
drift apart. A rule not auto-failed at a gate does not exist; lockstep is itself
a gate.
================================================================================

WHAT IT DOES (zero third-party deps — stdlib json / re / ast / pathlib / glob only):
It reconciles FOUR on-disk inputs against the single source of truth
(PIPELINE-MANIFEST.json) in BOTH directions and exits NON-ZERO (4) on any drift:

  1. PIPELINE-MANIFEST.json  — the declared truth (phases / autofails / roles).
  2. build_deck.py           — parsed two ways:
        * AST: the set of `def _chk_*` functions actually defined, and the
          module-level constant names (PROMPT_CHAR_FLOOR, PROMPT_CHAR_CEILING,
          FORBIDDEN_DEMOGRAPHIC_DEFAULTS, ...).
        * regex: every `AF-...` string the source cites (comments + messages).
  3. MASTER-QC-AUTOFAIL-RULESET.md — Section 5 (THE MACHINE-CHECKABLE SUMMARY
        TABLE) parsed row-by-row to the canonical AF-code set.
  4. role-library/presentations/*.md + sops/*.md — the deployed role roster and
        SOP file set.

DRIFT DIRECTIONS (both fail loud with the exact offending item + the fix verb):

  (A) STACK-AHEAD-OF-CODE — a manifest phase / AF code / role / SOP that has no
      matching checker / symbol / registration in build_deck.py (or no Section-5
      row, or no role/SOP file). Includes A8: every phase emits.checks entry must be
      a defined constant/function in build_deck.py. The stack moved; the code did not.

  (B) CODE-AHEAD-OF-STACK — an orphan `_chk_*` defined in build_deck.py, or an
      orphan `AF-...` string cited in build_deck.py, that the manifest does not
      declare. The code moved; the manifest did not.

DRIFT CLASS (FIX-23(a)) — every drift item in the `--json` output carries a `class`
  field so the canonical door (presentation-canonical-entry.sh GATE 3) can tell
  SOP-LIBRARY maintenance debt from RENDER-PATH drift:
    "A5/A6"       — library-only. Undeclared roles / owning_role -> missing .md.
                    Does NOT change render correctness. GATE 3 PROCEEDS (evented),
                    so library maintenance debt can never brick the sanctioned door.
    "render_path" — every other class (A1-A4/A7/A8, B*, C*, D*, E*, M*, V*, W2). The actual
                    renderer has drifted from the manifest/ruleset. GATE 3 FAILS
                    CLOSED (AF-CANONICAL-RENDER-BYPASS / exit 7), exactly as before.
                    M* (FIX 32) additionally covers manifest-COPY drift: the
                    resolved manifest and its peer copy (materialized department)
                    differ in canonical-JSON content — the engine would run a
                    different manifest than the repo declares.
    W2 (FIX-PLAN Item 16) is the fanout-width drift class: a phase that declares
                    a `fanout` field but no `workers`. It began as a warn-mode class
                    (FIX-PLAN Item 11) and was promoted to drift by Item 16; the W
                    letter is kept so the check's name survives the promotion.

EXIT CODES:
    0 — in sync.
    4 — drift (distinct from build_deck's 1/2/3 so a caller can tell lockstep
        drift from a render/config/preflight failure).
    2 — sync_check could not run (an input is missing/unparseable).
       Warn-mode findings (W1, and A9 reported through the warnings list) never
       change the exit code; see --json "warn_count". W2 is not warn-mode anymore:
       FIX-PLAN Item 16 promoted it to a drift class (above).

USAGE:
    python3 sync_check.py            # human report, exit 0 / 4
    python3 sync_check.py --json     # machine: {"in_sync":bool,"drift":[...]}
    python3 sync_check.py --explain  # also print which EXTENSION-SOP step was skipped
    python3 sync_check.py --sops-only  # SOP-audit-only mode: phantom-symbol, stale-repo-path,
                                        # and unresolved-registration checks over sops/*.md.
                                        # Exit 0 clean, 4 on any finding (all findings are
                                        # severity HIGH), 2 if it cannot run. Any --flag not
                                        # listed here is a FATAL usage error, not a no-op.

GATES IT RUNS AT (none optional — see SOP-SLIDE-06-EXTENSION-AND-SYNC):
    * QC GATE (Phase 1Q): the QC specialist's mechanical runner executes this
      FIRST; broken lockstep raises AF-SYNC and no deck QC even starts.
    * PRE-COMMIT / CI on openclaw-onboarding: any commit touching a Presentations
      role .md / sops/*.md / the manifest / build_deck.py is blocked on drift.
    * EVERY ONBOARDING UPDATE: the skills-updater runs this as a deploy preflight
      (alongside `openclaw config validate`); a drifted stack is never deployed.
"""

import ast
import json
import os
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Input resolution — everything is found relative to THIS script's location so
# the check runs identically in the repo and on a deployed client box.
# ---------------------------------------------------------------------------
HERE = Path(__file__).resolve().parent                       # .../presentations/scripts
sys.path.insert(0, str(HERE))
from manifest_source import resolve_manifest, resolve_ruleset, refuse, find_repo_root
# HARDEN G3: the E3 heartbeat_minutes ceiling is imported, not re-declared, from the SAME
# module the runtime watchdog/reaper import it from (presentation_job/manifest.py) — one
# definition of "sane" shared by the manifest check and the runtime consumers, so this
# script (whose whole job is catching exactly this kind of two-numbers-silently-diverge
# drift) can never itself become a second source that drifts from the engine it checks.
# PHASE_BUDGET_MINUTES / DEFAULT_PHASE_BUDGET_MINUTES are imported alongside it for the
# per-phase follow-up: the ceiling below is tightened to THIS phase's own budget, not just
# the flat engine-wide 240 max (a 15-minute phase must not be able to declare
# heartbeat_minutes:240 and pass).
from presentation_job.manifest import (
    MAX_HEARTBEAT_INTERVAL_MINUTES, PHASE_BUDGET_MINUTES, DEFAULT_PHASE_BUDGET_MINUTES,
)
# FIX 68 — the ONE platform-aware openclaw-path resolver every engine module
# imports. sync_check's only openclaw defaults were the ~/.openclaw skills
# default in _cluster_peer_candidates() and the ~/.openclaw/workspace default
# for the materialized-department peer; both are now derived from oc_paths
# (OPENCLAW_PLATFORM, then /data/.openclaw, then ~/.openclaw) so the check runs
# identically on the docker VPS, where ~/.openclaw does not exist. One
# definition of "where openclaw lives", shared with the engine it audits — this
# script can never itself become the second source that drifts.
from presentation_job.oc_paths import skills as _oc_skills, workspace as _oc_workspace
PRES_DIR = HERE.parent                                       # .../presentations
SOPS_DIR = PRES_DIR / "sops"
BUILD_DECK = HERE / "build_deck.py"
# The ONE shared image-prompt gate every image-API path imports. Since the owner order of
# 2026-10-05 (KIE prompt rule 12) neither it nor build_deck.py keeps a char band: both call the
# shared enforcer shared-utils/kie_prompt_enforcer.py. V1 proves both import it and define no
# band constant of their own; V3 proves the density floor still matches between them.
PROMPT_GATE = HERE / "prompt_gate.py"
TEST_PREFLIGHT = HERE / "test_preflight.py"

_REPO_ROOT = find_repo_root(HERE)
_CLUSTER_REPO = (_REPO_ROOT / "universal-sops" / "presentation-slide-craft") if _REPO_ROOT else None


# FIX 32 — cluster-copy peer candidates for the "installed" (deployed department)
# provenance. Order mirrors install.sh u001 placement (which materializes FROM
# the cluster copy) and qc_aggregate.py's known-good resolver discipline:
#   1. find_repo_root walk-up (a repo checkout on the box)
#   2. $OC_SKILLS_DIR (default ~/.openclaw/skills) — the canonical Mac skills
#      dir discover_skills_dir() returns first
#   3. ~/openclaw-onboarding — discover_skills_dir()'s last-resort clone
def _cluster_peer_candidates():
    cands = []
    if _CLUSTER_REPO is not None:
        cands.append(_CLUSTER_REPO / "PIPELINE-MANIFEST.json")  # type: ignore[union-attr]
    # FIX 68 — the skills-dir DEFAULT (still $OC_SKILLS_DIR first) now comes
    # from oc_paths.skills(): /data/.openclaw/skills on the VPS layout instead
    # of the Mac-only ~/.openclaw/skills hard-code.
    skills_dir = str(_oc_skills())
    cands.append(Path(skills_dir) / "universal-sops" / "presentation-slide-craft"
                 / "PIPELINE-MANIFEST.json")
    cands.append(Path.home() / "openclaw-onboarding" / "universal-sops"
                 / "presentation-slide-craft" / "PIPELINE-MANIFEST.json")
    return cands

MANIFEST, MANIFEST_PROVENANCE = resolve_manifest(HERE)
MASTER_RULESET, RULESET_PROVENANCE = resolve_ruleset(HERE)

# Measured 2026-07-25 via parse_master_ruleset_section5() against the cluster
# registry at universal-sops/presentation-slide-craft/MASTER-QC-AUTOFAIL-RULESET.md.
# The cluster registry is a growing file (134 codes against 153 manifest autofails
# at time of measurement), so this is a FLOOR, not an equality — a future increase
# is expected and must not refuse.
RULESET_MIN_SECTION5_CODES = 195

AF_RE = re.compile(r'AF-[A-Z0-9]+(?:-[A-Z0-9]+)*')

# HOLE B — every AF code a registered QC-checker script EMITS must be a registered
# manifest code. We scan emission CONTEXT only (`"code": "AF-..."` dicts), never bare
# docstring/comment mentions, so a checker's prose taxonomy never false-positives. This
# is what would have caught AF-NARRATIVE-HARMONY (live in intelligence_engines_check.py,
# absent from the manifest — HOLE A) at lockstep time.
CODE_EMIT_RE = re.compile(r"""["']code["']\s*:\s*["'](AF-[A-Z0-9]+(?:-[A-Z0-9]+)*)["']""")

# The canonical deliverable key set (order-independent). Any drift between the
# manifest deliverables_required list and build_deck.py DELIVERABLES_REQUIRED
# is an auto-fail (check D1/D2 below).
_EXPECTED_DELIVERABLE_KEYS = {
    "deck_pptx", "deck_pdf", "guide_pdf",
    "speech_md", "speech_pdf", "audio_mp3", "infographic_png",
}


# ---------------------------------------------------------------------------
# Fatal-input guard
# ---------------------------------------------------------------------------
def _fatal(msg):
    print(f"FATAL (sync_check cannot run): {msg}", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# 1. Load the manifest (the declared truth)
# ---------------------------------------------------------------------------
def load_manifest():
    if not MANIFEST.exists():
        _fatal(f"PIPELINE-MANIFEST.json not found (looked at {MANIFEST}).")
    try:
        m = json.loads(MANIFEST.read_text())
    except Exception as exc:  # noqa: BLE001
        _fatal(f"PIPELINE-MANIFEST.json is not valid JSON: {exc}")
    for key in ("manifest_version", "phases", "autofails", "roles"):
        if key not in m:
            _fatal(f"PIPELINE-MANIFEST.json missing top-level key {key!r}.")
    if not isinstance(m["manifest_version"], int):
        _fatal("manifest_version must be an integer.")
    # deliverables_required is optional for backward-compat but required from v4 onward.
    if m["manifest_version"] >= 4 and "deliverables_required" not in m:
        _fatal("PIPELINE-MANIFEST.json manifest_version >= 4 requires a "
               "'deliverables_required' top-level key listing the six required deliverables.")
    return m


# ---------------------------------------------------------------------------
# 2. Parse build_deck.py — AST (defined _chk_*, module constants) + AF strings
# ---------------------------------------------------------------------------
def parse_build_deck():
    if not BUILD_DECK.exists():
        _fatal(f"build_deck.py not found (looked at {BUILD_DECK}).")
    source = BUILD_DECK.read_text()
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        _fatal(f"build_deck.py does not parse: {exc}")

    chk_funcs = set()
    module_consts = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_chk_"):
            chk_funcs.add(node.name)
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id.isupper():
                    module_consts.add(tgt.id)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id.isupper():
                module_consts.add(node.target.id)

    # Every defined name (for py_symbol presence): functions + constants.
    defined_names = set(module_consts)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            defined_names.add(node.name)

    af_strings = set(AF_RE.findall(source))

    # --- Extract DELIVERABLES_REQUIRED key set from the AST ---
    # We look for a module-level assignment `DELIVERABLES_REQUIRED = [...]` and
    # extract all string values of "key" fields from the list of dicts.
    # Falls back to the regex approach if the AST walk does not find the list.
    deliverable_keys = _extract_deliverable_keys_ast(tree)

    return {
        "chk_funcs": chk_funcs,
        "module_consts": module_consts,
        "defined_names": defined_names,
        "af_strings": af_strings,
        "deliverable_keys": deliverable_keys,
    }


def _extract_deliverable_keys_ast(tree):
    """Walk the module-level AST to find DELIVERABLES_REQUIRED = [...] and
    extract the string values of every 'key' keyword in the list of dicts.

    Mirrors the manifest-side D1/D2 filter: a deliverable dict carrying
    `produced_later: True` (Feature L2-G — e.g. webinar_mp4 at P9.6-WEBINAR-VIDEO,
    order 8.92) is produced AFTER build_deck's P8 assembly postflight gate and is
    skipped by that gate, so it is intentionally NOT part of the D1/D2 lockstep set
    on EITHER side. build_deck.py still declares it in DELIVERABLES_REQUIRED (with
    produced_later: True) so the postflight skips it explicitly rather than treating
    it as missing; sync_check therefore excludes it from the cross-checked key set
    exactly as the manifest-side code does, so the two sides cannot drift.

    Returns a set of key strings, or None if the constant is not found."""
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for tgt in node.targets:
            if isinstance(tgt, ast.Name) and tgt.id == "DELIVERABLES_REQUIRED":
                val = node.value
                if not isinstance(val, ast.List):
                    return None
                keys = set()
                for elt in val.elts:
                    if not isinstance(elt, ast.Dict):
                        continue
                    # Collect the key/value pairs once, then decide membership:
                    # a produced_later:True entry is excluded from the lockstep set.
                    kv = {}
                    for k, v in zip(elt.keys, elt.values):
                        if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                            kv[k.value] = v.value
                    key = kv.get("key")
                    if key and not kv.get("produced_later"):
                        keys.add(key)
                return keys if keys else None
    return None


# ---------------------------------------------------------------------------
# 3. Parse the MASTER ruleset Section 5 table -> canonical AF-code set
# ---------------------------------------------------------------------------
def parse_master_ruleset_section5():
    if not MASTER_RULESET.exists():
        _fatal(f"MASTER ruleset not found (looked at {MASTER_RULESET}).")
    text = MASTER_RULESET.read_text()

    # Isolate Section 5 (THE MACHINE-CHECKABLE SUMMARY TABLE). It starts at a
    # heading containing "MACHINE-CHECKABLE SUMMARY TABLE" and ends at the next
    # top-level "## " heading. (Sections 6/7 physically follow Section 5 in the
    # file; they are NOT part of the machine-checkable table and must not be parsed.)
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if "MACHINE-CHECKABLE SUMMARY TABLE" in ln.upper():
            start = i
            break
    if start is None:
        _fatal("MASTER ruleset has no 'MACHINE-CHECKABLE SUMMARY TABLE' section "
               "(Section 5). sync_check parses the AF registry from that table.")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    section = lines[start:end]

    codes = set()
    for ln in section:
        s = ln.strip()
        # table rows look like: | AF-XXX | Stage | Level | Trigger | Detection |
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not cells:
            continue
        first = cells[0]
        # the first cell may carry an alias, e.g. "AF-PLACEHOLDER (AF-AUD-6)".
        for code in AF_RE.findall(first):
            codes.add(code)
    if not codes:
        _fatal("Section 5 table parsed but no AF-* codes were found in column 1. "
               "Has the table shape changed? sync_check expects "
               "'| Code | Stage | Level | Trigger | Detection |' rows.")
    return codes


# ---------------------------------------------------------------------------
# 4. Scan role-library + sops dirs
# ---------------------------------------------------------------------------
def parse_check_scripts(manifest):
    """HOLE B — collect every script named in an autofails[].check_script, scan each
    for the AF codes it EMITS (`"code": "AF-..."` dicts), and return
    {emitted_code: [script_rel, ...]}. The check_script form is 'scripts/FILE.py::func';
    the file is resolved relative to PRES_DIR (the same layout as a deployed client box).
    A named script that is absent on disk is skipped (it is the manifest's own A-direction
    job to keep check_script pointed at a real file)."""
    emitted = {}
    seen_files = set()
    for a in manifest.get("autofails", []):
        cs = a.get("check_script")
        if not cs or not isinstance(cs, str):
            continue
        rel = cs.split("::", 1)[0].strip()
        if not rel or rel in seen_files:
            continue
        seen_files.add(rel)
        path = (PRES_DIR / rel)
        if not path.exists():
            continue
        try:
            src = path.read_text()
        except Exception:  # noqa: BLE001
            continue
        for code in CODE_EMIT_RE.findall(src):
            emitted.setdefault(code, set()).add(rel)
    return {k: sorted(v) for k, v in emitted.items()}


# Directories under the department root that are infrastructure, never roles. Each
# ships its own how-to.md, so without this set the directory rule below would register
# them as roles — the identical false-positive class the rule exists to remove.
# Measured 2026-07-25 on the deployed department: 60 dirs contain how-to.md; 3 of them
# (memory, scripts, sops) are infra; 57 are roles; 35 unique after de-numbering.
_INFRA_DIRS = {"scripts", "sops", "memory", "working", ".openclaw"}

# Flat *.md files at the department root that are agent scaffolding, not roles. They
# are declared in PIPELINE-MANIFEST.roles today; U009 removes them from the manifest in
# THIS SAME COMMIT, and without this set that removal creates five new A5 items.
_NON_ROLE_DOCS = {"BUILDER-PROMPT", "IDENTITY", "SOUL", "TOOLS",
                  "how-to-use-this-department",
                  # Fleet-scaffolding docs that the fleet sync copies into every
                  # department dir (NOT department roles). They must not count as
                  # un-declared roles (A5) on a DEPLOYED layout — FIX-23c repaired
                  # the repo (which has no such files) but the deployed dept dirs
                  # carry them, so excluding here closes the 27-drift debt for the
                  # fleet-deployed layouts too.
                  "AGENTS", "DREAMS", "HEARTBEAT", "MEMORY", "USER",
                  # Fleet-deployed scaffolding seen on client boxes (verified during
                  # the Loop-2 fleet roll): a fleet-generated ROSTER.md and a
                  # governing-personas.md ship into deployed department dirs but are
                  # not department roles. Exclude them so A5 does not false-DRIFT a
                  # box that is fully on the current manifest (FIX-23c + roll fix).
                  # NOTE: governing-personas.md is written lowercase-with-dashes by
                  # create_role_workspaces.py (dept_path / "governing-personas.md");
                  # p.stem on that file is "governing-personas", not
                  # "GOVERNING-PERSONAS". The prior uppercase entry never matched
                  # the real on-disk file, so this exclusion was dead code and every
                  # deployed dept with governing-personas.md still false-DRIFTed on
                  # A5. Fixed to the actual stem case.
                  "ROSTER", "governing-personas",
                  # DEPARTMENT-COUNTS-CANONICAL.md is a canonical reference page for
                  # this department's deliverable/step counts (single source of truth
                  # that other docs link to) — department scaffolding, not a role. It
                  # ships flat at the department root like the other _NON_ROLE_DOCS
                  # entries above, so without this exclusion A5 false-flags it as an
                  # undeclared role (Unit A10, RUN 2).
                  "DEPARTMENT-COUNTS-CANONICAL",
                  # DECISION-2026-10-14-KIE-COMPLETION-POLLING.md is a dated
                  # department decision record (FIX-PLAN Item 33d: KIE completion
                  # for Presentations decks is learned by polling, never by
                  # Skill 46 callbacks): a department record, not a role. It
                  # ships flat at the department root like the counts page
                  # above, so without this exclusion A5 false-flags it as an
                  # undeclared role.
                  "DECISION-2026-10-14-KIE-COMPLETION-POLLING"}


# Package metadata that ships FLAT at a department root beside the roles: a
# CHANGELOG/MASTERDOC/SKILL/VENDORED page describes the package, it is not an
# agent role, so A5 must not read one as an undeclared role. The MANIFEST stays
# the authority: a stem here is excluded only when PIPELINE-MANIFEST.roles does
# not declare it (package_metadata_stems below), so a manifest that genuinely
# promotes one of these to a role keeps it in the inventory and keeps validating
# it. Listing it here unconditionally would let one real role fall out of A5.
PACKAGE_METADATA_STEMS = frozenset({"CHANGELOG", "MASTERDOC", "SKILL", "VENDORED"})


def package_metadata_stems(manifest=None):
    """The PACKAGE_METADATA_STEMS this manifest does NOT declare as roles.

    Package metadata by classification only — the manifest confirms it by
    omission. `manifest=None` (a caller that has not loaded one) excludes
    nothing: the manifest is the only authority, so a caller without one
    must not silently hide a manifest-promoted role."""
    if manifest is None:
        return frozenset()
    declared = {str(r.get("id", "")) for r in (manifest.get("roles") or [])
                if isinstance(r, dict)}
    return PACKAGE_METADATA_STEMS - declared


def scan_roles_and_sops(manifest=None):
    if not PRES_DIR.is_dir():
        _fatal(f"presentations role-library dir not found: {PRES_DIR}")
    # Role file stems, layout-agnostic. The repo library ships each role as a flat
    # <slug>.md; the deployed department ships each role as <NN->?<slug>/how-to.md.
    # Both are accepted so the same checker is honest in both layouts.
    pkg_stems = package_metadata_stems(manifest)
    role_stems = set()
    for p in PRES_DIR.glob("*.md"):
        name = p.stem
        if name.startswith("00-") or name.upper().startswith("00-START"):
            continue
        if name in _NON_ROLE_DOCS or name in pkg_stems:
            continue
        role_stems.add(name)
    for d in PRES_DIR.iterdir():
        if not d.is_dir() or d.name in _INFRA_DIRS:
            continue
        if (d / "how-to.md").exists():
            role_stems.add(re.sub(r"^\d\d-", "", d.name))
    sop_files = set()
    if SOPS_DIR.is_dir():
        for p in SOPS_DIR.glob("*.md"):
            sop_files.add(p.name)
    return role_stems, sop_files


# ---------------------------------------------------------------------------
# THE DRIFT CHECKS
# ---------------------------------------------------------------------------
# AF codes that are render-time constants/comment banners the renderer is ALLOWED
# to cite without being in the SOP Section-5 table or being a phase checker — they
# are classified in the manifest with enforced_by + py_symbol, which is what the
# sync-check validates. (Membership in the manifest is the requirement, not
# membership in the ruleset.)
EXTENSION_STEP = {
    "A1": "step (ii) — add the _chk_ function and register it in build_deck.py",
    "A2": "step (ii) — define the _chk_ function in build_deck.py",
    "A3": "step (ii) — add the constant / _chk_ symbol in build_deck.py",
    "A4": "step (iii) — add the AF code to PIPELINE-MANIFEST.autofails",
    "A5": "step (i) — declare the role in PIPELINE-MANIFEST.roles",
    "A6": "step (i) — point owning_role at a real role-library file",
    "A7": "step (i) — point sop_refs at a real sops/ file",
    "A8": "step (i)+(ii) — point emits.checks at a real constant/function in build_deck.py (or remove the entry)",
    "A9": "step (iii) — add the AF code row to the MASTER ruleset Section-5 table",
    "B1": "step (i)+(ii) — declare the phase that uses this checker, or remove the checker",
    "B2": "step (i)+(iii) — register the AF code in PIPELINE-MANIFEST.autofails (and the ruleset)",
    "C1": "step (i)+(iii) — a QC-checker script EMITS this AF code but the manifest does not declare it; register it in PIPELINE-MANIFEST.autofails (+ the ruleset), or stop emitting it",
    "D1": "step (ii) — add the missing deliverable key to DELIVERABLES_REQUIRED in build_deck.py",
    "D2": "step (i) — add the missing deliverable key to deliverables_required in PIPELINE-MANIFEST.json",
    "E1": "step (i) — add a client_report block to the phase in PIPELINE-MANIFEST.json (manifest v21+ requirement)",
    "E2": "step (i) — add heartbeat_minutes to the long_running phase in PIPELINE-MANIFEST.json",
    "E3": "step (i) — add a sane heartbeat_minutes value (a positive integer, no greater than MAX_HEARTBEAT_INTERVAL_MINUTES) to this phase in PIPELINE-MANIFEST.json (every phase requires one, not only long_running:true phases)",
    "W2": "step (i): declare workers on the fanout phase in PIPELINE-MANIFEST.json "
          "(FIX-PLAN Item 11: the declared width is the phase's own fanout batch_width, "
          "a per-phase ceiling that measured capacity still binds below; P9-SPEECH "
          "declares an explicit 1, deliberately serial). FIX-PLAN Item 16 promoted "
          "this class from advisory to drift: the gate fails until the phase "
          "declares its width.",
}

# WARN-MODE classes. These are ADVISORY: they are collected in a SEPARATE list from
# `drift`, they never contribute to the exit code, and they never flip --json's
# "in_sync". Letter W is chosen because A/B/C/D/E/V are all in use as drift classes
# (A1-A8, B1-B2, C1, D1-D2, E1-E3 in EXTENSION_STEP, plus V1/V2/V3 emitted by
# value_checks()). Reusing A7 — as an earlier draft proposed — would have attached
# an exit-0 meaning to the live sop_refs integrity class at :587-596.
# W2 began in this dict as a warn class (FIX-PLAN Item 11) and was promoted to a
# drift class by FIX-PLAN Item 16; its fix step lives in EXTENSION_STEP now.
# The W letter is kept so the check's name, and every reference to it in the
# SOPs and the tests, survives the promotion.
WARN_STEP = {
    "W1": "step (i) — declare executor and verifier on the phase in PIPELINE-MANIFEST.json "
          "(the step contract). ADVISORY until every phase carries both; then this class "
          "is promoted to fail-closed in a separate unit.",
}


# ---------------------------------------------------------------------------
# (V) VALUE-LEVEL DRIFT — the cited NUMBER must match the code constant.
# The original sync_check proved that the SAME NAMES exist on both sides, but not
# that the SAME VALUES do. That gap is what let PROMPT_CHAR_FLOOR drift: the manifest
# said "1500-char floor" while build_deck.py's constant was 5000, and the names all
# lined up so nothing failed. These checks close that gap.
# ---------------------------------------------------------------------------
def _const_int_values(py_path):
    """AST-parse a python file and return {UPPER_CONST_NAME: int_value} for every
    module-level `NAME = <int literal>` assignment. Booleans are excluded (bool is an
    int subclass). Returns {} if the file is absent/unparseable (caller decides)."""
    out = {}
    try:
        tree = ast.parse(Path(py_path).read_text())
    except Exception:  # noqa: BLE001
        return out
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for tgt in node.targets:
            if (isinstance(tgt, ast.Name) and tgt.id.isupper()
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, int)
                    and not isinstance(node.value.value, bool)):
                out[tgt.id] = node.value.value
    return out


_BAND_CONSTANTS = ("PROMPT_CHAR_FLOOR", "PROMPT_CHAR_CEILING", "PROMPT_CHAR_TARGET_HIGH")


def _imports_enforcer(py_path):
    """True iff the module imports the shared KIE prompt enforcer (any `import kie_prompt_enforcer`, at any depth)."""
    try:
        tree = ast.parse(Path(py_path).read_text())
    except Exception:  # noqa: BLE001
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "kie_prompt_enforcer" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "kie_prompt_enforcer":
            return True
    return False


def value_checks(manifest_text):
    """V1: build_deck.py and prompt_gate.py take the prompt length band from the shared enforcer
    (shared-utils/kie_prompt_enforcer.py, KIE prompt rule 12) and define no band constant of their own.
    V2: the manifest cites no numeric prompt floor or ceiling ("N-char floor / standard / ceiling"): the
    band is a percentage of the model maxLength, not a number the manifest can restate.
    V3: the density floor PROMPT_MIN_DISTINCT_WORDS of prompt_gate.py equals build_deck.py's.
    Returns a list of drift dicts (check 'V1'/'V2'/'V3')."""
    drift = []

    def add(check, item, detail):
        # FIX-23(a): V-class is render-path; fail closed. Same `class` contract as run_checks().
        drift.append({"check": check, "item": item, "detail": detail, "class": "render_path"})

    bd_vals = _const_int_values(BUILD_DECK)

    # V1 — the canonical renderer and the shared gate use the shared enforcer, and keep no band of their own.
    for label, path, vals in (("build_deck.py", BUILD_DECK, bd_vals),
                              ("prompt_gate.py", PROMPT_GATE, _const_int_values(PROMPT_GATE))):
        if not (path and Path(path).exists()):
            continue
        if not _imports_enforcer(path):
            add("V1", f"{label} kie_prompt_enforcer",
                f"{label} does not import shared-utils/kie_prompt_enforcer.py. The prompt length band is "
                f"KIE prompt rule 12 and has ONE enforcer; import it instead of keeping a separate band.")
        for name in _BAND_CONSTANTS:
            if name in vals:
                add("V1", f"{label} {name}",
                    f"{label} defines {name}={vals[name]}, a separate hard-coded prompt band. Remove it: the band "
                    f"comes from the shared enforcer (limit from Skill 74 prompt-budget).")

    # V3 — the shared prompt_gate.py density floor == the canonical build_deck.py density floor.
    if PROMPT_GATE and PROMPT_GATE.exists():
        pg_vals = _const_int_values(PROMPT_GATE)
        name = "PROMPT_MIN_DISTINCT_WORDS"
        bdv, pgv = bd_vals.get(name), pg_vals.get(name)
        if bdv is not None and pgv is None:
            add("V3", name, f"prompt_gate.py is missing the {name} constant; build_deck.py has {name}={bdv}.")
        elif bdv is not None and pgv != bdv:
            add("V3", name, f"prompt_gate.py {name}={pgv} != build_deck.py {name}={bdv}. Reconcile prompt_gate.py to {bdv}.")

    # V2 — the manifest restates no numeric prompt floor or ceiling.
    for m in re.finditer(r'([0-9][0-9,]*)-char (floor|standard|ceiling)', manifest_text):
        add("V2", f"{m.group(0)}",
            f"PIPELINE-MANIFEST.json cites a {m.group(1)}-char {m.group(2)}. The prompt length band is KIE prompt "
            f"rule 12 (95 to 100 percent of the model maxLength, floor 80 percent) enforced by the shared enforcer; "
            f"cite the rule, not a number.")
    return drift

# ---------------------------------------------------------------------------
# FIX 32 — (M) MANIFEST-COPY DRIFT. Real content-hash comparison of the two
# PIPELINE-MANIFEST.json copies (repo cluster vs materialized department).
# ---------------------------------------------------------------------------
# BROKEN (verified 2026-08-31 on this box): repo cluster copy = v52 sha
# 8507f9d1...; materialized department copy = v51 sha 6140fb52... — same
# version number claim on the v51 side is internally consistent (its own
# MANIFEST-SOURCE.txt hash matches its own file), so every per-copy provenance
# check passed on BOTH copies while the two copies disagreed. Nothing compared
# them; a one-field change to either copy was invisible. manifest_version can
# never catch this class: the drift we measured occurred WITHOUT a version bump.
#
# WHAT THIS CHECK DOES: canonical-JSON content sha of the resolved manifest
# (the declared truth this whole script already checks everything against)
# vs the peer copy. Canonical hashing (sorted keys, no insignificant
# whitespace) means a pure byte-level reformat is NOT drift; any value change
# is. The version numbers are reported side by side, never used to decide.
#
# PEER RESOLUTION (explicit, never a guess — mirrors resolve_scripts_dir
# discipline in presentation-canonical-entry.sh). The peer is the OTHER copy
# of the manifest — the one the resolved manifest is NOT:
#   1. $PRESENTATION_MANIFEST_COPY    — caller states the peer copy path
#   2. resolved provenance "installed" (a deployed department copy, i.e. the
#      launch path): peer = the REPO/CLUSTER copy this department copy was
#      placed from, resolved in this order:
#        a. find_repo_root walk-up to universal-sops/presentation-slide-craft
#        b. $OC_SKILLS_DIR (default ~/.openclaw/skills)/universal-sops/
#           presentation-slide-craft — the canonical skills location that
#           install.sh's u001 placement copies FROM
#        c. ~/openclaw-onboarding/universal-sops/presentation-slide-craft
#           (install.sh discover_skills_dir last-resort clone)
#      A deployed box whose dept copy was installed from ANY of these locations
#      gets a real second copy to compare. A box with none (a standalone client
#      install, no repo clone on disk) reports the skip honestly — there is
#      genuinely nothing to drift against.
#   3. resolved provenance "cluster"/"legacy" (running from a repo checkout):
#      peer = the materialized department copy — $OPENCLAW_WORKSPACE (default
#      ~/.openclaw/workspace)/departments/Presentations/sops/PIPELINE-MANIFEST.json.
#      Repo-only CI with no materialized department: skip, reported (nothing to
#      compare on a single-copy checkout).
#
# SELF-COMPARE GUARD: a peer candidate that equals the resolved MANIFEST is
# NEVER compared — comparing a file with itself hashes equal, reports no drift,
# and "verifies" nothing. A default that could resolve to MANIFEST is the exact
# silent-failure class this check exists to kill; the guarded path prints the
# skip (stderr / "skipped" in --json), never a false pass. (This was a real
# defect in the first rev of FIX 32: the launch path ran from the deployed
# department scripts dir, MANIFEST resolved to the department copy via
# MANIFEST-SOURCE.txt, and the peer default was the SAME department copy —
# self-compare, M1 dead on every deployed box.)
#
# ROLLBACK FLAG (documented =0 path): PRESENTATION_MANIFEST_COPY_DRIFT=0
# disables the comparison. The disabled path PRINTS the skip (to stderr in the
# human report / as a "skipped" field in --json) — it never silently pretends
# an unverified copy was verified. Default is unset/1 = ON.
#
# CLASS: M1 drift is render_path — the manifest the engine would actually run
# is not the manifest this repo declares, so GATE 3 of
# presentation-canonical-entry.sh (which consumes this script's --json exit
# code) fails closed at launch, exactly as for A1-A4/B*/E*/V* drift.
# ---------------------------------------------------------------------------

def copy_drift_checks(manifest) -> list:
    """M1: canonical-JSON content hash of the resolved manifest vs the peer
    copy. Returns a list of drift dicts (check 'M1', class 'render_path')."""
    drift = []

    def add(item, detail):
        drift.append({"check": "M1", "item": item, "detail": detail,
                      "class": "render_path"})

    flag = os.environ.get("PRESENTATION_MANIFEST_COPY_DRIFT", "1").strip()
    if flag == "0":
        # Documented rollback path: print the skip, never a silent pass.
        print("  (M1 skipped: PRESENTATION_MANIFEST_COPY_DRIFT=0 — manifest-copy "
              "comparison DISABLED by rollback flag; the peer manifest copy is "
              "UNVERIFIED for this run)", file=sys.stderr)
        return drift

    peer = os.environ.get("PRESENTATION_MANIFEST_COPY", "").strip()
    peer_source = "PRESENTATION_MANIFEST_COPY"
    if not peer:
        # Provenance-aware default: the peer is the copy the resolved manifest
        # is NOT. "installed" = deployed department copy -> peer = repo/cluster
        # copy (find_repo_root walk-up, then $OC_SKILLS_DIR, then the ~/openclaw-
        # onboarding clone — the three places install.sh places it FROM).
        # "cluster"/"legacy" = repo checkout -> peer = materialized department.
        if MANIFEST_PROVENANCE == "installed":
            workspace_peer = ""  # never: the installed copy IS the dept copy
            for cand in _cluster_peer_candidates():
                if cand.is_file():
                    peer = str(cand)
                    peer_source = f"repo/cluster copy ({cand.name} at {cand.parent.parent})"
                    break
            if not peer:
                # No repo/cluster copy reachable on this box — nothing to
                # compare against. Honest skip, never a false pass.
                print(f"  (M1 skipped: resolved manifest is the installed "
                      f"department copy [{MANIFEST}] but NO repo/cluster copy found "
                      f"(no walk-up repo, no $OC_SKILLS_DIR cluster, no "
                      f"~/openclaw-onboarding clone) — single-copy deploy, "
                      f"nothing to compare)", file=sys.stderr)
                return drift
        else:
            # FIX 68 — the OPENCLAW_WORKSPACE default is oc_paths.workspace()
            # (root()/workspace): /data/.openclaw/workspace on the VPS layout,
            # ~/.openclaw/workspace on a Mac — platform-aware, one source.
            workspace = os.environ.get("OPENCLAW_WORKSPACE", str(_oc_workspace()))
            peer = os.path.join(workspace, "departments", "Presentations", "sops",
                                "PIPELINE-MANIFEST.json")
            peer_source = "materialized department default"

    peer_path = Path(peer)
    # SELF-COMPARE GUARD — never hash one file against itself. When MANIFEST is
    # "installed" (the dept copy), any default that resolves HERE is the exact
    # silent no-op class; report the skip, never a false pass.
    try:
        if peer_path.resolve() == Path(MANIFEST).resolve():
            print(f"  (M1 skipped: peer copy {peer_path} [{peer_source}] is the SAME "
                  f"file as the resolved manifest {MANIFEST} — comparing a file "
                  f"with itself would verify nothing; a real second copy must be "
                  f"named via PRESENTATION_MANIFEST_COPY or the repo must be "
                  f"reachable)", file=sys.stderr)
            return drift
    except OSError:
        pass  # unreadable path falls through to the is_file() skip below
    if not peer_path.is_file():
        # No second copy exists at the resolved location (repo-only CI checkout,
        # or a repo-side run with no materialized department). Report the skip
        # in the human path; this is not drift — there is nothing to drift
        # against. On a deployed box, provenance-aware resolution above always
        # lands on a real second copy (or reports an honest single-copy skip).
        print(f"  (M1 skipped: no peer manifest copy at {peer_path} "
              f"[{peer_source}] — single-copy checkout, nothing to compare)",
              file=sys.stderr)
        return drift

    from manifest_source import compare_manifest_copies  # noqa: PLC0415 — same package dir
    result = compare_manifest_copies(str(MANIFEST), str(peer_path))
    if result["drift"]:
        add(
            "PIPELINE-MANIFEST.json copies",
            f"MANIFEST COPY DRIFT — the resolved manifest and its peer copy hold "
            f"different content at the canonical-JSON level. repo copy "
            f"({MANIFEST}) content_sha256={result['primary_sha256']} "
            f"(manifest_version={result['primary_version']!r}); peer copy "
            f"({peer_path}, source: {peer_source}) content_sha256="
            f"{result['peer_sha256']} (manifest_version={result['peer_version']!r}). "
            f"The version field CANNOT detect this (same_version_number="
            f"{result['same_version_number']}): a one-field content edit leaves the "
            f"version untouched. Reconcile the copies — reinstall the canonical "
            f"manifest into the peer location (and restamp that copy's "
            f"MANIFEST-SOURCE.txt), or bring the repo copy back to the peer's "
            f"content — then re-run this check. Rollback flag (documents the "
            f"skip, never hides it): PRESENTATION_MANIFEST_COPY_DRIFT=0.")
    return drift


def warn_checks(manifest, ruleset_codes):
    """W1 — the STEP CONTRACT, in warn-mode (Rule 3.5 stage 1).
    A9 — reverse lockstep: every manifest in_ruleset:true AF code must have a
    Section-5 row in the MASTER ruleset. WARNING only (D6) — reports, never fails.

    Every phase should declare BOTH `executor` (who runs the step) and `verifier` (what
    proves it ran). Measured 2026-07-25: zero of 20 phases in the installed v18 manifest
    and zero of 26 in the canonical v25 manifest declare `executor`, and `verifier` is
    not a field in either. A fail-closed version of this check would therefore fail every
    phase on day one, so it reports and returns; the count IS the work list.

    Returns a list of {check, item, detail} dicts for the SEPARATE warnings list. It must
    never be added to `drift`: main() exits 4 on any drift entry, and two callers treat
    non-zero as a hard stop (the CI lockstep job, and presentation-canonical-entry.sh's
    GATE 3, which maps it to AF-CANONICAL-RENDER-BYPASS / exit 7).

    W2 is NOT produced here anymore: FIX-PLAN Item 16 promoted the
    undeclared-fanout-width condition from this advisory list to a drift class
    in run_checks (the check keeps its W2 name). What remains warn-mode is
    the step contract (W1) and the A9 reverse-lockstep report."""
    warns = []
    # A9: every manifest in_ruleset:true code must have a Section-5 row.
    # WARNING only (D6) — reports, never fails.
    for a in manifest["autofails"]:
        if a.get("in_ruleset") is True and a["code"] not in ruleset_codes:
            warns.append({
                "check": "A9",
                "item": a["code"],
                "detail": (f"AF {a['code']} is manifest in_ruleset:true but has no "
                           f"row in the MASTER ruleset Section 5. {EXTENSION_STEP['A9']}"),
            })
    for ph in manifest["phases"]:
        missing = [k for k in ("executor", "verifier") if not ph.get(k)]
        if missing:
            warns.append({
                "check": "W1",
                "item": ph["id"],
                "detail": (f"phase {ph['id']} declares no {' and no '.join(missing)}. "
                           f"{WARN_STEP['W1']}"),
            })
    # W2 (undeclared fanout width) was promoted out of this advisory list by
    # FIX-PLAN Item 16: it is a drift class in run_checks now. See the W2
    # section there.
    return warns


def run_checks(manifest, bd, ruleset_codes, role_stems, sop_files):
    drift = []  # list of {check, item, detail, class}

    def add(check, item, detail):
        # FIX-23(a) — every drift item carries a `class` so the canonical door
        # (GATE 3) can tell SOP-LIBRARY maintenance debt from RENDER-PATH drift.
        # A5 (undeclared roles) and A6 (owning_role -> missing .md) are library-only:
        # they do not change render correctness and MUST NOT brick the render path.
        # Every other class (A1-A4/A7/A8, B*, C*, D*, E*, V*) is render-path: the
        # actual renderer has drifted from the manifest/ruleset and must fail closed.
        if check in ("A5", "A6"):
            cls = "A5/A6"  # library-only
        else:
            cls = "render_path"
        drift.append({"check": check, "item": item, "detail": detail, "class": cls})

    phases = manifest["phases"]
    autofails = manifest["autofails"]
    roles = manifest["roles"]

    manifest_af_codes = {a["code"] for a in autofails}
    manifest_role_ids = {r["id"] for r in roles}
    chk_funcs = bd["chk_funcs"]
    defined_names = bd["defined_names"]

    # checkers named by manifest phases (primary preflight + additional_preflights)
    phase_checkers = set()
    for ph in phases:
        pf = ph.get("preflight")
        if pf and pf.get("checker"):
            phase_checkers.add(pf["checker"])
        # additional_preflights: list of {checker, required, label} entries (AF-RESEARCH-UNCITED pattern)
        for ap in ph.get("additional_preflights", []):
            if ap.get("checker"):
                phase_checkers.add(ap["checker"])
    # _chk_* names referenced by autofail py_symbols (e.g. _chk_coverage via AF-COVERAGE-1)
    autofail_chk_symbols = {a.get("py_symbol") for a in autofails
                            if a.get("py_symbol", "").__class__ is str and a.get("py_symbol", "").startswith("_chk_")}
    referenced_checkers = phase_checkers | autofail_chk_symbols

    # -------- (W2) FANOUT WIDTH: declared, or the gate fails (FIX-PLAN Item 16) --------
    # A phase that declares a `fanout` field but no `workers` key runs its
    # fan-out at the Phase.workers fallback of 1: a serial pocket inside a
    # parallel pipeline. Item 11 (B23) made the condition loud at advisory
    # level (Manifest.fanout_width_warnings at load, this check as warn-mode
    # W2, the run record); Item 16 promotes it to drift, so an undeclared
    # fanout width changes this script's exit code and its in_sync verdict.
    # The raw dict test mirrors manifest.py's own parse (fanout carried only
    # when it is a dict; workers declared only when present and not null):
    # the same condition Manifest.fanout_width_warnings computes on the
    # parsed side. The fix is a declaration, never a code change: the phase's
    # own fanout batch_width, or an explicit 1 for a deliberately serial
    # phase (the P9-SPEECH shape).
    for ph in phases:
        if isinstance(ph.get("fanout"), dict) and ph.get("workers") is None:
            add("W2", ph["id"],
                f"phase {ph['id']} declares a fanout field but no workers; "
                f"fan-out width falls back to 1 (serial). "
                f"{EXTENSION_STEP['W2']}")

    # -------- (A) STACK-AHEAD-OF-CODE --------

    # A1 phase -> preflight checker must be a defined _chk_* in build_deck.py
    # A2 manifest checker must be defined (A1/A2 collapse to: the named checker exists)
    for ph in phases:
        pf = ph.get("preflight")
        if not pf or not pf.get("required"):
            pass
        else:
            checker = pf.get("checker")
            if not checker:
                add("A1", ph["id"],
                    f"phase {ph['id']} has preflight.required:true but names no checker. "
                    f"{EXTENSION_STEP['A1']}.")
            elif checker not in chk_funcs:
                add("A2", checker,
                    f"manifest phase {ph['id']} names checker {checker!r}, which is not "
                    f"defined as a `def {checker}` in build_deck.py. {EXTENSION_STEP['A2']}.")
        # additional_preflights: same A1/A2 check for each extra checker entry
        for ap in ph.get("additional_preflights", []):
            if not ap.get("required"):
                continue
            ap_checker = ap.get("checker")
            if not ap_checker:
                add("A1", ph["id"],
                    f"phase {ph['id']} additional_preflight has required:true but names no checker. "
                    f"{EXTENSION_STEP['A1']}.")
            elif ap_checker not in chk_funcs:
                add("A2", ap_checker,
                    f"manifest phase {ph['id']} additional_preflight names checker {ap_checker!r}, "
                    f"which is not defined as a `def {ap_checker}` in build_deck.py. "
                    f"{EXTENSION_STEP['A2']}.")

    # A3 AF row enforced_by build_deck -> py_symbol (and any secondary_py_symbols) must exist
    for a in autofails:
        if a.get("enforced_by") == "build_deck":
            sym = a.get("py_symbol")
            if not sym:
                add("A3", a["code"],
                    f"AF {a['code']} is declared enforced_by:build_deck but has no "
                    f"py_symbol. {EXTENSION_STEP['A3']}.")
            elif sym not in defined_names:
                add("A3", a["code"],
                    f"AF {a['code']} is declared build_deck-enforced via {sym!r}, which "
                    f"does not exist in build_deck.py (not a defined _chk_/function/constant). "
                    f"{EXTENSION_STEP['A3']}.")
            # secondary_py_symbols: additional symbols this AF code depends on (e.g. constants)
            for sec_sym in a.get("secondary_py_symbols", []):
                if sec_sym not in defined_names:
                    add("A3", a["code"],
                        f"AF {a['code']} secondary_py_symbol {sec_sym!r} does not exist "
                        f"in build_deck.py. {EXTENSION_STEP['A3']}.")

    # A4 every Section-5 ruleset code must be present in manifest.autofails
    for code in sorted(ruleset_codes):
        if code not in manifest_af_codes:
            add("A4", code,
                f"AF {code} is in the MASTER ruleset Section 5 but absent from "
                f"PIPELINE-MANIFEST.autofails. {EXTENSION_STEP['A4']} "
                f"(classify enforced_by + py_symbol).")

    # A5 every shipped role file stem must be declared in manifest.roles
    for stem in sorted(role_stems):
        if stem not in manifest_role_ids:
            add("A5", stem,
                f"role {stem} ships in the role library but is not in "
                f"PIPELINE-MANIFEST.roles. {EXTENSION_STEP['A5']} "
                f"(declare its owns_phase, or null).")

    # A6 every phase owning_role must be a real role file stem
    for ph in phases:
        owner = ph.get("owning_role")
        if owner and owner not in role_stems:
            add("A6", ph["id"],
                f"phase {ph['id']} owning_role {owner!r} has no role-library file "
                f"(presentations/{owner}.md). {EXTENSION_STEP['A6']}.")

    # A7 every phase sop_refs file (pre-'#') must exist in the sops dir
    for ph in phases:
        for ref in ph.get("sop_refs", []):
            fname = str(ref).split("#", 1)[0].strip()
            if not fname:
                continue
            if fname not in sop_files:
                add("A7", f"{ph['id']}:{fname}",
                    f"phase {ph['id']} references SOP {fname!r}, which is not present "
                    f"in the sops dir ({SOPS_DIR}). {EXTENSION_STEP['A7']}.")

    # A8 every phase emits.checks entry must be a defined name (constant or function)
    # in build_deck.py. A manifest phase that declares it emits a named check whose
    # symbol does not exist in the renderer is drift — the check moved or was renamed
    # in the Python but the manifest still advertises the old name (or vice versa).
    # This is what makes the manifest's emits.checks a REAL guard, not just a label.
    for ph in phases:
        emits = ph.get("emits")
        if not isinstance(emits, dict):
            continue
        for chk in emits.get("checks", []) or []:
            if chk not in defined_names:
                add("A8", f"{ph['id']}:{chk}",
                    f"phase {ph['id']} emits.checks names {chk!r}, which is not defined "
                    f"in build_deck.py (no matching constant or function). "
                    f"{EXTENSION_STEP['A8']}.")

    # -------- (B) CODE-AHEAD-OF-STACK --------

    # B1 orphan _chk_* defined in build_deck.py but referenced by no manifest
    #    phase checker AND no autofail py_symbol.
    for fn in sorted(chk_funcs):
        if fn not in referenced_checkers:
            add("B1", fn,
                f"build_deck.py defines {fn} but no manifest phase preflight.checker "
                f"and no autofails[].py_symbol references it. {EXTENSION_STEP['B1']}.")

    # B2 orphan AF-* string cited in build_deck.py but absent from manifest.autofails
    for code in sorted(bd["af_strings"]):
        if code not in manifest_af_codes:
            add("B2", code,
                f"build_deck.py cites {code} but it is absent from "
                f"PIPELINE-MANIFEST.autofails. A renderer must not cite an unregistered "
                f"AF code. {EXTENSION_STEP['B2']}.")

    # -------- (C) CHECKER-SCRIPT-AHEAD-OF-STACK (HOLE B) --------
    # C1 every AF code EMITTED by a registered check_script must be a registered manifest
    # code. sync_check used to scan ONLY build_deck.py, so a code emitted by
    # pitch_engines_check.py / intelligence_engines_check.py could fail a deck while being
    # absent from the registry (exactly how AF-NARRATIVE-HARMONY went undetected — HOLE A).
    emitted = parse_check_scripts(manifest)
    for code in sorted(emitted):
        if code not in manifest_af_codes:
            srcs = ", ".join(emitted[code])
            add("C1", code,
                f"checker script(s) [{srcs}] EMIT {code} (a `\"code\": \"{code}\"` problem "
                f"dict) but it is absent from PIPELINE-MANIFEST.autofails — a deck can be "
                f"failed by a code the registry does not declare. {EXTENSION_STEP['C1']}.")

    # -------- (E) PHASE CLIENT-REPORT DRIFT --------
    # E1: every phase must carry a client_report block (added in manifest v21 as part of
    #     the per-step progress-report gate; Fix 4c).  A phase without client_report
    #     means the runner cannot emit step start/done messages for it.
    for ph in phases:
        if not ph.get("client_report"):
            add("E1", ph["id"],
                f"phase {ph['id']} is missing a 'client_report' block "
                f"(manifest v21+ requires every phase to carry "
                f"{{\"start_template\":\"...\",\"done_template\":\"...\"}} so the "
                f"runner can emit client progress messages). Add a client_report "
                f"object to this phase in PIPELINE-MANIFEST.json and bump manifest_version.")

    # E2: every phase with long_running:true must also declare heartbeat_minutes.
    for ph in phases:
        if ph.get("long_running") and not ph.get("heartbeat_minutes"):
            add("E2", ph["id"],
                f"phase {ph['id']} is marked long_running:true but declares no "
                f"heartbeat_minutes. The watchdog needs to know the polling interval "
                f"for long phases (e.g. heartbeat_minutes:10). Add heartbeat_minutes "
                f"to this phase in PIPELINE-MANIFEST.json.")

    # E3: EVERY phase — not just long_running ones — must carry a heartbeat_minutes
    # value, and it must be a sane value IN RANGE, not merely present and positive.
    # WI-10 (CHANGELOG v22.0.5) deliberately put heartbeat_minutes on all 36 phases, not
    # only the 3 marked long_running:true; E2 alone only re-derives that 3-phase subset
    # and is presence-only for it, so stripping the field from the other 33 phases (a
    # full revert of WI-10 everywhere except the long_running phases) produced ZERO drift
    # items and sync_check kept exiting 0 — the anti-silence watchdog protection can
    # evaporate from 33 of 36 phases with no alarm. E3's first cut (2026-08-13) closed
    # that hole but only checked presence + hb > 0, with NO UPPER BOUND — an adversarial
    # re-attack proved that is STRICTLY WORSE than the gap it closed: setting
    # heartbeat_minutes=999999999 on the same 33 phases is present and positive, so it
    # sailed through with zero drift, and the runtime then handed that value straight to
    # the watchdog — a ~2,853-year stall threshold that reports a 12-hour-silent job
    # HEALTHY (the deleted-field gap, by contrast, still tripped the budget-minutes
    # fallback at runtime and was detected). E3 now asserts a RANGE — every phase,
    # independent of long_running, naming every offending phase rather than passing on a
    # single instance. MAX_HEARTBEAT_INTERVAL_MINUTES (imported above) is not an arbitrary
    # constant: it is this engine's own PHASE_BUDGET_MINUTES maximum — the longest any
    # phase is ever allowed to run — so it costs the legitimate path nothing (real values
    # run 15-120) while rejecting a manifest that only LOOKS positive.
    #
    # PER-PHASE FOLLOW-UP: the flat 240-minute ceiling above is the slowest phase in the
    # WHOLE engine, not a bound on any ONE phase. Applied globally it let a 15-minute
    # phase (e.g. most of the 36) declare heartbeat_minutes:240 and still pass — a
    # plausible in-manifest edit that blinds the stall detector for that phase alone
    # while leaving E3 green. Each phase's ceiling is therefore tightened to
    # min(MAX_HEARTBEAT_INTERVAL_MINUTES, that phase's own PHASE_BUDGET_MINUTES entry) —
    # a phase may never declare a checkpoint cadence looser than its own total timeout.
    for ph in phases:
        hb = ph.get("heartbeat_minutes")
        phase_budget = PHASE_BUDGET_MINUTES.get(ph["id"], DEFAULT_PHASE_BUDGET_MINUTES)
        phase_ceiling = min(MAX_HEARTBEAT_INTERVAL_MINUTES, phase_budget)
        if hb is None:
            add("E3", ph["id"],
                f"phase {ph['id']} declares no heartbeat_minutes. Manifest v45+ "
                f"(WI-10) requires EVERY phase — not only long_running:true ones — "
                f"to carry a heartbeat_minutes value so the watchdog always knows "
                f"the client-report polling interval. Add heartbeat_minutes to this "
                f"phase in PIPELINE-MANIFEST.json.")
        elif not isinstance(hb, int) or isinstance(hb, bool) or hb <= 0:
            add("E3", ph["id"],
                f"phase {ph['id']} declares heartbeat_minutes={hb!r}, which is not a "
                f"sane positive integer. heartbeat_minutes must be a whole number of "
                f"minutes > 0 (the manifest's existing values run 15-120). Fix the "
                f"value for this phase in PIPELINE-MANIFEST.json.")
        elif hb > phase_ceiling:
            add("E3", ph["id"],
                f"phase {ph['id']} declares heartbeat_minutes={hb}, which exceeds the "
                f"{phase_ceiling}-minute ceiling for THIS phase (min of the "
                f"{MAX_HEARTBEAT_INTERVAL_MINUTES}-minute engine-wide HARDEN G3 cap and "
                f"this phase's own {phase_budget}-minute PHASE_BUDGET_MINUTES entry). A "
                f"value this large does not mean \"this phase checkpoints rarely\" — it "
                f"is past the longest this phase is ever allowed to run, so it can only "
                f"blind the watchdog for this phase specifically (e.g. a 15-minute phase "
                f"declaring heartbeat_minutes:240 -> the stall detector never fires while "
                f"that phase runs). The manifest's existing values run 15-120. Fix the "
                f"value for this phase in PIPELINE-MANIFEST.json.")

    # -------- (D) DELIVERABLE-SET DRIFT --------
    # D1/D2: the key set in manifest.deliverables_required must exactly match
    # the key set in build_deck.py's DELIVERABLES_REQUIRED list.
    # This is a bidirectional lockstep on the output artifact set so a deliverable
    # added to the manifest but missing from the gate (or vice versa) auto-fails.
    # EXCEPTION (Feature L2-G): a deliverable marked `produced_later: true` is produced
    # by a phase that runs AFTER build_deck's P8 assembly postflight (e.g. webinar_mp4
    # at P9.6-WEBINAR-VIDEO, order 8.92). build_deck's postflight gate MUST NOT require
    # it (that gate runs at assembly, before the later phase), so it is intentionally
    # absent from build_deck.DELIVERABLES_REQUIRED and is NOT subject to D1. It is still
    # wired into build_bundle_files / client_package_files and gated by
    # fix_bundle_complete.py + delivery_gate.py, which run at closeout.
    manifest_deliverable_keys = set()
    for d in manifest.get("deliverables_required", []):
        if isinstance(d, dict) and "key" in d and not d.get("produced_later"):
            manifest_deliverable_keys.add(d["key"])

    bd_deliverable_keys = bd.get("deliverable_keys") or set()

    if manifest_deliverable_keys or bd_deliverable_keys:
        # D1: key in manifest but not in build_deck.py DELIVERABLES_REQUIRED
        for key in sorted(manifest_deliverable_keys - bd_deliverable_keys):
            add("D1", key,
                f"deliverable key {key!r} is in PIPELINE-MANIFEST.deliverables_required "
                f"but absent from build_deck.py DELIVERABLES_REQUIRED. "
                f"{EXTENSION_STEP['D1']}.")
        # D2: key in build_deck.py DELIVERABLES_REQUIRED but not in manifest
        for key in sorted(bd_deliverable_keys - manifest_deliverable_keys):
            add("D2", key,
                f"deliverable key {key!r} is in build_deck.py DELIVERABLES_REQUIRED "
                f"but absent from PIPELINE-MANIFEST.deliverables_required. "
                f"{EXTENSION_STEP['D2']}.")

    return drift


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def _print_warnings(warnings, manifest):
    if warnings:
        print(f"\n(W) STEP-CONTRACT WARNINGS — ADVISORY, exit code unaffected "
              f"({len(warnings)} of {len(manifest['phases'])} phases):", file=sys.stderr)
        for w in warnings:
            print(f"  WARN {w['check']}: [{w['item']}] {w['detail']}", file=sys.stderr)
        print(f"\n{len(warnings)} warning(s). These do NOT fail the check. Drive the count "
              f"to zero, then promote W1 to fail-closed in a separate change.", file=sys.stderr)


def report_human(drift, warnings, manifest, explain):
    if not drift:
        print("=== sync_check: PRESENTATIONS SOP <-> build_deck.py LOCKSTEP ===")
        print(f"manifest_version: {manifest['manifest_version']}")
        print(f"phases: {len(manifest['phases'])}  autofails: {len(manifest['autofails'])}  "
              f"roles: {len(manifest['roles'])}")
        print("IN SYNC — the Python renderer, the MASTER ruleset Section-5 table, the "
              "role roster, and the SOP set all match PIPELINE-MANIFEST.json.")
        _print_warnings(warnings, manifest)
        return
    a = [d for d in drift if d["check"].startswith("A")]
    b = [d for d in drift if d["check"].startswith("B")]
    c = [d for d in drift if d["check"].startswith("C")]
    d_items = [x for x in drift if x["check"].startswith("D")]
    e = [d for d in drift if d["check"].startswith("E")]
    m = [d for d in drift if d["check"].startswith("M")]
    v = [d for d in drift if d["check"].startswith("V")]
    w = [d for d in drift if d["check"].startswith("W")]
    print("=== sync_check: DRIFT DETECTED — LOCKSTEP BROKEN (AF-SYNC) ===", file=sys.stderr)
    if a:
        print("\n(A) STACK-AHEAD-OF-CODE — the SOP/role/gate stack moved; build_deck.py "
              "(or the manifest) did not:", file=sys.stderr)
        for d in a:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if b:
        print("\n(B) CODE-AHEAD-OF-STACK — build_deck.py moved; the manifest/ruleset "
              "did not:", file=sys.stderr)
        for d in b:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if c:
        print("\n(C) CHECKER-SCRIPT-AHEAD-OF-STACK — a registered QC-checker script EMITS "
              "an AF code the manifest does not declare (HOLE B):", file=sys.stderr)
        for d in c:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if d_items:
        print("\n(D) DELIVERABLE-KEY DRIFT — a required deliverable key is declared on one "
              "side of the contract and not the other:", file=sys.stderr)
        for d in d_items:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if e:
        print("\n(E) PHASE-STRUCTURE DRIFT — a manifest phase is missing a required "
              "structural block (client_report; heartbeat_minutes on long_running "
              "phases E2 and heartbeat_minutes on EVERY phase E3):",
              file=sys.stderr)
        for d in e:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if m:
        print("\n(M) MANIFEST-COPY DRIFT — the resolved manifest and its peer copy "
              "(materialized department / $PRESENTATION_MANIFEST_COPY) hold different "
              "content at the canonical-JSON level (FIX 32):", file=sys.stderr)
        for d in m:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if v:
        print("\n(V) VALUE DRIFT — the names match but the NUMBERS do not (the cited "
              "floor/ceiling integer != the code constant):", file=sys.stderr)
        for d in v:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    if w:
        print("\n(W) FANOUT-WIDTH DRIFT: a phase declares a fanout field but no "
              "workers, so its fan-out width would fall back to 1 (serial) "
              "(FIX-PLAN Item 16):", file=sys.stderr)
        for d in w:
            print(f"  DRIFT {d['check']}: [{d['item']}] {d['detail']}", file=sys.stderr)
    print(f"\n{len(drift)} drift item(s). See SOP-SLIDE-06-EXTENSION-AND-SYNC: any "
          "change to a Presentations SOP/role/gate MUST update PIPELINE-MANIFEST.json "
          "(+ bump manifest_version), build_deck.py, the MASTER ruleset, and a test.",
          file=sys.stderr)
    _print_warnings(warnings, manifest)


# ---------------------------------------------------------------------------
# --sops-only: THE SOP AUDIT  [QC-WI-11 adversarial finding, re-scored 2026-08-13]
# ---------------------------------------------------------------------------
# THE GAP THIS CLOSES
# -------------------
# WORK-ITEM-11's acceptance criterion (MASTER-SPEC-2026-08-09.md:419) was:
#
#   python3 scripts/sync_check.py --sops-only 2>&1 | grep -c "HIGH"
#   # Must return 0.
#
# Two independent facts made that criterion unconditionally satisfiable:
#   1. `--sops-only` was never a recognised flag (main() only ever read
#      `--json` / `--explain` out of argv) — it was silently swallowed and the
#      script ran its normal full check regardless of what was passed.
#   2. The literal string "HIGH" appeared nowhere in sync_check.py's output —
#      no check anywhere emits it — so `grep -c "HIGH"` returned 0 whether the
#      tree was pristine, had every one of this unit's HIGH-severity fixes
#      reverted, or could not even run (exit 2).
#
# This function makes `--sops-only` real and makes "HIGH" mean something:
# three independently-verified-safe (zero false positives against the current,
# correct SOP corpus — see commit message) mechanical checks, each targeting a
# GENERAL CLASS of SOP defect, not a hardcoded filename or a replay of one
# specific adversarial string:
#
#   phantom-symbol   — a SOP cites `build_deck.<name>` or `` `_chk_<name>` ``
#                       that is not actually defined anywhere in build_deck.py
#                       (the exact shape of the F10 regression: a symbol
#                       renamed/typo'd in prose after the code moved).
#   stale-repo-path  — a SOP cites a repo-root-relative path (a numbered
#                       top-level dept dir, `universal-sops/`, or `docs/`) that
#                       does not exist on disk (the F1 class: a directory
#                       reference that drifted after a file moved).
#   unresolved-reg   — a SOP still carries the literal "PENDING Agent W3"
#                       registration-debt marker this department's own doctrine
#                       uses to track a gate that is authored but not yet
#                       mechanically wired (SOP-MECHANICAL-ENFORCEMENT-REGISTRY.md).
#                       Deliberately this EXACT phrase, not bare "PENDING" —
#                       "PENDING" alone is a normal, frequent, legitimate
#                       in-flight-deliverable placeholder elsewhere in this SOP
#                       set (e.g. `[PRICE PENDING]`, `[PROOF PENDING]`) and
#                       flagging it would fail closed on innocent SOP content.
#
# Every finding is reported at severity HIGH (this audit does not emit LOW —
# add a class here only when it is a real, checked defect, never a style nit).
# An UNRESOLVED input (SOPS_DIR missing, a SOP unreadable, build_deck.py
# unparseable) is a FATAL exit(2) via the existing _fatal()/parse_build_deck()
# paths above — this audit never treats "could not check" as "nothing found".
def sop_audit(sops_dir, bd, repo_root):
    findings = []
    if not sops_dir.is_dir():
        _fatal(f"--sops-only: sops dir not found: {sops_dir}")

    symbol_re = re.compile(r'`build_deck\.([A-Za-z_][A-Za-z0-9_]*)`|`(_chk_[A-Za-z0-9_]+)`')
    path_re = re.compile(r'`((?:\d\d-[a-z0-9-]+|universal-sops|docs)/[A-Za-z0-9_./-]*)`')
    defined_names = bd["defined_names"]

    for sop in sorted(sops_dir.glob("*.md")):
        try:
            lines = sop.read_text().splitlines()
        except Exception as exc:  # noqa: BLE001
            _fatal(f"--sops-only: cannot read {sop}: {exc}")
        for lineno, line in enumerate(lines, 1):
            for m in symbol_re.finditer(line):
                sym = m.group(1) or m.group(2)
                if sym == "py":  # `build_deck.py` — the file itself, not a symbol
                    continue
                if sym not in defined_names:
                    findings.append({
                        "severity": "HIGH", "class": "phantom-symbol",
                        "sop": sop.name, "line": lineno,
                        "detail": f"cites `{sym}` — not defined anywhere in {BUILD_DECK.name}. "
                                  f"Either the symbol was renamed/removed in code and this SOP's "
                                  f"prose was not updated, or the citation is a typo.",
                    })
            for m in path_re.finditer(line):
                path_str = m.group(1)
                if repo_root is None:
                    continue  # no repo root resolvable (e.g. standalone deployed box) — not checkable here
                if not (repo_root / path_str).exists():
                    findings.append({
                        "severity": "HIGH", "class": "stale-repo-path",
                        "sop": sop.name, "line": lineno,
                        "detail": f"cites repo path `{path_str}` which does not exist "
                                  f"relative to the repo root ({repo_root}). The file/dir it "
                                  f"once pointed to may have moved.",
                    })
            if "PENDING Agent W3" in line:
                findings.append({
                    "severity": "HIGH", "class": "unresolved-registration",
                    "sop": sop.name, "line": lineno,
                    "detail": "carries the \"PENDING Agent W3\" registration-debt marker. "
                              "Per SOP-MECHANICAL-ENFORCEMENT-REGISTRY.md, either wire the "
                              "declared gate (add the _chk_ function + manifest entry) or mark "
                              "it REGISTRATION STATUS: DOCTRINE-ONLY and remove this marker.",
                })
    return findings


def report_sop_audit(findings):
    if not findings:
        print("=== sync_check --sops-only: SOP AUDIT ===")
        print("Zero findings. SOP corpus clean on all three checks "
              "(phantom-symbol, stale-repo-path, unresolved-registration).")
        return
    print("=== sync_check --sops-only: SOP AUDIT — FINDINGS ===", file=sys.stderr)
    for f in findings:
        print(f"  {f['severity']} [{f['class']}] {f['sop']}:{f['line']} {f['detail']}", file=sys.stderr)
    print(f"\n{len(findings)} HIGH finding(s).", file=sys.stderr)


# Every flag main() understands. An arg starting with `--` that is NOT in this
# set is a FATAL usage error (exit 2), not a silent no-op — the WI-11 gap was
# exactly a flag nobody recognised being swallowed instead of rejected.
KNOWN_FLAGS = {"--json", "--explain", "--sops-only"}


def main():
    argv = sys.argv[1:]
    unknown = [a for a in argv if a.startswith("--") and a not in KNOWN_FLAGS]
    if unknown:
        print(f"FATAL (sync_check cannot run): unrecognized flag(s) {unknown} — "
              f"known flags are {sorted(KNOWN_FLAGS)}. A flag nobody recognises must "
              f"never be silently ignored.", file=sys.stderr)
        sys.exit(2)
    as_json = "--json" in argv
    explain = "--explain" in argv
    sops_only = "--sops-only" in argv

    if sops_only:
        bd = parse_build_deck()
        findings = sop_audit(SOPS_DIR, bd, _REPO_ROOT)
        if as_json:
            print(json.dumps({
                "in_sync": not findings,
                "findings": findings,
                "finding_count": len(findings),
            }, indent=2))
        else:
            report_sop_audit(findings)
        sys.exit(4 if findings else 0)

    manifest = load_manifest()
    bd = parse_build_deck()
    ruleset_codes = parse_master_ruleset_section5()
    if len(ruleset_codes) < RULESET_MIN_SECTION5_CODES:
        refuse(f"Section-5 registry at {MASTER_RULESET} declares {len(ruleset_codes)} codes; "
               f"the canonical cluster registry declares {RULESET_MIN_SECTION5_CODES}. "
               f"provenance={RULESET_PROVENANCE}. Refusing to check drift against a truncated registry.")
    role_stems, sop_files = scan_roles_and_sops(manifest)

    drift = run_checks(manifest, bd, ruleset_codes, role_stems, sop_files)
    # (V) value-level drift — the cited NUMBER must equal the code constant.
    drift += value_checks(MANIFEST.read_text())
    # (M) manifest-COPY drift (FIX 32) — canonical-JSON content hash of this
    # resolved manifest vs the peer copy (materialized department default or
    # $PRESENTATION_MANIFEST_COPY). Skips (reported, never silent) on a
    # single-copy checkout or the documented =0 rollback flag.
    drift += copy_drift_checks(manifest)
    # (W) warn-mode. SEPARATE list. Never merged into `drift` — see warn_checks().
    warnings = warn_checks(manifest, ruleset_codes)

    if as_json:
        # FIX-23(a) — expose the render-path vs library-only split so the canonical
        # door's GATE 3 can classify without re-parsing every drift item itself.
        render_path = [x for x in drift if x.get("class") != "A5/A6"]
        library_only = [x for x in drift if x.get("class") == "A5/A6"]
        print(json.dumps({
            "in_sync": not drift,
            "manifest_version": manifest["manifest_version"],
            "counts": {"phases": len(manifest["phases"]),
                       "autofails": len(manifest["autofails"]),
                       "roles": len(manifest["roles"])},
            "drift": drift,
            "drift_summary": {
                "total": len(drift),
                "render_path": len(render_path),
                "library_only": len(library_only),
            },
            "warnings": warnings,
            "warn_count": len(warnings),
        }, indent=2))
    else:
        report_human(drift, warnings, manifest, explain)

    sys.exit(4 if drift else 0)


if __name__ == "__main__":
    main()
