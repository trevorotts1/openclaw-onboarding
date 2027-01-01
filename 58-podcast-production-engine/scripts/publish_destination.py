#!/usr/bin/env python3
# =============================================================================
# 58-PODCAST-PRODUCTION-ENGINE :: PUBLISH DESTINATION (F41)
# -----------------------------------------------------------------------------
# Proves which show channel an episode is about to publish to, BEFORE Step 15
# runs, and records that proof in the job's folder. It never publishes and never
# calls Podbean or any network service.
#
# How the channel is proved. Step 15 (podbean_publish.sh --mode ... --show-name
# ...) resolves the channel by mode through podcast_channel.py AFTER loading the
# box secrets env. This script resolves the same mode-selected channel from the
# same env and compares every channel value the job carries for that show:
#   - the mode-selected env channel (PODBEAN_PODCAST_ID for personal mode,
#     PODBEAN_PODCAST_ID_<SHOW_SLUG> for interview mode);
#   - the env channel for the row's show name when it differs from the selected
#     show name (the payload show_name wins, as in the driver's Step 15 command);
#   - the channel recorded on the intake payload (podcast_id). It is never used
#     for routing; a value that disagrees with the mode-selected channel means
#     two different channel values were found for this show.
#
# Status in destination.json:
#   ok         one channel value was found for this show
#   missing    no mode-selected channel was found (bad mode, missing show name
#              for interview mode, or the mode's env var is unset)
#   ambiguous  two or more different channel values were found for this show
#
# destination.json is written to the job's folder,
# ${PODCAST_ENGINE_STATE_DIR:-$HOME/.openclaw/podcast-engine/state}/jobs/<id>/
# with: status, channel_id, show_name, client_label, episode_title, cover_path,
# checked_at. channel_id is empty unless status is ok.
#
# Stdout is one line. Exit 0 when the status is ok; exit 4 when it is missing or
# ambiguous (the driver holds that one job); exit 1 when the job or its database
# cannot be read (nothing is written).
#
# USAGE:
#   python3 publish_destination.py --job-id <id> [--db-path <path>] [--state-dir <path>]
#
# PYTHON: 3.10+ (imports sibling podcast_state.py, like the step driver).
# =============================================================================
"""Resolve and record an episode's publish destination; never publishes."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import podcast_channel  # noqa: E402

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_HELD = 4

STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_AMBIGUOUS = "ambiguous"

DESTINATION_FILE = "destination.json"


class DestinationError(RuntimeError):
    """The job or its database could not be read; no destination was written."""


def _default_state_dir() -> Path:
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return Path(os.path.expanduser(env))
    return Path.home() / ".openclaw" / "podcast-engine" / "state"


def _secrets_env_path() -> Path:
    env = os.environ.get("SECRETS_ENV")
    if env:
        return Path(os.path.expanduser(env))
    if os.path.isdir("/data/.openclaw"):
        return Path("/data/.openclaw/secrets/.env")
    return Path.home() / ".openclaw" / "secrets" / ".env"


def _environment(mode: str, show_names) -> dict:
    """Return the environment Step 15 resolves the channel from.

    podbean_publish.sh sources the box secrets env before it calls
    podcast_channel.py, so values in that file win over the process env.
    Only the PODBEAN_PODCAST_ID channel variables are read.
    """
    env = dict(os.environ)
    keys = {podcast_channel.DEFAULT_CHANNEL_ENV}
    for name in show_names:
        if name:
            try:
                keys.add(podcast_channel.channel_env_key(mode, name))
            except podcast_channel.ChannelError:
                pass
    try:
        lines = _secrets_env_path().read_text(
            encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return env
    # shortcut: KEY=VALUE lines only (optional leading export, one pair of
    # quotes); upgrade to a shell resolver if a box interpolates this file.
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or key not in keys:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key] = value
    return env


def _load_job(ps, db_path: str, job_id: str):
    if not os.path.isfile(db_path):
        raise DestinationError("job database not found: %s" % db_path)
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if row is None:
            raise DestinationError("no such job_id: %s" % job_id)
        prow = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    payload = {}
    if prow is not None and prow[0]:
        try:
            data = json.loads(prow[0])
            if isinstance(data, dict):
                payload = data
        except (ValueError, TypeError):
            payload = {}
    return dict(row), payload


def _cover_path(job_dir: Path) -> str:
    # shortcut: cover_path from the Step 10 cover receipt or the Step 14 job
    # file in the job folder; extend if another artifact becomes canonical.
    for name in ("cover-receipt.json", "job.json"):
        try:
            data = json.loads((job_dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("cover_path"):
            return str(data["cover_path"])
    return ""


def _resolve(row: dict, payload: dict, job_dir: Path) -> dict:
    mode = str(row.get("mode") or "").strip()
    payload_show = str(payload.get("show_name") or "").strip()
    row_show = str(row.get("show_name") or "").strip()
    show_name = payload_show or row_show
    env = _environment(mode, (show_name, row_show))

    status = STATUS_MISSING
    channel_id = ""
    try:
        channel, _env_key = podcast_channel.resolve_channel(mode, show_name, env=env)
    except podcast_channel.ChannelError:
        channel = ""
    if channel:
        candidates = [channel]
        if row_show and row_show != show_name:
            try:
                other, _ = podcast_channel.resolve_channel(mode, row_show, env=env)
            except podcast_channel.ChannelError:
                other = ""
            if other:
                candidates.append(other)
        payload_channel = str(payload.get("podcast_id") or "").strip()
        if payload_channel:
            candidates.append(payload_channel)
        distinct = list(dict.fromkeys(candidates))
        if len(distinct) == 1:
            status, channel_id = STATUS_OK, distinct[0]
        else:
            status = STATUS_AMBIGUOUS

    return {
        "status": status,
        "channel_id": channel_id,
        "show_name": show_name,
        "client_label": str(row.get("client_id") or ""),
        "episode_title": str(row.get("episode_title") or ""),
        "cover_path": _cover_path(job_dir),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _write_record(job_dir: Path, record: dict) -> None:
    job_dir.mkdir(parents=True, exist_ok=True)
    tmp = job_dir / ("%s.%d.tmp" % (DESTINATION_FILE, os.getpid()))
    tmp.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, job_dir / DESTINATION_FILE)


def _report(record: dict) -> int:
    title = record["episode_title"]
    show = record["show_name"]
    if record["status"] == STATUS_OK:
        print("Publishing %s to %s, channel %s" % (title, show, record["channel_id"]))
        return EXIT_OK
    print("Holding %s to %s: publish destination %s" % (title, show, record["status"]))
    return EXIT_HELD


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="publish_destination.py",
        description="Resolve the show channel an episode would publish to and "
                    "write destination.json in the job's folder. Never publishes.",
    )
    parser.add_argument("--job-id", required=True, help="podcast job identifier")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument("--state-dir", default=None,
                        help="override PODCAST_ENGINE_STATE_DIR (job folder parent)")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        import podcast_state as ps
    except Exception:  # noqa: BLE001
        sys.stderr.write(
            "error: podcast_state.py could not be imported (Python 3.10+ build)\n")
        return EXIT_ERROR
    db_path = ps.resolve_db_path(args.db_path)
    state_dir = (Path(os.path.expanduser(args.state_dir))
                 if args.state_dir else _default_state_dir())
    job_dir = state_dir / "jobs" / args.job_id
    try:
        row, payload = _load_job(ps, db_path, args.job_id)
        record = _resolve(row, payload, job_dir)
        _write_record(job_dir, record)
    except DestinationError as exc:
        sys.stderr.write("error: %s\n" % exc)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - fail closed, no destination written
        sys.stderr.write("error: %s\n" % exc)
        return EXIT_ERROR
    return _report(record)


if __name__ == "__main__":
    raise SystemExit(main())
