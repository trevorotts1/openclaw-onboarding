#!/usr/bin/env python3
"""loudness.py -- the one audio-loudness helper for the celebration video.

Why this exists (Order 4, decision C, 2026-12-08): the H3 celebration video had
sound but it was too quiet to hear on a phone (mean about -40 dB). Every
celebration video is now mastered to normal phone loudness BEFORE it is sent.

The target is -16 LUFS integrated measured over the WHOLE program. loudnorm's
start-of-stream "input_i" is NOT used for verification, because on this clip it
reported about -9 LUFS while the program mean was -40 dB: a trailer is not the
program. Verification re-measures the finished file with ebur128.

  measure : ffmpeg -af ebur128 -f null -    -> whole-file I (LUFS), LRA (LU), true peak (dBFS)
  filter  : loudnorm two-pass, linear=true (no pumping), TP -1.5, LRA 11
  verify  : status "measured" only when the file is readable and I lands in band;
            "unmeasured" names why. No consumer may treat unmeasured as pass.

CLI:
  loudness.py measure <media>                       -> JSON on stdout
  loudness.py filter  <loudnorm-json-or-media> ...  -> loudnorm filter string on stdout
  loudness.py ffmpeg-version-json                   -> {"has_loudnorm": bool, ...}
  loudness.py verify  <reference-media> <result-media> -> JSON verdict on stdout

Env: ZHC_AUDIO_TARGET_LUFS (default -16). Nothing here prints a secret.
"""
import json
import os
import re
import shutil
import subprocess
import sys

TARGET = float(os.environ.get("ZHC_AUDIO_TARGET_LUFS", "-16"))
# ORDER 4 (decision C): the spec's acceptance is within 1 LU of -16, so the band
# is exactly that. A looser band (1.5) would pass a file the spec calls out of
# range -- a false green. Codec differences inside 1 LU are already covered.
BAND_TOLERANCE = 1.0
LRA = 11
TRUE_PEAK = -1.5
_LUFS_RE = re.compile(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
_LRA_RE = re.compile(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU")
_TP_RE = re.compile(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")


def _tool(name):
    return shutil.which(name)


def measure(path):
    """Whole-program ebur128 measurement. Returns a dict; never raises on a bad file."""
    out = {"path": path, "status": "unmeasured", "reason": "", "integrated_lufs": None,
           "lra_lu": None, "true_peak_dbfs": None}
    ffmpeg = _tool("ffmpeg")
    if not ffmpeg:
        out["reason"] = "ffmpeg not found"
        return out
    if not (os.path.isfile(path) and os.path.getsize(path) > 0):
        out["reason"] = "file missing or empty"
        return out
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", path, "-af", "ebur128", "-f", "null", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, errors="replace")
    if proc.returncode != 0:
        out["reason"] = "ebur128 measurement failed (ffmpeg exit %d)" % proc.returncode
        return out
    tail = proc.stderr
    i = _LUFS_RE.findall(tail)
    lra = _LRA_RE.findall(tail)
    tp = _TP_RE.findall(tail)
    if not i:
        out["reason"] = "no integrated loudness in the ebur128 summary"
        return out
    out["integrated_lufs"] = float(i[-1])
    out["lra_lu"] = float(lra[-1]) if lra else None
    out["true_peak_dbfs"] = float(tp[-1]) if tp else None
    out["status"] = "measured"
    return out


def _loudnorm_json(raw):
    """Pull the last loudnorm JSON block out of an ffmpeg log."""
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", raw, re.DOTALL)
    if not matches:
        return None
    try:
        return json.loads(matches[-1])
    except ValueError:
        return None


def filter_for(measured):
    """Two-pass loudnorm filter string from a measure()-style dict."""
    return ("loudnorm=I=%s:LRA=%s:TP=%s:"
            "measured_I=%s:measured_LRA=%s:measured_TP=%s:measured_thresh=%s:"
            "offset=%s:linear=true:print_format=summary"
            % (TARGET, LRA, TRUE_PEAK,
               measured["input_i"], measured["input_lra"], measured["input_tp"],
               measured["input_thresh"], measured["target_offset"]))


def ffmpeg_version_json():
    ffmpeg = _tool("ffmpeg")
    out = {"present": bool(ffmpeg), "version": None, "has_loudnorm": False}
    if not ffmpeg:
        return out
    proc = subprocess.run([ffmpeg, "-hide_banner", "-version"], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                          errors="replace")
    first = (proc.stdout or "").splitlines()
    out["version"] = first[0] if first else None
    filt = subprocess.run([ffmpeg, "-hide_banner", "-filters"], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                          errors="replace")
    out["has_loudnorm"] = bool(re.search(r"^\s*\S+\s+loudnorm\s", filt.stdout or "", re.M))
    return out


def verify(reference_lufs, result_lufs):
    """Compare the result's whole-program loudness to the reference (normalizer)."""
    out = {"target": TARGET, "band": [TARGET - BAND_TOLERANCE, TARGET + BAND_TOLERANCE],
           "reference_lufs": reference_lufs, "result_lufs": result_lufs, "status": "fail",
           "reason": ""}
    if reference_lufs is None:
        out["reason"] = "reference loudness unmeasured"
        return out
    if result_lufs is None:
        out["reason"] = "result loudness unmeasured"
        return out
    lo, hi = out["band"]
    if not (lo <= result_lufs <= hi):
        out["reason"] = "result %.1f LUFS outside %.1f..%.1f" % (result_lufs, lo, hi)
        return out
    out["status"] = "pass"
    return out


def main(argv):
    if len(argv) < 2:
        sys.stderr.write("usage: loudness.py measure|filter|ffmpeg-version-json|verify <args>\n")
        return 2
    cmd = argv[1]
    if cmd == "measure":
        if len(argv) != 3:
            sys.stderr.write("usage: loudness.py measure <media>\n")
            return 2
        print(json.dumps(measure(argv[2])))
        return 0
    if cmd == "filter":
        if len(argv) != 3:
            sys.stderr.write("usage: loudness.py filter <loudnorm-json-file>\n")
            return 2
        with open(argv[2], "r", encoding="utf-8", errors="replace") as fh:
            data = _loudnorm_json(fh.read())
        if data is None:
            sys.stderr.write("no loudnorm JSON in %s\n" % argv[2])
            return 1
        print(filter_for(data))
        return 0
    if cmd == "ffmpeg-version-json":
        print(json.dumps(ffmpeg_version_json()))
        return 0
    if cmd == "verify":
        if len(argv) != 4:
            sys.stderr.write("usage: loudness.py verify <reference-media> <result-media>\n")
            return 2
        ref = measure(argv[2])
        res = measure(argv[3])
        verdict = verify(ref.get("integrated_lufs"), res.get("integrated_lufs"))
        verdict["reference"] = ref
        verdict["result"] = res
        print(json.dumps(verdict))
        return 0 if verdict["status"] == "pass" else 1
    sys.stderr.write("unknown command %r\n" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
