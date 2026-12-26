"""The video lane (U17): one FFmpeg clip per slide, the join, and the delivery record.

The lane follows RUN/CONTRACT.md. A run that asks for the video lane gets:

    clip/slide-NNN  -> clips/slide-NNN.mp4        one FFmpeg clip per slide, many at once (cores minus 2, at least 1)
    join/deck       -> delivery/deck-WEBINAR.mp4  the joined video, only after the last clip lands
    upload/video    -> delivery/video-upload.json the delivery record for 02 R52

Every clip and the join are heavy jobs (`heavy="clip"`), so the runner's safe-width guard counts them
through its heavy permits (U39). The fan-out of the clips is the machine's own: one clip per core,
leaving 2 cores free, never fewer than 1 (03 section 2). Cores are read at run time with the repo's
own hardware reader; no number is typed here.

The join wraps the department's existing webinar renderer: the per-slide filter comes from
webinar_ffmpeg.py (beside PRES/scripts/build_webinar_video.py), the size gate and the media-library
upload come from build_webinar_video.py. The joined video is written to delivery/deck-WEBINAR.mp4,
its timing track to clips/video-timing.json, and the upload record to delivery/video-upload.json.
VSL page building reads those three through vsl_builder.py, so the video sales letter finds the
video and its real slide timings in the new run folder.

R61: no model id, limit or price is typed here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

try:
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed  # type: ignore

from presentation_job import hardware_budget  # noqa: E402
import build_webinar_video as bwv  # noqa: E402
import webinar_ffmpeg as wf  # noqa: E402
from runner.run_folder import save as _save_file  # noqa: E402

AFTER = ("plan/outline",)
VIDEO_LANE = "video"

JOIN_NAME = "join/deck"
JOIN_FILE = "delivery/" + bwv.WEBINAR_FILENAME_TEMPLATE.format(deck_slug="deck")
UPLOAD_NAME = "upload/video"
UPLOAD_FILE = "delivery/video-upload.json"
UPLOAD_INTENT = "delivery/.video-upload-intent.json"   # which video bytes were last sent to the library
TIMING_FILE = "clips/video-timing.json"
LENGTH_TOLERANCE_SEC = 2.0  # R53: the video's length equals the voice length within 2 seconds


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """The video lane's units, or none when the run does not ask for video."""
    if VIDEO_LANE not in {str(lane) for lane in (asked or ())}:
        return []
    outline = _read_json(Path(run_dir) / "plan" / "outline.json")
    numbers = _slide_numbers(outline)
    if not numbers:
        raise RuntimeError("the plan outline is not ready yet, so the video list cannot be built")
    out: List[Unit] = []
    clip_names: List[str] = []
    voice_names: List[str] = []
    for number in numbers:
        clip_name = "clip/slide-%03d" % number
        voice_name = "voice/slide-%03d" % number
        clip_names.append(clip_name)
        voice_names.append(voice_name)
        out.append(Unit(
            clip_name, VIDEO_LANE, "local", "clips/slide-%03d.mp4" % number, _clip_work(number),
            needs=("picture/slide-%03d" % number, "picture_check/slide-%03d" % number,
                   "script/slide-%03d" % number, voice_name),
            heavy="clip", at_once=clip_slots))
    out.append(Unit(JOIN_NAME, VIDEO_LANE, "local", JOIN_FILE, _join_work(numbers),
                    needs=tuple(clip_names) + tuple(voice_names), heavy="clip"))
    out.append(Unit(UPLOAD_NAME, VIDEO_LANE, "local", UPLOAD_FILE, _upload_work,
                    needs=(JOIN_NAME,)))
    return out


def clip_slots() -> int:
    """How many FFmpeg clips may run at once: one per core, leaving 2 cores free, never fewer than 1."""
    return max(1, _cores() - 2)


def _cores() -> int:
    """The machine's core count, read through the repo's own hardware reader at run time."""
    try:
        snap = hardware_budget.cached_snapshot() or {}
    except Exception:  # noqa: BLE001 -- a reading that cannot be taken falls back to the standard library
        snap = {}
    cores = snap.get("cores") if isinstance(snap, Mapping) else None
    if not isinstance(cores, int) or isinstance(cores, bool) or cores < 1:
        cores = os.cpu_count() or 1
    return int(cores)


def _slide_numbers(outline: Any) -> List[int]:
    """The planned slide numbers, in order, from the pinned plan outline."""
    if not isinstance(outline, Mapping):
        return []
    slides = outline.get("slides")
    numbers: List[int] = []
    if isinstance(slides, list):
        for index, item in enumerate(slides, start=1):
            if isinstance(item, Mapping):
                raw = item.get("slide", item.get("slide_number", item.get("ordinal")))
                number = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else index
            else:
                number = index
            if number not in numbers:
                numbers.append(number)
    if not numbers:
        count = outline.get("slide_count")
        if isinstance(count, int) and not isinstance(count, bool) and count > 0:
            numbers = list(range(1, count + 1))
    return sorted(numbers)


# --------------------------------------------------------------------------------------------------
# clip/slide-NNN: one FFmpeg Ken Burns clip sized to the spoken length of the slide
# --------------------------------------------------------------------------------------------------

def _clip_work(number: int):
    def work(given):
        given.alive()
        picture = given.inputs.get("picture/slide-%03d" % number)
        voice = given.inputs.get("voice/slide-%03d" % number)
        script = given.inputs.get("script/slide-%03d" % number)
        if not picture or not voice or not _file_ok(picture) or not _file_ok(voice):
            _fail("The picture or the voice for slide %d is not ready yet. I will try again." % number)
        if not script or not _file_ok(script):
            _fail("The spoken words for slide %d are not ready yet. I will try again." % number)
        try:
            duration = _audio_duration(given.run_program, voice)
        except Exception as exc:  # noqa: BLE001 -- a reading that failed is a try that failed
            _fail("I could not read the length of the voice for slide %d. I will try again." % number,
                  detail="%s: %s" % (type(exc).__name__, str(exc)[:300]))
        if duration <= 0:
            _fail("The voice for slide %d has no length yet. I will try again." % number,
                  detail="duration=%.3f" % duration)
        part = given.new_part()
        saved = False
        try:
            fade = wf.FADE_DEFAULT
            filt = wf.build_clip_filter(duration, wf.FPS_DEFAULT, "kenburns")
            vf = ("%s,fade=t=in:st=0:d=%s,fade=t=out:st=%.3f:d=%s"
                  % (filt, fade, max(0.0, duration - fade), fade))
            result = given.run_program([
                "ffmpeg", "-y", "-v", "error", "-i", str(picture), "-vf", vf,
                "-c:v", "libx264", "-preset", wf.PRESET_DEFAULT, "-crf", str(wf.CRF_DEFAULT),
                "-pix_fmt", "yuv420p", "-t", "%.3f" % duration, str(part)])
            code = getattr(result, "returncode", result)
            if code != 0:
                _fail("I could not make the video clip for slide %d. I will try again." % number,
                      detail="ffmpeg exit %s: %s" % (code, _tail(result)))
            if not _file_ok(part):
                _fail("The video clip for slide %d came back empty. I will make it again." % number)
            done = given.save(part)
            saved = True
            return done
        finally:
            if not saved:
                _discard(part)

    return work


# --------------------------------------------------------------------------------------------------
# join/deck: one continuous video from the clips and their spoken audio
# --------------------------------------------------------------------------------------------------

def _join_work(numbers):
    def work(given):
        given.alive()
        clips: List[Path] = []
        audios: List[Path] = []
        for number in numbers:
            clip = given.inputs.get("clip/slide-%03d" % number)
            audio = given.inputs.get("voice/slide-%03d" % number)
            if not clip or not audio or not _file_ok(Path(clip)) or not _file_ok(Path(audio)):
                _fail("The video pieces for slide %d are not all ready yet. I will try again." % number)
            clips.append(Path(clip))
            audios.append(Path(audio))
        durations: List[float] = []
        try:
            for audio in audios:
                given.alive()
                duration = _audio_duration(given.run_program, audio)
                if duration <= 0:
                    raise ValueError("the voice length is not positive")
                durations.append(duration)
        except Exception as exc:  # noqa: BLE001
            _fail("I could not read the length of the voice recordings. I will try again.",
                  detail="%s: %s" % (type(exc).__name__, str(exc)[:300]))
        total_voice = sum(durations)
        part = given.new_part()
        saved = False
        try:
            result = given.run_program(_join_argv(clips, audios, part))
            code = getattr(result, "returncode", result)
            if code != 0:
                _fail("I could not join the video clips into one video. I will try again.",
                      detail="ffmpeg exit %s: %s" % (code, _tail(result)))
            if not _file_ok(part):
                _fail("The joined video came back empty. I will make it again.")
            try:
                probe = _probe_with(given.run_program, part)
            except Exception as exc:  # noqa: BLE001
                _fail("The joined video could not be read. I will make it again.", detail=str(exc)[:300])
            if not probe.get("has_video") or not probe.get("has_audio"):
                _fail("The joined video is missing its picture or its sound. I will make it again.")
            try:
                bwv.gate_size(probe, part)
            except bwv.WebinarBuildError as exc:
                _fail("The video came out too large to deliver. I will make it again.",
                      detail=str(exc)[:300])
            if probe.get("width") != wf.OUT_W or probe.get("height") != wf.OUT_H:
                _fail("The video came out at the wrong shape. I will make it again.",
                      detail="%sx%s" % (probe.get("width"), probe.get("height")))
            if abs(float(probe.get("duration") or 0) - total_voice) > LENGTH_TOLERANCE_SEC:
                _fail("The joined video is not the same length as the voice. I will make it again.",
                      detail="video %.3fs, voice %.3fs" % (float(probe.get("duration") or 0), total_voice))
            decode = given.run_program(_decode_argv(part))
            if getattr(decode, "returncode", decode) != 0:
                _fail("The joined video does not play. I will make it again.", detail=_tail(decode))
            _write_timing(given, numbers, durations, total_voice)
            done = given.save(part)
            saved = True
            return done
        finally:
            if not saved:
                _discard(part)

    return work


def _join_argv(clips: List[Path], audios: List[Path], out: Path) -> List[str]:
    """FFmpeg command: the clips joined in order, the spoken audio joined in order, muxed together."""
    n = len(clips)
    inputs: List[str] = []
    for clip in clips:
        inputs += ["-i", str(clip)]
    for audio in audios:
        inputs += ["-i", str(audio)]
    video_in = "".join("[%d:v]" % i for i in range(n))
    audio_in = "".join("[%d:a]" % (n + j) for j in range(n))
    graph = ("%sconcat=n=%d:v=1:a=0[vout];%sconcat=n=%d:v=0:a=1[aout]"
             % (video_in, n, audio_in, n))
    return [
        "ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", wf.PRESET_DEFAULT, "-crf", str(wf.CRF_DEFAULT),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", wf.AUDIO_BITRATE_DEFAULT,
        "-shortest", "-movflags", "+faststart", str(out)]


def _write_timing(given, numbers: List[int], durations: List[float], total_voice: float) -> None:
    """Write the real per-slide timing track the VSL page reads (same shape as webinar_timing.json)."""
    entries = []
    cursor = 0.0
    for number, duration in zip(numbers, durations):
        entries.append({"slide": number, "audio_start": round(cursor, 3),
                        "audio_end": round(cursor + duration, 3), "duration": round(duration, 3)})
        cursor += duration
    doc = {
        "deck_slug": _deck_slug(given.run_dir),
        "total_audio_sec": round(total_voice, 3),
        "n_slides": len(numbers),
        "timing": entries,
    }
    target = Path(given.run_dir) / TIMING_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    part = given.new_part()
    try:
        part.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        os.replace(part, target)
    finally:
        _discard(part)


# --------------------------------------------------------------------------------------------------
# upload/video: the delivery record (02 R52) and the media-library upload when connected
# --------------------------------------------------------------------------------------------------

def _upload_work(given):
    given.alive()
    root = Path(given.run_dir)
    source = given.inputs.get(JOIN_NAME)
    video = Path(source) if source else root / JOIN_FILE
    if not _file_ok(video):
        _fail("The video is not ready to send yet. I will try again.")
    receipt: Dict[str, Any] = {
        "lane": VIDEO_LANE,
        "files": [{"what": "Video", "file": JOIN_FILE, "bytes": video.stat().st_size}],
        "sent": [],
        "notes": [],
    }
    slug = _deck_slug(root)
    if not _media_connected():
        receipt["notes"].append("No media library is connected, so your video stays in your delivery folder.")
        return given.save(_json_text(receipt))
    name = bwv.WEBINAR_FILENAME_TEMPLATE.format(deck_slug=slug)
    try:
        mark = _sha256_of(video)
    except OSError as exc:
        _fail("I could not read the video to send it. I will try again.", detail=str(exc)[:300])
    intent = _read_json(root / UPLOAD_INTENT)
    record: Mapping[str, Any] = {}
    if intent.get("name") == name and intent.get("sha") == mark:
        # This very video was sent before and its answer was lost: look in the library before sending again.
        file_id, url = _library_video(name, video.stat().st_size)
        if file_id and url:
            record = {"ghl_media_id": file_id, "ghl_url": url}
    if not record:
        _save_file(root, UPLOAD_INTENT, _json_text({"name": name, "sha": mark}))
        try:
            record = bwv.upload_webinar(video, root, slug)
        except Exception as exc:  # noqa: BLE001 -- a failed upload is a failed try the ladder handles
            _fail("I could not put your video in your media library. I will try again.",
                  detail="%s: %s" % (type(exc).__name__, str(exc)[:300]))
    record = record if isinstance(record, Mapping) else {}
    url = str(record.get("ghl_url") or record.get("url") or "").strip()
    file_id = str(record.get("ghl_media_id") or record.get("fileId") or "").strip()
    if not url or not file_id:
        _fail("The media library did not confirm your video arrived. I will try again.",
              detail="the upload gave back no media id and link")
    receipt["sent"].append({"to": "media_library", "t": _now_iso(), "id": file_id})
    receipt["ghl_url"] = url
    receipt["ghl_media_id"] = file_id
    receipt["deck_slug"] = slug
    receipt["notes"].append("Your video is in your media library.")
    return given.save(_json_text(receipt))


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _library_video(name: str, size: int) -> Tuple[str, str]:
    """(file id, link) of a video already in the media library under this exact name and size, or ("", "")."""
    try:
        import ghl_media
        location_id = ghl_media.resolve_location_id()
        pit = ghl_media.resolve_location_pit()
        listing = ghl_media.list_media(location_id, pit, media_type="file", query=name, limit=25)
    except Exception:  # noqa: BLE001 -- a read that fails, or no token, leaves the upload as it was
        return "", ""
    for entry in listing.get("data") or []:
        if not isinstance(entry, Mapping) or str(entry.get("name") or "").strip() != name:
            continue
        listed_size = next((entry[key] for key in ("size", "fileSize", "sizeBytes")
                            if isinstance(entry.get(key), int) and not isinstance(entry.get(key), bool)), None)
        if listed_size is not None and listed_size != size:
            continue
        file_id = str(entry.get("fileId") or entry.get("_id") or entry.get("id") or "").strip()
        url = str(entry.get("url") or entry.get("fileUrl") or "").strip()
        if file_id and url:
            return file_id, url
    return "", ""


def _media_connected() -> bool:
    """True when a Convert and Flow token and location are on this box (never prints either value)."""
    try:
        import importlib
        ghl_media = importlib.import_module("ghl_media")
        return bool(ghl_media.resolve_location_pit() and ghl_media.resolve_location_id())
    except Exception:  # noqa: BLE001 -- no token module or no token: the file stays in delivery
        return False


# --------------------------------------------------------------------------------------------------
# R53 done rule for the video deliverable (the bundle step calls verify)
# --------------------------------------------------------------------------------------------------

def verify(run_dir, asked=None):
    """Check the video against its R53 done rule: plays, length matches the voice, picture size as asked."""
    root = Path(run_dir)
    lanes = tuple(_asked(root) if asked is None else asked)
    if VIDEO_LANE not in lanes:
        return []
    final = root / JOIN_FILE
    if not final.is_file() or final.stat().st_size == 0:
        return [_problem("the video is missing")]
    try:
        info = probe_video(final)
    except Exception:  # noqa: BLE001
        return [_problem("the video cannot be read")]
    if not info.get("has_video") or not info.get("has_audio"):
        return [_problem("the video has no picture or no sound")]
    play_problem = decode_problem(final)
    if play_problem:
        return [_problem(play_problem)]
    if info.get("width") != wf.OUT_W or info.get("height") != wf.OUT_H:
        return [_problem("the video came out at the wrong shape")]
    timing = _read_json(root / TIMING_FILE)
    total = timing.get("total_audio_sec")
    if not isinstance(total, (int, float)) or isinstance(total, bool) or total <= 0:
        return [_problem("the video's voice length is not recorded")]
    if abs(float(info.get("duration") or 0) - float(total)) > LENGTH_TOLERANCE_SEC:
        return [_problem("the video does not match the length of the voice")]
    return []


def _problem(reason: str) -> Dict[str, str]:
    return {"lane": VIDEO_LANE, "unit": JOIN_NAME, "reason": reason}


def probe_video(path) -> Dict[str, Any]:
    """Read the output's streams and size with ffprobe."""
    proc = subprocess.run(_probe_argv(path), capture_output=True, text=True)
    if proc.returncode != 0:
        raise ValueError("ffprobe exit %s: %s" % (proc.returncode, (proc.stderr or "").strip()[-200:]))
    return _parse_probe(proc.stdout or "")


def decode_problem(path) -> Optional[str]:
    """None when the video decodes cleanly, else a plain problem line."""
    proc = subprocess.run(_decode_argv(path), capture_output=True, text=True)
    if proc.returncode != 0 or (proc.stderr or "").strip():
        return "the video does not play"
    return None


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

def _probe_argv(path) -> List[str]:
    return ["ffprobe", "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate",
            "-show_entries", "format=duration,size", "-of", "json", str(path)]


def _decode_argv(path) -> List[str]:
    return ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"]


def _probe_with(run_program, path: Path) -> Dict[str, Any]:
    result = run_program(_probe_argv(path))
    code = getattr(result, "returncode", result)
    if code != 0:
        raise ValueError("ffprobe exit %s: %s" % (code, _tail(result)))
    return _parse_probe(getattr(result, "stdout", "") or "")


def _parse_probe(stdout: str) -> Dict[str, Any]:
    try:
        data = json.loads(stdout or "{}")
    except ValueError as exc:
        raise ValueError("the video tool gave back no answer") from exc
    if not isinstance(data, dict):
        raise ValueError("the video tool gave back an unknown answer")
    streams = data.get("streams") if isinstance(data.get("streams"), list) else []
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    video = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)
    return {
        "duration": _number(fmt.get("duration")),
        "size_bytes": int(_number(fmt.get("size"))),
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "has_video": video is not None,
        "has_audio": audio is not None,
        "video_codec": video.get("codec_name") if video else None,
        "audio_codec": audio.get("codec_name") if audio else None,
    }


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _audio_duration(run_program, path: Path) -> float:
    result = run_program([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    if getattr(result, "returncode", result) != 0:
        raise ValueError("ffprobe exit %s: %s" % (getattr(result, "returncode", result), _tail(result)))
    raw = (getattr(result, "stdout", "") or "").strip()
    return float(raw)


def _tail(result: Any) -> str:
    text = ((getattr(result, "stdout", "") or "") + "\n" + (getattr(result, "stderr", "") or "")).strip()
    return text[-500:]


def _file_ok(path: Any) -> bool:
    try:
        p = Path(path)
        return p.is_file() and p.stat().st_size > 0
    except (OSError, TypeError, ValueError):
        return False


def _discard(path: Any) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _json_text(doc: Any) -> str:
    return json.dumps(doc, indent=1) + "\n"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _asked(root: Path) -> Tuple[str, ...]:
    asked = _read_json(root / "RUN.json").get("asked") or ()
    return tuple(str(x) for x in asked)


def _deck_slug(run_dir) -> str:
    """The run's deck slug, read the same way the pages lane reads it."""
    root = Path(run_dir)
    intake = _read_json(root / "plan" / "intake.json")
    run = _read_json(root / "RUN.json")
    raw = intake.get("deck_slug") or run.get("run") or root.name
    slug = re.sub(r"[^a-z0-9]+", "-", str(raw).lower()).strip("-")
    return slug or "presentation"


def _fail(reason: str, detail: str = "", **fields: Any):
    raise UnitFailed(Failed(reason, detail=detail, **fields))
