"""F70 — engine: funnel map data (the app's `map.read` command).

    from ufa.studio.map import FunnelMap

`map.read` re-computes the funnel picture from the records phase one already keeps and decides nothing:
for a quiz (F63) one box per step in order, one connection per way forward, and an end box for each approved
audience page and for the default; for a multi-step page set (F23) one box per page and the route law's
edges; for a campaign (F61's page plan and F21's destination) the ad, the main address, each audience page
with its versions and the rule that leads to it, and the form and thank-you steps when the records hold
them. The map is returned as the `map` payload of docs/CONTRACT.md and emitted as one `map` card; with an
origin a campaign map also emits one `links` card, one line per ad set with its audience tag and its stored
link. The command needs no model, writes no record except its cards, and gives the same map on a second run.
A box with no stored picture carries `picture_ref: null` and is never left out.
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone

from ufa.adapters.skill49.steps import graph_for
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.journeys.quiz.rules import OPTIONAL_SKIP_LABEL

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
TIME_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
_HTTPS = r"^https://[A-Za-z0-9.-]+(:[0-9]+)?([/?#][^\s]*)?$"

_ID = {"type": "string", "pattern": ID_PATTERN}
_TIME = {"type": "string", "pattern": TIME_PATTERN}
_LINE = {"type": "string", "pattern": r"^[^\r\n]{1,300}$"}
_TARGET = {"type": "object", "additionalProperties": False, "required": ["target_kind", "target_id"],
           "properties": {"target_kind": {"enum": ["quiz", "page_set", "campaign"]}, "target_id": _ID}}
INPUT_SCHEMAS = {
    "map.read": {"type": "object", "additionalProperties": False, "required": ["target"],
                 "properties": {"target": _TARGET}},
}
_BOX = {"type": "object", "additionalProperties": False,
        "required": ["box_id", "box_number", "box_name", "picture_ref", "state"],
        "properties": {"box_id": _ID, "box_number": {"type": "integer", "minimum": 1}, "box_name": _LINE,
                       "picture_ref": {"anyOf": [_ID, {"type": "null"}]}, "state": _LINE}}
_CONNECTION = {"type": "object", "additionalProperties": False,
               "required": ["from_box_id", "to_box_id", "label"],
               "properties": {"from_box_id": _ID, "to_box_id": _ID, "label": _LINE}}
_MAP = {"type": "object", "additionalProperties": False, "required": ["target", "boxes", "connections"],
        "properties": {"target": _TARGET, "boxes": {"type": "array", "items": _BOX},
                       "connections": {"type": "array", "items": _CONNECTION}}}
_LINKS = {"type": "object", "additionalProperties": False, "required": ["lines"],
          "properties": {"lines": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["ad_set_id", "audience_tag", "link"],
              "properties": {"ad_set_id": _ID, "audience_tag": _LINE,
                             "link": {"type": "string", "pattern": _HTTPS}}}}}}
_ORIGIN = {"type": "object", "additionalProperties": False, "required": ["door"],
           "properties": {"door": {"enum": ["chat", "app", "claude-nine", "schedule"]},
                          "ref": {"type": "string", "pattern": r"^[^\s]{1,200}$"}}}
_APP_CARD = {
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                 "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                 "next_actions"],
    "properties": {
        "schema_version": {"enum": [records.SCHEMA_VERSION]}, "client_id": _ID, "workspace_id": _ID,
        "location_id": _ID, "run_id": _ID, "event_id": _ID, "occurred_at": _TIME, "event_type": {"enum": ["card"]},
        "card_kind": {"enum": ["map", "links"]},
        "record": {"type": "object", "additionalProperties": False, "required": ["kind", "id"],
                   "properties": {"kind": {"enum": ["campaign"]}, "id": _ID}},
        "title": _LINE, "state": {"enum": ["done"]}, "pictures": {"type": "array", "items": {"type": "object"}},
        "content": {"type": "object"}, "next_actions": {"type": "array", "items": {"type": "object"}},
        "origin": _ORIGIN,
    },
}
_AD_PLACES = ("meta", "google_search", "youtube", "tiktok")


def _line(text, fallback="Draft"):
    flat = " ".join(str(text if text is not None else "").split())
    return (flat[:300] if flat else fallback)


def _is_id(value):
    return isinstance(value, str) and bool(re.fullmatch(ID_PATTERN, value))


def _is_time(value):
    return isinstance(value, str) and bool(re.fullmatch(TIME_PATTERN, value))


def _digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()[:32]


def _picture_ref(body):
    """The stored picture reference of a page revision body as an id, or None when it holds no picture."""
    for picture in (body or {}).get("pictures") or []:
        if not isinstance(picture, dict):
            continue
        for key in ("media_id", "picture_ref", "ref", "id"):
            if _is_id(picture.get(key)):
                return picture[key]
        for key in ("file", "path"):
            raw = picture.get(key)
            if isinstance(raw, str) and raw.strip():
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_", raw.strip())[:128]
                if safe and _is_id(safe):
                    return safe
    return None


def _check_map(payload):
    problems = validate.problems(payload, _MAP, "F64")
    ids = [box.get("box_id") for box in payload.get("boxes", []) if isinstance(box, dict)]
    if len(set(ids)) != len(ids):
        problems.append(validate.Problem("boxes", "repeated", "box ids are unique"))
    known = set(ids)
    for connection in payload.get("connections", []):
        if isinstance(connection, dict) and (connection.get("from_box_id") not in known
                                             or connection.get("to_box_id") not in known):
            problems.append(validate.Problem("connections", "not_allowed",
                                             "every connection joins two boxes of this map"))
    if problems:
        raise ValueError("map: " + "; ".join(map(str, problems)))
    return payload


def _check_links(payload):
    problems = validate.problems(payload, _LINKS, "F64")
    ids = [row.get("ad_set_id") for row in payload.get("lines", []) if isinstance(row, dict)]
    if len(set(ids)) != len(ids):
        problems.append(validate.Problem("lines", "repeated", "ad set ids are unique"))
    if problems:
        raise ValueError("links: " + "; ".join(map(str, problems)))
    return payload


def _with_tag(address, tag):
    """A page's own address with its approved tag on it (F21's stored-link shape), fragment kept last."""
    if not tag:
        return address
    base, mark, fragment = str(address).partition("#")
    return f"{base}{'&' if '?' in base else '?'}aud={tag}{mark}{fragment}"


class FunnelMap:
    """F70: the app's `map.read` command over F63 quiz drafts, F23 page sets and F61/F21 campaign records."""

    module = "map"
    ACTIONS = ("map.read",)
    INPUTS = INPUT_SCHEMAS

    def __init__(self, store=None, *args, location_id=None, now=None, host=None):
        self.store, self.location_id, self.now = store, location_id, now

    def register(self, dispatcher):
        """Declare the map command to F66's registry; it needs no model."""
        dispatcher.register("map.read", self.INPUTS["map.read"], self.handle, no_model=True)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        if command["action"] not in ("map.read", "map"):
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        broken = validate.problems(command["inputs"], self.INPUTS["map.read"], "F64", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        try:
            return self._run(command)
        except (NoClient, NotAvailable, Refusal) as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable",
                            "missing_prerequisite"):
                code = "invalid_input"
            return self._refused(command, code, str(exc))

    def _refused(self, command, code, message, *, recovery="Check the target against this campaign's records and ask again."):
        return records.result_for(command, "refused", _line(message), self._at(), failure_code=code, retry="never",
                                  recovery_action=_line(recovery), details={})

    def _run(self, command):
        if self.store is None:
            raise Refusal("no store is connected to this feature")
        client_id, run_id = command["client_id"], command["run_id"]
        target = copy.deepcopy(command["inputs"]["target"])
        kind, target_id = target["target_kind"], target["target_id"]
        links = None
        if kind == "quiz":
            boxes, connections = self._quiz_map(client_id, run_id, target_id)
        elif kind == "page_set":
            boxes, connections = self._page_set_map(client_id, run_id, target_id)
        else:
            boxes, connections, links = self._campaign_map(client_id, run_id, target_id)
        payload = _check_map({"target": target, "boxes": boxes, "connections": connections})
        self._emit_app_card(command, "map", payload, f"Map: {kind} {target_id}")
        if links is not None and "origin" in command:
            self._emit_app_card(command, "links", _check_links(links), "Links for ad sets")
        message = f"Map for {kind} {target_id}: {len(boxes)} boxes, {len(connections)} connections."
        return records.result_for(command, "done", _line(message), self._at(), details=copy.deepcopy(payload),
                                  object_refs=[{"kind": "campaign", "id": run_id}])

    # ---- reading stored records ---------------------------------------------------------------------------
    def _get(self, client_id, kind, record_id, revision=None):
        if not record_id:
            return None
        try:
            found = self.store.get(client_id, kind, record_id, revision=revision) if revision is not None \
                else self.store.get(client_id, kind, record_id)
        except TypeError:
            found = self.store.get(client_id, kind, record_id)
        return found if isinstance(found, dict) else None

    def _find(self, client_id, kind, run_id=None):
        try:
            found = self.store.find(client_id, kind, run_id=run_id) if run_id else self.store.find(client_id, kind)
        except TypeError:
            found = self.store.find(client_id, kind)
        return [row for row in (found or []) if isinstance(row, dict)]

    def _latest(self, client_id, kind, run_id):
        found = self._find(client_id, kind, run_id)
        return found[-1] if found else None

    def _page_revision(self, client_id, run_id, record_id, revision=None):
        found = self._get(client_id, "page_revision", record_id, revision if isinstance(revision, int) else None)
        if found is None and revision is not None:
            found = self._get(client_id, "page_revision", record_id)
        if found is not None and found.get("run_id") not in (None, run_id):
            return None
        return found

    def _picture_of(self, client_id, run_id, record_id, revision=None):
        found = self._page_revision(client_id, run_id, record_id, revision)
        return _picture_ref(found.get("body") if found else None), found

    @staticmethod
    def _boxes(rows):
        """rows of (box_id, name, picture_ref, state) -> the numbered map boxes, in the order given."""
        return [{"box_id": box_id, "box_number": number, "box_name": _line(name),
                 "picture_ref": picture if _is_id(picture) else None, "state": _line(state)}
                for number, (box_id, name, picture, state) in enumerate(rows, 1)]

    # ---- quiz (F63) ---------------------------------------------------------------------------------------
    def _quiz_record(self, client_id, run_id, target_id):
        for record_id in (target_id, f"{run_id}:quiz", f"{target_id}:quiz"):
            found = self._get(client_id, "quiz", record_id)
            if found is not None and isinstance(found.get("body"), dict):
                return found
        for scope in (run_id, target_id):
            found = self._latest(client_id, "quiz", scope)
            if found is not None and isinstance(found.get("body"), dict):
                return found
        raise Refusal(f"there is no quiz {target_id!r} stored for this campaign; build the quiz first (F63)")

    def _quiz_map(self, client_id, run_id, target_id):
        body = self._quiz_record(client_id, run_id, target_id)["body"]
        questions = [q for q in (body.get("questions") or []) if isinstance(q, dict)]
        if not questions:
            raise Refusal("the stored quiz keeps no question, so it has no map")
        audiences = [a for a in (body.get("audiences") or []) if isinstance(a, dict) and a.get("tag")]
        if not audiences:
            seen = []
            for question in questions:
                for option in question.get("options") or []:
                    if isinstance(option, dict) and option.get("tag") and option["tag"] not in seen:
                        seen.append(option["tag"])
            audiences = [{"tag": tag, "name": tag, "page_key": tag} for tag in seen]
        audience_ids = {}
        rows, step_ids = [], []
        state = "ready" if body.get("offered") else "draft"
        for number, question in enumerate(questions, 1):
            question_id = question.get("id") or f"q{number}"
            box_id = f"box_{question_id}" if _is_id(f"box_{question_id}") else f"box_step_{number}"
            step_ids.append(box_id)
            rows.append((box_id, question.get("question") or f"Question {number}", None, state))
        for audience in audiences:
            box_id = f"box_audience_{audience['tag']}"
            audience_ids[audience["tag"]] = box_id
            rows.append((box_id, f"Audience page: {audience.get('name') or audience['tag']}", None, "ready"))
        default_id = "box_default"
        rows.append((default_id, "Default page", None, "ready"))
        connections = []
        for index, question in enumerate(questions):
            here = step_ids[index]
            follows = step_ids[index + 1] if index + 1 < len(step_ids) else None
            for option in question.get("options") or []:
                if not isinstance(option, dict):
                    continue
                label = _line(f"Answer: {option.get('label') or option.get('id') or ''}")
                if follows is not None:
                    connections.append({"from_box_id": here, "to_box_id": follows, "label": label})
                else:
                    tag = option.get("tag")
                    if tag not in audience_ids:
                        raise Refusal(f"answer {option.get('id')!r} of the last question names the tag {tag!r}, "
                                      "which is not an approved audience of this quiz")
                    connections.append({"from_box_id": here, "to_box_id": audience_ids[tag], "label": label})
            if not question.get("required", True):
                end = follows if follows is not None else default_id
                connections.append({"from_box_id": here, "to_box_id": end, "label": _line(OPTIONAL_SKIP_LABEL)})
        last = step_ids[-1]
        connections.append({"from_box_id": last, "to_box_id": default_id,
                            "label": "Tie or no answer: the default page"})
        return self._boxes(rows), connections

    # ---- page set (F23) -----------------------------------------------------------------------------------
    def _page_set_record(self, client_id, run_id, target_id):
        for record_id in (target_id, f"{run_id}:{target_id}"):
            found = self._get(client_id, "page_set", record_id)
            if found is not None and isinstance(found.get("body"), dict):
                return found
        for scope in (target_id, run_id):
            found = self._latest(client_id, "page_set", scope)
            if found is not None and isinstance(found.get("body"), dict) \
                    and (scope == target_id or (found["body"].get("set_key") == target_id
                                                or str(found.get("record_id", "")).endswith(f":{target_id}"))):
                return found
        raise Refusal(f"there is no page set {target_id!r} stored for this campaign; build the page set first (F23)")

    def _page_set_map(self, client_id, run_id, target_id):
        record = self._page_set_record(client_id, run_id, target_id)
        run_id = record.get("run_id") or run_id
        steps = [s for s in (record["body"].get("steps") or []) if isinstance(s, dict) and s.get("step")]
        if not steps:
            raise Refusal("the stored page set keeps no step, so it has no map")
        rows, ids = [], {}
        for step in steps:
            names = str(step["step"])
            box_id = f"box_{names}" if _is_id(f"box_{names}") else f"box_step_{len(rows) + 1}"
            ids[names] = box_id
            record_id = f"{run_id}:{step.get('page_key')}:A" if step.get("page_key") else None
            picture, found = self._picture_of(client_id, run_id, record_id, step.get("revision")) \
                if record_id else (None, None)
            receipt = ((found or {}).get("body") or {}).get("look_receipt") or {}
            state = step.get("look_status") or receipt.get("status")
            rows.append((box_id, names, picture, state or "draft"))
        edges = graph_for([s["step"] for s in steps])["edges"]
        connections = [{"from_box_id": ids[e["from"]], "to_box_id": ids[e["to"]],
                        "label": "Always" if e["on"] == "proceed" else _line(e["on"].capitalize())}
                       for e in edges if e["from"] in ids and e["to"] in ids]
        return self._boxes(rows), connections

    # ---- campaign (F61 page plan + F21 destination) -------------------------------------------------------
    def _campaign_parts(self, client_id, run_id, target_id):
        for scope in dict.fromkeys((target_id, run_id)):
            plan = self._get(client_id, "page_plan", scope) or self._latest(client_id, "page_plan", scope)
            destination = self._get(client_id, "destination", scope) or self._latest(client_id, "destination", scope)
            if isinstance(plan, dict) or isinstance(destination, dict):
                owner = (plan or destination).get("run_id") or scope
                return owner, plan, destination
        raise Refusal(f"there is no page plan or destination stored for campaign {target_id!r}; "
                      "build the page plan first (F61)")

    def _campaign_map(self, client_id, run_id, target_id):
        run_id, plan, destination = self._campaign_parts(client_id, run_id, target_id)
        plan_body = plan.get("body") if isinstance(plan, dict) and isinstance(plan.get("body"), dict) else {}
        pages = [p for p in (destination or {}).get("pages") or [] if isinstance(p, dict) and p.get("page_key")]
        page_by_key = {p["page_key"]: p for p in pages}
        default_key = (plan_body.get("default_page") or {}).get("page_key") \
            or (destination or {}).get("default_page_key") or "main"
        audiences = [a for a in (plan_body.get("audiences") or []) if isinstance(a, dict) and a.get("tag")]
        if not audiences:
            audiences = [{"tag": (p.get("rules") or {}).get("audience_tag"), "name": (p.get("rules") or {}).get("audience_tag"),
                          "page_key": p["page_key"]}
                         for p in pages if (p.get("rules") or {}).get("audience_tag")]
        experiments = {((e.get("route") or {}).get("page_key")) for e in self._find(client_id, "experiment", run_id)}

        rows = [("box_ad", "Ad", None, "draft")]
        default_ref = ((plan_body.get("default_page") or {}).get("page_revision") or {})
        default_picture, default_found = self._picture_of(
            client_id, run_id, default_ref.get("record_id") or f"{run_id}:{default_key}:A",
            default_ref.get("revision"))
        default_state = page_by_key.get(default_key, {}).get("state") or "draft"
        rows.append((f"box_{default_key}", default_key, default_picture, default_state))
        main_id = f"box_{default_key}"
        connections = [{"from_box_id": "box_ad", "to_box_id": main_id, "label": "Always"}]
        audience_boxes = {}
        for audience in audiences:
            tag, page_key = audience["tag"], audience.get("page_key") or str(tag).replace("-", "_")
            revisions = (audience.get("page_revisions") or {})
            versions = []
            for letter in ("A", "B"):
                ref = revisions.get(letter) if isinstance(revisions.get(letter), dict) else {}
                if ref:
                    versions.append((letter, ref.get("record_id") or f"{run_id}:{page_key}:{letter}",
                                     ref.get("revision")))
            if not versions:
                slot = page_by_key.get(page_key, {})
                slots = [s for s in (slot.get("versions") or []) if isinstance(s, dict) and s.get("version")]
                versions = [(s["version"], f"{run_id}:{page_key}:{s['version']}", s.get("revision")) for s in slots] \
                    or [("A", f"{run_id}:{page_key}:A", None)]
            rules = page_by_key.get(page_key, {}).get("rules") or {}
            rule_bits = [f"aud={tag}"] + [f"{k}={v}" for k, v in rules.items() if k != "audience_tag"]
            previous = None
            for letter, record_id, revision in versions:
                box_id = f"box_{page_key}_{letter.lower()}"
                picture, found = self._picture_of(client_id, run_id, record_id, revision)
                state = page_by_key.get(page_key, {}).get("state") or "draft"
                rows.append((box_id, f"{audience.get('name') or tag} (Version {letter})", picture, state))
                audience_boxes.setdefault(tag, []).append(box_id)
                if previous is None:
                    connections.append({"from_box_id": main_id, "to_box_id": box_id,
                                        "label": _line(", ".join(rule_bits))})
                else:
                    label = "Test: version B" if page_key in experiments else "Version B"
                    connections.append({"from_box_id": previous, "to_box_id": box_id, "label": label})
                previous = box_id
        form_found = (default_found or {}).get("body", {}).get("form_id") if default_found else None
        if not form_found and isinstance(plan_body.get("form_id"), str):
            form_found = plan_body["form_id"]
        has_form = bool(form_found)
        if has_form:
            connections += [{"from_box_id": main_id, "to_box_id": "box_form", "label": "Always"}]
            for tag_boxes in audience_boxes.values():
                connections.append({"from_box_id": tag_boxes[0], "to_box_id": "box_form", "label": "Always"})
            rows.append(("box_form", "Form", None, "draft"))
        page_set = self._latest(client_id, "page_set", run_id)
        set_steps = [s.get("step") for s in ((page_set or {}).get("body") or {}).get("steps") or []
                     if isinstance(s, dict)]
        has_thanks = "thank_you" in set_steps or any(
            (r.get("body") or {}).get("page_kind") == "thank_you"
            for r in self._find(client_id, "page_revision", run_id))
        if has_thanks:
            rows.append(("box_thank_you", "Thank you", None, "draft"))
            if has_form:
                connections.append({"from_box_id": "box_form", "to_box_id": "box_thank_you", "label": "Always"})
        links = {"lines": self._link_lines(plan_body, destination, audiences, page_by_key)}
        return self._boxes(rows), connections, links

    def _link_lines(self, plan_body, destination, audiences, page_by_key):
        """One line per ad set: every stored ad-set link of F61's plan and F21's destination, once per audience."""
        lines, used_tags = [], set()
        for item in plan_body.get("ad_sets") or []:
            if not isinstance(item, dict):
                continue
            tag = item.get("audience_tag") or item.get("tag")
            link = item.get("link") or item.get("address") or item.get("url")
            ad_set_id = item.get("ad_set_id") or item.get("id") or item.get("page_key")
            if self._add_line(lines, ad_set_id, tag, link) and tag:
                used_tags.add(tag)
        stored = {}
        for link in plan_body.get("links") or plan_body.get("tagged_links") or []:
            if not isinstance(link, dict) or not link.get("audience_tag"):
                continue
            tag, place = link["audience_tag"], link.get("place")
            rank = 0 if place == "meta" else (1 if place in _AD_PLACES else 2)
            if tag not in stored or rank < stored[tag][0]:
                stored[tag] = (rank, link)
        if destination:
            for link in [l for p in (destination.get("pages") or []) if isinstance(p, dict)
                         for l in [self._destination_link(p)] if l]:
                tag = link["audience_tag"]
                if tag not in stored:
                    stored[tag] = (1, link)
        for audience in audiences:
            tag = audience.get("tag")
            if not tag or tag in used_tags:
                continue
            entry = stored.get(tag)
            if entry and self._add_line(lines, audience.get("page_key"), tag, entry[1].get("address")):
                used_tags.add(tag)
                continue
            page_key = audience.get("page_key") or str(tag).replace("-", "_")
            page = page_by_key.get(page_key) or {}
            address = page.get("address") or audience.get("page_address")
            if address and self._add_line(lines, page_key, tag, _with_tag(address, tag)):
                used_tags.add(tag)
        for tag, (_rank, link) in stored.items():
            if tag not in used_tags:
                self._add_line(lines, link.get("page_key") or f"ad_set_{tag}", tag, link.get("address"))
        return lines

    @staticmethod
    def _destination_link(page):
        tag = (page.get("rules") or {}).get("audience_tag")
        if not page.get("address") or not tag:
            return None
        return {"page_key": page.get("page_key"), "audience_tag": tag, "place": "meta",
                "address": _with_tag(page["address"], tag)}

    @staticmethod
    def _add_line(lines, ad_set_id, tag, link):
        if not _is_id(ad_set_id) or not tag or not isinstance(link, str) \
                or validate.problems(link, {"type": "string", "pattern": _HTTPS}, "F64"):
            return False
        row = {"ad_set_id": ad_set_id, "audience_tag": _line(tag), "link": link}
        if row not in lines and all(existing["ad_set_id"] != ad_set_id for existing in lines):
            lines.append(row)
            return True
        return False

    # ---- the app's read cards (docs/CONTRACT.md section 4) -------------------------------------------------
    def _emit_app_card(self, command, card_kind, payload, title):
        event = {
            "schema_version": records.SCHEMA_VERSION, **{key: command[key] for key in records.SCOPE},
            "event_id": f"card:{_digest(command['client_id'], command['run_id'], card_kind, records.canonical(payload))}",
            "occurred_at": self._at(), "event_type": "card", "card_kind": card_kind,
            "record": {"kind": "campaign", "id": command["run_id"]}, "title": _line(title), "state": "done",
            "pictures": [], "content": copy.deepcopy(payload), "next_actions": [],
        }
        if "origin" in command:
            event["origin"] = copy.deepcopy(command["origin"])
        problems = validate.problems(event, _APP_CARD, "F64")
        if problems:
            raise ValueError(f"{card_kind}: " + "; ".join(map(str, problems)))
        if self.store is None:
            return None
        try:
            return self.store.emit(event)
        except records.ContractError as exc:
            # F66 owns ufa/core/contracts and adds F64's app card kinds to card_event.json. Before that
            # contract change lands the read command still answers with the payload and writes no card.
            frozen = validate.load("card_event.json")["properties"]["card_kind"]["enum"]
            gaps = [p for p in exc.problems if p.where != "card_kind" and not p.where.startswith("content")]
            if card_kind not in frozen and not gaps:
                return None
            raise

    # ---- the clock ------------------------------------------------------------------------------------------
    def _now(self):
        moment = self.now() if callable(self.now) else self.now
        if moment is None:
            return datetime.now(timezone.utc)
        if isinstance(moment, str):
            if not _is_time(moment):
                raise Refusal("the clock did not give a UTC time")
            return datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if getattr(moment, "tzinfo", None) is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def _at(self):
        return records.time_text(self._now())


MapData = FunnelMap
EngineMap = FunnelMap
