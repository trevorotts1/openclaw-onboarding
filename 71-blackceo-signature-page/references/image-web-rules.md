# Web picture rules (design system 2)

These rules make approved pictures load fast. They say nothing about what a
picture shows or how it is graded: Image Intelligence
(`BlackCEO-Signature-Image-Intelligence-and-Prompt-Creation-Guide-v5.md`) and
the Secret Super Sauce stay the authority for that.

A run without `design_system: 2` in `intake.json` makes no copies and is not
changed in any way.

## When and how

In stage `image-map-upload`, when every picture in the image map has
`qc_status` "passed", before the pictures are uploaded and before the stage is
closed (the gate records the map's hash at close):

```
python3 scripts/web_images.py <run_dir>
```

It reads the approved files and never writes to them. It can be run again: the
same pictures give the same copies, and a media address already added to a copy
that did not change is kept.

## What is made

| | Desktop copy | Phone copy |
|---|---|---|
| Size | the slot's `delivery_px.desktop`; without one, 1600 px on the long side | the slot's `delivery_px.mobile`; without one, 780 px wide, and a wide picture is taken to 4:5 |
| Small format | WebP | WebP |
| Fall-back format | JPEG, or PNG when the picture has clear parts | the same |

- **Weight.** At most 250 KB for a hero picture (the pictures of the hero
  section) and 160 KB for any other, for each copy; 1 KB is 1,000 bytes. A copy
  that is too heavy gives up quality first, then width, down to half the asked
  width. If it is still too heavy the step fails and names the picture and its
  size: give that slot a smaller `delivery_px`.
- **Never enlarged.** A copy is never larger than the approved picture.
- **The subject.** `subject_zone` is `[x0, y0, x1, y1]` in percent of the
  approved picture. A cut always keeps the whole zone, so a face is never cut
  off. `crop_focal` (fractions, `0.7,0.4`) only decides where the rest of the
  cut sits. When the subject does not fit the asked shape, the cut grows and the
  copy keeps the subject, not the shape. A picture with no `subject_zone` is
  never cut, only made smaller.
- **Round pictures** (`circle_image.py`) are never cut, and every copy is
  checked for clear corners.
- **No WebP on this machine.** The step says so and makes the fall-back copies
  only. The list holds only files that were written, with the format read back
  from the file.

The copies sit in a `web/` folder beside the approved picture
(`image-generation-qc/web/Image-01-mobile.webp`), so they are never counted or
reviewed as generated pictures. If one picture is refused, no copy is written
for any of them and the image map is not changed.

## The `derivatives` list

Each entry of `image-map-upload/image-map.json` gets one row for each copy:

```json
"derivatives": [
  {"device": "mobile", "format": "webp",
   "file": "image-generation-qc/web/Image-01-mobile.webp",
   "width": 780, "height": 975, "bytes": 80912,
   "sha256": "<of the copy>", "made_from": "<sha256 of the approved picture>"}
]
```

`file` is relative to the run. If `made_from` is no longer the approved
picture's hash, the copies are old: run the step again.

## On the page

- Every picture carries the `width` and `height` of the copy it shows, from this
  list, so the page does not jump while it loads.
- A phone is given the phone copy, a wider screen the desktop copy; WebP first,
  the fall-back after it.
- Every picture loads at once (`loading="eager"`), as today. Loading the
  pictures below the first screen later stays off until the owner says
  otherwise.
- The copies reach the client's Convert & Flow media the way Skill 6 already
  requires. The page uses only those media addresses, never a file on our disk.
- The client's logo (`brand_assets`) gets no copies.
