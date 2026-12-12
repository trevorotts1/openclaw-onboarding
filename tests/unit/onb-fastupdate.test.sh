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
    _cc_stamp_probe() { return 0; }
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
    _RC_UNCHANGED_READY=1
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
# Wiring: Step 3.5 asks the function, records the limitation, does NOT exit there (Steps 4-8 must run)
awk '/^echo "--- Step 3\.5/{on=1} /^echo "--- Step 4/{on=0} on{print}' "$INSTALL47" > "$T/step35.txt"
grep -q 'skill47_render_libs_not_installable_here' "$T/step35.txt" && grep -q 'RENDER_LIMITATION=1' "$T/step35.txt" && ! grep -q '^ *exit 78' "$T/step35.txt" \
  && ok "(4) Step 3.5 records the limitation and continues (no early exit 78)" || bad "(4) Step 3.5 still exits early or is not wired"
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

# ---------------------------------------------------------------------------
# (6) B1: a skill is skipped ONLY when provably identical (links + excluded shipped files)
# ---------------------------------------------------------------------------
mkbox() {   # mkbox <name>: fresh release + box (identical) + sentinels, in $T/<name>
  local d="$T/$1"; rm -rf "$d"; REL="$d/release"; BOX="$d/box/skills"; mkdir -p "$REL" "$BOX"
  for s in 23-lib 38-conversational-ai-system 39-real-estate-playbook 42-links; do
    mkdir -p "$REL/$s"; echo "# $s" > "$REL/$s/SKILL.md"; echo v1 > "$REL/$s/skill-version.txt"
  done
  ln -s ../23-lib/SKILL.md "$REL/42-links/lnk1"
  echo '{"a":1}' > "$REL/23-lib/_index.json"
  cp -RP "$REL"/. "$BOX"/
  for s in 23-lib 38-conversational-ai-system 39-real-estate-playbook 42-links; do : > "$BOX/$s/.wired-$VER"; done
  SRC_MANIFEST="$(bash "$HASH_NEW" "$REL")"
}
unch_of() { echo "$1" | sed -n 's/^STATE unchanged=\[\(.*\)\]$/ \1 /p'; }
mkbox b1base
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE content-current-exit' && ok "(6 control) an identical box still exits content-current" || bad "(6 control) identical box not current: $(echo "$out" | tail -3)"

# links-only change in the release: v1 digest is identical, the link is new
mkbox b1links
ln -s ../23-lib/SKILL.md "$REL/42-links/lnk2"
SRC_MANIFEST="$(bash "$HASH_NEW" "$REL")"
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE drift=\[.*42-links' && ok "(6) a links-only change is DRIFT (not skipped)" || bad "(6) links-only change not seen: $(echo "$out" | grep 'STATE drift')"
case "$(unch_of "$out")" in *" 42-links "*) bad "(6) links-only skill listed unchanged" ;; *) ok "(6) the links-only skill is not on the unchanged list (it is copied)" ;; esac
echo "$out" | grep -q 'STATE content-current-exit' && bad "(6) links-only change exited content-current" || ok "(6) links-only change does not exit content-current"

# excluded-file-only change (skill-version.txt, _index.json, how-to-use, _qc-summary)
for f in skill-version.txt _index.json how-to-use-this-department.md _qc-summary.md; do
  mkbox b1ex; echo "new $f" > "$REL/23-lib/$f"; SRC_MANIFEST="$(bash "$HASH_NEW" "$REL")"
  out="$(run_recheck "$BOX")"
  case "$(unch_of "$out")" in *" 23-lib "*) bad "(6) $f-only change listed unchanged" ;; *) echo "$out" | grep -q 'STATE drift=\[.*23-lib' && ok "(6) a $f-only change is drift and the skill is copied" || bad "(6) $f change not drift" ;; esac
done

# 38 drifts, 39 identical: 39 must be re-copied too (its sentinel dropped, wiring re-runs)
mkbox b1re; echo "changed" >> "$REL/38-conversational-ai-system/SKILL.md"; SRC_MANIFEST="$(bash "$HASH_NEW" "$REL")"
out="$(run_recheck "$BOX")"
u="$(unch_of "$out")"
case "$u" in *" 39-real-estate-playbook "*) bad "(6) 39 kept as unchanged although 38 is re-copied" ;; *) ok "(6) when 38 is re-copied, 39 is re-copied too (sentinel dropped, wiring re-runs)" ;; esac
case "$u" in *" 23-lib "*) case "$u" in *" 42-links "*) ok "(6) unrelated identical skills are still skipped" ;; *) bad "(6) 42 not skipped: [$u]" ;; esac ;; *) bad "(6) 23 not skipped: [$u]" ;; esac

# ---------------------------------------------------------------------------
# (7) B2: skill 47 in a no-apt container runs Steps 4-8, exit 78 at the END only
# ---------------------------------------------------------------------------
build47() {   # build47 <name> <qc-exit> <breakstep6 0|1>: hermetic fixture of the real install.sh
  local d="$T/b2-$1"; mkdir -p "$d/skill/kie-adapters/tools/graphics" "$d/skill/kie-adapters/tools/video" "$d/home" "$d/bin" "$d/om/tools/graphics" "$d/om/tools/video"
  cp "$INSTALL47" "$d/skill/install.sh"
  printf '#!/bin/sh\nexit 0\n' > "$d/skill/preflight.sh"
  printf '#!/bin/sh\nexit 1\n' > "$d/skill/provision-render-deps.sh"
  printf '#!/bin/sh\necho QC-RAN >> "%s/steps.log"\nexit %s\n' "$d" "$2" > "$d/skill/qc-movie-producer.sh"
  : > "$d/skill/kie-adapters/tools/graphics/kie_image.py"; : > "$d/skill/kie-adapters/tools/video/kie_video.py"
  for f in "$d"/skill/kie-adapters/tools/*/*.py; do :; done
  echo '{}' > "$d/manifest.json"
  ( cd "$d/om" && git init -q && git config user.email t@t && git config user.name t && git remote add origin https://github.com/calesthio/OpenMontage.git \
    && : > .keep && git add .keep && git commit -qm init ) >/dev/null 2>&1
  printf '#!/bin/sh\nif [ "$1" = setup ]; then exit 0; fi\nexit 0\n' > "$d/bin/make"
  printf '#!/bin/sh\necho Linux\n' > "$d/bin/uname"; printf '#!/bin/sh\necho 0\n' > "$d/bin/id"
  printf '#!/bin/sh\necho "libc.so.6 => /lib/libc.so.6"\n' > "$d/bin/ldconfig"
  RG="$(command -v git)"
  printf '#!/bin/sh\nfor a in "$@"; do [ "$a" = pull ] && exit 0; done\nexec "%s" "$@"\n' "$RG" > "$d/bin/git"
  chmod +x "$d"/bin/* "$d"/skill/*.sh
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$(command -v python3)" > "$d/bin/python3"; chmod +x "$d/bin/python3"
  for tool in bash sh cp mkdir dirname cat grep sed awk sleep env head tr date rm mv ln chmod wc find printf cmp touch tee basename sort tail cut; do
    p="$(command -v $tool 2>/dev/null)" && [ -n "$p" ] && [ ! -e "$d/bin/$tool" ] && ln -sf "$p" "$d/bin/$tool"
  done
  echo "$d"
}
run47() {  # run47 <dir> [extra env...] -> prints rc
  local d="$1"; shift
  local ypath; ypath="$(python3 -c 'import yaml,os;print(os.path.dirname(os.path.dirname(yaml.__file__)))' 2>/dev/null)"
  ( cd "$d/skill" && env -i HOME="$d/home" PATH="$d/bin" PYTHONPATH="$ypath" OPENCLAW_OPENMONTAGE_DIR="$d/om" OPENCLAW_OPENMONTAGE_SHA="$(git -C "$d/om" rev-parse HEAD)" \
      OPENCLAW_VIDEO_PIPELINE_MANIFEST="$d/manifest.json" SKILL47_APT_RETRY_SLEEP=0 "$@" bash "$d/skill/install.sh" > "$d/out.log" 2>&1; echo $? )
}
if command -v git >/dev/null 2>&1 && python3 -c 'import yaml' >/dev/null 2>&1; then
  d="$(build47 ok 0 0)"; rc="$(run47 "$d")"
  [ "$rc" = "78" ] && ok "(7) no-apt container: install exits 78 at the end" || bad "(7) expected 78, got $rc: $(tail -5 "$d/out.log")"
  grep -q -- '--- Step 8: Install QC' "$d/out.log" && [ -f "$d/om/tools/graphics/kie_image.py" ] && [ -f "$d/om/.env" ] && [ -f "$d/om/config.yaml" ] && [ -f "$d/manifest.json" ] \
    && ok "(7) Steps 4-8 ran: adapters, .env, budget config.yaml, QC" || bad "(7) a later step did not run: $(tail -8 "$d/out.log")"
  [ -f "$d/VIDEO-PIPELINE-MANIFEST.json" ] && ok "(7) VIDEO-PIPELINE-MANIFEST.json placed" || bad "(7) manifest not placed"
  grep -q 'NOT fully installed' "$d/out.log" && grep -q 'render' "$d/out.log" && ok "(7) the render limitation is recorded plainly" || bad "(7) limitation not stated"
  # Step 6 failure (config.yaml cannot be written) exits non-zero and NOT 78
  d="$(build47 s6 0 1)"; mkdir -p "$d/om/config.yaml"
  rc="$(run47 "$d")"
  [ "$rc" != "0" ] && [ "$rc" != "78" ] && ok "(7) a Step 6 failure exits non-zero (rc $rc), not 78" || bad "(7) Step 6 failure gave rc $rc"
  # QC failure also non-zero, never 78
  d="$(build47 qc 1 0)"; rc="$(run47 "$d")"
  [ "$rc" = "1" ] && ok "(7) a Step 8 (QC) failure exits 1, not 78" || bad "(7) QC failure gave rc $rc"
  # Control: provisioning succeeds -> exit 0 (no limitation)
  d="$(build47 good 0 0)"; printf '#!/bin/sh\nexit 0\n' > "$d/skill/provision-render-deps.sh"; rc="$(run47 "$d")"
  [ "$rc" = "0" ] && ok "(7 control) provisioning ok => exit 0" || bad "(7 control) rc $rc: $(tail -5 "$d/out.log")"
else
  bad "(7) git/python yaml unavailable: cannot run the install.sh fixture"
fi
# transient apt failure is retried and then reported as a normal failure
d="$T/env-transient"; mkdir -p "$d"
for tool in bash grep sed awk cat env sleep; do p="$(command -v $tool)"; ln -sf "$p" "$d/$tool"; done
printf '#!/bin/sh\necho Linux\n' > "$d/uname"; printf '#!/bin/sh\necho 0\n' > "$d/id"
printf '#!/bin/sh\necho "libc.so.6 => /lib/libc.so.6"\n' > "$d/ldconfig"
printf '#!/bin/sh\necho "Err:1 http://mirror Temporary failure resolving" >&2\nexit 100\n' > "$d/apt-get"; chmod +x "$d"/*
[ "$(PATH="$d" SKILL47_APT_RETRY_SLEEP=0 bash -c 'source "$1"; skill47_render_libs_not_installable_here' _ "$FN" >/dev/null 2>&1; echo $?)" = "1" ] \
  && ok "(7) a transient apt-get update failure is NOT a permanent limitation" || bad "(7) transient apt failure treated as permanent"

if [ "$fail" = 0 ]; then echo "RESULT: PASS"; exit 0; fi
echo "RESULT: FAIL"; exit 1
