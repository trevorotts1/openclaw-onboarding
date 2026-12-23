"""F70 — engine: funnel map data (docs/CONTRACT.md section 2, the `map.read` command).

`map.read` takes `target` (`target_kind`: quiz, page_set or campaign; `target_id`) and returns the
checked `map` payload recomputed from phase one's stored records each time. No model is called and no
stored record is written: a map is one `map` card event, and a campaign map that carries an origin also
emits one `links` card.

What the map is made from:
  quiz       F63's stored quiz draft: one box per question step in order, then one box for each approved
             audience result page and the default page (all are screens of F63's quiz page). Consecutive
             question steps are joined "Always". The last step branches to the result pages reached in
             F63's own `answer_paths`, one connection per last answer (or optional skip) and result pair,
             labelled "Answer: <label>".
  page_set   F23's stored page set: one box per step page in order; connections are F23's own step graph
             (`proceed` is "Always", `accept`/`decline` are answers), so optional steps cannot be drawn
             as a dead end that F23 refused.
  campaign   F21's stored Destination: the ad boxes from the campaign's approved Creatives (each carries
             its media library picture reference when stored), the main address box (the default page),
             and one box per audience page carrying its two versions and state, joined from the main
             address by the page's rule sections. The form boxes (F27's form copies, or a page revision's
             stored form_id) and the thank-you boxes (F23's thank_you step or a stored thank_you page
             revision) follow the pages that hold them. A box with no stored picture carries
             `picture_ref: null` and is never left out.
  links      For a campaign, one line per ad set found in F21's Destination page rules (`ad_group`, else
             the page's approved audience tag) and in F61's stored page plan, once, with its audience tag
             and its stored F21/F61 link. Nothing is made up: an ad set with no stored https link is left
             out rather than given a link.

Page pictures are stored as files on the page revision; a box carries an opaque stored-file reference
`<record>:r<revision>:<view>` (never a file path), as the app contract's mediaRef allows. Question steps
of F63's quiz have no stored step picture until F72 stores one; their box carries null unless the draft
itself carries a valid `preview_picture_ref`.
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone

from ufa.adapters.skill49 import steps as step_rules
from ufa.campaign.routes import rules as route_rules
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, Refusal
from ufa.journeys.quiz import rules as quiz_rules

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
LINE_PATTERN = r"^[^\r\n]{1,300}$"
TIME_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
HTTPS_PATTERN = r"^https://[A-Za-z0-9.-]+(:[0-9]+)?([/?#][^\s]*)?$"
ID_RE = re.compile(ID_PATTERN)

_ID = {"type": "string", "pattern": ID_PATTERN}
_LINE = {"type": "string", "pattern": LINE_PATTERN}
_TIME = {"type": "string", "pattern": TIME_PATTERN}
_HTTPS = {"type": "string", "pattern": HTTPS_PATTERN}
_NULL = {"type": "null"}
_TARGET = {
    "type": "object", "additionalProperties": False, "required": ["target_kind", "target_id"],
    "properties": {"target_kind": {"enum": ["quiz", "page_set", "campaign"]}, "target_id": _ID},
}
_BOX = {
    "type": "object", "additionalProperties": False,
    "required": ["box_id", "box_number", "box_name", "picture_ref", "state"],
    "properties": {"box_id": _ID, "box_number": {"type": "integer", "minimum": 1}, "box_name": _LINE,
                   "picture_ref": {"anyOf": [_ID, _NULL]}, "state": _LINE},
}
_CONNECTION = {
    "type": "object", "additionalProperties": False, "required": ["from_box_id", "to_box_id", "label"],
    "properties": {"from_box_id": _ID, "to_box_id": _ID, "label": _LINE},
}
_MAP = {
    "type": "object", "additionalProperties": False, "required": ["target", "boxes", "connections"],
    "properties": {"target": _TARGET, "boxes": {"type": "array", "items": _BOX},
                   "connections": {"type": "array", "items": _CONNECTION}},
}
_LINKS = {
    "type": "object", "additionalProperties": False, "required": ["lines"],
    "properties": {"lines": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["ad_set_id", "audience_tag", "link"],
        "properties": {"ad_set_id": _ID, "audience_tag": _LINE, "link": _HTTPS}}}},
}
# The F70 app card events, checked here (F64's content shapes are checked before emission). The frozen
# card_event.json base content still types `lines` as strings while its links payload needs objects, so the
# store's card_event check is left to the store and to F66's contract repair.
_CARD_EVENT = {
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                 "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                 "next_actions"],
    "properties": {
        "schema_version": {"enum": [records.SCHEMA_VERSION]}, "client_id": _ID, "workspace_id": _ID,
        "location_id": _ID, "run_id": _ID, "event_id": _ID, "occurred_at": _TIME,
        "event_type": {"enum": ["card"]}, "card_kind": {"enum": ["map", "links"]},
        "record": {"type": "object", "additionalProperties": False, "required": ["kind", "id"],
                   "properties": {"kind": {"enum": ["quiz", "funnel", "campaign"]}, "id": _ID}},
        "title": _LINE, "state": {"enum": ["done"]}, "pictures": {"type": "array", "items": {"type": "object"}},
        "content": {"type": "object"}, "next_actions": {"type": "array", "items": {"type": "object"}},
        "origin": {"type": "object", "additionalProperties": False, "required": ["door"],
                   "properties": {"door": {"enum": ["chat", "app", "claude-nine", "schedule"]},
                                  "ref": {"type": "string", "pattern": r"^[^\s]{1,200}$"}}},
    },
}
INPUT_SCHEMAS = {"map.read": {"type": "object", "additionalProperties": False, "required": ["target"],
                              "properties": {"target": _TARGET}}}

RULE_ORDER = ("audience_tag", "ad_group", "ad", "keyword", "campaign", "device", "dates", "days", "hours")
STEP_LABELS = {
    "main": "Main page", "checkout": "Checkout page", "upsell": "Upsell 1", "downsell": "Downsell 1",
    "upsell_2": "Upsell 2", "downsell_2": "Downsell 2", "thank_you": "Thank-you page",
}


class _Missing(Refusal):
    code = "missing_prerequisite"


class _Invalid(Refusal):
    code = "invalid_input"


def _line(value, limit=300, fallback="None"):
    text = " ".join(str("" if value is None else value).split())
    if not text:
        text = fallback
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()[:32]


def _bounded_id(raw, prefix):
    text = str(raw)
    if len(text) <= 128 and ID_RE.fullmatch(text):
        return text
    return f"{prefix}:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:40]


def _valid_id(value):
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def _valid_https(value):
    return isinstance(value, str) and not validate.problems(value, _HTTPS, "F64")


def _tag_address(address, tag):
    """The page's own address with its approved tag, keeping any fragment last (F21's rule)."""
    if not tag:
        return address
    base, mark, fragment = str(address).partition("#")
    return f"{base}{'&' if '?' in base else '?'}aud={tag}{mark}{fragment}"


def _rule_label(rules):
    """The plain words for a page's rule sections, or "Always" when it carries none."""
    if not isinstance(rules, dict) or not rules:
        return "Always"
    keys = [key for key in RULE_ORDER if key in rules] + sorted(key for key in rules if key not in RULE_ORDER)
    parts = []
    for key in keys:
        value = rules[key]
        if key == "audience_tag":
            parts.append(f"tag {value}")
        elif key == "dates" and isinstance(value, dict):
            parts.append(f"dates {value.get('from')} to {value.get('to')}")
        elif isinstance(value, list):
            parts.append(f"{key.replace('_', ' ')} " + " or ".join(str(item) for item in value))
        else:
            parts.append(f"{key.replace('_', ' ')} {value}")
    return _line("Rule: " + "; ".join(parts), fallback="Rule")


def _check_map(payload):
    found = validate.problems(payload, _MAP, "F64")
    boxes = payload.get("boxes") if isinstance(payload.get("boxes"), list) else []
    ids = [box.get("box_id") for box in boxes if isinstance(box, dict)]
    if len(set(ids)) != len(ids):
        found.append(validate.Problem("boxes", "repeated", "box ids are unique"))
    known = set(ids)
    for connection in payload.get("connections") or []:
        if not isinstance(connection, dict):
            continue
        if connection.get("from_box_id") not in known or connection.get("to_box_id") not in known:
            found.append(validate.Problem("connections", "not_allowed",
                                          "every connection joins two boxes of this map"))
            break
    if found:
        raise records.ContractError("map", found)
    return payload


def _check_links(payload):
    found = validate.problems(payload, _LINKS, "F64")
    lines = payload.get("lines") if isinstance(payload.get("lines"), list) else []
    ids = [row.get("ad_set_id") for row in lines if isinstance(row, dict)]
    if len(set(ids)) != len(ids):
        found.append(validate.Problem("lines", "repeated", "each ad set is listed once"))
    if found:
        raise records.ContractError("links", found)
    return payload


def _as_datetime(value):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if getattr(value, "tzinfo", None) is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class FunnelMap:
    """F70: the app's `map.read` command over phase one's F63, F23, F21 and F61 records."""

    module = "map"
    ACTIONS = ("map.read",)
    INPUTS = INPUT_SCHEMAS

    def __init__(self, store, now=None):
        self.store, self.now = store, now

    def register(self, dispatcher):
        """Declare the one app command to F66's registry; it needs no model."""
        dispatcher.register("map.read", self.INPUTS["map.read"], self.handle, no_model=True)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        if command["action"] != "map.read":
            return self._refused(command, "unsupported", "This is not something this part can do.",
                                 "Ask for it in another way.")
        client_id = command.get("client_id")
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        broken = validate.problems(command["inputs"], self.INPUTS["map.read"], "F64", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        target = {key: command["inputs"]["target"][key] for key in ("target_kind", "target_id")}
        try:
            payload, links = self._build(client_id, command["run_id"], target)
            _check_map(payload)
            if links is not None:
                _check_links(links)
        except (NoClient, Refusal) as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "missing_prerequisite", "stale_revision", "conflict",
                            "not_authorized", "unavailable"):
                code = "invalid_input"
            return self._refused(command, code, str(exc),
                                 "Check the target and the campaign's stored records, then ask again.")
        except records.ContractError as exc:
            return self._refused(command, "invalid_input", f"the stored record is not valid: {exc}",
                                 "Correct the stored record and ask again.")
        at = self._at()
        map_ref = self._map_ref(target, command["run_id"])
        self._emit_card(command, "map", payload, self._map_title(target, command["run_id"]), map_ref, at)
        with_links = target["target_kind"] == "campaign" and command.get("origin") is not None
        if with_links:
            self._emit_card(command, "links", links, "Ad set links", {"kind": "campaign", "id": command["run_id"]}, at)
        message = f"Map for {target['target_kind']} {target['target_id']}: {len(payload['boxes'])} box(es), " \
                  f"{len(payload['connections'])} connection(s)."
        if with_links:
            message += f" Links card: {len(links['lines'])} ad set(s)."
        return records.result_for(command, "done", _line(message), at, details=copy.deepcopy(payload),
                                  object_refs=[{"kind": "campaign", "id": command["run_id"]}])

    def _refused(self, command, code, message, recovery):
        return records.result_for(command, "refused", _line(message, fallback="Refused."), self._at(),
                                  failure_code=code, retry="never", recovery_action=_line(recovery))

    # ---- time ---------------------------------------------------------------------------------------------
    def _at(self):
        moment = self.now() if callable(self.now) else self.now
        return records.time_text(_as_datetime(moment))

    # ---- targets ------------------------------------------------------------------------------------------
    def _build(self, client_id, run_id, target):
        kind = target["target_kind"]
        if kind == "quiz":
            return self._quiz(client_id, run_id, target), None
        if kind == "page_set":
            return self._page_set(client_id, run_id, target), None
        if kind == "campaign":
            return self._campaign(client_id, run_id, target)
        raise _Invalid(f"{kind!r} is not a kind of map this command knows")

    def _map_ref(self, target, run_id):
        if target["target_kind"] == "quiz":
            return {"kind": "quiz", "id": target["target_id"]}
        if target["target_kind"] == "page_set":
            return {"kind": "funnel", "id": target["target_id"]}
        return {"kind": "campaign", "id": run_id}

    def _map_title(self, target, run_id):
        if target["target_kind"] == "quiz":
            return f"Map of quiz {target['target_id']}"
        if target["target_kind"] == "page_set":
            return f"Map of page set {target['target_id']}"
        return f"Map of campaign {run_id}"

    # ---- boxes and connections ----------------------------------------------------------------------------
    @staticmethod
    def _box(boxes, ids, box_id, name, picture, state):
        if box_id in ids:
            raise _Invalid(f"two boxes would share the id {box_id!r}")
        ids.add(box_id)
        boxes.append({"box_id": box_id, "box_number": len(boxes) + 1, "box_name": _line(name, fallback=box_id),
                      "picture_ref": picture if _valid_id(picture) else None,
                      "state": _line(state, fallback="draft")})
        return box_id

    @staticmethod
    def _connect(connections, seen, ids, from_id, to_id, label):
        if from_id not in ids or to_id not in ids:
            raise _Invalid("a connection names a box that is not in this map")
        text = _line(label, fallback="Always")
        key = (from_id, to_id, text)
        if key in seen:
            return
        seen.add(key)
        connections.append({"from_box_id": from_id, "to_box_id": to_id, "label": text})

    # ---- stored pictures ----------------------------------------------------------------------------------
    def _page_picture(self, client_id, run_id, page_key, version="A", revision=None):
        """The stored-file reference of a page revision's picture (phone first), or None."""
        if not isinstance(page_key, str) or not page_key:
            return None
        record_id = f"{run_id}:{page_key}:{version}"
        record = None
        if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 1:
            record = self.store.get(client_id, "page_revision", record_id, revision=revision)
        if record is None:
            record = self.store.get(client_id, "page_revision", record_id)
        if not isinstance(record, dict) or record.get("run_id") != run_id:
            return None
        body = record.get("body") if isinstance(record.get("body"), dict) else {}
        pictures = [p for p in (body.get("pictures") or []) if isinstance(p, dict) and isinstance(p.get("file"), str) and p.get("file")]
        if not pictures:
            return None
        chosen = next((p for p in pictures if p.get("view") == "phone"), pictures[0])
        view = chosen.get("view") if isinstance(chosen.get("view"), str) and chosen.get("view") else "picture"
        raw = f"{record_id}:r{record.get('revision', 1)}:{view}"
        return _bounded_id(raw, "pic")

    def _picture_for_versions(self, client_id, run_id, page_key, versions):
        for version in versions or []:
            if (isinstance(version, dict) and isinstance(version.get("version"), str)
                    and isinstance(version.get("revision"), int) and not isinstance(version.get("revision"), bool)
                    and version["revision"] >= 1):
                found = self._page_picture(client_id, run_id, page_key, version["version"], version["revision"])
                if found:
                    return found
        if not versions:
            return self._page_picture(client_id, run_id, page_key, "A", None)
        return None

    # ---- 1. quiz map (F63) --------------------------------------------------------------------------------
    def _quiz(self, client_id, run_id, target):
        record = self.store.get(client_id, "quiz", target["target_id"])
        if record is None and target["target_id"] == run_id:
            found = [r for r in (self.store.find(client_id, "quiz", run_id=run_id) or [])
                     if isinstance(r, dict) and r.get("kind") == "quiz"]
            if len(found) == 1:
                record = found[0]
        if not isinstance(record, dict) or record.get("kind") != "quiz":
            raise _Missing(f"there is no saved quiz draft {target['target_id']!r} for this client")
        if record.get("run_id") != run_id:
            raise _Invalid("the quiz draft belongs to another campaign")
        body = record.get("body") if isinstance(record.get("body"), dict) else None
        if not isinstance(body, dict):
            raise _Invalid("the quiz draft's record is not readable")
        questions = body.get("questions")
        audiences = body.get("audiences")
        default = body.get("default")
        answer_paths = body.get("answer_paths")
        if not isinstance(questions, list) or not questions:
            raise _Invalid("the quiz draft keeps no question step")
        if not isinstance(audiences, list):
            raise _Invalid("the quiz draft keeps no audience list")
        if not isinstance(default, dict):
            raise _Invalid("the quiz draft keeps no default page")
        if not isinstance(answer_paths, list):
            raise _Invalid("the quiz draft keeps no answer paths")
        boxes, ids, connections, seen = [], set(), [], set()
        state = "ready" if body.get("offered") is not False else "draft"
        step_boxes = []
        for number, question in enumerate(questions, 1):
            if not isinstance(question, dict):
                raise _Invalid(f"question {number} of the quiz draft is not an object")
            question_id = question.get("id") if isinstance(question.get("id"), str) and question.get("id") else f"q{number}"
            picture = question.get("preview_picture_ref")
            box_id = self._box(boxes, ids, _bounded_id(f"step:{question_id}", "step"),
                               question.get("question") or f"Question {number}",
                               picture if _valid_id(picture) else None, state)
            step_boxes.append(box_id)
        result_boxes = {}
        for audience in audiences:
            if not isinstance(audience, dict):
                raise _Invalid("an audience row of the quiz draft is not an object")
            tag = audience.get("tag")
            page_key = audience.get("page_key") or tag
            name = audience.get("name") or tag or page_key
            picture = self._page_picture(client_id, run_id, page_key, "A", None) if isinstance(page_key, str) else None
            box_id = self._box(boxes, ids, _bounded_id(f"audience:{tag or page_key}", "audience"),
                               f"Audience page: {name}", picture, "ready")
            if isinstance(tag, str) and tag:
                result_boxes[tag] = box_id
        default_key = body.get("default_key") if isinstance(body.get("default_key"), str) else quiz_rules.DEFAULT_KEY
        default_page_key = default.get("page_key")
        default_picture = (self._page_picture(client_id, run_id, default_page_key, "A", None)
                           if isinstance(default_page_key, str) else None)
        default_box_id = self._box(boxes, ids, _bounded_id(f"default:{default_page_key or default_key}", "default"),
                                   f"Default page: {default_page_key}" if default_page_key else "Default page",
                                   default_picture, "ready")
        result_boxes[default_key] = default_box_id

        for before, after in zip(step_boxes, step_boxes[1:]):
            self._connect(connections, seen, ids, before, after, "Always")

        last = questions[-1] if isinstance(questions[-1], dict) else {}
        last_options = [option for option in (last.get("options") or []) if isinstance(option, dict)]
        by_id = {option.get("id"): option for option in last_options if isinstance(option.get("id"), str)}
        choices = [option.get("id") for option in last_options if isinstance(option.get("id"), str)]
        optional = last.get("required", True) is False
        if optional:
            choices.append(None)
        for row in answer_paths:
            if (isinstance(row, dict) and isinstance(row.get("answers"), list) and row["answers"]
                    and row["answers"][-1] is None and None not in choices):
                choices.append(None)
        last_box = step_boxes[-1]
        for key, box_id in result_boxes.items():
            for choice in choices:
                reached = any(isinstance(row, dict) and row.get("result") == key and isinstance(row.get("answers"), list)
                              and row["answers"] and row["answers"][-1] == choice for row in answer_paths)
                if not reached:
                    continue
                if choice is None:
                    label = f"Answer: {quiz_rules.OPTIONAL_SKIP_LABEL}"
                else:
                    label = f"Answer: {by_id.get(choice, {}).get('label') or choice}"
                self._connect(connections, seen, ids, last_box, box_id, label)
        for row in answer_paths:
            if not isinstance(row, dict) or row.get("result") not in result_boxes:
                raise _Invalid("an answer path of the quiz draft ends at a page this map does not have")
        return {"target": copy.deepcopy(target), "boxes": boxes, "connections": connections}

    # ---- 2. multi-step page set map (F23) -----------------------------------------------------------------
    def _page_set(self, client_id, run_id, target):
        record = self.store.get(client_id, "page_set", target["target_id"])
        if record is None:
            record = self.store.get(client_id, "page_set", f"{run_id}:{target['target_id']}")
        if not isinstance(record, dict) or record.get("kind") != "page_set":
            raise _Missing(f"there is no saved page set {target['target_id']!r} for this client")
        if record.get("run_id") != run_id:
            raise _Invalid("the page set belongs to another campaign")
        body = record.get("body") if isinstance(record.get("body"), dict) else None
        steps = body.get("steps") if isinstance(body, dict) else None
        if not isinstance(steps, list) or not steps:
            raise _Invalid("the page set keeps no step page")
        boxes, ids, connections, seen = [], set(), [], set()
        step_names, box_by_step = [], {}
        for number, item in enumerate(steps, 1):
            if not isinstance(item, dict):
                raise _Invalid(f"step {number} of the page set is not an object")
            step = item.get("step")
            if step not in step_rules.STEPS:
                raise _Invalid(f"the page set names a step this map does not know: {step!r}")
            if step in box_by_step:
                raise _Invalid(f"the page set names the step {step!r} twice")
            page_key = item.get("page_key") if isinstance(item.get("page_key"), str) and item.get("page_key") else step
            picture = self._page_picture(client_id, run_id, page_key, "A", item.get("revision"))
            status = item.get("look_status")
            state = "ready" if status == "passed" else (status if isinstance(status, str) and status else "draft")
            box_id = self._box(boxes, ids, _bounded_id(f"page:{page_key}", "page"),
                               f"{STEP_LABELS.get(step, step)}: {page_key}", picture, state)
            step_names.append(step)
            box_by_step[step] = box_id
        graph = step_rules.graph_for(step_names)
        for edge in graph["edges"]:
            label = "Always" if edge["on"] == "proceed" else f"Answer: {edge['on']}"
            self._connect(connections, seen, ids, box_by_step[edge["from"]], box_by_step[edge["to"]], label)
        return {"target": copy.deepcopy(target), "boxes": boxes, "connections": connections}

    # ---- 3. campaign map (F21, F61, F27, F23, F12) --------------------------------------------------------
    def _plan(self, client_id, run_id):
        plans = [r for r in (self.store.find(client_id, "page_plan", run_id=run_id) or [])
                 if isinstance(r, dict) and r.get("kind") == "page_plan"]
        if not plans:
            return None
        return max(plans, key=lambda item: (item.get("revision") or 0, str(item.get("record_id") or "")))

    def _destination(self, client_id, run_id, plan_body):
        found = [r for r in (self.store.find(client_id, "destination", run_id=run_id) or []) if isinstance(r, dict)]
        if not found:
            raise _Missing("no destination record is stored for this campaign")
        destination_id = ((plan_body.get("destination") or {}).get("destination_id")
                          if isinstance(plan_body.get("destination"), dict) else None)
        if destination_id:
            named = [r for r in found if r.get("destination_id") == destination_id]
            if named:
                found = named
        if len(found) > 1:
            found = [max(found, key=lambda item: (item.get("link_version") or 0, item.get("revision") or 0,
                                                  str(item.get("destination_id") or "")))]
        destination = records.check("destination", found[0])
        return destination

    def _campaign(self, client_id, run_id, target):
        if target["target_id"] != run_id:
            raise _Invalid("a campaign map's target_id is the campaign's run_id")
        plan = self._plan(client_id, run_id)
        plan_body = plan.get("body") if isinstance(plan, dict) and isinstance(plan.get("body"), dict) else {}
        destination = self._destination(client_id, run_id, plan_body)
        plan_audiences = [a for a in (plan_body.get("audiences") or []) if isinstance(a, dict)] \
            if isinstance(plan_body.get("audiences"), list) else []
        name_by_page, tag_by_page = {}, {}
        for audience in plan_audiences:
            key, tag = audience.get("page_key"), audience.get("tag")
            if isinstance(key, str) and key:
                if isinstance(audience.get("name"), str) and audience["name"].strip():
                    name_by_page[key] = audience["name"]
                if isinstance(tag, str) and tag:
                    tag_by_page[key] = tag
        revisions = [r for r in (self.store.find(client_id, "page_revision", run_id=run_id) or [])
                     if isinstance(r, dict) and isinstance(r.get("body"), dict)]
        boxes, ids, connections, seen = [], set(), [], set()
        page_box_by_key, page_box_order = {}, []

        # Ad boxes: the campaign's approved Creatives, with their stored media library picture reference.
        creatives = [c for c in (self.store.find(client_id, "creative", run_id=run_id) or [])
                     if isinstance(c, dict) and isinstance(c.get("creative_id"), str)]
        creatives.sort(key=lambda item: item["creative_id"])
        ad_box_ids = []
        for creative in creatives:
            image = creative.get("image") if isinstance(creative.get("image"), dict) else {}
            picture = image.get("media_id") if _valid_id(image.get("media_id")) else None
            ad_box_ids.append(self._box(boxes, ids, _bounded_id(f"ad:{creative['creative_id']}", "ad"),
                                        f"Ad: {creative.get('headline') or creative['creative_id']}", picture, "ready"))

        # Main address box: the Destination's default page, or the Destination's plain target.
        pages = destination.get("pages") or []
        default_key = destination.get("default_page_key")
        main_page = next((page for page in pages if page.get("page_key") == default_key), None)
        if main_page is not None:
            page_key = main_page["page_key"]
            main_id = self._box(boxes, ids, _bounded_id(f"page:{page_key}", "page"),
                                f"Main address: {page_key}",
                                self._picture_for_versions(client_id, run_id, page_key, main_page.get("versions")),
                                main_page.get("state") or "draft")
            page_box_by_key[page_key] = main_id
            page_box_order.append(page_key)
        else:
            ref = destination.get("target", {}).get("ref") if isinstance(destination.get("target"), dict) else None
            main_id = self._box(boxes, ids, "main", f"Main address: {ref}" if ref else "Main address", None, "draft")
        for ad_id in ad_box_ids:
            self._connect(connections, seen, ids, ad_id, main_id, "Always")

        # Audience pages: one box per page, its versions in its name and its rule on the line from main.
        for page in pages:
            page_key = page.get("page_key")
            if not isinstance(page_key, str) or page_key == default_key:
                continue
            rules = page.get("rules") if isinstance(page.get("rules"), dict) else {}
            versions = [v for v in (page.get("versions") or []) if isinstance(v, dict)]
            version_names = [f"{v.get('version')} revision {v.get('revision')}" for v in versions
                             if v.get("version") is not None and v.get("revision") is not None]
            suffix = f" (versions {', '.join(version_names)})" if version_names else ""
            display = name_by_page.get(page_key) or rules.get("audience_tag") or tag_by_page.get(page_key) or page_key
            box_id = self._box(boxes, ids, _bounded_id(f"page:{page_key}", "page"),
                               f"Audience page: {display}{suffix}",
                               self._picture_for_versions(client_id, run_id, page_key, versions),
                               page.get("state") or "draft")
            page_box_by_key[page_key] = box_id
            page_box_order.append(page_key)
            self._connect(connections, seen, ids, main_id, box_id, _rule_label(rules))

        # Form boxes: F27's form copies and page revisions' stored form_id, one box per page that has one.
        form_ids_by_page = {}

        def add_form(page_key, form_id):
            if isinstance(page_key, str) and page_key and isinstance(form_id, str) and form_id:
                found = form_ids_by_page.setdefault(page_key, [])
                if form_id not in found:
                    found.append(form_id)

        for record in self.store.find(client_id, "form_copy", run_id=run_id) or []:
            body = record.get("body") if isinstance(record, dict) and isinstance(record.get("body"), dict) else {}
            add_form(body.get("page_key"), body.get("form_id"))
        for record in revisions:
            add_form(record["body"].get("page_key"), record["body"].get("form_id"))
        form_keys = [key for key in page_box_order if key in form_ids_by_page] + \
                     sorted(key for key in form_ids_by_page if key not in page_box_order)
        page_to_form = {}
        for page_key in form_keys:
            display = name_by_page.get(page_key) or tag_by_page.get(page_key) or page_key
            form_id = self._box(boxes, ids, _bounded_id(f"form:{page_key}", "form"),
                                f"Form: {display}", None, "ready")
            page_to_form[page_key] = form_id
            if page_key in page_box_by_key:
                self._connect(connections, seen, ids, page_box_by_key[page_key], form_id, "Always")

        # Thank-you boxes: F23's thank_you step and any stored page revision of kind thank_you.
        revisions_by_key = {}
        for record in revisions:
            key = (record["body"].get("page_key"), record["body"].get("version"))
            revisions_by_key[key] = record
        thanks = {}
        thanks_order = []
        page_sets = sorted([r for r in (self.store.find(client_id, "page_set", run_id=run_id) or [])
                            if isinstance(r, dict)], key=lambda item: (str(item.get("record_id") or ""),
                                                                       item.get("revision") or 0))
        for page_set in page_sets:
            body = page_set.get("body") if isinstance(page_set.get("body"), dict) else {}
            for item in body.get("steps") or []:
                if not isinstance(item, dict) or item.get("step") != "thank_you":
                    continue
                page_key = item.get("page_key")
                if not isinstance(page_key, str) or not page_key:
                    continue
                match = revisions_by_key.get((page_key, "A"))
                if match is None:
                    match = next((r for r in revisions if r["body"].get("page_key") == page_key
                                  and (item.get("revision") is None or r.get("revision") == item.get("revision"))), None)
                if page_key not in thanks:
                    thanks[page_key] = match
                    thanks_order.append(page_key)
                elif match is not None:
                    thanks[page_key] = match
        for record in revisions:
            if record["body"].get("page_kind") != "thank_you":
                continue
            page_key = record["body"].get("page_key")
            if not isinstance(page_key, str) or not page_key:
                continue
            if page_key not in thanks:
                thanks[page_key] = record
                thanks_order.append(page_key)
            elif thanks[page_key] is None or (record.get("revision") or 0) > (thanks[page_key].get("revision") or 0):
                thanks[page_key] = record
        thank_boxes = []
        for page_key in thanks_order:
            record = thanks.get(page_key)
            picture, state = None, "ready"
            if isinstance(record, dict):
                version = record["body"].get("version") if record["body"].get("version") in ("A", "B") else "A"
                picture = self._page_picture(client_id, run_id, page_key, version, record.get("revision"))
                state = "ready" if not record["body"].get("needs_look") else "draft"
            else:
                picture = self._page_picture(client_id, run_id, page_key, "A", None)
            thank_boxes.append(self._box(boxes, ids, _bounded_id(f"thanks:{page_key}", "thanks"),
                                         f"Thank-you step: {page_key}", picture, state))
        if thank_boxes:
            for form_id in page_to_form.values():
                for thank_id in thank_boxes:
                    self._connect(connections, seen, ids, form_id, thank_id, "Always")
            audience_keys = [key for key in page_box_order if key != default_key]
            for page_key in audience_keys:
                if page_key not in page_to_form:
                    for thank_id in thank_boxes:
                        self._connect(connections, seen, ids, page_box_by_key[page_key], thank_id, "Always")
            if not audience_keys and default_key not in page_to_form:
                for thank_id in thank_boxes:
                    self._connect(connections, seen, ids, main_id, thank_id, "Always")

        links = self._campaign_links(client_id, run_id, destination, plan_audiences, plan_body, tag_by_page)
        return {"target": copy.deepcopy(target), "boxes": boxes, "connections": connections}, links

    # ---- 4. the campaign links card (F21 and F61 records) -------------------------------------------------
    def _campaign_links(self, client_id, run_id, destination, plan_audiences, plan_body, tag_by_page):
        f21_links = route_rules.links_for(destination)
        tagged_links = [row for row in (plan_body.get("tagged_links") or []) if isinstance(row, dict)] \
            if isinstance(plan_body.get("tagged_links"), list) else []
        plan_links = [row for row in (plan_body.get("links") or []) if isinstance(row, dict)] \
            if isinstance(plan_body.get("links"), list) else []

        def f21_link(page_key, tag):
            exact = [row for row in f21_links if row.get("page_key") == page_key and row.get("audience_tag") == tag]
            if exact:
                return exact[0].get("address")
            mine = [row for row in f21_links if row.get("page_key") == page_key]
            if mine and tag:
                return _tag_address(mine[0].get("address"), tag)
            return mine[0].get("address") if mine else None

        def plan_link(page_key, tag):
            for rows in (tagged_links, plan_links):
                for row in rows:
                    if row.get("page_key") == page_key and row.get("audience_tag") == tag and _valid_https(row.get("address")):
                        return row.get("address")
            for rows in (tagged_links, plan_links):
                for row in rows:
                    if row.get("page_key") == page_key and _valid_https(row.get("address")):
                        return row.get("address")
            return None

        lines, seen = [], set()

        def add_line(raw_id, tag, page_key, address):
            if not isinstance(raw_id, str) or not raw_id.strip():
                return
            ad_set_id = _bounded_id(raw_id, "adset")
            if ad_set_id in seen or not _valid_https(address):
                return
            seen.add(ad_set_id)
            lines.append({"ad_set_id": ad_set_id, "audience_tag": _line(tag or page_key, fallback=page_key or "default"),
                          "link": address})

        pages = destination.get("pages") or []
        default_key = destination.get("default_page_key")
        for page in pages:
            page_key = page.get("page_key")
            if not isinstance(page_key, str) or not page_key:
                continue
            rules = page.get("rules") if isinstance(page.get("rules"), dict) else {}
            tag = rules.get("audience_tag") or tag_by_page.get(page_key)
            ad_groups = [item for item in (rules.get("ad_group") or []) if isinstance(item, str) and item.strip()] \
                if isinstance(rules.get("ad_group"), list) else []
            link = f21_link(page_key, tag) or plan_link(page_key, tag)
            if ad_groups:
                for raw_id in ad_groups:
                    add_line(raw_id, tag or page_key, page_key, link)
            elif page_key != default_key and tag:
                # F61 builds no ad_group rules; each audience page is the ad set's own page and tag.
                add_line(tag, tag, page_key, link)
        destination_pages = {page.get("page_key") for page in pages if isinstance(page, dict)}
        for audience in plan_audiences:
            page_key = audience.get("page_key") or audience.get("tag")
            tag = audience.get("tag")
            if page_key in destination_pages or not isinstance(tag, str) or not tag:
                continue
            add_line(tag, tag, page_key, plan_link(page_key, tag) or f21_link(page_key, tag))
        return {"lines": lines}

    # ---- the app's read cards (docs/CONTRACT.md section 4) ------------------------------------------------
    def _emit_card(self, command, card_kind, payload, title, record_ref, at):
        event = {
            "schema_version": records.SCHEMA_VERSION, **{key: command[key] for key in records.SCOPE},
            "event_id": f"card:{_digest(command['client_id'], command['run_id'], card_kind, records.canonical(payload), at)}",
            "occurred_at": at, "event_type": "card", "card_kind": card_kind,
            "record": copy.deepcopy(record_ref), "title": _line(title), "state": "done",
            "pictures": [], "content": copy.deepcopy(payload), "next_actions": [],
        }
        if command.get("origin") is not None:
            event["origin"] = copy.deepcopy(command["origin"])
        problems = validate.problems(event, _CARD_EVENT, "F64")
        if problems:
            raise records.ContractError("card_event", problems)
        return self.store.emit(event)
