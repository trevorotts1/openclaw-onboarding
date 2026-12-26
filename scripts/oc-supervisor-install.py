#!/usr/bin/env python3
"""oc-supervisor-install.py -- which OpenClaw install does the SUPERVISOR launch?

CAN015. `openclaw` on PATH is whatever the shell finds first (nvm, brew, a
~/.npm-global shim). The gateway is launched by launchd / systemd with an
explicit `node <...>/node_modules/openclaw/dist/index.js`, and that tree can be
a different copy at a different version. An upgrade that measures or installs
through PATH can report "already at target" while the gateway keeps running the
old build (operator Mac, roll 20261019: gateway 2026.10.4, PATH copy 2026.10.5).
So the launched path is the only thing worth measuring.

Usage:  oc-supervisor-install.py <field>      (HOME is honoured; stdlib only)
        field: show | source | unit | node | entry | pkg_root | pkg_json |
               prefix | version | layout | container | root | mounts | user
exit:   0 resolved and the field is on stdout
        1 no launchd plist / systemd unit for OpenClaw on this box (caller may
          fall back to PATH -- there is no supervisor install to disagree with)
        2 a supervisor definition exists but does not resolve to an installed
          openclaw package (caller must NOT guess from PATH)
        3 (container) OC_ATOMIC_CONTAINER names no container on this host
        4 (container) several containers could be the box and none was named:
          a shared host must never be guessed (pass --container <name>)
       64 usage

Layouts (field `layout`):
  npm               an npm package under <prefix>/lib/node_modules/openclaw
  docker            a container whose persistent npm prefix is on a bind mount
                    (OC_ATOMIC_CONTAINER=<name> targets exactly one container;
                    its name need not contain "openclaw")
  release-launcher  the service runs OpenClaw's own release launcher
                    (<state>/git-install/openclaw-launcher.mjs); the package is
                    the release that <state>/git-install/openclaw points at

Resolution (launchd ProgramArguments / systemd ExecStart, same rule):
  node     the argument whose basename is node/nodejs
  entry    the argument that sits under .../node_modules/openclaw (exactly as
           the supervisor wrote it -- what the live process command line holds)
  pkg_root that .../node_modules/openclaw directory (a shim such as
           ~/.npm-global/bin/openclaw is followed with realpath)
  prefix   the npm prefix that owns it: <prefix>/lib/node_modules/openclaw
"""
import glob
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys

LABEL = "ai.openclaw.gateway"
PKG_RE = re.compile(r"^(.*/node_modules/openclaw)(?:/|$)")
FIELDS = ("source", "unit", "node", "entry", "pkg_root", "pkg_json", "prefix", "version",
          "layout", "container", "root", "mounts", "user")


def _docker_names(include_stopped=False):
    if not shutil.which("docker"):
        return []
    try:
        names = subprocess.run(["docker", "ps"] + (["-a"] if include_stopped else []) + ["--format", "{{.Names}}"],
                               capture_output=True, text=True, timeout=30).stdout.splitlines()
    except Exception:
        return []
    return sorted(n.strip() for n in names if n.strip())


def _docker_mounts(container):
    try:
        return json.loads(subprocess.run(
            ["docker", "inspect", "-f", "{{json .Mounts}}", container],
            capture_output=True, text=True, timeout=30).stdout or "[]")
    except Exception:
        return []


def _docker_gateway_container():
    """(name, rc): the one container this box is, or (None, rc).

    OC_ATOMIC_CONTAINER=<name> targets exactly that container (rc 3 if it is not
    there). Without it the candidates are the running containers whose name
    contains "openclaw" and whose bind mounts hold an npm prefix; more than one
    candidate is rc 4, never "the first": on a shared host that would be another
    client's box. Never prints secrets: only names and mount paths are read.
    """
    want = os.environ.get("OC_ATOMIC_CONTAINER", "").strip()
    if want:
        # a named box stays the target while it is stopped (the upgrade window)
        return (want, 0) if want in _docker_names(include_stopped=True) else (None, 3)
    cands = [n for n in _docker_names() if "openclaw" in n and _container_pkg(n)]
    if len(cands) > 1:
        return None, 4
    return (cands[0], 0) if cands else (None, 1)


def _container_pkg(container):
    """(pkg_root, npm_prefix) of the openclaw package on one of the container's bind mounts, else None."""
    for mnt in _docker_mounts(container):
        src = str(mnt.get("Source") or "")
        if not src or not os.path.isdir(src):
            continue
        # <mount>/.npm-global (a /data mount), <mount>/npm-global (the mount IS ~/.openclaw)
        for sub in (".npm-global", "npm-global", os.path.join(".openclaw", "npm-global"), os.path.join(".openclaw", ".npm-global")):
            cand = os.path.join(src, sub, "lib", "node_modules", "openclaw")
            if os.path.isfile(os.path.join(cand, "package.json")):
                return cand, cand.rsplit("/lib/node_modules/", 1)[0]
    return None


def _container_root(container):
    """Host path of the box's .openclaw state root (the folder holding openclaw.json), else ''."""
    for mnt in _docker_mounts(container):
        src, dst = str(mnt.get("Source") or ""), str(mnt.get("Destination") or "")
        for cand in ((src if os.path.basename(dst) == ".openclaw" else ""),
                     os.path.join(src, ".openclaw") if dst == "/data" else ""):
            if cand and os.path.isfile(os.path.join(cand, "openclaw.json")):
                return cand
    return ""


def _docker_compose_command(container):
    """The container's own sh -c command text (the compose `command:`), else ''."""
    try:
        raw = subprocess.run(["docker", "inspect", "-f", "{{json .Config.Cmd}}", container],
                             capture_output=True, text=True, timeout=30, errors="replace")
    except Exception:
        return ""
    try:
        cmd = json.loads(raw.stdout)
    except Exception:
        return ""
    return " ".join(str(x) for x in cmd if isinstance(x, str))


def supervisor_argv(home):
    """(source, definition path, argv) of the first OpenClaw supervisor found, else None."""
    plist = os.path.join(home, "Library", "LaunchAgents", LABEL + ".plist")
    if os.path.isfile(plist):
        try:
            with open(plist, "rb") as f:
                argv = plistlib.load(f).get("ProgramArguments") or []
        except Exception:
            argv = []
        return "launchd", plist, [str(a) for a in argv]
    # ponytail: unit-name glob openclaw*.service; add `systemctl show -p ExecStart` if units get odd names
    for pat in (os.path.join(home, ".config/systemd/user/openclaw*.service"),
                "/etc/systemd/system/openclaw*.service",
                "/lib/systemd/system/openclaw*.service",
                "/usr/lib/systemd/system/openclaw*.service"):
        for unit in sorted(glob.glob(pat)):
            try:
                text = open(unit, errors="replace").read()
            except OSError:
                continue
            m = re.search(r"^\s*ExecStart\s*=\s*(.+)$", text, re.M)
            if m:
                cmd = m.group(1).strip().lstrip("-@+!:").replace("%h", home)
                try:
                    return "systemd", unit, shlex.split(cmd)
                except ValueError:
                    return "systemd", unit, []
    return None


def resolve(home):
    # An explicit container target wins over any definition found on the host: the caller named the box.
    sup = None if os.environ.get("OC_ATOMIC_CONTAINER", "").strip() else supervisor_argv(home)
    container = None
    argv = []
    if sup is None:
        # Docker-on-host box: the compose command (`exec node server.mjs`) is the
        # supervisor definition; the installed binary lives on the bind-mounted
        # persistent prefix. Entry resolution follows the same node/entry/pkg rule.
        container, crc = _docker_gateway_container()
        if container is None:
            return None, crc
        cmd = _docker_compose_command(container)
        argv = shlex.split(cmd) if cmd else []
        out = {"source": "docker", "unit": "container:%s" % container, "node": "", "entry": "", "pkg_root": "",
               "pkg_json": "", "prefix": "", "version": "", "layout": "docker", "container": container, "root": _container_root(container), "mounts": "", "user": ""}
        out["mounts"] = ";".join("%s>%s" % (m.get("Source"), m.get("Destination")) for m in _docker_mounts(container)
                                 if m.get("Source") and m.get("Destination"))
        try:
            out["user"] = subprocess.run(["docker", "inspect", "-f", "{{.Config.User}}", container],
                                         capture_output=True, text=True, timeout=30).stdout.strip()
        except Exception:
            pass
        # The compose command runs a wrapper (`node server.mjs`), not the openclaw
        # package directly. The bind-mounted prefix is the source of truth.
        found = _container_pkg(container)
        if found:
            pkg_root, npm_dir = found
            out["pkg_root"], out["prefix"] = pkg_root, npm_dir
            out["pkg_json"] = os.path.join(pkg_root, "package.json")
            # the prefix's OWN node first; the shebang of an npm shim is only a fallback
            nbin = os.path.join(npm_dir, "lib", "node_modules", "node", "bin", "node")
            if os.path.isfile(nbin):
                out["node"] = nbin
            else:
                npm = os.path.join(npm_dir, "bin", "npm")
                if os.path.isfile(npm):
                    try:
                        nb = open(npm, errors="replace").readline().strip().split(" ", 1)[-1]
                        out["node"] = nb if os.path.isabs(nb) else (shutil.which(nb) or "")
                    except Exception:
                        pass
        if not out["pkg_root"]:
            # Not bind-mounted: the binary really is in the image. Caller must know.
            return out, 2
        try:
            out["version"] = str(json.load(open(out["pkg_json"])).get("version") or "")
        except Exception:
            out["version"] = ""
        if not out["node"]:
            out["node"] = shutil.which("node") or ""
        return out, 0
    source, unit, argv = sup
    out = {"source": source, "unit": unit, "node": "", "entry": "", "pkg_root": "", "pkg_json": "", "prefix": "", "version": "", "layout": "npm",
           "container": "", "root": "", "mounts": "", "user": ""}
    for a in argv:
        # OpenClaw's own release launcher: the package is the release <git-install>/openclaw points at
        if os.path.basename(a) == "openclaw-launcher.mjs" and os.path.basename(os.path.dirname(a)) == "git-install":
            link = os.path.join(os.path.dirname(a), "openclaw")
            real = os.path.realpath(link)
            out["layout"] = "release-launcher"
            out["entry"] = a
            if os.path.isfile(os.path.join(real, "package.json")):
                out["pkg_root"] = real
            continue
        base = os.path.basename(a)
        if not out["node"] and base in ("node", "nodejs"):
            out["node"] = a if os.path.isabs(a) else (shutil.which(a) or "")
        if out["pkg_root"]:
            continue
        for cand in (a, os.path.realpath(a)):
            m = PKG_RE.match(cand)
            if m and os.path.isfile(os.path.join(m.group(1), "package.json")):
                out["entry"], out["pkg_root"] = a, m.group(1)
                break
    if not out["pkg_root"]:
        return out, 2
    if out["layout"] == "release-launcher":
        out["prefix"], out["pkg_json"] = "", os.path.join(out["pkg_root"], "package.json")
        try:
            out["version"] = str(json.load(open(out["pkg_json"])).get("version") or "")
        except Exception:
            out["version"] = ""
        return out, 0
    nm = os.path.dirname(out["pkg_root"])            # .../node_modules
    up = os.path.dirname(nm)
    out["prefix"] = os.path.dirname(up) if os.path.basename(up) == "lib" else up
    out["pkg_json"] = os.path.join(out["pkg_root"], "package.json")
    try:
        out["version"] = str(json.load(open(out["pkg_json"])).get("version") or "")
    except Exception:
        out["version"] = ""
    return out, 0


def main(argv):
    if len(argv) != 2 or (argv[1] != "show" and argv[1] not in FIELDS):
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 64
    info, rc = resolve(os.path.expanduser("~"))
    if rc != 0:
        return rc
    if argv[1] == "show":
        for k in FIELDS:
            print("%s=%s" % (k, info[k]))
    else:
        print(info[argv[1]])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
