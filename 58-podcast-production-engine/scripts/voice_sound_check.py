#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest voice sample sound check (F25)
# -----------------------------------------------------------------------------
# F25: a bad recording makes a bad voice. Before a guest sample can count as
# ready, this script checks the sound and the spoken permission.
#
#   - the clip converts to mono WAV in memory with ffmpeg: the WAV bytes go to
#     stdout and stay in Python memory, so no converted file is ever written;
#   - fails with a plain reason when the clip has under the minimum usable
#     speech, is too quiet, is clipped, or is mostly silence;
#   - turns the speech into text with the transcription path the box already
#     installs (the onboarding installer writes ~/.openclaw/bin/oc-faster-whisper,
#     local faster-whisper model medium, plain text on stdout; the same command
#     the box openclaw.json tools.media.audio holds as its first model entry);
#   - fails when the text does not hold every part of the statement the guest
#     reads: the guest's first name, "I'm 18 or older", "I give [show name]
#     permission to use my recording to generate my voice for up to seven
#     episodes of this show";
#   - the plain text transcript cannot tell a second voice apart, so the
#     second_voice check is reported in checks_skipped;
#   - prints one JSON object: ok, seconds, transcript, checks_skipped, and on a
#     fail a reason and a guest_message;
#   - creates no voice model and calls no voice service. Refuses to run as root.
#
# The voice sample numbers (minimum usable speech, goal length, byte limit) are
# read from config/voice-rules.json, the single source named in SPEC section 3;
# this file holds no second copy of them.
#
# Usage:
#   python3 voice_sound_check.py --sample <path> --first-name <name> --show-name <name>
#
# Exit codes: 0 = ok, 1 = check failed (reason and guest_message in the JSON),
#             2 = usage or setup problem, 3 = refused (running as root).
# =============================================================================
"""Guest voice sample sound and spoken permission check (Skill 58, F25)."""

from __future__ import annotations

import argparse
import array
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_SETUP = 2
EXIT_REFUSED = 3

ENGINE_DIR = Path(__file__).resolve().parent.parent
VOICE_RULES_FILE = ENGINE_DIR / "config" / "voice-rules.json"

# In-memory audio analysis settings (signal thresholds, not timing-table rules).
TARGET_RATE = 16000          # 16 kHz mono 16-bit PCM WAV, the speech rate
FRAME_MS = 20                # analysis frame length
# Same noise floor verify_transcript_sync.py uses for silencedetect: speech
# sits well above -40 dBFS, so a frame at or above it carries speech.
SPEECH_FLOOR_DBFS = -40.0
# Mean level of the speech frames below this is too quiet for voice cloning.
QUIET_LEVEL_DBFS = -35.0
# A sample this close to 16-bit full scale is flat-topped. 0.1 percent of the
# samples hitting it is audible clipping; one stray plosive is not.
CLIP_LEVEL = 32767 - 8
CLIP_MIN_FRACTION = 0.001
# Speech filling less than half of the clip is "mostly silence".
MOSTLY_SILENCE_FRACTION = 0.5

FFMPEG_TIMEOUT_S = 120
TRANSCRIBE_TIMEOUT_S = 300   # same 300 s the box audio config allows the CLI

CHECKS_SKIPPED = ["second_voice"]


class SetupError(Exception):
    """A setup or tooling problem. Never the guest's fault."""


class SampleUnreadable(Exception):
    """The guest's file is not audio ffmpeg can decode; recording again fixes it."""


# ---------------------------------------------------------------------------
# Voice rules (config/voice-rules.json)
# ---------------------------------------------------------------------------

def load_sample_rules(path=VOICE_RULES_FILE):
    """Read the voice sample numbers from config/voice-rules.json, the single
    source named in SPEC section 3. Never a typed copy."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        rules = raw["podcast_engine"]["voice_rules"]
        goal = rules["voice_sample_goal_seconds"]
        return {
            "min_usable_seconds": float(rules["voice_sample_min_usable_seconds"]),
            "max_bytes": int(rules["voice_sample_max_bytes"]),
            "goal": (float(goal["min"]), float(goal["max"])),
        }
    except FileNotFoundError:
        raise SetupError("voice rules config is missing: %s" % path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SetupError("voice rules config cannot be read: %s" % exc)


def _goal_words(rules):
    goal = rules["goal"]
    return "%g to %g seconds" % (goal[0], goal[1])


# ---------------------------------------------------------------------------
# Audio: decode in memory with ffmpeg, then measure the mono WAV
# ---------------------------------------------------------------------------

def decode_mono_wav(sample_path):
    """ffmpeg decodes the clip to 16 kHz mono 16-bit WAV on stdout. The bytes
    never touch disk, so no converted file can be left behind."""
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", sample_path,
        "-vn", "-ac", "1", "-ar", str(TARGET_RATE),
        "-acodec", "pcm_s16le", "-f", "wav", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S)
    except FileNotFoundError:
        raise SetupError("ffmpeg is not installed")
    except subprocess.TimeoutExpired:
        raise SetupError("ffmpeg timed out decoding the sample")
    if proc.returncode != 0 or not proc.stdout:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        last = detail.splitlines()[-1] if detail else "no audio decoded"
        raise SampleUnreadable(last)
    return proc.stdout


def analyze_wav(wav_bytes):
    """Measure the mono 16-bit WAV: length, speech time, level and clipping."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError) as exc:
        raise SetupError("ffmpeg returned an unreadable WAV: %s" % exc)
    if channels != 1 or width != 2 or rate <= 0:
        raise SetupError("ffmpeg returned an unexpected WAV shape")
    if len(frames) % 2:
        raise SetupError("ffmpeg returned a truncated WAV")
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()

    total = len(samples)
    if total == 0:
        return {"seconds": 0.0, "usable_seconds": 0.0, "clip_fraction": 0.0,
                "overall_rms_db": float("-inf"), "speech_level_db": float("-inf")}

    frame_len = max(1, int(rate * FRAME_MS / 1000.0))
    total_energy = 0.0
    speech_energy = 0.0
    speech_samples = 0
    usable_seconds = 0.0
    clipped = 0
    i = 0
    while i < total:
        chunk = samples[i:i + frame_len]
        count = len(chunk)
        energy = 0.0
        for value in chunk:
            energy += value * value
            if value >= CLIP_LEVEL or value <= -CLIP_LEVEL:
                clipped += 1
        total_energy += energy
        rms = math.sqrt(energy / count)
        db = 20.0 * math.log10(rms / 32768.0) if rms > 0 else float("-inf")
        if db >= SPEECH_FLOOR_DBFS:
            usable_seconds += count / float(rate)
            speech_energy += energy
            speech_samples += count
        i += frame_len

    overall_rms_db = (20.0 * math.log10(math.sqrt(total_energy / total) / 32768.0)
                      if total_energy > 0 else float("-inf"))
    speech_level_db = (20.0 * math.log10(math.sqrt(speech_energy / speech_samples) / 32768.0)
                       if speech_samples > 0 else float("-inf"))
    return {
        "seconds": total / float(rate),
        "usable_seconds": usable_seconds,
        "clip_fraction": clipped / float(total),
        "overall_rms_db": overall_rms_db,
        "speech_level_db": speech_level_db,
    }


def sound_problem(stats, rules):
    """Return (reason, guest_message) for the first sound failure, else None."""
    goal = _goal_words(rules)
    if stats["seconds"] <= 0:
        return ("the recording is empty",
                "No audio was found in the recording. Please record the sample again.")
    if stats["clip_fraction"] >= CLIP_MIN_FRACTION:
        return ("the recording is clipped: %.1f%% of samples hit the top of the level scale"
                % (stats["clip_fraction"] * 100.0),
                "The recording is too loud and breaks up. Turn the volume down or move the phone back, then record again.")
    if stats["overall_rms_db"] < SPEECH_FLOOR_DBFS:
        return ("the recording is too quiet: overall level %.1f dBFS is below %.0f dBFS"
                % (stats["overall_rms_db"], SPEECH_FLOOR_DBFS),
                "Move your phone closer and try again.")
    if stats["usable_seconds"] <= 0:
        return ("the recording has no usable speech",
                "No speech was found in the recording. Check the microphone and record again.")
    if stats["speech_level_db"] < QUIET_LEVEL_DBFS:
        return ("the recording is too quiet: speech level %.1f dBFS is below %.0f dBFS"
                % (stats["speech_level_db"], QUIET_LEVEL_DBFS),
                "Move your phone closer and try again.")
    if stats["usable_seconds"] < rules["min_usable_seconds"]:
        return ("the recording has %.1f seconds of usable speech, under the %g second minimum"
                % (stats["usable_seconds"], rules["min_usable_seconds"]),
                "The recording is too short. Please read the statement again and keep speaking for about %s." % goal)
    if stats["usable_seconds"] < stats["seconds"] * MOSTLY_SILENCE_FRACTION:
        return ("the recording is mostly silence: %.1f of %.1f seconds have speech"
                % (stats["usable_seconds"], stats["seconds"]),
                "The recording is mostly silence. Please record again and keep speaking for about %s." % goal)
    return None


# ---------------------------------------------------------------------------
# Transcription: the box path the onboarding installer already writes
# ---------------------------------------------------------------------------

def _openclaw_config_paths():
    paths = []
    override = os.environ.get("OPENCLAW_CONFIG")
    if override:
        paths.append(Path(override))
    paths.append(Path.home() / ".openclaw" / "openclaw.json")
    paths.append(Path("/data/.openclaw/openclaw.json"))
    return paths


def resolve_transcriber():
    """Return the argv template for transcription, with {{MediaPath}} standing
    for the audio file. Order: the box openclaw.json tools.media.audio first
    cli entry, then the installed wrapper, then the wrapper on PATH."""
    for path in _openclaw_config_paths():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        audio = ((cfg.get("tools") or {}).get("media") or {}).get("audio") or {}
        for entry in audio.get("models") or []:
            if (isinstance(entry, dict) and entry.get("type") == "cli"
                    and entry.get("command")):
                args = entry.get("args") or ["{{MediaPath}}"]
                return [str(entry["command"])] + [str(a) for a in args]
    wrapper = Path.home() / ".openclaw" / "bin" / "oc-faster-whisper"
    if wrapper.is_file() and os.access(str(wrapper), os.X_OK):
        return [str(wrapper), "{{MediaPath}}"]
    found = shutil.which("oc-faster-whisper")
    if found:
        return [found, "{{MediaPath}}"]
    raise SetupError("no transcription command found (oc-faster-whisper is not installed)")


def transcribe(sample_path, argv_template):
    """Run the box transcriber on the sample path. Returns (text, error)."""
    argv = [a.replace("{{MediaPath}}", sample_path) for a in argv_template]
    if not any(sample_path in a for a in argv):
        argv.append(sample_path)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=TRANSCRIBE_TIMEOUT_S)
    except FileNotFoundError:
        raise SetupError("the transcription command is not runnable: %s" % argv[0])
    except subprocess.TimeoutExpired:
        return None, "the transcription timed out"
    if proc.returncode != 0:
        return None, "the transcription command failed (exit %d)" % proc.returncode
    return (proc.stdout or "").strip(), None


# ---------------------------------------------------------------------------
# Spoken permission text checks
# ---------------------------------------------------------------------------

def _normalize(text):
    text = (text or "").replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", text.lower()).strip()


def _phrase_pattern(phrase):
    """Whole-word phrase match (so a short first name cannot match inside a
    longer word), ignoring case and repeated spaces."""
    return r"(?<!\w)%s(?!\w)" % re.escape(re.sub(r"\s+", " ", phrase.lower()).strip())


_PERMISSION_RE = re.compile(r"(?<!\w)permission(?!\w)")
# Whisper sometimes writes the number as a word; both forms say 18 or older.
_AGE_RE = re.compile(r"(?<!\w)(?:i'?m|i am)\s+(?:18|eighteen)\s+or older(?!\w)")
# Every part of the statement the guest reads (SPEC section 3 and SOP 08):
# "I'm [first name]. I'm 18 or older. I give [show name] permission to use my
# recording to generate my voice for up to seven episodes of this show."
_GIVE_RE = re.compile(r"(?<!\w)i give(?!\w)")
_USE_RECORDING_RE = re.compile(r"(?<!\w)use my recording(?!\w)")
_GENERATE_VOICE_RE = re.compile(r"(?<!\w)generate my voice(?!\w)")
# Whisper may write seven as a word or a digit.
_EPISODE_SCOPE_RE = re.compile(r"(?<!\w)up to (?:seven|7) episodes?(?!\w)")
_OF_THIS_SHOW_RE = re.compile(r"(?<!\w)of this show(?!\w)")

_FULL_STATEMENT_HELP = "Please read the full statement shown on the page, word for word."


def text_problem(transcript, first_name, show_name):
    """Return (reason, guest_message) for the first missing spoken item, else None."""
    text = _normalize(transcript)
    if not text:
        return ("no speech was recognized in the recording",
                "We could not hear the words in your recording. Please record the statement again.")
    if not re.search(_phrase_pattern(first_name), text):
        return ("the guest's first name is missing from the recording",
                "We did not hear your first name. Please read the statement again and say your first name.")
    if not _AGE_RE.search(text):
        return ("the recording does not say I'm 18 or older",
                "We did not hear that you are 18 or older. Please read the statement again.")
    if not _PERMISSION_RE.search(text):
        return ("the recording does not say the word permission",
                "We did not hear the word permission. Please read the statement again.")
    show_pattern = _phrase_pattern(show_name)
    sentences = [s for s in re.split(r"[.!?]+", text) if _PERMISSION_RE.search(s)]
    sentence = next((s for s in sentences if re.search(show_pattern, s)), None)
    if sentence is None:
        return ("the spoken permission does not name the show, %s" % show_name,
                "We did not hear the show name in your permission. Please read the statement again and say the show name.")
    if not _GIVE_RE.search(sentence):
        return ("the permission sentence does not say I give",
                "We did not hear I give in your permission. " + _FULL_STATEMENT_HELP)
    if not _USE_RECORDING_RE.search(sentence):
        return ("the permission sentence does not say use my recording",
                "We did not hear that your recording may be used. " + _FULL_STATEMENT_HELP)
    if not _GENERATE_VOICE_RE.search(sentence):
        return ("the permission sentence does not say generate my voice",
                "We did not hear that your voice will be generated. " + _FULL_STATEMENT_HELP)
    if not _EPISODE_SCOPE_RE.search(sentence):
        return ("the permission sentence does not say up to seven episodes",
                "We did not hear up to seven episodes. " + _FULL_STATEMENT_HELP)
    if not _OF_THIS_SHOW_RE.search(sentence):
        return ("the permission sentence does not say of this show",
                "We did not hear of this show. " + _FULL_STATEMENT_HELP)
    return None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _running_as_root():
    getuid = getattr(os, "geteuid", None)
    return bool(getuid and getuid() == 0)


def _base_result():
    return {"ok": False, "seconds": 0.0, "transcript": "", "checks_skipped": list(CHECKS_SKIPPED)}


def _finish(payload, code):
    print(json.dumps(payload, ensure_ascii=False))
    return code


def _setup_failure(result, message):
    payload = dict(result)
    payload["ok"] = False
    payload["reason"] = message
    payload["guest_message"] = "Something went wrong on our side. Please try again in a moment."
    return _finish(payload, EXIT_SETUP)


def _failure(result, reason, guest_message):
    payload = dict(result)
    payload["ok"] = False
    payload["reason"] = reason
    payload["guest_message"] = guest_message
    return _finish(payload, EXIT_FAILED)


def main(argv=None):
    if _running_as_root():
        sys.stderr.write(
            "voice_sound_check: refusing to run as root (euid 0). "
            "Run as the box user that owns the job files.\n")
        return EXIT_REFUSED

    parser = argparse.ArgumentParser(
        prog="voice_sound_check.py",
        description="Check a guest voice sample for sound and spoken permission (Skill 58, F25).")
    parser.add_argument("--sample", required=True, help="path to the guest recording")
    parser.add_argument("--first-name", required=True, help="guest first name that must be spoken")
    parser.add_argument("--show-name", required=True, help="show name the spoken permission must match")
    args = parser.parse_args(argv)

    result = _base_result()
    first_name = (args.first_name or "").strip()
    show_name = (args.show_name or "").strip()
    if not first_name or not show_name:
        return _setup_failure(result, "--first-name and --show-name must not be empty")
    if not os.path.isfile(args.sample):
        return _setup_failure(result, "sample file not found: %s" % args.sample)

    try:
        rules = load_sample_rules()
    except SetupError as exc:
        return _setup_failure(result, str(exc))

    size = os.path.getsize(args.sample)
    if size > rules["max_bytes"]:
        return _failure(
            result,
            "the sample file is %d bytes, over the %d byte limit" % (size, rules["max_bytes"]),
            "The recording file is too large. Record a shorter clip, about %s." % _goal_words(rules))

    try:
        wav_bytes = decode_mono_wav(args.sample)
        stats = analyze_wav(wav_bytes)
    except SampleUnreadable as exc:
        return _failure(
            result,
            "the recording could not be decoded as audio: %s" % exc,
            "That file could not be read as audio. Please record the sample again.")
    except SetupError as exc:
        return _setup_failure(result, str(exc))

    result["seconds"] = round(stats["seconds"], 2)
    result["usable_seconds"] = round(stats["usable_seconds"], 2)

    problem = sound_problem(stats, rules)
    if problem:
        return _failure(result, problem[0], problem[1])

    try:
        argv_template = resolve_transcriber()
        transcript, error = transcribe(args.sample, argv_template)
    except SetupError as exc:
        return _setup_failure(result, str(exc))
    if error:
        return _setup_failure(result, error)
    result["transcript"] = transcript

    problem = text_problem(transcript, first_name, show_name)
    if problem:
        return _failure(result, problem[0], problem[1])

    payload = dict(result)
    payload["ok"] = True
    return _finish(payload, EXIT_OK)


if __name__ == "__main__":
    raise SystemExit(main())
