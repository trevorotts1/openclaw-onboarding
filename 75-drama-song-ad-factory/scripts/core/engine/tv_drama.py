"""tv_drama.py - TV-style drama: scenes and lines, one voice per character, a score or none, the mix.

The planner writes a TV run's sound items as `voice-track` (a cut), and when `order["music"]` is
not False, `score-01` (a sound) and `mix` (a cut). This part fills them in, and writes
`sound/words.json` in the same timing shape the song step makes. The cut plan, the clip prompts,
the mouth check and the captions read that file and never need to know which kind of video it is.

R-SCORE-1  The script is scenes and lines. Each line has a speaker, the words and a feeling;
           about 2.5 spoken words a second (a 60-second script is 120 to 160 spoken words).
R-SCORE-2  One voice per character, kept for the whole run. Every line is its own
           `elevenlabs/text-to-dialogue-v3` call (5,000 characters per call, read from the model
           list), so its own sound file and length are known. All line calls are queued together.
           The lines are laid on one voice track with the gaps the script plans (`gap_s`).
R-SCORE-3  A Suno score (`ai-music-api/generate`, `instrumental: true`, no lyrics, style words,
           `duration` = voice track length). One score up to 2 minutes; one per act above that.
           With `order["music"] = False`, no score request is made and the voice track alone is
           the master.
R-SCORE-4  The mix ducks the music by at least 12 dB under every line and brings it back up in
           the gaps. `sound/master.wav` is the mixed file.
R-SCORE-5  `sound/words.json` holds every line with its speaker, start and end taken from where
           it sits on the voice track; word times inside a line are spread evenly and marked
           `approx: true`. The master is the voice track plus a 1-second tail. When the master is
           not within 10 percent of the length the client asked for, a writer trims or adds lines
           (at most 2 rounds) and only the changed lines are voiced again.

U30 step 1 asked for the ElevenLabs page to be checked for per-line times inside a longer call.
This build runs offline; the page was not read, so the start value stands: one call per line.

Script JSON (written by the script writer):

    {"title": "...",
     "scenes": [{"heading": "INT. KITCHEN - NIGHT", "act": 1,
                 "lines": [{"id": "L001", "speaker": "MAYA", "words": "I counted every dollar.",
                            "feeling": "quiet", "gap_s": 0.4}]}]}

`gap_s` is the planned silence after a line. `id`, `speaker`, `words` and `feeling` stay the same
for a line that the trim round leaves unchanged, so its sound file is reused.

`sound/words.json` shape (the song step's `{"source", "words": [...]}` plus line records):

    {"source": "tv-drama-voice-track", "approx": true, "title": "...",
     "lines": [{"line": 1, "scene": 1, "act": 1, "speaker": "MAYA", "feeling": "quiet",
                "text": "...", "start": 0.0, "end": 2.6, "gap_s": 0.4, "words": [...]}],
     "words": [{"word": "I", "start": 0.0, "end": 0.4, "approx": true,
                "speaker": "MAYA", "feeling": "quiet", "line": 1}]}

`order` keys this part reads: `video` ("tv"), `length_s`, `music` (False for "No music"),
`script_item` (the chosen script item, optional), `voices` (speaker -> voice id, optional),
`score_style` (or `music_style`; film-music style words), `score_model` (Suno version),
`title`. `run.order["script_item"]` beats the first finished `script-*` text item; a picked
"script-choice" / "script-ok" option with an `item` beats that.

Run files: `sound/voices.json`, `sound/voicing.json`, `sound/voice-track.wav`, `sound/words.json`
and, when everything is ready, `sound/master.wav`. The engine's part is `work(run)` (ledger.py).

shortcut: audio work reads and writes 16-bit PCM WAV at one sample rate; real KIE files (MP3,
other rates) need the join's FFmpeg conversion first, and a non-WAV file is refused with a clear
message. Add an FFmpeg decode/resample step here when the real KIE returns MP3.
"""
from __future__ import annotations

import collections
import functools
import json
import math
import os
import sys
import wave
from array import array
from pathlib import Path

from . import ledger

MODEL_VOICE = "elevenlabs/text-to-dialogue-v3"
MODEL_SCORE = "ai-music-api/generate"
DEFAULT_SCORE_STYLE = "cinematic film score, tense piano and strings, slow build"
LOW_WPS = 120.0 / 60.0             # 120 spoken words in 60 seconds
HIGH_WPS = 160.0 / 60.0            # 160 spoken words in 60 seconds
LENGTH_TOLERANCE = 0.10            # R-SCORE-5: 10 percent either side of the asked length
TAIL_S = 1.0                       # R-SCORE-5: the master is the voice track plus this tail
MAX_TRIM_ROUNDS = 2                # R-SCORE-5: then the real length is used
TWO_MINUTES_S = 120.0              # R-SCORE-3: one score up to this, one per act above it
DUCK_DB = 14.0                     # R-SCORE-4 floor is 12 dB; 2 dB of headroom
RAMP_S = 0.02                      # duck in and out over 20 ms so speech edges do not click
TRIM_MAX_CHARS = 12000

VOICES_FILE = "sound/voices.json"


class ScriptError(ValueError):
    """The script text is not scenes and lines in the shape this part can voice."""

class VoiceListError(ValueError):
    """Neither model list beside this skill names the voice model, so no voice can be picked."""


# ── the script: scenes, lines, word budget (R-SCORE-1) ──────────────────────

def _script_doc(text):
    """The JSON object in a script reply, bare or inside code fences, or None."""
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        pass
    start = raw.find("{")
    if start < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(raw[start:])
    except ValueError:
        return None
    return value


def parse_script(text):
    """Read and check a TV-drama script. Returns normalised scenes and lines or raises
    ScriptError. Every line needs a speaker, the words and a feeling (R-SCORE-1)."""
    doc = _script_doc(text)
    if not isinstance(doc, dict):
        raise ScriptError("the script is not a JSON object")
    scenes = doc.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ScriptError("the script needs at least one scene")
    seen_ids, out, line_no = set(), [], 0
    for scene_no, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict):
            raise ScriptError("scene %d is not an object" % scene_no)
        rows = scene.get("lines")
        if not isinstance(rows, list) or not rows:
            raise ScriptError("scene %d has no lines" % scene_no)
        act = scene.get("act", 1)
        if isinstance(act, bool) or not isinstance(act, int) or act < 1:
            raise ScriptError("scene %d has an act that is not a positive whole number" % scene_no)
        heading = str(scene.get("heading") or "").strip()
        made = []
        for row in rows:
            if not isinstance(row, dict):
                raise ScriptError("scene %d holds a line that is not an object" % scene_no)
            speaker = str(row.get("speaker") or "").strip()
            words = str(row.get("words") or "").strip()
            feeling = str(row.get("feeling") or "").strip()
            where = "line %d" % (line_no + 1)
            if not speaker:
                raise ScriptError("%s has no speaker" % where)
            if not words:
                raise ScriptError("%s has no words" % where)
            if not feeling:
                raise ScriptError("%s has no feeling" % where)
            gap = row.get("gap_s", 0.0)
            if isinstance(gap, bool) or not isinstance(gap, (int, float)) or gap < 0:
                raise ScriptError("%s has a gap_s that is not zero or more seconds" % where)
            line_no += 1
            lid = str(row.get("id") or "").strip() or "L%03d" % line_no
            if lid in seen_ids:
                raise ScriptError("line id %s is used twice" % lid)
            seen_ids.add(lid)
            made.append({"line": line_no, "id": lid, "speaker": speaker, "words": words,
                         "feeling": feeling, "gap_s": float(gap), "scene": scene_no,
                         "act": act, "heading": heading})
        out.append({"scene": scene_no, "heading": heading, "act": act, "lines": made})
    return {"title": str(doc.get("title") or "").strip(), "scenes": out}


def script_lines(script):
    """Every line of the script in order, each with its scene and act."""
    return [dict(line) for scene in script["scenes"] for line in scene["lines"]]


def script_words(script):
    """How many spoken words the script holds."""
    return sum(len(line["words"].split()) for line in script_lines(script))


def word_bounds(length_s):
    """The allowed spoken-word count for a video of this length (about 2.5 words a second)."""
    length = float(length_s)
    if length <= 0:
        raise ValueError("length_s must be above zero")
    return (math.ceil(LOW_WPS * length - 1e-9), math.floor(HIGH_WPS * length + 1e-9))


def check_script_length(script, length_s):
    """R-SCORE-1: [] when the script's spoken words fit the length; else one plain sentence."""
    low, high = word_bounds(length_s)
    count = script_words(script)
    if low <= count <= high:
        return []
    return ["the script has %d spoken words; a %g-second TV drama needs %d to %d "
            "(about 2.5 words a second)" % (count, float(length_s), low, high)]


def script_brief(length_s):
    """The brief a script writer gets: the JSON shape and the word budget."""
    low, high = word_bounds(length_s)
    return (
        "Write a TV-drama script of scenes and lines for a %g-second video. Answer with JSON "
        "only, in this shape:\n"
        '{"title": "...", "scenes": [{"heading": "INT. PLACE - TIME", "act": 1, "lines": ['
        '{"id": "L001", "speaker": "NAME", "words": "what is said", "feeling": "how it is said", '
        '"gap_s": 0.4}]}]}\n'
        "Each line has a speaker, the words and a feeling. Total spoken words: %d to %d "
        "(about 2.5 words a second). gap_s is the silent gap after the line, in seconds. Keep "
        "each line's id, speaker, words and feeling the same when the line does not change."
        % (float(length_s), low, high))


# ── the voice model list and voices (R-SCORE-2) ─────────────────────────────

def _load_voice_model(path, kind):
    """(voices, labels, max_chars) from one model list file, or None when it does not hold
    elevenlabs/text-to-dialogue-v3."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if kind == "skill68":
        for entry in doc.get("entries") or ():
            if entry.get("canonical_model_id") != MODEL_VOICE:
                continue
            caps = entry.get("caps") or {}
            voices = [str(v) for v in caps.get("voice_enum") or () if str(v).strip()]
            labels = dict(caps.get("voice_labels") or {})
            limit = caps.get("combined_text_max_chars") or caps.get("text_max_chars")
            if voices and isinstance(limit, int) and limit > 0:
                return voices, labels, limit
        return None
    for entry in doc.get("models") or ():
        if entry.get("id") != MODEL_VOICE:
            continue
        fields = entry.get("input_fields") or {}
        dialog = fields.get("dialogue") or {}
        item = dialog.get("items") or {}
        voices = [str(v) for v in (item.get("properties") or {}).get("voice", {}).get(
            "enum") or () if str(v).strip()]
        limit = (dialog.get("maxLength_described")
                 or (entry.get("prompt_field") or {}).get("maxLength"))
        if voices and isinstance(limit, int) and limit > 0:
            return voices, {}, limit
    return None


@functools.lru_cache(maxsize=1)
def voice_model():
    """The voice model's voices, labels and per-call character limit, read from a model list.

    Skill 68's `68-kie-audio/models.json` is the audio list (20 live-page voices with labels);
    Skill 74's `74-kie-live-adapter/references/kie-model-registry.json` is the fallback
    when Skill 68 is not beside this copy."""
    skill = Path(__file__).resolve().parents[3]
    candidates = [
        (skill.parent / "68-kie-audio" / "models.json", "skill68",
         "68-kie-audio/models.json"),
        (skill.parent / "74-kie-live-adapter" / "references"
         / "kie-model-registry.json", "registry",
         "74-kie-live-adapter/references/kie-model-registry.json"),
    ]
    for path, kind, label in candidates:
        got = _load_voice_model(path, kind)
        if got is not None:
            voices, labels, limit = got
            return {"model": MODEL_VOICE, "voices": voices, "labels": labels,
                    "max_chars": limit, "source": label}
    raise VoiceListError("No voice list can be read (the one beside this skill, or Skill 74's): "
                         "neither names elevenlabs/text-to-dialogue-v3, so no voice can be chosen.")


def assign_voices(speakers, fixed=None, info=None, avoid=()):
    """One voice id per character, in first-appearance order. `fixed` (a client's cast) wins;
    the rest are taken from the model list, never shared while unseen voices remain."""
    info = info or voice_model()
    fixed, avoid = dict(fixed or {}), set(avoid)
    order = []
    for speaker in speakers:
        name = str(speaker)
        if name not in order:
            order.append(name)
    out, used = {}, set(avoid)
    for name in order:
        if name in fixed:
            voice = str(fixed[name]).strip()
            if not voice:
                raise ValueError("the voice for %s is empty" % name)
            out[name] = voice
            used.add(voice)
    for name in order:
        if name in out:
            continue
        voice = next((v for v in info["voices"] if v not in used), None)
        if voice is None:
            raise ValueError("the model list has no unused voice left for %s" % name)
        out[name] = voice
        used.add(voice)
    return out


def voice_request(line, voice_id, info=None):
    """The one KIE request for one line: ElevenLabs Text to Dialogue v3, one dialogue entry."""
    info = info or voice_model()
    text = str(line.get("words") or "").strip()
    if not text:
        raise ValueError("line %s has no words" % line.get("id", "?"))
    voice = str(voice_id or "").strip()
    if not voice:
        raise ValueError("line %s has no voice" % line.get("id", "?"))
    limit = int(info["max_chars"])
    if len(text) > limit:
        raise ValueError("line %s is %d characters; one voice call takes at most %d"
                         % (line.get("id", "?"), len(text), limit))
    return {"model": MODEL_VOICE, "input": {"dialogue": [{"text": text, "voice": voice}]}}


# ── the score request (R-SCORE-3) ───────────────────────────────────────────

@functools.lru_cache(maxsize=1)
def _suno_default_version():
    path = (Path(__file__).resolve().parents[3] / "references" / "prompt-templates"
            / "models" / "suno-v6.json")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["kie_params"]["model"]
        if isinstance(value, str) and value.strip():
            return value.strip()
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "V6_1"


def suno_version(order=None):
    order = order or {}
    if str(order.get("score_model") or "").strip():
        return str(order["score_model"]).strip()
    return _suno_default_version()


def score_style(order=None):
    order = order or {}
    for key in ("score_style", "music_style"):
        value = str(order.get(key) or "").strip()
        if value:
            return value
    return DEFAULT_SCORE_STYLE


def score_request(duration_s, style_words=None, version=None, title=None):
    """One Suno instrumental score request: no lyrics, `instrumental: true`, duration in s."""
    duration = float(duration_s)
    if duration <= 0:
        raise ValueError("a score needs a length above zero")
    style = str(style_words or DEFAULT_SCORE_STYLE).strip()
    if not style:
        raise ValueError("a score needs film-music style words")
    inputs = {"custom_mode": True, "instrumental": True,
              "model": version or _suno_default_version(),
              "style": style, "duration": round(duration, 3)}
    if title:
        inputs["title"] = str(title)[:80]
    return {"model": MODEL_SCORE, "input": inputs}


def act_spans(placements, track_length_s):
    """The time span of every act, covering the whole voice track from zero."""
    acts = []
    for place in placements:
        act = int(place.get("act") or 1)
        if act not in acts:
            acts.append(act)
    end = round(float(track_length_s), 3)
    if len(acts) <= 1:
        return [{"act": acts[0] if acts else 1, "start_s": 0.0, "end_s": end,
                 "duration_s": end}]
    spans, start = [], 0.0
    for number, act in enumerate(acts):
        if number + 1 < len(acts):
            nxt = acts[number + 1]
            stop = min(round(float(p["start"]), 3) for p in placements
                       if int(p.get("act") or 1) == nxt)
        else:
            stop = end
        spans.append({"act": act, "start_s": start, "end_s": stop,
                      "duration_s": round(stop - start, 3)})
        start = stop
    return spans


def score_requests(layout, order, script=None):
    """R-SCORE-3: no jobs when `order["music"]` is False; one up to 2 minutes; one per act
    above that. Each job is a dict with item id, act span and the request."""
    order = order or {}
    if not order.get("music", True):
        return []
    track_length = float(layout["track_length_s"])
    if track_length <= TWO_MINUTES_S + 1e-9:
        spans = [{"act": 1, "start_s": 0.0, "end_s": round(track_length, 3),
                  "duration_s": round(track_length, 3)}]
    else:
        spans = act_spans(layout["placements"], track_length)
        if len(spans) <= 1:
            count = max(1, int(math.ceil(track_length / TWO_MINUTES_S)))
            step = track_length / count
            spans = [{"act": n + 1, "start_s": round(n * step, 3),
                      "end_s": round(track_length if n + 1 == count else (n + 1) * step, 3),
                      "duration_s": round(track_length if n + 1 == count else step, 3)}
                     for n in range(count)]
    style = score_style(order)
    version = suno_version(order)
    title = order.get("title") or (script or {}).get("title") or None
    return [dict(span, item="score-%02d" % (n + 1),
                 request=score_request(span["duration_s"], style, version, title))
            for n, span in enumerate(spans)]


# ── WAV, layout and the words file (R-SCORE-2, R-SCORE-5) ─────────────────

def _wav_info(path):
    try:
        with wave.open(str(path), "rb") as reader:
            return {"rate": reader.getframerate(), "channels": reader.getnchannels(),
                    "sampwidth": reader.getsampwidth(), "frames": reader.getnframes()}
    except (wave.Error, OSError) as why:
        raise ValueError("cannot read 16-bit PCM WAV %s: %s" % (Path(path).name, why))


def _read_wav(path):
    info = _wav_info(path)
    if info["sampwidth"] != 2:
        raise ValueError("%s is not a 16-bit PCM WAV" % Path(path).name)
    with wave.open(str(path), "rb") as reader:
        raw = reader.readframes(info["frames"])
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, info["rate"], info["channels"]


def _write_wav(path, samples, rate, channels):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    out = array("h", samples)
    if sys.byteorder == "big":
        out.byteswap()
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(int(channels))
        writer.setsampwidth(2)
        writer.setframerate(int(rate))
        writer.writeframes(out.tobytes())


def file_duration_s(path):
    """How long a voice line is, from the WAV header only."""
    info = _wav_info(path)
    return info["frames"] / float(info["rate"])


def layout_from_files(lines, files):
    """Lay each voiced line on the track: line files played in order with `gap_s` silence after
    each. Returns placements with start/end in seconds and the track length."""
    if len(lines) != len(files):
        raise ValueError("one sound file for every line is needed (%d lines, %d files)"
                         % (len(lines), len(files)))
    infos = [_wav_info(path) for path in files]
    for info, path in zip(infos, files):
        if info["sampwidth"] != 2:
            raise ValueError("%s is not a 16-bit PCM WAV" % Path(path).name)
        if info["frames"] <= 0:
            raise ValueError("%s is empty" % Path(path).name)
    shape = {(info["rate"], info["channels"]) for info in infos}
    if len(shape) > 1:
        raise ValueError("the voice lines do not share one sample rate and channel count")
    rate, channels = next(iter(shape))
    cursor, placements = 0, []
    for line, path, info in zip(lines, files, infos):
        frames = info["frames"]
        start_frame, end_frame = cursor, cursor + frames
        place = dict(line)
        place.update(file=str(path), start_frame=start_frame, end_frame=end_frame,
                     start=round(start_frame / float(rate), 3),
                     end=round(end_frame / float(rate), 3),
                     duration_s=frames / float(rate))
        placements.append(place)
        cursor = end_frame + int(round(float(line.get("gap_s", 0.0)) * rate))
    return {"placements": placements, "rate": rate, "channels": channels,
            "track_frames": cursor, "track_length_s": round(cursor / float(rate), 6)}


def spread_words(text, start, end):
    """Word times inside one line, spread evenly and marked `approx: true`."""
    words = str(text).split()
    if not words:
        return []
    span = float(end) - float(start)
    step = span / len(words)
    out = []
    for number, word in enumerate(words):
        out.append({"word": word,
                    "start": round(float(start) + number * step, 3),
                    "end": round(float(start) + (number + 1) * step, 3),
                    "approx": True})
    return out


def words_document(layout, title=""):
    """R-SCORE-5: the timing file in the song step's shape, with lines and their words."""
    line_rows, word_rows = [], []
    for place in layout["placements"]:
        start, end = round(float(place["start"]), 3), round(float(place["end"]), 3)
        nested = [dict(word, speaker=place["speaker"], feeling=place["feeling"],
                       line=place["line"])
                  for word in spread_words(place["words"], start, end)]
        line_rows.append({"line": place["line"], "scene": place["scene"],
                          "act": place["act"], "speaker": place["speaker"],
                          "feeling": place["feeling"], "text": place["words"],
                          "start": start, "end": end, "gap_s": place["gap_s"],
                          "words": nested})
        word_rows.extend(nested)
    return {"source": "tv-drama-voice-track", "approx": True, "title": title or "",
            "lines": line_rows, "words": word_rows}


def build_voice_track(layout, out_path):
    """Write all the voice lines on one track, with their planned gaps as silence."""
    placements = layout["placements"]
    rate, channels = layout["rate"], layout["channels"]
    track = array("h", [0]) * (layout["track_frames"] * channels)
    for place in placements:
        samples, line_rate, line_channels = _read_wav(place["file"])
        if (line_rate, line_channels) != (rate, channels):
            raise ValueError("line %s does not match the voice track's format"
                             % place.get("id", "?"))
        first = int(place["start_frame"]) * channels
        take = min(len(samples), (int(place["end_frame"]) - int(place["start_frame"]))
                   * channels)
        track[first:first + take] = samples[:take]
    _write_wav(out_path, track, rate, channels)
    return str(out_path)


# ── the mix (R-SCORE-4) ────────────────────────────────────────────────────

def _channels(samples, have, want):
    if have == want:
        return samples
    frames = len(samples) // have
    out = array("h", [0]) * (frames * want)
    if have == 2 and want == 1:
        for i in range(frames):
            out[i] = int(round((samples[2 * i] + samples[2 * i + 1]) / 2.0))
        return out
    if have == 1 and want == 2:
        for i in range(frames):
            out[2 * i] = out[2 * i + 1] = samples[i]
        return out
    raise ValueError("cannot mix %d-channel sound into %d channels" % (have, want))


def _duck(score, rate, channels, placements, duck_db):
    """Pull the music down by duck_db under every line and let it back up in the gaps."""
    if not placements or duck_db <= 0:
        return
    gain = 10.0 ** (-float(duck_db) / 20.0)
    frames = len(score) // channels
    gains = array("d", [1.0]) * frames
    ramp = max(1, int(round(RAMP_S * rate)))

    def lower(index, value):
        if 0 <= index < frames and value < gains[index]:
            gains[index] = value

    for place in placements:
        first = int(place.get("start_frame", int(round(place["start"] * rate))))
        last = int(place.get("end_frame", int(round(place["end"] * rate))))
        if last <= first:
            continue
        for i in range(max(0, first - ramp), first):
            lower(i, 1.0 - (1.0 - gain) * ((i - (first - ramp)) / float(ramp)))
        for i in range(max(0, first), min(frames, last)):
            lower(i, gain)
        for i in range(last, min(frames, last + ramp)):
            lower(i, 1.0 - (1.0 - gain) * (((last + ramp) - i) / float(ramp)))
    for i in range(frames):
        here = gains[i]
        if here != 1.0:
            base = i * channels
            for c in range(channels):
                score[base + c] = int(round(score[base + c] * here))


def mix_master(voice_track_path, score_parts, placements, master_path,
               duck_db=DUCK_DB, tail_s=TAIL_S):
    """R-SCORE-4 and R-SCORE-5: lay the score under the voice track, duck it under every line,
    and add the 1-second tail. `score_parts` is []/None (no music) or a list of
    {"file", "start_s", "end_s"}. The mixed file is the master sound track."""
    voice, rate, channels = _read_wav(voice_track_path)
    frames = len(voice) // channels
    if score_parts:
        score = array("h", [0]) * (frames * channels)
        for part in score_parts:
            samples, part_rate, part_channels = _read_wav(part["file"])
            if part_rate != rate:
                raise ValueError("the score is %d Hz and the voice track is %d Hz; convert "
                                 "both to one rate first" % (part_rate, rate))
            if part_channels != channels:
                samples = _channels(samples, part_channels, channels)
            first = max(0, int(round(float(part.get("start_s", 0.0)) * rate)))
            last = min(frames, int(round(float(part.get("end_s",
                                                        frames / float(rate))) * rate)))
            take = min(len(samples) // channels, max(0, last - first))
            if take > 0:
                at, source = first * channels, 0
                score[at:at + take * channels] = samples[source:source + take * channels]
        _duck(score, rate, channels, placements, duck_db)
        mixed = array("h", [0]) * len(voice)
        for i in range(len(voice)):
            value = voice[i] + score[i]
            mixed[i] = 32767 if value > 32767 else -32768 if value < -32768 else value
    else:
        mixed = array("h", voice)
    tail_frames = max(0, int(round(float(tail_s) * rate)))
    if tail_frames:
        mixed.extend(array("h", [0]) * (tail_frames * channels))
    _write_wav(master_path, mixed, rate, channels)
    return {"master": str(master_path),
            "voice_length_s": round(frames / float(rate), 6),
            "master_length_s": round((frames + tail_frames) / float(rate), 6),
            "duck_db": float(duck_db) if score_parts else None,
            "tail_s": float(tail_s)}


# ── small run helpers ──────────────────────────────────────────────────────

def _replace_json(path, doc):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                    encoding="utf-8")
    os.replace(temp, target)
    return target


def _load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _note_if(run, name, **facts):
    """Note only what changed on an item, so a resting beat reports no movement."""
    item = run.items.get(name)
    if item is None:
        return False
    changed = {key: value for key, value in facts.items() if item.get(key) != value}
    if not changed:
        return False
    run.note(name, **changed)
    return True


def _line_key(line):
    return (str(line.get("speaker") or ""), str(line.get("words") or ""),
            str(line.get("feeling") or ""))


def _load_or_assign_voices(run, lines):
    """One voice per character, kept in sound/voices.json for the whole run."""
    speakers = []
    for line in lines:
        if line["speaker"] not in speakers:
            speakers.append(line["speaker"])
    path = Path(run.folder) / VOICES_FILE
    doc = _load_json(path)
    if isinstance(doc, dict) and isinstance(doc.get("voices"), dict):
        voices = dict(doc["voices"])
        missing = [name for name in speakers if name not in voices]
        if not missing:
            return voices
        info = voice_model()
        picked = assign_voices(missing, fixed=(run.order or {}).get("voices"), info=info,
                               avoid=set(voices.values()))
        voices.update(picked)
        doc.update(model=MODEL_VOICE, voices=voices)
        _replace_json(path, doc)
        run.log("tv_drama", stage="voices", added=picked, model=MODEL_VOICE)
        return voices
    info = voice_model()
    voices = assign_voices(speakers, fixed=(run.order or {}).get("voices"), info=info)
    _replace_json(path, {"model": MODEL_VOICE, "voices": voices, "source": info["source"],
                         "labels": {s: info["labels"].get(v, "") for s, v in voices.items()
                                    if info["labels"].get(v)}})
    run.log("tv_drama", stage="voices", voices=voices, model=MODEL_VOICE,
            source=info["source"])
    return voices


def _chosen_script_item(run):
    """The script item to voice: order["script_item"], a picked choice option, or the first
    finished script-* text item."""
    order = run.order or {}
    wanted = order.get("script_item")
    if wanted and wanted in run.items and run.items[wanted].get("file"):
        return run.items[wanted]
    for name in ("script-choice", "script-ok"):
        decision = run.decisions.get(name) or {}
        answer = decision.get("answer")
        for option in decision.get("options") or ():
            if option.get("label") == answer and option.get("item") in run.items:
                return run.items[option["item"]]
    for name in sorted(run.items):
        item = run.items[name]
        if (item["kind"] == "text" and name.startswith("script-")
                and not name.startswith("script-trim-") and item["status"] == "done"
                and item.get("file")):
            return item
    return None


def trim_brief(script, length_s, actual_s, round_no):
    """What the script writer reads when the voiced length is outside 10 percent."""
    return (
        "Round %d: rewrite this TV-drama script so its spoken lines fit a %g-second video. "
        "The voiced sound came out at %.1f seconds (with the 1-second tail), which is more "
        "than 10 percent away from %g seconds. Keep every line that stays word for word with "
        "the same id, speaker, words, feeling and gap_s; cut or shorten lines (or add lines) "
        "only as needed, at about 2.5 spoken words a second. Answer with the script JSON only, "
        "in the same shape: scenes -> lines.\n\nCurrent script:\n%s"
        % (round_no, float(length_s), float(actual_s), float(length_s),
           json.dumps(script, ensure_ascii=False)))


# ── the engine's turn ──────────────────────────────────────────────────────

def _voice_stage(run, track, sound):
    """Voice the script, lay the voice track, write words.json, and start the score."""
    script_file = track.get("tv_script_file")
    trim_id = track.get("tv_trim_item")
    changed = False

    if trim_id:
        item = run.items.get(trim_id)
        if item is None:
            return False
        if item["status"] != "done":
            return False
        try:
            revised = parse_script(Path(item["file"]).read_text(encoding="utf-8"))
        except (OSError, ScriptError) as why:
            if not track.get("tv_trim_invalid"):
                run.log("tv_drama", stage="trim_invalid", item=trim_id, why=str(why))
                changed = _note_if(run, "voice-track", tv_trim_item=None,
                                   tv_trim_invalid=True) or changed
            return changed
        round_no = int(track.get("tv_round") or 0) + 1
        changed = _note_if(run, "voice-track", tv_script_file=str(item["file"]),
                           tv_round=round_no, tv_trim_item=None,
                           tv_trim_applied=trim_id) or changed
        if changed:
            return True

    if not script_file:
        item = _chosen_script_item(run)
        if item is None:
            return False
        script_file = str(item["file"])
        changed = _note_if(run, "voice-track", tv_script_file=script_file,
                           tv_round=int(track.get("tv_round") or 0)) or changed
        if changed:
            return True
    try:
        script = parse_script(Path(script_file).read_text(encoding="utf-8"))
    except (OSError, ScriptError) as why:
        if track.get("tv_script_error") != str(why):
            run.log("tv_drama", stage="script_invalid", why=str(why))
            return _note_if(run, "voice-track", tv_script_error=str(why))
        return False

    lines = script_lines(script)
    if not lines:
        return False
    asked_s = float((run.order or {}).get("length_s") or 0)
    if asked_s > 0:
        for problem in check_script_length(script, asked_s):
            if track.get("tv_word_note") != problem:
                _note_if(run, "voice-track", tv_word_note=problem)
                run.log("tv_drama", stage="word_budget", note=problem)
    round_no = int(track.get("tv_round") or 0)
    voices = _load_or_assign_voices(run, lines)
    info = voice_model()

    voicing = _load_json(sound / "voicing.json")
    previous = None
    if isinstance(voicing, dict):
        if voicing.get("round") == round_no - 1:
            previous = voicing
        elif track.get("tv_trim_invalid") and voicing.get("round") == round_no:
            previous = voicing
    previous_map = collections.defaultdict(collections.deque)
    for entry in (previous or {}).get("lines") or ():
        previous_map[_line_key(entry)].append(entry)

    plan = []
    new_items = []
    for line in lines:
        held = previous_map[_line_key(line)]
        if held:
            plan.append({"line": line, "entry": held.popleft(), "reuse": True})
        else:
            plan.append({"line": line, "reuse": False})
    new_number = 0
    for row in plan:
        if row["reuse"]:
            continue
        line = row["line"]
        if round_no == 0:
            item_id = "voice-%02d" % line["line"]
        else:
            new_number += 1
            item_id = "voice-t%d-%02d" % (round_no, new_number)
        row["item_id"] = item_id
        if item_id in run.items:
            continue
        request = voice_request(line, voices[line["speaker"]], info)
        new_items.append({
            "id": item_id, "kind": "sound", "counted": True,
            "note": "Voice line %d: %s" % (line["line"], line["speaker"]),
            "waits_for": [], "request": request,
            "line": line["line"], "line_id": line["id"], "speaker": line["speaker"],
            "words": line["words"], "feeling": line["feeling"], "gap_s": line["gap_s"],
            "scene": line["scene"], "act": line["act"], "heading": line["heading"],
        })
    if new_items:
        run.add(new_items)
        return True

    entries, files = [], []
    for row in plan:
        line = row["line"]
        if row["reuse"]:
            held = row["entry"]
            path = held.get("file")
            item_id = held.get("item")
            if not path or not Path(path).is_file():
                return False
            files.append(path)
            entries.append(dict(line, item=item_id, file=str(path),
                                duration_s=file_duration_s(path)))
        else:
            item = run.items[row["item_id"]]
            if item["status"] != "done" or not item.get("file"):
                return False
            path = item["file"]
            files.append(path)
            entries.append(dict(line, item=row["item_id"], file=str(path),
                                duration_s=file_duration_s(path)))

    layout = layout_from_files([row["line"] for row in plan], files)
    track_length = layout["track_length_s"]
    master_length = track_length + TAIL_S
    asked = float((run.order or {}).get("length_s") or 0)
    within = asked > 0 and abs(master_length - asked) <= LENGTH_TOLERANCE * asked + 1e-9
    force_final = bool(track.get("tv_trim_invalid"))

    _replace_json(sound / "voicing.json", {
        "round": round_no, "script": script_file, "lines": entries,
        "track_length_s": round(track_length, 6),
        "master_length_s": round(master_length, 6)})

    if not within and round_no < MAX_TRIM_ROUNDS and not force_final:
        trim_round = round_no + 1
        trim_id = "script-trim-%02d" % trim_round
        added = trim_id not in run.items
        if added:
            brief = trim_brief(script, asked, master_length, trim_round)
            run.add([{"id": trim_id, "kind": "text", "note": "Trim or add lines so the script "
                                                             "fits the length",
                      "waits_for": [], "brief": brief, "max_chars": TRIM_MAX_CHARS}])
        if track.get("tv_trim_item") != trim_id:
            done = list(track.get("tv_trim_items") or [])
            if trim_id not in done:
                done.append(trim_id)
            _note_if(run, "voice-track", tv_trim_item=trim_id, tv_trim_items=done)
            if added:
                run.log("tv_drama", stage="trim_requested", item=trim_id, round=trim_round,
                        asked_length_s=asked, master_length_s=round(master_length, 3))
            return True
        return False

    # final layout: voice track, words.json, score requests or a voice-only master
    track_path = sound / "voice-track.wav"
    build_voice_track(layout, track_path)
    words_path = sound / "words.json"
    _replace_json(words_path, words_document(layout, script.get("title") or ""))
    for entry, place in zip(entries, layout["placements"]):
        entry["start"] = place["start"]
        entry["end"] = place["end"]
        entry["start_frame"] = place["start_frame"]
        entry["end_frame"] = place["end_frame"]
    music = bool((run.order or {}).get("music", True))
    score_spans = score_requests(layout, run.order or {}, script) if music else []
    extra, score_ids = [], []
    for job in score_spans:
        item_id = job["item"]
        score_ids.append(item_id)
        if item_id in run.items:
            _note_if(run, item_id, request=job["request"], score_act=job["act"],
                     start_s=job["start_s"], end_s=job["end_s"])
        else:
            extra.append({"id": item_id, "kind": "sound", "counted": True,
                          "note": "The music under the voices (act %s)" % job["act"],
                          "waits_for": ["voice-track"], "request": job["request"],
                          "score_act": job["act"], "start_s": job["start_s"],
                          "end_s": job["end_s"]})
    if extra:
        run.add(extra)
    if music and "mix" in run.items:
        _note_if(run, "mix", waits_for=["voice-track"] + score_ids)
    master_path = None
    if not music:
        master_path = sound / "master.wav"
        mix_master(track_path, [], layout["placements"], master_path, tail_s=TAIL_S)
    _replace_json(sound / "voicing.json", {
        "round": round_no, "script": script_file, "lines": entries,
        "placements": layout["placements"], "track_length_s": round(track_length, 6),
        "master_length_s": round(master_length, 6), "score_spans": score_spans})
    price_rework = bool(not within)
    run.log("tv_drama", stage="master_sound", round=round_no,
            track_length_s=round(track_length, 3), master_length_s=round(master_length, 3),
            asked_length_s=asked, price_rework=price_rework,
            music=music, score_jobs=len(score_spans))
    run.land("voice-track", file=str(track_path), length_s=round(track_length, 3),
             master_length_s=round(master_length, 3), words=str(words_path),
             script=script_file, trim_round=round_no, real_length_s=round(master_length, 3),
             error=None,
             price_rework=price_rework,
             **({"master": str(master_path)} if master_path else {}))
    return True


def _mix_stage(run, mix, sound):
    """R-SCORE-4: when every score job has landed, mix the master and land `mix`."""
    voicing = _load_json(sound / "voicing.json")
    if not isinstance(voicing, dict):
        return False
    placements = voicing.get("lines") or []
    score_spans = voicing.get("score_spans") or []
    parts = []
    for span in score_spans:
        item = run.items.get(span.get("item"))
        if item is None or item["status"] != "done" or not item.get("file"):
            return False
        parts.append({"file": item["file"], "start_s": span["start_s"],
                      "end_s": span["end_s"]})
    voice_path = sound / "voice-track.wav"
    if not voice_path.is_file():
        return False
    master_path = sound / "master.wav"
    facts = mix_master(voice_path, parts, placements, master_path, duck_db=DUCK_DB,
                       tail_s=TAIL_S)
    cost = sum(float(item.get("cost") or 0) for item in run.items.values()
               if item["id"].startswith("voice-") or item["id"].startswith("score-"))
    run.land("mix", file=str(master_path), length_s=round(facts["master_length_s"], 3),
             voice_length_s=round(facts["voice_length_s"], 3), cost=round(cost, 6))
    run.log("tv_drama", stage="mixed", master_length_s=round(facts["master_length_s"], 3),
            duck_db=DUCK_DB, score_jobs=len(parts))
    return True


def work(run):
    """The engine's turn (ledger.py). True while this part changed something this beat."""
    order = getattr(run, "order", None) or {}
    if order.get("video") != "tv":
        return False
    sound = Path(run.folder) / "sound"
    going = False
    waiting = [item for item in list(run.items.values())
               if item["kind"] == "text" and item["status"] == "todo"
               and item["id"].startswith("script-") and item["id"][7:].isdigit()
               and not item.get("brief")]
    if waiting:
        try:
            brief = script_brief(order.get("length_s"))
        except (TypeError, ValueError):
            brief = None
        if brief:
            for item in waiting:
                run.note(item["id"], brief=brief)
            going = True
    track = run.items.get("voice-track")
    if track is not None and track["status"] == "ready":
        try:
            going = _voice_stage(run, track, sound) or going
        except VoiceListError as why:
            if _note_if(run, "voice-track", error=str(why)):
                run.log("tv_drama", stage="no_voice_list", why=str(why))
                going = True
    mix = run.items.get("mix")
    if mix is not None and mix["status"] == "ready":
        going = _mix_stage(run, mix, sound) or going
    return going
