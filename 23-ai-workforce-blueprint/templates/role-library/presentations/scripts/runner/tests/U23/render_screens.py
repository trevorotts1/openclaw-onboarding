#!/usr/bin/env python3
"""U23 - draw the phone-size (375 x 667) screens from the walk-through's layout
measurements into PNG pictures for the second-model look review.

These are layout renders, not browser screenshots: no browser runs on this Mac.
Every box and line of text comes from the page's own CSS and DOM at 375 x 667.

    python3 render_screens.py <dump.json> <out-dir> [--b64]
"""
import base64
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

W, H = 375, 667
BG = "#FAF5F0"
INK = "#231F20"
FONT_REG = "/System/Library/Fonts/Supplemental/Arial.ttf"
FONT_BOLD = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"


def _font(size, bold):
    for p in ((FONT_BOLD, FONT_REG) if bold else (FONT_REG, FONT_BOLD)):
        try:
            return ImageFont.truetype(p, max(8, int(round(size))))
        except Exception:
            pass
    return ImageFont.load_default()


def _plain(s):
    return (str(s).replace("&#8594;", "→").replace("&rsquo;", "’")
            .replace("&amp;", "&").replace("&quot;", '"'))


def draw_screen(shot, path):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for op in shot.get("ops", []):
        if op["type"] == "rect":
            x, y, w, h = op["x"], op["y"], op["w"], op["h"]
            if w <= 0 or h <= 0:
                continue
            box = [x, y, x + w, y + h]
            r = max(0, min(op.get("r", 0), w / 2, h / 2))
            fill = op.get("fill")
            stroke = op.get("stroke")
            try:
                d.rounded_rectangle(box, radius=r, fill=fill, outline=stroke, width=1 if stroke else 0)
            except Exception:
                d.rectangle(box, fill=fill, outline=stroke)
        elif op["type"] == "text":
            f = _font(op.get("size", 13), op.get("bold", False))
            d.text((op["x"], op["y"]), _plain(op.get("text", "")), font=f, fill=op.get("color", INK))
    img.save(path, "PNG")


def main():
    dump, outdir = sys.argv[1], sys.argv[2]
    as_b64 = "--b64" in sys.argv[3:]
    os.makedirs(outdir, exist_ok=True)
    shots = json.load(open(dump, encoding="utf-8"))
    for i, shot in enumerate(shots):
        name = "screen-%02d-%s-%s-%s.png" % (
            i + 1, shot.get("path", "path"), shot.get("screen", "screen"), shot.get("qid") or shot.get("step") or "")
        name = name.replace("/", "-")
        out = os.path.join(outdir, name)
        draw_screen(shot, out)
        if as_b64:
            data = base64.b64encode(open(out, "rb").read()).decode("ascii")
            print("U23SHOT %s %s" % (name, data))
    print("RENDERED %d screens" % len(shots))


if __name__ == "__main__":
    main()
