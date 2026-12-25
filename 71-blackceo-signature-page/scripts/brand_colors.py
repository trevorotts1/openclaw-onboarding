#!/usr/bin/env python3
"""Brand-color resolution: the gate every wireframe, mockup and image stage passes first.

Trevor's rule: every wireframe and mockup is in the CLIENT's own brand colors. The skill
first looks for colors it already knows, and only when none are known does it ask the
client. It never guesses, and never falls back to a default or another client's palette.

Ordered resolution (first source that yields a usable, owned palette wins):
  1. <run_dir>/private/brand.json      the run's pinned brand file
  2. intake.json -> brand_file         the brand file the intake recorded
A source is usable only when (a) it is a readable JSON object, (b) every palette value is
a #RRGGBB color (no CLIENT_MUST_SUPPLY / TREVOR_MUST_SUPPLY / name / blank), and (c) the
file belongs to this run's client: the file's brand_id equals intake.json brand_owner (names compared lowercase, letters and
digits only; containing is not matching).
The bundled BlackCEO file therefore resolves for BlackCEO's own pages and for nobody else.
Nothing else is a source: the skill keeps no prior-run or shared brand store, and SOP
section "Do not borrow one client's information" forbids carrying one over.

Unresolved means fail closed: `check` prints the sources tried and the client-facing ask
and exits 1; scripts/stage_gate.py (check, check-item, close) and
scripts/stage_executor.py refuse to start an image stage on that exit.

Usage:
  python3 scripts/brand_colors.py check  <run_dir>
  python3 scripts/brand_colors.py record <run_dir> --primary #HEX --text #HEX
      --background #HEX [--secondary #HEX] [--accent #HEX ...] [--background #HEX ...]
`record` writes the client's answer into the run's client brand file (created from
assets/brand/client-brand.template.json when the run has none) and points intake.json at it.
  python3 scripts/brand_colors.py record-answers <run_dir> --answers-file FILE [--founder-photo PATH ...]
`record-answers` builds the same client brand file from the one intake answers file
(shared-utils/client_intake, schema client-intake-answers/v1): colors as roles with a palette_status,
plus fonts, logo and photos. The logo answer is produced, not described: a real logo file is kept as
handed over, and a "use my business name as text" (or not-sure) answer is set in type at
brand/wordmark.png with its font file, colors and sha256 recorded, so the Design Board and the pages
place an existing file instead of a sentinel. A palette the client did not know (status default_to_confirm) is a neutral
palette that belongs to no client; it passes `check` and prints TO CONFIRM so the build is never blocked
silently and the default is reported at delivery. Nothing provided and no default applied still fails.
A proposal palette still never reaches a paid render on a production run: failure() refuses
image-generation-qc and final-mockups until the client confirms it (test runs are exempt).
Exit codes: 0 resolved/recorded, 1 unresolved/refused, 2 usage.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
BUNDLED = SKILL_ROOT / "assets" / "brand" / "blackceo-brand.json"
TEMPLATE = SKILL_ROOT / "assets" / "brand" / "client-brand.template.json"
CLIENT_BRAND = "brand/client-brand.json"
# The wordmark the client's "use my business name as text" answer produces. It is a real
# file the pages and the Design Board place, never the CLIENT_MUST_SUPPLY sentinel: the
# answer is the client's own name, and setting it in type is the whole of that answer.
WORDMARK_REL = "brand/wordmark.png"
WORDMARK_HEIGHT_PX = 96
WORDMARK_PADDING_PX = 24
WORDMARK_MAX_WIDTH_PX = 2000
# Where a font file may be found, in these folders or below them. A wordmark is never set in a font this list cannot name.
FONT_DIRS = (Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"),
             Path("/System/Library/Fonts"), Path("/usr/share/fonts"))
# Serif fallbacks, in order, when the brand names a font this machine does not carry:
# a Mac's first, then the two a Linux box carries.
FALLBACK_FONTS = ("Georgia.ttf", "Times New Roman.ttf", "Palatino.ttc", "Charter.ttc",
                  "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf")
# A path under private/ that never exists: callers that must hand a Path to a reader get
# an honest "unreadable" instead of another client's palette.
UNRESOLVED = "brand.UNRESOLVED"
# Every stage that wireframes, mockups or generates an image.
IMAGE_STAGES = ("desktop-wireframe", "mobile-tablet", "visual-mockup",
                "image-inventory-prompts", "image-generation-qc", "final-mockups")

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
ASK = (
    "What are your brand colors? And which one is your MAIN (primary) color? Please send: "
    "your main color, your second color, any accent colors, your background color or colors, "
    "and your text color. A color code like #1A2B3C is best; a logo file or your website link "
    "works too and we will read the colors from it. If you are not sure, say 'help me' and we "
    "will show you three palettes. Every wireframe and mockup will be made only in these colors."
)
SENTINEL = "CLIENT_MUST_SUPPLY"
PALETTE_STATUSES = ("provided", "suggested", "default_to_confirm")
# The stages that make the client-facing paid pictures. A proposal palette (suggested or
# default_to_confirm) may carry internal design work but never a paid render on a production run (IMG-09).
PAID_IMAGE_STAGES = ("image-generation-qc", "final-mockups")


def _json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _find(raw, run_dir):
    """Same order scripts/write_intake.py resolve_brand_file uses."""
    named = Path(raw)
    for cand in ([named] if named.is_absolute() else
                 [run_dir / named, named, SKILL_ROOT / named]):
        if cand.is_file():
            return cand
    return None


def _why_unusable(path, owner):
    """None when the brand file at `path` is a usable palette for `owner`, else the reason."""
    if path is None:
        return "file not found"
    brand = _json(path)
    if brand is None:
        return "not a readable JSON object"
    palette = brand.get("palette")
    if not isinstance(palette, dict) or not palette:
        return "declares no palette"
    bad = sorted(k for k, v in palette.items() if not (isinstance(v, str) and HEX.match(v)))
    if bad:
        return "client colors not supplied yet (not #RRGGBB: " + ", ".join(bad) + ")"
    b, o = _norm(brand.get("brand_id")), _norm(owner)
    if not o:
        return "intake.json has no brand_owner, so the palette cannot be tied to a client"
    if not b or b != o:
        return (f"palette belongs to brand_id {brand.get('brand_id')!r}, but this run is for "
                f"{owner!r}; another client's palette is never used")
    return None


class Resolution:
    def __init__(self, ok, source, path, brand, tried):
        self.ok, self.source, self.path, self.brand, self.tried = ok, source, path, brand, tried

    @property
    def palette(self):
        return dict((self.brand or {}).get("palette") or {})

    @property
    def status(self):
        """provided | suggested | default_to_confirm (files made before this field are provided)."""
        s = (self.brand or {}).get("palette_status")
        return s if s in ("suggested", "default_to_confirm") else "provided"

    def block(self):
        """The line the wireframe and mockup prompts carry."""
        roles = (self.brand or {}).get("palette_roles")
        pairs = roles if isinstance(roles, dict) and roles else self.palette
        listed = "; ".join(f"{k} {', '.join(v) if isinstance(v, list) else v}"
                           for k, v in pairs.items())
        return ("BRAND COLORS — render this sheet only in the client's own brand colors: "
                f"{listed}. No other chromatic color; neutrals (white, black, grey) only "
                "for text and photo plates.")


def resolve(run_dir):
    run_dir = Path(run_dir)
    intake = _json(run_dir / "intake.json") or {}
    owner = intake.get("brand_owner")
    tried, cands = [], [("run brand pin private/brand.json", run_dir / "private" / "brand.json")]
    raw = intake.get("brand_file")
    if raw:
        cands.append((f"intake.json brand_file {raw!r}", _find(str(raw), run_dir)))
    else:
        tried.append("intake.json brand_file: not set (or no intake.json)")
    for label, path in cands:
        why = _why_unusable(path if path and Path(path).is_file() else None, owner)
        if why is None:
            return Resolution(True, label, Path(path), _json(path), tried)
        tried.append(f"{label}: {why}")
    return Resolution(False, None, None, None, tried)


def fallback_path(run_dir):
    """Path for callers that need *a* brand file when the intake names none: the bundled
    BlackCEO file for BlackCEO's own runs, else a path that never exists."""
    owner = (_json(Path(run_dir) / "intake.json") or {}).get("brand_owner")
    bundled = _json(BUNDLED) or {}
    if _norm(owner) and _norm(bundled.get("brand_id")) == _norm(owner):
        return BUNDLED
    return Path(run_dir) / "private" / UNRESOLVED


def brand_path(run_dir):
    """The one brand file every prompt, gate and QC check reads: the file of the palette
    `resolve` picked. Unresolved: BlackCEO's bundled file for BlackCEO's own run, else a path
    that never exists. No caller keeps its own pin/intake lookup, so none can disagree."""
    res = resolve(run_dir)
    return res.path if res.ok else fallback_path(run_dir)


def failure(run_dir, stage=None):
    """One refusal line when this stage may not start (None when colors are resolved or the
    stage makes no image)."""
    if stage is not None and stage not in IMAGE_STAGES:
        return None
    res = resolve(run_dir)
    if res.ok:
        intake = _json(Path(run_dir) / "intake.json") or {}
        if stage in PAID_IMAGE_STAGES and res.status != "provided" and not intake.get("test_run"):
            return (f"brand colors are only a proposal (palette_status {res.status}), not confirmed by the "
                    f"client: no paid image render may start on a production run. Ask the client: {ASK} "
                    "Record the answer with scripts/brand_colors.py record.")
        return None
    return ("brand colors unresolved, no image stage may start. Tried: "
            + "; ".join(res.tried) + f". Ask the client: {ASK} Record the answer with "
            "scripts/brand_colors.py record.")


def _hex(value, role):
    if isinstance(value, (list, tuple)):  # the answers file may carry one color as a one-item list
        if len(value) != 1:
            raise ValueError(f"{role}: {list(value)!r} is a list of colors; this role takes exactly one")
        value = value[0]
    text = str(value).strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", text):
        raise ValueError(f"{role}: {value!r} is not a color code; send #RRGGBB, not a color name")
    return "#" + text.upper()


def _roles(primary, text, backgrounds, secondary=None, accents=()):
    roles = {"primary": _hex(primary, "primary")}
    if secondary:
        roles["secondary"] = _hex(secondary, "secondary")
    if accents:
        roles["accent"] = [_hex(a, "accent") for a in accents]
    roles["background"] = [_hex(b, "background") for b in backgrounds]
    roles["text"] = _hex(text, "text")
    if not roles["background"]:
        raise ValueError("background: at least one background color is required")
    return roles


def _write_brand(run_dir, roles, source, extra=None):
    run_dir = Path(run_dir)
    intake_path = run_dir / "intake.json"
    intake = _json(intake_path)
    if not intake or not intake.get("brand_owner"):
        raise ValueError("intake.json with a brand_owner must exist before colors are recorded")
    existing = _find(str(intake.get("brand_file") or ""), run_dir) if intake.get("brand_file") else None
    in_run = existing is not None and run_dir.resolve() in existing.resolve().parents
    target = existing if in_run else run_dir / CLIENT_BRAND
    brand = _json(target) if in_run else _json(TEMPLATE)
    if brand is None:
        raise ValueError(f"cannot read the brand file to update: {target}")
    # Slots gold/navy/cream are positional (accent-CTA, dark, light) in the brand-file form
    # shared with shared-utils; the five roles are kept verbatim in palette_roles.
    palette = {"gold": roles["primary"], "navy": roles["text"], "cream": roles["background"][0]}
    if roles.get("secondary"):
        palette["secondary"] = roles["secondary"]
    for i, a in enumerate(roles.get("accent", []), 1):
        palette[f"accent{i}"] = a
    for i, b in enumerate(roles["background"][1:], 2):
        palette[f"background{i}"] = b
    brand["palette"], brand["palette_roles"] = palette, roles
    brand.pop("_palette_note", None)
    slug = re.sub(r"[^a-z0-9]+", "-", str(intake["brand_owner"]).lower()).strip("-")
    brand["brand_id"] = slug or brand.get("brand_id")
    brand["source"] = source
    brand.update(extra or {})
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(brand, indent=2) + "\n", encoding="utf-8")
    if not in_run:
        intake["brand_file"] = CLIENT_BRAND
        intake_path.write_text(json.dumps(intake, indent=2) + "\n", encoding="utf-8")
    return target


def record(run_dir, primary, text, backgrounds, secondary=None, accents=()):
    roles = _roles(primary, text, backgrounds, secondary, accents)
    return _write_brand(run_dir, roles, f"client answer recorded {date.today().isoformat()} (brand_colors.py record)",
                        {"palette_status": "provided"})


def _answer(doc, key):
    e = (doc.get("answers") or {}).get(key)
    return e if isinstance(e, dict) and e.get("status") in ("provided", "suggested", "default_to_confirm") else None


def font_file_for(display_font=None):
    """A real font file for the wordmark, or None when this machine carries none.

    Order: the brand's own display font by name, then the recorded wordmark font, then a
    serif fallback. A name that resolves to nothing is never silently swapped for another
    family without being recorded, so the caller stores which file was used."""
    candidates = [str(display_font or "").strip()]
    candidates += list(FALLBACK_FONTS)
    for name in candidates:
        if not name:
            continue
        base = Path(name).name
        names = [base] if base.lower().endswith((".ttf", ".ttc", ".otf")) else \
            [base + ext for ext in (".ttf", ".ttc", ".otf")]
        for directory in FONT_DIRS:
            for candidate in names:
                # Linux keeps no font in /usr/share/fonts itself, only in folders below it
                for path in (directory / candidate, *sorted(directory.rglob(glob.escape(candidate)))):
                    if path.is_file():
                        return path
    return None


def render_wordmark(run_dir, text, roles, display_font=None):
    """Set the client's business name in type as the run's logo file (WORDMARK_REL).

    This is the wordmark answer made real: the client's own words, in the client's own text
    color, on a transparent plate, with the size, the font file and every hash recorded so
    the Design Board's logo check, SOP-GIP-02's review and the page's image slot all bind to
    the same bytes. Nothing is drawn that the client did not say, and nothing is returned when
    it cannot be produced: the caller records that instead of a made-up logo.

    Returns {files, masthead_files, origin, wordmark_text, sha256, size, font, font_sha256,
    color}. Raises ValueError naming exactly what is missing (a name, Pillow, a font file).
    """
    name = " ".join(str(text or "").split())
    if not name:
        raise ValueError("the wordmark needs the client's business name and none is recorded")
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        raise ValueError("Pillow is not installed here, so the business name cannot be set in type")
    font_path = font_file_for(display_font)
    if font_path is None:
        raise ValueError("no font file is installed on this machine (looked in "
                         + ", ".join(str(d) for d in FONT_DIRS) + ")")
    size = WORDMARK_HEIGHT_PX
    font = ImageFont.truetype(str(font_path), size)
    box = font.getbbox(name) or (0, 0, 1, 1)
    while (box[2] - box[0]) + 2 * WORDMARK_PADDING_PX > WORDMARK_MAX_WIDTH_PX and size > 24:
        size -= 8
        font = ImageFont.truetype(str(font_path), size)
        box = font.getbbox(name) or (0, 0, 1, 1)
    width = max(1, box[2] - box[0])
    height = max(1, box[3] - box[1])
    color = _hex(roles.get("text") or "#1A1A1A", "text")
    image = Image.new("RGBA", (width + 2 * WORDMARK_PADDING_PX, height + 2 * WORDMARK_PADDING_PX),
                      (0, 0, 0, 0))
    ImageDraw.Draw(image).text(
        (WORDMARK_PADDING_PX - box[0], WORDMARK_PADDING_PX - box[1]), name, font=font, fill=color)
    target = Path(run_dir) / WORDMARK_REL
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG", optimize=True)
    return {"files": WORDMARK_REL, "masthead_files": WORDMARK_REL, "origin": "wordmark",
            "wordmark_text": name, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "size": [image.width, image.height], "font": font_path.name,
            "font_sha256": hashlib.sha256(font_path.read_bytes()).hexdigest(), "color": color}


def brand_extras_from_answers(doc, founder_photos=(), run_dir=None, roles=None):
    """fonts, logo, photos and the palette status the answers file decides. Nothing here is invented:
    what the client did not give stays CLIENT_MUST_SUPPLY with an explicit status.

    With ``run_dir`` and ``roles`` the logo answer is made real: a wordmark answer (or a client
    who sent nothing yet) is set in type at WORDMARK_REL, so the Design Board and the pages get
    an existing logo file instead of a sentinel, and the produced file carries its hash."""
    statuses = [(_answer(doc, k) or {}).get("status") for k in
                ("brand_colors", "brand_primary", "brand_secondary", "brand_accent", "brand_background")]
    pstatus = ("default_to_confirm" if "default_to_confirm" in statuses
               else "suggested" if "suggested" in statuses else "provided")
    extra = {"palette_status": pstatus}
    fonts = _answer(doc, "fonts")
    if fonts and isinstance(fonts["value"], dict) and fonts["value"].get("mode") == "given":
        f = fonts["value"]
        extra["fonts"] = {"display": f["display"], "body": f["body"], "accent": f["display"]}
        extra["fonts_status"] = fonts["status"]
    else:
        extra["fonts"] = {"display": SENTINEL, "body": SENTINEL, "accent": SENTINEL}  # derive-document policy applies
        extra["fonts_status"] = (fonts or {}).get("status") or "default_to_confirm"
        pair = (fonts or {}).get("value", {}).get("suggested") if fonts and isinstance(fonts["value"], dict) else None
        if pair:
            extra["fonts_suggested"] = {k: pair[k] for k in ("display", "body", "accent") if k in pair}
    logo = _answer(doc, "logo")
    lv = logo["value"] if logo and isinstance(logo["value"], dict) else {}
    logo_status = (logo or {}).get("status") or "default_to_confirm"
    if lv.get("mode") == "file" and lv.get("path"):
        extra["logo"] = {"files": lv["path"], "masthead_files": lv["path"], "status": logo_status,
                         "origin": "client_file"}
        given = _find(str(lv["path"]), Path(run_dir)) if run_dir is not None else None
        if given is not None and given.is_file():  # the client's file, hashed as handed over
            extra["logo"]["sha256"] = hashlib.sha256(given.read_bytes()).hexdigest()
    else:
        name = lv.get("text") or (_answer(doc, "business_name") or {}).get("value")
        word = None
        if run_dir is not None and roles:
            display = None
            fonts_value = (_answer(doc, "fonts") or {}).get("value")
            if isinstance(fonts_value, dict):
                display = fonts_value.get("display")
            try:
                word = render_wordmark(run_dir, name, roles, display)
            except ValueError as exc:
                extra["logo_unproduced"] = str(exc)  # recorded, never covered by a made-up file
        if word:
            extra["logo"] = {**word, "status": logo_status}
        else:
            extra["logo"] = {"files": SENTINEL, "masthead_files": SENTINEL, "wordmark_text": name or SENTINEL,
                             "status": logo_status}
    pf = _answer(doc, "photos_founder")
    perm = _answer(doc, "photos_permission")
    wants = bool(pf and pf["value"] == "yes" and (perm or {}).get("value") == "yes")
    extra["photos"] = {"status": (pf or {}).get("status") or "default_to_confirm",
                       "permission": (perm or {}).get("value") or "not_asked",
                       "empty_frame": not (wants and founder_photos),
                       "likeness_generation": "never"}
    extra["founder_photos"] = list(founder_photos) if wants and founder_photos else SENTINEL
    rep = _answer(doc, "representation")
    if rep and isinstance(rep["value"], str):
        extra["people_rule"] = rep["value"]
    return extra


def record_from_answers(run_dir, answers_path, founder_photos=()):
    """Write the run's client brand file from the intake answers file (see module docstring)."""
    doc = _json(answers_path)
    if not doc or doc.get("schema") != "client-intake-answers/v1":
        raise ValueError(f"{answers_path} is not a client-intake-answers/v1 file")

    def role(key):
        a = _answer(doc, f"brand_{key}")
        return a["value"] if a else None

    if not role("primary"):
        raise ValueError("the answers file has no primary color yet; ask the client (or apply the safe default) before the brand file is written")
    bg = role("background") or ["#FFFFFF"]
    acc = role("accent") or []
    roles = _roles(role("primary"), role("text") or "#1A1A1A", bg if isinstance(bg, list) else [bg], role("secondary"),
                   acc if isinstance(acc, list) else [acc])
    # The logo answer is produced here, not described: a wordmark answer becomes a real file
    # the Design Board and the pages place, and its hash travels with the brand file.
    extra = brand_extras_from_answers(doc, founder_photos, run_dir=Path(run_dir), roles=roles)
    return _write_brand(run_dir, roles, f"client answers file {date.today().isoformat()} (brand_colors.py record-answers)", extra)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").add_argument("run_dir", type=Path)
    r = sub.add_parser("record")
    r.add_argument("run_dir", type=Path)
    r.add_argument("--primary", required=True)
    r.add_argument("--secondary")
    r.add_argument("--accent", action="append", default=[])
    r.add_argument("--background", action="append", required=True)
    r.add_argument("--text", required=True)
    ra = sub.add_parser("record-answers")
    ra.add_argument("run_dir", type=Path)
    ra.add_argument("--answers-file", type=Path, required=True)
    ra.add_argument("--founder-photo", action="append", default=[])
    a = p.parse_args(argv)
    if not a.run_dir.is_dir():
        print(f"FAIL: run dir {a.run_dir} does not exist")
        return 2
    if a.cmd in ("record", "record-answers"):
        try:
            if a.cmd == "record":
                path = record(a.run_dir, a.primary, a.text, a.background, a.secondary, a.accent)
            else:
                path = record_from_answers(a.run_dir, a.answers_file, a.founder_photo)
        except ValueError as exc:
            print(f"REFUSED: {exc}")
            return 1
        print(f"RECORDED brand colors in {path}")
    res = resolve(a.run_dir)
    if res.ok:
        print(f"BRAND_COLORS_RESOLVED source={res.source} file={res.path}")
        for name, value in res.palette.items():
            print(f"  {name} {value}")
        print(res.block())
        if res.status != "provided":
            label = {"default_to_confirm": "a neutral default that belongs to no client", "suggested": "only suggested"}[res.status]
            print(f"TO CONFIRM: these colors are {label}, not confirmed by the client yet. "
                  "The build continues; report this at delivery and ask the client to confirm or send their own.")
        return 0
    print("BRAND_COLORS_MISSING; no wireframe, mockup or image stage may start. Sources tried:")
    for line in res.tried:
        print(f"  - {line}")
    print(f"ASK THE CLIENT: {ASK}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
