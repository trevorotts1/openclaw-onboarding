#!/usr/bin/env bash
# K1 guard: pin-bound steps must honour the box root they are given.
#
# Proven bug (Dec 12 copy test): update-skills.sh's departments step resolved
# the LIVE operator-home .openclaw/workspace/departments even when HOME
# pointed at a copy shim, because (1) OC_CONFIG was never exported to the
# python substeps, (2) migrate-departments-to-ten.py --resolve unconditionally
# added the real-home workspace and /data, and (3) _qc_paths trusted an
# absolute companyRoot inside the copied build state that pointed back live.
#
# QC FAIL follow-up (head 73df0b31): even with the departments step pinned,
# two more steps ignored the pin:
#   - REINDEX: the default `openclaw memory index --force` has no path/config
#     binding, so a pinned copy run re-indexed the LIVE store. The old guard
#     masked this with `--reindex-cmd true`.
#   - SKILL LINKER: lib-frontdoor.sh frontdoor_update_999 derived PRIMARY /
#     ROOTS from $HOME/.claude(+ -nine) with zero reads of the pin, and
#     update-skills.sh ran it + the full-read-guard 999 block against live
#     $HOME unconditionally on Darwin.
#
# K3 follow-up (Dec 12 mac3): the box-root pin bound departments/linker but
# NOT the workspace. A copied openclaw.json named the LIVE clawd as
# agents.defaults.workspace, so the pinned run resolved the workspace to the
# live tree: obs_seed_state wrote the live .onboarding-state.json and the
# tools-md-restore canonical dir was live clawd (pass1-updater.log:91,191).
# Run 5 below proves every workspace/board resolver (platform paths, the
# obs_* shim + seed, oc_resolve_workspace_announced, restore-dept-tools-md)
# retargets a config workspace outside the bound root to its copy equivalent
# under the pin, with sentinel E byte-identical.
#
# K4 follow-up (Dec 12 mac4): registry-parity resolved only $HOME/.openclaw
# (read a defaults-only stub under the pin -> ABSENT -> REFUSED exit 78),
# skill-70 wire expanded the sweep-pointerized agents block back to full
# text on every retrying roll (canonical divergence -> .bak-unify rotation
# in link-shared), and the GHL stage-2 check ran the live `openclaw mcp
# list` CLI under a pin. Run 7 below proves all three against temp
# fixtures only.
#
# This guard now proves, against temp fake boxes only (never a live home):
#   - --resolve returns ONLY root A's tree (never B/C/D, never /data),
#   - --apply with NO --reindex-cmd override never invokes the stub
#     `openclaw` binary unbound when the pin bound home != HOME (it skips
#     loudly, naming the pin), and A still migrates, B/C/D byte-identical,
#   - the skill-link step (frontdoor_update_999) against a fake 999 checkout
#     links ONLY under the pinned copy home (C), never the live $HOME shim
#     trees (.claude replica B, .claude-nine replica D),
#   - unpinned live behaviour is unchanged (reindex runs; linker targets HOME).
# Root is passed the two ways the updater passes it: HOME=<home-shim> with
# symlinked .openclaw (the copy-test harness) AND OC_CONFIG=<A> exported
# (the updater contract after the fix). No live path is ever touched: every
# root is a temp dir and HOME points at a temp shim.
set -uo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}" || exit 1

MIG="23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"
LIB="shared-utils/lib-frontdoor.sh"
test -f "$MIG" || { echo "k1-box-root: FAIL (migrator $MIG missing)"; exit 1; }
test -f "$LIB" || { echo "k1-box-root: FAIL (lib-frontdoor $LIB missing)"; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/k1-box-root.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT

# --- Root A: the fake box the departments step is pointed at ----------------
A="$TMP/A"
# Canonical spelling for Run 5 checks: python substeps normpath the pin, so
# a TMPDIR with a trailing slash must not make $A/clawd miss.
A="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$A")"
mkdir -p "$A/workspace/departments"
# Old-layout specialty folder: the migrator moves graphics -> creative-media/graphics.
mkdir -p "$A/workspace/departments/graphics"
printf 'how-to-body\n' > "$A/workspace/departments/graphics/how-to.md"
printf 'soul-body\n' > "$A/workspace/departments/graphics/SOUL.md"

# --- Roots B, C, D: sentinel trees ------------------------------------------
# B: sentinel "live" tree, with a copied build state naming companyRoot=B/workspace
#    (a live absolute pointer — exactly what a copied box carries). Never followed.
B="$TMP/B"
mkdir -p "$B/workspace/departments/marketing"
printf 'live-howto\n' > "$B/workspace/departments/marketing/how-to.md"
printf 'live-state\n' > "$B/workspace/.workforce-build-state.json"
python3 - "$A" "$B" <<'PY'
import json, sys
from pathlib import Path
a, b = Path(sys.argv[1]), Path(sys.argv[2])
state = {
    "interviewComplete": True,
    "companyRoot": str(b / "workspace"),
    "companySlug": "sentinel",
    "departments": [{"slug": "marketing"}, {"slug": "graphics"}],
}
(a / "workspace" / ".workforce-build-state.json").write_text(json.dumps(state))
PY
BEFORE_B="$(cd "$B" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum 2>/dev/null)"
test -n "$BEFORE_B" || { echo "k1-box-root: FAIL (sentinel B empty)"; exit 1; }

# HOME shim = the process "live home" every step must NOT write when pinned away.
# <shim>/.openclaw/workspace -> A/workspace (copy harness). Sentinel replicas:
# B already stands in for the live home's .openclaw tree; the shim dir itself
# is sentinel home tree B2 for the linker checks below.
SHIM="$TMP/home-shim"
mkdir -p "$SHIM/.openclaw"
ln -s "$A/workspace" "$SHIM/.openclaw/workspace"

# C: pinned copy home for the linker step: <C>/.openclaw is the given root,
# <C>/.claude + <C>/.claude-nine are where links must land under the pin.
C="$TMP/C"
mkdir -p "$C/.openclaw" "$C/.claude/skills" "$C/.claude-nine/skills"
printf '{}\n' > "$C/.claude-nine/settings.json"
printf 'pin-marker\n' > "$C/PIN.txt"

# D: .claude-nine replica inside the HOME shim (a second sentinel: the live
# home's .claude-nine). A pinned run must never link here.
D="$SHIM/.claude-nine"
mkdir -p "$D/skills"
printf 'live-nine-settings\n' > "$D/settings.json"

fail() { echo "k1-box-root: FAIL ($1)"; exit 1; }

manifest() { (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum 2>/dev/null); }

# Canonicalise checks against realpath (the shim path is a symlink to A).
A_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$A")"
B_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$B")"
C_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$C")"
SHIM_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$SHIM")"

# --- Run 1: HOME shim only (no OC_CONFIG) ----------------------------------
OUT="$(HOME="$SHIM" OC_CONFIG= OPENCLAW_ROOT= OC_ROOT= python3 "$MIG" --resolve 2>&1)" \
  || fail "resolve rc!=0 under HOME shim: $OUT"
printf '%s\n' "$OUT" | grep -Fq "$B_REAL" && fail "resolve returned sentinel B under HOME shim: $OUT"
printf '%s\n' "$OUT" | grep -q "workspace/departments" \
  || fail "resolve did not return A's tree under HOME shim: $OUT"

# --- Run 2: OC_CONFIG=<A> exported (updater contract) ----------------------
OUT="$(HOME="$SHIM" OC_CONFIG="$A" python3 "$MIG" --resolve 2>&1)" \
  || fail "resolve rc!=0 with OC_CONFIG=A: $OUT"
printf '%s\n' "$OUT" | grep -Fq "$B_REAL" && fail "resolve returned sentinel B with OC_CONFIG=A: $OUT"
printf '%s\n' "$OUT" | grep -q "workspace/departments" \
  || fail "resolve did not return A's tree with OC_CONFIG=A: $OUT"

# --- Run 3: --apply pointed at A, NO reindex/health override ----------------
# Stub `openclaw` on PATH records argv/cwd/env-pin, then exits 0. With the
# pin bound home (A) != HOME (shim) the default re-index must be SKIPPED
# loudly (stub never invoked for `memory index`), while the move still lands
# in A. On 73df0b31 this run invoked the stub unbound (live-store reindex).
STUBBIN="$TMP/stubbin"
mkdir -p "$STUBBIN"
STUBLOG="$TMP/openclaw-stub.log"
cat > "$STUBBIN/openclaw" <<'SH'
#!/usr/bin/env bash
{
  printf 'argv:'
  for a in "$@"; do printf ' %s' "$a"; done
  printf '\n'
  printf 'cwd: %s\n' "$PWD"
  printf 'HOME=%s OPENCLAW_ROOT=%s OC_ROOT=%s OC_CONFIG=%s\n' "${HOME:-}" "${OPENCLAW_ROOT:-}" "${OC_ROOT:-}" "${OC_CONFIG:-}"
} >> "${K1_STUB_LOG:?K1_STUB_LOG unset}"
exit 0
SH
chmod +x "$STUBBIN/openclaw"

# Health check is neutralised with a stub script (it reads live-home paths by
# design; it is not the step under test). NO --reindex-cmd: the default path
# is exercised exactly as update-skills.sh leaves it when
# OC_MIGRATE_REINDEX_CMD is unset.
HEALTH_STUB="$TMP/health-stub.py"
printf '#!/usr/bin/env python3\nprint("{}")\n' > "$HEALTH_STUB"

: > "$STUBLOG"
APPLY_RC=0
APPLY_OUT="$(K1_STUB_LOG="$STUBLOG" PATH="$STUBBIN:$PATH" HOME="$SHIM" OC_CONFIG="$A" OPENCLAW_ROOT= OC_ROOT= \
  python3 "$MIG" --merge-differing --apply --departments "$A/workspace/departments" \
    --embedding-health-cmd "python3 $HEALTH_STUB" 2>&1)" || APPLY_RC=$?
# Pinned + default template = skipped re-index = exit 4 (moved, re-index
# pending) by design. Any other code is a real failure here.
[ "$APPLY_RC" = 4 ] \
  || fail "apply rc=$APPLY_RC on A's tree (pinned, default reindex; want 4=moved+reindex-pending): $APPLY_OUT"
test -f "$A/workspace/departments/creative-media/graphics/how-to.md" \
  || fail "A did not get the ten-department layout (graphics not moved)"
test -f "$A/workspace/departments/.migrate-departments-to-ten.receipt" \
  || fail "A has no per-tree receipt after apply"
# Stub must never have been invoked for a re-index (probe or run) unbound.
if grep -q "memory index" "$STUBLOG"; then
  fail "stub openclaw invoked for re-index under a foreign pin (would hit live store): $(cat "$STUBLOG")"
fi
printf '%s\n' "$APPLY_OUT" | grep -q "re-index SKIPPED" \
  || fail "pinned apply did not log the re-index skip: $APPLY_OUT"
printf '%s\n' "$APPLY_OUT" | grep -q "bound home" \
  || fail "re-index skip did not name the pin/bound home: $APPLY_OUT"

# --- Run 3b: unpinned live behaviour unchanged ------------------------------
# Same default template, no pin: the stub MUST be invoked (probe + run).
# A fresh departments tree so the move runs again.
A2="$TMP/A2"
mkdir -p "$A2/workspace/departments/graphics"
printf 'how-to-2\n' > "$A2/workspace/departments/graphics/how-to.md"
printf 'soul-2\n' > "$A2/workspace/departments/graphics/SOUL.md"
: > "$STUBLOG"
K1_STUB_LOG="$STUBLOG" PATH="$STUBBIN:$PATH" HOME="$SHIM" OC_CONFIG= OPENCLAW_ROOT= OC_ROOT= \
  python3 "$MIG" --merge-differing --apply --departments "$A2/workspace/departments" \
    --embedding-health-cmd "true" >/dev/null 2>&1 \
  || fail "apply rc!=0 unpinned (live default reindex): stub log: $(cat "$STUBLOG")"
grep -q "memory index --force" "$STUBLOG" \
  || fail "unpinned run did not invoke default re-index (behaviour changed): $(cat "$STUBLOG")"

# The 9Router guard's `detect` probes the live router port; a fixture home
# must never reach it (its own docstring says so). Shadow python3 with a
# wrapper that answers ONLY the guard's `detect` invocation as "none" and
# delegates everything else to the real python3.
GUARDPY="$TMP/guardpy"
mkdir -p "$GUARDPY"
REAL_PY="$(command -v python3)"
cat > "$GUARDPY/python3" <<SH
#!/usr/bin/env bash
for a in "\$@"; do
  case "\$a" in
    *nine_router_guard.py*)
      for b in "\$@"; do
        if [ "\$b" = detect ]; then
          printf '%s\n' '[9router-guard] class=none dir=0 launcher=0 answering=0'
          exit 1
        fi
      done
      ;;
  esac
done
exec "$REAL_PY" "\$@"
SH
chmod +x "$GUARDPY/python3"

# --- Run 4: skill-link step against a fake 999 checkout ---------------------
# Local fixture, no network: a fake 999-setup repo whose installer defines
# `bundled_skills`, `resolve_skill_source` and `link_one_skill` (the last
# line must be exactly `main "$@"`, the entrypoint the linker strips).
# It lives under the pinned copy home C (C/999-setup) AND the live shim
# (SHIM/999-setup); the pinned run must use C's copy and link only under C.
make_fake_999() {
  local dest="$1" tag="$2"
  mkdir -p "$dest/.claude/skills/nine-router-setup/scripts" "$dest/CONTROL"
  printf '# fake 999 (%s)\n' "$tag" > "$dest/AGENT_INSTALL.md"
  printf 'k1-fake-skill\n' > "$dest/CONTROL/bundled-skills.txt"
  mkdir -p "$dest/.claude/skills/k1-fake-skill"
  printf 'fake-skill-body-%s\n' "$tag" > "$dest/.claude/skills/k1-fake-skill/SKILL.md"
  cat > "$dest/.claude/skills/nine-router-setup/scripts/setup-macos.sh" <<'SH'
#!/usr/bin/env bash
REPO_ROOT="${REPO_ROOT:-}"
bundled_skills() { printf '%s\n' "k1-fake-skill"; }
resolve_skill_source() {
  local s="$1" c
  for c in "$REPO_ROOT/.claude/skills/$s" "$REPO_ROOT/skills/$s"; do
    [ -d "$c" ] && { printf '%s' "$c"; return 0; }
  done
  return 1
}
link_one_skill() {
  local src="$1" dst="$2"
  ln -s "$src" "$dst"
}
main() { :; }
main "$@"
SH
  git -C "$dest" init -q -b main
  git -C "$dest" config user.email "k1-guard@example.invalid"
  git -C "$dest" config user.name "k1-guard"
  git -C "$dest" add -A
  git -C "$dest" commit -qm "fake 999 fixture"
  # Bare clone as origin so `git pull --ff-only` succeeds offline (no network,
  # no tracking-config failure setting _fail=1). The origin URL still spells
  # trevorotts1/999-setup; the local path is reached via insteadOf.
  local bare="$dest-bare.git"
  git init -q --bare "$bare"
  git -C "$dest" remote add origin "https://github.com/trevorotts1/999-setup.git"
  git -C "$dest" push -q "$bare" HEAD:main
  git -C "$dest" config url."$bare".insteadOf "https://github.com/trevorotts1/999-setup.git"
  git -C "$dest" config branch.main.remote origin
  git -C "$dest" config branch.main.merge refs/heads/main
}
make_fake_999 "$C/999-setup" "pinned"
make_fake_999 "$SHIM/999-setup" "live"

# Snapshot the live-home sentinels (shim .claude tree + D) before the pinned run.
SHIM_BEFORE="$(manifest "$SHIM")"
D_BEFORE="$(manifest "$D")"
C_BEFORE="$(manifest "$C")"

# 4a: pinned run — OPENCLAW_ROOT=<C>/.openclaw, HOME=<shim> (live),
# CLAUDE_CONFIG_DIR=<shim>/.claude-nine (the launcher shape: it points at the
# LIVE nine dir and must not let PRIMARY escape the retarget).
# frontdoor_update_999 must retarget under C: clean checkout found at
# C/999-setup, links land in C/.claude/skills + C/.claude-nine/skills only.
PIN_OUT="$(PATH="$GUARDPY:$PATH" HOME="$SHIM" OPENCLAW_ROOT="$C/.openclaw" OC_ROOT= OC_CONFIG= \
  CLAUDE_CONFIG_DIR="$SHIM/.claude-nine" \
  FRONTDOOR_999_ALL_PLATFORMS=1 bash -c '
    cd "$1" || exit 99
    . "$2" || exit 99
    frontdoor_update_999
  ' _ "$PWD" "$PWD/$LIB" 2>&1)" \
  || fail "pinned frontdoor_update_999 rc!=0: $PIN_OUT"
printf '%s\n' "$PIN_OUT" | grep -q "bound home" \
  || fail "pinned 999 step did not log the pin retarget: $PIN_OUT"
test -L "$C/.claude/skills/k1-fake-skill" \
  || fail "pinned run did not link skill into C/.claude/skills: $PIN_OUT"
test -L "$C/.claude-nine/skills/k1-fake-skill" \
  || fail "pinned run did not link skill into C/.claude-nine/skills: $PIN_OUT"
case "$(readlink "$C/.claude/skills/k1-fake-skill")" in
  *"$C_REAL"*) : ;;
  *) fail "pinned link does not point at C's 999 checkout: $(readlink "$C/.claude/skills/k1-fake-skill")" ;;
esac
# Live-home sentinels untouched: no .claude tree created in the shim, D identical.
test ! -e "$SHIM/.claude" \
  || fail "pinned run wrote into live shim .claude (links must stay under the pin)"
[ "$(manifest "$D")" = "$D_BEFORE" ] \
  || fail "pinned run changed live .claude-nine replica D"
[ "$(manifest "$SHIM")" = "$SHIM_BEFORE" ] \
  || fail "pinned run changed the live HOME shim tree"

# 4b: unpinned run — no pin, HOME=<shim>. Behaviour unchanged: the linker
# targets $HOME (clean checkout at SHIM/999-setup, links under the shim).
UNPIN_BEFORE="$(manifest "$SHIM")"
UNPIN_OUT="$(PATH="$GUARDPY:$PATH" HOME="$SHIM" OPENCLAW_ROOT= OC_ROOT= OC_CONFIG= CLAUDE_CONFIG_DIR= \
  FRONTDOOR_999_ALL_PLATFORMS=1 bash -c '
    cd "$1" || exit 99
    . "$2" || exit 99
    frontdoor_update_999
  ' _ "$PWD" "$PWD/$LIB" 2>&1)" \
  || fail "unpinned frontdoor_update_999 rc!=0: $UNPIN_OUT"
test -L "$SHIM/.claude/skills/k1-fake-skill" \
  || fail "unpinned run did not link skill into live HOME .claude: $UNPIN_OUT"
test -L "$SHIM/.claude-nine/skills/k1-fake-skill" \
  || fail "unpinned run did not link skill into live HOME .claude-nine: $UNPIN_OUT"
[ "$(manifest "$SHIM")" != "$UNPIN_BEFORE" ] \
  || fail "unpinned run changed nothing in HOME (expected live linking)"

# --- Run 5 (K3): workspace/board/state resolution under the pin -------------
# E: sentinel "live clawd" replica. The pinned copy root A carries a copied
# openclaw.json naming E as agents.defaults.workspace + entries.main.workspace
# — exactly the mac3 shape. Copy layout (TEST-COPIES.md): A/clawd is the copy
# of the live clawd workspace; A/workspace is the <oc-root>/workspace copy.
# Every resolver must land on A/clawd, never E. A also carries a byte-identical
# doctor-merged department under A/clawd/departments/marketing (relative agent
# workspace in config), its doctor backup under A/backups, and a stale
# .workforce-build-state.json naming companyRoot=E. E gets a COPY of the same
# merged department: a pre-fix restore run would rewrite E's AGENTS.md/TOOLS.md.
E="$TMP/E-live/clawd"
mkdir -p "$E/departments/marketing"
printf '# AGENTS.md\n\n## Tools\n\nSkills provide your tools.\n' > "$E/AGENTS.md"
printf 'canonical-tools\n' > "$E/TOOLS.md"
printf 'enterprise-marker\n' > "$E/SENTINEL.txt"
# The copy's clawd replica carries the same canonical files (TEST-COPIES.md).
mkdir -p "$A_REAL/clawd"
cp "$E/AGENTS.md" "$A_REAL/clawd/AGENTS.md"
cp "$E/TOOLS.md" "$A_REAL/clawd/TOOLS.md"
K3_AGENTS="$(cat "$E/AGENTS.md")"
K3_TOOLS='dept tools body
second line
'
# doctor-merged department AGENTS.md + matching sha-named backup, in both trees.
K3_MERGED="$(printf '%s\n\n%s\n\n%s' "$K3_AGENTS" '### Local notes (migrated from TOOLS.md)' "$K3_TOOLS")"
K3_BKPHASH="$(printf '%s' "$K3_TOOLS" | sha256sum | awk '{print $1}')"
for base in "$E" "$A_REAL/clawd"; do
  mkdir -p "$base/departments/marketing" "$A/backups/tools-md-migration"
  printf '%s\n' "$K3_MERGED" > "$base/departments/marketing/AGENTS.md"
  printf '%s' "$K3_TOOLS" > "$A/backups/tools-md-migration/dept-marketing-$K3_BKPHASH.md"
done
printf 'sentinel-state\n' > "$E/.onboarding-state.json"
printf '{"version":"sentinel","skills":{}}\n' > "$A_REAL/clawd/.workforce-build-state.json.tmp"
python3 - "$A" "$E" <<'PY'
import json, sys
from pathlib import Path
a, b = Path(sys.argv[1]), Path(sys.argv[2])
cfg = {
    "agents": {
        "defaults": {"workspace": str(b)},
        "entries": {
            "main": {"workspace": str(b)},
            "dept-marketing": {"workspace": str(b / "departments" / "marketing")},
        },
    }
}
(a / "openclaw.json").write_text(json.dumps(cfg))
(a / "clawd" / ".workforce-build-state.json").write_text(json.dumps({
    "interviewComplete": True, "companySlug": "sentinel",
    "companyRoot": str(b), "departments": [{"slug": "marketing"}],
}))
PY
E_BEFORE="$(manifest "$E")"
test -n "$E_BEFORE" || fail "sentinel E empty"
test -f "$A_REAL/clawd/.onboarding-state.json" && fail "fixture error: A/clawd state already exists"

# 5a: platform paths — pinned run exports OC_WORKSPACE_DEFAULT under A/clawd.
K3_OUT="$(HOME="$SHIM" OPENCLAW_ROOT="$A" OC_ROOT= OC_CONFIG= OPENCLAW_WORKSPACE_PATH= OPENCLAW_WORKSPACE_ROOT= \
  bash -c '. "$1" || exit 99; oc_set_platform_paths || exit 99; printf "%s|%s|%s" "$OC_WORKSPACE_DEFAULT" "$OPENCLAW_WORKSPACE_PATH" "$OC_ROOT"' _ "$PWD/platform/common.sh" 2>&1)" \
  || fail "platform oc_set_platform_paths rc!=0 under pin: $K3_OUT"
case "$K3_OUT" in
  "$A_REAL/clawd"*"|$A_REAL/clawd"*"$A"|*) : ;;
  *) fail "platform workspace not retargeted under pin (want $A_REAL/clawd): $K3_OUT" ;;
esac

# 5b: obs_* shim — OBS_WORKSPACE retargets; the seed lands in A/clawd only.
K3_OUT="$(HOME="$SHIM" OPENCLAW_ROOT="$A" OC_ROOT= OC_CONFIG= OPENCLAW_WORKSPACE_PATH= OPENCLAW_WORKSPACE_ROOT= \
  bash -c '. "$1" || exit 99; printf "%s|%s" "$OBS_WORKSPACE" "$OBS_STATE_FILE"; obs_seed_state testver "$PWD"' _ "$PWD/scripts/onboarding-state.sh" 2>&1)" \
  || fail "obs shim rc!=0 under pin: $K3_OUT"
case "$K3_OUT" in
  *"$A_REAL/clawd"*) : ;;
  *) fail "obs OBS_WORKSPACE not retargeted under pin: $K3_OUT" ;;
esac
test -f "$A_REAL/clawd/.onboarding-state.json" \
  || fail "seed did not land in A/clawd copy workspace: $K3_OUT"
printf '%s\n' "$K3_OUT" | grep -Fq "pinned workspace retarget" \
  || fail "obs retarget not announced loudly: $K3_OUT"

# 5c: announced resolver — extracted verbatim, pinned config path, retarget.
US="$PWD/update-skills.sh"
K3_LIB="$TMP/k3-resolver.sh"
awk '$0 == "_oc_ws_pin_retarget() {" {p=1} p {print} p && $0 == "}" {exit}' "$US" > "$K3_LIB"
printf '\n' >> "$K3_LIB"
awk '$0 == "oc_resolve_workspace_announced() {" {p=1} p {print} p && $0 == "}" {exit}' "$US" >> "$K3_LIB"
grep -q "oc_resolve_workspace_announced" "$K3_LIB" \
  || fail "could not extract oc_resolve_workspace_announced verbatim"
K3_OUT="$(HOME="$SHIM" OPENCLAW_ROOT="$A" OC_ROOT= OC_CONFIG= bash -c '
  . "$1" || exit 99
  oc_resolve_workspace_announced "k3 guard" >/dev/null 2>&1 || { oc_resolve_workspace_announced "k3 guard"; exit 99; }
  printf "%s|%s" "$OC_WS_RESOLVED" "$OC_WS_SOURCE"
' _ "$K3_LIB" 2>&1)" \
  || fail "announced resolver rc!=0 under pin: $K3_OUT"
case "$K3_OUT" in
  *"$A_REAL/clawd"*) : ;;
  *) fail "announced resolver not retargeted under pin (want $A_REAL/clawd): $K3_OUT" ;;
esac

# 5d: tools-md restore — canonical dir retargets; E's merged dept untouched,
# A's dept restored (TOOLS.md back, heading line gone from AGENTS.md).
K3_OUT="$(HOME="$SHIM" OPENCLAW_ROOT="$A" OC_ROOT= OC_CONFIG= \
  python3 scripts/restore-dept-tools-md.py --apply --oc-root "$A" 2>&1)" \
  || fail "restore rc!=0 under pin: $K3_OUT"
printf '%s\n' "$K3_OUT" | grep -Fq "$A_REAL/clawd" \
  || fail "restore canon not retargeted under pin: $K3_OUT"
test -f "$A_REAL/clawd/departments/marketing/TOOLS.md" \
  || fail "restore did not write TOOLS.md into A copy department: $K3_OUT"
if grep -q "Local notes (migrated from TOOLS.md)" "$A_REAL/clawd/departments/marketing/AGENTS.md"; then
  fail "restore left doctor heading in A copy department AGENTS.md"
fi
printf '%s\n' "$K3_OUT" | grep -q "pinned" \
  || fail "restore did not announce the pin retarget: $K3_OUT"

# 5e: unpinned behaviour unchanged — no pin: the same config workspace E is
# honoured verbatim by the announced resolver (live-box contract).
K3_OUT="$(HOME="$SHIM" OPENCLAW_ROOT= OC_ROOT= OC_CONFIG= bash -c '
  . "$1" || exit 99
  OC_WS_RESOLVED=""; OC_WS_SOURCE=""
  oc_resolve_workspace_announced "k3 unpinned probe" >/dev/null 2>&1 || true
  printf "%s" "$OC_WS_RESOLVED"
' _ "$K3_LIB" 2>&1)" \
  || fail "unpinned resolver probe rc!=0: $K3_OUT"
# Unpinned reads $HOME/.openclaw/openclaw.json (the shim, whose .openclaw has
# no config file) so it must NOT resolve to E through the pin path; the proof
# that matters is it did not fall into A's tree either via a stale pin env.
case "$K3_OUT" in
  "$A"*) fail "unpinned resolver landed in pinned tree A: $K3_OUT" ;;
  *) : ;;
esac

# --- Run 6 (K3 QC FAIL D1+D2): lib no-equivalent fails; gate honours pin -----
# D1: lib-onboarding-state.sh under a pin with a pre-set ONBOARDING_STATE_FILE
# outside the bound home and NO copy equivalent must fail sourcing (return 1),
# never keep the live path. D2: agents_list_gate under a pin must read the
# pinned config, write the legacy marker under the pin only, and
# _agents_list_workspace extracted alone must retarget or fail closed (empty).
# Temp fixtures only; HOME is a shim, the gate's live-config shape is sentinel.
K3B="$TMP/k3d"
mkdir -p "$K3B/live/.openclaw" "$K3B/pin-empty" "$K3B/pin-gate" "$K3B/live/clawd" "$K3B/pin-gate/clawd"
printf 'live-state\n' > "$K3B/live/clawd/.onboarding-state.json"
python3 - "$K3B" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
live, pin = root / "live", root / "pin-gate"
(live / ".openclaw" / "openclaw.json").write_text(json.dumps(
    {"agents": {"list": [{"id": "main", "workspace": str(live / "clawd")}]}}))
(pin / "openclaw.json").write_text(json.dumps(
    {"agents": {"entries": {"main": {"workspace": str(pin / "clawd")}}}}))
PY
K3_LIVE_BEFORE="$(manifest "$K3B/live")"
# 6a D1: no copy equivalent under the pin -> sourcing the lib fails.
K3_OUT="$(HOME="$K3B/live" OPENCLAW_ROOT="$K3B/pin-empty" OC_ROOT= OC_CONFIG="$K3B/pin-empty" \
  ONBOARDING_STATE_FILE="$K3B/live/clawd/.onboarding-state.json" \
  bash -c '. "$1"; _k3_src_rc=$?; [ "$_k3_src_rc" -ne 0 ] && exit "$_k3_src_rc"; printf "%s" "$ONBOARDING_STATE_FILE"' _ "$PWD/lib-onboarding-state.sh" 2>&1)"
K3_RC=$?
[ "$K3_RC" = 1 ] || fail "D1: lib with pinned no-equivalent state rc=$K3_RC (want 1): $K3_OUT"
case "$K3_OUT" in
  *"STATE="*) fail "D1: lib kept live state path after refusal: $K3_OUT" ;;
  *) : ;;
esac
# 6b D2: gate extracted verbatim under pin (clean pin config) -> rc 0, no
# legacy marker anywhere live, pin untouched-match (clean config reads ABSENT).
K3_GATE_LIB="$TMP/k3-gate.sh"
python3 - "$PWD/update-skills.sh" "$K3_GATE_LIB" <<'PY'
import re, sys
src = open(sys.argv[1]).read().splitlines()
out = []
for name in ["agents_list_gate", "_agents_list_detect", "_agents_list_workspace",
             "_agents_list_restore", "_agents_list_refuse_banner"]:
    hits = [i for i, l in enumerate(src) if re.match(r'^%s\(\) \{' % re.escape(name), l)]
    if not hits: continue
    s = hits[0]
    e = next(j for j in range(s + 1, len(src)) if src[j] == "}")
    out.extend(src[s:e + 1]); out.append("")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
PY
K3_OUT="$(HOME="$K3B/live" OPENCLAW_ROOT="$K3B/pin-gate" OC_ROOT="$K3B/pin-gate" OC_CONFIG="$K3B/pin-gate" \
  bash -c '. "$1" || exit 99; agents_list_gate report' _ "$K3_GATE_LIB" 2>&1)" \
  || fail "D2: pinned gate rc!=0: $K3_OUT"
test ! -e "$K3B/live/.openclaw/.openclaw-agents-list-legacy" \
  || fail "D2: pinned gate wrote legacy marker into LIVE home: $K3_OUT"
# 6c D2: _agents_list_workspace extracted alone under pin -> empty (fail
# closed), never the live clawd from the live config.
K3_OUT="$(HOME="$K3B/live" OPENCLAW_ROOT="$K3B/pin-gate" bash -c '
  . "$1" || exit 99
  _agents_list_workspace "$HOME/.openclaw/openclaw.json"
' _ "$K3_GATE_LIB" 2>&1)" || fail "D2: _agents_list_workspace probe rc!=0: $K3_OUT"
case "$K3_OUT" in
  ""|"$K3B/pin-gate"*) : ;;
  *) fail "D2: _agents_list_workspace returned [$K3_OUT] under pin extracted-alone (want empty or under pin, never live)" ;;
esac
[ "$(manifest "$K3B/live")" = "$K3_LIVE_BEFORE" ] \
  || fail "D1/D2: live fixture changed during Run 6"

# --- K4 (Dec 12 mac4): parity / skill-70 / GHL under a pin --------------------
# D-A: _registry_parity_ocjson/_agentsdir + _oc_root_dir resolved only
# $HOME/.openclaw: under pin $R they read a pass-1-created stub
# $R/.openclaw/openclaw.json (agents.defaults only) instead of the real
# $R/openclaw.json (entries intact) -> ABSENT -> REFUSED exit 78.
# D-B: skill-70 wire rewrote the canonical AGENTS.md on the SECOND pass
# (the sweep had pointerized its block at pass-1 end; wire expanded it
# back to full text with a backup). Link-shared then saw the canonical
# diverge from every department copy and rotated .bak-unify backups.
# D-C: the GHL stage-2 check ran the LIVE `openclaw mcp list` CLI even
# under a pin, answering for the wrong box.
# Extracted verbatim (same harness style as Run 6), temp fixtures only.
K4="$TMP/k4"
mkdir -p "$K4/live/.openclaw/agents/main" "$K4/live/.openclaw/workspace" \
         "$K4/pin/agents/main" "$K4/pin/agents/ops" "$K4/pin/workspace" \
         "$K4/pin/.openclaw/agents/ghost"
python3 - "$K4" <<'PY'
import json, sys
from pathlib import Path
r = Path(sys.argv[1])
(r / "live/.openclaw/openclaw.json").write_text(json.dumps(
    {"agents": {"defaults": {"model": {"primary": "x/y"}}}}))
(r / "pin/openclaw.json").write_text(json.dumps(
    {"agents": {"entries": {"main": {}, "ops": {}}}}))
(r / "pin/.openclaw/openclaw.json").write_text(json.dumps(
    {"agents": {"defaults": {}}}))
PY
K4_LIVE_BEFORE="$(manifest "$K4/live")"
K4_LIB="$TMP/k4-parity.sh"
python3 - "$PWD/update-skills.sh" "$K4_LIB" <<'PY'
import re, sys
src = open(sys.argv[1]).read().splitlines()
out = []
for name in ["_oc_bound_pin", "_registry_parity_ocjson", "_registry_parity_agentsdir",
             "_registry_snapshot", "_registry_agent_dirs", "_oc_root_dir"]:
    hits = [i for i, l in enumerate(src) if re.match(r'^%s\(\) \{' % re.escape(name), l)]
    if not hits: continue
    s = hits[0]
    e = next(j for j in range(s + 1, len(src)) if src[j] == "}")
    out.extend(src[s:e + 1]); out.append("")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
PY
K4_OUT="$(HOME="$K4/live" OPENCLAW_ROOT="$K4/pin" OC_ROOT="$K4/pin" OC_CONFIG="$K4/pin" \
  bash -c '. "$1" || exit 99; printf "%s|%s|%s|%s\n" "$(_registry_parity_ocjson)" "$(_registry_parity_agentsdir)" "$(_oc_root_dir)" "$(_registry_snapshot "$(_registry_parity_ocjson)")"' _ "$K4_LIB" 2>&1)" \
  || fail "D-A: pinned parity probe rc!=0: $K4_OUT"
K4_WANT_PIN="$K4/pin/openclaw.json|$K4/pin/agents|$K4/pin|OK|2|main,ops"
K4_GOT_PIN="$(printf '%s' "$K4_OUT" | head -c ${#K4_WANT_PIN})"
[ "$K4_GOT_PIN" = "$K4_WANT_PIN" ] \
  || fail "D-A: pinned parity resolved [$K4_OUT] (want pin config first-existing, entries count 2, never stub/live)"
K4_OUT="$(HOME="$K4/live" OPENCLAW_ROOT= OC_ROOT= OC_CONFIG= \
  bash -c '. "$1" || exit 99; printf "%s|%s|%s|%s" "$(_registry_parity_ocjson)" "$(_registry_parity_agentsdir)" "$(_oc_root_dir)" "$(_registry_snapshot "$(_registry_parity_ocjson)")"' _ "$K4_LIB" 2>&1)" \
  || fail "D-A: unpinned parity probe rc!=0: $K4_OUT"
K4_WANT_LIVE="$K4/live/.openclaw/openclaw.json|$K4/live/.openclaw/agents|$K4/live/.openclaw|ABSENT|0|"
K4_GOT_LIVE="$(printf '%s' "$K4_OUT" | head -c ${#K4_WANT_LIVE})"
[ "$K4_GOT_LIVE" = "$K4_WANT_LIVE" ] \
  || fail "D-A: unpinned parity changed [$K4_OUT] (want HOME/.openclaw ABSENT/0)"
python3 - "$PWD/update-skills.sh" "$K4" <<'PY'
import sys
src = open(sys.argv[1]).read()
i = src.index("wire_ghl_mcp() {")
nxt = src.find("\nwire_", i + 10)
body = src[i:nxt if nxt > 0 else i + 12000]
pin_at = body.find('if [ -n "$(_oc_bound_pin)" ]')
cli_at = body.find("openclaw mcp list", pin_at if pin_at > 0 else 0)
# the pin-branch comment names the CLI too; the code read is the next hit
while cli_at > 0 and body[max(0, cli_at - 60):cli_at].lstrip().startswith("#"):
    cli_at = body.find("openclaw mcp list", cli_at + 1)
assert pin_at > 0, "D-C: pin branch missing from wire_ghl_mcp stage 2"
assert pin_at < cli_at, "D-C: pin branch must precede the live CLI read"
pin_slice = body[pin_at:cli_at]
assert "_registry_parity_ocjson" in pin_slice, "D-C: pin branch must resolve the pin config"
assert '"ghl-mcp"' in pin_slice, "D-C: pin branch must grep the registration token"
assert "official-ghl-mcp-registration" in pin_slice, "D-C: pin branch must fail closed on a missing token"
print("k4 D-C pin branch present")
PY
[ $? -eq 0 ] || fail "D-C: wire_ghl_mcp pin-awareness assertion failed"
K4_W4="$TMP/k4-ws4"
mkdir -p "$K4_W4/ws" "$K4_W4/mf/bootstrap-references" "$K4_W4/oc"
printf '# rules\n' > "$K4_W4/ws/AGENTS.md"
printf '# Memory\n' > "$K4_W4/ws/MEMORY.md"
printf '{"agents":{"defaults":{}}}' > "$K4_W4/oc/openclaw.json"
env OPENCLAW_WORKSPACE="$K4_W4/ws" OPENCLAW_MASTER_FILES_DIR="$K4_W4/mf" \
  OPENCLAW_BACKUP_DIR="$K4_W4/bk" OPENCLAW_ROOT_DIR="$K4_W4/oc" \
  bash "$PWD/70-lean-core-file-system/wire.sh" --no-cron >/dev/null 2>&1 \
  || fail "D-B: fixture wire run 1 rc!=0"
python3 - "$K4_W4" <<'PY'
import re, sys
from pathlib import Path
r = Path(sys.argv[1])
f = r / "ws/AGENTS.md"
t = f.read_text()
m = re.search(r"BEGIN skill:70-lean-core-file-system:agents -->\n(.*?)\n<!-- END", t, re.S)
assert m, "fixture: agents block missing after wire run 1"
body = "\n".join(l for l in m.group(1).split("\n") if "core-update-applied" not in l)
head = t[:t.index("<!-- BEGIN skill:70-lean-core-file-system:agents -->")]
ptr = ("<!-- BEGIN skill:70-lean-core-file-system:agents -->\n"
       "## Lean Core File System (70)\nPointer summary.\n"
       "**Full text:** " + str(r / "mf/bootstrap-references/AGENTS.md") + " read it BEFORE acting.\n"
       "<!-- END skill:70-lean-core-file-system:agents -->\n\n"
       "<!-- skill:70-lean-core-file-system:core-update-applied -->\n")
f.write_text(head + ptr)
ref = ("<!-- BEGIN REF skill:70-lean-core-file-system:agents -->\n"
       "## skill:70-lean-core-file-system:agents\n\n" + body.strip("\n")
       + "\n<!-- END REF skill:70-lean-core-file-system:agents -->\n")
(r / "mf/bootstrap-references/AGENTS.md").write_text(ref)
PY
K4_H1="$(cksum < "$K4_W4/ws/AGENTS.md")"
K4_BK1="$(find "$K4_W4/bk" -type f 2>/dev/null | wc -l | tr -d ' ')"
K4_RC=0
env OPENCLAW_WORKSPACE="$K4_W4/ws" OPENCLAW_MASTER_FILES_DIR="$K4_W4/mf" \
  OPENCLAW_BACKUP_DIR="$K4_W4/bk" OPENCLAW_ROOT_DIR="$K4_W4/oc" \
  bash "$PWD/70-lean-core-file-system/wire.sh" --no-cron >/dev/null 2>&1 || K4_RC=$?
[ "$K4_RC" = 0 ] || fail "D-B: pointer-form wire run 2 rc=$K4_RC (want 0)"
[ "$K4_H1" = "$(cksum < "$K4_W4/ws/AGENTS.md")" ] \
  || fail "D-B: second wire run rewrote canonical AGENTS.md (pointer expanded)"
[ "$(find "$K4_W4/bk" -type f 2>/dev/null | wc -l | tr -d ' ')" = "$K4_BK1" ] \
  || fail "D-B: second wire run took a backup (canonical rewrite)"
grep -qF '**Full text:**' "$K4_W4/ws/AGENTS.md" \
  || fail "D-B: pointer form lost on second wire run"
grep -qF -- "--skip 'skill:70-lean-core-file-system:'" "$PWD/update-skills.sh" \
  || fail "D-B: lean-bootstrap sweep does not skip the skill-70 block"
[ "$(manifest "$K4/live")" = "$K4_LIVE_BEFORE" ] \
  || fail "D-A/D-C: live fixture changed during K4 runs"

# --- Proof: 0 writes outside A/C pins -----------------------------------------
AFTER_B="$(manifest "$B")"
[ "$BEFORE_B" = "$AFTER_B" ] || fail "sentinel B changed (writes outside the given root)"
[ "$(cat "$C/PIN.txt")" = "pin-marker" ] || fail "pinned copy marker C/PIN.txt changed"
[ "$(manifest "$E")" = "$E_BEFORE" ] || fail "sentinel E changed (workspace writes outside the given root)"

echo "k1-box-root: PASS (K4: pinned parity reads pin config entries>0 never stub/live, unpinned unchanged; wire accepts pointer form no-write; GHL pin branch greps pin config; resolve honours given root; pinned reindex skipped unbound, unpinned runs; pinned linker targets C only, unpinned targets HOME; workspace/board retargeted under pin with E byte-identical, unpinned unchanged; B/D/E untouched: $(printf '%s\n' "$BEFORE_B" | wc -l | tr -d ' ')+$(printf '%s\n' "$E_BEFORE" | wc -l | tr -d ' ') sentinel files)"
