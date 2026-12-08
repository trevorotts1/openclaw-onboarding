#!/usr/bin/env bash
# ============================================================================
# onb-fastupdate.test.sh  (FLEETFIX ONB-FASTUPDATE)
#
# THE DEFECT THIS LOCKS
# On a Contabo box a second update, with every skill's content already current,
# took 104 minutes. Root trigger: 47-movie-producer's installer exits 1 on every
# roll (a container cannot apt-get libasound2), so its .wired sentinel is withheld.
# The same-version CONTENT RECHECK added that one missing sentinel to the drift
# list and started a FULL content sync; the copy loop deletes and re-copies every
# skill and wipes every .wired-*, so all 78 skills were re-wired - and the next
# roll did it again. Four full-tree hash passes at ~40 ms per file (the Perl
# shasum came first on PATH) added ~35 minutes.
#
# THE CONTRACT UNDER TEST
#   (1) ONE missing sentinel is classified as sentinel-only drift: no skill is
#       re-copied, only the unwired skill is left for the wiring loop.
#   (2) .wired-* sentinels survive for every skill whose content did not change,
#       even when ANOTHER skill's content did change (that one alone is copied).
#   (3) skill-content-hash.sh: byte-identical per-skill digests and __TREE_SHA__
#       to the pre-fix script (v1 and v2, links, excluded files, odd names), it
#       forks no shasum per file, and without python it prefers sha256sum.
#   (4) 47-movie-producer on a box that cannot install its system packages (Linux,
#       no apt rights) takes the platform-limitation path: exit 78 with a plain
#       message; a box that CAN install them, or any non-Linux box, still fails.
#   (5) A2.5 reuses the destination manifest the recheck measured when nothing was copied.
#
# METHOD. The recheck block, the copy-loop skip and the 47 function are EXTRACTED
# VERBATIM from the shipped files (anchors checked), so the real code runs.
# Hermetic: only a mktemp fixture is touched, never a real ~/.openclaw.
# ============================================================================
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="$REPO/update-skills.sh"
HASH_NEW="$REPO/scripts/skill-content-hash.sh"
HASH_OLD="$REPO/tests/fixtures/onb-fastupdate/skill-content-hash.pre-fix.sh"
INSTALL47="$REPO/47-movie-producer/install.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/onb-fastupdate.XXXXXX")" || exit 2
trap 'chmod -R u+rwx "$T" 2>/dev/null; rm -rf "$T"' EXIT
fail=0
ok()  { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

# ---------------------------------------------------------------------------
# Extraction (anchors must exist; on a tree without the fix they do not)
# ---------------------------------------------------------------------------
RECHECK="$T/recheck.sh"
awk '/^  _RC_UNCHANGED_SKILLS=" "$/{on=1} /^  # v10\.15\.48 \(FIX 1\)/{on=0} on{print}' "$TARGET" > "$RECHECK"
SKIPBLK="$T/skip.sh"
awk '/^    # ONB-FASTUPDATE: same-version recheck proved/{on=1} /^    # Remove old version if exists\./{on=0} on{print}' "$TARGET" > "$SKIPBLK"
if [ ! -s "$RECHECK" ] || [ ! -s "$SKIPBLK" ] || ! grep -q '_RC_SENTINEL_ONLY' "$RECHECK"; then
  bad "update-skills.sh has no sentinel-only recheck / unchanged-skill copy skip (the ONB-FASTUPDATE anchors are missing)"
  echo "RESULT: FAIL"; exit 1
fi
bash -n "$RECHECK" && bash -n "$SKIPBLK" && ok "extracted recheck + copy-skip blocks parse" || { bad "extracted blocks do not parse"; exit 1; }

# ---------------------------------------------------------------------------
# Fixture: a release tree and a box that is byte-identical to it
# ---------------------------------------------------------------------------
REL="$T/release"; BOX="$T/box/skills"
mkdir -p "$REL" "$BOX"
for s in 30-alpha 31-beta 47-movie-producer 50-gamma; do
  mkdir -p "$REL/$s/scripts"
  echo "# $s" > "$REL/$s/SKILL.md"
  echo "echo $s" > "$REL/$s/scripts/run.sh"
done
cp -R "$REL"/. "$BOX"/
VER="v28.0.1"
for s in 30-alpha 31-beta 50-gamma; do : > "$BOX/$s/.wired-$VER"; done   # 47 has NO sentinel

SRC_MANIFEST="$(bash "$HASH_NEW" "$REL")"

# Run the extracted recheck block. Probes/helpers it calls are stubbed (the point
# under test is the drift classification and the unchanged list).
run_recheck() {   # run_recheck <skills-dir> -> prints state lines
  SKILLS_DIR="$1" EXTRACTED_DIR="$REL" ONBOARDING_VERSION="$VER" SRC_MANIFEST="$SRC_MANIFEST" \
  _CONTENT_HASH_SCRIPT="$HASH_NEW" TARGET_RECHECK="$RECHECK" bash -c '
    set -u
    _SAME_VERSION_RECHECK=1
    _ocs_tree_in_sync() { return 0; }
    oc_skill_is_client_made() { return 1; }
    _cc_currency_probe() { return 0; }; _sop_library_currency_probe() { return 0; }
    _persona_index_currency_probe() { return 0; }; _weekly_cron_currency_probe() { return 0; }
    _agents_md_hygiene_probe() { return 0; }; _pending_flag_currency_probe() { return 0; }
    _cc_interview_flag_probe() { return 0; }
    _content_current_exit() { echo "STATE content-current-exit"; exit 0; }
    source "$TARGET_RECHECK"
    echo "STATE drift=[$(echo $_RECHECK_DRIFT)]"
    echo "STATE sentinel_only=$_RC_SENTINEL_ONLY"
    echo "STATE unchanged=[$(echo $_RC_UNCHANGED_SKILLS)]"
  ' 2>&1
}

# Run the extracted copy-loop skip block for every skill; report which would be copied.
run_copyloop() {  # run_copyloop <skills-dir> <unchanged-list>
  SKILLS_DIR="$1" UNCH="$2" SKIPBLK="$SKIPBLK" bash -c '
    set -u
    _SAME_VERSION_RECHECK=1
    _RC_UNCHANGED_SKILLS="$UNCH"
    obs_set_status() { echo "STATE status $1 $2"; }
    for SKILL_NAME in 30-alpha 31-beta 47-movie-producer 50-gamma; do
      source "$SKIPBLK"
      echo "STATE WOULD-COPY $SKILL_NAME"
    done
  ' 2>&1
}

# ---------------------------------------------------------------------------
# (1) ONE missing sentinel => sentinel-only; nothing re-copied
# ---------------------------------------------------------------------------
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE drift=\[(wired-sentinels-incomplete:1)\]' \
  && ok "(1) one missing sentinel is the ONLY drift" || bad "(1) drift was not just the one sentinel: $(echo "$out" | grep STATE)"
echo "$out" | grep -q 'STATE sentinel_only=1' \
  && ok "(1) classified sentinel-only (no content sync)" || bad "(1) not classified sentinel-only"
echo "$out" | grep -q 'STATE unchanged=\[30-alpha 31-beta 47-movie-producer 50-gamma\]' \
  && ok "(1) every digest-equal skill is on the unchanged list" || bad "(1) unchanged list wrong: $(echo "$out" | grep unchanged)"
echo "$out" | grep -q 'NO skill is re-copied' \
  && ok "(1) log says no skill is re-copied" || bad "(1) log does not say no skill is re-copied"

cl="$(run_copyloop "$BOX" " 30-alpha 31-beta 47-movie-producer 50-gamma ")"
n_copy="$(echo "$cl" | grep -c 'WOULD-COPY' || true)"
[ "$n_copy" = "0" ] && ok "(1) the copy loop copies 0 skills when only a sentinel is missing" || bad "(1) copy loop would copy $n_copy skill(s)"
[ -f "$BOX/30-alpha/.wired-$VER" ] && [ -f "$BOX/31-beta/.wired-$VER" ] && [ -f "$BOX/50-gamma/.wired-$VER" ] \
  && ok "(2) .wired sentinels of unchanged skills survive the copy loop" || bad "(2) a sentinel was lost"
[ ! -f "$BOX/47-movie-producer/.wired-$VER" ] \
  && ok "(1) only 47-movie-producer is left unwired (its wiring alone will run)" || bad "(1) 47 should still be unwired"

# Control: all sentinels present and content current => the recheck exits clean (no work at all)
: > "$BOX/47-movie-producer/.wired-$VER"
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE content-current-exit' \
  && ok "(control) fully wired + current box exits at the content-current exit" || bad "(control) no clean exit: $(echo "$out" | tail -3)"
rm -f "$BOX/47-movie-producer/.wired-$VER"

# ---------------------------------------------------------------------------
# (2) One skill's CONTENT changed: only it is copied; the others keep their sentinels
# ---------------------------------------------------------------------------
echo "# edited on the box" >> "$BOX/31-beta/SKILL.md"
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE drift=\[31-beta (wired-sentinels-incomplete:1)\]' \
  && ok "(2) content drift names exactly the changed skill" || bad "(2) drift wrong: $(echo "$out" | grep 'STATE drift')"
echo "$out" | grep -q 'STATE sentinel_only=0' \
  && ok "(2) content drift is NOT sentinel-only (that skill is synced)" || bad "(2) wrongly sentinel-only"
unch="$(echo "$out" | sed -n 's/^STATE unchanged=\[\(.*\)\]$/ \1 /p')"
cl="$(run_copyloop "$BOX" "$unch")"
copied="$(echo "$cl" | sed -n 's/^STATE WOULD-COPY //p' | tr '\n' ' ')"
[ "$copied" = "31-beta " ] && ok "(2) only the changed skill is copied (got: $copied)" || bad "(2) copied set wrong: [$copied]"
[ -f "$BOX/30-alpha/.wired-$VER" ] && [ -f "$BOX/50-gamma/.wired-$VER" ] \
  && ok "(2) sentinels of unchanged skills survive while another skill is re-synced" || bad "(2) sentinel lost on partial sync"

# Control: a skill folder missing on the box is never 'unchanged'
rm -rf "$BOX/50-gamma"
out="$(run_recheck "$BOX")"
unch="$(echo "$out" | sed -n 's/^STATE unchanged=\[\(.*\)\]$/ \1 /p')"
case "$unch" in *" 50-gamma "*) bad "(control) a missing skill was listed unchanged" ;; *) ok "(control) a missing skill is not unchanged (it gets copied)" ;; esac

# ---------------------------------------------------------------------------
# (3) skill-content-hash.sh: identical digests, no per-file shasum, sha256sum first
# ---------------------------------------------------------------------------
S="$T/sample"; mkdir -p "$S/23-a/sub dir" "$S/42-links" "$S/59-b/config" "$S/99-empty" "$S/98-ARCHIVED" "$S/47-c/OpenMontage/x"
echo "alpha" > "$S/23-a/SKILL.md"; echo "b c" > "$S/23-a/sub dir/f 1.txt"; printf 'u' > "$S/23-a/ü-é.md"
: > "$S/23-a/zero"; echo junk > "$S/23-a/.wired-v1"; echo junk > "$S/23-a/skill-version.txt"; echo c > "$S/23-a/x.pyc"
echo '{}' > "$S/59-b/model-map.json"; echo 'k' > "$S/59-b/config/other.json"
ln -s ../23-a/SKILL.md "$S/42-links/lnk"; ln -s /nonexistent "$S/42-links/dangling"
echo ig > "$S/47-c/OpenMontage/x/a"; echo keep > "$S/47-c/keep.md"; echo a > "$S/98-ARCHIVED/a"
for v in 1 2; do
  a="$(bash "$HASH_OLD" "$S" --hash-version $v 2>&1)"; b="$(bash "$HASH_NEW" "$S" --hash-version $v 2>&1)"
  [ -n "$b" ] && [ "$a" = "$b" ] && ok "(3) hash v$v: per-skill digests and __TREE_SHA__ identical old vs new" || bad "(3) hash v$v differs"$'\n'"OLD: $a"$'\n'"NEW: $b"
done
a="$(OC_CONTENT_HASH_EMIT_VERSION=1 bash "$HASH_OLD" "$S" --hash-version 2 2>&1)"; b="$(OC_CONTENT_HASH_EMIT_VERSION=1 bash "$HASH_NEW" "$S" --hash-version 2 2>&1)"
[ "$a" = "$b" ] && ok "(3) opt-in __HASH_VERSION__ line identical" || bad "(3) version line differs"
# the real repo trees, v1: three skills with real content
RS="$T/realsample"; mkdir -p "$RS"
for k in 47-movie-producer 75-drama-song-ad-factory 42-personal-assistant-library; do [ -d "$REPO/$k" ] && cp -R "$REPO/$k" "$RS/"; done
a="$(bash "$HASH_OLD" "$RS" 2>&1)"; b="$(bash "$HASH_NEW" "$RS" 2>&1)"
[ -n "$b" ] && [ "$a" = "$b" ] && ok "(3) identical on real skill trees ($(find "$RS" -type f | wc -l | tr -d ' ') files)" || bad "(3) real-tree digests differ"

# No per-file shasum fork when python3 is available; sha256sum preferred when it is not.
SHIM="$T/shim"; mkdir -p "$SHIM"; LOGF="$T/shim.log"; : > "$LOGF"
REALSHA="$(command -v sha256sum || true)"; REALSHASUM="$(command -v shasum || true)"
for tool in bash find sort awk readlink mktemp rm cat printf env dirname basename tr head sed grep uname python3; do
  p="$(command -v $tool 2>/dev/null)" && [ -n "$p" ] && ln -sf "$p" "$SHIM/$tool"
done
cat > "$SHIM/shasum" <<EOF
#!/bin/sh
echo shasum >> "$LOGF"
exec "$REALSHASUM" "\$@"
EOF
if [ -n "$REALSHA" ]; then
cat > "$SHIM/sha256sum" <<EOF
#!/bin/sh
echo sha256sum >> "$LOGF"
exec "$REALSHA" "\$@"
EOF
else
cat > "$SHIM/sha256sum" <<EOF
#!/bin/sh
echo sha256sum >> "$LOGF"
exec "$REALSHASUM" -a 256 "\$@"
EOF
fi
chmod +x "$SHIM/shasum" "$SHIM/sha256sum"
: > "$LOGF"; PATH="$SHIM" bash "$HASH_NEW" "$S" >/dev/null 2>&1
nfork="$(wc -l < "$LOGF" | tr -d ' ')"
[ "$nfork" = "0" ] && ok "(3) python3 present: ZERO sha processes forked (bulk pass)" || bad "(3) forked $nfork sha process(es) for a 7-file tree"
# python hidden -> fallback; sha256sum must come first, shasum never used
NOPY="$T/nopy"; mkdir -p "$NOPY"
for f in "$SHIM"/*; do [ "${f##*/}" = "python3" ] && continue; cp -P "$f" "$NOPY/${f##*/}"; done
: > "$LOGF"; fb="$(PATH="$NOPY" bash "$HASH_NEW" "$S" --hash-version 2 2>&1)"
n_sha="$(grep -c '^sha256sum$' "$LOGF" || true)"; n_shasum="$(grep -c '^shasum$' "$LOGF" || true)"
[ "$n_sha" -gt 0 ] && [ "$n_shasum" = "0" ] && ok "(3) no python3: sha256sum is preferred over the Perl shasum ($n_sha vs $n_shasum)" || bad "(3) fallback used sha256sum=$n_sha shasum=$n_shasum"
ref="$(bash "$HASH_OLD" "$S" --hash-version 2 2>&1)"
[ "$fb" = "$ref" ] && ok "(3) the no-python fallback is also byte-identical to the old script" || bad "(3) fallback digests differ"

# ---------------------------------------------------------------------------
# (4) 47-movie-producer: platform limitation in a no-apt container
# ---------------------------------------------------------------------------
FN="$T/fn47.sh"
awk '/^# >>> SKILL47-PLATFORM-LIMIT-BEGIN/{on=1} on{print} /^# <<< SKILL47-PLATFORM-LIMIT-END/{on=0}' "$INSTALL47" > "$FN"
if [ ! -s "$FN" ]; then
  bad "(4) 47-movie-producer/install.sh has no platform-limitation function"
else
  bash -n "$FN" && ok "(4) extracted platform-limitation function parses" || bad "(4) function does not parse"
  fake_env() {  # fake_env <name> <uname> <libasound yes|no> <apt none|fail|ok> <uid>
    local d="$T/env-$1"; mkdir -p "$d"
    for tool in bash grep sed awk cat env true; do p="$(command -v $tool)"; ln -sf "$p" "$d/$tool"; done
    printf '#!/bin/sh\necho %s\n' "$2" > "$d/uname"
    printf '#!/bin/sh\necho %s\n' "$5" > "$d/id"
    if [ "$3" = yes ]; then printf '#!/bin/sh\necho "libasound.so.2 (libc6,x86-64) => /usr/lib/libasound.so.2"\n' > "$d/ldconfig"
    else printf '#!/bin/sh\necho "libc.so.6 (libc6,x86-64) => /lib/libc.so.6"\n' > "$d/ldconfig"; fi
    case "$4" in
      fail) printf '#!/bin/sh\necho "E: Could not open lock file /var/lib/apt/lists/lock - open (13: Permission denied)" >&2\nexit 100\n' > "$d/apt-get" ;;
      ok)   printf '#!/bin/sh\nexit 0\n' > "$d/apt-get" ;;
    esac
    chmod +x "$d"/* 2>/dev/null
    echo "$d"
  }
  probe() { PATH="$1" bash -c 'source "$1"; skill47_render_libs_not_installable_here' _ "$FN" >/dev/null 2>&1; echo $?; }
  [ "$(probe "$(fake_env limit Linux no fail 0)")" = "0" ] && ok "(4) Linux container, apt-get update fails (no apt rights) => platform limitation" || bad "(4) container with failing apt not recognised"
  [ "$(probe "$(fake_env noapt Linux no none 0)")" = "0" ] && ok "(4) Linux with no apt-get at all => platform limitation" || bad "(4) no-apt-get box not recognised"
  [ "$(probe "$(fake_env nonroot Linux no ok 1000)")" = "0" ] && ok "(4) non-root Linux without sudo => platform limitation" || bad "(4) non-root no-sudo box not recognised"
  [ "$(probe "$(fake_env canapt Linux no ok 0)")" = "1" ] && ok "(control 4) a box that CAN apt-get is still a real failure" || bad "(control 4) a box with working apt was waved through"
  [ "$(probe "$(fake_env mac Darwin no fail 0)")" = "1" ] && ok "(control 4) macOS is never waved through" || bad "(control 4) macOS treated as a limitation"
  [ "$(probe "$(fake_env hasalsa Linux yes fail 0)")" = "1" ] && ok "(control 4) libasound already present => the failure is something else" || bad "(control 4) present lib treated as limitation"
fi
# Wiring: Step 3.5 asks the function, says it plainly, and exits 78 (the updater's client-input path)
awk '/^echo "--- Step 3\.5/{on=1} /^echo "--- Step 4/{on=0} on{print}' "$INSTALL47" > "$T/step35.txt"
grep -q 'skill47_render_libs_not_installable_here' "$T/step35.txt" && grep -q 'exit 78' "$T/step35.txt" && grep -q 'platform limitation' "$T/step35.txt" \
  && ok "(4) install.sh Step 3.5 reports the limitation plainly and exits 78" || bad "(4) Step 3.5 is not wired to the 78 path"
grep -q 'NOT fully installed' "$T/step35.txt" && ok "(4) it says the skill is NOT fully installed (never pretends)" || bad "(4) message may pretend the skill is installed"
# The updater already maps rc 78 to 'wired + .needs-client-input, not retried'
grep -q 'elif \[ "\$_installer_rc" = "78" \]' "$TARGET" && ok "(4) update-skills.sh maps installer rc 78 to wired-not-retried" || bad "(4) updater has no rc 78 branch"

# ---------------------------------------------------------------------------
# (5) A2.5 reuses the recheck's destination manifest when nothing was copied
# ---------------------------------------------------------------------------
grep -q '_RC_COPIED_COUNT:-0}" -eq 0 \] && \[ -n "${_RC_DEST_MANIFEST:-}" \]' "$TARGET" \
  && grep -q '_EARLY_DEST_MANIFEST="\$_RC_DEST_MANIFEST"' "$TARGET" \
  && ok "(5) A2.5 reuses the already-measured destination manifest when no skill was copied" || bad "(5) A2.5 reuse missing"
grep -q 'DEST_MANIFEST=\$(bash "\$_CONTENT_HASH_SCRIPT" "\$SKILLS_DIR"' "$TARGET" \
  && ok "(5) A3 still re-measures after wiring (kept on purpose)" || bad "(5) A3 re-measure was removed"

if [ "$fail" = 0 ]; then echo "RESULT: PASS"; exit 0; fi
echo "RESULT: FAIL"; exit 1
