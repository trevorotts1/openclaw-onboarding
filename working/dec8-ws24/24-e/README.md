# eddie-docker-check — WS24-e candidate

Status row Q7 / audit P10#53: "Run a background, non-blocking Docker check of main on Eddie after each merge." Built by the Dec 8 build (Addendum Part C, WS24-e). **This is a candidate. Nothing is installed and Eddie's Mac mini has not been contacted.**

## File

- Candidate: `eddie-docker-check.py` (this folder)
- Would install to: `~/.claude/tools/eddie-docker-check.py`
- Install is a separate step, done by the main session on Trevor's word, announced in the same message (Part D line 21).

## What it does

Watches `the-boss/batch-merge-room/outbox/<room>/*.result.json`. For each new file with `kind=batch-merge-result` and `status=MERGED`, it starts **one background process** (new session, never waited on) that asks Eddie, over the existing `ssh rescue-eddie-otts` host (Cloudflare Access `ProxyCommand`, headless-safe):

```
docker info
docker run --rm --label eddie-docker-check=1 <pregreen_image> sh -c 'echo IMAGE_OK'
```

`<pregreen_image>` is read from `~/.claude/skills/batch-merger/scripts/profiles.json` for that repository — the same image `bm.py`'s own Docker pre-green uses. Fallback `python:3.11` (bm.py's fallback).

The result is written to

```
the-boss/batch-merge-room/outbox/<room>/docker-check/<request>.json
```

A sub-folder on purpose: `bm.py truth` reads every **loose** `.json` in a room folder as a bounce; `outbox/<room>/progress/` avoids it the same way. `bm.py` is never edited.

Statuses are honest: `OK`, `NOT_OK` (Docker down or the image could not run, with the tail of the output), `UNREAD` (could not reach Eddie, timed out, unreadable result, unknown image). No check can report `OK` without both `DOCKER_OK` and `IMAGE_OK` observed.

## Why it can never block a merge

- It reads merge results **after** they are written; it has no part in `bm.py`.
- The check is a detached child process; the watcher does not wait on it and has no return path into any merge decision.
- A failure writes one `NOT_OK` line into the room's outbox and nothing else.

## Live gate (Trevor's permission)

Two switches, both required:

1. `--live` on the command line, and
2. `EDDIE_DOCKER_CHECK_LIVE=1` in the environment.

Without both, `--check-one` exits 2 with `REFUSED ... Trevor's permission ... Nothing was contacted`, and `--watch` counts new merges without spawning. A dry pass records nothing in the state file, so a later live run still sees every merge it skipped.

## Dry proof

```
python3 -I lanes/WS24/proof/test-eddie-docker-check.py
```

Prints `PASS`/`FAIL` per property and a final `PROOF PASS|FAIL`. It uses a stand-in `ssh` (first on `PATH`) so nothing leaves the Mac; writes only under `lanes/WS24/tmp/proof`.

## Run shapes

```
# default = dry run: prints the ssh command and where the result lands, contacts nothing
python3 -I ~/.claude/tools/eddie-docker-check.py

# the watcher (launchd, every minute), dry
python3 -I ~/.claude/tools/eddie-docker-check.py --watch --once

# the watcher, live (after Trevor's permission)
EDDIE_DOCKER_CHECK_LIVE=1 python3 -I ~/.claude/tools/eddie-docker-check.py --watch
```

## Known limits (recorded, not hidden)

- The check proves Docker answers on Eddie and the repository's pregreen image runs. It does **not** run the repository's test suite on main; that is `bm.py`'s pre-green at merge time. If Trevor wants the suite too, the command is one line longer (`pregreen_commands` fed over the same ssh) — not built here, because nothing asked for it.
- `ssh` is resolved from `PATH`; the launchd job must carry `/usr/bin:/bin` (it will, it is the system ssh).
- The watch loop has no built-in log rotation; it writes one small JSON per merge.
