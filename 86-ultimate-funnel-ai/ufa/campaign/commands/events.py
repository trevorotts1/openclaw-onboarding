"""What the dispatcher reports: step events, the mode event and the one card a Result earns."""
from __future__ import annotations

import hashlib

from ufa.core.contracts import records, validate

# The step of the fixed list an action belongs to, so its stage shows on the board. Skill 71's own
# page actions are left out: F22 reports those stage by stage. Anything not named is one instruction.
INSTRUCTION = "command.run"
STEP_OF = {
    "offer.read_profile": "offer.confirm", "offer.scan_page": "site.scan", "destination.save": "pages.plan",
    "ads.propose": "ads.propose", "ads.choose": "ads.choose", "ads.write": "ads.write", "ads.draft": "ads.draft",
    "ads.launch": "ads.launch", "ads.read_delivery": "numbers.import",
    "picture.make": "pictures.make", "picture.collect": "pictures.make", "picture.store": "pictures.store",
    "page.change_text": "page.change", "page.undo": "page.undo", "page.install": "page.install",
    "page.publish": "page.publish", "page.put_back": "page.undo", "page.restore": "campaign.restore",
    "form.prerequisites": "form.fields", "form.build": "form.build", "follow_up.write": "follow_up.write",
    "follow_up.draft": "follow_up.draft", "follow_up.turn_on": "follow_up.turn_on", "follow_up.restore": "campaign.restore",
    "test.register": "test.register", "split.start": "test.start", "split.read_numbers": "test.read",
    "split.finish": "test.finish", "report.send": "report.send",
}
# What a Result may name that the owner should look at. F22 and F39 send the page cards.
CARD_OF = {"ad_set": "ad", "audience_plan": "audience_plan", "quiz": "quiz", "report": "report", "question": "question"}
TITLES = {"ad": "Your ads", "audience_plan": "Your audiences", "quiz": "Your quiz", "report": "Your report",
          "question": "A question for you"}


def digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()[:32]


def line(text):
    """One plain line, as every event and Result wants it."""
    return " ".join(str(text).split())[:300] or "No reason was given."


def build(kind, scope, at, origin, key, **fields):
    """A checked event. Its id comes from its own content, so the same event is stored once and two
    different ones never share an id."""
    event = {"schema_version": records.SCHEMA_VERSION, **{name: scope[name] for name in records.SCOPE}, "occurred_at": at, **fields}
    if origin:
        event["origin"] = dict(origin)
    event["event_id"] = f"{fields['event_type']}:{digest(key, event)}"
    return records.check(kind, event)


def named_things(result):
    """{kind: its reference} for everything in the Result that earns a card, one of each kind."""
    found = {}
    for ref in result["object_refs"]:
        if ref["kind"] in CARD_OF:
            found.setdefault(ref["kind"], dict(ref))
    for kind in CARD_OF:
        named = result["details"].get(f"{kind}_id")
        if isinstance(named, str):
            found.setdefault(kind, {"kind": kind, "id": named})
    for made in result["details"].get("objects", ()):
        if isinstance(made, dict) and made.get("kind") in CARD_OF and isinstance(made.get("id"), str):
            found.setdefault(made["kind"], {"kind": made["kind"], "id": made["id"]})
    return found


def _content(store, client_id, kind, ref, result):
    """The words and pictures the engine already holds for the card, and nothing else."""
    details = result["details"]
    allowed = validate.load("card_event.json")["properties"]["content"]["properties"]
    content = {name: details[name] for name, part in allowed.items()
               if name in details and not validate.problems(details[name], part, "card_event.json")}
    lines = [] if "lines" in content else [line(idea["overlay"]) for idea in details.get("ideas", ()) if kind == "ad_set"]
    pictures = []
    if kind == "ad_set":
        for creative_id in details.get("creative_ids", ()):
            creative = store.get(client_id, "creative", creative_id)
            if creative:
                lines += [line(creative["headline"]), line(creative["approved_text"])]
                pictures += [{"view": "creative", "file": creative["image"]["file"]}] if creative["image"] else []
    report = store.get(client_id, "report", ref["id"]) if kind == "report" else None
    if report:
        lines += [line(f"{figure['name'].replace('_', ' ')}: {figure['note'] or 'not counted' if figure['value'] is None else figure['value']}")
                  for figure in report["metrics"]] + [line(report["action"] or "no recommendation yet")]
    if kind == "question" and "text" not in content and isinstance(details.get("question"), str):
        content["text"] = details["question"]
    if lines:
        content["lines"] = lines
    return content or {"lines": [line(result["message"])]}, pictures


def cards(store, command, result, at, origin):
    """One card event for each kind of thing the Result names; none for a page. With an origin, one picture
    card for each picture the Result names, and one stopped card for a stop."""
    for kind, ref in named_things(result).items():
        content, pictures = _content(store, command["client_id"], kind, ref, result)
        live = result["details"].get("platform_status") == "live"
        yield build("card_event", command, at, origin, f"{command['command_id']}:{kind}", event_type="card", card_kind=CARD_OF[kind],
                    record=ref, title=TITLES[CARD_OF[kind]], pictures=pictures, content=content,
                    state="live" if live else {"question": "waiting_on_owner", "report": "done" if command["action"] == "report.send" else "draft"}.get(kind, "draft"),
                    next_actions=result.get("next_actions", []))
    if origin:
        yield from picture_cards(store, command, result, at, origin)
        if command["action"] == "campaign.stop":
            yield stopped_card(command, result, at, origin)


# ---- F66: picture cards and the stopped card, only when the command carries an origin -------------------------
def _picture_refs(result):
    refs = list(result.get("pictures", ()))
    named = (result.get("details") or {}).get("picture")
    if isinstance(named, dict):
        refs.append(named)
    seen = set()
    for ref in refs:
        if isinstance(ref, dict) and ref.get("media_id") not in seen:
            seen.add(ref.get("media_id"))
            yield ref


def _media_library_body(store, client_id, ref):
    """F14's stored media library record for the Result's own picture reference."""
    fallback = None
    for record in store.find(client_id, "media_upload"):
        body = record.get("body") if isinstance(record, dict) else None
        stored = body.get("picture") if isinstance(body, dict) else None
        if not isinstance(stored, dict):
            continue
        if stored == ref:
            return body
        if fallback is None and stored.get("media_id") == ref.get("media_id"):
            fallback = body
    return fallback


def _picture_payload(store, client_id, ref):
    """The picture-card payload from the stored file's reference, caption and size; None when not known."""
    body = _media_library_body(store, client_id, ref)
    if not isinstance(body, dict):
        return None
    liveness = body.get("liveness") if isinstance(body.get("liveness"), dict) else {}
    qc = body.get("image_qc") if isinstance(body.get("image_qc"), dict) else {}
    media = body.get("media") if isinstance(body.get("media"), dict) else {}
    size = (liveness.get("width"), liveness.get("height"), liveness.get("bytes"))
    if not all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in size):
        return None
    caption = qc.get("overlay_seen") or qc.get("overlay_expected") or media.get("name") or ref.get("file") or ""
    return {"media_ref": ref["media_id"], "caption": " ".join(str(caption).split())[:300],
            "width": size[0], "height": size[1], "bytes": size[2]}


def picture_cards(store, command, result, at, origin):
    """One picture card for each picture in the Result's own references, from the media library."""
    for ref in _picture_refs(result):
        payload = _picture_payload(store, command["client_id"], ref)
        if payload is None:
            continue
        yield build("card_event", command, at, origin, f"{command['command_id']}:picture:{payload['media_ref']}",
                    event_type="card", card_kind="picture", record={"kind": "picture", "id": payload["media_ref"]},
                    title=line(payload["caption"] or "Your picture"), state="done",
                    pictures=[{"view": "creative", "file": ref["file"]}], content=payload,
                    next_actions=result.get("next_actions", []))


def stopped_card(command, result, at, origin):
    """The one stopped card built from the stop's own Result."""
    details = result.get("details") or {}
    if not details.get("stopped") and not details.get("finished") and not details.get("could_not_stop"):
        # A stop Result from before F66 carries ids only: make one plain line for each.
        details = {"stopped": [*details.get("stopped_jobs", ()), *details.get("cancelled_commands", ())],
                   "finished": list(details.get("finished_jobs", ())) + list(details.get("finished_commands", ())),
                   "could_not_stop": [*details.get("to_reconcile", ()), *details.get("running_jobs", ())]}
    payload = {name: [line(text) for text in details.get(name, ()) if str(text).strip()]
               for name in ("stopped", "finished", "could_not_stop")}
    return build("card_event", command, at, origin, f"{command['command_id']}:stopped", event_type="card",
                 card_kind="stopped", record={"kind": "campaign", "id": command["run_id"]}, title="Stopped",
                 state="done", pictures=[], content=payload, next_actions=[])
