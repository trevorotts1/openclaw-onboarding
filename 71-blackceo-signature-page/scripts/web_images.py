#!/usr/bin/env python3
"""Web pictures: small, fast copies of a page's approved pictures (design system 2).

  web_images.py <run_dir>

Run it once every picture in image-map-upload/image-map.json has passed its QC, before the
pictures are uploaded. Each picture gets a desktop and a phone copy, each as WebP and as the
old format (JPEG, or PNG when the picture has clear parts), in a web/ folder beside the approved
file, and its image-map entry gets a `derivatives` list. The approved file is only ever read.
The rules, sizes and the list's fields: references/image-web-rules.md.

A run whose intake.json does not say design_system 2 prints "not applicable" and exits 0.
Exit codes: 0 done or not applicable, 1 refused (each reason on its own line, the list not
changed), 2 usage error.
"""
import argparse
import hashlib
import io
import json
import math
import os
import sys
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
import circle_image  # noqa: E402
import composition  # noqa: E402
import design_board  # noqa: E402
import validate_wireframe  # noqa: E402

IMAGE_MAP = "image-map-upload/image-map.json"
LIMITS = {"hero": 250_000, "other": 160_000}  # bytes, for one copy
DEFAULT_PX = {"desktop": 1600, "mobile": 780}  # when the slot declares no delivery_px
SMALL = "WEBP"
EXTENSION = {"WEBP": "webp", "JPEG": "jpg", "PNG": "png"}
# A copy over its limit gives up quality first (for PNG the number is its colors), then width.
STEPS = {"WEBP": (82, 74, 66), "JPEG": (82, 74, 66), "PNG": (256,)}
MIN_SCALE = 0.5  # sizes are asked for at twice the screen size, so half is still sharp


class Refusal(Exception):
    """A named reason to stop."""


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal(f"cannot read {path.name}: {exc}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def kb(size):
    return f"{size / 1000:.1f} KB"


def design_system(run_dir):
    path = run_dir / "intake.json"
    value = load_json(path).get("design_system") if path.exists() else None
    if value in (None, 1, "1"):
        return 1
    if value in (2, "2"):
        return 2
    raise Refusal(f"intake.json design_system is {value!r}; it is 1 or 2")


def planned_slots(run_dir):
    """{slot id: its slot record from the wireframe plan, with the section it sits in}"""
    path = run_dir / "desktop-wireframe" / "section-plan.json"
    out = {}
    for section in load_json(path) if path.exists() else []:
        labels = validate_wireframe.slot_labels(section)
        where = {k: section.get(k) for k in ("section_id", "section_name", "composition_role")}
        for slot_id in [*labels, *(section.get("image_slot_ids") or [])]:
            out[slot_id] = {**labels.get(slot_id, {}), **where}
    return out


def subject_zone(slot):
    """[x0, y0, x1, y1] in percent of the picture, or None when the slot declares none."""
    zone = slot.get("subject_zone")
    if zone is None:
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in zone)
    except (TypeError, ValueError):
        x0 = y0 = x1 = y1 = 0
    # all four at 1 or under is a zone written in fractions: it would cut the wrong place
    if not (0 <= x0 < x1 <= 100 and 0 <= y0 < y1 <= 100 and max(x1, y1) > 1):
        raise Refusal(f"subject_zone {zone!r} is not [x0, y0, x1, y1] in percent of the picture, 0 to 100")
    return x0, y0, x1, y1


def wanted_size(slot, device, size):
    """(width, height) of one copy: the slot's delivery_px. Without one, a desktop copy keeps the
    picture's shape, 1600 px on its long side; a phone copy is 780 px wide, a wide picture 4:5."""
    declared = slot.get("delivery_px") or {}
    px = declared.get(device) if isinstance(declared, dict) else declared
    if px is None:
        width, tall = DEFAULT_PX[device], size[1] / size[0]
        if device == "desktop":
            width = min(width, width / tall)
        return width, width * (tall if device == "desktop" else max(tall, 5 / 4))
    try:
        width, height = (float(v) for v in px)
        if width >= 1 and height >= 1:
            return width, height
    except (TypeError, ValueError):
        pass
    raise Refusal(f"delivery_px.{device} {px!r} is not [width, height] in pixels")


def cut(size, zone, focal, shape):
    """The largest box of the wanted shape around the subject. Where the subject does not fit the
    shape the box grows past it: the whole subject_zone is always inside."""
    boxes = []
    scale = min(size[0] / shape[0], size[1] / shape[1])
    for axis in (0, 1):
        full = size[axis]
        first, last = math.floor(zone[axis] * full / 100), math.ceil(zone[axis + 2] * full / 100)
        length = max(min(round(shape[axis] * scale), full), last - first)
        middle = focal[axis] * full if focal else (first + last) / 2
        start = min(max(round(middle - length / 2), last - length, 0), first, full - length)
        boxes.append((start, start + length))
    (left, right), (top, bottom) = boxes
    return left, top, right, bottom


def encode(picture, fmt, step, icc):
    if fmt == "PNG":
        picture = picture.quantize(step)
        # the octree averages solid pixels with the soft edge, down to alpha 192; make them solid again
        palette = picture.getpalette("RGBA")
        palette[3::4] = [255 if a >= 192 else a for a in palette[3::4]]
        picture.putpalette(palette, "RGBA")
    out = io.BytesIO()
    picture.save(out, fmt, quality=step, optimize=True, progressive=True,
                 **({"icc_profile": icc} if icc else {}))
    return out.getvalue()


def fit(picture, box, width, formats, limit, icc, device):
    """{format: bytes} of one cut, every format the same size in pixels and within the limit."""
    across, down, scale = box[2] - box[0], box[3] - box[1], 1
    while scale >= MIN_SCALE:
        w = max(1, round(min(width, across) * scale))  # never larger than the approved picture
        h = max(1, round(w * down / across))
        small, copies = picture.resize((w, h), Image.LANCZOS, box=box), {}
        for fmt in formats:
            for step in STEPS[fmt]:
                data = encode(small, fmt, step, icc)
                if len(data) <= limit:
                    copies[fmt] = data
                    break
            else:  # weight follows area: go straight to about the size that fits
                scale *= 0.97 * math.sqrt(limit / len(data))
                break
        else:
            return copies
    raise Refusal(f"its {device} copy is still {kb(len(data))} as {fmt} at {w}x{h}, over the "
                  f"{kb(limit)} limit; give the slot a smaller delivery_px.{device}")


def can_write_small():
    try:
        out = io.BytesIO()
        Image.new("RGBA", (2, 2)).save(out, SMALL)
        with Image.open(out) as im:
            return im.format == SMALL and im.mode == "RGBA"
    except (KeyError, OSError):  # Pillow built without it: no writer, or no reader
        return False


def make_copies(run_dir, entry, slot, small):
    """(approved file, its sha256, {copy path: bytes}, derivatives list) for one picture."""
    if entry.get("qc_status") != "passed":
        raise Refusal(f"is not approved: qc_status is {entry.get('qc_status')!r}, not 'passed'")
    named = entry.get("asset_file") or entry.get("asset_path")
    master = design_board.find_file(run_dir, named)
    if master is None:
        raise Refusal(f"has no picture on disk (the image map names {named!r})")
    master = master.resolve()
    if not master.is_relative_to(run_dir):
        raise Refusal(f"{master.name} is outside the run folder; file the approved picture in the run")
    data = master.read_bytes()
    digest = sha256(data)
    approved = str(entry.get("sha256") or digest).split(":")[-1].strip().lower()
    if approved != digest:
        raise Refusal(f"{master.name} is not the approved file: its sha256 is not the one in the image map")

    with Image.open(io.BytesIO(data)) as im:
        im = ImageOps.exif_transpose(im)
        has_alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
        icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA") else None
        picture = im.convert("RGBA" if has_alpha else "RGB")
    clear = has_alpha and picture.getchannel("A").getextrema()[0] < 255
    if has_alpha and not clear:
        picture = picture.convert("RGB")
    problems = circle_image.shape_failures(circle_image.alpha_stats(master))
    if circle_image.entry_shape(slot) == "circle" and problems:
        raise Refusal(f"{master.name} is a round slot's picture but is not round: " + "; ".join(problems))
    is_round = not problems

    zone = subject_zone(slot)
    try:
        focal = circle_image.parse_focus(slot.get("crop_focal"))
    except ValueError:  # words such as "face": the subject's own middle is used
        focal = None
    role = composition.section_role(slot.get("section_id"), slot.get("section_name") or "",
                                    slot.get("composition_role"))
    limit = LIMITS["hero" if role == "hero" else "other"]
    formats = [SMALL] * small + ["PNG" if clear else "JPEG"]
    stem = Path(str(entry.get("filename") or master.name)).stem
    files, derivatives = {}, []
    for device in DEFAULT_PX:
        shape = wanted_size(slot, device, picture.size)
        # a round picture is never cut; neither is one whose subject nobody marked
        box = (0, 0, *picture.size) if is_round or zone is None else cut(picture.size, zone, focal, shape)
        for data in fit(picture, box, shape[0], formats, limit, icc, device).values():
            with Image.open(io.BytesIO(data)) as im:  # recorded from the bytes, never from the request
                fmt, (width, height) = im.format, im.size
            if is_round and any(circle_image.alpha_stats(io.BytesIO(data))["corner_max_alpha"].values()):
                raise Refusal(f"its round {device} copy lost its clear corners as {fmt}")
            path = master.parent / "web" / f"{stem}-{device}.{EXTENSION[fmt]}"
            files[path] = data
            derivatives.append({"device": device, "format": fmt.lower(),
                                "file": design_board.run_rel(run_dir, path), "width": width,
                                "height": height, "bytes": len(data), "sha256": sha256(data),
                                "made_from": digest})
    return master, digest, files, derivatives


def run(run_dir):
    map_path = run_dir / IMAGE_MAP
    before, image_map = load_json(map_path), load_json(map_path)
    images = image_map.get("images") if isinstance(image_map, dict) else None
    if not isinstance(images, list) or not images or not all(isinstance(e, dict) for e in images):
        raise Refusal(f"{IMAGE_MAP} has no images list")
    planned, small = planned_slots(run_dir), can_write_small()
    if not small:
        print("NOTE: this machine cannot write WebP; only the fall-back copies (JPEG, or PNG for a "
              "picture with clear parts) are made")
    # Everything is made in memory first, so a refused run leaves nothing half done.
    masters, files, lists, refused = {}, {}, [], []
    for number, entry in enumerate(images, 1):
        name = entry.get("id") or f"images[{number}]"
        slot = {**planned.get(entry.get("id"), {}), **{k: v for k, v in entry.items() if v is not None}}
        try:
            master, digest, made, derivatives = make_copies(run_dir, entry, slot, small)
            if made.keys() & files.keys():
                raise Refusal("shares its filename with another picture; each needs its own")
        except (Refusal, OSError, SyntaxError, ValueError) as exc:  # SyntaxError: Pillow, a broken PNG
            refused.append(f"{name}: {exc}")
            continue
        masters[master] = digest
        files.update(made)
        lists.append((name, entry, derivatives))
    if refused:
        raise Refusal("\n- ".join(["no copy was written", *refused]))
    for path, data in files.items():
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    changed = [m.name for m, digest in masters.items() if sha256(m.read_bytes()) != digest]
    if changed:
        raise Refusal("an approved picture changed while its copies were made; the list was not "
                      f"written: {', '.join(changed)}")
    for name, entry, derivatives in lists:
        for d in derivatives:
            print(f"{name} {d['device']}: {d['width']}x{d['height']} {d['format']} {kb(d['bytes'])}")
        # a copy that did not change keeps what was added to its row since (its media address)
        had = {(d.get("file"), d.get("sha256")): d for d in entry.get("derivatives") or []}
        entry["derivatives"] = [{**had.get((d["file"], d["sha256"]), {}), **d} for d in derivatives]
    if image_map != before:
        temp = map_path.with_suffix(".tmp")
        temp.write_text(json.dumps(image_map, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, map_path)
    print(f"PASS: {len(files)} web copies of {len(masters)} approved pictures; the pictures are unchanged")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    run_dir = parser.parse_args(argv).run_dir.resolve()
    if not run_dir.is_dir():
        print(f"ERROR: run_dir does not exist: {run_dir}")
        return 2
    try:
        if design_system(run_dir) != 2:
            print("not applicable: this run does not use design system 2")
            return 0
        run(run_dir)
    except Refusal as exc:
        print(f"FAIL: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
