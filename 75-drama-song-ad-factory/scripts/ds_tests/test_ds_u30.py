#!/usr/bin/env python3
"""U30: TV-style drama (scripts/core/engine/tv_drama.py).

Covers R-SCORE-1 to R-SCORE-5:
  R-SCORE-1  the script is scenes and lines; a 60-second script is 120 to 160 spoken words
  R-SCORE-2  one voice per character across scenes, one call and one file per line, all calls
             queued together, voice track = sum of line lengths and planned gaps within 0.05 s
  R-SCORE-3  score request is instrumental with no lyrics; "No music" sends zero Suno jobs and
             the run still delivers; one score up to 2 minutes, one per act above
  R-SCORE-4  music is 12 dB or more under speech wherever speech plays, and comes back in gaps
  R-SCORE-5  sound/words.json lines match the voice track within 0.05 s, word times are spread
             evenly with approx: true, master = voice track + 1 s tail; an 80-second script is
             trimmed and only changed lines are voiced again (2 rounds at most)

Free: the real engine talks to the fake KIE on this computer; every voice and score file is a
small WAV the test makes. Nothing is spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u30.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import collections
import functools
import io
import json
import math
import sys
import threading
import time
import wave
from array import array
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import ledger, tv_drama                                   # noqa: E402
from engine.testing.fake_kie import FakeKie                           # noqa: E402

RATE = 8000
VOICE_FREQ = 440
SCORE_FREQ = 880
TONE_AMP = 4000


# ── small audio helpers ─────────────────────────────────────────────────────

@functools.lru_cache(maxsize=None)
def wav_bytes(seconds, freq=VOICE_FREQ, amp=TONE_AMP):
    """A 16-bit mono PCM WAV of a pure tone, as bytes for the fake KIE to hand back."""
    frames = int(round(float(seconds) * RATE))
    samples = array("h", [int(round(amp * math.sin(2 * math.pi * freq * i / RATE)))
                          for i in range(frames)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(RATE)
        writer.writeframes(samples.tobytes())
    return buf.getvalue()


def read_wav(path):
    """(samples, rate, channels) of a 16-bit PCM WAV."""
    with wave.open(str(path), "rb") as reader:
        channels, rate = reader.getnchannels(), reader.getframerate()
        raw = reader.readframes(reader.getnframes())
    samples = array("h")
    samples.frombytes(raw)
    return samples, rate, channels


def duration_s(path):
    with wave.open(str(path), "rb") as reader:
        return reader.getnframes() / float(reader.getframerate())


def tone_amplitude(samples, rate, freq, start_s, seconds=0.25, channels=1):
    """Amplitude of one frequency in a 0.25 s window (whole cycles at 440 and 880 Hz)."""
    first, count = int(round(start_s * rate)), int(round(seconds * rate))
    window = samples[first * channels:(first + count) * channels:channels]
    w = 2 * math.pi * freq / rate
    re = sum(value * math.cos(w * i) for i, value in enumerate(window))
    im = sum(value * math.sin(w * i) for i, value in enumerate(window))
    return 2.0 * math.hypot(re, im) / max(1, len(window))


def rms(samples, first_s, seconds, rate):
    first = int(round(first_s * rate))
    window = samples[first:first + int(round(seconds * rate))]
    if not window:
        return 0.0
    return math.sqrt(sum(v * v for v in window) / float(len(window)))


# ── script builders ─────────────────────────────────────────────────────────

def line_words(tag, count):
    """`count` unique spoken words, tagged so each line's text is distinct."""
    head = tag + "tok"
    rest = ["w%d" % n for n in range(max(0, count - 1))]
    return " ".join([head] + rest)


def make_script(line_counts, speakers=("MAYA", "JOEL"), gaps=None, acts=None):
    """A script whose lines have the given word counts and planned gaps."""
    gaps = list(gaps) if gaps is not None else [0.0] * len(line_counts)
    scenes, n = [], 0
    per_scene = max(1, len(line_counts))
    for scene_no in range(1, per_scene + 1):
        row = {"heading": "INT. ROOM %d - DAY" % scene_no,
               "act": (acts[scene_no - 1] if acts else 1), "lines": []}
        for k in range(1):
            if n >= len(line_counts):
                break
            word_count = line_counts[n]
            row["lines"].append({
                "id": "L%03d" % (n + 1),
                "speaker": speakers[n % len(speakers)],
                "words": line_words("l%02d" % (n + 1), word_count),
                "feeling": "quiet" if n % 2 == 0 else "tense",
                "gap_s": gaps[n],
            })
            n += 1
        if row["lines"]:
            scenes.append(row)
    return {"title": "A small drama", "scenes": scenes}


def script_text(doc):
    return json.dumps(doc, ensure_ascii=False)


# ── the fake run ────────────────────────────────────────────────────────────

class SlowKie(FakeKie):
    """The fake KIE, holding each createTask open long enough to see calls at once."""

    def __init__(self, hold=0.05):
        super().__init__()
        self.hold = hold
        self.active = self.most_active = 0

    def _create(self, asked):
        with self.lock:
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            if self.hold:
                time.sleep(self.hold)
            return super()._create(asked)
        finally:
            with self.lock:
                self.active -= 1


class FakeSender:
    """The engine's sender stand-in: sends every ready KIE item side by side and lands files."""

    def __init__(self, kie):
        self.kie = kie
        self.batches = []

    def work(self, run):
        busy = False
        for name, item in list(run.items.items()):
            if item["kind"] not in ledger.KIE_KINDS:
                continue
            if item["status"] == "sent":
                busy = True
                job = item["jobs"][-1]
                job_info = self.kie._info(job["task_id"])["data"]
                if job_info.get("state") == "success":
                    made = self.kie.jobs[job["task_id"]]
                    dest = run.folder / "made" / name / (
                        job["task_id"] + "_0" + str(made.get("ext", ".bin")))
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(made["data"])
                    run.land(name, file=str(dest), cost=made.get("credits") or 0.0)
            elif item["status"] == "sending":
                busy = True
        ready = [(name, item["request"]) for name, item in list(run.items.items())
                 if item["kind"] in ledger.KIE_KINDS and item["status"] == "ready"
                 and item.get("request")]
        if ready:
            busy = True
            self.batches.append([name for name, _ in ready])
            barrier = threading.Barrier(len(ready))
            failures = []

            def send_one(name, request):
                try:
                    barrier.wait(timeout=10)
                    run.send(name, lambda: self.kie._create(request)["data"]["taskId"])
                except Exception as why:                       # noqa: BLE001
                    failures.append(why)

            threads = [threading.Thread(target=send_one, args=(name, request))
                       for name, request in ready]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
            if failures:
                raise failures[0]
        return busy


class FakeTrimWriter:
    """The script writer's stand-in: hands back each queued trim revision in turn."""

    def __init__(self, replies=()):
        self.replies = list(replies)

    def work(self, run):
        going = False
        for name, item in list(run.items.items()):
            if (item["kind"] == "text" and name.startswith("script-trim-")
                    and item["status"] == "todo" and run.can_start(item)):
                if not self.replies:
                    continue
                text = self.replies.pop(0)
                path = run.folder / "words" / (name + ".txt")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                run.move(name, "writing")
                run.land(name, file=str(path))
                going = True
        return going


class TvStudio:
    """A TV-drama sound run on the real ledger, with the real tv_drama part and a fake KIE."""

    def __init__(self, tmp_path, monkeypatch, script, order=None, music=False,
                 line_rules=(), score_wav=None, trim_replies=(), hold=0.05, name="run"):
        self.patch = monkeypatch
        self.folder = (tmp_path / name).resolve()
        monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
        self.kie = SlowKie(hold=hold)
        for match, data in line_rules:
            self.kie.on(match, data=data, ext=".wav")
        if score_wav is not None:
            self.kie.on("ai-music-api/generate", data=score_wav, ext=".wav")
        words = self.folder / "words"
        words.mkdir(parents=True, exist_ok=True)
        self.script_path = words / "script-01.txt"
        self.script_path.write_text(script if isinstance(script, str) else script_text(script),
                                    encoding="utf-8")
        self.order = dict({"video": "tv", "length_s": 60, "music": music,
                           "script_item": "script-01"}, **(order or {}))
        items = [
            {"id": "script-01", "kind": "text", "note": "The story and words", "waits_for": []},
            {"id": "voice-track", "kind": "cut", "note": "All the spoken lines on one track",
             "waits_for": ["script-01"], "counted": False},
        ]
        if music:
            items += [
                {"id": "score-01", "kind": "sound", "note": "The music under the voices",
                 "waits_for": ["voice-track"]},
                {"id": "mix", "kind": "cut", "note": "The voices and the music together",
                 "waits_for": ["voice-track", "score-01"], "counted": False},
            ]
        self.run = ledger.start(self.folder, self.order, items)
        self.run.move("script-01", "writing")
        self.run.land("script-01", file=str(self.script_path))
        self.run.move("script-01", "checked", "done")
        self.sender = FakeSender(self.kie)
        self.trim = FakeTrimWriter(trim_replies)
        self.until = time.monotonic() + 120

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.kie.close()

    def guard(self, run):
        assert time.monotonic() < self.until, "the TV run never ended"
        return False

    def engine(self):
        parts = [tv_drama.work, self.trim.work, self.sender.work, self.guard]
        self.patch.setattr(ledger, "_workers", lambda: parts)
        told = ledger.engine(time.time, lambda s: time.sleep(0.004))
        assert told is not None and "error" not in told.get(str(self.folder), {}), told
        return ledger.Ledger(self.folder)


def ledger_lines(folder):
    return [json.loads(raw) for raw in
            (Path(folder) / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if raw]


def voice_sends(kie):
    return [s for s in kie.sends if s["model"] == tv_drama.MODEL_VOICE]


def score_sends(kie):
    return [s for s in kie.sends if s["model"] == tv_drama.MODEL_SCORE]


# ── U30-A1  R-SCORE-1 ───────────────────────────────────────────────────────

def test_u30_a1_r_score_1_script_is_scenes_and_lines():
    good = make_script([10] * 14)                       # 140 words for 60 seconds
    script = tv_drama.parse_script(script_text(good))
    lines = tv_drama.script_lines(script)
    assert len(lines) == 14
    assert script["title"] == "A small drama"
    for line in lines:
        assert line["speaker"] and line["words"] and line["feeling"]
        assert line["scene"] and line["act"] and line["gap_s"] >= 0
    assert tv_drama.script_words(script) == 140
    assert tv_drama.check_script_length(script, 60) == []

    # the 60-second word budget: 120 to 160 spoken words
    for count, ok in ((120, True), (140, True), (160, True),
                      (119, False), (161, False)):
        doc = make_script([count])
        assert tv_drama.script_words(tv_drama.parse_script(script_text(doc))) == count
        problems = tv_drama.check_script_length(tv_drama.parse_script(script_text(doc)), 60)
        assert (problems == []) is ok, (count, problems)
        if not ok:
            assert "120" in problems[0] and "160" in problems[0]

    # every line needs a speaker, the words and a feeling
    for missing in ("speaker", "words", "feeling"):
        broken = make_script([120])
        del broken["scenes"][0]["lines"][0][missing]
        with pytest.raises(tv_drama.ScriptError):
            tv_drama.parse_script(script_text(broken))

    # a planted 90-second script's word budget follows the same 2.5 words a second rule
    assert tv_drama.check_script_length(tv_drama.parse_script(script_text(
        make_script([225]))), 90) == []
    assert tv_drama.check_script_length(tv_drama.parse_script(script_text(
        make_script([100]))), 90) != []
    brief = tv_drama.script_brief(60)
    assert "120" in brief and "160" in brief and "speaker" in brief and "feeling" in brief


def test_u30_a1_r_score_1_todo_script_items_carry_the_brief_after_work(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    items = [
        {"id": "bible", "kind": "text", "note": "The story", "waits_for": []},
        {"id": "script-01", "kind": "text", "note": "The script, version 1",
         "waits_for": ["bible"]},
        {"id": "script-02", "kind": "text", "note": "The script, version 2",
         "waits_for": ["bible"], "brief": "keep me"},
        {"id": "script-trim-01", "kind": "text", "note": "Trim", "waits_for": []},
        {"id": "voice-track", "kind": "cut", "note": "All the spoken lines on one track",
         "waits_for": ["script-01"], "counted": False},
    ]
    run = ledger.start((tmp_path / "brief-run"), {"video": "tv", "length_s": 60}, items)
    assert run.items["script-01"]["status"] == "todo" and not run.items["script-01"].get("brief")

    assert tv_drama.work(run) is True
    assert run.items["script-01"]["brief"] == tv_drama.script_brief(60)
    assert "120" in run.items["script-01"]["brief"]
    assert run.items["script-02"]["brief"] == "keep me"          # an existing brief stands
    assert not run.items["script-trim-01"].get("brief")          # trim items are not script-NN
    assert not run.items["bible"].get("brief")

    assert tv_drama.work(run) is False                           # nothing left to set
    assert run.items["script-01"]["brief"] == tv_drama.script_brief(60)


# ── U30-A2  R-SCORE-2 ───────────────────────────────────────────────────────

def test_u30_a2_r_score_2_one_voice_per_character_one_file_per_line(tmp_path, monkeypatch):
    info = tv_drama.voice_model()
    assert info["max_chars"] == 5000 and len(info["voices"]) >= 2
    with pytest.raises(ValueError):                     # one call takes at most 5,000 characters
        tv_drama.voice_request({"id": "L999", "words": "x" * 5001}, info["voices"][0], info)

    # three scenes, two characters, one voice each kept for the whole run
    doc = {
        "title": "The Kitchen",
        "scenes": [
            {"heading": "INT. KITCHEN - NIGHT", "act": 1, "lines": [
                {"id": "L001", "speaker": "MAYA", "words": "l01tok one two three four",
                 "feeling": "quiet", "gap_s": 0.5},
                {"id": "L002", "speaker": "JOEL", "words": "l02tok five six seven",
                 "feeling": "tense", "gap_s": 0.3},
            ]},
            {"heading": "EXT. PORCH - NIGHT", "act": 1, "lines": [
                {"id": "L003", "speaker": "MAYA", "words": "l03tok eight nine ten eleven",
                 "feeling": "warm", "gap_s": 0.4},
            ]},
            {"heading": "INT. CAR - NIGHT", "act": 2, "lines": [
                {"id": "L004", "speaker": "JOEL", "words": "l04tok twelve thirteen",
                 "feeling": "angry", "gap_s": 0.2},
                {"id": "L005", "speaker": "MAYA", "words": "l05tok fourteen fifteen",
                 "feeling": "sad", "gap_s": 0.0},
            ]},
        ],
    }
    durations = {"l01tok": 1.0, "l02tok": 1.5, "l03tok": 2.0, "l04tok": 0.8, "l05tok": 1.2}
    rules = [("l%02dtok" % n, wav_bytes(durations["l%02dtok" % n])) for n in range(1, 6)]
    gaps = [0.5, 0.3, 0.4, 0.2, 0.0]
    expected_track = sum(durations.values()) + sum(gaps)       # 7.9 s
    with TvStudio(tmp_path, monkeypatch, doc, order={"length_s": round(expected_track + 1.0, 3)},
                  music=False, line_rules=rules, hold=0.25) as studio:
        end = studio.engine()
        sends, most = voice_sends(studio.kie), studio.kie.most_active
        final_voice = {name: item for name, item in end.items.items()
                       if name.startswith("voice-") and item["kind"] == "sound"}

    assert end.finished()
    assert len(sends) == 5                                     # one call per line
    assert most >= 5, "all line calls go at once (most open was %d)" % most
    assert len(studio.sender.batches[0]) == 5                  # every line was ready together
    # every line its own file
    files = [item["file"] for item in final_voice.values()]
    assert len(files) == 5 and len(set(files)) == 5
    assert all(Path(path).is_file() and Path(path).suffix == ".wav" for path in files)

    # one voice id per character across all scenes, and different characters differ
    per_speaker = collections.defaultdict(set)
    texts = []
    for send in sends:
        dialogue = send["input"]["dialogue"]
        assert send["model"] == "elevenlabs/text-to-dialogue-v3"
        assert isinstance(dialogue, list) and len(dialogue) == 1   # one line in this call
        assert set(dialogue[0]) == {"text", "voice"}
        assert dialogue[0]["voice"] in info["voices"]
        speaker = None
        for line in tv_drama.script_lines(tv_drama.parse_script(script_text(doc))):
            if line["words"] == dialogue[0]["text"]:
                speaker = line["speaker"]
        assert speaker is not None
        per_speaker[speaker].add(dialogue[0]["voice"])
        texts.append(dialogue[0]["text"])
    assert set(per_speaker) == {"MAYA", "JOEL"}
    for speaker, seen in per_speaker.items():
        assert len(seen) == 1, (speaker, seen)
    assert per_speaker["MAYA"] != per_speaker["JOEL"]
    assert sorted(texts) == sorted(line["words"] for line in
                                   tv_drama.script_lines(tv_drama.parse_script(script_text(doc))))

    # the voice track's length = sum of line lengths and planned gaps, within 0.05 s
    track = Path(end.items["voice-track"]["file"])
    assert track.is_file()
    assert abs(duration_s(track) - expected_track) <= 0.05
    # each line sits where the script plans it: tone inside, silence in each gap
    samples, rate, channels = read_wav(track)
    start = 0.0
    for index, name in enumerate(("l01", "l02", "l03", "l04", "l05")):
        dur, gap = durations[name + "tok"], gaps[index]
        assert tone_amplitude(samples, rate, VOICE_FREQ, start + min(0.3, dur / 2)) > 1500
        if gap >= 0.25:
            assert rms(samples, start + dur + gap / 2 - 0.05, 0.1, rate) < 100
        start += dur + gap


# ── U30-A3  R-SCORE-3 ───────────────────────────────────────────────────────

def test_u30_a3_r_score_3_score_request_and_no_music(tmp_path, monkeypatch):
    style = "tense piano and strings, slow build"
    req = tv_drama.score_request(42.5, style, "V6_1")
    assert req["model"] == "ai-music-api/generate"
    inputs = req["input"]
    assert inputs["instrumental"] is True
    assert "lyrics" not in inputs and not inputs.get("lyrics")
    assert inputs["duration"] == 42.5
    assert inputs["style"] == style
    assert inputs["custom_mode"] is True and inputs["model"] == "V6_1"

    # one score up to 2 minutes; one per act above that
    short = {"track_length_s": 90.0, "placements": [{"act": 1, "start": 0.0, "end": 90.0}]}
    exact = {"track_length_s": 120.0, "placements": [{"act": 1, "start": 0.0, "end": 120.0}]}
    over = {"track_length_s": 121.0, "placements": [{"act": 1, "start": 0.0, "end": 121.0}]}
    assert len(tv_drama.score_requests(short, {"music": True})) == 1
    assert len(tv_drama.score_requests(exact, {"music": True})) == 1
    assert len(tv_drama.score_requests(over, {"music": True})) == 2
    long_script = make_script([10] * 12, acts=[1] * 4 + [2] * 4 + [3] * 4)
    placements, start = [], 0.0
    for line in tv_drama.script_lines(tv_drama.parse_script(script_text(long_script))):
        placements.append(dict(line, start=start, end=start + 15.0))
        start += 15.0
    long_layout = {"track_length_s": start, "placements": placements}      # 180 s, three acts
    jobs = tv_drama.score_requests(long_layout, {"music": True, "score_style": style})
    assert [job["item"] for job in jobs] == ["score-01", "score-02", "score-03"]
    assert abs(sum(job["duration_s"] for job in jobs) - 180.0) <= 0.05
    for job in jobs:
        assert job["request"]["input"]["instrumental"] is True
        assert "lyrics" not in job["request"]["input"]
    assert tv_drama.score_requests(short, {"music": False}) == []
    assert tv_drama.score_requests(long_layout, {"music": False}) == []

    # fake run, music ON: one Suno request, instrumental, no lyrics, duration = voice track
    doc = make_script([5, 5], gaps=[0.5, 0.0])
    track_len = 10.5
    rules = [("l01tok", wav_bytes(5.0)), ("l02tok", wav_bytes(5.0))]
    with TvStudio(tmp_path, monkeypatch, doc, music=True,
                  order={"length_s": round(track_len + 1.0, 3), "score_style": style,
                         "score_model": "V6_1"},
                  line_rules=rules, score_wav=wav_bytes(track_len, SCORE_FREQ),
                  name="run-music") as studio:
        end = studio.engine()
        suno = score_sends(studio.kie)
        voice_track_len = duration_s(Path(end.items["voice-track"]["file"]))
    assert end.finished() and end.items["mix"]["status"] == "done"
    assert len(suno) == 1
    asked = suno[0]["input"]
    assert suno[0]["model"] == "ai-music-api/generate"
    assert asked["model"] == "V6_1"
    assert asked["instrumental"] is True
    assert "lyrics" not in asked and not asked.get("lyrics")
    assert asked["style"] == style
    assert abs(asked["duration"] - voice_track_len) <= 0.05
    assert asked["duration"] <= 120.0
    assert abs(asked["duration"] - track_len) <= 0.05

    # fake run, "No music": zero Suno jobs, voice track alone is the master, run still delivers
    doc2 = make_script([4, 4], gaps=[0.4, 0.0])
    rules2 = [("l01tok", wav_bytes(2.0)), ("l02tok", wav_bytes(2.0))]
    with TvStudio(tmp_path, monkeypatch, doc2, music=False,
                  order={"length_s": 5.4}, line_rules=rules2, name="run-no-music") as studio:
        end2 = studio.engine()
        assert score_sends(studio.kie) == []
        assert studio.kie.accepted("ai-music-api/generate") == 0
        assert "score-01" not in end2.items and "mix" not in end2.items
        assert end2.finished()
        master = Path(end2.items["voice-track"]["file"]).parent / "master.wav"
        assert master.is_file()
        voice_len = duration_s(Path(end2.items["voice-track"]["file"]))
        master_len = duration_s(master)
    assert abs(voice_len - 4.4) <= 0.05
    assert abs(master_len - (voice_len + 1.0)) <= 0.05


# ── U30-A4  R-SCORE-4 ───────────────────────────────────────────────────────

def test_u30_a4_r_score_4_music_is_ducked_under_every_line(tmp_path, monkeypatch):
    doc = make_script([5, 5], gaps=[0.6, 0.0])
    track_len = 10.6                                       # 5.0 + 0.6 + 5.0
    rules = [("l01tok", wav_bytes(5.0)), ("l02tok", wav_bytes(5.0))]
    score_data = wav_bytes(track_len, SCORE_FREQ)
    with TvStudio(tmp_path, monkeypatch, doc, music=True,
                  order={"length_s": round(track_len + 1.0, 3)},
                  line_rules=rules, score_wav=score_data, name="mix-run") as studio:
        end = studio.engine()
        sound = studio.folder / "sound"
        words = json.loads((sound / "words.json").read_text(encoding="utf-8"))
        lines = words["lines"]
        master_samples, rate, channels = read_wav(sound / "master.wav")
        # planted: the same mix with no ducking must measure below the 12 dB floor
        voicing = json.loads((sound / "voicing.json").read_text(encoding="utf-8"))
        span = voicing["score_spans"][0]
        noduck_path = tmp_path / "no-duck.wav"
        tv_drama.mix_master(sound / "voice-track.wav",
                            [{"file": end.items[span["item"]]["file"],
                              "start_s": span["start_s"], "end_s": span["end_s"]}],
                            voicing["lines"], noduck_path, duck_db=0.0, tail_s=1.0)
        noduck, rate2, _ = read_wav(noduck_path)

    assert end.finished() and end.items["mix"]["status"] == "done"
    assert end.items["mix"]["file"].endswith("sound/master.wav")
    assert abs(duration_s(sound / "master.wav") - (track_len + 1.0)) <= 0.05
    assert len(lines) == 2

    # speech windows: middle of each line; gap window: middle of the gap between them
    speech = [lines[0]["start"] + 1.0, lines[1]["start"] + 1.0]
    gap_start = lines[0]["end"] + 0.15
    voice_amp = [tone_amplitude(master_samples, rate, VOICE_FREQ, at, channels=channels)
                 for at in speech]
    music_in_speech = [tone_amplitude(master_samples, rate, SCORE_FREQ, at, channels=channels)
                       for at in speech]
    music_in_gap = tone_amplitude(master_samples, rate, SCORE_FREQ, gap_start,
                                  channels=channels)
    assert all(amp > 1500 for amp in voice_amp)
    # "music drops at least 12 dB under any speech": against its own gap level
    for at, amp in zip(speech, music_in_speech):
        drop = 20.0 * math.log10(max(music_in_gap, 1.0) / max(amp, 1e-9))
        assert drop >= 12.0, "music is only %.2f dB under speech at %.2f s" % (drop, at)
    # and against the speech itself, which is what the client hears
    for voice, music in zip(voice_amp, music_in_speech):
        assert 20.0 * math.log10(max(voice, 1.0) / max(music, 1e-9)) >= 12.0
    # comes back up in the gap: within 5 percent of the source music level
    assert abs(music_in_gap - TONE_AMP) / float(TONE_AMP) <= 0.05
    # tail is silence
    tail = master_samples[int(round((track_len + 0.25) * rate)):]
    assert tail and max(abs(v) for v in tail) < 10

    # planted no-duck mix fails the same measurement (the test can go red)
    gap_nd = tone_amplitude(noduck, rate2, SCORE_FREQ, gap_start)
    speech_nd = tone_amplitude(noduck, rate2, SCORE_FREQ, speech[0])
    drop_nd = 20.0 * math.log10(max(gap_nd, 1.0) / max(speech_nd, 1e-9))
    assert drop_nd < 12.0, drop_nd


# ── U30-A5  R-SCORE-5 ───────────────────────────────────────────────────────

def test_u30_a5_r_score_5_words_json_matches_voice_track(tmp_path, monkeypatch):
    counts = [30, 30, 30, 30, 30]                           # 150 spoken words for 60 seconds
    gaps = [0.25, 0.25, 0.25, 0.25, 0.0]
    doc = make_script(counts, gaps=gaps, acts=[1, 1, 1, 2, 2])
    durations = [11.8, 11.6, 11.8, 11.6, 11.2]              # 58.0 + 1.0 gaps + 1.0 tail = 60
    rules = [("l%02dtok" % n, wav_bytes(durations[n - 1])) for n in range(1, 6)]
    with TvStudio(tmp_path, monkeypatch, doc, music=False, order={"length_s": 60},
                  line_rules=rules, name="words-run") as studio:
        end = studio.engine()
        sound = studio.folder / "sound"
        words = json.loads((sound / "words.json").read_text(encoding="utf-8"))
        master_samples, rate, _ = read_wav(sound / "master.wav")
        track_samples, track_rate, _ = read_wav(sound / "voice-track.wav")
        trimmed = [name for name in end.items if name.startswith("script-trim-")]

    assert end.finished()
    assert trimmed == []                                    # 60 s fits within 10 percent

    # every line has its speaker, start and end taken from where it sits on the voice track
    assert words["source"] == "tv-drama-voice-track" and words["approx"] is True
    assert len(words["lines"]) == 5
    start = 0.0
    all_words = []
    nested_words = []
    for n, (line, dur, gap) in enumerate(zip(words["lines"], durations, gaps), 1):
        want_start, want_end = start, start + dur
        assert abs(line["start"] - want_start) <= 0.05, (n, line["start"], want_start)
        assert abs(line["end"] - want_end) <= 0.05, (n, line["end"], want_end)
        assert line["speaker"] in ("MAYA", "JOEL") and line["feeling"]
        # the audio itself: tone inside the line, silence in the planned gap after it
        assert tone_amplitude(track_samples, track_rate, VOICE_FREQ,
                              line["start"] + min(0.3, dur / 2)) > 1500
        if gap >= 0.25:
            assert rms(track_samples, line["end"] + gap / 2 - 0.05, 0.1, track_rate) < 100
        # word times inside the line are spread evenly and marked approx: true
        tokens = line["text"].split()
        assert len(line["words"]) == len(tokens) == counts[n - 1]
        step = (line["end"] - line["start"]) / len(tokens)
        for k, word in enumerate(line["words"]):
            assert word["word"] == tokens[k]
            assert word["approx"] is True
            assert abs(word["start"] - (line["start"] + k * step)) <= 0.002
            assert abs(word["end"] - (line["start"] + (k + 1) * step)) <= 0.002
            assert word["speaker"] == line["speaker"] and word["line"] == line["line"]
            nested_words.append(dict(word))
        all_words.extend(line["words"])
        start = want_end + gap
    assert len(words["words"]) == 150 and len(all_words) == 150
    assert words["words"] == nested_words

    # master = voice track + 1-second tail, and the video follows it
    track_len = duration_s(sound / "voice-track.wav")
    master_len = duration_s(sound / "master.wav")
    assert abs(track_len - 59.0) <= 0.05
    assert abs(master_len - (track_len + 1.0)) <= 0.05
    assert abs(master_len - 60.0) <= 0.05
    tail = master_samples[int(round(track_len * rate)) + int(round(0.1 * rate)):]
    assert max(abs(v) for v in tail) < 10


def test_u30_a5_r_score_5_eighty_seconds_is_trimmed_only_changed_lines_voiced_again(
        tmp_path, monkeypatch):
    old_counts = [11] * 12                                 # 132 words planned for 60 seconds
    old_gaps = [0.1] * 10 + [0.0, 0.0]
    old = make_script(old_counts, gaps=old_gaps)
    # the fake KIE gives every line 6.5 s: 78 + 1.0 gaps + 1.0 tail = 80 s, outside 10 percent
    old_rules = [("l%02dtok" % n, wav_bytes(6.5)) for n in range(1, 13)]

    new_doc = {"title": "A small drama", "scenes": [
        {"heading": "INT. ROOM 1 - DAY", "act": 1, "lines": [
            dict(old["scenes"][n]["lines"][0]) for n in range(8)
        ] + [{"id": "L009", "speaker": "MAYA", "words": "l99tok a shorter closing line",
              "feeling": "warm", "gap_s": 0.2}]}]}
    new_rules = old_rules + [("l99tok", wav_bytes(6.0))]
    # first 8 lines: 52 s; changed line: 6 s; gaps 0.8 + 0.2; tail 1 s = 60 s
    with TvStudio(tmp_path, monkeypatch, old, music=False, order={"length_s": 60},
                  line_rules=new_rules, trim_replies=[script_text(new_doc)],
                  name="trim-run") as studio:
        end = studio.engine()
        sends = voice_sends(studio.kie)
        sound = studio.folder / "sound"
        words = json.loads((sound / "words.json").read_text(encoding="utf-8"))
        voicing = json.loads((sound / "voicing.json").read_text(encoding="utf-8"))
        log = [line for line in ledger_lines(studio.folder) if line.get("event") == "tv_drama"]

    assert end.finished()
    assert end.items["script-trim-01"]["status"] == "done"
    assert "Round 1" in end.items["script-trim-01"]["brief"]
    assert end.items["voice-track"]["trim_round"] == 1
    assert end.items["voice-track"]["price_rework"] is False
    # only the changed line was voiced again: 12 first calls + 1 changed call, nothing twice
    texts = collections.Counter(s["input"]["dialogue"][0]["text"] for s in sends)
    assert len(sends) == 13, len(sends)
    for n in range(1, 9):
        assert texts[tv_drama.script_lines(tv_drama.parse_script(script_text(old)))[n - 1]
                     ["words"]] == 1
    assert texts["l99tok a shorter closing line"] == 1
    assert all(v == 1 for v in texts.values())
    # old lines that were cut were not voiced again; unchanged files were reused
    assert len(words["lines"]) == 9
    old_items = [line["item"] for line in voicing["lines"][:8]]
    assert all(name.startswith("voice-") and not name.startswith("voice-t")
               for name in old_items)
    assert voicing["lines"][8]["item"].startswith("voice-t1-")
    assert len([name for name in end.items if name.startswith("voice-t1-")]) == 1
    assert abs(duration_s(sound / "master.wav") - 60.0) <= 0.05
    assert any(line.get("stage") == "trim_requested" and line.get("item") == "script-trim-01"
               for line in log)


def test_u30_a5_r_score_5_two_rounds_at_most_then_real_length_is_used(tmp_path, monkeypatch):
    # every voiced line comes out at 19.5 s: 78 + 1.0 + 1.0 = 80 s for a 60-second order
    doc = make_script([8, 8, 8, 8], gaps=[0.25, 0.25, 0.25, 0.25])
    rules = [("l%02dtok" % n, wav_bytes(19.5)) for n in range(1, 5)]
    same = script_text(doc)
    with TvStudio(tmp_path, monkeypatch, doc, music=False, order={"length_s": 60},
                  line_rules=rules, trim_replies=[same, same], name="cap-run") as studio:
        end = studio.engine()
        sends = voice_sends(studio.kie)
        sound = studio.folder / "sound"
        log = [line for line in ledger_lines(studio.folder) if line.get("event") == "tv_drama"]

    assert end.finished()
    trim_items = sorted(name for name in end.items if name.startswith("script-trim-"))
    assert trim_items == ["script-trim-01", "script-trim-02"]
    assert end.items["voice-track"]["trim_round"] == 2
    assert end.items["voice-track"]["price_rework"] is True
    assert abs(end.items["voice-track"]["real_length_s"] - 80.0) <= 0.05
    assert abs(duration_s(sound / "master.wav") - 80.0) <= 0.05
    assert len(sends) == 4                                 # unchanged lines reused each round
    assert any(line.get("stage") == "master_sound" and line.get("price_rework") is True
               for line in log)
