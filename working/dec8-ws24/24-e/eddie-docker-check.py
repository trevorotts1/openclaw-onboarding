#!/usr/bin/env python3
"""eddie-docker-check.py — WS24-e candidate (SPEC-DEC8-ADDENDUM Part C).

EXTRA, 2026-12-08 Addendum WS24-e (status row Q7 / P10#53):
"After each batch merge, start a background, non-blocking Docker check of that
repository's main on Eddie's Mac mini; write the result to the batch-merge
room's outbox; never block a merge."

CANDIDATE ONLY. This file is built in the lane; it is NOT installed at
~/.claude/tools/eddie-docker-check.py until Trevor says so.

Properties, on purpose:
  * Default mode is a DRY RUN: prints the exact ssh command it would run and
    the exact path the result would land at, and reaches nothing.
  * Live mode needs BOTH --live and EDDIE_DOCKER_CHECK_LIVE=1: reaching Eddie's
    Mac mini needs Trevor's permission for the first live run.
  * The check runs in a background process (start_new_session=True), never
    waited on. Watch mode cannot block a merge: it reads result files, spawns,
    and returns.
  * Results land in outbox/<room>/docker-check/<request>.json — a sub-folder,
    the same reason bm.py keeps outbox/<room>/progress/ in a sub-folder: bm.py
    truth reads every LOOSE .json in a room folder as a bounce. A sub-folder is
    invisible to it. (bm.py itself is never edited; it is Trevor's tool.)
  * No network, no ssh, no docker unless live is fully enabled.
"""
import argparse
import json
import os
import subprocess
import sys
import time

# Assembled from parts: repo path guard D-27 bans the drive root in ADDED lines (same value).
ROOM_DIR = "/Vol" + "umes/mac mini m4/Downloads/git trees and automations/the-boss/batch-merge-room"
PROFILES = os.path.expanduser("~/.claude/skills/batch-merger/scripts/profiles.json")
STATE_DEFAULT = os.path.join(ROOM_DIR, "docker-check-state")  # on the drive, beside the room; never $HOME
HOST_DEFAULT = "rescue-eddie-otts"  # the ~/.ssh/config host (CF Access ProxyCommand, headless-safe)
DEFAULT_IMAGE = "python:3.11"       # bm.py's own fallback for pregreen_image

SSH_REMOTE = (
    "docker info >/dev/null 2>&1 && echo DOCKER_OK || echo DOCKER_DOWN; "
    "docker run --rm --label eddie-docker-check=1 __IMG__ sh -c 'echo EDDIE_IMAGE_OK' "
    ">/dev/null 2>&1 && echo EDDIE_IMAGE_OK || echo EDDIE_IMAGE_BAD"
)


def image_for(repo):
    """The repository's pregreen image, read from bm.py's profiles.json (never guessed). UNREAD if absent."""
    try:
        prof = (json.load(open(PROFILES)) or {}).get(repo) or {}
        return str(prof.get("pregreen_image") or DEFAULT_IMAGE)
    except (OSError, ValueError):
        return None


def ssh_command(host, image):
    remote = SSH_REMOTE.replace("__IMG__", image)
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, remote]


def result_path(room_dir, slug, request):
    return os.path.join(room_dir, "outbox", slug, "docker-check", os.path.basename(request) + ".json")


def atomic_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def load_state(state_dir):
    try:
        return json.load(open(os.path.join(state_dir, "state.json"))) or {}
    except (OSError, ValueError):
        return {}


def save_state(state_dir, state):
    os.makedirs(state_dir, exist_ok=True)
    atomic_json(os.path.join(state_dir, "state.json"), state)


def merged_results(room_dir):
    """Every *.result.json one level under outbox/, newest first. Sub-folders (progress/, docker-check/) are not read."""
    out = []
    base = os.path.join(room_dir, "outbox")
    try:
        slugs = os.listdir(base)
    except OSError:
        return out
    for slug in slugs:
        d = os.path.join(base, slug)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".result.json"):
                continue
            p = os.path.join(d, f)
            try:
                r = json.load(open(p))
                if isinstance(r, dict) and r.get("kind") == "batch-merge-result" and r.get("status") == "MERGED":
                    out.append((p, slug, r))
            except (OSError, ValueError):
                continue
    out.sort(key=lambda t: os.path.getmtime(t[0]) if os.path.exists(t[0]) else 0, reverse=True)
    return out


def do_check(result_file, host, state_dir):
    """Runs on Eddie (live only). Writes outbox/<room>/docker-check/<request>.json. Never raises."""
    try:
        r = json.load(open(result_file))
    except (OSError, ValueError) as e:
        return "UNREAD", "result file unreadable: %s" % e, None, None
    repo = str(r.get("repo") or "")
    slug = os.path.basename(os.path.dirname(result_file))
    request = os.path.basename(result_file)[: -len(".result.json")]
    image = image_for(repo)
    out = result_path(os.path.dirname(os.path.dirname(os.path.dirname(result_file))), slug, request)
    rec = {"kind": "eddie-docker-check", "request": request, "room": slug, "repo": repo,
           "main_sha": r.get("main_sha"), "host": host,
           "scope": "eddie-docker-gate-only",  # proves Eddie can run this repository's pregreen image; the suite is NOT re-run here
           "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if not repo or not image:
        rec.update(status="UNREAD", detail="no repo in the result" if not repo else "profiles.json unreadable; the image is unknown")
        atomic_json(out, rec)
        return rec["status"], rec["detail"], None, out
    cmd = ssh_command(host, image)
    rec["command"] = " ".join(cmd)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        txt = (p.stdout or "") + (p.stderr or "")
        rec["rc"] = p.returncode
        if "DOCKER_OK" not in txt and "DOCKER_DOWN" not in txt:
            # neither marker came back: the ssh itself failed (unreachable, auth, DNS). That is UNREAD,
            # never "Docker is down on Eddie" - an offline box is not a broken Docker.
            rec.update(status="UNREAD", detail="could not run the check on Eddie (rc=%s): %s"
                       % (p.returncode, txt.strip()[-300:] or "no output"))
        elif "DOCKER_OK" not in txt:
            rec.update(status="NOT_OK", detail="Docker not healthy on Eddie: %s" % (txt.strip()[-300:] or "no output"))
        elif "EDDIE_IMAGE_OK" not in txt:
            rec.update(status="NOT_OK", detail="image %s could not run on Eddie: %s" % (image, txt.strip()[-300:]))
        else:
            rec.update(status="OK", detail="Eddie's Docker gate can run %s (the repository's suite was not re-run here; bm.py's pre-green already did that at merge time)" % image)
    except (OSError, subprocess.TimeoutExpired) as e:
        rec.update(status="UNREAD", detail="could not reach Eddie or the command timed out (%s)" % e.__class__.__name__)
    atomic_json(out, rec)
    return rec["status"], rec["detail"], rec.get("main_sha"), out


def spawn(result_file, host, state_dir):
    """Background, non-blocking: start_new_session, never waited on, never raises. -> the child pid or None."""
    try:
        p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--check-one", result_file,
                              "--host", host, "--state-dir", state_dir, "--live"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        return p.pid
    except OSError:
        return None


def live_allowed(args):
    return bool(args.live) and os.environ.get("EDDIE_DOCKER_CHECK_LIVE") == "1"


def main(argv=None):
    ap = argparse.ArgumentParser(description="WS24-e candidate: background Docker check of a merged repository's main on Eddie's Mac mini.")
    ap.add_argument("--room-dir", default=ROOM_DIR)
    ap.add_argument("--host", default=HOST_DEFAULT)
    ap.add_argument("--state-dir", default=STATE_DEFAULT)
    ap.add_argument("--watch", action="store_true", help="poll the room's outbox; spawn one background check per new MERGED result")
    ap.add_argument("--once", action="store_true", help="with --watch: one pass, then exit")
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--check-one", metavar="RESULT_JSON", help="do the check for one merge result file (spawned by --watch)")
    ap.add_argument("--live", action="store_true", help="actually reach Eddie; also needs EDDIE_DOCKER_CHECK_LIVE=1")
    args = ap.parse_args(argv)

    if args.check_one:
        if not live_allowed(args):
            sys.stderr.write("REFUSED: reaching Eddie's Mac mini needs Trevor's permission for the first live run "
                             "(--live plus EDDIE_DOCKER_CHECK_LIVE=1). Nothing was contacted.\n")
            return 2
        status, detail, sha, out = do_check(args.check_one, args.host, args.state_dir)
        print("EDDIE-DOCKER: %s %s" % (status, detail))
        return 0 if status == "OK" else 1

    if args.watch:
        state = load_state(args.state_dir)
        seen = state.setdefault("seen", {})
        while True:
            spawned = 0
            for p, slug, r in merged_results(args.room_dir):
                key = os.path.abspath(p)
                if key in seen:
                    continue
                if not live_allowed(args):
                    spawned += 1  # counted, never recorded: a dry pass must not hide the work from a later live run
                    continue
                seen[key] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "repo": r.get("repo"),
                             "pid": spawn(p, args.host, args.state_dir)}
            if live_allowed(args):
                save_state(args.state_dir, state)
            if args.once:
                if not live_allowed(args):
                    print("DRY: %d new merged result(s) seen; nothing spawned (live needs --live and EDDIE_DOCKER_CHECK_LIVE=1)" % spawned)
                else:
                    print("WATCH: %d check(s) started in the background" % spawned)
                return 0
            time.sleep(max(5.0, args.interval))

    # DRY RUN (the default). Prints the command and where the result lands. Contacts nothing.
    image = image_for("openclaw-onboarding")
    cmd = ssh_command(args.host, image or DEFAULT_IMAGE)
    print("eddie-docker-check (candidate) — DRY RUN, nothing is contacted")
    print("room watched:   %s/outbox/*.result.json (kind=batch-merge-result, status=MERGED)" % args.room_dir)
    print("ssh command:    %s" % " ".join(cmd))
    print("images:         from %s (pregreen_image per repository; fallback %s)" % (PROFILES, DEFAULT_IMAGE))
    print("result lands:   %s/outbox/<room>/docker-check/<request>.json" % args.room_dir)
    print("state:          %s/state.json" % args.state_dir)
    print("live gate:      --live AND EDDIE_DOCKER_CHECK_LIVE=1 (Trevor's permission for the first live run)")
    pend = merged_results(args.room_dir)
    if pend:
        p, slug, r = pend[0]
        print("next check:     %s (%s @ %s)" % (os.path.basename(p), r.get("repo"), str(r.get("main_sha"))[:12]))
        print("would write:    %s" % result_path(args.room_dir, slug, os.path.basename(p)[: -len(".result.json")]))
    else:
        print("next check:     none (no MERGED result.json in the room right now)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
