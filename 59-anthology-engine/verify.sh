#!/usr/bin/env bash
# 59-anthology-engine/verify.sh -- READ-ONLY, idempotent self-verify (W1.1 scope).
# ----------------------------------------------------------------------------
# Verifies the W1.1-owned house layout and interface contracts so the skill's
# skeleton is provably coherent BEFORE sibling modules land. It is scoped to the
# files this unit authors, so it stays green independent of other units, and it
# is safe to run in CI or post-install (read-only; changes nothing).
#
# Checks: house-layout presence; version agreement; ENGINE-MANIFEST parses with
# S0..S9; field-map carries the exact PRD Section 6 keys; model-map template has
# the five tiers; nudge templates are em-dash-free and
# fence-free; the PDF house style honors the 14-point floor; every stage runner
# byte-compiles and passes --self-test.
#
# Exit 0 = verified; 4 = drift found.
set -uo pipefail  # Intentional: no -e; exit codes handled explicitly per house contract (ENGINE-MANIFEST.json rows 30-32)
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

# -- stamp-pin: recompute the enforcement hash and write ENGINE-PIN.sha256
if [ "${1:-}" = "stamp-pin" ]; then
    SCRIPTS="$SELF_DIR/scripts"
    ENFORCE_CANDIDATES=(
        "$SELF_DIR/anthology-engine-entry.sh"
        "$SELF_DIR/ENGINE-MANIFEST.json"
        "$SCRIPTS/guard-prompt-pins.py"
        "$SCRIPTS/guard-font-floor.py"
        "$SCRIPTS/guard-cron-inventory.py"
    )
    for f in "${ENFORCE_CANDIDATES[@]}"; do
        if [ ! -f "$f" ]; then
            echo "verify stamp-pin: missing enforcement candidate $f" >&2; exit 4
        fi
    done
    PINFILE="$SELF_DIR/ENGINE-PIN.sha256"
    if command -v sha256sum >/dev/null 2>&1; then
        cat "${ENFORCE_CANDIDATES[@]}" | sha256sum | awk '{print $1}' > "$PINFILE"
    elif command -v shasum >/dev/null 2>&1; then
        cat "${ENFORCE_CANDIDATES[@]}" | shasum -a 256 | awk '{print $1}' > "$PINFILE"
    else
        echo "verify stamp-pin: no sha256 tool" >&2; exit 4
    fi
    echo "verify stamp-pin: ENGINE-PIN.sha256 written ($(cat "$PINFILE"))"
    exit 0
fi

command -v python3 >/dev/null 2>&1 || { echo "verify: FATAL python3 required" >&2; exit 4; }

# B17: on a fresh Mac the PEP 668 packages (pytest, PyMuPDF) land in
# <root>/pydeps/py<X.Y>/, which is not on the interpreter path. This verify
# spawns stage runners and tooling CLIs as bare python3 subprocesses, so
# prepend the folder to PYTHONPATH (inherited by every child) the same way
# the installer publishes it. A caller-supplied PYTHONPATH keeps its entries.
_oc_pydeps_root="${OPENCLAW_ROOT:-}"
[ -n "$_oc_pydeps_root" ] || { [ -d /data/.openclaw ] && _oc_pydeps_root=/data/.openclaw; }
[ -n "$_oc_pydeps_root" ] || _oc_pydeps_root="$HOME/.openclaw"
_oc_pydeps_tag="$(python3 -c 'import sys; print("py%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
_pydeps_dir=""
[ -n "$_oc_pydeps_tag" ] && _pydeps_dir="$_oc_pydeps_root/pydeps/$_oc_pydeps_tag"
if [ -n "${OC_PYDEPS_DIR:-}" ] && [ -d "${OC_PYDEPS_DIR}" ]; then
  _pydeps_dir="$OC_PYDEPS_DIR"
fi
if [ -n "$_pydeps_dir" ] && [ -d "$_pydeps_dir" ]; then
  case ":${PYTHONPATH:-}:" in
    *":$_pydeps_dir:"*) ;;
    *) export PYTHONPATH="$_pydeps_dir${PYTHONPATH:+:$PYTHONPATH}" ;;
  esac
fi
unset _oc_pydeps_root _oc_pydeps_tag _pydeps_dir

SELF_DIR="$SELF_DIR" python3 - <<'PY'
import hashlib, io, json, os, re, shutil, subprocess, sys, tempfile

root = os.environ["SELF_DIR"]
def p(*a): return os.path.join(root, *a)
fails = []
def need(cond, msg):
    if not cond: fails.append(msg)

# 'man' is resolved at module scope so a malformed ENGINE-MANIFEST can NEVER
# become a NameError traceback (rc=1): every later use goes through the
# isinstance guard, and the failure is reported as a clean DRIFT issue instead.
man = None

# --- house layout presence ---
for rel in ["SKILL.md", "ENGINE-MANIFEST.json", "INSTRUCTIONS.md", "HOW-TO-USE.md",
            "MASTERDOC.md", "REPAIRS.md", "CHANGELOG.md", "skill-version.txt",
            "anthology-engine-entry.sh", "install.sh", "preflight.sh",
            "verify.sh", "verify-deps.sh",
            "config/engine-config.template.json", "config/model-map.template.json",
            "config/field-map.json"]:
    need(os.path.isfile(p(rel)), "missing owned file: %s" % rel)

# The ten S0..S9 dispatchers this unit authors, enumerated by exact basename so
# the check verifies precisely the W1.1-owned runners and stays green as sibling
# units land their own helpers in scripts/ (e.g. W1.18's stage_s9_assembly_logic.py).
# A glob over stage_s\d_*.py would over-match any stage_sN_*.py a sibling adds; an
# explicit roster is immune to that and to file-ordering surprises.
stage_files = [
    "stage_s0_intake.py", "stage_s1_avatar.py", "stage_s2_tone.py",
    "stage_s3_title.py", "stage_s4_outline.py", "stage_s5_chapter.py",
    "stage_s6_rewrite.py", "stage_s7_cover.py", "stage_s8_deliver.py",
    "stage_s9_assembly.py",
]
for f in stage_files:
    need(os.path.isfile(p("scripts", f)), "missing stage runner dispatcher: scripts/%s" % f)

# --- version agreement (skill-version.txt == SKILL.md == ENGINE-MANIFEST.skill_version) ---
try:
    ver_txt = io.open(p("skill-version.txt"), encoding="utf-8").read().strip()
    skill_md = io.open(p("SKILL.md"), encoding="utf-8").read()
    # The frontmatter ships the 'v' prefix ("version: v1.0.12") while
    # skill-version.txt may or may not carry one, so the pattern accepts an
    # optional 'v'/'V' AND both sides are normalized before comparing. It stays
    # STRICT against garbage: after the optional prefix the value must still
    # START WITH A DIGIT, so an empty, blank or non-numeric version line still
    # fails as "no 'version:' line" rather than silently passing.
    m = re.search(r"(?m)^[ \t]*version:[ \t]*v?([0-9][0-9A-Za-z.\-]*)[ \t]*$", skill_md)
    need(m is not None, "SKILL.md frontmatter has no 'version:' line")
    if m:
        def _norm_ver(v):
            v = v.strip()
            return v[1:] if v[:1] in ("v", "V") else v
        need(_norm_ver(m.group(1)) == _norm_ver(ver_txt), "version mismatch: skill-version.txt=%r SKILL.md=%r" % (ver_txt, m.group(1)))
    man = json.load(io.open(p("ENGINE-MANIFEST.json"), encoding="utf-8"))
    man_ver = man.get("skill_version", "")
    need(man_ver == ver_txt, "version mismatch: ENGINE-MANIFEST skill_version=%r skill-version.txt=%r" % (man_ver, ver_txt))
except Exception as exc:
    fails.append("version check error: %s" % exc)

# --- ENGINE-MANIFEST parses with S0..S9 ---
# Try to resolve 'man' here so the inventory and DRIFT recompute sections can
# trust it below; when parsing fails, every consumer must isinstance-guard.
try:
    man = json.load(io.open(p("ENGINE-MANIFEST.json"), encoding="utf-8"))
    if not isinstance(man, dict):
        fails.append("ENGINE-MANIFEST does not parse to a JSON object")
        man = None
    else:
        stage_ids = {s.get("id") for s in man.get("stages", [])}
        for i in range(10):
            need(("S%d" % i) in stage_ids, "ENGINE-MANIFEST missing stage S%d" % i)
except Exception as exc:
    fails.append("ENGINE-MANIFEST parse error: %s" % exc)

# --- field-map carries the exact PRD Section 6 keys ---
try:
    fm = json.load(io.open(p("config/field-map.json"), encoding="utf-8"))
    want_deliver = {
        "avatar": ("contact.anthology_avatar_doc_url", "contact.anthology_avatar_pdf_url"),
        "tone": ("contact.anthology_tone_doc_url", "contact.anthology_tone_pdf_url"),
        "titles": ("contact.anthology_titles_doc_url", "contact.anthology_titles_pdf_url"),
        "blurb": ("contact.anthology_blurb_doc_url", "contact.anthology_blurb_pdf_url"),
        "outline": ("contact.anthology_outline_doc_url", "contact.anthology_outline_pdf_url"),
        "chapter": ("contact.anthology_chapter_doc_url", "contact.anthology_chapter_pdf_url"),
        "cover": ("contact.anthology_cover_image_url", "contact.anthology_cover_drive_url"),
        "manuscript": ("contact.anthology_manuscript_doc_url", "contact.anthology_manuscript_pdf_url"),
    }
    df = fm.get("deliverable_fields", {})
    for k, (d, pdf) in want_deliver.items():
        need(df.get(k, {}).get("doc_url") == d, "field-map %s.doc_url != %s" % (k, d))
        need(df.get(k, {}).get("pdf_url") == pdf, "field-map %s.pdf_url != %s" % (k, pdf))
    cf = fm.get("control_fields", {})
    need(cf.get("active_id") == "contact.anthology_active_id", "field-map control active_id wrong")
    need(cf.get("stage") == "contact.anthology_stage", "field-map control stage wrong")
    need(cf.get("rewrite_count") == "contact.anthology_rewrite_count", "field-map control rewrite_count wrong")
except Exception as exc:
    fails.append("field-map check error: %s" % exc)

# --- model-map template: five tiers ---
try:
    mm_txt = io.open(p("config/model-map.template.json"), encoding="utf-8").read()
    mm = json.loads(mm_txt)
    for t in ("HEAVY-WRITER", "LIGHT", "JUDGE", "LONGCTX", "IMAGE"):
        need(t in mm.get("tiers", {}), "model-map missing tier %s" % t)
except Exception as exc:
    fails.append("model-map check error: %s" % exc)

# --- nudge templates: no em/en dash, no triple-backtick fence ---
DASHES = ("\u2014", "\u2013")   # em dash, en dash as escapes; no literal dash byte in this file
FENCE = "`" * 3
ndir = p("config", "nudge-templates")
for tpl in ("gate-open.md", "completion.md", "stuck-renudge.md"):
    fp = os.path.join(ndir, tpl)
    if not os.path.isfile(fp):
        fails.append("missing nudge template: %s" % tpl); continue
    body = io.open(fp, encoding="utf-8").read()
    need(not any(d in body for d in DASHES), "nudge template %s contains an em/en dash character" % tpl)
    need(FENCE not in body, "nudge template %s contains a triple-backtick fence" % tpl)

# --- PDF house style honors the 14-point floor ---
css_fp = p("config", "pdf-house-style", "house.css")
if os.path.isfile(css_fp):
    css = io.open(css_fp, encoding="utf-8").read()
    # Strip /* ... */ comments before scanning. The floor law governs rendered
    # glyphs -- i.e. real font-size *declarations* -- not prose. house.css records
    # its one deliberate deviation ("raised 12pt to 14pt") in comment text, and
    # those words must not be misread as sub-floor tokens. Non-greedy + DOTALL
    # removes block and inline comments alike, leaving only live declarations.
    css_code = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for val in re.findall(r"(\d+(?:\.\d+)?)pt", css_code):
        need(float(val) >= 14.0, "house.css carries a font token below the 14pt floor: %spt" % val)
else:
    fails.append("missing config/pdf-house-style/house.css")

# --- stage runners: byte-compile + --self-test ---
for f in stage_files:
    fp = p("scripts", f)
    rc = subprocess.call([sys.executable, "-m", "py_compile", fp])
    need(rc == 0, "stage runner does not byte-compile: %s" % f)
    rc = subprocess.call([sys.executable, fp, "--self-test"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    need(rc == 0, "stage runner --self-test failed: %s" % f)

# --- tooling CLIs: enumerate the 10 assembled U02-U23 dispatchers and run --self-test ---
# The W1.1-sibling tooling layer (U02..U23) ships ten assembled CLIs, each with
# an OFFLINE --self-test battery (golden PASS / attack FAIL; exit 4 on any
# failure, never exit 1). They are enumerated by exact basename — the same
# roster discipline as stage_files above — and their self-tests run on every
# verify so a drifted family module, a manifest-mirror AF table, or a broken
# assembly FAILS this verify (exit 4) instead of shipping green. Exit 0 = the
# battery passed; anything else (2/3/4/5) is DRIFT.
#
# READ-ONLY ISOLATION: the dispatchers write manifest-pending/<unit>.json
# after a PASS (their designed stage surface). This verify is READ-ONLY over
# the shipped tree, so the self-tests run against a temp COPY of the engine
# (scripts/ + config/ + ENGINE-MANIFEST.json, pycache excluded) — the pending
# writes land in the copy's manifest-pending/ and the shipped tree is never
# mutated, never clobbered, even when another writer has in-flight changes.
cli_files = [
    "live_verify_template.py", "check_pipeline_name.py", "fix_intake_form.py",
    "check_intake_fire_scope.py", "archive_legacy_workflows.py",
    "provision_fields.py", "build_anthology_forms.py",
    "build_anthology_workflows.py", "provision_sms_phone.py",
    "cc_board_hygiene.py", "copy_qc_workflows.py",
]
cli_missing = [f for f in cli_files if not os.path.isfile(p("scripts", f))]
for f in cli_missing:
    fails.append("missing tooling CLI: scripts/%s" % f)
cli_copy = None
if not cli_missing:
    try:
        cli_copy = tempfile.mkdtemp(prefix="anthology-engine-verify-")
        shutil.copytree(p("scripts"), os.path.join(cli_copy, "scripts"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(p("config"), os.path.join(cli_copy, "config"))
        # Root-level files the CLIs read from their resolved SKILL_DIR: the
        # manifest (house_rules mirror), HOW-TO-USE.md + skill-version.txt
        # (the U20 welcome-builder card law), and fixtures/ when present.
        for _root_f in ("ENGINE-MANIFEST.json", "HOW-TO-USE.md",
                        "skill-version.txt"):
            if os.path.isfile(p(_root_f)):
                shutil.copy(p(_root_f), cli_copy)
        if os.path.isdir(p("fixtures")):
            shutil.copytree(p("fixtures"), os.path.join(cli_copy, "fixtures"))
        # Shared-utils helpers the copied CLIs load by path: U23 SMS
        # spintax resolver (ghl/spintax.py) and the fleet select_model.py.
        # On a box they sit beside 59-anthology-engine; the tempdir copy has
        # no such sibling, so mirror them where the ancestor search looks.
        for _su_rel in ("ghl/spintax.py", "select_model.py"):
            _su_src = os.path.join(os.path.dirname(root), "shared-utils", _su_rel)
            if os.path.isfile(_su_src):
                _su_dst = os.path.join(cli_copy, "shared-utils", _su_rel)
                os.makedirs(os.path.dirname(_su_dst), exist_ok=True)
                shutil.copy(_su_src, _su_dst)
        for f in cli_files:
            fp = os.path.join(cli_copy, "scripts", f)
            rc = subprocess.call([sys.executable, "-m", "py_compile", fp])
            need(rc == 0, "tooling CLI does not byte-compile: %s" % f)
            # stderr is CAPTURED and carried into the DRIFT line (truncated):
            # sending both streams to DEVNULL and reporting only the exit code
            # hid the real cause -- an ImportError traceback and a clean
            # self-test refusal looked identical. Fail-closed behavior is
            # unchanged (any nonzero rc is still DRIFT, exit 4).
            try:
                _r = subprocess.run([sys.executable, fp, "--self-test"],
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE,
                                    timeout=600, cwd=cli_copy)
                _rc = _r.returncode
                _err = (_r.stderr or b"").decode("utf-8", "replace").strip()
            except Exception as _e:
                _rc, _err = -1, "%s: %s" % (type(_e).__name__, _e)
            # B4 (2026-12-13): several tooling CLIs import their bundled pytest
            # suites at --self-test time. pytest is a dev dependency, not a box
            # runtime dep, so its absence is a named SKIP, never a DRIFT fail.
            if _rc != 0 and "No module named 'pytest'" in _err:
                print("SKIP (pytest absent, dev-only): %s --self-test" % f)
                continue
            if _rc != 0:
                _lines = [l for l in _err.splitlines() if l.strip()]
                _tail = _lines[-1] if _lines else "(no stderr captured)"
                if len(_tail) > 400:
                    _tail = "..." + _tail[-400:]
                fails.append("tooling CLI --self-test failed (rc=%d): %s -- stderr tail: %s"
                             % (_rc, f, _tail))
    finally:
        if cli_copy:
            shutil.rmtree(cli_copy, ignore_errors=True)

# --- U14 copy-QC gate: every built workflow template passes the copy law ---
# The U10-U13 template documents (scripts/u10_u13_workflows/*.json) are the
# source of what deploys, so the U14 copy law (editors never AI/ghostwriter,
# zero em-dashes, email AND SMS for author-facing releases, stage-appropriate
# links, per-stage copy invariants) must hold over them on every verify. Runs
# inside the isolated copy above (read-only over the shipped tree).
if not cli_missing:
    _qc_copy = None
    try:
        _qc_copy = tempfile.mkdtemp(prefix="anthology-engine-verify-qc-")
        shutil.copytree(p("scripts"), os.path.join(_qc_copy, "scripts"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(p("config"), os.path.join(_qc_copy, "config"))
        for _root_f in ("ENGINE-MANIFEST.json", "HOW-TO-USE.md",
                        "skill-version.txt"):
            if os.path.isfile(p(_root_f)):
                shutil.copy(p(_root_f), _qc_copy)
        _qc_py = os.path.join(_qc_copy, "scripts", "copy_qc_workflows.py")
        _qc_dir = os.path.join(_qc_copy, "scripts", "u10_u13_workflows")
        if os.path.isfile(_qc_py) and os.path.isdir(_qc_dir):
            _r = subprocess.run(
                [sys.executable, _qc_py, "check", "--templates",
                 "--directory", _qc_dir],
                capture_output=True, text=True, timeout=300, cwd=_qc_copy)
            if _r.returncode != 0:
                _tail = (_r.stdout or _r.stderr or "").strip()[-500:]
                fails.append("U14 copy-QC gate FAILED (rc=%d): %s"
                             % (_r.returncode, _tail))
        else:
            fails.append("U14 copy-QC gate missing target: scripts/copy_qc_"
                         "workflows.py or scripts/u10_u13_workflows/")
    finally:
        if _qc_copy:
            shutil.rmtree(_qc_copy, ignore_errors=True)

# --- U17 drift gate: the snapshot fixture must agree with the source of truth ---
# scripts/qc-snapshot-fixture.sh (ENGINE-MANIFEST row 52, authored_by U17) is the
# CI drift gate over fixtures/snapshot/anthology-engine-v1.0.0.json. It runs HERE
# on every verify so a stale fixture -- or a renamed ENGINE-MANIFEST stage name,
# field-map key, or form-field name -- fails the engine's own self-verify (exit 4)
# before it can ship. Exit contract of the gate: 0 agree, 1 DRIFT, 2 blind.
_gsnap = p("scripts", "qc-snapshot-fixture.sh")
if os.path.isfile(_gsnap):
    _r = subprocess.run(["bash", _gsnap, "--skill-dir", root, "--json"],
                        capture_output=True, text=True, timeout=120)
    if _r.returncode != 0:
        _tail = "\n".join((_r.stdout or "").splitlines()[-6:])
        fails.append("snapshot-fixture drift gate FAILED (rc=%d): %s" % (_r.returncode, _tail))
else:
    fails.append("missing U17 drift gate: scripts/qc-snapshot-fixture.sh")

# --- runner roster: the U17 drift gate's own mutation self-test ---
# The gate must DISCRIMINATE: an untouched tree passes, a manifest-name tamper
# fails. A gate that passes when the world drifts is dead; a gate that fails on
# a clean tree is broken. Same roster discipline as the stage-runner
# --self-test loop above.
_sg = p("scripts", "qc-snapshot-fixture.sh")
if os.path.isfile(_sg):
    _r = subprocess.run(["bash", _sg, "--self-test", "--skill-dir", root],
                        capture_output=True, text=True, timeout=180)
    need(_r.returncode == 0,
         "qc-snapshot-fixture --self-test failed (rc=%d): %s"
         % (_r.returncode, (_r.stderr or _r.stdout or "").strip().splitlines()[-1] if ((_r.stderr or _r.stdout or "").strip()) else ""))
else:
    fails.append("missing U17 drift gate self-test target: scripts/qc-snapshot-fixture.sh")

# --- owned text files (scanned below for Google API key literals) ---
owned = ["SKILL.md", "INSTRUCTIONS.md", "HOW-TO-USE.md", "MASTERDOC.md", "REPAIRS.md",
         "CHANGELOG.md", "ENGINE-MANIFEST.json", "anthology-engine-entry.sh",
         "install.sh", "preflight.sh", "verify.sh", "verify-deps.sh",
         "config/engine-config.template.json", "config/model-map.template.json",
         "config/field-map.json"] + ["scripts/" + f for f in stage_files]
# --- no Google API key literal in any owned text file ---
# Module-level, so it runs on EVERY verify.sh run
# (it once sat inside the inventory-missing branch and never executed on a healthy tree).
_google_api_re = re.compile(r'AIza[0-9A-Za-z_-]{35}')
for rel in owned:
    fp = p(rel)
    if not os.path.isfile(fp): continue
    try:
        txt = io.open(fp, encoding="utf-8", errors="replace").read()
    except Exception:
        continue
    if _google_api_re.search(txt):
        fails.append("Google API key literal found in owned file: %s" % rel)

# --- script-inventory-equals-shipped-set (bidirectional) ---
# Every shipped scripts/* file MUST appear in ENGINE-MANIFEST.script_inventory
# (with a matching basename); every script_inventory row whose 'script' field
# names a scripts/* .py file MUST be present on disk. The check strips parenthetical
# notes (e.g. "(ten runners)") before resolving names against os.listdir.
scripts_dir = p("scripts")
shipped_scripts = set()
if os.path.isdir(scripts_dir):
    for fn in os.listdir(scripts_dir):
        if os.path.isfile(os.path.join(scripts_dir, fn)):
            shipped_scripts.add(fn)

inventory_script_names = set()
if isinstance(man, dict) and isinstance(man.get("script_inventory"), list):
    for row in man["script_inventory"]:
        raw = (row.get("script") or "")
        raw = re.sub(r'\s*\([^)]+\)', '', raw)
        for part in re.split(r', | / |/', raw):
            part = part.strip()
            if part:
                inventory_script_names.add(part)

# Only cross-check names that resolve to scripts/ basenames. Skipped entirely
# when the manifest did not parse (man is None): the parse error is already a
# DRIFT issue, and an empty inventory would flag every shipped script as
# unaccounted -- noise, not signal.
if isinstance(man, dict):
    shipped_missing_from_inventory = shipped_scripts - inventory_script_names
    inventory_missing_from_disk = {n for n in inventory_script_names
                                   if n not in shipped_scripts and n.endswith('.py')}

    if shipped_missing_from_inventory:
        for fn in sorted(shipped_missing_from_inventory):
            fails.append("script shipped but NOT in ENGINE-MANIFEST script_inventory: scripts/%s" % fn)

    if inventory_missing_from_disk:
        for fn in sorted(inventory_missing_from_disk):
            fails.append("script_inventory row references a .py script NOT on disk: scripts/%s" % fn)

# --- enforcement-set hash vs ENGINE-PIN.sha256 (DRIFT recompute) ---
# The entry's GATE 3 (AF-AE-HASH-PIN) enforces the pin at dispatch time; this
# READ-ONLY recompute mirrors it so a drift is caught by verify.sh itself as a
# clean DRIFT (exit 4) -- the same six enforcement candidates, in the same
# canonical order, as the entry gate and the stamp-pin subcommand.
enforce_candidates = [
    p("anthology-engine-entry.sh"),
    p("ENGINE-MANIFEST.json"),
    p("scripts", "guard-prompt-pins.py"),
    p("scripts", "guard-font-floor.py"),
    p("scripts", "guard-cron-inventory.py"),
]
present = [f for f in enforce_candidates if os.path.isfile(f)]
pin_path = p("ENGINE-PIN.sha256")
if os.path.isfile(pin_path):
    try:
        expected = io.open(pin_path, encoding="utf-8").read().strip()
    except Exception as exc:
        fails.append("ENGINE-PIN.sha256 unreadable: %s" % exc)
        expected = None
    if expected:
        if len(present) != len(enforce_candidates):
            fails.append("enforcement-set DRIFT: %d of %d candidates present (missing: %s)" % (
                len(present), len(enforce_candidates),
                ", ".join(os.path.relpath(f, root) for f in enforce_candidates if f not in present)))
        else:
            try:
                h = hashlib.sha256()
                for f in enforce_candidates:
                    with io.open(f, "rb") as fh:
                        for chunk in iter(lambda: fh.read(65536), b""):
                            h.update(chunk)
                computed = h.hexdigest()
                if computed != expected:
                    fails.append("enforcement-set DRIFT: recomputed %s != pinned %s" % (computed, expected))
            except Exception as exc:
                fails.append("enforcement-set hash recompute failed: %s" % exc)


# --- clean-env secrets-source regression guard (2026-08-10) ---
# preflight.sh must resolve credential gates (KIE_API_KEY etc.) from the box's
# canonical secrets file even when invoked in a CLEAN environment (no exported
# vars) -- e.g. a fleet-roll SSH that does not export the box's own secrets.
# Without this, the IMAGE tier fails closed with "KIE_API_KEY not set" on any
# box whose key exists only in ~/.openclaw/secrets/.env. This guard re-runs
# preflight in a scrubbed env and asserts it does NOT report the IMAGE-tier
# unresolved warning (which is the false-negative signature).
try:
    _clean = subprocess.run(
        ["/usr/bin/env", "-i",
         "HOME=%s" % os.environ.get("HOME", ""),
         "PATH=/usr/bin:/bin:/usr/local/bin",
         os.path.join(root, "preflight.sh"), "--check"],
        capture_output=True, text=True, timeout=120)
    _out = (_clean.stdout or "") + (_clean.stderr or "")
    if "IMAGE tier unresolved" in _out:
        fails.append("clean-env preflight reports 'IMAGE tier unresolved' -- "
                     "secrets-source guard missing or KIE_API_KEY absent from "
                     "the canonical secrets file")
except Exception as _e:
    fails.append("clean-env preflight guard could not run: %s" % _e)


if fails:
    print("verify: DRIFT (%d issue(s))" % len(fails))
    for m in fails: print("  - " + m)
    sys.exit(4)
print("verify: PASS (W1.1 house layout and interface contracts coherent)")
sys.exit(0)
PY
rc=$?
exit "$rc"
