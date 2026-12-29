#!/usr/bin/env bash
# oc-atomic-layouts.test.sh
#
# RUNTIME proof that scripts/oc-atomic-upgrade.sh v1.10.0 handles the three layouts the Dec 16 2026 roll refused:
#   U1 CONTAINER   a shared docker host whose containers are named oc-<client> (no "openclaw" in the name):
#                  --container targets exactly one, never another; several candidates refuse; the install-first npm
#                  runs INSIDE the container with host paths translated, the stopped window runs openclaw through a
#                  throw-away container, and the box is stopped once and started once.
#   U2 RELEASE     a LaunchAgent that runs <state>/git-install/openclaw-launcher.mjs: OpenClaw's own updater prepares
#                  the release while the old gateway serves, then ONE restart; an install OpenClaw cannot own refuses.
#   U3 DOCTOR      the FTS5 scan is read-only and runs BEFORE the stop; the stopped window skips it only when every
#                  database was proven clean (control: a dirty box still repairs inside the window).
# Every case RUNS the real script against fixtures with stand-in docker / node / launchctl / curl / npm and asserts on
# observed side effects (the recorded calls, in order, and what is on disk). No source-text assertions.
# Written for bash 3.2 and 5.x.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"
SUPHELPER="$REPO_ROOT/scripts/oc-supervisor-install.py"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
ok_if() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }

echo "=== oc-atomic-upgrade v1.10.0: container, release-launcher and pre-staged doctor layouts ==="
echo "    interpreter: bash ${BASH_VERSION:-unknown}"
[ -f "$ATOMIC" ] && [ -f "$SUPHELPER" ] || { echo "FATAL: script under test missing"; exit 1; }

SB="$(mktemp -d "${TMPDIR:-/tmp}/oc-layouts.XXXXXX")" && SB="$(cd "$SB" && pwd -P)"
export OPENCLAW_UPDATE_LEASE="$SB/openclaw-update.lock"
trap 'rm -rf "$SB"' EXIT
OLD_V="2026.12.8"; NEW_V="2026.12.13"

# ── common stand-ins ───────────────────────────────────────────────────────────
STUBS="$SB/stubs"; mkdir -p "$STUBS"
for t in launchctl lsof osascript open; do printf '#!/bin/bash\nexit 1\n' > "$STUBS/$t"; done
printf '#!/bin/bash\nexit 0\n' > "$STUBS/flock"
printf '#!/bin/bash\necho a-box\n' > "$STUBS/hostname"
printf '#!/bin/bash\ncase "$*" in *etime*) echo 00:01;; esac\nexit 0\n' > "$STUBS/ps"
# curl answers /healthz 200 while the target container runs (docker cases) or $HEALTH_FILE says 1 (launchd cases)
cat > "$STUBS/curl" <<'EOF'
#!/bin/bash
if [ -n "${HEALTH_FILE:-}" ]; then [ "$(cat "$HEALTH_FILE" 2>/dev/null)" = "1" ] && { printf 200; exit 0; }; printf 000; exit 7; fi
t="$(cat "$FAKE_DOCKER_STATE/target" 2>/dev/null)"
[ -n "$t" ] && [ "$(cat "$FAKE_DOCKER_STATE/$t.running" 2>/dev/null)" = "1" ] && { printf 200; exit 0; }
printf 000; exit 7
EOF
# the host-side tools the fake docker runs "inside" a container (they act on HOST paths: fake docker translates)
cat > "$STUBS/npm" <<'EOF'
#!/bin/bash
echo "npm $*" >> "$FAKE_DOCKER_STATE/tool-calls"
[ "${1:-}" = "view" ] && { echo "$NEW_V"; exit 0; }
if [ "${1:-}" = "install" ]; then
  PFX=""; VER=""; prev=""
  for a in "$@"; do case "$a" in openclaw@*) VER="${a#openclaw@}";; esac; [ "$prev" = "--prefix" ] && PFX="$a"; prev="$a"; done
  mkdir -p "$PFX/lib/node_modules/openclaw/dist"
  printf '{"name":"openclaw","version":"%s"}\n' "$VER" > "$PFX/lib/node_modules/openclaw/package.json"
  printf 'const MAX_STORES = 200;\n' > "$PFX/lib/node_modules/openclaw/dist/store-x.mjs"
fi
exit 0
EOF
cat > "$STUBS/openclaw" <<'EOF'
#!/bin/bash
echo "openclaw $*" >> "$FAKE_DOCKER_STATE/tool-calls"
case "${1:-} ${2:-}" in
  "config schema") echo '{"properties":{"agents":{"additionalProperties":false,"properties":{"defaults":{},"entries":{}}},"skills":{"properties":{"workshop":{"additionalProperties":false,"properties":{"autonomous":{"properties":{"mode":{"enum":["off","auto"]}}}}}}}}}'; exit 0 ;;
  "config validate") echo '{"ok":true,"valid":true}'; exit 0 ;;
esac
[ "${1:-}" = "--version" ] && echo "openclaw-stub"
exit 0
EOF
chmod +x "$STUBS"/*

# fake docker: state in $FAKE_DOCKER_STATE (containers, <n>.running, <n>.mounts "src|dst"), every call recorded
cat > "$STUBS/docker" <<'EOF'
#!/usr/bin/env python3
import json, os, subprocess, sys
DS = os.environ["FAKE_DOCKER_STATE"]; STUBS = os.environ["FAKE_DOCKER_STUBS"]
a = sys.argv[1:]
open(DS + "/events", "a").write("docker " + " ".join(a) + "\n")
names = open(DS + "/containers").read().split()
def running(n): return open("%s/%s.running" % (DS, n)).read().strip() == "1"
def setrun(n, v): open("%s/%s.running" % (DS, n), "w").write(v)
def mounts(n): return [l.rstrip("\n").split("|") for l in open("%s/%s.mounts" % (DS, n)) if l.strip()]
def to_host(arg):
    best = None
    for n in names:
        for s, d in mounts(n):
            if (arg == d or arg.startswith(d + "/")) and (best is None or len(d) > len(best[1])):
                best = (s, d)
    return best[0] + arg[len(best[1]):] if best else arg
def run_tool(tool, args):
    return subprocess.call([STUBS + "/" + tool] + [to_host(x) for x in args])
if a[0] == "ps":
    for n in names:
        if "-a" in a or running(n): print(n)
elif a[0] == "inspect":
    fmt, n = a[2], a[3]
    if "json .Mounts" in fmt: print(json.dumps([{"Type": "bind", "Source": s, "Destination": d} for s, d in mounts(n)]))
    elif "json .Config.Cmd" in fmt: print('["bash","/home/node/.openclaw/scripts/container-startup.sh"]')
    elif ".State.Running" in fmt: print("true" if running(n) else "false")
    elif ".State.Pid" in fmt: print("4242" if running(n) else "")
    elif ".Config.User" in fmt: print("node")
    elif ".Config.Image" in fmt: print("img:" + n)
    elif ".Config.WorkingDir" in fmt: print("/home/node")
    elif "range .Config.Env" in fmt: print("PATH=/usr/bin:/bin\nHOME=/home/node")
elif a[0] in ("stop", "start"):
    setrun(a[1], "0" if a[0] == "stop" else "1")
elif a[0] == "exec":
    i = 1
    while a[i].startswith("-"): i += 2 if a[i] == "-e" else 1
    n, tool, rest = a[i], a[i + 1], a[i + 2:]
    if not running(n): sys.exit(1)
    open(DS + "/events", "a").write("EXEC %s %s %s\n" % (n, tool, " ".join(rest)))
    if tool == "node": sys.exit(0)
    sys.exit(run_tool(tool, rest))
elif a[0] == "run":
    i = 1
    while a[i].startswith("-"): i += 1 if a[i] in ("--rm", "-i") else 2
    tool, rest = a[i + 1], a[i + 2:]
    open(DS + "/events", "a").write("RUN %s %s | running now: %s\n" % (tool, " ".join(rest), ",".join(n for n in names if running(n)) or "none"))
    sys.exit(run_tool(tool, rest))
EOF
chmod +x "$STUBS/docker"
export FAKE_DOCKER_STATE="$SB/ds" FAKE_DOCKER_STUBS="$STUBS" NEW_V
mkdir -p "$FAKE_DOCKER_STATE"

# make_container <name> <version> : a Contabo-shaped client box (the mount IS ~/.openclaw, the npm prefix inside it)
make_container() {
  local n="$1" v="$2" d="$SB/clients/$1/data/config"
  mkdir -p "$d/npm-global/lib/node_modules/openclaw/dist" "$SB/clients/$n/data/workspace"
  printf '{"agents":{"defaults":{"workspace":"~/w"},"entries":{"main":{}}},"gateway":{"port":18789}}\n' > "$d/openclaw.json"
  printf '{"name":"openclaw","version":"%s"}\n' "$v" > "$d/npm-global/lib/node_modules/openclaw/package.json"
  printf 'const MAX_STORES = 200;\n' > "$d/npm-global/lib/node_modules/openclaw/dist/store-x.mjs"
  printf '%s|/home/node/.openclaw\n%s|/home/node/.openclaw/workspace\n' "$d" "$SB/clients/$n/data/workspace" > "$FAKE_DOCKER_STATE/$n.mounts"
  printf '1' > "$FAKE_DOCKER_STATE/$n.running"
  echo "$n" >> "$FAKE_DOCKER_STATE/containers"
}
reset_docker() { rm -rf "$FAKE_DOCKER_STATE"; mkdir -p "$FAKE_DOCKER_STATE"; : > "$FAKE_DOCKER_STATE/containers"; : > "$FAKE_DOCKER_STATE/events"; }
pkgv() { python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["version"])' "$1"; }
run_atomic() {   # <home> [args...]
  local home="$1"; shift
  HOME="$home" PATH="$STUBS:/usr/bin:/bin:/usr/sbin:/sbin" OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 OC_ATOMIC_STABILITY_SECONDS=1 \
    OC_ATOMIC_BOOTOUT_TIMEOUT=5 OC_ATOMIC_HEALTH_TIMEOUT=5 OC_ATOMIC_SETTLE_SECONDS=1 \
    bash "$ATOMIC" "$@" 2>&1
}

# ═══ U1 ═══════════════════════════════════════════════════════════════════════
echo ""; echo "=== U1: container boxes on a shared host ==="
reset_docker; HOME1="$SB/h1"; mkdir -p "$HOME1"
make_container oc-alpha "$OLD_V"; make_container oc-beta "$OLD_V"
ALPHA="$SB/clients/oc-alpha/data/config"; BETA="$SB/clients/oc-beta/data/config"

OUT="$(HOME="$HOME1" PATH="$STUBS:/usr/bin:/bin" OC_ATOMIC_CONTAINER=oc-alpha python3 "$SUPHELPER" show)"
ok_if "U1a helper resolves the NAMED oc-<slug> container's own package, root and mounts" \
  'echo "$OUT" | grep -q "^container=oc-alpha$" && echo "$OUT" | grep -q "^pkg_root=$ALPHA/npm-global/lib/node_modules/openclaw$" && echo "$OUT" | grep -q "^root=$ALPHA$" && echo "$OUT" | grep -q "^layout=docker$"'
HOME="$HOME1" PATH="$STUBS:/usr/bin:/bin" python3 "$SUPHELPER" show >/dev/null 2>&1; RC=$?
ok_if "U1b control: with no name an oc-<slug> box is NOT guessed (rc 1, the other client is never picked)" '[ "$RC" -eq 1 ]'
HOME="$HOME1" PATH="$STUBS:/usr/bin:/bin" OC_ATOMIC_CONTAINER=oc-nope python3 "$SUPHELPER" show >/dev/null 2>&1; RC=$?
ok_if "U1c a name that is not on the host is rc 3, never a fallback" '[ "$RC" -eq 3 ]'

OUT="$(run_atomic "$HOME1" --detect --container oc-alpha)"
ok_if "U1d --detect --container: supervisor docker, version measured from THAT container's package" \
  'echo "$OUT" | grep -q "^supervisor : docker" && echo "$OUT" | grep -q "version    : $OLD_V"'

# two openclaw-named candidates, none named
reset_docker; make_container a-openclaw-1 "$OLD_V"; make_container b-openclaw-1 "$OLD_V"
OUT="$(run_atomic "$HOME1" --upgrade --target-version "$NEW_V" --dry-run)"; RC=$?
ok_if "U1e several candidates and no --container: refused (rc 78) naming --container" '[ "$RC" -eq 78 ] && echo "$OUT" | grep -q -- "--container"'
ok_if "U1f ...and not one container was stopped, started or exec'd into" '! grep -qE "^docker (stop|start|exec|run)|^EXEC|^RUN" "$FAKE_DOCKER_STATE/events"'

# the real thing
reset_docker; make_container oc-alpha "$OLD_V"; make_container oc-beta "$OLD_V"; echo oc-alpha > "$FAKE_DOCKER_STATE/target"
: > "$FAKE_DOCKER_STATE/tool-calls"
OUT="$(run_atomic "$HOME1" --upgrade --target-version "$NEW_V" --container oc-alpha)"; RC=$?
ok_if "U1g upgrade of oc-alpha exits 0 (rc=$RC)" '[ "$RC" -eq 0 ]'
[ "$RC" -eq 0 ] || echo "$OUT" | tail -25
ok_if "U1h oc-alpha's persistent package is at the target" '[ "$(pkgv "$ALPHA/npm-global/lib/node_modules/openclaw/package.json")" = "$NEW_V" ]'
ok_if "U1i oc-beta (another client on the host) was not touched" '[ "$(pkgv "$BETA/npm-global/lib/node_modules/openclaw/package.json")" = "$OLD_V" ] && ! grep -qE "^docker (stop|start|exec|inspect -f \{\{.State.Pid\}\}) .*oc-beta$|^docker (stop|start) oc-beta|^EXEC oc-beta" "$FAKE_DOCKER_STATE/events"'
ok_if "U1j npm ran INSIDE the running container, host path translated to the container's own, BEFORE the stop" \
  'grep -q "^EXEC oc-alpha npm install -g --prefix /home/node/.openclaw/npm-global openclaw@$NEW_V" "$FAKE_DOCKER_STATE/events" && [ "$(grep -n "^EXEC oc-alpha npm install" "$FAKE_DOCKER_STATE/events" | head -1 | cut -d: -f1)" -lt "$(grep -n "^docker stop oc-alpha" "$FAKE_DOCKER_STATE/events" | head -1 | cut -d: -f1)" ]'
ok_if "U1k exactly ONE stop and ONE start of oc-alpha (one outage)" \
  '[ "$(grep -c "^docker stop oc-alpha" "$FAKE_DOCKER_STATE/events")" = "1" ] && [ "$(grep -c "^docker start oc-alpha" "$FAKE_DOCKER_STATE/events")" = "1" ]'
ok_if "U1l the stopped window ran openclaw through a throw-away container (only the other client running), never on the host" \
  'grep -q "^RUN openclaw plugins update | running now: oc-beta" "$FAKE_DOCKER_STATE/events" && grep -q "^RUN openclaw config schema" "$FAKE_DOCKER_STATE/events"'
ok_if "U1m the result file records one measured outage" 'grep -q "downMeasured\":true" "$ALPHA/logs/oc-atomic-upgrade.result.json"'

reset_docker; make_container oc-alpha "$OLD_V"; echo oc-alpha > "$FAKE_DOCKER_STATE/target"
OUT="$(run_atomic "$HOME1" --upgrade --target-version "$NEW_V" --container oc-ghost)"; RC=$?
ok_if "U1n --container naming a container that does not exist refuses (rc 78), nothing started or stopped" '[ "$RC" -eq 78 ] && ! grep -qE "^docker (stop|start)" "$FAKE_DOCKER_STATE/events"'

# ═══ U2 ═══════════════════════════════════════════════════════════════════════
echo ""; echo "=== U2: release-launcher Mac ==="
make_release_box() {   # <home> <current-release-version>
  local home="$1" gi="$1/.openclaw/git-install" st="$1/.openclaw-state"
  mkdir -p "$gi/releases/r-old/openclaw" "$home/Library/LaunchAgents" "$st"
  printf '{"name":"openclaw","version":"%s"}\n' "$2" > "$gi/releases/r-old/openclaw/package.json"
  ln -sfn "$gi/releases/r-old/openclaw" "$gi/openclaw"
  : > "$gi/openclaw-launcher.mjs"; : > "$gi/releases/r-old/openclaw/openclaw.mjs"
  printf '{"agents":{"defaults":{"workspace":"~/w"},"entries":{"main":{}}},"gateway":{"port":18789}}\n' > "$home/.openclaw/openclaw.json"
  cat > "$home/Library/LaunchAgents/ai.openclaw.gateway.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>Label</key><string>ai.openclaw.gateway</string>
<key>ProgramArguments</key><array><string>/bin/sh</string><string>$home/wrapper.sh</string><string>node</string><string>$gi/openclaw-launcher.mjs</string><string>gateway</string></array></dict></plist>
EOF
  echo 1 > "$st/health"; echo 1000 > "$st/pid"
  mkdir -p "$home/.npm-global/lib/node_modules/openclaw"; printf '{"name":"openclaw","version":"%s"}\n' "$2" > "$home/.npm-global/lib/node_modules/openclaw/package.json"
  printf '{"previous":"%s/.npm-global/lib/node_modules/openclaw","version":"%s"}\n' "$home" "$2" > "$gi/releases/.trial"
}
# stand-ins: node (the release CLI), launchctl (kickstart -k replaces the process and, like the launcher, selects the prepared release)
rel_stubs() {   # <home> <dry-status>
  local home="$1" gi="$1/.openclaw/git-install" st="$1/.openclaw-state" dir="$1/.relstubs"
  mkdir -p "$dir"; cp "$STUBS"/* "$dir"/
  cat > "$dir/node" <<EOF
#!/bin/bash
case "\$1" in
  *openclaw.mjs)
    shift
    echo "release-cli \$* prefix=\${NPM_CONFIG_PREFIX:-none}" >> "$st/calls"
    if [ "\$1" = "update" ]; then
      case " \$* " in
        *" --dry-run "*) if [ "$2" = ok ] || { [ "$2" = npm-owned ] && [ "\${NPM_CONFIG_PREFIX:-}" = "$home/.npm-global" ]; }; then echo '{"runId":"r1","run":{"status":"skipped","reason":"dry-run"},"dryRun":true,"root":"$gi/openclaw","installKind":"package","mode":"npm","actions":[],"notes":[]}'
                         else echo '{"status":"skipped","mode":"unknown","root":"$gi/openclaw","reason":"unmanaged-package-install","runId":"r1","run":{"status":"skipped","reason":"unmanaged-package-install"}}'; fi; exit 0 ;;
        *) mkdir -p "$gi/releases/r-new/openclaw/dist"; printf '{"name":"openclaw","version":"$NEW_V"}\n' > "$gi/releases/r-new/openclaw/package.json"
           printf 'const MAX_STORES = 64;\n' > "$gi/releases/r-new/openclaw/dist/store-x.mjs"; echo '{"status":"ok"}'; exit 0 ;;
      esac
    fi ;;
esac
exit 0
EOF
  cat > "$dir/launchctl" <<EOF
#!/bin/bash
echo "launchctl \$*" >> "$st/calls"
case "\$1" in
  print) echo "	pid = \$(cat "$st/pid")"; exit 0 ;;
  kickstart) echo \$((\$(cat "$st/pid") + 1)) > "$st/pid"
             [ -d "$gi/releases/r-new/openclaw" ] && ln -sfn "$gi/releases/r-new/openclaw" "$gi/openclaw"; exit 0 ;;
esac
exit 0
EOF
  chmod +x "$dir"/*; echo "$dir"
}
run_rel() {   # <home> <stubdir> args...
  local home="$1" dir="$2"; shift 2
  HOME="$home" PATH="$dir:/usr/bin:/bin:/usr/sbin:/sbin" HEALTH_FILE="$home/.openclaw-state/health" \
    OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 OC_ATOMIC_STABILITY_SECONDS=1 OC_ATOMIC_HEALTH_TIMEOUT=5 OC_ATOMIC_SETTLE_SECONDS=1 \
    bash "$ATOMIC" "$@" 2>&1
}

H2="$SB/h2"; mkdir -p "$H2/.openclaw"; make_release_box "$H2" "$OLD_V"; D2="$(rel_stubs "$H2" ok)"
OUT="$(HOME="$H2" PATH="$D2:/usr/bin:/bin" python3 "$SUPHELPER" show)"
ok_if "U2a helper recognises the release launcher and measures the release the link names" \
  'echo "$OUT" | grep -q "^layout=release-launcher$" && echo "$OUT" | grep -q "^version=$OLD_V$"'
OUT="$(run_rel "$H2" "$D2" --upgrade --target-version "$NEW_V" --dry-run)"; RC=$?
ok_if "U2b --dry-run on the layout that used to refuse: rc 0, prints the plan, installs nothing" \
  '[ "$RC" -eq 0 ] && echo "$OUT" | grep -q "update --yes --no-restart" && [ ! -d "$H2/.openclaw/git-install/releases/r-new" ]'
: > "$H2/.openclaw-state/calls"
OUT="$(run_rel "$H2" "$D2" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U2c upgrade exits 0 (rc=$RC) and the selected release is the target" \
  '[ "$RC" -eq 0 ] && [ "$(pkgv "$H2/.openclaw/git-install/openclaw/package.json")" = "$NEW_V" ]'
[ "$RC" -eq 0 ] || echo "$OUT" | tail -20
ok_if "U2d prepared with the gateway serving: update --no-restart ran BEFORE the one kickstart, and only one kickstart" \
  '[ "$(grep -n "^release-cli update --yes --no-restart" "$H2/.openclaw-state/calls" | head -1 | cut -d: -f1)" -lt "$(grep -n "^launchctl kickstart" "$H2/.openclaw-state/calls" | head -1 | cut -d: -f1)" ] && [ "$(grep -c "^launchctl kickstart" "$H2/.openclaw-state/calls")" = "1" ]'
ok_if "U2e the store cap is already at the target in the PREPARED release (a stock 64 build was raised before the restart)" 'grep -q "MAX_STORES = 200" "$H2/.openclaw/git-install/releases/r-new/openclaw/dist/store-x.mjs"'
ok_if "U2f an outage was measured and recorded" 'grep -q "downMeasured\":true" "$H2/.openclaw/logs/oc-atomic-upgrade.result.json"'

H3="$SB/h3"; mkdir -p "$H3/.openclaw"; make_release_box "$H3" "$OLD_V"; D3="$(rel_stubs "$H3" unmanaged)"
OUT="$(run_rel "$H3" "$D3" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U2g an install OpenClaw's own updater skips as unmanaged refuses (rc 78) naming the documented conversion" \
  '[ "$RC" -eq 78 ] && echo "$OUT" | grep -q "unmanaged" && echo "$OUT" | grep -q "no npm prefix tried"'
ok_if "U2h ...and nothing was prepared or restarted" '! grep -qE "^release-cli update --yes|^launchctl kickstart" "$H3/.openclaw-state/calls"'

# The real shape of a release install OpenClaw cannot trace (top-level status skipped, reason unmanaged-package-install) is
# owned once the npm prefix it was converted from is supplied the documented way (NPM_CONFIG_PREFIX): upgraded with that
# prefix on the prepare, and never restarted before the prepare finished.
H9="$SB/h9"; mkdir -p "$H9/.openclaw"; make_release_box "$H9" "$OLD_V"; D9="$(rel_stubs "$H9" npm-owned)"
OUT="$(run_rel "$H9" "$D9" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U2i an unmanaged-looking release install is owned through its recorded npm prefix and upgrades (rc=$RC)" \
  '[ "$RC" -eq 0 ] && [ "$(pkgv "$H9/.openclaw/git-install/openclaw/package.json")" = "$NEW_V" ]'
[ "$RC" -eq 0 ] || echo "$OUT" | tail -20
ok_if "U2j the prepare ran with that prefix (and the first, prefix-less probe was the one OpenClaw skipped)" \
  'grep -q "^release-cli update --yes --no-restart.* prefix=$H9/.npm-global$" "$H9/.openclaw-state/calls" && grep -q "^release-cli update --dry-run.* prefix=none$" "$H9/.openclaw-state/calls"'

# ═══ U3 ═══════════════════════════════════════════════════════════════════════
echo ""; echo "=== U3: the FTS5 scan leaves the stopped window ==="
# A launchd npm box. node answers the FTS script and logs whether the gateway job was loaded at that moment.
make_npm_box() {   # <home> <fts-mode: clean|dirty>
  local home="$1" st="$1/.state" dir="$1/.stubs" pfx="$1/sup"
  mkdir -p "$home/.openclaw" "$home/Library/LaunchAgents" "$pfx/lib/node_modules/openclaw/dist" "$st" "$dir"
  cp "$STUBS"/* "$dir"/
  # Absolute agent paths, as real configs carry: under the state dir, under HOME, and outside both.
  printf '{"agents":{"defaults":{"workspace":"%s/clawd"},"entries":{"main":{"workspace":"%s/.openclaw/workspaces/main","agentDir":"%s/.openclaw/agents/main/agent"},"ext":{"workspace":"/opt/ext-ws"}}},"gateway":{"port":18789}}\n' "$home" "$home" "$home" > "$home/.openclaw/openclaw.json"
  mkdir -p "$home/.openclaw/state"; python3 -I -c 'import sqlite3,sys
c=sqlite3.connect(sys.argv[1]); c.execute("pragma journal_mode=wal"); c.execute("create table t(x)"); c.executemany("insert into t values(?)",[(i,) for i in range(50)]); c.commit(); c.close()' "$home/.openclaw/state/openclaw.sqlite"
  printf '{"name":"openclaw","version":"%s"}\n' "$OLD_V" > "$pfx/lib/node_modules/openclaw/package.json"
  : > "$pfx/lib/node_modules/openclaw/dist/index.js"; printf 'const MAX_STORES = 200;\n' > "$pfx/lib/node_modules/openclaw/dist/store-x.mjs"
  cat > "$home/Library/LaunchAgents/ai.openclaw.gateway.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>Label</key><string>ai.openclaw.gateway</string>
<key>ProgramArguments</key><array><string>node</string><string>$pfx/lib/node_modules/openclaw/dist/index.js</string><string>gateway</string></array></dict></plist>
EOF
  touch "$st/loaded"; echo 1 > "$st/health"; echo 500 > "$st/pid"; echo "$2" > "$st/fts"
  cat > "$dir/node" <<EOF
#!/bin/bash
case "\$*" in
  *FTS_REPAIR_SUMMARY*)
    echo "fts check_only=\${OC_FTS_CHECK_ONLY:-0} gateway_loaded=\$([ -f "$st/loaded" ] && echo yes || echo no)" >> "$st/calls"
    echo "FTS_REPAIR_RUNTIME node=v26.13.0 sqlite=3.54.0"
    if [ "\$(cat "$st/fts")" = "dirty" ]; then
      if [ "\${OC_FTS_CHECK_ONLY:-0}" = "1" ]; then echo "DIRTY /r/agents/main/agent/openclaw-agent.sqlite findings=1"; echo "FTS_REPAIR_SUMMARY total=1 clean=0 fixed=0 skipped=1 unchecked=0 fail=0"
      else echo "FIXED /r/agents/main/agent/openclaw-agent.sqlite tables=t_fts"; echo "FTS_REPAIR_SUMMARY total=1 clean=0 fixed=1 skipped=0 unchecked=0 fail=0"; fi
    else echo "CLEAN /r/agents/main/agent/openclaw-agent.sqlite"; echo "FTS_REPAIR_SUMMARY total=1 clean=1 fixed=0 skipped=0 unchecked=0 fail=0"; fi
    exit 0 ;;
esac
exit 0
EOF
  cat > "$dir/launchctl" <<EOF
#!/bin/bash
case "\$1" in
  print) [ -f "$st/loaded" ] || exit 1; echo "	pid = \$(cat "$st/pid")"; exit 0 ;;
  bootout) rm -f "$st/loaded"; echo 0 > "$st/health"; exit 0 ;;
  bootstrap) touch "$st/loaded"; echo \$((\$(cat "$st/pid") + 1)) > "$st/pid"; echo 1 > "$st/health"; exit 0 ;;
esac
exit 0
EOF
  cat > "$dir/npm" <<EOF
#!/bin/bash
[ "\${1:-}" = "install" ] && { P=""; V=""; prev=""; for a in "\$@"; do case "\$a" in openclaw@*) V="\${a#openclaw@}";; esac; [ "\$prev" = "--prefix" ] && P="\$a"; prev="\$a"; done
  printf '{"name":"openclaw","version":"%s"}\n' "\$V" > "\$P/lib/node_modules/openclaw/package.json"; printf 'const MAX_STORES = 200;\n' > "\$P/lib/node_modules/openclaw/dist/store-x.mjs"; }
exit 0
EOF
  cat > "$dir/openclaw" <<EOF
#!/bin/bash
case "\${1:-} \${2:-}" in
  "config schema") echo '{"properties":{"agents":{"additionalProperties":false,"properties":{"defaults":{},"entries":{}}},"skills":{"properties":{"workshop":{"additionalProperties":false,"properties":{"autonomous":{"properties":{"mode":{"enum":["off","auto"]}}}}}}}}}' ;;
  "config validate") echo '{"ok":true,"valid":true}' ;;
  "doctor --fix")
    if [ "\${OPENCLAW_UPDATE_IN_PROGRESS:-}" = "1" ]; then
      echo "rehearsal state=\$OPENCLAW_STATE_DIR home=\$HOME gateway_loaded=\$([ -f "$st/loaded" ] && echo yes || echo no) clone_has_config=\$([ -f "\$OPENCLAW_STATE_DIR/openclaw.json" ] && echo yes || echo no)" >> "$st/calls"
      echo "rehearsal-paths live_refs=\$(grep -c "\"$home/clawd\|\"$home/.openclaw/" "\$OPENCLAW_STATE_DIR/openclaw.json") ext_refs=\$(grep -c '/opt/ext-ws' "\$OPENCLAW_STATE_DIR/openclaw.json") clone_refs=\$(grep -c "\$OPENCLAW_STATE_DIR/agents/main/agent" "\$OPENCLAW_STATE_DIR/openclaw.json")" >> "$st/calls"
      echo "rehearsal-db rows=\$(python3 -I -c 'import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute("select count(*) from t").fetchone()[0])' "\$OPENCLAW_STATE_DIR/state/openclaw.sqlite" 2>&1) snap_left=\$(ls "\$OPENCLAW_STATE_DIR"/state/*.snap 2>/dev/null | wc -l | tr -d ' ')" >> "$st/calls"
      [ -f "$st/slow" ] && { echo "Database engines ..."; sleep 20; }
      [ -f "$st/writes" ] && for i in \$(seq 1 40); do mkdir -p "\$OPENCLAW_STATE_DIR"; echo fake-sign-in > "\$OPENCLAW_STATE_DIR/late"; sleep 0.5; done
    else echo "doctor live gateway_stopped=\$([ -f "$st/loaded" ] && echo no || echo yes)" >> "$st/calls"; fi
    echo "doctor: ok" ;;
esac
exit 0
EOF
  chmod +x "$dir"/*
}
run_npm() {
  local home="$1"; shift
  HOME="$home" PATH="$home/.stubs:/usr/bin:/bin:/usr/sbin:/sbin" HEALTH_FILE="$home/.state/health" \
    OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 OC_ATOMIC_STABILITY_SECONDS=1 OC_ATOMIC_BOOTOUT_TIMEOUT=5 OC_ATOMIC_HEALTH_TIMEOUT=5 OC_ATOMIC_SETTLE_SECONDS=1 \
    OC_ATOMIC_DOCTOR_TIMEOUT=60 bash "$ATOMIC" "$@" 2>&1
}
H4="$SB/h4"; make_npm_box "$H4" clean
OUT="$(run_npm "$H4" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3a clean box upgrades (rc=$RC)" '[ "$RC" -eq 0 ]'
[ "$RC" -eq 0 ] || echo "$OUT" | tail -25
ok_if "U3b the scan ran ONCE, read-only, while the gateway still served" \
  '[ "$(grep -c "^fts" "$H4/.state/calls")" = "1" ] && grep -q "^fts check_only=1 gateway_loaded=yes" "$H4/.state/calls"'
ok_if "U3c no FTS work happened inside the stopped window" '! grep -q "gateway_loaded=no" "$H4/.state/calls"'
ok_if "U3d every window phase logs its seconds since the stop" 'echo "$OUT" | grep -q "window     : before doctor --fix (+" && echo "$OUT" | grep -q "window     : doctor --fix finished (+"'
H5="$SB/h5"; make_npm_box "$H5" dirty
OUT="$(run_npm "$H5" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3e control: a dirty box still repairs INSIDE the window (scan check-only, then a repair with the gateway down) and upgrades (rc=$RC)" \
  '[ "$RC" -eq 0 ] && grep -q "^fts check_only=1 gateway_loaded=yes" "$H5/.state/calls" && grep -q "^fts check_only=0 gateway_loaded=no" "$H5/.state/calls"'
H6="$SB/h6"; make_npm_box "$H6" clean
OUT="$(OC_ATOMIC_FTS_PRESCAN=0 run_npm "$H6" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3f mutation: with the pre-scan switched off the scan is back inside the window - so U3c is caused by the pre-scan" \
  '[ "$RC" -eq 0 ] && grep -q "^fts check_only=0 gateway_loaded=no" "$H6/.state/calls"'

# U3 doctor rehearsal: the migration is proven affordable on a private clone while the old gateway serves.
ok_if "U3g doctor ran on a private clone of the state (not the live dir) BEFORE the stop, with the gateway serving" \
  'grep -q "^rehearsal state=.*\.rehearsal\..* gateway_loaded=yes clone_has_config=yes" "$H4/.state/calls" && ! grep -q "^rehearsal state=$H4/.openclaw " "$H4/.state/calls"'
ok_if "U3h the live doctor still ran once, with the gateway stopped, and the clone was removed" \
  '[ "$(grep -c "^doctor live gateway_stopped=yes" "$H4/.state/calls")" = "1" ] && ! ls -d "$H4/.openclaw.rehearsal."* >/dev/null 2>&1'
ok_if "U3k the rehearsal doctor saw NO live agent path (every workspace/agentDir moved into the clone; the path outside HOME went to a private empty dir) and the live config is untouched" \
  'grep -q "^rehearsal-paths live_refs=0 ext_refs=0 clone_refs=1$" "$H4/.state/calls" && grep -q "\"$H4/clawd\"" "$H4/.openclaw/openclaw.json" && grep -q "/opt/ext-ws" "$H4/.openclaw/openclaw.json"'
ok_if "U3l the clone's SQLite database is a consistent online-backup snapshot (50 rows read back, no leftover temp file)" \
  'grep -q "^rehearsal-db rows=50 snap_left=0$" "$H4/.state/calls"'
# A run killed during the rehearsal must not leave a full clone of the state (credentials included) beside the live directory.
H10="$SB/h10"; make_npm_box "$H10" clean; touch "$H10/.state/slow"
run_npm "$H10" --upgrade --target-version "$NEW_V" >/dev/null 2>&1 &
for _i in $(seq 1 40); do ls -d "$H10/.openclaw.rehearsal."* >/dev/null 2>&1 && break; sleep 0.5; done
ls -d "$H10/.openclaw.rehearsal."* >/dev/null 2>&1 && SAW_CLONE=1 || SAW_CLONE=0
pkill -TERM -f "oc-atomic-upgrade.sh --upgrade --target-version $NEW_V"; wait
ok_if "U3m the clone existed during the rehearsal and a killed run left none behind; the gateway is still serving" \
  '[ "$SAW_CLONE" = 1 ] && ! ls -d "$H10/.openclaw.rehearsal."* >/dev/null 2>&1 && [ -f "$H10/.state/loaded" ]'
# The same, with the signal sent to the upgrader alone while a doctor keeps writing: the clone (sign-ins included) is gone within
# seconds, not after the doctor's own time, and the doctor is not left behind to write it again. KILL cannot be caught by a
# shell; the bounded runner sees its caller is gone. Signal dispositions start at the default, as the login shell gives a top-level script.
for sig in TERM INT HUP PIPE KILL; do
  HS="$SB/sig-$sig"; make_npm_box "$HS" clean; touch "$HS/.state/writes"; mkdir -p "$HS/tmp" "$HS/.openclaw/credentials"; echo fake-sign-in > "$HS/.openclaw/credentials/oauth.json"
  HOME="$HS" TMPDIR="$HS/tmp" PATH="$HS/.stubs:/usr/bin:/bin:/usr/sbin:/sbin" HEALTH_FILE="$HS/.state/health" OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 \
    python3 -I -c 'import os, signal, sys
signal.signal(signal.SIGINT, signal.SIG_DFL); signal.signal(signal.SIGPIPE, signal.SIG_DFL); os.execvp(sys.argv[1], sys.argv[1:])' bash "$ATOMIC" --upgrade --target-version "$NEW_V" >/dev/null 2>&1 &
  UP=$!; SEEN_MODES=""
  for _i in $(seq 1 600); do
    for d in "$HS/.openclaw.rehearsal."*; do [ -d "$d" ] && SEEN_MODES="$SEEN_MODES $(stat -f %Lp "$d" 2>/dev/null)"; done
    ls "$HS/.openclaw.rehearsal."*/late >/dev/null 2>&1 && break; sleep 0.1
  done
  kill -"$sig" "$UP"; sleep 5
  ok_if "U3n $sig: the clone was the owner's alone each time it was looked at (modes:$(echo "$SEEN_MODES" | tr ' ' '\n' | sort -u | tr '\n' ' '))" \
    '[ -n "$SEEN_MODES" ] && ! echo "$SEEN_MODES" | tr " " "\n" | grep -v "^700$" | grep -q .'
  ok_if "U3o $sig: 5 s later the upgrader is gone, no clone and no doctor output is left, and the gateway is still serving" \
    '! kill -0 "$UP" 2>/dev/null && ! ls -d "$HS/.openclaw.rehearsal."* >/dev/null 2>&1 && ! ls "$HS/tmp"/oc-rehearsal* >/dev/null 2>&1 && [ -f "$HS/.state/loaded" ]'
  wait "$UP" 2>/dev/null
done
# Hard kill during the clone copy itself: no doctor is running yet and a shell cannot catch KILL. A stub cp stands in
# for a slow copy so the kill lands inside the copy loop; the clone (the sign-ins included) must still be removed.
HK="$SB/copykill"; make_npm_box "$HK" clean
cat > "$HK/.stubs/cp" <<'EOF'
#!/bin/bash
if [ "${1:-}" = "-cR" ]; then
  : > "$HOME/.state/copying"
  sleep 30
  exit 1
fi
exec /bin/cp "$@"
EOF
chmod +x "$HK/.stubs/cp"
HOME="$HK" PATH="$HK/.stubs:/usr/bin:/bin:/usr/sbin:/sbin" HEALTH_FILE="$HK/.state/health" OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 \
  python3 -I -c 'import os, signal, sys
signal.signal(signal.SIGINT, signal.SIG_DFL); signal.signal(signal.SIGPIPE, signal.SIG_DFL); os.execvp(sys.argv[1], sys.argv[1:])' bash "$ATOMIC" --upgrade --target-version "$NEW_V" >/dev/null 2>&1 &
UP=$!
for _i in $(seq 1 300); do [ -f "$HK/.state/copying" ] && break; sleep 0.1; done
SAW_COPY=0; ls -d "$HK/.openclaw.rehearsal."* >/dev/null 2>&1 && SAW_COPY=1
kill -KILL "$UP"; sleep 5
ok_if "U3r KILL during the clone copy: the clone existed while the copy ran and 5 s later it is gone" \
  '[ "$SAW_COPY" = 1 ] && ! ls -d "$HK/.openclaw.rehearsal."* >/dev/null 2>&1'
wait "$UP" 2>/dev/null
# The next run clears what an earlier one left, by the names this script gives; anything else beside the state folder is not its own.
H11="$SB/h11"; make_npm_box "$H11" clean; R="$H11/.openclaw.rehearsal"
mkdir -p "$R.aB3dE9/credentials" "$R.oc-atomic.Zz12ab/credentials" "$R.backup" "$R.oc-atomic.backup" "$R.MyDocs" "$H11/kept"
for old_clone in "$R.aB3dE9" "$R.oc-atomic.Zz12ab" "$R.backup" "$R.oc-atomic.backup" "$R.MyDocs"; do echo mine > "$old_clone/mine"; done
echo '{}' > "$R.aB3dE9/openclaw.json"; echo mine > "$H11/kept/mine"; echo mine > "$R.notes"; ln -s "$H11/kept" "$R.oc-atomic.Link00"
OUT="$(run_npm "$H11" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3p the next run removes a clone left by this version and by the one before it (rc=$RC)" '[ "$RC" -eq 0 ] && [ ! -e "$R.aB3dE9" ] && [ ! -e "$R.oc-atomic.Zz12ab" ]'
ok_if "U3q ...and leaves a person's own folder, file and link with a similar name (including a plain word and an old-style name with no config)" '[ -f "$R.backup/mine" ] && [ -f "$R.oc-atomic.backup/mine" ] && [ -f "$R.MyDocs/mine" ] && [ -f "$R.notes" ] && [ -L "$R.oc-atomic.Link00" ] && [ -f "$H11/kept/mine" ]'
H7="$SB/h7"; make_npm_box "$H7" clean; touch "$H7/.state/slow"
OUT="$(OC_ATOMIC_DOCTOR_REHEARSAL_SECONDS=2 run_npm "$H7" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3i a migration that does not fit the budget refuses (rc 78) BEFORE any stop: gateway still loaded and healthy, previous build back, live doctor never ran (rc=$RC)" \
  '[ "$RC" -eq 78 ] && [ -f "$H7/.state/loaded" ] && [ "$(cat "$H7/.state/health")" = 1 ] && [ "$(pkgv "$H7/sup/lib/node_modules/openclaw/package.json")" = "$OLD_V" ] && ! grep -q "^doctor live" "$H7/.state/calls"'
[ "$RC" -eq 78 ] || echo "$OUT" | tail -15
H8="$SB/h8"; make_npm_box "$H8" clean; touch "$H8/.state/slow"
OUT="$(OC_ATOMIC_DOCTOR_REHEARSAL=0 run_npm "$H8" --upgrade --target-version "$NEW_V")"; RC=$?
ok_if "U3j mutation: with the rehearsal off the same slow-state box goes into the window - so U3i is caused by the rehearsal (rc=$RC)" \
  '[ "$RC" -eq 0 ] && grep -q "^doctor live gateway_stopped=yes" "$H8/.state/calls" && ! grep -q "^rehearsal" "$H8/.state/calls"'

echo ""
echo "=== oc-atomic-layouts: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
