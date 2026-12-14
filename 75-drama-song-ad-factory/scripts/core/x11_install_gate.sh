#!/bin/bash
# B8 (2026-12-13, QC4529 round 2): call sites restored to warn-and-preserve.
# No production writer of the six s75-x11 records exists in this tree, so on a
# real box this script warns (rc=10) and the install proceeds; refuse mode
# (rc=20) is reachable only via S75_X11_GATE_MODE=refuse or a valid record
# set, never by default on a fresh box.
# S75-X11 installer/updater call site. install.sh and update-skills.sh run this
# for skill 75 BEFORE they touch the installed copy. It wraps release_gate_cli.py
# (the merged manifest / tar-member / per-file-sha / deletion guard).
#
#   x11_install_gate.sh                 run the gate, exit code below
#   x11_install_gate.sh preserve-list   print the (safe, relative) paths named in
#                                       <records>/reviewed-manifest.json, one per
#                                       line. Exit 0 = a manifest WAS READ (the
#                                       list may be empty and that is a proof);
#                                       exit 3 = NO READABLE manifest, so nothing
#                                       is proven and the caller must HOLD any
#                                       replacement of a populated install.
#   x11_install_gate.sh preserve-plan <live-dir> <release-dir>
#                                       Z18 inventory: one
#                                       <rel>\t<sha256>\t<mode>\t<why> line per
#                                       installed path the release does NOT own
#                                       byte-for-byte (why = manifest,
#                                       client-add, edited-shipped). Exit 3 when
#                                       it cannot prove the set: unreadable
#                                       path, link escape, or a manifest record
#                                       that is unreadable / not a list. A
#                                       manifest-targeted file whose live hash
#                                       drifted since review is still protected
#                                       (its live digest is printed), per the
#                                       note at the manifest branch below.
#                                       Non-file rows (link/dir) carry `-` in
#                                       the digest field, never an empty field:
#                                       a single-char IFS collapses adjacent
#                                       tabs, so an empty digest would shift
#                                       every later field left (Z18-D4).
#
# Exit codes (the only ones this script emits):
#   0   gate ALLOWED the apply (authorized, targeted backup verified)
#   10  warn-and-preserve: no s75.x11.backup-authorization/v1 record and no
#       explicit refuse flag. Logged only; the caller must NOT fail, and must
#       keep every file in `preserve-list` (the manifest's targeted files) even
#       if the new release does not ship it. With no manifest the list is empty
#       and the update behaves exactly as it always did. Both callers do this:
#       update-skills.sh sets the listed files aside before it replaces the
#       tree, and install.sh sets them aside before its overlay copy; each puts
#       back only what the release does not ship. Never change one caller and
#       leave the other -- the WARN sentence below is a promise to the files.
#   20  REFUSED: refuse mode is on and the gate said no (or could not run).
#
# Refuse mode is on only when <records>/backup-authorization.json exists or
# S75_X11_GATE_MODE=refuse. Default is warn-and-preserve so fleet rolls never
# break an existing install. Records dir: S75_X11_RECORDS_DIR, else
# ${OPENCLAW_HOME:-$HOME/.openclaw}/s75-x11-records. This script never creates
# a backup, never deletes, never writes.
HERE="$(cd "$(dirname "$0")" && pwd)"
RECORDS="${S75_X11_RECORDS_DIR:-${OPENCLAW_HOME:-$HOME/.openclaw}/s75-x11-records}"
CLI="${S75_X11_GATE_CLI:-$HERE/release_gate_cli.py}"

if [ "${1:-}" = "preserve-list" ]; then
  # rc 3 is the Z18 "no proof" signal: the record is absent OR unreadable. An
  # empty list from a REAL manifest is still a proof (exit 0) -- the difference
  # is whether this run could READ the document, never how many paths it names.
  python3 -I -c '
import json, sys
try:
    doc = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(3)
files = doc.get("files", []) if isinstance(doc, dict) else []
if not isinstance(files, list):
    sys.exit(3)
for f in files:
    p = f.get("path") if isinstance(f, dict) else None
    if isinstance(p, str) and p and not p.startswith("/") and ".." not in p.split("/") and "\n" not in p:
        print(p)
' "$RECORDS/reviewed-manifest.json" 2>/dev/null
  exit $?
fi

if [ "${1:-}" = "preserve-plan" ]; then
  # Z18 B2 inventory. Reads the live tree, the release tree and the manifest,
  # and prints what must survive. It NEVER writes, copies or deletes; the
  # decisions belong to the callers, which hold on a non-zero exit.
  command -v python3 >/dev/null 2>&1 || { echo "  [x11-gate] HOLD: python3 not on PATH, the preserve inventory cannot run" >&2; exit 3; }
  python3 -I - "$RECORDS/reviewed-manifest.json" "${2:-}" "${3:-}" <<'PYEOF'
import hashlib, json, os, stat, sys

rec, live, rel = sys.argv[1], sys.argv[2], sys.argv[3]
if not (os.path.isdir(live) and os.path.isdir(rel)):
    sys.exit(3)


def die(msg):
    sys.stderr.write("  [x11-gate] HOLD: %s\n" % msg)
    sys.exit(3)


def sha(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError as exc:
        die("unreadable %s (%s)" % (path, exc))
    return h.hexdigest()


manifest = {}
try:
    doc = json.load(open(rec))
    # Z18-D2: a present but wrong-shaped document is a FAILED keep list, not
    # an empty proof. `files` as an object would iterate its keys (strings)
    # and silently yield an empty plan at exit 0; preserve-list exits 3 on
    # the same bytes. Same contract here.
    if not isinstance(doc, dict) or not isinstance(doc.get("files", []), list):
        die("reviewed manifest at %s is not a list-shaped files document" % rec)
    for item in doc.get("files", []):
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            manifest[item["path"]] = item.get("sha256")
except SystemExit:
    raise
except Exception:
    # No readable manifest = nothing is proven = the caller must hold. This is
    # the exit 3 the callers branch on, never a silent empty plan.
    die("no readable reviewed manifest at %s" % rec)


def bounded(where, relpath):
    """Reject a link that points outside the tree it lives in."""
    target = os.readlink(where)
    if os.path.isabs(target):
        die("link escape: %s -> %s" % (relpath, target))
    landing = os.path.normpath(os.path.join(os.path.dirname(where), target))
    if landing != os.path.normpath(live) and not landing.startswith(os.path.normpath(live) + os.sep):
        die("link escape: %s -> %s" % (relpath, target))


for base, dirs, files in os.walk(live, topdown=True, followlinks=False):
    dirs[:] = sorted(d for d in dirs if d != "__pycache__")
    for name in dirs + sorted(files):
        full = os.path.join(base, name)
        relpath = os.path.relpath(full, live)
        shipped = os.path.join(rel, relpath)
        if os.path.islink(full):
            bounded(full, relpath)
            # A link is protected whenever the release does not ship that same
            # link itself; its exact target is what the caller copies back.
            if not os.path.islink(shipped):
                print("%s\t%s\t%s\t%s" % (
                    relpath, "-", "link", "manifest" if relpath in manifest else "client-add"))
            continue
        if os.path.isdir(full):
            if relpath in manifest and not os.path.exists(shipped):
                print("%s\t%s\t%s\tmanifest" % (relpath, "-", "dir"))
            continue
        digest = sha(full)
        mode = "%04o" % stat.S_IMODE(os.lstat(full).st_mode)
        if relpath in manifest:
            # The manifest names what must survive; its recorded sha256 is how
            # the file looked at review time. A file that changed since then is
            # MORE reason to protect it, not a reason to abort the roll, so the
            # live digest is what the caller copies and verifies against.
            print("%s\t%s\t%s\tmanifest" % (relpath, digest, mode))
        elif not os.path.isfile(shipped):
            print("%s\t%s\t%s\tclient-add" % (relpath, digest, mode))
        elif sha(shipped) != digest:
            print("%s\t%s\t%s\tedited-shipped" % (relpath, digest, mode))
PYEOF
  exit $?
fi

mode=warn
[ "${S75_X11_GATE_MODE:-}" = "refuse" ] && mode=refuse
[ -f "$RECORDS/backup-authorization.json" ] && mode=refuse

say() { echo "  [x11-gate] $*"; }

fail() {  # $1 = reason
  if [ "$mode" = "refuse" ]; then
    say "REFUSED (refuse mode): $1 -- skill 75 left untouched"
    say "REFUSED: no production writer of the six s75-x11 records exists in this tree (only tests/test_x11_release_gate_wiring.py writes them), so a real install has no target.json; this gate is not on the install path (B8 removed it from install.sh) and runs only as an operator release check via update-skills.sh"
    exit 20
  fi
  say "WARN (warn-and-preserve; no backup-authorization record): $1"
  say "WARN: no production writer of the six s75-x11 records exists in this tree (only tests/test_x11_release_gate_wiring.py writes them), so a real install has no target.json; this gate is not on the install path (B8 removed it from install.sh) — here it warns, and refuses only in explicit refuse mode"
  say "WARN: manifest-targeted skill-75 files are kept, never deleted; the roll continues"
  exit 10
}

command -v python3 >/dev/null 2>&1 || fail "python3 not on PATH, gate cannot run"
[ -f "$CLI" ] || fail "release_gate_cli.py not found at $CLI"

out="$(python3 -I "$CLI" apply --records "$RECORDS" 2>&1)"
rc=$?
if [ "$rc" -eq 0 ]; then
  say "ALLOW: gate passed for $RECORDS"
  exit 0
fi
fail "gate said no (rc=$rc): $(echo "$out" | tr '\n' ' ' | cut -c1-300)"
