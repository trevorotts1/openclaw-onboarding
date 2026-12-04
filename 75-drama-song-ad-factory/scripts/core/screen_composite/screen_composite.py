#!/usr/bin/env python3
"""Paste an exact app screenshot onto a device screen in a generated picture.

The picture ("plate") is generated with the device screen as one flat, solid,
pure green (#00FF00) area and nothing drawn on it. This tool:

  1. finds the green screen (largest green area, cleaned of specks),
  2. fits its four corners (convex hull -> farthest diagonal -> two far points),
  3. orders them top-left, top-right, bottom-right, bottom-left so the
     screenshot's short edge is on top for a portrait phone and its long edge
     on top for a landscape laptop,
  4. warps the screenshot into that four-sided shape (true perspective),
  5. keeps anything that covers the screen (a thumb, a finger) on top, because
     only green pixels are replaced,
  6. removes green spill from the bezel edge.

Refusals (nothing is written, the plate is remade; each key has 3 attempts):
  SCREEN_NOT_FOUND       no solid green screen area in the picture (exit 3)
  SCREEN_NOT_FLAT_GREEN  under 60% of the screen shape is green: badly covered or
                         not flat (exit 3)
``--quad x1,y1,...,x4,y4`` places the four corners by hand when they cannot be found.
The output (``keyframe-seg-N-ROLE.png``) is never overwritten: an existing file is
reported ``exists`` and left as it is. The one exception is ``--replace-stale``: an output
that has no composite record (``keyframe-seg-N-ROLE.composite.json``, written with its
sha256 by every successful run) and still holds the solid green key area is a raw plate
left where the finished picture belongs; it is composited in place (the plate is read
first, so the plate may be that same file). A finished picture is never touched.

Needs only Pillow and numpy. Never calls any picture service.
Exit codes: 0 written (or already there); 3 no usable green screen (nothing
written); 2 bad input.
"""
import argparse
import hashlib
import json
import os
import sys
from collections import deque

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def green_mask(rgb, margin=60, floor=110):
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    return (g >= floor) & (g - np.maximum(r, b) >= margin)


def clean(mask, size=5):
    im = Image.fromarray((mask * 255).astype(np.uint8))
    im = im.filter(ImageFilter.MinFilter(size)).filter(ImageFilter.MaxFilter(size))  # open
    im = im.filter(ImageFilter.MaxFilter(size)).filter(ImageFilter.MinFilter(size))  # close
    return np.array(im) > 127


def largest_component(mask, step=4):
    small = mask[::step, ::step]
    h, w = small.shape
    seen = np.zeros_like(small, dtype=bool)
    best, best_n = None, 0
    for y0, x0 in zip(*np.nonzero(small)):
        if seen[y0, x0]:
            continue
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        pts = []
        while q:
            y, x = q.popleft()
            pts.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and small[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        if len(pts) > best_n:
            best_n, best = len(pts), pts
    if not best:
        return None
    comp_small = np.zeros_like(small, dtype=bool)
    ys, xs = zip(*best)
    comp_small[list(ys), list(xs)] = True
    up = np.array(Image.fromarray((comp_small * 255).astype(np.uint8)).resize(
        (mask.shape[1], mask.shape[0]), Image.Resampling.NEAREST)) > 127
    up = np.array(Image.fromarray((up * 255).astype(np.uint8)).filter(
        ImageFilter.MaxFilter(2 * step + 1))) > 127
    return mask & up


def hull(points):
    pts = sorted(set(map(tuple, points)))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def fit_quad(comp):
    ys, xs = np.nonzero(comp)
    pts = np.stack([xs, ys], 1)
    if len(pts) > 200000:
        pts = pts[np.random.default_rng(0).choice(len(pts), 200000, replace=False)]
    H = np.array(hull(pts), dtype=float)
    d = ((H[:, None, :] - H[None, :, :]) ** 2).sum(-1)
    i, j = np.unravel_index(np.argmax(d), d.shape)
    A, C = H[i], H[j]
    v = C - A
    side = (H[:, 0] - A[0]) * v[1] - (H[:, 1] - A[1]) * v[0]
    B, D = H[np.argmax(side)], H[np.argmin(side)]
    return np.array([A, B, C, D])


def order(quad, portrait):
    c = quad.mean(0)
    ang = np.arctan2(quad[:, 1] - c[1], quad[:, 0] - c[0])
    q = quad[np.argsort(ang)]          # clockwise on screen (y grows down)
    best = None
    for k in range(4):
        r = np.roll(q, -k, 0)          # r0 TL, r1 TR, r2 BR, r3 BL candidate
        top = np.linalg.norm(r[1] - r[0]); left = np.linalg.norm(r[3] - r[0])
        if portrait != (top < left):
            continue
        ymid = (r[0, 1] + r[1, 1]) / 2
        if best is None or ymid < best[0]:
            best = (ymid, r)
    return best[1]


def coeffs(dst, src):
    """PIL PERSPECTIVE coefficients mapping output (dst, plate) to input (src)."""
    A, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.append(u)
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y]); b.append(v)
    return np.linalg.solve(np.array(A, float), np.array(b, float)).tolist()


def has_green_key(img):
    """True when the picture still holds the solid green key area composite() looks for."""
    comp = largest_component(clean(green_mask(np.array(img.convert("RGB")))))
    return comp is not None and bool(comp.sum() >= 0.002 * comp.size)


def record_path(out):
    return os.path.splitext(str(out))[0] + ".composite.json"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_composited(path):
    """True when ``path`` has a composite record whose sha256 is the file's own."""
    try:
        with open(record_path(path), encoding="utf-8") as fh:
            rec = json.load(fh)
        return isinstance(rec, dict) and rec.get("sha256") == _sha256(path)
    except (OSError, ValueError):
        return False


def needs_composite(path):
    """True for a picture that was never composited: no matching composite record and the
    green key area is still in it. Raises OSError when the file cannot be read."""
    if is_composited(path):
        return False
    with Image.open(path) as im:
        im.load()
        return has_green_key(im)


def composite(plate, screen, portrait, quad=None, brightness=0.95, glare=0.06):
    rgb = np.array(plate.convert("RGB"))
    raw = green_mask(rgb)
    if quad is None:
        comp = largest_component(clean(raw))
        if comp is None or comp.sum() < 0.002 * comp.size:
            return None, {"outcome": "rejected", "reason_code": "SCREEN_NOT_FOUND",
                          "detail": "no solid green screen area in the picture"}
        quad = fit_quad(comp)
    quad = order(np.asarray(quad, float), portrait)
    poly = Image.new("L", (plate.width * 4, plate.height * 4), 0)
    ImageDraw.Draw(poly).polygon([tuple(p * 4) for p in quad], fill=255)
    poly = np.array(poly.resize(plate.size, Image.Resampling.LANCZOS)) / 255.0
    area = poly.sum()
    fill = float((raw & (poly > 0.5)).sum() / max(area, 1))
    if fill < 0.6:
        return None, {"outcome": "rejected", "reason_code": "SCREEN_NOT_FLAT_GREEN",
                      "detail": "only %.0f%% of the screen shape is green" % (fill * 100),
                      "quad": quad.round(1).tolist()}
    tw = int(max(np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[3])))
    th = int(max(np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1])))
    scr = screen.convert("RGB").resize((max(tw, 8), max(th, 8)), Image.Resampling.LANCZOS)
    sw, sh = scr.size
    src = [(0, 0), (sw, 0), (sw, sh), (0, sh)]
    warped = np.array(scr.transform(
        plate.size, Image.Transform.PERSPECTIVE, coeffs(quad, src),
        Image.Resampling.BICUBIC)).astype(float)
    yy = np.linspace(1, 0, plate.height)[:, None] * np.ones((1, plate.width))
    warped = np.clip(warped * brightness + 255 * glare * yy[..., None], 0, 255)
    r, g, b = (rgb[..., i].astype(float) for i in range(3))
    key = np.clip((g - np.maximum(r, b) - 30) / 60.0, 0, 1)
    key = np.array(Image.fromarray((key * 255).astype(np.uint8)).filter(
        ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.8))) / 255.0
    alpha = (poly * key)[..., None]
    out = rgb * (1 - alpha) + warped * alpha
    near = np.array(Image.fromarray((poly * 255).astype(np.uint8)).filter(
        ImageFilter.MaxFilter(9))) > 0
    spill = near & (out[..., 1] > np.maximum(out[..., 0], out[..., 2]))
    out[..., 1] = np.where(spill, np.maximum(out[..., 0], out[..., 2]), out[..., 1])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), {
        "outcome": "ok", "quad_tl_tr_br_bl": quad.round(1).tolist(),
        "green_fill": round(fill, 3), "screen_px": [sw, sh]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plate", required=True)
    ap.add_argument("--screen", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--orient", choices=("portrait", "landscape"), required=True)
    ap.add_argument("--quad", default=None,
                    help="optional x1,y1,...,x4,y4 when the green screen cannot be found")
    ap.add_argument("--brightness", type=float, default=0.95)
    ap.add_argument("--replace-stale", action="store_true",
                    help="composite in place over an --out that was never composited "
                         "(no record, green key area still there)")
    a = ap.parse_args(argv)
    try:
        plate, screen = Image.open(a.plate), Image.open(a.screen)
    except OSError as exc:
        print(json.dumps({"outcome": "error", "reason_code": "BAD_INPUT", "detail": str(exc)}))
        return 2
    quad = None
    if a.quad:
        v = [float(x) for x in a.quad.split(",")]
        quad = np.array(v, float).reshape(4, 2)
    stale = False
    if os.path.exists(a.out):
        try:
            stale = a.replace_stale and needs_composite(a.out)
        except OSError:
            stale = False
        if not stale:
            print(json.dumps({"outcome": "exists", "out": a.out}))
            return 0
    plate.load()
    img, rep = composite(plate, screen, a.orient == "portrait", quad, a.brightness)
    if img is None:
        print(json.dumps(rep))
        return 3
    tmp = "%s.tmp-%d.png" % (a.out, os.getpid())
    img.save(tmp, format="PNG")
    try:
        if stale:
            os.replace(tmp, a.out)   # the raw plate sitting under the finished name
        else:
            os.link(tmp, a.out)      # fails if the file appeared meanwhile: never overwrite
            os.unlink(tmp)
    except FileExistsError:
        rep = {"outcome": "exists"}
        os.unlink(tmp)
    if rep.get("outcome") == "ok":
        with open(record_path(a.out), "w", encoding="utf-8") as fh:
            json.dump({"outcome": "ok", "sha256": _sha256(a.out)}, fh)
    rep["out"] = a.out
    print(json.dumps(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
