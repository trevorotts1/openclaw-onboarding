#!/usr/bin/env bash
# ============================================================
#  skill-content-hash.sh — Shared Content-Hash Helper (Fix A1)
#
#  PURPOSE: Produce a deterministic per-skill content manifest
#  from a skills root directory. Used by update-skills.sh to
#  gate the version-stamp write on actual content parity, not
#  just a string match.
#
#  USAGE:
#    bash skill-content-hash.sh <skills-root-dir> [--hash-version 1|2]
#
#  OUTPUT (to stdout):
#    One line per non-archived skill:
#      <skill-name>|<sha256-of-sorted-file-list-and-contents>
#    Then a single hash-version line:
#      __HASH_VERSION__|<1|2>
#    Final line:
#      __TREE_SHA__|<rollup-hash-over-all-per-skill-digests>
#
#  HASH VERSIONS (F-16, Fable plan 2026-12-05):
#    1  legacy: regular files only, "rel:sha256" lines. What every box stamp,
#       .onboarding-content-manifest.json and check-updates.sh A4 were minted on.
#    2  links are content: every symbolic link adds "rel -> target".
#       Skill 42 is 381 links to skill 23 with zero regular files, so under v1 it
#       hashed `empty` and a repointed link was undetectable.
#    Default is 1 so a pre-existing stamp can never read as drift. Callers that
#    want link coverage pass --hash-version 2 and record __HASH_VERSION__ with
#    the digest, so the comparison is like-for-like (F-16 caution).
#
#  EXIT CODES:
#    0  — success
#    1  — skills-root-dir argument missing or not a directory
#    2  — unrecognised --hash-version
#    9  — neither shasum nor sha256sum is available
# ============================================================
set -euo pipefail

HASH_VERSION=1
_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --hash-version) HASH_VERSION="${2:-}"; shift 2 ;;
    --hash-version=*) HASH_VERSION="${1#*=}"; shift ;;
    *) _ARGS+=("$1"); shift ;;
  esac
done
case "$HASH_VERSION" in
  1|2) ;;
  *) echo "ERROR: --hash-version must be 1 or 2 (got '$HASH_VERSION')" >&2; exit 2 ;;
esac

SKILLS_ROOT="${_ARGS[0]:-}"
if [[ -z "$SKILLS_ROOT" || ! -d "$SKILLS_ROOT" ]]; then
  echo "ERROR: skill-content-hash.sh requires a skills root directory as \$1" >&2
  exit 1
fi

_X11_CLIENT_FILES=$'\n'"${OC_X11_PRESERVE_EXCLUDE:-}"$'\n'"$(cat "$SKILLS_ROOT/.75-drama-song-ad-factory.x11-client-files" 2>/dev/null || true)"$'\n'

# ----------------------------------------------------------
# Detect SHA-256 tool once; fail loud if neither is present.
# ----------------------------------------------------------
# PERFORMANCE (ONB-FASTUPDATE): prefer sha256sum (one small C process) over
# `shasum -a 256` (a Perl script; on Docker boxes the Linuxbrew Perl one comes
# first on PATH and costs 40 ms per file, ~9 minutes for a 13k-file tree). Both
# print the same digest. The whole tree is hashed in ONE python3 pass below when
# python3 is present; the per-file shell loop is only the fallback.
_SHA_CMD=""
if command -v sha256sum >/dev/null 2>&1; then
  _SHA_CMD="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
  _SHA_CMD="shasum -a 256"
fi
_PY=""
if command -v python3 >/dev/null 2>&1 && python3 -c 'import hashlib' >/dev/null 2>&1; then
  _PY="python3"
fi
if [[ -z "$_SHA_CMD" && -z "$_PY" ]]; then
  echo "ERROR: neither 'shasum' nor 'sha256sum' found — cannot compute content hashes" >&2
  exit 9
fi

# Helper: hash bytes from stdin
_hash_stdin() {
  if [[ -n "$_SHA_CMD" ]]; then
    $_SHA_CMD | awk '{print $1}'
  else
    python3 -c 'import hashlib,sys;print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
  fi
}

# ----------------------------------------------------------
# _field_map_legal PATH — exit 0 when a config/field-map.json is in one of
# skill 59's two LEGAL disk states (shipped TEMPLATE, or fully STAMPED by the
# provisioner), 1 when it is neither.
#
# It re-states — it does not import — the template-shape law that
# 59-anthology-engine/scripts/anthology_registry.py self_test already enforces
# ("the two legal disk states ... a HALF-stamp, a drifted field_key or a blank
# field_id is never legal"), plus the row count pinned by
# provisioning.total_keys. Keeping the two definitions in agreement is what
# makes the exclusion safe: a box that passes skill 59's own self-test can
# never be judged illegal here, so this gate cannot withhold a stamp that the
# skill itself would accept.
#
# Nothing is written to stdout (this runs inside the manifest's stdout path).
# python3 absent -> exit 0 (out of scope): the first duty of this gate is to
# never withhold the stamp fleet-wide over a file another verifier owns.
# ----------------------------------------------------------
_field_map_legal() {
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - "$1" <<'PY' 2>/dev/null
import json, sys

_MISSING = object()

try:
    fm = json.load(open(sys.argv[1], encoding="utf-8"))
    prov = fm["provisioning"]
    rows = prov["fields"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("no rows")
    total = prov.get("total_keys")
    if isinstance(total, int) and len(rows) != total:
        raise ValueError("row count drifted from provisioning.total_keys")
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError("row is not an object")
        fk = r.get("field_key", _MISSING)
        fid = r.get("field_id", _MISSING)
        if fk is _MISSING or fid is _MISSING:
            raise ValueError("stamp key missing")
        if fk is None and fid is None:
            continue                      # the shipped TEMPLATE state
        if not isinstance(fk, str) or not fk or not fid:
            raise ValueError("half-stamp or blank stamp")
        intended = r.get("intended_key")
        if intended is not None and fk != intended:
            raise ValueError("drifted field_key")
except Exception:
    sys.exit(1)
sys.exit(0)
PY
}

# ----------------------------------------------------------
# _engine_settings_legal PATH — exit 0 when a Skill 75
# references/engine-settings.json is in one of its two LEGAL states: a JSON
# object whose "engine_enabled" is a boolean (false as shipped, true when the
# operator turned the engine on) and whose optional "reserve_gb" is a positive
# number. It is box state the release keeps over its own default on update and
# reinstall (oc_skill_box_state_overrides_shipped), so a box copy the operator
# set is not drift. Anything else — unparseable JSON, wrong type, no
# engine_enabled — stays IN SCOPE and still fails the content gate, exactly as
# a corrupted preserved field-map does. python3 absent -> exit 0 (out of
# scope): never withhold a stamp over a file another verifier owns.
# ----------------------------------------------------------
_engine_settings_legal() {
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - "$1" <<'PY' 2>/dev/null
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("engine_enabled"), bool):
        raise ValueError("engine_enabled must be a boolean")
    if "reserve_gb" in doc:
        r = doc["reserve_gb"]
        if isinstance(r, bool) or not isinstance(r, (int, float)) or not r > 0:
            raise ValueError("reserve_gb must be a positive number")
except Exception:
    sys.exit(1)
sys.exit(0)
PY
}

# ----------------------------------------------------------
# Volatile / local-only files to exclude from content hash.
#
# A3 HASH-RACE FIX (v12.39.0): install-time post-processors (hash-content-manifest.py,
# generate_how_to_use_docs.py) rewrite a small set of generated artifact files AFTER
# the SRC hash is computed but BEFORE the DEST hash is computed, producing a spurious
# SRC != DEST mismatch even when the installed content is fully correct.  These files
# are excluded from BOTH sides of the A3 comparison so the gate sees the same stable
# view on both sides.  The gate still detects a real partial download or content
# truncation because all non-generated role/SOP/persona .md files remain in scope.
#
# Files excluded here MUST be legitimately regenerated at install time by a
# deterministic pipeline whose output is already CI-verified by --check gates.
# ----------------------------------------------------------
_should_exclude() {
  local f="$1"
  local base
  base="${f##*/}"
  case "$base" in
    # Runtime/local markers written by the installer, not part of shipped content.
    .wired-*|.needs-client-input|skill-version.txt|.onboarding-version|.onboarding-content-manifest.json)
      return 0 ;;
    # Backup files created during rollback / pre-update copy.
    # *.bak-* covers Rescue Rangers box-side repair backups
    # (e.g. loop_common.py.bak-rr-261211-032-20261211T233740Z, RR-261210-015):
    # a repair backup sitting beside the live file must never fail A3 —
    # pass 2 on a client (2026-12-11) failed the content gate on skill 61
    # because the RR backup was hashed as shipped content. The live file
    # itself stays fully in scope, so tamper-detection is unchanged.
    *.bak|*.bak-*)
      return 0 ;;
    # Generated manifest: hash-content-manifest.py rewrites _index.json with a fresh
    # content_hashed_at / generated_at timestamp on every run, so SRC (pre-install)
    # and DEST (post-install) always differ even when all role content is identical.
    # CI's hash-content-manifest.py --check gate verifies the per-artifact content_sha
    # values are current before any release is tagged, so excluding this file from A3
    # does not weaken correctness — it removes a false-positive race condition.
    _index.json)
      return 0 ;;
    # Generated QC summary: regenerated by QC scripts as part of the release pipeline.
    # Its content is volatile (timestamps, run dates) and is not the integrity signal
    # that A3 is meant to protect.
    _qc-summary.md)
      return 0 ;;
    # Department "how-to-use" guides: generated by generate_how_to_use_docs.py and
    # committed in CI.  They can be re-rendered by the install pipeline and their
    # content may legitimately diverge on a freshly installed box before the first
    # agent run triggers the regenerator.  Real content integrity for these is verified
    # by the test-how-to-use-docs.sh gate, not A3.
    how-to-use-this-department.md)
      return 0 ;;
    # A3 LIVE-BOX RESOLVE FIX: the Anthology Engine's preflight.sh renders a resolved
    # model-map.json (OUT_DIR defaults to the skill dir) at install time on every
    # live-model box, so the file lands INSIDE the A3-hashed skill tree
    # (59-anthology-engine/model-map.json). It is ABSENT from the clean source tree
    # (only config/model-map.template.json is shipped), carries per-box resolved
    # tier→credential-LABEL bindings (never a key value), and therefore made the DEST
    # digest of 59-anthology-engine diverge from SRC on every live box — withholding
    # the version stamp fleet-wide. Its integrity is enforced separately by
    # preflight.sh --check (AF-AE-UNRESOLVED-MODELMAP / AF-AE-ANTHROPIC), so excluding
    # it does not weaken A3. Basename match ONLY hits the resolved artifact; the
    # shipped model-map.template.json (different basename) stays fully in scope. Same
    # class as the */OpenMontage/*, */node_modules/*, and */working/* exclusions.
    model-map.json)
      return 0 ;;
    # A2.5 EARLY CONTENT-GATE FIX (sibling to PR #2041): the updater's
    # box-state allow-list now puts the box's STAMPED
    # 59-anthology-engine/config/field-map.json back OVER the shipped template
    # on every roll (anthology_registry.py provision-fields writes field_key /
    # field_id / verified_at / location_masked into it in place). The release
    # ships the pristine TEMPLATE (every resolved slot null), so on any
    # provisioned box DEST bytes could never equal SRC bytes and A2.5/A3
    # withheld the version stamp deterministically (live roll
    # fleet-roll-20261014-063709:
    #   59-anthology-engine: expected=5510a154... found=4c570d46...
    #   A2.5 EARLY CONTENT-GATE FAILED ... No version stamp has been written.).
    # Same class and same basename-scoping style as model-map.json above; one
    # fix here covers every consumer of this helper (update-skills.sh A2.5,
    # A3 and the same-version content recheck, scripts/verify-skills-complete.sh,
    # 60-zhc-early-warning-system/scripts/ews_baseline.py), because they all
    # shell out to this single script.
    #
    # ONLY A LEGAL MAP IS OUT OF SCOPE. A HALF-stamp, a drifted field_key, a
    # blank field_id, a row count that drifted from provisioning.total_keys or
    # unparseable JSON is neither legal state, so it stays IN SCOPE and a
    # genuinely corrupted preserved copy still fails this gate — discrimination
    # is kept, only the two states the skill itself calls legal are waived.
    # The waived states keep their own enforcement (verify-fields,
    # anthology_registry self_test, qc-snapshot-fixture.sh), exactly as
    # preflight.sh --check owns model-map.json's.
    field-map.json)
      if _field_map_legal "$f"; then
        return 0
      fi
      return 1 ;;
    # A3 INSTALL-NOTE FIX: the installers of 48-facebook-ad-generator
    # (install.sh -> kie_install_note.py) and 59-anthology-engine (install.sh)
    # write an install-status.txt note INTO the installed skill dir at install
    # time on keyless boxes. It is ABSENT from the clean source tree (never
    # git-tracked), so it landed in the DEST digest only, making SRC != DEST
    # and falsely failing the A3 content gate — withholding the version stamp
    # on exactly the boxes that need it most. It is an install-run note, not
    # shipped content, so excluding it on BOTH sides does not weaken A3 (all
    # shipped .md/.py/.sh skill files remain in scope). Same class as
    # model-map.json above.
    install-status.txt)
      return 0 ;;
  esac
  case "$f" in
    */.git/*) return 0 ;;
    # Install-time Python bytecode: Python writes __pycache__/*.pyc / *.pyo into
    # the DEST skill dir when skill scripts execute at install time.  These files
    # (a) are absent from the source tree, (b) embed a per-run source hash/mtime
    # that changes every install, and (c) vary by Python version.  They carry no
    # shipped content so excluding them restores A3 determinism without weakening
    # the integrity gate (all .py source files remain in scope).
    */__pycache__/*) return 0 ;;
    # A3 CLONE-RACE FIX (v14.0.1): Skill 47 (Movie Producer) clones the upstream
    # OpenMontage engine (~56MB, AGPLv3) onto the client box at install time. The
    # v14.0.1 installer clones OUTSIDE the hashed skill dir, but legacy installs (and
    # any future skill that clones a third-party repo into its own dir) would drop an
    # OpenMontage/ tree, a node_modules/ tree, or a nested .git inside the skill dir.
    # Those are runtime-fetched dependencies, NOT shipped skill content — they are
    # absent from the clean source tree, so hashing them makes the DEST hash never
    # match the SRC manifest and BLOCKS the version stamp fleet-wide. Prune them on
    # BOTH sides so even a legacy in-dir clone can never break the content hash. All
    # genuine shipped .md / .py / .sh skill files remain in scope.
    */OpenMontage/*) return 0 ;;
    */node_modules/*) return 0 ;;
    # A3 SELF-TEST RACE FIX (v14.3.15): Skill 48's installer self-tests write
    # scripts/working/af-coverage.json (and potentially other ephemeral artifacts)
    # into the hashed skill dir at install time.  These files are absent from the
    # clean source tree, so their presence made DEST!=SRC digest, causing A3 to
    # fail and the version stamp to never write.  Exclude the
    # entire */working/* subtree on both sides — it mirrors the same rationale as
    # */node_modules/* above.  Genuine shipped skill content (.md/.py/.sh) is
    # never placed in a working/ dir, so this exclusion does not weaken the gate.
    */working/*) return 0 ;;
    # B6 PYTEST-CACHE FIX: Skill 06's install QC (qc-ghl-install-pages.sh)
    # runs pytest INSIDE the installed skill dir during the verification
    # gate (after A3/stamp). pytest writes .pytest_cache/{README.md,
    # CACHEDIR.TAG,.gitignore,v/cache/{nodeids,lastfailed}} into the hashed
    # tree, so the next roll's CONTENT RECHECK always read DEST!=SRC and
    # reported "trees DRIFTED: 06-ghl-install-pages" — re-copy deleted the
    # cache, wiring+QC recreated it, loop every run (final2 Mac pass 2).
    # Same class as */__pycache__/* and */working/*: ephemeral test-runner
    # state, absent from the clean source tree, never shipped content.
    # Exclude the subtree on BOTH sides; every shipped .py/.sh/.md stays
    # in scope so tamper-detection is unchanged. The QC script also passes
    # -p no:cacheprovider now, so new boxes stop writing it at all.
    */.pytest_cache/*) return 0 ;;
    # A3 CROSS-SKILL EXTENSION FIX (v16.2.11): Skill 39 (Real-Estate Playbook)
    # installs an ADDITIVE extension file INTO Skill 38's installed protocols/ dir at
    # install time — 39-real-estate-playbook/scripts/05-install-sales-brain-extension.sh
    # copies references/sales-brain-real-estate-extension.md →
    # 38-conversational-ai-system/protocols/sales-best-practices-real-estate-extension.md
    # (additive; it NEVER overwrites Skill 38's own sales-best-practices-protocol.md and
    # verifies that file is byte-unchanged). That injected file is ABSENT from the clean
    # source tree, so the DEST digest of Skill 38 always differed from the SRC digest,
    # causing A3 to FAIL on 38-conversational-ai-system and the version stamp to never
    # write — this deterministically BLOCKED the fleet update on every box where Skill 39
    # is wired. The extension's canonical shipped content is STILL fully hashed under
    # Skill 39 (references/sales-brain-real-estate-extension.md), and every one of Skill
    # 38's OWN protocol files (including sales-best-practices-protocol.md) remains in
    # scope, so excluding ONLY this exact injected path — on BOTH the SRC and DEST sides
    # — restores A3 determinism without weakening tamper-detection. Same rationale and
    # scope as the */OpenMontage/*, */node_modules/*, and */working/* exclusions above.
    */38-conversational-ai-system/protocols/sales-best-practices-real-estate-extension.md) return 0 ;;
    # A3 CROSS-SKILL MARKER FIX (v16.2.11, blast-radius item 3): Skill 32's
    # add-department.sh mark_persona_stale() writes a transient marker file
    # `.persona-index-stale` INTO Skill 23's installed dir using CANONICAL skills-dir
    # candidates (~/.openclaw/skills/23-… and /data/.openclaw/skills/23-…), so it DOES
    # land in the A3-hashed tree. It is a single ephemeral dotfile (a "rebuild the
    # cached dept-tag→persona map" signal for persona-selector-v2.py), ABSENT from the
    # clean source tree and never shipped. If present at hash time it would diverge
    # Skill 23's DEST digest from SRC and block the update. Exclude ONLY this exact
    # dotfile at ONLY this path, on BOTH sides — every one of Skill 23's real role/SOP/
    # persona/template files (including all healer-*.md role files) stays in scope, so
    # tamper-detection is unchanged. Same class as the */38-…/…-extension.md exclusion.
    */23-ai-workforce-blueprint/.persona-index-stale) return 0 ;;
    # A3 RUNTIME-LOG FIX (WAVE-7): Skill 23 ships a PRISTINE
    # persona-selection-log.md (a ~785 B header ending "Append new entries below
    # this line. Do not delete historical entries."). At RUNTIME the persona
    # selector (persona-selector-v2.py / create_role_workspaces.py /
    # build-workforce.py) APPENDS one row per task dispatch to this exact file in
    # the INSTALLED skill dir, so on any box that has ever selected a persona the
    # DEST content diverges from the pristine SRC header — diverging Skill 23's
    # DEST digest from SRC and withholding the version stamp fleet-wide (observed
    # on the operator canary: DEST 4367 B vs SRC 785 B). The appended log is
    # volatile runtime state, NOT the shipped integrity signal (same class as the
    # _qc-summary.md / how-to-use / _index.json exclusions above). Exclude ONLY
    # this exact path on BOTH sides. Basename is deliberately NOT used: the static
    # golden-fixture copies under 49-signature-funnel/examples/ and
    # 56-sales-page-assets/examples/ carry the SAME basename but are byte-stable
    # shipped content and MUST stay in scope (the full-funnel-pipeline evidence
    # copies are already covered by */working/*). Every real role/SOP/persona/
    # template .md under Skill 23 remains hashed, so tamper-detection is unchanged.
    */23-ai-workforce-blueprint/persona-selection-log.md) return 0 ;;
    # prove-zhe.py writes its run receipts (receipts/<box>-<ts>.json) next to
    # itself, inside the hashed skill dir. They are run output, absent from the
    # source tree: hashing them made every box that ran the prover after an
    # update fail the fleet roll's role-library digest and get rolled back.
    */23-ai-workforce-blueprint/scripts/receipts/*) return 0 ;;
    # A2.5/A3 INTERRUPTED-RUN FIX: the updater's box-state allow-list now keeps
    # Skill 75's interrupted-run resume state across the wholesale replace
    # (.checkpoint-pending at the skill root and a half-written
    # scripts/core/state_store.py.part beside the canonical module). Neither is in
    # the clean source tree or the release, so while they are preserved the DEST
    # digest of 75-drama-song-ad-factory can never equal SRC and A2.5/A3 would
    # withhold the version stamp on exactly the boxes mid-run. They are user state,
    # not shipped content (same class as model-map.json / install-status.txt
    # above), and the acceptance harness excludes the same two relative paths from
    # its own manifest comparison. Exclude ONLY these exact paths under ONLY this
    # skill, on BOTH sides — every shipped .md/.py/.sh file of Skill 75 stays in
    # scope, so tamper-detection is unchanged. Basename is deliberately NOT used:
    # an unrelated skill's .part is still hashed and still detectable.
    */75-drama-song-ad-factory/.checkpoint-pending) return 0 ;;
    */75-drama-song-ad-factory/scripts/core/state_store.py.part) return 0 ;;
    */75-drama-song-ad-factory/assets/face_landmarker.task) return 0 ;;
    # Z18-D1: collision copies written by the preserve swap/overlay
    # (<rel>.x11-kept beside the release file that won the name). Pure
    # preserved client bytes, absent from the clean release by construction;
    # hashing them made DEST != SRC on every box that kept a collision and
    # withheld the version stamp. Excluded on BOTH sides like the paths
    # above; <rel> itself stays fully hashed, so a tampered shipped file
    # still fails. Scoped to skill 75 only -- no other skill writes this
    # suffix, and a same-named file elsewhere stays in scope.
    */75-drama-song-ad-factory/*.x11-kept) return 0 ;;
    # The skill's own Python environment, built on the box by its preflight.
    */75-drama-song-ad-factory/.venv-skill75/*) return 0 ;;
    # A2.5/A3 ENGINE SWITCH FIX: references/engine-settings.json is the
    # operator's switch and the engine's one tuning file. A box copy the
    # operator changed is kept over the release default
    # (oc_skill_box_state_overrides_shipped), so on an update DEST carries
    # "engine_enabled": true while SRC carries the shipped false and the
    # content digest would differ on every such box. Exclude ONLY a legal
    # settings document (see _engine_settings_legal), on BOTH sides; a
    # corrupted or wrong-typed file stays in scope and still fails the gate.
    */75-drama-song-ad-factory/references/engine-settings.json)
      if _engine_settings_legal "$f"; then
        return 0
      fi
      return 1 ;;
  esac
  # Z18-D1 residual: named preserved paths. _X11_CLIENT_FILES (the record the
  # swap leaves beside the skill, plus OC_X11_PRESERVE_EXCLUDE from a caller) is
  # a newline list of skill-75 relative paths the x11 preserve swap restored
  # at their OWN name (client additions / manifest files the release does
  # not ship). They are absent from SRC by construction, so hashing them on
  # DEST alone made DEST != SRC and aborted a correctly-preserved roll at
  # A2.5/A3. Exact rels only, skill 75 only, both hash passes: a shipped
  # file at the same rel is never in this list (collisions land as
  # .x11-kept above), so tamper detection on shipped content is unchanged.
  case "$f" in
    */75-drama-song-ad-factory/*)
      case "$_X11_CLIENT_FILES" in *$'\n'"${f#*/75-drama-song-ad-factory/}"$'\n'*) return 0 ;; esac ;;
  esac
  case "$base" in
    # Python compiled/optimised bytecode files — same rationale as __pycache__
    # above; may appear outside the __pycache__ dir on older toolchains.
    *.pyc|*.pyo) return 0 ;;
    # macOS Finder metadata — OS-generated, never shipped content.
    .DS_Store) return 0 ;;
  esac
  return 1
}

# ----------------------------------------------------------
# Iterate each non-archived numbered skill folder.
#
# ONB-FASTUPDATE: the shell pass below only ENUMERATES and FILTERS (in-process,
# no fork per file). The hashing of every kept file and the digests are done in
# ONE python3 process (_bulk_hash_py), which produces exactly the bytes the old
# per-file loop produced:
#   file digest line : <rel_path>:<sha256 of the file bytes, or empty if unreadable>\n
#   link digest line : <rel_path> -> <readlink target>\n            (--hash-version 2)
#   skill digest     : sha256 of the sorted lines, or `empty` when none
#   __TREE_SHA__     : sha256 of "<skill>:<digest>\n" lines, or `empty`
# A path whose name holds a backslash, newline or carriage return makes
# sha256sum/shasum print an escaped name with a leading backslash, which the old
# `awk '{print $1}'` kept in the digest. That corner is not reproduced in python;
# the bulk pass refuses it (exit 3) and the proven per-file loop runs instead.
# ----------------------------------------------------------
_hash_file() {
  if [[ -n "$_SHA_CMD" ]]; then
    LC_ALL=C $_SHA_CMD "$1" 2>/dev/null | awk '{print $1}'
  else
    python3 -c 'import hashlib,sys
try:
    print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())
except OSError:
    print("")' "$1"
  fi
}

if [[ "$HASH_VERSION" = "2" ]]; then
  _FIND_EXPR=( \( -type f -o -type l \) )
else
  _FIND_EXPR=( -type f )
fi

# Python half of the bulk pass. Reads NUL-separated records from argv[1]:
#   S <name> <dir>   starts a skill        F <path>   one kept file or link
_BULK_PY='
import hashlib, os, sys
version = sys.argv[2]
emit_version = sys.argv[3] == "1"
data = open(sys.argv[1], "rb").read().split(b"\0")
if data and data[-1] == b"":
    data.pop()
skills = []            # [name, dir, [paths]]
i = 0
while i < len(data):
    tag = data[i]
    if tag == b"S":
        skills.append([data[i + 1], data[i + 2], []]); i += 3
    elif tag == b"F":
        p = data[i + 1]
        if b"\\" in p or b"\n" in p or b"\r" in p:
            sys.exit(3)
        skills[-1][2].append(p); i += 2
    else:
        sys.exit(4)
def file_hash(p):
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest().encode()
    except OSError:
        return b""
out = []
all_digests = b""
for name, d, paths in skills:
    prefix = d + b"/"
    buf = b""
    for p in paths:
        rel = p[len(prefix):] if p.startswith(prefix) else p
        if os.path.islink(p):
            try:
                tgt = os.fsencode(os.readlink(p)).rstrip(b"\n")
            except OSError:
                tgt = b""
            buf += rel + b" -> " + tgt + b"\n"
        else:
            buf += rel + b":" + file_hash(p) + b"\n"
    digest = hashlib.sha256(buf).hexdigest().encode() if buf else b"empty"
    out.append(name + b"|" + digest + b"\n")
    all_digests += name + b":" + digest + b"\n"
tree = hashlib.sha256(all_digests).hexdigest().encode() if all_digests else b"empty"
if emit_version:
    out.append(b"__HASH_VERSION__|" + version.encode() + b"\n")
out.append(b"__TREE_SHA__|" + tree + b"\n")
sys.stdout.buffer.write(b"".join(out))
'

_BULK_DONE=0
if [[ -n "$_PY" ]]; then
  _ENTRIES="$(mktemp "${TMPDIR:-/tmp}/oc-content-hash.XXXXXX" 2>/dev/null || true)"
  if [[ -n "$_ENTRIES" ]]; then
    while IFS= read -r -d '' SKILL_DIR; do
      skill_name="${SKILL_DIR##*/}"
      case "$skill_name" in *ARCHIVED*) continue ;; esac
      printf 'S\0%s\0%s\0' "$skill_name" "$SKILL_DIR" >>"$_ENTRIES"
      while IFS= read -r -d '' fpath; do
        _should_exclude "$fpath" && continue
        printf 'F\0%s\0' "$fpath" >>"$_ENTRIES"
      done < <(find "$SKILL_DIR" "${_FIND_EXPR[@]}" -print0 2>/dev/null | LC_ALL=C sort -z)
    done < <(find "$SKILLS_ROOT" -maxdepth 1 -mindepth 1 -type d -name '[0-9]*' -print0 2>/dev/null \
             | LC_ALL=C sort -z)
    _BULK_OUT="$(python3 -I -c "$_BULK_PY" "$_ENTRIES" "$HASH_VERSION" "${OC_CONTENT_HASH_EMIT_VERSION:-0}" 2>/dev/null; echo "rc=$?")"
    rm -f "$_ENTRIES"
    if [[ "${_BULK_OUT##*rc=}" = "0" ]]; then
      printf '%s' "${_BULK_OUT%rc=*}"
      _BULK_DONE=1
    fi
  fi
fi
if [[ "$_BULK_DONE" = "1" ]]; then
  exit 0
fi

# ---- Fallback: per-file loop (no python3, or a path the bulk pass refuses) ----
ALL_SKILL_DIGESTS=""

while IFS= read -r -d '' SKILL_DIR; do
  skill_name="${SKILL_DIR##*/}"
  case "$skill_name" in *ARCHIVED*) continue ;; esac

  # Collect all non-excluded regular files (v1) or files AND symlinks (v2),
  # sorted deterministically.
  # F-16 (Fable plan 2026-12-05): links are content under --hash-version 2.
  # Skill 42 is 381 links to skill 23 and holds zero regular files, so hashing
  # only -type f returned `empty` and repointing a link was undetectable. A link
  # contributes a `rel -> target` line (target verbatim, so a relative and an
  # absolute link to the same file stay distinct).
  FILE_HASH_INPUT=""
  while IFS= read -r -d '' fpath; do
    _should_exclude "$fpath" && continue
    rel_path="${fpath#"$SKILL_DIR/"}"
    if [ -L "$fpath" ]; then
      FILE_HASH_INPUT="${FILE_HASH_INPUT}${rel_path} -> $(readlink "$fpath")"$'\n'
      continue
    fi
    file_content_hash="$(_hash_file "$fpath")"
    FILE_HASH_INPUT="${FILE_HASH_INPUT}${rel_path}:${file_content_hash}"$'\n'
  done < <(find "$SKILL_DIR" "${_FIND_EXPR[@]}" -print0 2>/dev/null | LC_ALL=C sort -z)

  if [[ -z "$FILE_HASH_INPUT" ]]; then
    skill_digest="empty"
  else
    skill_digest=$(printf '%s' "$FILE_HASH_INPUT" | _hash_stdin)
  fi

  echo "${skill_name}|${skill_digest}"
  ALL_SKILL_DIGESTS="${ALL_SKILL_DIGESTS}${skill_name}:${skill_digest}"$'\n'

done < <(find "$SKILLS_ROOT" -maxdepth 1 -mindepth 1 -type d -name '[0-9]*' -print0 2>/dev/null \
         | LC_ALL=C sort -z)

# Rollup hash
if [[ -z "$ALL_SKILL_DIGESTS" ]]; then
  TREE_SHA="empty"
else
  TREE_SHA=$(printf '%s' "$ALL_SKILL_DIGESTS" | _hash_stdin)
fi

# F-16: the version line is OPT-IN (OC_CONTENT_HASH_EMIT_VERSION=1) because
# every existing consumer splits stdout on `|` and treats each line as a skill
# entry — update-skills.sh would otherwise record `__HASH_VERSION__` as a skill
# name in .onboarding-content-manifest.json. Default output stays byte-identical
# to the pre-F-16 script, so nothing on a box can read a new line as drift.
if [[ "${OC_CONTENT_HASH_EMIT_VERSION:-0}" = "1" ]]; then
  echo "__HASH_VERSION__|${HASH_VERSION}"
fi
echo "__TREE_SHA__|${TREE_SHA}"
