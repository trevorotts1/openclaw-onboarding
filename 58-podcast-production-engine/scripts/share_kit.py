#!/usr/bin/env python3
"""Share kit builder for the Podcast Production Engine (Skill 58), feature F37.

For one finished episode (podcast_jobs.status = complete) it makes:

  - share-square.jpg  1080x1080 square image from the episode cover
  - share-story.jpg   1080x1920 tall story image from the episode cover
  - one caption to copy with the public episode link

The two images are uploaded through the engine media upload path
(caf/media_upload) and every returned public URL is HEAD-verified. Their links
and the caption are written to the Convert and Flow contact fields
contact.podcast_share_square, contact.podcast_share_story and
contact.podcast_share_caption through the same field-layer path the Step 16
link-back uses: one credential resolution, CafRestDataPlane, value hygiene and
byte-for-byte read-back. The link-back trigger field
(contact.podcast_survey_episode_url) is never touched here.

The kit holds the public listening link only (podbean_permalink). No private
invitation link or progress link is selected, built or written. The engine
never messages a guest; Convert and Flow sends the kit. A 30-second clip is
not built here; it is parked for Phase Two (SPEC section 9).

USAGE:
  share_kit.py --job-id <id> [--db-path PATH] [--state-dir PATH]
               [--work-dir PATH] [--json]

EXIT CODES:
  0 ok, 1 error, 2 credential not resolved, 3 location mismatch,
  4 share fields missing, 5 rate limited.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

# Same field-layer and media-upload modules the Step 16 link-back and the
# Step 14 media store use, so the share fields follow one engine path.
from caf.field_layer import constants as field_constants  # noqa: E402
from caf.field_layer.field_map import _index_by_key, _lookup  # noqa: E402
from caf.field_layer.resolver import resolve_credentials  # noqa: E402
from caf.field_layer.state import GhlState  # noqa: E402
from caf.field_layer.transport import (  # noqa: E402
    CafRestDataPlane,
    DataPlaneError,
    RateLimited as FieldRateLimited,
)
from caf.field_layer.writer import (  # noqa: E402
    ValueHygieneError,
    _hygiene,
    _hygiene_url,
    verify_read_back,
)
from caf.media_upload import upload_media as media_upload  # noqa: E402

SHARE_SQUARE_KEY = "contact.podcast_share_square"
SHARE_STORY_KEY = "contact.podcast_share_story"
SHARE_CAPTION_KEY = "contact.podcast_share_caption"
SHARE_FIELD_KEYS = (SHARE_SQUARE_KEY, SHARE_STORY_KEY, SHARE_CAPTION_KEY)

SQUARE_SIDE = 1080
STORY_WIDTH = 1080
STORY_HEIGHT = 1920
MAX_COVER_BYTES = 25 * 1024 * 1024

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CREDENTIAL = 2
EXIT_ISOLATION = 3
EXIT_FIELDS_MISSING = 4
EXIT_RATE_LIMITED = 5

# Only the columns the kit needs. No invitation, progress or token field is
# selected, so a private link can never reach the kit.
JOB_COLUMNS = (
    "job_id",
    "status",
    "location_id",
    "contact_id",
    "episode_title",
    "podbean_permalink",
    "cover_image_url",
    "submitter_first_name",
    "submitter_last_name",
)

_URL_IN_TEXT = re.compile(r"https?://\S+")


class ShareKitError(Exception):
    """A fail-closed share kit refusal or failure."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# ---------------------------------------------------------------------------
# Job state (read-only; podcast_state.py stays the sole writer)
# ---------------------------------------------------------------------------

def _resolve_db_path(explicit: str | None) -> str:
    try:
        import podcast_state
    except Exception as exc:  # noqa: BLE001
        raise ShareKitError("podcast_state.py is missing from the build: %s" % exc)
    return podcast_state.resolve_db_path(explicit)


def _load_job(db_path: str, job_id: str) -> dict:
    if not os.path.isfile(db_path):
        raise ShareKitError("job database not found: " + db_path)
    uri = Path(os.path.abspath(db_path)).as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise ShareKitError("could not open the job database: %s" % exc)
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT " + ", ".join(JOB_COLUMNS) + " FROM podcast_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    except sqlite3.Error as exc:
        raise ShareKitError("could not read podcast_jobs: %s" % exc)
    finally:
        conn.close()
    if row is None:
        raise ShareKitError("no such job_id: " + job_id)
    return {column: row[column] for column in JOB_COLUMNS}


def _require_finished(row: dict) -> None:
    status = str(row.get("status") or "")
    if status != "complete":
        raise ShareKitError(
            "job %s has status %r; the share kit is made only from a finished "
            "episode (status complete)" % (row.get("job_id"), status)
        )
    missing = [
        name
        for name in ("episode_title", "podbean_permalink", "cover_image_url",
                     "location_id", "contact_id")
        if not str(row.get(name) or "").strip()
    ]
    if missing:
        raise ShareKitError(
            "job %s is missing finished episode fields: %s"
            % (row.get("job_id"), ", ".join(missing))
        )


def _bare_url(label: str, value) -> str:
    text = str(value or "").strip()
    if not text:
        raise ShareKitError(label + " is empty; the share kit cannot be built")
    return _hygiene_url(label, text)


# ---------------------------------------------------------------------------
# Field-layer link-back path (same modules as Step 16)
# ---------------------------------------------------------------------------

def _resolve_share_field_ids(dataplane) -> dict:
    """Resolve the three share field keys to their contact field ids."""
    index = _index_by_key(dataplane.list_custom_fields())
    field_ids = {}
    missing = []
    for key in SHARE_FIELD_KEYS:
        field_id = _lookup(index, key)
        if field_id:
            field_ids[key] = field_id
        else:
            missing.append(key)
    if missing:
        raise ShareKitError(
            "Convert and Flow custom fields are missing: %s. The fields come "
            "from the snapshot and are never created silently here."
            % ", ".join(missing),
            EXIT_FIELDS_MISSING,
        )
    return field_ids


def _write_share_fields(dataplane, contact_id: str, field_ids: dict,
                        values: dict) -> None:
    """One batch write, then byte-for-byte read-back with one retry.

    caf.field_layer.cli write-back is bound to the five Step 16 link-back keys
    and always rewrites the trigger field contact.podcast_survey_episode_url.
    The three share keys therefore use the same field-layer pieces: the same
    credential resolver, CafRestDataPlane, value hygiene and read-back, with
    the trigger field untouched.
    """
    payload = [{"id": field_ids[key], "value": values[key]} for key in SHARE_FIELD_KEYS]
    dataplane.write_custom_fields(contact_id, payload)
    ok, mismatched = verify_read_back(dataplane, contact_id, field_ids, values)
    if not ok:
        retry = [{"id": field_ids[key], "value": values[key]} for key in mismatched]
        dataplane.write_custom_fields(contact_id, retry)
        ok, mismatched = verify_read_back(dataplane, contact_id, field_ids, values)
    if not ok:
        raise ShareKitError(
            "share fields did not read back byte-for-byte: " + ", ".join(mismatched)
        )


# ---------------------------------------------------------------------------
# Cover download and image build (ffmpeg, same finalize style as the cover)
# ---------------------------------------------------------------------------

def _require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise ShareKitError(tool + " is not installed; the share images need ffmpeg")


def _run(argv: list, what: str) -> subprocess.CompletedProcess:
    result = subprocess.run(argv, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        detail = lines[-1] if lines else "exit %d" % result.returncode
        raise ShareKitError("%s failed: %s" % (what, detail))
    return result


def _probe_image(path: Path):
    result = _run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,pix_fmt", "-of", "json", str(path)],
        "ffprobe " + path.name,
    )
    try:
        parsed = json.loads(result.stdout or "{}")
    except ValueError:
        parsed = {}
    streams = parsed.get("streams") if isinstance(parsed, dict) else None
    if not streams:
        raise ShareKitError("ffprobe found no image stream in " + path.name)
    stream = streams[0]
    return (
        int(stream.get("width") or 0),
        int(stream.get("height") or 0),
        str(stream.get("pix_fmt") or ""),
    )


def _verify_image(path: Path, width: int, height: int) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise ShareKitError("share image was not written: " + path.name)
    got_width, got_height, pix_fmt = _probe_image(path)
    if (got_width, got_height) != (width, height):
        raise ShareKitError(
            "%s is %dx%d, expected %dx%d"
            % (path.name, got_width, got_height, width, height)
        )
    if not pix_fmt.startswith("yuvj"):
        raise ShareKitError(
            "%s is not a full-range JPEG (pix_fmt %s)" % (path.name, pix_fmt)
        )


def _download_cover(cover_url: str, work_dir: Path) -> Path:
    request = urllib.request.Request(
        cover_url, headers={"User-Agent": "podcast-share-kit/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = getattr(response, "status", 200)
            data = response.read(MAX_COVER_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise ShareKitError("cover download failed: %s" % exc)
    if status != 200:
        raise ShareKitError("cover download returned HTTP %d" % status)
    if len(data) > MAX_COVER_BYTES:
        raise ShareKitError("cover is larger than the %d byte bound" % MAX_COVER_BYTES)
    if data[:3] == b"\xff\xd8\xff":
        suffix = ".jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        suffix = ".png"
    else:
        raise ShareKitError("cover link did not return a JPEG or PNG image")
    cover_file = work_dir / ("share-cover-source" + suffix)
    cover_file.write_bytes(data)
    return cover_file


def _make_square(cover: Path, out: Path) -> None:
    vf = (
        "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,format=yuvj420p"
        % (SQUARE_SIDE, SQUARE_SIDE, SQUARE_SIDE, SQUARE_SIDE)
    )
    _run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(cover), "-vf", vf,
         "-frames:v", "1", "-q:v", "2", str(out)],
        "square share image",
    )
    _verify_image(out, SQUARE_SIDE, SQUARE_SIDE)


def _make_story(cover: Path, out: Path) -> None:
    graph = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
        "boxblur=40:2,eq=brightness=-0.12[bg2];"
        "[fg]scale=%d:%d:flags=lanczos[fg2];"
        "[bg2][fg2]overlay=(W-w)/2:(H-h)/2,format=yuvj420p[out]"
        % (STORY_WIDTH, STORY_HEIGHT, STORY_WIDTH, STORY_HEIGHT,
           STORY_WIDTH, STORY_HEIGHT)
    )
    _run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(cover), "-filter_complex", graph,
         "-map", "[out]", "-frames:v", "1", "-q:v", "2", str(out)],
        "story share image",
    )
    _verify_image(out, STORY_WIDTH, STORY_HEIGHT)


# ---------------------------------------------------------------------------
# Caption and media upload
# ---------------------------------------------------------------------------

def _build_caption(title, public_link: str) -> str:
    return "%s\n\nListen: %s" % (str(title).strip(), public_link)


def _assert_public_link_only(text: str, public_link: str) -> None:
    """Fail closed if the caption carries any URL other than the public link."""
    for found in _URL_IN_TEXT.findall(text):
        if found != public_link:
            raise ShareKitError(
                "the share kit carries a link other than the public listening link"
            )


def _upload_share_image(path: Path, filename: str, parent_id, cred,
                        location_id: str) -> str:
    uploaded = media_upload.upload_file(
        str(path), filename, parent_id, cred, location_id, content_type="image/jpeg"
    )
    media_upload.verify_public_url(uploaded["url"], "image/")
    return str(uploaded["url"])


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def build_share_kit(args) -> dict:
    db_path = _resolve_db_path(args.db_path)
    state_dir = os.path.expanduser(args.state_dir or field_constants.default_state_dir())
    if args.work_dir:
        work_dir = Path(args.work_dir).expanduser()
    else:
        work_dir = Path(state_dir) / "jobs" / args.job_id

    row = _load_job(db_path, args.job_id)
    _require_finished(row)
    listen_url = _bare_url("podbean_permalink", row["podbean_permalink"])
    cover_url = _bare_url("cover_image_url", row["cover_image_url"])

    resolution = resolve_credentials(payload_location_id=row["location_id"])
    if resolution.payload_location_mismatch:
        raise ShareKitError(
            "isolation-violation: the job location_id does not match the account environment",
            EXIT_ISOLATION,
        )
    if not resolution.pit_found or not resolution.prefix_ok:
        raise ShareKitError(
            "credential-not-resolved: no Location Private Integration Token resolved",
            EXIT_CREDENTIAL,
        )
    pit = resolution.pit()
    dataplane = CafRestDataPlane(row["location_id"], pit)
    field_ids = _resolve_share_field_ids(dataplane)

    _require_ffmpeg()
    work_dir.mkdir(parents=True, exist_ok=True)
    cover_file = _download_cover(cover_url, work_dir)
    square_path = work_dir / "share-square.jpg"
    story_path = work_dir / "share-story.jpg"
    _make_square(cover_file, square_path)
    _make_story(cover_file, story_path)

    caption = _build_caption(row["episode_title"], listen_url)
    _assert_public_link_only(caption, listen_url)
    values = {SHARE_CAPTION_KEY: _hygiene(SHARE_CAPTION_KEY, caption)}

    # shortcut: a re-run re-uploads both images and rewrites the fields; add a
    # share-kit receipt in the job work dir when repeat runs over one job matter.
    cred = media_upload.Credential(
        present=True,
        value=pit,
        alias=resolution.pit_alias or "",
        store=resolution.pit_store or "",
        prefix_ok=resolution.prefix_ok,
        length=resolution.pit_length,
    )
    folders = media_upload.ensure_folders(
        cred, row["location_id"], state=GhlState(state_dir).load()
    )
    parent_id = media_upload._pick_parent(folders, media_upload.IMAGES_FOLDER)
    client_name = " ".join(
        part for part in (row.get("submitter_first_name"), row.get("submitter_last_name"))
        if part
    )
    stem = media_upload.sanitize_strict(client_name, row["episode_title"], "jpg")
    if stem.lower().endswith(".jpg"):
        stem = stem[:-4]
    square_url = _upload_share_image(
        square_path, stem + "_share_square.jpg", parent_id, cred, row["location_id"]
    )
    story_url = _upload_share_image(
        story_path, stem + "_share_story.jpg", parent_id, cred, row["location_id"]
    )
    values[SHARE_SQUARE_KEY] = _hygiene_url(SHARE_SQUARE_KEY, square_url)
    values[SHARE_STORY_KEY] = _hygiene_url(SHARE_STORY_KEY, story_url)

    _write_share_fields(dataplane, row["contact_id"], field_ids, values)

    return {
        "status": "ok",
        "job_id": row["job_id"],
        "public_link": listen_url,
        "caption": values[SHARE_CAPTION_KEY],
        "square": {"path": str(square_path), "url": values[SHARE_SQUARE_KEY]},
        "story": {"path": str(story_path), "url": values[SHARE_STORY_KEY]},
        "fields": list(SHARE_FIELD_KEYS),
        "read_back_pass": True,
    }


def _fail(message: str, exit_code: int, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"status": "error", "exit_code": exit_code, "error": message}))
    else:
        print("share_kit: " + message, file=sys.stderr)
    return exit_code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="share_kit.py",
        description="Build the share kit for one finished podcast episode and write its contact fields.",
    )
    parser.add_argument("--job-id", required=True, help="finished episode job id")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument(
        "--state-dir", default=None,
        help="per-client state directory (default PODCAST_ENGINE_STATE_DIR or ~/.openclaw/podcast-engine/state)",
    )
    parser.add_argument(
        "--work-dir", default=None,
        help="per-job local directory for the share images (default <state-dir>/jobs/<job-id>)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable JSON output")
    args = parser.parse_args(argv)

    try:
        summary = build_share_kit(args)
    except ShareKitError as exc:
        return _fail(str(exc), exc.exit_code, args.json)
    except (FieldRateLimited, media_upload.RateLimited) as exc:
        return _fail("rate-limited: %s" % exc, EXIT_RATE_LIMITED, args.json)
    except (ValueHygieneError, media_upload.MediaError, DataPlaneError) as exc:
        return _fail(str(exc), EXIT_ERROR, args.json)

    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print("share kit ready: job " + summary["job_id"])
        print("public link: " + summary["public_link"])
        print("square: " + summary["square"]["url"])
        print("story: " + summary["story"]["url"])
        print("caption:")
        print(summary["caption"])
        print("fields written and read back: " + ", ".join(summary["fields"]))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
