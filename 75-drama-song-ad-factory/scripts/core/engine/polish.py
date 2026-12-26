"""polish.py - the opening title, the lower-third, the captions and the end card.

R-JOIN-3  HyperFrames does it when it is installed, Remotion only when HyperFrames is missing and
          Remotion is there. With neither, FFmpeg burns plain captions and a plain end card and the
          client is told in one line. compose_layer/engine.py looks for the two, once a run, and the
          run lock (run.lock.json, "compose_engine") names the one it found.
R-JOIN-4  Captions come from the word times of sound/words.json, which a song and a TV drama both
          have. A caption starts on its first word. Words that never came are not captions.

Every join gets a `polish` item. It makes these in <run folder>/made/<item id>/ and lands with them:
    file            the video to deliver: the join's, with the title, the lower-third and the end card
    captioned       the same video with the captions too, or None when there are no word times
    engine          what drew them: hyperframes, remotion, ffmpeg-fallback, or None
    captions        how many captions there are
    says            the one line for the client, or None
Both videos start from the join's video.mp4: its pictures are the ones of working.mov, and its sound
goes over as it is, bit for bit, so the videos are as long as the join's, to the frame.

A renderer draws one see-through layer, twice as high as the video: the title, the lower-third and
the end card in the top half, the captions in the bottom half. So it draws once for both videos.
Each file is written under another name first and made again only when what it is made of changes.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import platform
import re
import shutil
import subprocess

from compose_layer import engine as composers
from compose_layer import wrapper
from delivery_audio import FASTSTART_ARGS

from . import decisions, eyes, join, ledger, meter, roads, song, timings

FPS = join.FPS
TITLE, NAME, CARD, WORDS = "title", "name", "card", "words"      # what is on the screen
PLAIN = (CARD, WORDS)          # what FFmpeg alone draws

PAUSE_S = 0.5                  # this long with no word starts a new caption
LONGEST = 32                   # letters in one caption
SHORTEST_S = 0.3               # words closer together than this share a caption
STAYS_S = 0.4                  # a caption stays this long after its last word, if there is room
TITLE_S, NAME_S = 3, 4
CARD_S, CARD_LEAST_S = 4.5, 3  # the end card waits for the last word, but not for longer than this

TRIES = 2                      # a renderer that breaks this often is left for the next way


# ── what is on the screen, and when ─────────────────────────────────────────

def captions(words, length_s):
    """R-JOIN-4: [{"start", "end", "text"}] of these words of words.json, one after the other."""
    rows = []
    for word in sorted(words, key=lambda w: w["start"]):
        text, last = _plain(word["word"]), rows[-1] if rows else None
        if not text or word["start"] >= length_s:
            continue
        if last and (word["start"] - last["start"] < SHORTEST_S or (
                word.get("line") == last["line"] and word["start"] - last["end"] < PAUSE_S
                and len(last["text"]) + len(text) < LONGEST)):
            last.update(text=last["text"] + " " + text, end=max(last["end"], word["end"]))
        else:
            rows.append(dict(word, text=text, line=word.get("line")))
    return [{"start": row["start"], "text": row["text"],
             "end": min(until, max(row["end"], row["start"] + SHORTEST_S) + STAYS_S)}
            for row, until in zip(rows, [r["start"] for r in rows[1:]] + [length_s])]


def _plain(text):
    """Any text on one line."""
    return " ".join(str(text).split())


def _asked(order, *names):
    """What the client typed for the first of these questions that has an answer, or ""."""
    answers = order.get("answers") if isinstance(order.get("answers"), dict) else {}
    for said in (told.get(name) for name in names for told in (order, answers)):
        if isinstance(said, str) and _plain(said).lower().rstrip(".") not in ("", "nothing yet"):
            return re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", said).strip()
    return ""


def _places(value):
    """Every place in a where answer: one, or several ticked at once."""
    if isinstance(value, str):
        return [one.strip() for one in re.split(r"[,;+]|\s+and\s+", value) if one.strip()]
    if isinstance(value, dict):
        return _places(value.get("text") or value.get("label") or value.get("value") or "")
    if isinstance(value, (list, tuple, set, frozenset)):
        return [one for item in value for one in _places(item)]
    return []


def _where(order):
    """The client's where-will-it-run answer from the order, or None (an order made before
    the question, or with no answer, keeps today's margins)."""
    if not isinstance(order, dict):
        return None
    answers = order.get("answers") if isinstance(order.get("answers"), dict) else {}
    for told in (answers, order):
        if told and "where" in told and _places(told.get("where")):
            return _places(told.get("where"))
    return None


def screen(order, doc, length_s, width, height):
    """Every text of the video: [{"role", "start", "end", "lines": [{"text", "size"}]}]. `doc` is
    what words.json holds."""
    look = _look(width, height, _where(order))
    usable = width - look["left_margin_px"] - look["right_margin_px"] \
        if "left_margin_px" in look else 0.9 * width

    def lines(share, *texts):
        """Smaller when it is long, and its longest word always fits inside the margins."""
        return [{"text": t, "size": int(min(
            share * min(width, height) * min(1, (24 / len(t)) ** 0.5),
            usable / (0.65 * max(map(len, t.split())))))} for t in texts if t]

    size, found = look["font_size_px"], captions(doc.get("words") or [], length_s)
    made = order.get("song") if isinstance(order.get("song"), dict) else {}
    title = _asked(order, "title") or _asked(made, "title") or _asked(doc, "title")
    # "The Reset Course, it helps moms": the name is what comes before the first mark
    name = re.split(r"[.,:;!?\n](?:\s|$)|\s-\s", _asked(order, "product_name", "offer"))[0].strip()
    if len(name) > 40 or re.match(r"(?i)https?:|www\.", name):
        name = ""
    texts = [{"role": WORDS, "start": c["start"], "end": c["end"],
              "lines": [dict(row, size=min(size, row["size"])) for row in lines(1, c["text"])]}
             for c in found]
    if title:
        texts.append({"role": TITLE, "start": 0, "end": min(TITLE_S, length_s / 4),
                      "lines": lines(0.13, title)})
    last = max((w["end"] for w in doc.get("words") or []), default=0)
    ends = max(length_s / 2, length_s - CARD_S, min(length_s - CARD_LEAST_S, last))
    card = lines(0.09, name or title, _asked(order, "action"),
                 re.sub(r"(?i)^https?://|/$", "", _asked(order, "link")))     # as people type it
    if card:
        texts.append({"role": CARD, "start": ends, "end": length_s, "lines": card})
    start = length_s * 3 / 4
    if name and min(start + NAME_S, ends) - start >= NAME_S / 2:
        texts.append({"role": NAME, "start": start, "end": min(start + NAME_S, ends),
                      "lines": lines(0.06, name)})
    return texts


def _look(width, height, where=None):
    """The look of the captions the owner chose: black on a white box, clear of an app's buttons.
    `where` is the order's where-will-it-run answer; without it, today's margins."""
    from final_assembler import captions_burn
    return captions_burn.caption_style(width, height, where=where)


# ── the pages the two renderers draw ────────────────────────────────────────

CSS = """body{margin:0}
#root{position:absolute;inset:0;font:700 40px/1.25 Inter,Arial,sans-serif;color:#fff;text-align:center}
.half{position:absolute;left:0;width:%(width)dpx;height:%(height)dpx;overflow:hidden}
.clip{position:absolute;left:%(left)dpx;right:%(right)dpx;white-space:pre-line}
.clip p{margin:0 0 .3em}
.title{top:%(top)dpx;text-shadow:0 .04em .3em rgba(0,0,0,.8)}
.name{bottom:%(above)dpx;text-align:left}
.name p{display:inline-block;padding:.2em .5em;background:rgba(0,0,0,.6);border-left:.15em solid #fff}
.card{inset:0;padding:0 %(pad)s;background:rgba(0,0,0,.6);display:flex;flex-direction:column;
justify-content:center}
.words{bottom:%(bottom)dpx}
.words p{display:inline-block;margin:0;padding:.1em .4em;background:#fff;color:#000;border-radius:.25em}
"""

HYPERFRAMES_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Polish</title>
<style>%s@keyframes in{from{opacity:0}}.title,.name,.card{animation:in .4s both}</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="%s" data-width="%d" \
data-height="%d" data-no-timeline>
%s
</div></body></html>
"""

REMOTION_PAGE = """import React from "react";
import {Composition, registerRoot, useCurrentFrame} from "remotion";
const job = %s;
const el = React.createElement;
const Layer = () => {
  const now = useCurrentFrame() / job.fps;
  return el("div", {id: "root"}, el("style", null, job.css), job.halves.map((texts, half) =>
    el("div", {key: half, className: "half", style: {top: half * job.height / 2}}, texts.filter(
      (t) => t.start <= now && now < t.end).map((t, n) => el("div", {
        key: n, className: "clip " + t.role, dangerouslySetInnerHTML: {__html: t.html},
        style: {opacity: t.role === "words" ? 1 : Math.min(1, (now - t.start) / 0.4)}})))));
};
registerRoot(() => el(Composition, {id: "layer", component: Layer, fps: job.fps, width: job.width,
  height: job.height, durationInFrames: job.durationInFrames}));
"""


def page(engine, texts, frames, width, height, where=None):
    """(the file's name, what is in it): the layer, as this renderer reads it."""
    look = _look(width, height, where)
    left = look.get("left_margin_px", width * 0.05)
    right = look.get("right_margin_px", width * 0.05)
    pad = "%dpx" % right if left == right else "%dpx 0 %dpx" % (right, left)
    css = CSS % {"width": width, "height": height, "left": left, "right": right, "pad": pad,
                 "top": max(height * 0.16, look.get("top_margin_px", 0)),
                 "bottom": look["bottom_margin_px"],
                 "above": look["bottom_margin_px"] + 3 * look["font_size_px"]}
    halves = [[{"role": t["role"], "start": round(t["start"], 3), "end": round(t["end"], 3),
                "html": "".join('<p style="font-size:%dpx">%s</p>' % (
                    line["size"], html.escape(line["text"])) for line in t["lines"])}
               for t in texts if (t["role"] == WORDS) == captioned] for captioned in (False, True)]
    if engine == composers.REMOTION:
        return "layer.js", REMOTION_PAGE % json.dumps({
            "css": css, "halves": halves, "fps": FPS, "durationInFrames": frames,
            "width": width, "height": 2 * height})
    return "index.html", HYPERFRAMES_PAGE % (css, frames / FPS, width, 2 * height, "\n".join(
        '<div class="half" style="top:%dpx">\n%s\n</div>' % (n * height, "\n".join(
            '<div class="clip %s" id="t%d-%d" data-start="%s" data-duration="%s" '
            'data-track-index="%d">%s</div>' % (t["role"], n, k, t["start"], round(
                t["end"] - t["start"], 3), 0 if n else 1 + k, t["html"])
            for k, t in enumerate(half))) for n, half in enumerate(halves)))


def _rendered(engine, texts, frames, width, height, folder, run_id, started, where=None):
    """The layer this renderer draws, as a see-through video."""
    layer, receipt, pages = folder / "layer.webm", folder / "layer.json", folder / "page"
    name, text = page(engine, texts, frames, width, height, where=where)
    if layer.is_file() and timings._json(receipt) == text:
        return layer
    new = layer.with_name("." + layer.name)
    new.unlink(missing_ok=True)
    for left in folder.glob(wrapper.WRAPPER_TAG + "-*"):       # a killed engine's browser folder
        shutil.rmtree(left, ignore_errors=True)
    pages.mkdir(parents=True, exist_ok=True)
    (pages / name).write_text(text, encoding="utf-8")
    exe = shutil.which(engine)                     # the two places engine_probe() asks
    program = [exe] if exe else [shutil.which("npx") or "npx", "--no-install", engine]

    def popen(*args, **more):
        ran = subprocess.Popen(*args, **more)
        started(ran.pid)
        return ran

    told = wrapper.run_render("caption_layer", program + (
        ["render", name, "layer", str(new), "--codec=vp9", "--pixel-format=yuva420p",
         "--image-format=png", "--bundle-cache=false"] if engine == composers.REMOTION else
        ["render", str(pages), "--output", str(new), "--format", "webm", "--fps", str(FPS),
         "--workers", "1", "--quiet"]), run_id, folder.name, str(folder), cwd=str(pages),
        budgets={"caption_layer": 600 + 30 * frames / FPS}, popen=popen,
        env=dict(os.environ, HYPERFRAMES_NO_TELEMETRY="1", DO_NOT_TRACK="1",
                 HYPERFRAMES_SKIP_SKILLS="1"))
    if told["status"] != "ok":
        raise RuntimeError("%s: %s %s" % (engine, told["status"], told["output_tail"].strip()[-300:]))
    got, tags = _frames(new)
    if got != frames or "1" not in tags.values():  # a layer you can not see through hides the video
        raise ValueError("%s made %d frames and not %d, alpha: %s" % (engine, got, frames, tags))
    os.replace(new, layer)
    song._write_json(receipt, text)
    return layer


def _frames(video):
    """(how many frames a video has, what it says about being see-through)."""
    told = json.loads(subprocess.run(eyes.FFPROBE + [
        "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
        "stream=nb_read_packets:stream_tags=alpha_mode", "-of", "json", str(video)],
        check=True, capture_output=True, timeout=eyes.TOOL_TIMEOUT_S).stdout)["streams"][0]
    return int(told["nb_read_packets"]), told.get("tags") or {}


# ── plain captions and a plain end card, with no renderer ───────────────────

ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: %d
PlayResY: %d
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, \
Outline, Shadow, Alignment, MarginL, MarginR, MarginV
Style: words,Arial,%d,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,3,%d,0,2,%d,%d,%d
Style: card,Arial,40,&H00FFFFFF,&H00000000,&H00000000,-1,1,0,0,5,%d,%d,0

[Events]
Format: Layer, Start, End, Style, Text
%s
"""


def ass(texts, width, height, where=None):
    """The texts in the words of FFmpeg's own text filter."""
    def at(second):
        return "%d:%02d:%05.2f" % (second // 3600, second // 60 % 60, second % 60)

    def plain(text):
        """A brace starts a command there, and so does a backslash, but not with a joiner after it."""
        return text.replace("\\", "\\" + chr(0x2060)).replace("{", "\\{").replace(
            "}", "\\}").replace("\n", "\\N")

    look = _look(width, height, where)
    left = look.get("left_margin_px", width * 0.05)
    right = look.get("right_margin_px", width * 0.05)
    rows = []
    for t in texts:
        when = "%s,%s,%s" % (at(t["start"]), at(t["end"]), t["role"])
        if t["role"] == CARD:                      # the video goes darker behind it
            rows.append("Dialogue: 0,%s,{\\an7\\pos(0,0)\\1c&H000000&\\1a&H66&\\p1}m 0 0 l %d 0 %d %d "
                        "0 %d" % (when, width, width, height, height))
        rows.append("Dialogue: 1,%s,%s" % (when, "\\N".join(
            "{\\fs%d}%s" % (line["size"], plain(line["text"])) for line in t["lines"])))
    return ASS % (width, height, look["font_size_px"], look["font_size_px"] // 6, left, right,
                  look["bottom_margin_px"], left, right, "\n".join(rows))


#: Many a Mac's FFmpeg has no text filter, and every Mac can draw words by itself.
MAC = """ObjC.import("AppKit");
function run(argv) {
  const job = JSON.parse($.NSString.stringWithContentsOfFileEncodingError(argv[0], 4, null).js);
  const middle = $.NSMutableParagraphStyle.alloc.init;
  middle.alignment = job.centred;
  for (const picture of job.pictures) {
    // a sheet of its own: one that was saved once gives that first picture again
    const sheet = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSample\
SamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
      null, job.width, 2 * job.height, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
    $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(sheet));
    for (const t of picture.texts) {
      const words = t.role === "words", room = $.NSMakeSize(job.usable || job.width * 0.9, job.height);
      const lines = t.lines.map((line) => {
        const text = $(line.text), look = $({NSFont: $.NSFont.boldSystemFontOfSize(line.size),
          NSColor: words ? $.NSColor.blackColor : $.NSColor.whiteColor, NSParagraphStyle: middle});
        return {text, look, size: line.size,
                box: text.boundingRectWithSizeOptionsAttributes(room, 3, look).size};
      });
      const tall = lines.reduce((sum, line) => sum + line.box.height, 0);
      // the top margin: a block centred in the top half still starts no higher than its top
      let y = words ? job.bottom + tall
                    : Math.min(job.height + (job.height + tall) / 2, 2 * job.height - (job.top || 0));
      if (!words) {
        $.NSColor.colorWithCalibratedWhiteAlpha(0, 0.6).setFill;
        $.NSRectFill($.NSMakeRect(0, job.height, job.width, job.height));
      }
      for (const {text, look, size, box} of lines) {
        y -= box.height;
        const place = $.NSMakeRect((job.left || job.width * 0.05) +
          ((job.usable || job.width * 0.9) - box.width) / 2, y, box.width, box.height);
        if (words) {
          $.NSColor.whiteColor.setFill;
          $.NSBezierPath.bezierPathWithRoundedRectXRadiusYRadius(
            $.NSInsetRect(place, -size * 0.4, -size * 0.1), size * 0.25, size * 0.25).fill;
        }
        text.drawWithRectOptionsAttributes(place, 3, look);
      }
    }
    $.NSGraphicsContext.currentContext.flushGraphics;
    if (!sheet.representationUsingTypeProperties(4, $({})).writeToFileAtomically(picture.file, false))
      throw new Error("cannot write " + picture.file);
  }
}
"""
PICTURES_A_GO = 5              # it holds them all in memory until it ends
#: "Centred" is another number on an Intel Mac, and the script's own name for it only knows that one.
CENTRED = 1 if platform.machine() == "arm64" else 2


def _drawn(texts, frames, width, height, folder, started, where=None):
    """The same kind of layer, of pictures the Mac draws: one for every change on the screen."""
    folder = folder / "pictures"
    folder.mkdir(parents=True, exist_ok=True)
    on = [(round(t["start"] * FPS), round(t["end"] * FPS),
           {"role": t["role"], "lines": t["lines"]}) for t in texts]
    edges = sorted({0, frames} | {min(edge, frames) for t in on for edge in t[:2]})
    pictures, shown = {}, []
    look = _look(width, height, where)
    top = max(height * 0.16, look.get("top_margin_px", 0))     # as page(): the title's top
    margins = [look["left_margin_px"], look["right_margin_px"], look["bottom_margin_px"], top] \
        if "left_margin_px" in look else []
    for first, after in zip(edges, edges[1:]):
        now = [t for start, end, t in on if start <= first < end]
        name = hashlib.sha256(json.dumps([width, height, now, *margins]).encode()).hexdigest() + ".png"
        pictures[name] = {"file": str(folder / ("." + name)), "texts": now}
        shown.append("file %s\nduration %.6f\n" % (name, (after - first) / FPS))
    todo = [name for name in pictures if not (folder / name).is_file()]
    for some in (todo[n:n + PICTURES_A_GO] for n in range(0, len(todo), PICTURES_A_GO)):
        job = folder / "job.json"
        look = _look(width, height, where)
        extra = {"left": look["left_margin_px"],
                 "usable": width - look["left_margin_px"] - look["right_margin_px"]} \
            if "left_margin_px" in look else {}
        song._write_json(job, {
            "width": width, "height": height, "bottom": look["bottom_margin_px"],
            "top": top, "centred": CENTRED, "pictures": [pictures[name] for name in some], **extra})
        ran = subprocess.run(["osascript", "-l", "JavaScript", "-e", MAC, str(job)], text=True,
                             capture_output=True, timeout=eyes.TOOL_TIMEOUT_S)
        if ran.returncode:
            raise RuntimeError("osascript: " + ran.stderr.strip()[-300:])
        for name in some:
            os.replace(folder / ("." + name), folder / name)
    order = _put(folder / "order.txt", "ffconcat version 1.0\n" + "".join(shown))
    layer = folder.parent / "plain.mov"
    join._made(layer, frames, [order], [
        "-f", "concat", "-i", str(order), "-vf",
        "fps=%d,tpad=stop_mode=clone:stop=-1" % FPS, "-frames:v", str(frames),
        "-c:v", "qtrle", "-pix_fmt", "argb"], started)
    return layer


def _put(path, text):
    """Write a file only when it says something new, so what was made of it stays good."""
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        ledger._replace(path, text)
    return path


def _in_filter(path):
    """A file's name inside FFmpeg's filters, whatever is in it."""
    return re.sub(r"([\\'\[\],;])", r"\\\1", re.sub(r"([\\':])", r"\\\1", str(path)))


# ── the two videos ──────────────────────────────────────────────────────────

def make(video, order, doc, folder, engine, run_id="run", started=lambda pid: None):
    """The facts a polish lands with, for the join's `video`. `engine` is one of compose_layer's
    three, or None: then nothing is drawn. `started` is told the process id of each program."""
    shape, (frames, _) = eyes._probe(video), _frames(video)
    width, height = shape["width"], shape["height"]
    where = _where(order)
    texts, says = screen(order, doc or {}, frames / FPS, width, height), None
    facts = {"file": str(video), "captioned": None, "engine": None, "says": None,
             "captions": sum(t["role"] == WORDS for t in texts)}
    if not texts:
        return facts
    folder.mkdir(parents=True, exist_ok=True)
    layer, decode = None, []
    if engine == composers.FFMPEG_FALLBACK:
        from delivery_variants.cover_image import has_filter
        texts, says = [t for t in texts if t["role"] in PLAIN], decisions.client_line("polish-plain")
        if not texts:                              # only a title: FFmpeg alone draws none
            engine = None
        elif not has_filter("ass", eyes.FFMPEG[0]):
            if shutil.which("osascript"):
                layer = _drawn(texts, frames, width, height, folder, started, where=where)
            else:
                engine = None
    elif engine:
        layer = _rendered(engine, texts, frames, width, height, folder, run_id, started, where=where)
        decode = ["-c:v", "libvpx-vp9"]            # FFmpeg's own decoder does not see through it
    if engine is None:
        return dict(facts, says=decisions.client_line("polish-bare"))
    for name, mine in (("file", [t for t in texts if t["role"] != WORDS]),
                       ("captioned", texts if facts["captions"] else [])):
        if not mine:
            continue
        target = folder / ("video.mp4" if name == "file" else "captioned.mp4")
        if layer:
            top = "crop=iw:ih/2:0:0[top];[0:v][top]overlay"
            source, inputs, how = layer, [*decode, "-i", str(layer)], (
                "[1:v]" + top + "[v]" if name == "file" else
                "[1:v]split[a][b];[b]crop=iw:ih/2:0:ih/2[low];[a]" + top + "[x];[x][low]overlay[v]")
        else:
            source = _put(target.with_suffix(".ass"), ass(mine, width, height, where=where))
            inputs, how = [], "[0:v]ass=filename=%s[v]" % _in_filter(source)
        join._made(target, frames, [video, source], [
            "-i", str(video), *inputs, "-filter_complex", how, "-map", "[v]", "-map", "0:a:0",
            *join.VIDEO, "-pix_fmt", join.PIXELS, "-r", str(FPS), "-frames:v", str(frames),
            "-c:a", "copy", *FASTSTART_ARGS], started)
        facts[name] = str(target)
    return dict(facts, engine=engine, says=says)


# ── the engine's turn ───────────────────────────────────────────────────────

def _engine(run):
    """What draws the titles of this run. It is looked for once and the run lock keeps it."""
    lock = roads.lock_for(run)
    if not lock.get("compose_engine"):
        lock.update(composers.run_lock_record(composers.detect()))
        ledger._replace(run.folder / roads.LOCK,
                        json.dumps(lock, ensure_ascii=False, indent=1) + "\n")
    return lock["compose_engine"]


def _polish(run, name):
    item = run.items[name]
    failed = item.get("failed", 0)
    try:
        ways = list(dict.fromkeys([_engine(run), composers.FFMPEG_FALLBACK, None]))
        # failed=0: a video that is changed later gets the renderer again, not the plain way
        run.land(name, error=None, failed=0, **make(
            eyes._path(run, run.items[item["waits_for"][0]]), run.order,
            timings._json(run.folder / song.SOUND / "words.json"), run.folder / "made" / name,
            ways[min(failed // TRIES, len(ways) - 1)], run.folder.name, meter.METER.program))
    except Exception as why:                       # noqa: BLE001 - tried again after a rest
        run.note(name, error=repr(why), failed=failed + 1, again_at=run.clock() + ledger.REST_S)


def work(run):
    """The engine's turn (ledger.py). A polish is on the list before its join is over, so the run
    is not finished without it. It counts as a join for meter.py: one of them at a time.
    Whoever puts a join back to `todo` puts its polish back in the same ledger line.
    True when one starts: meter.py had its turn before this one, so nobody else can say it yet."""
    started = False
    for joined in list(run.items.values()):
        if joined["kind"] != meter.JOIN or joined["status"] == "todo":
            continue
        name = "polish" + joined["id"][len("join"):]
        item = run.items.get(name)
        if item is None:
            run.add([{"id": name, "kind": "cut", "counted": False, "waits_for": [joined["id"]],
                      "note": "The titles, the captions and the end card"}])
        elif (item["status"] == "ready" and run.clock() >= (item.get("again_at") or 0)
              and meter.METER.room(run, meter.JOIN, 1)):
            meter.METER.start(run, meter.JOIN, _polish, run, name, program=True)
            started = True
    return started
