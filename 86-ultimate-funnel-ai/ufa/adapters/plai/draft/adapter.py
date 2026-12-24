"""PLAi draft, read-back and launch (F16). Entry point: `Plai.handle` for the three actions of
actions.json's module `plai`: `ads.draft`, `ads.launch` and `ads.read_delivery`.

PLAI is the only ad path. No direct Meta buyer is built here: the module imports nothing that can
reach a network or start a process, every operation goes through an injected PLAi connection whose
`provider` must be `plai`, and a connection that names a direct Meta address is refused before
anything is called. With no proven connection the feature ships in review-only export mode and says
so in its result: `ads.draft` writes the approved brief for a person to paste into PLAi's builder,
`ads.launch` stays switched off, and `ads.read_delivery` reports the platform status `unknown` with
counts that are not counted (null), never nought.

A connection declares `provider = "plai"`, `kind` (`mcp` or `browser`), `proven_for(action)` and
the methods `workspace()`, `save_draft(payload)`, `read_draft(draft_ref)`, `launch(payload)` and
`read_delivery(payload)`. MCP is selected only when `proven_for` says yes for that exact action; an
isolated authorized browser (`authorized is True`) is the fallback when it proves the action, and
every browser step checks its screen first (a changed screen blocks before anything is sent); with
neither proven the review-only export is the only path.

Draft and launch are separate actions. A draft is saved, reopened and compared field by field with
the approved creative records and links; a difference, an unknown save or a changed screen blocks.
A launch needs a saved draft in the store (the review-only brief is never launched, and nothing is
launched merely to unlock a draft), an owner's own `paid_launch` grant checked again at the moment
of action for exactly this ad set and this exact budget, a binding whose approved ad workspace and
ad account match the connection's current workspace, approved creatives unchanged since the draft,
and a verified public destination (published pages with a Convert & Flow page id, a public https
address and links in F21's approved link list). Actual delivery is read separately by
`ads.read_delivery`; "in review" is never reported as running.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal

MODULE = "plai"
DRAFT_ACTION = "ads.draft"
LAUNCH_ACTION = "ads.launch"
DELIVERY_ACTION = "ads.read_delivery"
DRAFT_KIND = "plai_draft"
LAUNCH_KIND = "plai_launch"
BRIEF_REL_PATH = "ads/brief.json"
PROVIDER = "plai"
PLAI_ONLY_NOTE = "PLAI is the only ad path. No direct Meta API is used."

# The creative fields that make up the approved ad and are compared after a reopen.
CREATIVE_FIELDS = ("creative_id", "revision", "promise_id", "approved_text", "headline", "overlay",
                   "image", "goal", "audience", "destination_ids")
# The fields a saved or reopened PLAI draft is compared on. Order does not matter, pairing by id does.
DRAFT_KEYS = ("channel", "ad_set_id", "ad_workspace_id", "ad_account_id")
DRAFT_LISTS = ("links", "creatives")
LAUNCH_DONE_STATUSES = ("submitted", "under_review", "live")
LAUNCH_STATUSES = (*LAUNCH_DONE_STATUSES, "rejected", "unknown")
DELIVERY_STATUSES = ("absent", "draft", "submitted", "under_review", "live", "paused", "rejected", "unknown")

# Browser steps: the screen that must be showing before the step, and the screen the save must land on.
SCREEN_BEFORE = {"save_draft": "plai_draft_form", "read_draft": "plai_draft_detail",
                 "launch": "plai_launch_confirm", "read_delivery": "plai_campaign_report"}
SCREEN_AFTER = {"save_draft": "plai_draft_saved"}

# A direct Meta address is never used; only a PLAi connection is allowed.
META_ADDRESS_TOKENS = ("facebook.com", "facebook.net", "graph.facebook", "meta.com", "instagram.com")


def _now():
    return datetime.now(timezone.utc)


def _clip(value, length=60):
    text = str(value)
    return text if len(text) <= length else text[:length - 3] + "..."


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def _is_https(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/https_url"}, "common.json")


def _comparable(creative):
    """The approved fields of one Creative record, copied exactly. Counts or placeholders never stand in."""
    return {field: copy.deepcopy(creative[field]) for field in CREATIVE_FIELDS}


def draft_fields(*, channel, ad_set_id, creative_ids, links, creatives, ad_workspace_id, ad_account_id):
    """The approved fields of one draft: what a saved draft must show when it is reopened."""
    return {"channel": channel, "ad_set_id": ad_set_id, "creative_ids": list(creative_ids),
            "links": [dict(link) for link in links], "creatives": [_comparable(c) for c in creatives],
            "ad_workspace_id": ad_workspace_id, "ad_account_id": ad_account_id}


def differences(expected, reopened):
    """Every way the reopened PLAI draft differs from the approved fields; [] when it matches exactly.

    Creatives and links are paired by their own ids and values, never by file or screen order.
    """
    if not isinstance(reopened, dict):
        return ["PLAi's reopened draft was not readable."]
    found = []
    for key in DRAFT_KEYS:
        if reopened.get(key) != expected.get(key):
            found.append(f"{key} does not match the approved draft.")
    left = sorted(records.canonical(link) for link in expected["links"])
    right = sorted(records.canonical(link) for link in (reopened.get("links") or []) if isinstance(link, dict))
    if left != right:
        found.append("The destination links do not match the approved links.")
    want_ids = sorted(str(cid) for cid in expected["creative_ids"])
    if "creative_ids" in reopened and sorted(str(cid) for cid in (reopened.get("creative_ids") or [])) != want_ids:
        found.append("The creative ids do not match the approved list.")
    wanted = {c["creative_id"]: c for c in expected["creatives"]}
    got_list = reopened.get("creatives") if isinstance(reopened.get("creatives"), list) else []
    got = {c["creative_id"]: c for c in got_list if isinstance(c, dict) and isinstance(c.get("creative_id"), str)}
    for cid in sorted(wanted):
        if cid not in got:
            found.append(f"creative {cid} is missing from the reopened draft.")
            continue
        for field in CREATIVE_FIELDS[1:]:
            if got[cid].get(field) != wanted[cid].get(field):
                found.append(f"creative {cid}: {field} does not match the approved value.")
    for cid in sorted(set(got) - set(wanted)):
        found.append(f"creative {cid} is in the reopened draft but was not approved.")
    return found


def _launch_id(draft_ref):
    return "plai-launch-" + hashlib.sha256(draft_ref.encode("utf-8")).hexdigest()[:24]


def _meta_address(transport):
    """The first direct Meta address carried by a connection, or None. Such a connection is never used."""
    for name in dir(transport):
        if name.startswith("_"):
            continue
        try:
            value = getattr(transport, name)
        except Exception:  # noqa: BLE001 - an attribute that cannot even be read is not a PLAi address
            continue
        if isinstance(value, str) and any(token in value.lower() for token in META_ADDRESS_TOKENS):
            return value
    return None


def _call(method, *args):
    """("answer", value), ("refused", None), ("no_answer", None) or ("unavailable", None).

    An exception from the injected connection that is not a refusal or a transport time-out is a bug
    and is not swallowed; handle() promises no raise for a refusal, a failure or an unknown outcome.
    """
    try:
        return "answer", method(*args)
    except NotAvailable:
        return "unavailable", None
    except Refusal:
        return "refused", None
    except (TimeoutError, OSError):
        return "no_answer", None


class Plai:
    """The PLAi adapter (actions.json module `plai`, built by F16)."""

    module = MODULE

    def __init__(self, *, host, authority, approvals, access, routes, store, mcp=None, browser=None, now=None):
        self.host, self.authority, self.approvals = host, authority, approvals
        self.access, self.routes, self.store = access, routes, store
        self.mcp, self.browser = mcp, browser
        self.now = now or _now

    # -- results -------------------------------------------------------------------------------------------
    def _refused(self, command, at, code, message, recovery, *, retry="never", **more):
        return records.result_for(command, "refused", message, at, failure_code=code, retry=retry,
                                  recovery_action=recovery, **more)

    def _failed(self, command, at, code, message, recovery, *, retry="never", **more):
        return records.result_for(command, "failed", message, at, failure_code=code, retry=retry,
                                  recovery_action=recovery, **more)

    def _unknown(self, command, at, message, recovery=None):
        return records.result_for(command, "unknown", message, at, recovery_action=recovery)

    def _unsupported(self, command, at):
        return self._refused(command, at, "unsupported", "This is not something the PLAi adapter can do.",
                             "Ask for it in another way.")

    # -- the one door --------------------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        at = records.time_text(self.now())
        action = tables.actions().get(command["action"])
        if not action or action["module"] != self.module:
            return self._unsupported(command, at)
        handler = {DRAFT_ACTION: self._draft, LAUNCH_ACTION: self._launch, DELIVERY_ACTION: self._read_delivery}.get(
            command["action"])
        if handler is None:
            return self._unsupported(command, at)
        problem = self._bad_transport()
        if problem:
            return self._refused(command, at, "unsupported", problem,
                                 "Configure only a PLAi connection; a direct Meta buyer is never used.")
        return handler(command, at)

    # -- connections ---------------------------------------------------------------------------------------
    def _bad_transport(self):
        """Why a configured connection cannot be used, or None. Only PLAi connections are ever called."""
        for label, transport in (("mcp", self.mcp), ("browser", self.browser)):
            if transport is None:
                continue
            provider = getattr(transport, "provider", None)
            if provider != PROVIDER:
                return f"The {label} connection is not PLAi (it says {_clip(provider, 40)}); a direct Meta buyer is never used."
            if getattr(transport, "kind", None) not in ("mcp", "browser"):
                return f"The {label} connection is not a known PLAi connection kind."
            if _meta_address(transport) is not None:
                return f"The {label} connection points at a direct Meta address; only PLAi is ever called."
        return None

    def _chosen(self, action):
        """The proven PLAi connection for this exact action: MCP first, then an authorized isolated browser."""
        for transport in (self.mcp, self.browser):
            if transport is None:
                continue
            if transport is self.browser and getattr(transport, "authorized", False) is not True:
                continue
            proven = getattr(transport, "proven_for", None)
            if callable(proven) and proven(action) is True:
                return transport
        return None

    def _screen_problem(self, command, at, transport, step):
        """None while a browser is on the expected screen before `step`; a blocking Result otherwise."""
        if getattr(transport, "kind", None) != "browser":
            return None
        opener, screen = getattr(transport, "open", None), getattr(transport, "screen", None)
        if not callable(opener) or not callable(screen):
            return self._failed(command, at, "check_failed", "The PLAi browser connection cannot report its screen; nothing was sent.",
                                "Use a PLAi connection that can verify the screen before acting.")
        kind, _ = _call(opener, step)
        if kind == "no_answer":
            return self._unknown(command, at, "The PLAi screen did not answer; nothing is assumed done.",
                                 "Read PLAi before sending anything again.")
        if kind == "refused":
            return self._failed(command, at, "provider_refused", "PLAi refused to open the screen for this step; nothing was sent.",
                                "Read what PLAi says before trying again.")
        if kind != "answer":
            return self._failed(command, at, "unavailable", "The PLAi screen could not be opened; nothing was sent.",
                                "Check the isolated PLAi browser session and try again.")
        kind, seen = _call(screen)
        expected = SCREEN_BEFORE[step]
        if kind != "answer":
            return self._failed(command, at, "unavailable", "The PLAi screen could not be read; nothing was sent.",
                                "Check the isolated PLAi browser session and try again.")
        if seen != expected:
            return self._failed(command, at, "check_failed",
                                 f"The PLAi screen changed before {step}: expected {expected!r}, saw {_clip(seen, 40)!r}; nothing was sent.",
                                 "Refresh the PLAi screen map and the owner's proof before trying again.")
        return None

    def _workspace(self, command, at, transport, binding):
        """None while the connection's current workspace and ad account are the client's bound ones."""
        kind, seen = _call(transport.workspace)
        if kind == "no_answer":
            return self._unknown(command, at, "PLAi did not answer where its workspace is; nothing is assumed done.",
                                 "Read PLAi and its current workspace before sending anything again.")
        if kind == "refused":
            return self._failed(command, at, "provider_refused", "PLAi refused to say which workspace it is in; nothing was done.",
                                "Read what PLAi says before trying again.")
        if kind == "unavailable":
            return self._failed(command, at, "unavailable", "PLAi's current workspace could not be read; nothing was done.",
                                "Check the proven PLAi connection and try again.")
        if kind != "answer" or not isinstance(seen, dict):
            return self._failed(command, at, "check_failed", "PLAi did not say which workspace it is in; nothing was done.",
                                "Open PLAi in the client's bound workspace and ad account, then try again.")
        pair = (seen.get("workspace_id"), seen.get("ad_account_id"))
        if pair != (binding["ad_workspace_id"], binding["ad_account_id"]):
            return self._refused(command, at, "not_authorized",
                                 "PLAi is in another workspace or ad account than the client's binding; nothing was done.",
                                 "Switch PLAi to the client's bound workspace and ad account, then run the step again.")
        return None

    # -- facts about the client ----------------------------------------------------------------------------
    def _binding(self, command, at, channel):
        """(binding, None) or (None, blocking Result). The binding names the client's own accounts and location."""
        try:
            binding = self.access.binding(command["client_id"], command["binding_id"])
        except Refusal as exc:
            return None, self._refused(command, at, getattr(exc, "code", "invalid_input"),
                                       "The client's binding could not be read; nothing was done.",
                                       "Check the client's binding (F02) and try again.")
        if not binding:
            return None, self._refused(command, at, "missing_prerequisite",
                                       "This client has no binding under that reference; nothing was done.",
                                       "Bind the client's accounts (F02) first.")
        try:
            records.check("binding", binding)
        except records.ContractError:
            return None, self._refused(command, at, "invalid_input", "The client's binding is not a valid record; nothing was done.",
                                       "Correct the client's binding (F02) first.")
        if (binding["client_id"], binding["binding_id"], binding["location_id"]) != (
                command["client_id"], command["binding_id"], command["location_id"]):
            return None, self._refused(command, at, "not_authorized",
                                       "The binding belongs to another client, location or binding reference; nothing was done.",
                                       "Use the client's own binding for this location.")
        if channel is not None and binding["channel"] is not None and binding["channel"] != channel:
            return None, self._refused(command, at, "not_authorized",
                                       "The binding is for another ad channel than this ad; nothing was done.",
                                       "Use the client's bound ad channel.")
        if not binding["ad_workspace_id"] or not binding["ad_account_id"]:
            return None, self._refused(command, at, "missing_prerequisite",
                                       "The binding names no approved PLAi workspace or ad account; nothing was done.",
                                       "Bind the client's PLAi workspace and ad account (F02) first.")
        return binding, None

    def _creatives(self, command, at, creative_ids):
        """(creatives, None) or (None, blocking Result). Each is the stored approved Creative of this run."""
        if not creative_ids:
            return None, self._refused(command, at, "invalid_input",
                                       "An ad draft names at least one approved creative; nothing was done.",
                                       "Send the creative ids the owner picked.")
        if len(set(creative_ids)) != len(creative_ids):
            return None, self._refused(command, at, "invalid_input",
                                       "A creative is named twice in this draft; nothing was done.",
                                       "Name each approved creative once.")
        found = []
        for creative_id in creative_ids:
            creative = self.store.get(command["client_id"], "creative", creative_id)
            if not creative or creative.get("run_id") != command["run_id"] or creative.get("workspace_id") != command["workspace_id"]:
                return None, self._refused(command, at, "missing_prerequisite",
                                           f"There is no approved creative {_clip(creative_id, 60)} for this campaign; nothing was done.",
                                           "Write and approve the creative (F12) before drafting the ad.")
            found.append(creative)
        return found, None

    # -- the brief file ------------------------------------------------------------------------------------
    def _brief(self, command, at, fields, mode, draft_ref):
        places = sorted({link["place"] for link in fields["links"]})
        return {
            "schema_version": "1.0", "kind": "plai_draft_brief", "generated_at": at,
            "client_id": command["client_id"], "workspace_id": command["workspace_id"],
            "location_id": command["location_id"], "run_id": command["run_id"], "binding_id": command["binding_id"],
            "ad_path": "PLAI", "ad_path_note": PLAI_ONLY_NOTE,
            "mode": mode, "draft_ref": draft_ref,
            "channel": fields["channel"], "ad_set_id": fields["ad_set_id"],
            "ad_workspace_id": fields["ad_workspace_id"], "ad_account_id": fields["ad_account_id"],
            "creative_ids": list(fields["creative_ids"]), "ads": fields["creatives"],
            "links": fields["links"], "places": places,
            "paste_guide": ("In PLAi's builder: create the campaign for this channel and goal, paste each ad's "
                            "Headline and Main Body word for word, attach the approved image, set the placements "
                            "and destination links, then save the draft. Draft and launch are separate steps; "
                            "launch needs the owner's own paid_launch yes and a verified public destination."),
            "owner_launch_checklist": [
                "Confirm PLAi is in the bound ad workspace and ad account.",
                "Confirm the budget exactly matches the owner's paid_launch yes.",
                "Confirm every destination link is on a published page's own public address.",
            ],
        }

    def _write_brief(self, command, at, fields, mode, draft_ref):
        content = (json.dumps(self._brief(command, at, fields, mode, draft_ref), indent=2, sort_keys=True,
                              ensure_ascii=False) + "\n").encode("utf-8")
        try:
            return self.host.keep_file(command["client_id"], command["run_id"], BRIEF_REL_PATH, content), None
        except NotAvailable:
            return None, self._failed(command, at, "unavailable", "The draft brief could not be saved to the run folder.",
                                      "Check the run folder and run the step again.")
        except Refusal:
            return None, self._failed(command, at, "check_failed", "The draft brief could not be saved to the run folder.",
                                      "Check the run folder and run the step again.")

    def _stored_record(self, command, kind, record_id, body, at, revision=None):
        if revision is None:
            existing = self.store.get(command["client_id"], kind, record_id)
            revision = existing["revision"] + 1 if existing else 1
        return records.new("stored_record", client_id=command["client_id"], workspace_id=command["workspace_id"],
                           location_id=command["location_id"], run_id=command["run_id"], kind=kind,
                           record_id=record_id, revision=revision, body=body)

    # -- reopen and compare --------------------------------------------------------------------------------
    def _reopen(self, command, at, transport, draft_ref):
        """(reopened fields, None) or (None, blocking Result). Never assumes what was saved."""
        problem = self._screen_problem(command, at, transport, "read_draft")
        if problem:
            return None, problem
        kind, answer = _call(transport.read_draft, draft_ref)
        if kind == "unavailable":
            return None, self._failed(command, at, "unavailable", "PLAi's connection is not available to reopen the draft; nothing was done.",
                                      "Check the proven PLAi connection and try again.")
        if kind == "refused":
            return None, self._failed(command, at, "provider_refused", "PLAi refused to reopen the saved draft; nothing is assumed saved.",
                                      "Read what PLAi says before sending the draft again.")
        if kind == "no_answer" or answer is None or (
                isinstance(answer, dict) and answer.get("state") in ("timeout", "no_answer", "unknown")):
            return None, self._unknown(command, at,
                                       "PLAi did not answer the reopen of the saved draft; what was saved is not verified.",
                                       "Read PLAi before sending the draft again; never assume it was saved.")
        if isinstance(answer, dict) and (answer.get("state") == "refused" or answer.get("refused") is True):
            return None, self._failed(command, at, "provider_refused", "PLAi refused to reopen the saved draft; nothing is assumed saved.",
                                      "Read what PLAi says before sending the draft again.")
        if not isinstance(answer, dict):
            return None, self._failed(command, at, "check_failed", "PLAi's reopened draft was not readable.",
                                      "Reopen the draft in PLAi and draft it again.")
        return answer, None

    # -- ads.draft -----------------------------------------------------------------------------------------
    def _draft(self, command, at):
        inputs, target = command["inputs"], command["target"]
        channel, ad_set_id, creative_ids, links = inputs["channel"], inputs["ad_set_id"], inputs["creative_ids"], inputs["links"]
        if target["kind"] != "ad_set" or target["id"] != ad_set_id:
            return self._refused(command, at, "invalid_input", "An ad draft names one ad set as its target; nothing was done.",
                                 "Send the ad_set as the target and the same ad_set_id in the inputs.")
        if not links:
            return self._refused(command, at, "invalid_input", "An ad draft needs at least one destination link; nothing was done.",
                                 "Draft the message and destination together (F21 links).")
        binding, problem = self._binding(command, at, channel)
        if problem:
            return problem
        creatives, problem = self._creatives(command, at, creative_ids)
        if problem:
            return problem
        fields = draft_fields(channel=channel, ad_set_id=ad_set_id, creative_ids=creative_ids, links=links,
                              creatives=creatives, ad_workspace_id=binding["ad_workspace_id"],
                              ad_account_id=binding["ad_account_id"])
        transport = self._chosen(DRAFT_ACTION)
        if transport is None:
            kept, problem = self._write_brief(command, at, fields, "review_only_export", None)
            if problem:
                return problem
            return records.result_for(
                command, "done",
                "PLAi is not proven for ads.draft here, so this is review-only export: the brief is saved and nothing was sent.",
                at, details={"mode": "review_only_export", "draft_ref": None, "brief_file": kept, "differences": []},
                object_refs=[{"kind": "ad_set", "id": ad_set_id}], evidence=kept)
        problem = self._workspace(command, at, transport, binding)
        if problem:
            return problem
        problem = self._screen_problem(command, at, transport, "save_draft")
        if problem:
            return problem
        kind, answer = _call(transport.save_draft, fields)
        if kind == "unavailable":
            return self._failed(command, at, "unavailable", "PLAi's connection is not available to save the draft; nothing was done.",
                                "Check the proven PLAi connection and try again.")
        if kind == "refused":
            return self._failed(command, at, "provider_refused", "PLAi refused to save the draft; nothing was saved.",
                                "Read what PLAi says before sending the draft again.")
        if kind == "no_answer" or answer is None:
            return self._unknown(command, at, "PLAi did not answer the draft save; nothing is assumed saved.",
                                 "Read PLAi before sending the draft again; never assume it was saved.")
        if not isinstance(answer, dict):
            return self._unknown(command, at, "PLAi's save answer was not readable; nothing is assumed saved.",
                                 "Read PLAi before sending the draft again; never assume it was saved.")
        if answer.get("state") in ("timeout", "no_answer", "unknown"):
            return self._unknown(command, at, "PLAi did not confirm the draft save; nothing is assumed saved.",
                                 "Read PLAi before sending the draft again; never assume it was saved.")
        if answer.get("state") == "refused" or answer.get("refused") is True or answer.get("error") == "refused":
            return self._failed(command, at, "provider_refused", "PLAi refused to save the draft; nothing was saved.",
                                "Read what PLAi says before sending the draft again.")
        if answer.get("saved") is not True:
            return self._failed(command, at, "check_failed", "PLAi did not confirm that the draft was saved; nothing was stored.",
                                "Read PLAi before sending the draft again.")
        draft_ref = answer.get("draft_ref")
        if not _is_id(draft_ref):
            return self._unknown(command, at, "PLAi said the draft was saved but gave no usable reference; the save is unknown.",
                                 "Reopen the draft in PLAi and read it back before anything else.")
        if getattr(transport, "kind", None) == "browser":
            kind, seen = _call(transport.screen)
            expected = SCREEN_AFTER["save_draft"]
            if kind != "answer" or seen != expected:
                return self._unknown(command, at,
                                     "The PLAi screen changed after saving; the draft may or may not be saved.",
                                     "Reopen the draft in PLAi and read it back before anything else.")
        reopened, problem = self._reopen(command, at, transport, draft_ref)
        if problem:
            return problem
        found = differences(fields, reopened)
        if found:
            return self._failed(command, at, "check_failed",
                                "The reopened PLAi draft does not match the approved fields; nothing was stored as a saved draft.",
                                "Reconcile the draft in PLAi and draft it again before launching.",
                                details={"mode": "saved_draft", "draft_ref": draft_ref, "differences": found})
        kept, problem = self._write_brief(command, at, fields, "saved_draft", draft_ref)
        if problem:
            return problem
        body = {"schema_version": "1.0", "kind": DRAFT_KIND, "saved_at": at, "mode": "saved_draft",
                "connection": transport.kind, **fields}
        try:
            self.store.put(DRAFT_KIND, self._stored_record(command, DRAFT_KIND, draft_ref, body, at))
        except (Refusal, records.ContractError):
            return self._failed(command, at, "check_failed", "The saved PLAi draft could not be recorded in the store.",
                                "Read the stored draft and draft the ad again.")
        return records.result_for(
            command, "done",
            "Saved the PLAi draft, reopened it and every approved field matched; it has not been launched.",
            at, details={"mode": "saved_draft", "draft_ref": draft_ref, "brief_file": kept, "differences": []},
            object_refs=[{"kind": "ad_set", "id": ad_set_id}], evidence=kept)

    # -- verified public destination -----------------------------------------------------------------------
    def _public_destination(self, command, at, expected):
        """None when every approved link lands on a published page's own public address, listed by F21."""
        links = expected["links"]
        candidate_ids = []
        for creative in expected["creatives"]:
            for dest_id in creative.get("destination_ids") or []:
                if dest_id not in candidate_ids:
                    candidate_ids.append(dest_id)
        candidates = []
        for dest_id in candidate_ids:
            found = self.store.get(command["client_id"], "destination", dest_id)
            if found:
                candidates.append(found)
        if not candidates:
            promises = {c.get("promise_id") for c in expected["creatives"]}
            candidates = [d for d in self.store.find(command["client_id"], "destination", run_id=command["run_id"])
                          if d.get("promise_id") in promises]
        if not candidates:
            return self._refused(command, at, "missing_prerequisite",
                                 "There is no Destination record for this campaign's approved promise; nothing was launched.",
                                 "Save the campaign's destination and publish its pages (F21) first.")
        approved_links = None
        try:
            approved_links = self.routes.links(command["client_id"], command["run_id"])
        except Refusal:
            approved_links = None
        if approved_links is None:
            return self._refused(command, at, "missing_prerequisite",
                                 "F21's approved link list is empty for this campaign; no public destination is verified.",
                                 "Publish the destination page and save its link list (F21) first.")
        approved_pairs = {(l["page_key"], l["address"]) for l in approved_links
                          if isinstance(l, dict) and "page_key" in l and "address" in l}
        for link in links:
            page = None
            destination = None
            for candidate in candidates:
                for p in candidate["pages"]:
                    if p["page_key"] == link["page_key"]:
                        page, destination = p, candidate
                        break
                if page is not None:
                    break
            if page is None:
                return self._refused(command, at, "missing_prerequisite",
                                     f"The destination has no page {_clip(link['page_key'], 60)} for this link; nothing was launched.",
                                     "Save the page in the campaign's destination (F21) first.")
            if (destination["client_id"], destination["workspace_id"], destination["location_id"], destination["run_id"]) != (
                    command["client_id"], command["workspace_id"], command["location_id"], command["run_id"]):
                return self._refused(command, at, "not_authorized", "The destination belongs to another client, location or campaign; nothing was launched.",
                                     "Use this campaign's own destination.")
            if page["state"] != "published":
                return self._refused(command, at, "missing_prerequisite",
                                     f"The page {_clip(link['page_key'], 60)} for this link is not published; nothing was launched.",
                                     "Publish the destination page (F25) first.")
            address = page.get("address")
            if not _is_https(address):
                return self._refused(command, at, "missing_prerequisite",
                                     f"The page {_clip(link['page_key'], 60)} has no public https address; nothing was launched.",
                                     "Give the published page its Convert & Flow address (F21) first.")
            rest = link["address"][len(address):] if link["address"].startswith(address) else None
            if rest is None or rest not in ("",) and not rest.startswith("?"):
                return self._refused(command, at, "invalid_input",
                                     "A destination link is not on the page's own public address; nothing was launched.",
                                     "Use the page's own address with its approved audience tag (F21).")
            if page["rules"].get("audience_tag") != link.get("audience_tag"):
                return self._refused(command, at, "invalid_input",
                                     "A destination link's audience tag does not match the page's approved tag; nothing was launched.",
                                     "Use the link F21 gives for this page and tag.")
            if link.get("audience_tag") is not None and link["audience_tag"] not in destination["approved_tags"]:
                return self._refused(command, at, "invalid_input",
                                     "A destination link carries an audience tag the owner never approved; nothing was launched.",
                                     "Use only the audience tags the owner approved.")
            if not any(v.get("page_id") for v in page["versions"]):
                return self._refused(command, at, "missing_prerequisite",
                                     f"The page {_clip(link['page_key'], 60)} has no installed page id; no public destination is verified.",
                                     "Install the page into Convert & Flow (F25) first.")
            if (link["page_key"], link["address"]) not in approved_pairs:
                return self._refused(command, at, "missing_prerequisite",
                                     "The approved link list (F21) does not hold this exact destination link; nothing was launched.",
                                     "Use the link list F21 gives for this campaign.")
        return None

    # -- ads.launch ----------------------------------------------------------------------------------------
    def _record_launch(self, command, at, draft_ref, channel, ad_set_id, budget, status, provider_ref, revision=None):
        body = {"schema_version": "1.0", "kind": LAUNCH_KIND, "draft_ref": draft_ref,
                "request_key": command["request_key"], "channel": channel, "ad_set_id": ad_set_id,
                "command_id": command["command_id"],  # the store takes an identical record as already written
                "budget": budget, "platform_status": status, "provider_ref": provider_ref, "launched_at": at}
        try:
            self.store.put(LAUNCH_KIND, self._stored_record(command, LAUNCH_KIND, _launch_id(draft_ref), body, at, revision))
            return True
        except (Refusal, records.ContractError):
            return False

    def _launch(self, command, at):
        inputs, target = command["inputs"], command["target"]
        budget, draft_ref = inputs["budget"], inputs["draft_ref"]
        if target["kind"] != "ad_set":
            return self._refused(command, at, "invalid_input", "A launch names the ad set it runs on; nothing was launched.",
                                 "Send the ad_set as the target.")
        object_ref = {"kind": "ad_set", "id": target["id"]}
        # 1. its own explicit owner grant for spending, checked again at the moment of action
        if not command["approval_refs"]:
            return self._refused(command, at, "not_authorized", "Spending needs the owner's own paid_launch yes first; nothing was launched.",
                                 "Ask the owner for a paid_launch yes for this ad set and this exact budget.", retry="after_owner")
        try:
            grant = self.authority.check(command, "paid_launch", object_ref, amount=budget)
        except NotAuthorized:
            return self._refused(command, at, "not_authorized",
                                 "This spend needs the owner's own paid_launch yes for exactly this ad set and budget; nothing was launched.",
                                 "Ask the owner for a paid_launch yes for this ad set and this exact budget.", retry="after_owner")
        except NotAvailable as exc:  # the yes could not be read: that is not a missing yes
            return self._refused(command, at, "unavailable", str(exc), "Send the request again in a few minutes.", retry="same_request")
        except Refusal as exc:
            return self._refused(command, at, getattr(exc, "code", "not_authorized"),
                                 "The authority check refused this launch; nothing was launched.",
                                 "Check the owner's paid_launch approval for this ad set and budget.", retry="after_owner")
        if (grant["kind"], grant["action"], grant["object"]) != ("paid_launch", command["action"], object_ref) or grant["amount"] != budget:
            return self._refused(command, at, "not_authorized", "The grant is not for this exact launch and budget; nothing was launched.",
                                 "Ask the owner for a paid_launch yes for this ad set and this exact budget.", retry="after_owner")
        approval = self.approvals.read(command["client_id"], grant["approval_id"])
        approved_amount = ((approval or {}).get("request") or {}).get("amount")
        if approved_amount != budget:
            return self._refused(command, at, "not_authorized",
                                 "The owner's yes is for a different budget than this launch; nothing was launched.",
                                 "Ask the owner for a paid_launch yes for this exact budget.", retry="after_owner")
        if budget["amount_minor"] <= 0:
            return self._refused(command, at, "invalid_input", "A launch needs a budget above nought; nothing was launched.",
                                 "Give the budget the owner approved, in the account's currency.")
        # 2. a saved draft must exist; the review-only brief is never launched and nothing is launched to unlock a draft
        draft = self.store.get(command["client_id"], DRAFT_KIND, draft_ref)
        body = (draft or {}).get("body") if isinstance(draft, dict) else None
        if (not draft or draft.get("run_id") != command["run_id"] or draft.get("kind") != DRAFT_KIND
                or not isinstance(body, dict) or body.get("kind") != DRAFT_KIND or body.get("mode") != "saved_draft"):
            return self._refused(command, at, "missing_prerequisite",
                                 "There is no saved PLAi draft under that reference; a review-only brief is never launched.",
                                 "Draft the ad into PLAi and save the draft first.")
        if body.get("ad_set_id") != target["id"]:
            return self._refused(command, at, "invalid_input", "The saved draft belongs to another ad set; nothing was launched.",
                                 "Launch the ad set the draft names.")
        channel = body.get("channel")
        expected = {key: copy.deepcopy(body.get(key)) for key in ("channel", "ad_set_id", "creative_ids", "links",
                                                                  "creatives", "ad_workspace_id", "ad_account_id")}
        # 3. binding and the account's currency
        binding, problem = self._binding(command, at, channel)
        if problem:
            return problem
        if budget["currency"] != binding["currency"]:
            return self._refused(command, at, "invalid_input",
                                 "The budget is in another currency than the client's ad account; nothing was launched.",
                                 "Give the budget in the account's currency.")
        if (expected["ad_workspace_id"], expected["ad_account_id"]) != (
                binding["ad_workspace_id"], binding["ad_account_id"]):
            return self._refused(command, at, "not_authorized",
                                 "The client's bound ad workspace or ad account changed after the draft was saved; nothing was launched.",
                                 "Draft the ad again in the bound workspace and ask for a fresh paid_launch yes.")
        # 4. the approved creatives have not changed since the draft (an edited record invalidates the approval)
        for recorded in expected["creatives"]:
            current = self.store.get(command["client_id"], "creative", recorded["creative_id"])
            if (not current or current.get("run_id") != command["run_id"] or current.get("workspace_id") != command["workspace_id"]
                    or _comparable(current) != recorded):
                return self._refused(command, at, "stale_revision",
                                     "An approved creative changed after the draft was saved; the approval no longer matches it.",
                                     "Read the new creative, draft the ad again and ask for a fresh paid_launch yes.",
                                     retry="after_fresh_diff")
        # 5. verified public destination
        problem = self._public_destination(command, at, expected)
        if problem:
            return problem
        # 6. a proven PLAi connection for the exact action; otherwise the launch stays switched off
        transport = self._chosen(LAUNCH_ACTION)
        if transport is None:
            return self._failed(command, at, "unavailable",
                                "PLAi is not proven for ads.launch on this machine, so the launch is switched off; nothing was sent.",
                                "Keep the draft in review-only export and prove a PLAi connection for ads.launch before spending.")
        problem = self._workspace(command, at, transport, binding)
        if problem:
            return problem
        # 7. one launch per draft; an unknown earlier answer is reconciled before anything is sent again.
        #    A rejected one was never taken by PLAi, so it counts as no launch.
        launch_id = _launch_id(draft_ref)
        prior = self.store.get(command["client_id"], LAUNCH_KIND, launch_id)
        prior_body = (prior or {}).get("body") or {}
        if prior and prior_body.get("platform_status") != "rejected":
            if prior_body.get("platform_status") == "unknown":
                return self._unknown(command, at,
                                     "A previous launch of this draft has no known answer; read PLAi before launching again.",
                                     "Read the campaign in PLAi, reconcile the delivery and never send this launch again.")
            same = (prior_body.get("request_key") == command["request_key"] and prior_body.get("budget") == budget
                    and prior_body.get("ad_set_id") == target["id"] and prior_body.get("channel") == channel)
            if same:
                return records.result_for(command, "done",
                                          "This launch was already done for the same request; it was not sent again.",
                                          at, details={"platform_status": prior_body["platform_status"],
                                                       "provider_ref": prior_body["provider_ref"]},
                                          object_refs=[object_ref])
            return self._refused(command, at, "conflict",
                                 "This draft was already launched by another request; a second launch is not done.",
                                 "Read the launched campaign; draft a new ad to launch again.")
        # 8. reopen the saved draft and compare every approved field
        reopened, problem = self._reopen(command, at, transport, draft_ref)
        if problem:
            return problem
        found = differences(expected, reopened)
        if found:
            return self._failed(command, at, "check_failed",
                                "The reopened PLAi draft does not match the approved fields; nothing was launched.",
                                "Reconcile the draft in PLAi and draft it again before launching.",
                                details={"draft_ref": draft_ref, "differences": found})
        # 9. launch through the proven connection; recorded first, so a later request always sees it, and as the
        #    revision after the one step 7 saw, so the store refuses a request that overlapped another one
        problem = self._screen_problem(command, at, transport, "launch")
        if problem:
            return problem
        payload = {"draft_ref": draft_ref, "budget": budget, "channel": channel, "ad_set_id": target["id"],
                   "ad_workspace_id": binding["ad_workspace_id"], "ad_account_id": binding["ad_account_id"]}
        if not self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None,
                                   revision=prior["revision"] + 1 if prior else 1):
            return self._failed(command, at, "unavailable", "The launch could not be recorded before sending, so nothing was sent.",
                                "Check the store and try again.")
        kind, answer = _call(transport.launch, payload)
        if kind == "unavailable":
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "rejected", None)
            return self._failed(command, at, "unavailable", "PLAi's connection is not available to launch the ad; nothing was sent.",
                                "Check the proven PLAi connection and try again.")
        if kind == "refused":
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "rejected", None)
            return self._failed(command, at, "provider_refused", "PLAi refused the launch; nothing is running.",
                                "Read what PLAi says before trying again.")
        if kind == "no_answer" or answer is None or (
                isinstance(answer, dict) and answer.get("state") in ("timeout", "no_answer", "unknown")):
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None)
            return self._unknown(command, at, "PLAi did not answer the launch; the ad may or may not be running.",
                                 "Read the campaign in PLAi before sending anything again; never launch it twice.")
        if not isinstance(answer, dict) or answer.get("state") == "refused" or answer.get("refused") is True:
            if isinstance(answer, dict) and answer.get("refused") is True:
                self._record_launch(command, at, draft_ref, channel, target["id"], budget, "rejected", None)
                return self._failed(command, at, "provider_refused", "PLAi refused the launch; nothing is running.",
                                    "Read what PLAi says before trying again.")
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None)
            return self._unknown(command, at, "PLAi's launch answer was not readable; the ad may or may not be running.",
                                 "Read the campaign in PLAi before sending anything again; never launch it twice.")
        status, provider_ref = answer.get("platform_status"), answer.get("provider_ref")
        if status not in LAUNCH_STATUSES:
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None)
            return self._unknown(command, at, "PLAi's launch status was not one it may report; the ad may or may not be running.",
                                 "Read the campaign in PLAi before sending anything again; never launch it twice.")
        if status == "rejected":
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "rejected", None)
            return self._failed(command, at, "provider_refused", "PLAi rejected the launch; nothing is running.",
                                "Read what PLAi says and repair the ad before drafting it again.")
        if status == "unknown":
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None)
            return self._unknown(command, at, "PLAi reported the launch status as unknown; read it before anything else.",
                                 "Read the campaign in PLAi and reconcile the delivery; never send this launch again.")
        if not _is_id(provider_ref):
            self._record_launch(command, at, draft_ref, channel, target["id"], budget, "unknown", None)
            return self._unknown(command, at, "PLAi's launch answer carried no usable reference; the ad may or may not be running.",
                                 "Read the campaign in PLAi before sending anything again; never launch it twice.")
        if not self._record_launch(command, at, draft_ref, channel, target["id"], budget, status, provider_ref):
            return self._unknown(command, at, "The launch was sent and PLAi answered, but the answer could not be recorded.",
                                 "Read the campaign in PLAi to reconcile; do not send this launch again.")
        return records.result_for(
            command, "done",
            f"PLAi accepted the launch: status {status}. Delivery is read separately; in review does not mean running.",
            at, details={"platform_status": status, "provider_ref": provider_ref}, object_refs=[object_ref])

    # -- ads.read_delivery ---------------------------------------------------------------------------------
    def _launch_read(self, command, channel):
        """The one launch this read is about: the ad set the target names, else the campaign's only launch there."""
        launches = [record for record in self.store.find(command["client_id"], LAUNCH_KIND, run_id=command["run_id"])
                    if record["body"].get("channel") == channel and record["body"].get("platform_status") != "rejected"]
        named = [record for record in launches if record["body"].get("ad_set_id") == command["target"].get("id")]
        found = named or launches
        return found[0] if len(found) == 1 else None

    def _read_delivery(self, command, at):
        inputs = command["inputs"]
        channel, period = inputs["channel"], inputs["period"]
        binding, problem = self._binding(command, at, channel)
        if problem:
            return problem
        object_refs = [dict(command["target"])]
        transport = self._chosen(DELIVERY_ACTION)
        if transport is None:
            reading = records.check_shape("source_reading", {"read_at": at, "total": None, "spend": None, "ids": [],
                                                             "given_by_owner": False})
            return records.result_for(
                command, "done",
                "PLAi is not proven for ads.read_delivery here, so nothing was read: the platform status is unknown and counts are not counted.",
                at, details={"platform_status": "unknown", "reading": reading}, object_refs=object_refs)
        problem = self._workspace(command, at, transport, binding)
        if problem:
            return problem
        problem = self._screen_problem(command, at, transport, "read_delivery")
        if problem:
            return problem
        payload = {"channel": channel, "period": period, "ad_workspace_id": binding["ad_workspace_id"],
                   "ad_account_id": binding["ad_account_id"]}
        launch = self._launch_read(command, channel)
        if launch:
            payload["ad_set_id"] = launch["body"]["ad_set_id"]
        kind, answer = _call(transport.read_delivery, payload)
        if kind == "unavailable":
            return self._failed(command, at, "unavailable", "PLAi's connection is not available to read delivery; nothing was read.",
                                "Check the proven PLAi connection and try again.")
        if kind == "refused":
            return self._failed(command, at, "provider_refused", "PLAi refused to read the delivery numbers; nothing was read.",
                                "Read what PLAi says before trying again.")
        if kind == "no_answer" or answer is None or (
                isinstance(answer, dict) and answer.get("state") in ("timeout", "no_answer", "unknown")):
            return self._unknown(command, at, "PLAi did not answer the delivery read; read it again before counting anything.",
                                 "Read the ad platform again; nothing was counted.")
        if not isinstance(answer, dict) or answer.get("state") == "refused" or answer.get("refused") is True:
            if isinstance(answer, dict) and answer.get("refused") is True:
                return self._failed(command, at, "provider_refused", "PLAi refused to read the delivery numbers; nothing was read.",
                                    "Read what PLAi says before trying again.")
            return self._failed(command, at, "check_failed", "PLAi's delivery answer was not readable; nothing was counted.",
                                "Read the ad platform by hand and try again.")
        status, reading = answer.get("platform_status"), answer.get("reading")
        if status not in DELIVERY_STATUSES:
            return self._failed(command, at, "check_failed", "PLAi reported a delivery status it may not report; nothing was counted.",
                                "Read the ad platform by hand and try again.")
        try:
            checked = records.check_shape("source_reading", reading)
        except records.ContractError:
            return self._failed(command, at, "check_failed", "PLAi's delivery reading is not a readable reading; nothing was counted.",
                                "Read the ad platform by hand and try again.")
        checked = dict(checked)
        checked["given_by_owner"] = False  # this reading came from PLAi, never from the owner
        kept = ""
        if launch and status != "unknown":
            # Beside platform_status, never over it: a launch reads that one to know whether it was already sent.
            body = {**launch["body"], "delivery_status": status, "delivery_read_at": checked["read_at"]}
            try:
                self.store.put(LAUNCH_KIND, self._stored_record(command, LAUNCH_KIND, launch["record_id"], body, at,
                                                                launch["revision"] + 1))
            except (Refusal, records.ContractError):
                kept = " The status could not be stored, so the Ads screen still shows the earlier one."
        return records.result_for(
            command, "done", f"Read what PLAi reports for {channel}: {status}. Counts are what the platform said.{kept}",
            at, details={"platform_status": status, "reading": checked}, object_refs=object_refs)
