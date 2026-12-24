"""F106 — engine: design import from Figma.

Entry point: `DesignImport.handle(command)` (and `register(dispatcher)`). Source:
`ufa/studio/design_import/design_import.py`. Two no-model commands from F64's app
contract (`docs/CONTRACT.md` section 2):

    design.import      link to one Figma frame  -> one stored design reference
    design.link_state  no inputs                -> "linked" or "not linked" only

Output: one `stored_record` of kind `design_reference` whose body is F64's strict
`design` shape (the frame's rendered picture, text layers in reading order, fill
colours most used first, font family names, pictures inside the frame, size, file
key, frame id, file version and what was not brought in). Every picture (the frame
render and each picture inside the frame) is kept in the campaign folder and stored
through F14's media library (`media.handle(..., reference=True)`, action `picture.store`,
no model review: they are references, not pictures that go live) under this client and
this campaign. With an `origin`, one `design` card event is emitted with
the same payload; without one, none is emitted. A link to a whole file with no frame
answers with the list of its top frames and stores nothing.

Failure paths (all real code, checked Results, nothing stored): a link that is not a
Figma design/file link (`invalid_input`); no token (`missing_prerequisite`, "not
linked" with how to link it, no call); Figma's rate limit (`provider_refused`, the
message says "try again at <time>" and nothing loops); a refused token or file
(`not_authorized`); a missing file/frame (`missing_prerequisite`); an unreadable
answer, missing picture or missing media picture (`check_failed`); a media refusal
(`failed`, its own code); a token that vanishes midway (stopped with "not linked");
a fourth API call stopped before it is made. At most three Figma API calls are made per import
(layer tree, rendered frame, picture download links) plus the signed picture
downloads those answers name. No model is ever called.
"""
from __future__ import annotations

import copy
import hashlib
import math
import re

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

from .figma import FigmaClient, FigmaError, LinkError, TOKEN_SETTING, parse_figma_link, token_from_host

LIMIT_CALLS = 3
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
RECORD_KIND = "design_reference"
USAGE_RIGHTS = "Made for this client"
PLACEMENT = "Page design"
FRAME_TYPES = ("FRAME", "COMPONENT", "INSTANCE", "SECTION")
NOT_BROUGHT = ("working_layout", "font_files", "components", "prototype_links", "effects", "hidden_layers")
NOT_BROUGHT_WORDS = {
    "working_layout": "a working layout",
    "font_files": "font files",
    "components": "components",
    "prototype_links": "prototype links",
    "effects": "effects",
    "hidden_layers": "hidden layers",
}
ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_NOT_LINKED = (
    "Figma is not linked, so no call was made. To link it, add the client's own read-only Figma token "
    "(file_content:read) in Connections, kept in the host's secret store as {ref}."
)
_NOT_LINKED_MIDWAY = (
    "Figma is not linked any more, so the import stopped and nothing was stored. To link it, add the client's "
    "own read-only Figma token (file_content:read) in Connections, kept in the host's secret store as {ref}."
)
LINK_RECOVERY = "Paste a link to one Figma frame, or to a Figma file to see its top frames."

_ID = {"type": "string", "pattern": ID_RE.pattern}
_LINE = {"type": "string", "pattern": r"^[^\r\n]{1,300}$"}
_TIME = {"type": "string", "pattern": r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"}
_HTTPS = {"type": "string", "pattern": r"^https://[A-Za-z0-9.-]+(:[0-9]+)?([/?#][^\s]*)?$"}
_ORIGIN = {"type": "object", "additionalProperties": False, "required": ["door"],
           "properties": {"door": {"enum": ["chat", "app", "claude-nine", "schedule"]},
                          "ref": {"type": "string", "pattern": r"^[^\s]{1,200}$"}}}
_POSITIVE = {"type": "number", "minimum": 0.000001}

INPUT_SCHEMAS = {
    "design.import": {"type": "object", "additionalProperties": False, "required": ["link"],
                      "properties": {"link": _HTTPS}},
    "design.link_state": {"type": "object", "additionalProperties": False, "required": [], "properties": {}},
}

_DESIGN_SHAPE = {
    "type": "object", "additionalProperties": False,
    "required": ["campaign_run_id", "picture_ref", "width", "height", "text_layers", "colours",
                 "font_families", "picture_refs", "file_key", "frame_id", "file_version", "not_brought"],
    "properties": {
        "campaign_run_id": _ID,
        "picture_ref": _ID,
        "width": _POSITIVE,
        "height": _POSITIVE,
        "text_layers": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["text", "font_size", "font_weight"],
            "properties": {"text": {"type": "string", "minLength": 1}, "font_size": _POSITIVE,
                           "font_weight": {"type": "integer", "minimum": 100, "maximum": 900}}}},
        "colours": {"type": "array", "items": {"type": "string", "pattern": r"^#[0-9a-fA-F]{6}$"}},
        "font_families": {"type": "array", "items": _LINE},
        "picture_refs": {"type": "array", "items": _ID},
        "file_key": _ID,
        "frame_id": _ID,
        "file_version": _ID,
        "not_brought": {"type": "array", "items": {"enum": list(NOT_BROUGHT)}},
    },
}

_DESIGN_CARD = {
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                 "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                 "next_actions"],
    "properties": {
        "schema_version": {"enum": [records.SCHEMA_VERSION]},
        "client_id": _ID, "workspace_id": _ID, "location_id": _ID, "run_id": _ID, "event_id": _ID,
        "occurred_at": _TIME, "event_type": {"enum": ["card"]}, "card_kind": {"enum": ["design"]},
        "record": {"type": "object", "additionalProperties": False, "required": ["kind", "id"],
                   "properties": {"kind": {"enum": ["campaign"]}, "id": _ID}},
        "title": _LINE, "state": {"enum": ["done"]},
        "pictures": {"type": "array", "items": {"type": "object"}},
        "content": _DESIGN_SHAPE,
        "next_actions": {"type": "array", "items": {"type": "object"}},
        "origin": _ORIGIN,
    },
}

ALLOWED_CODES = ("invalid_input", "unsupported", "not_authorized", "stale_revision", "conflict",
                 "missing_prerequisite", "unavailable", "provider_refused", "unknown_outcome", "check_failed")
ALLOWED_RETRY = ("never", "same_request", "after_fresh_diff", "after_reconcile", "after_owner")
DEFAULT_RECOVERY = {
    "invalid_input": LINK_RECOVERY,
    "not_authorized": "Use the client's own Figma token with read-only file access that can open this file.",
    "missing_prerequisite": "Link what is missing and ask again.",
    "check_failed": "Read what Figma returned and ask again.",
    "provider_refused": "Read what Figma says and ask again later.",
    "unavailable": "Try again when the service can be reached.",
    "unknown_outcome": "Read the design references and the media library before asking again.",
}


class _Stop(Exception):
    """A clean refusal or failure turned into a checked Result; nothing is written."""

    def __init__(self, state, failure_code, message, *, retry="never", recovery=None):
        super().__init__(message)
        self.state = state if state in ("refused", "failed", "unknown") else "refused"
        if self.state == "unknown":
            self.failure_code, self.retry = "unknown_outcome", "after_reconcile"
        else:
            self.failure_code = failure_code if failure_code in ALLOWED_CODES else "check_failed"
            self.retry = retry if retry in ALLOWED_RETRY else "never"
        self.message = message
        self.recovery_action = recovery or DEFAULT_RECOVERY.get(self.failure_code, "Ask again.")


def _stop(state, failure_code, message, *, retry="never", recovery=None):
    return _Stop(state, failure_code, message, retry=retry, recovery=recovery)


def _one_line(text, limit=300):
    return " ".join(str(text).split())[:limit] or "No details."


def _short(text, limit):
    clean = " ".join(str(text).split())
    return clean if len(clean) <= limit else clean[:limit - 3].rstrip() + "..."


def _safe_name(text):
    return SAFE_RE.sub("-", str(text)).strip("-") or "file"


def _digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()[:24]


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _positive_number(value):
    if not _finite(value) or value <= 0:
        return None
    return int(value) if float(value).is_integer() else float(value)


def _number_word(value):
    return f"{value:g}" if _finite(value) else str(value)


def _weights(value):
    if not _finite(value):
        return 400
    return max(100, min(900, int(round(value))))


def _hex_colour(colour):
    if not isinstance(colour, dict):
        return None
    channels = []
    for name in ("r", "g", "b"):
        value = colour.get(name)
        if not _finite(value):
            return None
        channels.append(max(0, min(255, int(round(float(value) * 255)))))
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def _walk(node):
    """Every visible node of the named frame's own subtree, in document order; hidden ones are skipped."""
    if not isinstance(node, dict) or node.get("visible") is False:
        return
    yield node
    children = node.get("children")
    for child in children if isinstance(children, list) else []:
        yield from _walk(child)


def _position(node, index):
    box = node.get("absoluteBoundingBox")
    if isinstance(box, dict) and _finite(box.get("y")) and _finite(box.get("x")):
        return (0, float(box["y"]), float(box["x"]), index)
    return (1, 0.0, 0.0, index)


def _families(style):
    found = []

    def add(value):
        if isinstance(value, str) and value.strip():
            name = _one_line(value.strip(), 300)
            if name and name not in found:
                found.append(name)

    add(style.get("fontFamily"))
    overrides = style.get("styleOverrideTable")
    if isinstance(overrides, dict):
        for override in overrides.values():
            if isinstance(override, dict):
                add(override.get("fontFamily"))
    return found


def _text_layers(root):
    """(text layers in reading order, font family names as names only)."""
    entries = []
    for index, node in enumerate(_walk(root)):
        if node.get("type") != "TEXT":
            continue
        characters = node.get("characters")
        if not isinstance(characters, str) or not characters.strip():
            continue
        style = node.get("style") if isinstance(node.get("style"), dict) else {}
        size = _positive_number(style.get("fontSize")) or 12
        layer = {"text": characters[:2000], "font_size": size, "font_weight": _weights(style.get("fontWeight"))}
        entries.append((_position(node, index), layer, _families(style)))
    entries.sort(key=lambda item: item[0])
    layers, families = [], []
    for _position_key, layer, found in entries:
        layers.append(layer)
        for family in found:
            if family not in families:
                families.append(family)
    return layers, families


def _colours(root):
    """Fill colours used by visible nodes, most used first (ties: first seen, then hex)."""
    counts, first = {}, {}
    for index, node in enumerate(_walk(root)):
        for fill in node.get("fills") or []:
            if not isinstance(fill, dict) or fill.get("type") != "SOLID" or fill.get("visible") is False:
                continue
            if _finite(fill.get("opacity")) and float(fill["opacity"]) == 0:
                continue
            colour = _hex_colour(fill.get("color"))
            if colour is None:
                continue
            counts[colour] = counts.get(colour, 0) + 1
            first.setdefault(colour, index)
    return sorted(counts, key=lambda colour: (-counts[colour], first[colour], colour))


def _image_refs(root):
    seen, refs = set(), []
    for node in _walk(root):
        for fill in node.get("fills") or []:
            if not isinstance(fill, dict) or fill.get("visible") is False or fill.get("type") != "IMAGE":
                continue
            ref = fill.get("imageRef")
            if isinstance(ref, str) and ref and ref not in seen:
                seen.add(ref)
                refs.append((ref, node.get("id")))
    return refs


def _top_frames(answer):
    document = answer.get("document") if isinstance(answer, dict) else None
    pages = document.get("children") if isinstance(document, dict) else None
    frames = []

    def add(node):
        if not isinstance(node, dict) or node.get("type") != "FRAME":
            return
        node_id = node.get("id")
        if not isinstance(node_id, str) or not ID_RE.fullmatch(node_id):
            return
        box = node.get("absoluteBoundingBox") if isinstance(node.get("absoluteBoundingBox"), dict) else {}
        width = _positive_number(box.get("width")) or 0
        height = _positive_number(box.get("height")) or 0
        frames.append({"node_id": node_id, "name": _one_line(node.get("name") or "Frame"),
                       "width": width, "height": height})

    def visit(children, depth=0):
        for child in children if isinstance(children, list) else []:
            if isinstance(child, dict) and child.get("type") == "SECTION" and depth < 2:
                visit(child.get("children"), depth + 1)
            else:
                add(child)

    for page in pages if isinstance(pages, list) else []:
        visit(page.get("children") if isinstance(page, dict) else None)
    return frames


def _named_frame(answer, node_id):
    nodes = answer.get("nodes") if isinstance(answer, dict) else None
    if not isinstance(nodes, dict):
        raise _stop("failed", "check_failed", "Figma's answer for that frame could not be read.")
    entry = nodes.get(node_id)
    if entry is None:
        for key, value in nodes.items():
            if isinstance(key, str) and key.replace("-", ":", 1) == node_id:
                entry = value
                break
    if not isinstance(entry, dict) or not isinstance(entry.get("document"), dict):
        raise _stop("refused", "missing_prerequisite", "Figma returned no frame for that link.",
                    recovery="Check that the link names a frame this client can open.")
    root = entry["document"]
    kind = str(root.get("type") or "").upper()
    if kind not in FRAME_TYPES:
        raise _stop("refused", "invalid_input", f"That link names a {kind.lower() or 'layer'} node, not a frame.",
                    recovery=LINK_RECOVERY)
    if root.get("visible") is False:
        raise _stop("refused", "invalid_input", "The named frame is hidden in Figma, so nothing was read.",
                    recovery="Show the frame in Figma or choose another frame link.")
    version = answer.get("version")
    if version is None or version == "":
        raise _stop("failed", "check_failed", "Figma's answer does not name the file version.")
    return root, _one_line(root.get("name") or "frame"), str(version)


def _frame_size(root):
    box = root.get("absoluteBoundingBox") if isinstance(root.get("absoluteBoundingBox"), dict) else {}
    width, height = _positive_number(box.get("width")), _positive_number(box.get("height"))
    if width is None or height is None:
        raise _stop("failed", "check_failed", "The named frame has no size in Figma's answer.")
    return width, height


def _frame_image_url(answer, node_id):
    if not isinstance(answer, dict):
        raise _stop("failed", "check_failed", "Figma's answer for the frame's picture could not be read.")
    error = answer.get("err")
    if error:
        raise _stop("refused", "provider_refused", f"Figma could not render that frame: {_one_line(error)}",
                    recovery="Render the frame in Figma and try again.")
    images = answer.get("images")
    if not isinstance(images, dict):
        raise _stop("failed", "check_failed", "Figma returned no picture for that frame.")
    url = images.get(node_id)
    if not isinstance(url, str) or not url:
        for key, value in images.items():
            if isinstance(key, str) and key.replace("-", ":", 1) == node_id:
                url = value
                break
    if not isinstance(url, str) or not url:
        raise _stop("failed", "check_failed", "Figma returned no picture for that frame.")
    if not url.lower().startswith("https://"):
        raise _stop("failed", "check_failed", "Figma returned a frame picture link that is not https.")
    return url


def _image_urls(answer, refs):
    if not refs:
        return []
    if not isinstance(answer, dict) or answer.get("error") is True:
        raise _stop("failed", "check_failed", "Figma did not return the pictures' download links.")
    meta = answer.get("meta")
    images = meta.get("images") if isinstance(meta, dict) and isinstance(meta.get("images"), dict) else answer.get("images")
    if not isinstance(images, dict):
        raise _stop("failed", "check_failed", "Figma did not return the pictures' download links.")
    urls = []
    for ref in refs:
        url = images.get(ref)
        if not isinstance(url, str) or not url:
            raise _stop("failed", "check_failed", f"Figma gave no download link for picture {ref}.",
                        recovery="Check the picture is still in the Figma file and try again.")
        if not url.lower().startswith("https://"):
            raise _stop("failed", "check_failed", "Figma returned a picture link that is not https.")
        urls.append((ref, url))
    return urls


def _node_picture_url(answer, node_id):
    """The PNG render URL Figma returned for one inside picture's node, or None."""
    images = answer.get("images") if isinstance(answer, dict) else None
    if not isinstance(images, dict) or not isinstance(node_id, str) or not node_id:
        return None
    url = images.get(node_id)
    if not isinstance(url, str) or not url:
        for key, value in images.items():
            if isinstance(key, str) and key.replace("-", ":", 1) == node_id:
                url = value
                break
    return url if isinstance(url, str) and url.lower().startswith("https://") else None


def _checked_design(payload):
    problems = validate.problems(payload, _DESIGN_SHAPE, "F64")
    if problems:
        raise _stop("failed", "check_failed",
                    "The design reference does not match F64's design shape: " + "; ".join(map(str, problems[:3])))
    return payload


class _Budget:
    """At most `limit` Figma API calls per import; picture downloads from the signed links are not API calls."""

    def __init__(self, figma, limit):
        self.figma, self.limit, self.api_calls, self.downloads = figma, limit, 0, 0

    def _api(self, method, *args):
        if self.api_calls >= self.limit:
            raise FigmaError("too_many", f"This import would make more than {self.limit} Figma calls, so it stopped.")
        self.api_calls += 1
        return getattr(self.figma, method)(*args)

    def list_top_frames(self, file_key):
        return self._api("list_top_frames", file_key)

    def get_file_tree(self, file_key, node_id):
        return self._api("get_file_tree", file_key, node_id)

    def get_frame_image(self, file_key, node_ids):
        return self._api("get_frame_image", file_key, node_ids)

    def get_image_fills(self, file_key):
        return self._api("get_image_fills", file_key)

    def download(self, url):
        self.downloads += 1
        return self.figma.download(url)


class DesignImport:
    """F106: the app's design import from Figma (the `design_import` module)."""

    module = "design_import"
    ACTIONS = ("design.import", "design.link_state")
    INPUTS = INPUT_SCHEMAS

    def __init__(self, store, host, now, *, media=None, figma=None, token_ref=TOKEN_SETTING):
        self.store, self.host, self.now = store, host, now
        self.media = media
        self.token_ref = token_ref
        self.figma = figma if figma is not None else FigmaClient(lambda: token_from_host(host, token_ref), now=now)

    def register(self, dispatcher):
        """Declare both commands to F66's registry; neither needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    def design_reference(self, client_id, record_id):
        """One stored design reference of this client, or None. Another client's is never returned."""
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        record = self.store.get(client_id, RECORD_KIND, record_id)
        if not isinstance(record, dict) or record.get("client_id") != client_id or record.get("kind") != RECORD_KIND:
            return None
        return record

    # ---- the one door for commands ---------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something the design import can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], self.INPUTS[action], "F64", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        try:
            if action == "design.link_state":
                return self._link_state(command)
            return self._import(command)
        except _Stop as stop:
            return self._refused(command, stop)
        except FigmaError as error:
            return self._refused(command, self._from_figma(error))
        except Refusal as exc:
            return self._refused(command, _stop("refused", getattr(exc, "code", "invalid_input"), _one_line(exc)))
        except records.ContractError:
            raise
        except Exception:  # noqa: BLE001 - something was fetched; nobody may just retry blind
            return self._refused(command, _stop(
                "unknown", "unknown_outcome", "It stopped half way and I do not know whether anything was stored.",
                recovery="Read the design references and the media library before asking again."))

    def _at(self):
        return records.time_text(self.now())

    def _refused(self, command, stop):
        return records.result_for(command, stop.state, _one_line(stop.message), self._at(),
                                  failure_code=stop.failure_code, retry=stop.retry,
                                  recovery_action=_one_line(stop.recovery_action))

    def _linked(self):
        return bool(self.figma.linked())

    def _not_linked(self, midway=False):
        text = (_NOT_LINKED_MIDWAY if midway else _NOT_LINKED).format(ref=self.token_ref)
        return _stop("refused", "missing_prerequisite", text, retry="after_owner",
                     recovery="Link Figma with the client's own read-only token in Connections first.")

    def _from_figma(self, error):
        if error.code == "rate_limited":
            return _stop("refused", "provider_refused", error.message, retry="same_request",
                         recovery="Wait until the time given and ask again; it does not try again by itself.")
        if error.code == "not_linked":
            return self._not_linked(midway=True)
        if error.code == "not_authorized":
            return _stop("refused", "not_authorized", error.message, retry="after_owner")
        if error.code == "not_found":
            return _stop("refused", "missing_prerequisite", error.message,
                         recovery="Check that the link names a file and frame this client can open.")
        if error.code == "unavailable":
            return _stop("failed", "unavailable", error.message, retry="same_request")
        if error.code == "check_failed":
            return _stop("failed", "check_failed", error.message)
        if error.code == "too_many":
            return _stop("refused", "check_failed", error.message,
                         recovery="This import already used its three Figma calls; ask again with one frame.")
        return _stop("refused", "provider_refused", error.message)

    # ---- the two commands -------------------------------------------------------------------------------------
    def _link_state(self, command):
        linked = self._linked()
        return records.result_for(command, "done", "linked" if linked else "not linked", self._at(),
                                  details={"linked": linked})

    def _import(self, command):
        if not self._linked():
            raise self._not_linked()
        try:
            parsed = parse_figma_link(command["inputs"]["link"])
        except LinkError as exc:
            raise _stop("refused", "invalid_input", str(exc), recovery=LINK_RECOVERY) from None
        if parsed["kind"] == "frame" and self.media is None:
            raise _stop("refused", "missing_prerequisite",
                        "F14's media library is not connected, so the frame's pictures cannot be stored.",
                        retry="after_owner", recovery="Connect the media library (F14) and ask again.")
        budget = _Budget(self.figma, LIMIT_CALLS)
        if parsed["kind"] == "file":
            return self._list_frames(command, parsed["file_key"], budget)
        return self._import_frame(command, parsed, budget)

    def _list_frames(self, command, file_key, budget):
        answer = budget.list_top_frames(file_key)
        frames = _top_frames(answer)
        if frames:
            listed = "; ".join(f"{_short(frame['name'], 60)} ({_number_word(frame['width'])} by "
                               f"{_number_word(frame['height'])})" for frame in frames)
            message = (f"That link names a whole file with no frame. Its {len(frames)} top frames: "
                       f"{listed}. Choose one frame's link to import.")
        else:
            message = "That link names a whole file with no frame, and it has no top frames to choose from."
        version = answer.get("version") if isinstance(answer, dict) else None
        observed = str(version) if version not in (None, "") else None
        return records.result_for(command, "done", _one_line(message), self._at(),
                                  details={"file_key": file_key, "frames": copy.deepcopy(frames)},
                                  object_refs=[], observed_version=observed)

    def _import_frame(self, command, parsed, budget):
        file_key, node_id = parsed["file_key"], parsed["node_id"]
        at = self._at()
        root, frame_name, file_version = _named_frame(budget.get_file_tree(file_key, node_id), node_id)
        image_refs = _image_refs(root)
        render_ids = [node_id]
        for _ref, image_node in image_refs:
            if isinstance(image_node, str) and image_node and image_node not in render_ids:
                render_ids.append(image_node)
        render_answer = budget.get_frame_image(file_key, render_ids)
        frame_url = _frame_image_url(render_answer, node_id)
        fill_urls = _image_urls(budget.get_image_fills(file_key), [ref for ref, _node in image_refs])
        width, height = _frame_size(root)
        text_layers, font_families = _text_layers(root)
        colours = _colours(root)
        frame_bytes = budget.download(frame_url)
        if not frame_bytes.startswith(PNG_MAGIC):
            raise _stop("failed", "check_failed", "Figma's rendered frame picture is not a PNG picture.")
        image_nodes = dict(image_refs)
        fill_bytes = []
        for ref, url in fill_urls:
            data = budget.download(url)
            if not data.startswith(PNG_MAGIC):
                render_url = _node_picture_url(render_answer, image_nodes.get(ref))
                if render_url is None:
                    raise _stop("failed", "check_failed", "Figma gave no PNG picture for one picture inside the frame.")
                data = budget.download(render_url)
                if not data.startswith(PNG_MAGIC):
                    raise _stop("failed", "check_failed", "Figma gave no PNG picture for one picture inside the frame.")
            fill_bytes.append((ref, data))

        client_id, run_id = command["client_id"], command["run_id"]
        folder = f"design-import/{_safe_name(file_key)}/{_safe_name(node_id.replace(':', '-'))}"
        frame_file = self._keep(client_id, run_id, f"{folder}/frame.png", frame_bytes)
        frame_ref = self._store_picture(command, 0, frame_file, hashlib.sha256(frame_bytes).hexdigest())
        picture_refs = []
        for number, (_ref, data) in enumerate(fill_bytes, start=1):
            kept = self._keep(client_id, run_id, f"{folder}/picture-{number}.png", data)
            picture_refs.append(self._store_picture(command, number, kept, hashlib.sha256(data).hexdigest()))

        payload = {
            "campaign_run_id": run_id,
            "picture_ref": frame_ref,
            "width": width,
            "height": height,
            "text_layers": text_layers,
            "colours": colours,
            "font_families": font_families,
            "picture_refs": picture_refs,
            "file_key": file_key,
            "frame_id": node_id,
            "file_version": file_version,
            "not_brought": list(NOT_BROUGHT),
        }
        payload = copy.deepcopy(_checked_design(payload))
        record_id = "design-" + _digest(client_id, run_id, command["command_id"], file_key, node_id, frame_ref)
        record = records.new("stored_record", **{key: command[key] for key in records.SCOPE}, kind=RECORD_KIND,
                             record_id=record_id, revision=1, body=payload)
        with self.store.transaction(client_id):
            self.store.put(RECORD_KIND, record)
            if "origin" in command:
                self._emit_card(command, record_id, payload, frame_name)
        message = _import_message(frame_name, width, height, payload)
        return records.result_for(command, "done", message, at, details=payload, object_refs=[],
                                  observed_version=file_version, evidence=frame_file)

    # ---- pictures: campaign folder, then F14's media library ------------------------------------------------
    def _keep(self, client_id, run_id, path, content):
        try:
            kept = self.host.keep_file(client_id, run_id, path, content)
        except (Refusal, OSError, AttributeError, TypeError):
            kept = None
        if not isinstance(kept, str) or not kept:
            raise _stop("failed", "unavailable", "The picture could not be kept in this campaign's folder.",
                        retry="same_request")
        return kept

    def _store_picture(self, command, number, kept, sha256):
        ident = _digest(command["client_id"], command["run_id"], command["command_id"], number, sha256)
        sub = {
            "schema_version": records.SCHEMA_VERSION,
            **{key: command[key] for key in records.SCOPE},
            "command_id": f"design-{ident}",
            "request_key": f"design-{ident}",
            "source_channel": command["source_channel"],
            "principal": copy.deepcopy(command["principal"]),
            "binding_id": command["binding_id"],
            "action": "picture.store",
            "target": {"kind": "picture", "id": f"design-{ident}"},
            "expected_revision": 0,
            "inputs": {"file": kept, "sha256": sha256, "usage_rights": USAGE_RIGHTS, "placement": PLACEMENT},
            "approval_refs": [],
        }
        try:
            sub = records.check("command", sub)
        except records.ContractError as exc:
            raise _stop("refused", "invalid_input", f"The picture command is not valid: {exc}") from None
        try:
            answer = self.media.handle(sub, reference=True)
        except Refusal as exc:
            raise _stop("refused", getattr(exc, "code", "invalid_input"),
                        f"The picture could not be stored in F14's media library: {exc}") from None
        except Exception:  # noqa: BLE001 - it may already hold the picture, so nobody may just retry
            raise _stop("unknown", "unknown_outcome",
                        "F14's media library stopped half way, so I do not know whether the picture was stored.") from None
        if not isinstance(answer, dict) or answer.get("state") != "done":
            state = answer.get("state") if isinstance(answer, dict) else None
            code = answer.get("failure_code") if isinstance(answer, dict) else None
            retry = answer.get("retry") if isinstance(answer, dict) else None
            reason = answer.get("message") if isinstance(answer, dict) else "no answer"
            recovery = answer.get("recovery_action") if isinstance(answer, dict) else None
            if state == "unknown":
                raise _stop("unknown", "unknown_outcome",
                            f"The picture may or may not be in F14's media library: {reason}") from None
            raise _stop("failed", code or "check_failed",
                        f"The picture could not be stored in F14's media library: {reason}",
                        retry=retry or "never", recovery=recovery) from None
        details = answer.get("details") if isinstance(answer.get("details"), dict) else {}
        schema, file = validate.resolve("#/$defs/picture_ref", "common.json")
        picture = details.get("picture")
        problems = validate.problems(picture, schema, file, "picture")
        if problems:
            raise _stop("failed", "check_failed",
                        "F14's media library gave no usable picture reference: " + "; ".join(map(str, problems[:2])))
        return picture["media_id"]

    # ---- the one design card ------------------------------------------------------------------------------------
    def _emit_card(self, command, record_id, payload, frame_name):
        event = {
            "schema_version": records.SCHEMA_VERSION,
            **{key: command[key] for key in records.SCOPE},
            "event_id": f"card:{_digest(command['client_id'], command['run_id'], record_id, 'design')}",
            "occurred_at": self._at(),
            "event_type": "card",
            "card_kind": "design",
            "record": {"kind": "campaign", "id": command["run_id"]},
            "title": _one_line(f"Imported design: {frame_name}"),
            "state": "done",
            "pictures": [],
            "content": copy.deepcopy(payload),
            "next_actions": [],
            "origin": copy.deepcopy(command["origin"]),
        }
        problems = validate.problems(event, _DESIGN_CARD, "F64")
        if problems:
            raise ValueError("design card: " + "; ".join(map(str, problems)))
        return self.store.emit(event)


def _import_message(frame_name, width, height, payload):
    not_brought = ", ".join(NOT_BROUGHT_WORDS[item] for item in payload["not_brought"])
    message = (f"Imported frame {_short(frame_name, 60)} ({_number_word(width)} by {_number_word(height)}): "
               f"{len(payload['text_layers'])} text layers, {len(payload['colours'])} colours, "
               f"{len(payload['font_families'])} fonts and {len(payload['picture_refs'])} pictures. "
               f"Not brought in: {not_brought}.")
    return _one_line(message)
