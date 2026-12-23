"""Launch design tokens: resolve a client brand file into design tokens.

Owner: S71. Implements doc 16 section 1 (component inventory: "Launch
design tokens and brand loader") and section 2 (brand source of truth:
the resolver supplies colors, typography, logo/wordmark assets, founder
portraits, spacing/shape rules, voice, image direction and permitted
component variants).

Input is a brand record in the Skill 71 brand file form
(71-blackceo-signature-page/assets/brand/brand.schema.json): palette,
logo_only_colors, fonts, logo, founder_photos, page_design_rules and so
on. Values equal to a ``*_MUST_SUPPLY`` sentinel (TREVOR_MUST_SUPPLY,
CLIENT_MUST_SUPPLY), empty strings and absent keys are MISSING data.
Missing values are reported in the resolution's ``missing`` list and the
corresponding tokens are ``None``. This module never invents a brand
value: no fallback palette, no default font name, no lookalike asset.

Spacing and radius scales are design-library defaults owned by this
component (the brand file form carries no spacing fields); they are
labeled ``library_default`` in the resolution so nobody mistakes them
for client brand values.

``resolve_tokens(brand, foundation=True)`` adds the design system 2
foundation (type scale, spacing steps, corners, depth, motion, safe
pairs) from ../foundation.json and the brand's own colors. The default
returns the document exactly as it was before the foundation existed,
and its CSS differs by one line: ``--sl-color-on-accent``, the popup
button's label color.

Deterministic, standard library only.
"""

import json
import math
import os
import re

TOKEN_VERSION = "1.0.0"
COMPONENT_NAME = "design-tokens"
COMPONENT_OWNER = "S71"

_MISSING_SUFFIX = "_MUST_SUPPLY"

# Design-library defaults (NOT brand values). The brand file form has no
# spacing/shape fields, so the shared component library owns this scale
# until a brand schema migration adds brand-supplied values.
LIBRARY_SPACING = {
    "xs": "0.25rem",
    "sm": "0.5rem",
    "md": "1rem",
    "lg": "1.5rem",
    "xl": "2.5rem",
    "section": "4rem",
}
LIBRARY_RADII = {
    "sm": "4px",
    "md": "8px",
    "lg": "16px",
    "pill": "999px",
}


def is_missing(value):
    """True when a brand value is absent or a *_MUST_SUPPLY sentinel."""
    if value is None:
        return True
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return True
        if stripped.endswith(_MISSING_SUFFIX):
            return True
    return False


def _value_or_none(value):
    return None if is_missing(value) else value


def _font_key(value):
    return str(value).replace('"', "").replace("'", "").strip().lower()


def is_banned_font(brand, value):
    """True when a font name is in the brand file's banned_fonts."""
    if is_missing(value):
        return False
    banned = {_font_key(f) for f in (brand.get("banned_fonts") or [])}
    return _font_key(value) in banned


def _collect_missing(brand):
    missing = []

    def note(field, value):
        if is_missing(value):
            missing.append({"field": field, "state": "must_supply"})

    palette = brand.get("palette") or {}
    for key in ("gold", "navy", "cream"):
        note("palette." + key, palette.get(key))
    logo_only = brand.get("logo_only_colors") or {}
    for key in ("black", "white"):
        note("logo_only_colors." + key, logo_only.get(key))
    fonts = brand.get("fonts") or {}
    for key in ("display", "body", "accent"):
        note("fonts." + key, fonts.get(key))
        if is_banned_font(brand, fonts.get(key)):
            missing.append({"field": "fonts." + key, "state": "banned_font"})
    logo = brand.get("logo") or {}
    note("logo.files", logo.get("files"))
    note("logo.masthead_files", logo.get("masthead_files"))
    note("founder_photos", brand.get("founder_photos"))
    note("people_rule", brand.get("people_rule"))
    return missing


def _is_hex(value):
    return re.fullmatch(r"#[0-9A-Fa-f]{6}", str(value)) is not None


def _check_colors(brand):
    for group in ("palette", "logo_only_colors"):
        for key, value in (brand.get(group) or {}).items():
            if not is_missing(value) and not _is_hex(value):
                raise ValueError("%s.%s: %r is not a #RRGGBB color" % (group, key, value))


def _luminance(value):
    channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one, other):
    """WCAG contrast ratio of two #RRGGBB colors, 1 to 21."""
    low, high = sorted((_luminance(one), _luminance(other)))
    return (high + 0.05) / (low + 0.05)


def _safe_pairs(colors, limits):
    """Every text color on every ground, with what that pair may be used for."""
    grounds = {role: colors[role] for role in ("accent", "ground_dark", "ground_light")}
    grounds.update({"palette." + k: v for k, v in colors["palette"].items()
                    if k not in ("gold", "navy", "cream")})
    texts = dict(grounds, logo_black=colors["logo_black"], logo_white=colors["logo_white"])
    pairs = []
    for ground, ground_value in grounds.items():
        for text, text_value in texts.items():
            if ground_value is None or text_value is None:
                continue
            ratio = contrast(text_value, ground_value)
            use = ("body" if ratio >= limits["body"]
                   else "large type only" if ratio >= limits["large"] else "never")
            # Rounded down, so a pair just under a limit never prints as the limit.
            pairs.append({"text": text, "text_color": text_value, "ground": ground,
                          "ground_color": ground_value,
                          "contrast": math.floor(ratio * 100) / 100, "use": use})
    return pairs


def _load_spec():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "foundation.json")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _readable_on(ground, pairs, spec):
    """The first of the ground's text colors that is safe for body text on it
    (None when there is none), and whether there was any pair to judge."""
    rows = {row["text"]: row for row in pairs if row["ground"] == ground}
    tried = [rows[text] for text in spec["readable_text"][ground] if text in rows]
    return next((row["text_color"] for row in tried if row["use"] == "body"), None), bool(tried)


def _fluid(phone_px, desktop_px, viewport):
    """A CSS length that grows from phone_px to desktop_px between the two viewports."""
    def rem(px):
        return "%grem" % round(px / 16, 4)
    if phone_px == desktop_px:
        return rem(phone_px)
    slope = (desktop_px - phone_px) / (viewport["desktop"] - viewport["phone"])
    return "clamp(%s, %s + %gvw, %s)" % (
        rem(phone_px), rem(phone_px - slope * viewport["phone"]), round(slope * 100, 4), rem(desktop_px))


def _type_scale(brand, spec, viewport):
    """Eight sizes from one ratio. The brand's optional ``type_sizes`` (px on a
    phone, for a step that has a floor) replaces a size, never a floor."""
    floors = spec["floors_px"]
    wanted = brand.get("type_sizes") or {}
    if not isinstance(wanted, dict):
        raise ValueError("type_sizes must be an object of step name to px")
    for name, px in wanted.items():
        if name not in floors:
            raise ValueError("type_sizes.%s is not one of: %s" % (name, ", ".join(floors)))
        if isinstance(px, bool) or not isinstance(px, (int, float)) or not floors[name] <= px < math.inf:
            raise ValueError("type_sizes.%s: %r is under the %s px phone floor or is not a size"
                             % (name, px, floors[name]))
    phone_base = wanted.get("body", spec["base_px"]["phone"])
    desktop_base = max(phone_base, spec["base_px"]["desktop"])
    steps = []
    for step in spec["steps"]:
        name, power = step["name"], step["power"]
        phone = wanted.get(name, max(phone_base * spec["ratio"]["phone"] ** power,
                                     floors.get(name, floors["small"])))
        desktop = max(desktop_base * spec["ratio"]["desktop"] ** power, phone)
        steps.append({"name": name, "phone_px": round(phone, 2), "desktop_px": round(desktop, 2),
                      "line_height": step["line_height"], "css": _fluid(phone, desktop, viewport)})
    return steps


def _mix(role, strength_pct, over):
    # color-mix over the brand variables: validate_page.py refuses any rgba() or new hex on a page.
    return "color-mix(in srgb, var(--sl-color-%s) %s%%, %s)" % (role.replace("_", "-"), strength_pct, over)


def _resolve_foundation(brand, colors, missing):
    spec = _load_spec()
    _check_colors(brand)
    viewport = spec["viewport_px"]
    pairs = _safe_pairs(colors, spec["contrast"])

    readable = {}
    for ground in spec["readable_text"]:
        readable[ground], tried = _readable_on(ground, pairs, spec)
        if tried and readable[ground] is None:
            missing.append({"field": "readable_text." + ground, "state": "no_safe_pair"})

    has_dark = colors["ground_dark"] is not None
    foundation = {
        "type_scale": _type_scale(brand, spec["type"], viewport),
        "line_length": spec["line_length"],
        "spacing_px": [spec["spacing"]["base_px"] * n for n in spec["spacing"]["multiples"]],
        "section_rhythm": dict(spec["section_rhythm_px"], css=_fluid(
            spec["section_rhythm_px"]["phone"], spec["section_rhythm_px"]["desktop"], viewport)),
        "shadows": [s["offset"] + " " + _mix("ground_dark", s["strength_pct"], "transparent")
                    for s in spec["shadows"]] if has_dark else None,
        "hairline": (spec["hairline"]["line"] + " " + _mix(
            "ground_dark", spec["hairline"]["strength_pct"], "transparent")) if has_dark else None,
        "motion": spec["motion"],
        "safe_pairs": pairs,
        "readable_text": readable,
    }
    if brand.get("allow_own_color_mixes") is True:
        foundation["color_mixes"] = [
            {"name": m["name"], "color": m["color"], "color_value": colors[m["color"]],
             "over": m["over"], "over_value": colors[m["over"]], "strength_pct": m["strength_pct"],
             "css": _mix(m["color"], m["strength_pct"],
                         "var(--sl-color-%s)" % m["over"].replace("_", "-"))}
            for m in spec["color_mixes"]
            if colors[m["color"]] is not None and colors[m["over"]] is not None]
    return foundation, spec["corners"]


def resolve_tokens(brand, foundation=False, design_style=None):
    """Resolve a brand record (dict) into the shared token document.

    Returns a dict with: brand_id, token_version, colors (role tokens +
    the raw brand palette), typography, assets, spacing, radii, rules,
    missing (every brand-sourced value that is absent/sentinel) and
    complete (True only when no brand-sourced value is missing).
    Unresolved tokens are None, never substituted.

    foundation=True adds the ``foundation`` key (design system 2) and
    refuses, by field name, a brand value it cannot honor (ValueError).
    design_style is the client's intake answer, A, B or C: it sets the
    corner sizes. Without one the corners stay the library defaults.
    """
    if not isinstance(brand, dict):
        raise TypeError("brand must be a dict (parsed brand file)")

    palette = brand.get("palette") or {}
    logo_only = brand.get("logo_only_colors") or {}
    fonts = brand.get("fonts") or {}
    logo = brand.get("logo") or {}
    missing = _collect_missing(brand)

    colors = {
        # Role tokens mapped from the brand palette keys. The brand file
        # form fixes the palette keys (gold/navy/cream); the page design
        # rules in that same form name gold the accent/CTA color and
        # navy/cream the alternating grounds.
        "accent": _value_or_none(palette.get("gold")),
        "ground_dark": _value_or_none(palette.get("navy")),
        "ground_light": _value_or_none(palette.get("cream")),
        "logo_black": _value_or_none(logo_only.get("black")),
        "logo_white": _value_or_none(logo_only.get("white")),
        # Raw brand palette, exposed verbatim so consumers are not
        # forced through the role mapping.
        "palette": {k: _value_or_none(v) for k, v in palette.items()},
        "logo_only": {k: _value_or_none(v) for k, v in logo_only.items()},
        "color_tolerance": brand.get("color_tolerance"),
    }
    def font(key):
        # A banned font is never a token: it stays named in `missing`.
        value = _value_or_none(fonts.get(key))
        return None if is_banned_font(brand, value) else value

    typography = {
        "display": font("display"),
        "body": font("body"),
        "accent": font("accent"),
        "banned_fonts": list(brand.get("banned_fonts") or []),
        "font_policy": brand.get("font_policy"),
    }
    assets = {
        "logo_files": _value_or_none(logo.get("files")),
        "masthead_files": _value_or_none(logo.get("masthead_files")),
        "founder_photos": _value_or_none(brand.get("founder_photos")),
    }
    rules = {
        "people_rule": _value_or_none(brand.get("people_rule")),
        "creative_direction": brand.get("default_creative_direction"),
        "page_design_rules": list(brand.get("page_design_rules") or []),
        "banned_page_patterns": list(brand.get("banned_page_patterns") or []),
    }
    document = {
        "brand_id": brand.get("brand_id"),
        "token_version": TOKEN_VERSION,
        "component": COMPONENT_NAME,
        "owner": COMPONENT_OWNER,
        "colors": colors,
        "typography": typography,
        "assets": assets,
        "spacing": {"source": "library_default", "scale": dict(LIBRARY_SPACING)},
        "radii": {"source": "library_default", "scale": dict(LIBRARY_RADII)},
        "rules": rules,
        "missing": missing,
        "complete": not missing,
    }
    if foundation:
        document["foundation"], corners = _resolve_foundation(brand, colors, missing)
        document["complete"] = not missing
        if design_style is not None:
            if design_style not in corners:
                raise ValueError("design_style: %r is not one of %s" % (design_style, ", ".join(corners)))
            document["radii"] = {"source": "design_style", "scale": corners[design_style]}
        else:
            document["radii"]["scale"]["button"] = LIBRARY_RADII["md"]
    return document


_CSS_COLOR_VARS = (
    ("--sl-color-accent", "accent"),
    ("--sl-color-ground-dark", "ground_dark"),
    ("--sl-color-ground-light", "ground_light"),
    ("--sl-color-logo-black", "logo_black"),
    ("--sl-color-logo-white", "logo_white"),
)
_CSS_FONT_VARS = (
    ("--sl-font-display", "display"),
    ("--sl-font-body", "body"),
    ("--sl-font-accent", "accent"),
)

# Font-family CSS (D13FU3): a fall-back stack is data from the run's font map, so only plain names get through.
_CSS_GENERIC_FAMILIES = frozenset(("serif", "sans-serif", "monospace", "cursive", "fantasy"))
_CSS_WIDE_KEYWORDS = frozenset(("inherit", "initial", "unset", "revert", "revert-layer", "default"))
_FONT_UNSAFE_CHARS = frozenset('"\\<>{};')
_PLAIN_FAMILY = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def _checked_font_name(name, role, where):
    """A family name from the font map with no character that could close the CSS string or style element."""
    if not isinstance(name, str):
        raise ValueError("font %s: %s is not a text family name" % (role, where))
    name = name.strip()
    if not name:
        raise ValueError("font %s: %s is empty" % (role, where))
    bad = sorted({char for char in name
                  if char in _FONT_UNSAFE_CHARS or ord(char) < 32 or ord(char) == 127})
    if bad:
        raise ValueError("font %s: %s %r carries %r, which could break out of the page style"
                         % (role, where, name[:60], "".join(bad)))
    return name


def font_stack_css(family, fallback_stack, role="font"):
    """One role's CSS font-family list: the family, then that role's fall-back stack.

    The family is always quoted and written once: a stack entry equal to the family is
    skipped. A stack of None or [] writes the family alone. Multi-word names stay quoted,
    generic families stay bare, and an entry that could break out of the style part raises
    ValueError naming the role.
    """
    family = _checked_font_name(family, role, "family")
    if fallback_stack is None or fallback_stack == []:
        return '"%s"' % family
    if not isinstance(fallback_stack, list):
        raise ValueError("font %s: fallback_stack is not a list of family names" % role)
    parts, seen = ['"%s"' % family], {_font_key(family)}
    for raw in fallback_stack:
        name = _checked_font_name(raw, role, "fallback_stack entry")
        key = _font_key(name)
        if key in seen:
            continue
        seen.add(key)
        if name.lower() in _CSS_GENERIC_FAMILIES:
            parts.append(name.lower())
        elif name.lower() in _CSS_WIDE_KEYWORDS or not _PLAIN_FAMILY.fullmatch(name):
            parts.append('"%s"' % name)
        else:
            parts.append(name)
    return ", ".join(parts)


def _foundation_css(foundation):
    lines = []

    def add(name, value):
        if value is not None:
            lines.append("  --sl-%s: %s;" % (name, value))

    for step in foundation["type_scale"]:
        add("text-" + step["name"], step["css"])
        add("leading-" + step["name"], step["line_height"])
    for device, limits in foundation["line_length"].items():
        add("measure-" + device, limits["css"])
    for number, px in enumerate(foundation["spacing_px"], 1):
        add("space-%d" % number, "%grem" % (px / 16))
    add("section-rhythm", foundation["section_rhythm"]["css"])
    for number, shadow in enumerate(foundation["shadows"] or [], 1):
        add("shadow-%d" % number, shadow)
    add("hairline", foundation["hairline"])
    for name, value in foundation["motion"]["durations"].items():
        add("duration-" + name, value)
    for name, value in foundation["motion"]["easings"].items():
        add("ease-" + name, value)
    for ground, value in foundation["readable_text"].items():
        add("color-on-" + ground.replace("_", "-"), value)
    for mix in foundation.get("color_mixes", []):
        add("mix-" + mix["name"], mix["css"])
    return lines


def _old_page_on_accent(colors):
    """The readable color on the accent for a page without the foundation, or None.

    It is the choice design system 2 makes. None leaves the popup button's label
    as it was. Such a page is never refused: a color that is not #RRGGBB is
    skipped, and a tokens.py installed without foundation.json judges nothing.
    """
    try:
        spec = _load_spec()
    except FileNotFoundError:
        return None
    judged = {key: colors.get(key) if _is_hex(colors.get(key)) else None for _, key in _CSS_COLOR_VARS}
    return _readable_on("accent", _safe_pairs(dict(judged, palette={}), spec["contrast"]), spec)[0]


def tokens_to_css(resolution, font_fallbacks=None):
    """Render resolved tokens as a CSS :root custom-property block.

    Only resolved (non-None) values are emitted. A missing brand value
    produces NO variable, so a component falls back to inherited page
    styling instead of a silently invented brand value.

    font_fallbacks (optional) is {role: fallback_stack} from the run's font
    map: each font variable is written as the family then that role's stack.
    """
    lines = [":root {"]
    colors = resolution.get("colors") or {}
    for var, key in _CSS_COLOR_VARS:
        value = colors.get(key)
        if value is not None:
            lines.append("  %s: %s;" % (var, value))
    typography = resolution.get("typography") or {}
    stacks = font_fallbacks if isinstance(font_fallbacks, dict) else {}
    for var, key in _CSS_FONT_VARS:
        value = typography.get(key)
        if value is not None:
            stack = stacks.get(key)
            if stack is None or stack == []:
                lines.append('  %s: "%s";' % (var, value))
            else:
                lines.append("  %s: %s;" % (var, font_stack_css(value, stack, key)))
    spacing = (resolution.get("spacing") or {}).get("scale") or {}
    for key in ("xs", "sm", "md", "lg", "xl", "section"):
        if key in spacing:
            lines.append("  --sl-space-%s: %s;" % (key, spacing[key]))
    radii = (resolution.get("radii") or {}).get("scale") or {}
    for key in ("sm", "md", "lg", "pill", "button"):
        if key in radii:
            lines.append("  --sl-radius-%s: %s;" % (key, radii[key]))
    if resolution.get("foundation"):
        lines.extend(_foundation_css(resolution["foundation"]))
    else:
        on_accent = _old_page_on_accent(colors)
        if on_accent is not None:
            lines.append("  --sl-color-on-accent: %s;" % on_accent)
    lines.append("}")
    return "\n".join(lines) + "\n"


def page_css(resolution, font_fallbacks=None):
    """tokens_to_css() plus the base rules that make a page USE the tokens.

    Every page renderer (Skill 71 and Skills 78 to 82) emits this one block:
    the :root variables and rules that read only var(--sl-*), so the page's
    colors and fonts are the client's own. A token that did not resolve
    produces no rule, never a default font or color. font_fallbacks is
    passed to tokens_to_css() (D13FU3).
    """
    colors = resolution.get("colors") or {}
    typography = resolution.get("typography") or {}
    body = []
    if colors.get("ground_light") is not None:
        body.append("background: var(--sl-color-ground-light);")
    if colors.get("ground_dark") is not None:
        body.append("color: var(--sl-color-ground-dark);")
    if typography.get("body") is not None:
        body.append("font-family: var(--sl-font-body);")
    lines = []
    if body:
        lines.append("body { %s }" % " ".join(body))
    if typography.get("body") is not None:
        lines.append("button, input, select, textarea { font-family: inherit; }")
    if typography.get("display") is not None:
        lines.append("h1, h2, h3, h4, h5, h6 { font-family: var(--sl-font-display); }")
    cta = []
    if colors.get("accent") is not None:
        cta.append("background: var(--sl-color-accent);")
    readable = (resolution.get("foundation") or {}).get("readable_text") or {}
    if readable.get("accent") is not None:
        cta.append("color: var(--sl-color-on-accent);")
    elif colors.get("ground_dark") is not None:
        cta.append("color: var(--sl-color-ground-dark);")
    if typography.get("accent") is not None:
        cta.append("font-family: var(--sl-font-accent);")
    if cta:
        lines.append(".sl-cta, button.sl-cta { %s }" % " ".join(cta))
    if readable.get("accent") is not None:
        # design.css's own label rule reads the same variable; this one gives the same color on a page
        # that carries this block with an earlier design.css.
        lines.append(".sl-popup .sl-popup-submit { color: var(--sl-color-on-accent); }")
    return tokens_to_css(resolution, font_fallbacks) + "".join(line + "\n" for line in lines)


def resolution_to_json(resolution):
    """Stable JSON rendering of a token resolution (sorted keys)."""
    return json.dumps(resolution, indent=2, sort_keys=True) + "\n"
