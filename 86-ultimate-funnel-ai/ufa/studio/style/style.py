"""F68 — restyle text, sections and pictures without free HTML or CSS.

Two commands that need no model, each one new revision, one undo point and one card:

    page.set_style     one property from F64's fixed list on one named block
    page.swap_picture  replace a picture from F14's media library, keeping its size box and alt text

Every listed property applies to the named block only: bytes before its start and after its end are
never touched. A property or value not on the list, a colour outside the page's palette and the
brand's stored colours, a colour outside a range, and any script, style or markup in a value are
refused with a reason and nothing is written. A link target must be a page of this campaign, a stored
booking or checkout address, or an address that passes F21's link safety check. After each change
Skill 71's page checks run through F22's adapter with no look (so phase one's D12 measured design
checks run for a design system 2 page), and a revision that fails is kept marked needs_look.
"""
from __future__ import annotations

import copy
import json
import re
from urllib.parse import urlsplit

from ufa.adapters.skill71 import asking
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAvailable, Refusal
from ufa.releases.history import markup
from ufa.releases.history.history import History, _one_line

from . import blocks

STYLE_PROPERTIES = ("corner", "fit", "opacity", "visible", "text_size", "bold", "italic", "underline",
                    "strike_through", "alignment", "colour", "link")
PICTURE_ONLY = {"corner", "fit", "opacity"}
TEXT_PROPERTIES = {"text_size", "bold", "italic", "underline", "strike_through", "alignment", "colour", "link"}
TEXT_KINDS = {"heading", "text", "list_item", "button"}
BOOL_PROPERTIES = {"visible", "bold", "italic", "underline", "strike_through"}
TEXT_SIZES = ("xs", "sm", "md", "lg", "xl", "2xl")
TEXT_SCALE_VARS = {"xs": "small", "sm": "body", "md": "lead", "lg": "subheading", "xl": "heading", "2xl": "opening"}
TEXT_SCALE_REM = {"xs": "0.75rem", "sm": "0.875rem", "md": "1rem", "lg": "1.25rem", "xl": "1.5rem", "2xl": "2rem"}
FIT_CSS = {"fill the box": "cover", "fit inside it": "contain"}
ALIGN_CSS = {"left": "left", "centre": "center", "right": "right"}
COLOUR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
LINK_VALUE_RE = re.compile(r"^[^\s\r\n]+$")
SCRIPT_STYLE_RE = re.compile(r"(?i)<\s*/?\s*(script|style)\b")
HEX6_RE = re.compile(r"(?<![0-9A-Fa-f])#([0-9A-Fa-f]{6})(?![0-9A-Fa-f])")
HEX3_RE = re.compile(r"(?<![0-9A-Fa-f])#([0-9A-Fa-f]{3})(?![0-9A-Fa-f])")
RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\b", re.I)
CSS_TOKEN_RE = re.compile(r"(--[A-Za-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})(?![0-9A-Fa-f])")
CSS_VAR_DEF_RE = re.compile(r"(--sl-text-[a-z0-9-]+)\s*:")

_ID = {"type": "string", "pattern": blocks.ID_PATTERN}
_REV = {"type": "integer", "minimum": 1}
INPUT_SCHEMAS = {
    "page.set_style": {
        "type": "object", "additionalProperties": False,
        "required": ["page", "revision", "block_id", "property", "value"],
        "properties": {"page": _ID, "revision": _REV, "block_id": _ID,
                       "property": {"type": "string", "minLength": 1}, "value": {}},
    },
    "page.swap_picture": {
        "type": "object", "additionalProperties": False,
        "required": ["page", "revision", "block_id", "media_ref"],
        "properties": {"page": _ID, "revision": _REV, "block_id": _ID,
                       "media_ref": {"type": "string", "minLength": 1}},
    },
}


class _Refuse(Exception):
    def __init__(self, message, *, code="invalid_input", retry="never",
                 recovery="Look at the present version and ask again.", **more):
        super().__init__(message)
        self.code, self.retry, self.recovery, self.more = code, retry, recovery, more


class _NeedsLook(Exception):
    def __init__(self, answer):
        super().__init__("the page check did not pass")
        self.answer = answer


def _f21_link_ok(value):
    """F21's link safety check: https only, no user info, no personal detail, no spaces."""
    if not isinstance(value, str) or not value or len(value) > 2048 or "@" in value:
        return False
    if not LINK_VALUE_RE.fullmatch(value):
        return False
    schema, file = validate.resolve("#/$defs/https_url", "common.json")
    if validate.problems(value, schema, file, "link"):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.netloc) and parts.username is None and parts.password is None


def _css_text(html):
    chunks = [match.group(1) for match in re.finditer(r"<style\b[^>]*>(.*?)</style>", html, re.I | re.S)]
    for match in re.finditer(r"""\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", html, re.I | re.S):
        chunks.append(match.group(1) if match.group(1) is not None else match.group(2))
    return "\n".join(chunks)


def _page_palette(html):
    """Every 6-digit hex colour written in the page's own CSS blocks and style attributes."""
    css, found = _css_text(html), set()
    for match in HEX6_RE.finditer(css):
        found.add("#" + match.group(1).lower())
    for match in HEX3_RE.finditer(css):
        found.add("#" + "".join(ch * 2 for ch in match.group(1).lower()))
    for match in RGB_RE.finditer(css):
        if all(int(part) <= 255 for part in match.groups()):
            found.add("#" + "".join(f"{int(part):02x}" for part in match.groups()))
    return found


def _text_size_css(html, value):
    variable = "--sl-text-" + TEXT_SCALE_VARS[value]
    if CSS_VAR_DEF_RE.search(html) and re.search(re.escape(variable) + r"\s*:", html):
        return f"var({variable})"
    return TEXT_SCALE_REM[value]


def _colour_css(html, colour):
    named = [match.group(1) for match in CSS_TOKEN_RE.finditer(_css_text(html))
             if match.group(2).lower() == colour.lower()]
    if named:
        named.sort(key=lambda name: (not name.startswith("--sl-color-"), name))
        return f"var({named[0]})"
    return colour.lower()


def _set_decoration(tag_text, prop, value):
    current = set()
    for key in ("text-decoration-line", "text-decoration"):
        text = (blocks.get_style_decl(tag_text, key) or "").lower()
        for token in ("underline", "line-through"):
            if token in text.split() or token in text:
                current.add(token)
    token = "underline" if prop == "underline" else "line-through"
    if value:
        current.add(token)
    else:
        current.discard(token)
    tag_text = blocks.remove_style_decl(tag_text, "text-decoration")
    tag_text = blocks.remove_style_decl(tag_text, "text-decoration-line")
    return blocks.set_style_decl(tag_text, "text-decoration-line", " ".join(sorted(current)) if current else "none")


def _picture_ref_problems(picture):
    schema, file = validate.resolve("#/$defs/picture_ref", "common.json")
    return [str(problem) for problem in validate.problems(picture, schema, file, "picture")]


class PageStyler(History):
    """F68: set style and swap picture over F39's revision chain."""

    module = "style"
    ACTIONS = ("page.set_style", "page.swap_picture")
    INPUTS = INPUT_SCHEMAS

    def register(self, dispatcher):
        """Declare the two commands to F66's registry; neither needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if action == "page.set_style":
                return self._set_style(command)
            return self._swap_picture(command)
        except _Refuse as stop:
            return records.result_for(command, "refused", _one_line(stop), self._at(),
                                      failure_code=stop.code, retry=stop.retry,
                                      recovery_action=_one_line(stop.recovery), **stop.more)
        except Refusal as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable"):
                code = "invalid_input"
            return records.result_for(command, "refused", _one_line(exc), self._at(), failure_code=code,
                                      retry="never", recovery_action="Look at the present version and ask again.")

    # ---- the two commands ---------------------------------------------------------------------------------
    def _set_style(self, command):
        inputs = self._inputs(command, "page.set_style")
        page_id, page_key, version, latest, body, html = self._page_context(command, inputs)
        block_id = inputs["block_id"]
        if not isinstance(block_id, str) or not blocks.ID_RE.fullmatch(block_id):
            raise _Refuse("block_id must be an opaque block id from the block map.")
        prop, value = inputs["property"], inputs["value"]
        if not isinstance(prop, str) or not prop:
            raise _Refuse("property must name one style on the fixed list.")
        if isinstance(value, str) and ("<" in value or ">" in value or SCRIPT_STYLE_RE.search(value)):
            raise _Refuse("A style value may not carry markup, a script or a style block.")
        if prop not in STYLE_PROPERTIES:
            raise _Refuse(f"{prop!r} is not one of the styles that can be set: {', '.join(STYLE_PROPERTIES)}.")
        block = blocks.locate(html, block_id)
        if block is None:
            raise _Refuse(f"There is no block {block_id!r} in this revision of the page.")
        self._check_applicable(prop, block)
        if prop == "link":
            value = self._checked_link(command, html, value)
            new_html = self._apply_link(html, block, value)
            summary = f"Set link on {block_id} to {value}"
        else:
            value = self._checked_value(command, html, prop, value)
            tag_text = html[block["start"]:block["open_end"]]
            new_tag = self._styled_tag(html, tag_text, prop, value)
            new_html = blocks.replace_open_tag(html, block, new_tag)
            summary = f"Set {prop} on {block_id} to {value!r}"
        details = {"page": page_id, "block_id": block_id, "property": prop, "value": value}
        return self._commit(command, page_key, version, latest, body, html, block, new_html, [summary], details)

    def _swap_picture(self, command):
        inputs = self._inputs(command, "page.swap_picture")
        media_ref = inputs["media_ref"]
        if not isinstance(media_ref, str) or not media_ref or not blocks.ID_RE.fullmatch(media_ref):
            raise _Refuse("media_ref must be an opaque media-library id.")
        page_id, page_key, version, latest, body, html = self._page_context(command, inputs)
        block_id = inputs["block_id"]
        if not isinstance(block_id, str) or not blocks.ID_RE.fullmatch(block_id):
            raise _Refuse("block_id must be an opaque block id from the block map.")
        block = blocks.locate(html, block_id)
        if block is None:
            raise _Refuse(f"There is no block {block_id!r} in this revision of the page.")
        if block["kind"] != "picture":
            raise _Refuse(f"swap_picture applies to a picture block, not a {block['kind']} block.")
        picture = self._media_picture(command["client_id"], media_ref)
        tag_text = html[block["start"]:block["open_end"]]
        new_tag = blocks.set_attr(tag_text, "src", picture["address"])
        new_tag = blocks.remove_attr(new_tag, "srcset")
        new_html = blocks.replace_open_tag(html, block, new_tag)
        details = {"page": page_id, "block_id": block_id, "media_ref": media_ref, "picture": copy.deepcopy(picture)}
        return self._commit(command, page_key, version, latest, body, html, block, new_html,
                            [f"Swapped the picture in {block_id} for {media_ref}"], details)

    # ---- shared checks ------------------------------------------------------------------------------------
    @staticmethod
    def _inputs(command, action):
        inputs = command.get("inputs")
        if not isinstance(inputs, dict) or set(inputs) != set(INPUT_SCHEMAS[action]["required"]):
            raise _Refuse("The command's inputs do not match this command's shape.")
        return inputs

    def _page_context(self, command, inputs):
        client_id, run_id = command["client_id"], command["run_id"]
        page_id = inputs["page"]
        if not isinstance(page_id, str) or not blocks.ID_RE.fullmatch(page_id):
            raise _Refuse("The page must be an opaque page id such as <campaign>:<page>:<version>.")
        target = command.get("target") or {}
        if target.get("kind") != "page" or target.get("id") != page_id:
            raise _Refuse("The command's target is not this page revision.")
        parts = page_id.rsplit(":", 2)
        if len(parts) != 3 or parts[0] != run_id or parts[2] not in ("A", "B") or not blocks.ID_RE.fullmatch(parts[1]):
            raise _Refuse("The page is not one of this campaign's page ids.")
        page_key, version = parts[1], parts[2]
        latest = self.store.get(client_id, "page_revision", page_id)
        if latest is None or latest.get("run_id") != run_id or latest.get("record_id") != page_id:
            raise _Refuse("This page revision is not stored yet.", code="missing_prerequisite",
                          recovery="Build or store the page revision first.")
        body = latest.get("body") or {}
        if body.get("page_key") != page_key or body.get("version") != version:
            raise _Refuse("The stored revision is not this page's.", code="missing_prerequisite",
                          recovery="Look at the page's stored revisions first.")
        wanted, expected, current = inputs["revision"], command["expected_revision"], latest["revision"]
        if not isinstance(wanted, int) or isinstance(wanted, bool) or wanted < 1:
            raise _Refuse("revision must be a whole number from 1.")
        if expected not in (0, current) or wanted != current:
            prior = wanted if wanted != current else expected
            raise _Refuse("It has changed since you last saw it.", code="stale_revision", retry="after_fresh_diff",
                          recovery="Look at the present version first.",
                          prior_version=prior, observed_version=current)
        try:
            html = self.host.fetch_file(client_id, run_id, body["html_file"]).decode("utf-8")
        except (NotAvailable, KeyError, UnicodeDecodeError, TypeError):
            raise _Refuse("The stored HTML of this revision cannot be read.", code="missing_prerequisite",
                          recovery="Store the page revision's HTML file again.")
        return page_id, page_key, version, latest, body, html

    @staticmethod
    def _check_applicable(prop, block):
        kind = block["kind"]
        if prop in PICTURE_ONLY and kind != "picture":
            raise _Refuse(f"{prop} can only be set on a picture block, not a {kind} block.")
        if prop in TEXT_PROPERTIES and kind not in TEXT_KINDS:
            raise _Refuse(f"{prop} can only be set on a text block, not a {kind} block.")

    def _checked_value(self, command, html, prop, value):
        if prop == "corner":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 48:
                raise _Refuse("corner must be a whole number from 0 to 48.")
            return value
        if prop == "fit":
            if not isinstance(value, str) or value not in FIT_CSS:
                raise _Refuse("fit must be 'fill the box' or 'fit inside it'.")
            return value
        if prop == "opacity":
            if isinstance(value, bool) or not isinstance(value, int) or not 10 <= value <= 100:
                raise _Refuse("opacity must be a whole number from 10 to 100.")
            return value
        if prop in BOOL_PROPERTIES:
            if not isinstance(value, bool):
                raise _Refuse(f"{prop} must be true or false.")
            return value
        if prop == "text_size":
            if not isinstance(value, str) or value not in TEXT_SIZES:
                raise _Refuse("text_size must be one of xs, sm, md, lg, xl or 2xl.")
            return value
        if prop == "alignment":
            if not isinstance(value, str) or value not in ALIGN_CSS:
                raise _Refuse("alignment must be left, centre or right.")
            return value
        if prop == "colour":
            if not isinstance(value, str) or not COLOUR_RE.fullmatch(value):
                raise _Refuse("colour must be a 6-digit hex colour such as #112233.")
            colour = value.lower()
            allowed = _page_palette(html) | self._brand_colours(command["client_id"], command["run_id"])
            if colour not in allowed:
                raise _Refuse(f"The colour {colour} is not in the page's palette or the brand's stored colours.")
            return colour
        raise _Refuse(f"{prop!r} is not one of the styles that can be set.")

    def _brand_colours(self, client_id, run_id):
        """The brand's stored colours: F22's confirmed offer facts and the run's stored brand file."""
        colours = set(asking.brand_colours(self.store, client_id, run_id))
        brand_rel = "assets/brand/blackceo-brand.json"
        try:
            intake_raw = self.host.fetch_file(client_id, run_id, "intake.json")
            intake = json.loads(intake_raw.decode("utf-8"))
            asked = intake.get("brand_file") if isinstance(intake, dict) else None
            if isinstance(asked, str) and asked and not asked.startswith(("/", "~")) and ":" not in asked:
                brand_rel = asked
        except (NotAvailable, ValueError, UnicodeDecodeError, TypeError):
            pass
        try:
            brand = json.loads(self.host.fetch_file(client_id, run_id, brand_rel).decode("utf-8"))
        except (NotAvailable, ValueError, UnicodeDecodeError, TypeError):
            brand = None
        if isinstance(brand, dict):
            for group in ("palette", "logo_only_colors"):
                values = brand.get(group)
                if isinstance(values, dict):
                    for value in values.values():
                        norm = asking.norm_hex(value) if isinstance(value, str) else None
                        if norm:
                            colours.add(norm)
        return colours

    def _styled_tag(self, html, tag_text, prop, value):
        if prop == "visible":
            if value:
                tag_text = blocks.remove_attr(tag_text, "hidden")
                tag_text = blocks.remove_attr(tag_text, "inert")
                if blocks.get_attr(tag_text, "aria-hidden") == "true":
                    tag_text = blocks.remove_attr(tag_text, "aria-hidden")
                display = (blocks.get_style_decl(tag_text, "display") or "").replace(" ", "").lower()
                if display == "none":
                    tag_text = blocks.remove_style_decl(tag_text, "display")
                visibility = (blocks.get_style_decl(tag_text, "visibility") or "").replace(" ", "").lower()
                if visibility == "hidden":
                    tag_text = blocks.remove_style_decl(tag_text, "visibility")
                return tag_text
            tag_text = blocks.set_attr(tag_text, "hidden", "")
            return blocks.set_style_decl(tag_text, "display", "none")
        if prop == "corner":
            return blocks.set_style_decl(tag_text, "border-radius", f"{value}px")
        if prop == "fit":
            return blocks.set_style_decl(tag_text, "object-fit", FIT_CSS[value])
        if prop == "opacity":
            return blocks.set_style_decl(tag_text, "opacity", f"{value / 100:g}")
        if prop == "text_size":
            return blocks.set_style_decl(tag_text, "font-size", _text_size_css(html, value))
        if prop == "bold":
            return blocks.set_style_decl(tag_text, "font-weight", "700" if value else "400")
        if prop == "italic":
            return blocks.set_style_decl(tag_text, "font-style", "italic" if value else "normal")
        if prop in ("underline", "strike_through"):
            return _set_decoration(tag_text, prop, value)
        if prop == "alignment":
            return blocks.set_style_decl(tag_text, "text-align", ALIGN_CSS[value])
        if prop == "colour":
            return blocks.set_style_decl(tag_text, "color", _colour_css(html, value))
        raise _Refuse(f"{prop!r} is not one of the styles that can be set.")

    # ---- link targets (F21) -------------------------------------------------------------------------------
    def _campaign_links(self, client_id, run_id):
        campaign, stored, page_addresses, page_keys = set(), set(), {}, set()
        for destination in self.store.find(client_id, "destination", run_id=run_id) or []:
            for page in destination.get("pages") or []:
                if isinstance(page, dict) and isinstance(page.get("page_key"), str):
                    page_keys.add(page["page_key"])
                    if isinstance(page.get("address"), str):
                        page_addresses[page["page_key"]] = page["address"]
                        campaign.add(page["address"])
            for target in (destination.get("target"), (destination.get("approved_default") or {}).get("target")):
                if isinstance(target, dict) and target.get("kind") in ("booking", "form", "chat", "page"):
                    ref = target.get("ref")
                    if isinstance(ref, str) and _f21_link_ok(ref):
                        stored.add(ref)
        for offer in self.store.find(client_id, "offer", run_id=run_id) or []:
            facts = (offer.get("body") or {}).get("facts")
            for fact in facts if isinstance(facts, list) else []:
                if not (isinstance(fact, dict) and fact.get("state") == "confirmed"):
                    continue
                name, val = str(fact.get("name") or "").lower(), fact.get("value")
                if isinstance(val, str) and _f21_link_ok(val) and any(
                        word in name for word in ("booking", "checkout", "calendar", "payment", "link", "address", "url")):
                    stored.add(val)
        return campaign, stored, page_addresses, page_keys

    def _checked_link(self, command, html, value):
        client_id, run_id = command["client_id"], command["run_id"]
        if not isinstance(value, str) or not (1 <= len(value) <= 2048) or not LINK_VALUE_RE.fullmatch(value):
            raise _Refuse("A link target must be one address of 1 to 2048 characters with no spaces or line breaks.")
        campaign, stored, page_addresses, page_keys = self._campaign_links(client_id, run_id)
        parts = value.rsplit(":", 2)
        if len(parts) == 3 and parts[0] == run_id and parts[2] in ("A", "B") and blocks.ID_RE.fullmatch(parts[1]):
            if parts[1] in page_keys:
                if page_addresses.get(parts[1]):
                    return page_addresses[parts[1]]
                raise _Refuse("That page of this campaign has no stored address to link to yet.")
            if self._page_stored(client_id, run_id, parts[1], parts[2]):
                raise _Refuse("That page of this campaign has no stored address to link to yet.")
        elif blocks.ID_RE.fullmatch(value) and ":" not in value and "/" not in value:
            if value in page_keys:
                if page_addresses.get(value):
                    return page_addresses[value]
                raise _Refuse("That page of this campaign has no stored address to link to yet.")
            if self._page_stored(client_id, run_id, value, None):
                raise _Refuse("That page of this campaign has no stored address to link to yet.")
        if value in campaign or value in stored:
            return value
        if _f21_link_ok(value):
            return value
        raise _Refuse(
            "The link target is not a page of this campaign, a stored booking or checkout address, or a safe https address.",
            recovery="Link to a page of this campaign, a stored booking or checkout address, or a safe https address.")

    def _page_stored(self, client_id, run_id, page_key, version):
        for record in self.store.find(client_id, "page_revision", run_id=run_id) or []:
            body = record.get("body") or {}
            if body.get("page_key") == page_key and (version is None or body.get("version") == version):
                return True
        return False

    @staticmethod
    def _apply_link(html, block, href):
        tag = block["tag"]
        opening = html[block["start"]:block["open_end"]]
        if tag == "a":
            return blocks.replace_open_tag(html, block, blocks.set_attr(opening, "href", href))
        if tag in ("button", "input"):
            raise _Refuse("A link can be set on an anchor or a text block, not a plain button.")
        inner = blocks.inner_range(html, block)
        if inner is None:
            raise _Refuse("That block has no words to carry a link.")
        anchor = blocks.find_anchor(html, inner[0], inner[1])
        if anchor is not None:
            a_start, a_end = anchor
            return html[:a_start] + blocks.set_attr(html[a_start:a_end], "href", href) + html[a_end:]
        opener = blocks.set_attr("<a>", "href", href)
        return html[:inner[0]] + opener + html[inner[0]:inner[1]] + "</a>" + html[inner[1]:]

    # ---- F14's media library ------------------------------------------------------------------------------
    def _media_picture(self, client_id, media_ref):
        found, invalid = None, False
        for record in self.store.find(client_id, "media_upload") or []:
            body = record.get("body") if isinstance(record, dict) else None
            if not isinstance(body, dict):
                continue
            picture = body.get("picture")
            media = body.get("media") if isinstance(body.get("media"), dict) else {}
            candidates = {record.get("record_id"), media.get("file_id"),
                          picture.get("file") if isinstance(picture, dict) else None,
                          picture.get("media_id") if isinstance(picture, dict) else None}
            if media_ref not in candidates:
                continue
            if body.get("state") != "complete" or not isinstance(picture, dict) or _picture_ref_problems(picture):
                invalid = True
                continue
            found = copy.deepcopy(picture)
        if found is not None:
            return found
        if invalid:
            raise _Refuse(f"The media library item {media_ref} is not a complete, usable picture.", code="check_failed",
                          recovery="Choose a complete picture from the media library.")
        raise _Refuse(f"The media library has no picture {media_ref} for this client.", code="missing_prerequisite",
                      recovery="Choose a picture from the media library first.")

    # ---- one new revision, one undo point, one card, no model ----------------------------------------------
    def _commit(self, command, page_key, version, latest, prior_body, html, block, new_html, lines, details):
        client_id, run_id = command["client_id"], command["run_id"]
        page_id = f"{run_id}:{page_key}:{version}"
        prior_revision, new_revision = latest["revision"], latest["revision"] + 1
        try:
            code = self.host.fetch_file(client_id, run_id, prior_body["paste_ready_file"]).decode("utf-8")
        except (NotAvailable, KeyError, UnicodeDecodeError, TypeError):
            code = ""
        new_code = markup.changed_code(html, new_html, code)
        if new_code is None:
            raise _Refuse(markup.CODE_DIFFERS, code="check_failed", recovery=markup.BUILD_AGAIN)
        new_file = self._store_file(client_id, run_id, f"{page_key}/{version}/r{new_revision}.html",
                                    new_html.encode("utf-8"))
        new_paste = self._store_file(client_id, run_id, f"{page_key}/{version}/r{new_revision}-paste.html",
                                     new_code.encode("utf-8"))
        candidate = copy.deepcopy(prior_body)
        candidate.update(html_file=new_file, paste_ready_file=new_paste, undo_point=prior_revision,
                         needs_look=bool(prior_body.get("needs_look", False)),
                         look_receipt=copy.deepcopy(prior_body.get("look_receipt")))
        record = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                             record_id=page_id, revision=new_revision, body=candidate)
        component = markup.Page(html).section_at(block["start"])
        try:
            with self.store.transaction(client_id):
                self.store.put("page_revision", record)
                self._write_note(command, page_id, candidate, new_revision, _one_line(lines[0]), "change")
                check = self._page_check(command, page_id, candidate, new_revision)
                if not check["passed"]:
                    raise _NeedsLook(check)
                state = "blocked" if candidate["needs_look"] else "draft"
                self._emit_card(command, candidate, page_id, new_revision, state, lines)
                self._write_release(command, prior_body, candidate, component, prior_revision, new_revision, "applied")
                return self._done(command, page_key, version, page_id, candidate, prior_revision, new_revision,
                                  details, lines)
        except _NeedsLook as need:
            body = copy.deepcopy(candidate)
            body.update(needs_look=True, look_receipt=None)
            blocked = records.new("stored_record", **{k: command[k] for k in records.SCOPE}, kind="page_revision",
                                  record_id=page_id, revision=new_revision, body=body)
            with self.store.transaction(client_id):
                self.store.put("page_revision", blocked)
                self._write_note(command, page_id, body, new_revision, _one_line(lines[0]), "change")
                failing = ["Needs the look: " + _one_line(line) for line in need.answer["failing_lines"][:10]] or \
                          ["Needs the look: Skill 71's check did not pass."]
                self._emit_card(command, body, page_id, new_revision, "blocked", lines + failing)
                self._write_release(command, prior_body, body, component, prior_revision, new_revision, "applied")
                return self._done(command, page_key, version, page_id, body, prior_revision, new_revision,
                                  details, lines)

    def _done(self, command, page_key, version, page_id, body, prior_revision, new_revision, details, lines):
        message = (f"{lines[0]} on page {page_key}, version {version}: revision {prior_revision} "
                   f"is now revision {new_revision}.")
        if body["needs_look"]:
            message += " It needs the look before it can be offered or published."
        full = dict(details)
        full.update(page_key=page_key, version=version, revision=new_revision, html_file=body["html_file"],
                    undo_point=prior_revision, needs_look=body["needs_look"], summary=lines[0])
        return records.result_for(command, "done", _one_line(message), self._at(), details=full,
                                  object_refs=[{"kind": "page", "id": page_id, "revision": new_revision}],
                                  prior_version=prior_revision, observed_version=new_revision,
                                  evidence=body["html_file"])
