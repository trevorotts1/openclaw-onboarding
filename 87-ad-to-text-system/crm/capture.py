"""Make the setup records for one saved campaign, show the owner a plain page, save on approval.

The CRM is only read. Nothing is saved after a failed read. crm.registry.assemble
is the only writer of records, and nothing here sends, publishes or grants anything.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import urlencode

from isolation import private
from owner_binding import verify_host
from provision import identity as account_identity, read

from . import registry, templates
from .activation import check_actions
from .ats_bridge import expected_ats_trigger
from .ats_contract import _engine
from .highlevel import HighLevel, ProviderRejected, native_id
from .journal import InstallationBlocked, digest, write_json
from .managed import APP_ORIGINS, ManagedClient
from .plan import (EXTERNAL_RESPONDERS, FOLDER, GOALS, https, identity, install_plan, is_external,
                   responder_scope)
from .principal_binding import from_reviewed
from .provider import validate_working_hours
from .routes import guard_contract, supported_routes
from .skill44 import compile_draft, load_engine, read_reference
from .workflow_folder import directory, request_fields, reviewed_operator

SAMPLE = "ZHC Ad to Text sample"
SESSION_FIELDS = ("principalBinding", "reference", "workflowFolderName", "workflowFolderId",
                  "folderEvidenceRef")
# When the assistant stops and what it says last, in one place. The activation check accepts only
# crm.plan's STOP_TRIGGER and CLOSING_MESSAGE; a test compares these with them once they exist.
STOP = {"stopBotTriggerCondition": "The customer refuses, asks to stop or not be texted, says wrong number or wrong "
                                   "person, or writes anything that is not clearly a normal reply about the offer. "
                                   "If unsure, stop and say nothing.",
        "stopBotExamples": ["stop", "not interested", "please stop texting me", "leave me alone", "wrong number",
                            "take me off this list", "opt me out"],
        "finalMessage": "Got it. I'll stop replying here."}
NO_PIN = ("'guardCredentialSha256' in the answers file: the 64-character SHA-256 fingerprint of the saved "
          "credential on the reply safety check (authorization.data.token on the saved guard step). It comes "
          "from live test LT1, step 8. Never put the password itself there.")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# The shipped guard sends {{contact.id}}, which Skill 44 counts as a custom field. Every
# contact has it, so there is nothing to create.
BUILT_IN_FIELDS = {"id"}
NAMES = {
    "appOrigin": "CRM web address", "locationName": "CRM account name",
    "target": "page address, owners or goal", "routes": "CRM permission or installation",
    "guard": "the reply safety check", "seo": "page search title, description or keywords",
    "calendar": "calendar or booking rules", "agentActionCapture": "what the assistant says or may do",
    "workflowCapture": "the workflow steps", "skill44": "workflow settings",
}


def require(condition, message):
    if not condition:
        raise InstallationBlocked(message)


# ---- reading ---------------------------------------------------------------

class ReadOnlyHighLevel(HighLevel):
    """Every HighLevel call, including its write helpers, passes through request()."""

    def request(self, method, path, **options):
        require(method == "GET", "This tool only reads the CRM")
        return super().request(method, path, **options)


class _ReadTransport:
    """The managed transport with everything but GET refused."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        setattr(self._inner, name, value)

    def request(self, method, path, body=None):
        require(method == "GET", "This tool only reads the CRM")
        return self._inner.request(method, path)


class _ReadOperator:
    """The only two managed reads this tool needs."""

    def __init__(self, operator):
        self.transport = _ReadTransport(operator.transport)
        self.get_workflow = operator.get_workflow


def _unread(what, status="unknown"):
    return InstallationBlocked(f"Could not read {what} from the CRM (status {status}). Nothing was saved.")


def _get(api, what, path, field, kind=list, **query):
    try:
        reply = api.request("GET", path, query=query or None)
    except ProviderRejected as exc:
        raise _unread(what, exc.status) from None
    except InstallationBlocked:
        raise _unread(what) from None
    if not isinstance(reply.get(field), kind):
        raise _unread(what, "unexpected reply")
    return reply[field]


def job_from_board(board, profile):
    """The saved campaign as a dry job. The Command Center database is opened read-only."""
    try:
        _, account = account_identity(profile)
    except (KeyError, TypeError, ValueError):
        raise InstallationBlocked("The saved installation profile is incomplete.") from None
    try:
        with closing(sqlite3.connect(Path(board).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.execute("PRAGMA query_only=ON")
            rows = db.execute("SELECT id, prefix, revision, answers FROM ats_campaign "
                              "WHERE company=? AND workspace=? AND location=?",
                              (account["companyId"], account["workspaceId"], account["locationId"])).fetchall()
        require(len(rows) == 1, "No single saved campaign on this board.")
        campaign, prefix, revision, raw = rows[0]
        answers = json.loads(raw)
    except (sqlite3.Error, ValueError, TypeError):
        raise InstallationBlocked("The saved campaign cannot be read from this board.") from None
    job = {key: profile[key] for key in ("installationId", "permissionRevision", "pilotOnly", "publicBase",
                                         "commandOrigin", "tenantId", "companyId", "workspaceId", "locationId",
                                         "companyName")}
    job.update(campaignId=campaign, revision=revision, prefix=prefix, goal=answers.get("goal"),
               number=answers.get("line"), answers=answers, visitScope="record-producer", runId="record-producer",
               # A dry job only: the real approvals are asked for by the build.
               approvals={"plan": True, "nativeTranslation": True, "crmWrites": True, "publish": True})
    if answers.get("reentry") == "pilot-every-message" and profile.get("pilotEveryMessage") is True:
        job["pilotEveryMessage"] = True
    if profile.get("conversationResponder") in EXTERNAL_RESPONDERS:
        from .responder import load_installation_binding
        state = os.environ.get("AD_TO_TEXT_CRM_STATE_DIR", "")
        require(state, "The verified responder setting is not available on this computer.")
        record = load_installation_binding(state, responder_scope(job))
        job.update(conversationResponder=record.get("conversationResponder"), responderDigest=digest(record))
        job["approvals"]["nativeTranslation"] = False
    return job


def _workflow_needs(plan):
    """Names the workflow and its playbook point at, by kind."""
    spec_path = Path(__file__).resolve().parents[2] / "44-convert-and-flow-operator/tools/validate_graph.py"
    require(spec_path.is_file(), "The installed Skill 44 graph validator is unavailable")
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("ats_capture_graph", spec_path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    needs = module.dependencies({"nodes": templates.workflow(plan)["nodes"],
                                 "guard": guard_contract(plan, _guard(plan, "label"))})
    fields = plan["goalFields"]
    if plan["goal"] == "qualify":
        needs["custom_fields"].append(fields["crmField"])
        needs["pipelines"].append(fields["stage"])
    return {kind: sorted(set(names)) for kind, names in needs.items() if names}


def _names(rows, keys=("name", "id", "fieldKey")):
    found = set()
    for row in rows:
        for key in keys:
            if isinstance(row.get(key), str):
                found.add(row[key])
                found.add(row[key].removeprefix("contact."))
    return found


def _live(rows, loc):
    """A deleted row, or one from another account, does not count."""
    return [row for row in rows if isinstance(row, dict) and row.get("locationId", loc) == loc
            and not row.get("deleted")]


def crm_facts(api, plan, missing):
    """Everything only the CRM knows. GET only. Items the CRM does not have are added to missing."""
    loc = api.location
    location = _get(api, "the account", f"/locations/{loc}", "location", dict)
    facts = {"locationName": location.get("name"), "companyId": location.get("companyId"),
             "timeZone": location.get("timezone")}
    if location.get("id") != loc or not all(isinstance(facts[k], str) and facts[k]
                                            for k in ("locationName", "companyId")):
        raise _unread("the account", "unexpected reply")
    if plan["goal"] == "book":
        calendar_id = plan["goalFields"].get("calendarId")
        require(calendar_id and plan["goalFields"].get("bookingLink"),
                "The campaign needs a CRM calendar and its booking link. Add both, then run again.")
        calendar = _get(api, "the calendar", f"/calendars/{native_id(calendar_id)}", "calendar", dict)
        require(calendar.get("id") == calendar_id and calendar.get("locationId") == loc
                and calendar.get("isActive") is True and calendar.get("widgetSlug")
                and type(calendar.get("slotDuration")) is int,
                "The campaign's calendar is not active or complete in the CRM.")
        require(not calendar.get("deleted"), "The campaign's calendar is deleted in the CRM. "
                "Pick a current one, then run again.")
        require(calendar["slotDuration"] >= 1, "The calendar's appointment length (slotDuration) must be "
                "above zero. Fix it in the CRM, then run again.")
        zone = plan["goalFields"]["timeZone"]
        other = [str(calendar[k]) for k in ("timezone", "timeZone") if k in calendar and calendar[k] != zone]
        require(not other, f"The calendar's time zone ({', '.join(other)}) differs from the campaign's "
                f"({zone}). Fix it in the CRM, then run again.")
        link = plan["goalFields"]["bookingLink"]
        require(https(link).path.rstrip("/") == "/widget/bookings/" + calendar["widgetSlug"],
                "The booking link does not belong to the campaign's calendar.")
        require(facts["timeZone"] == plan["goalFields"]["timeZone"],
                f"The CRM account time zone ({facts['timeZone']}) differs from the campaign's "
                f"({plan['goalFields']['timeZone']}).")
        facts["calendar"] = calendar
    if is_external(plan):
        return facts
    needs = _workflow_needs(plan)
    sources = {
        "tags": ("tags", f"/locations/{loc}/tags", "tags", {}),
        "custom_fields": ("custom fields", f"/locations/{loc}/customFields", "customFields", {}),
        "custom_values": ("custom values", f"/locations/{loc}/customValues", "customValues", {}),
        "pipelines": ("pipelines", "/opportunities/pipelines", "pipelines", {"locationId": loc}),
    }
    labels = {"tags": "tag", "custom_fields": "field", "custom_values": "custom value", "pipelines": "stage"}
    for kind, names in needs.items():
        require(kind in sources, "The workflow points at something this tool cannot check.")
        wanted = [n for n in names if not (kind == "custom_fields" and n in BUILT_IN_FIELDS)]
        if not wanted:
            continue
        what, path, field, query = sources[kind]
        rows = _live(_get(api, what, path, field, **query), loc)
        if kind == "pipelines":  # only a stage counts, never a pipeline's own name
            rows = _live([s for row in rows for s in row.get("stages") or []], loc)
        found = _names(rows, ("name",)) if kind == "tags" else _names(rows)
        missing += [f'The workflow needs {labels[kind]} "{name}". Create it in the CRM, then run again.'
                    for name in wanted if name not in found]
        if kind == "custom_fields" and plan["goal"] == "qualify":
            wanted_field = plan["goalFields"]["crmField"]
            matches = [r for r in rows if wanted_field in _names([r])]
            require(len(matches) <= 1, f'More than one CRM field matches "{wanted_field}".')
            facts["qualifyFieldId"] = native_id(matches[0].get("id")) if matches else "not-given"
    facts["needs"] = needs
    return facts


# ---- building --------------------------------------------------------------

def _answer(answers, key, message, missing):
    if answers.get(key) in (None, ""):
        missing.append(f"Answer '{key}' in the answers file: {message}")
    return answers.get(key)


def _confirmed(answers, key, message, missing):
    if answers.get(key) is not True:
        missing.append(f"Answer '{key}' with true in the answers file only if this is so: {message}")


def _guard(plan, connection):
    return {**templates.guard(plan), "connectionRef": connection, "competingResponder": False,
            "evidenceRef": "owner-answers:noOtherAutoReplies"}


def _clock(text):
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", text if isinstance(text, str) else "")
    require(match, "Working hours use 24-hour times such as 09:00.")
    return int(match[1]), int(match[2])


def working_hours(answer):
    """'always', or {"mon": ["09:00", "17:00"], ...} with closed days left out."""
    if isinstance(answer, str) and " ".join(answer.split()).lower() in (
            "24/7", "24 hours", "24 hours a day", "00:00 to 24:00"):
        answer = "always"
    require(answer == "always" or (isinstance(answer, dict) and answer and set(answer) <= set(DAYS)
                                   and all(isinstance(v, list) and len(v) == 2 for v in answer.values())),
            "Answer 'workingHours' with \"always\" or days such as {\"mon\": [\"09:00\", \"17:00\"]}.")
    schedule = {}
    for day in DAYS:
        slots = []
        if answer != "always" and day in answer:
            (start_hour, start_minute), (end_hour, end_minute) = map(_clock, answer[day])
            require((start_hour, start_minute) < (end_hour, end_minute), "Working hours must end after they start.")
            slots = [{"startHour": start_hour, "startMinute": start_minute,
                      "endHour": end_hour, "endMinute": end_minute}]
        schedule[day] = {"enabled": bool(slots), "slots": slots}
    return validate_working_hours({
        "enabled": answer != "always", "channels": ["SMS"], "timezoneMode": "business", "schedule": schedule,
        "continueConversations": {"enabled": False, "inactivityTimeout": {"value": 15, "unit": "minutes"}},
        "offHoursAutoReply": {"enabled": False, "message": ""},
        "followUp": {"enabled": False, "message": "Follow-up is off."},
    })


def _actions(plan, facts, answers, missing):
    """Payloads follow the CRM's published Conversation AI action fields."""
    handoff = {
        "enabled": True, "handoverType": "custom",
        "triggerCondition": "The customer asks for a person, complains, or needs an answer that is not approved.",
        # The first entry is the campaign's named owner: asking for them hands over.
        "examples": [plan["owner"], "Can I talk to a person?"],
        "createTask": True, "reactivateEnabled": False,
        "finalMessage": "I am passing you to a team member who will reply here.",
    }
    # The campaign owner takes over. Their CRM user ID only adds the assignment.
    if answers.get("ownerUserId"):
        handoff["assignToUserId"] = native_id(answers["ownerUserId"])
    stop = {"enabled": True, "stopBotDetectionType": "Custom", "reactivateEnabled": False, **STOP}
    actions = [{"name": "ZHC ATS Stop", "type": "stopBot", "details": stop},
               {"name": "ZHC ATS Handoff", "type": "humanHandOver", "details": handoff}]
    extra = {"ownerPath": ["examples", 0]}
    fields = plan["goalFields"]
    if plan["goal"] == "book":
        actions.append({"name": "ZHC ATS Booking", "type": "appointmentBooking", "details": {
            "calendarId": fields["calendarId"], "onlySendLink": False, "triggerWorkflow": False,
            "sleepAfterBooking": False, "transferBot": False, "rescheduleEnabled": False,
            "cancelEnabled": False}})
        extra.update(calendarId=fields["calendarId"], calendarPath=["calendarId"])
    elif plan["goal"] == "qualify":
        by_id = facts["qualifyFieldId"] == fields["crmField"]
        actions.append({"name": "ZHC ATS Record answer", "type": "updateContactField", "details": {
            "contactFieldId": facts["qualifyFieldId"],
            "description": fields["question"] if by_id else fields["crmField"],
            "contactUpdateExamples": [fields["qualifyingAnswer"]]}})
        extra["fieldPath"] = ["contactFieldId" if by_id else "description"]
    elif plan["goal"] == "close":
        workflow = native_id(_answer(answers, "outcomeWorkflowId", "the CRM workflow that records the payment.",
                                     missing) or "not-given")
        _confirmed(answers, "outcomeWorkflowSendsNothing", "that workflow sends no messages.", missing)
        actions.append({"name": "ZHC ATS Payment", "type": "triggerWorkflow", "details": {
            "workflowIds": [workflow], "triggerCondition": "The customer is ready to pay."}})
        extra.update(outcomeWorkflowId=workflow, workflowPath=["workflowIds", 0], silentOutcome=True)
    return actions, extra


def _playbook(plan, scope):
    identifier = "ats-" + digest(scope)[:12]
    text = ("# Ad to Text conversation\n\ndeclares\ntools-used: escalate_to_human\n"
            + ("fields-used: " + plan["goalFields"]["crmField"] + "\n" if plan["goal"] == "qualify" else "")
            + "\n### Phase 1 - Conversation\ntools: escalate_to_human\n\n## Approved instructions\n\n"
            + plan["prompt"] + "\n")
    return {"scope": scope, "id": identifier, "ref": f"conversation-workflows/{identifier}.md",
            "content": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "evidenceRef": "campaign-plan:" + digest(plan["prompt"])[:12]}


def _cut(text, limit):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit + 1].rsplit(" ", 1)[0][:limit].rstrip(" ,;:.")


def _seo(plan, job, answers):
    offer = " ".join(plan["offer"].split())
    words = re.findall(r"[\w']+", offer)
    given = answers.get("seoKeywords")
    keywords = given or [plan["founder"], "text me", offer if len(words) <= 6 else " ".join(words[:3])]
    require(isinstance(keywords, list) and all(isinstance(k, str) and k.strip() for k in keywords)
            and len({k.strip().casefold() for k in keywords}) >= 3,
            "Answer 'seoKeywords' with three different phrases that appear on the page.")
    facts = " ".join(job["answers"]["facts"].split())
    return {"title": _cut(offer, 70), "description": _cut(facts, 155), "keywords": keywords,
            "author": plan["founder"], "canonical": plan["url"], "canonical_host": https(plan["url"]).hostname,
            "page_copy": f"{offer}. {facts}", "author_source": "campaign founder answer",
            "keyword_source": ("phrases the owner supplied; not checked against the page and not researched" if given
                               else "words from the approved campaign wording; no keyword research was done")}


def build(job, plan, facts, answers, missing):
    """Every record except the folder, sample and page ones. Reads and writes nothing.

    Unanswered items are added to missing. The records are then only good for the summary."""
    scope = identity(plan)
    origin = answers.get("appOrigin")
    if origin not in APP_ORIGINS:
        missing.append("Answer 'appOrigin' in the answers file with the CRM web address you sign in to, one of: "
                       + ", ".join(sorted(APP_ORIGINS)))
        origin = "not given yet"
    _confirmed(answers, "noOtherAutoReplies",
               "no other bot, phone tool or outside service auto-replies on this number.", missing)
    _confirmed(answers, "onlyRoute", "no other workflow answers messages that start with the code word.", missing)
    require(job.get("answers", {}).get("facts"), "The campaign has no approved facts.")
    external = is_external(plan)
    connection = answers.get("connectionRef") or "skill44-managed"  # a label, not a CRM value
    guard = _guard(plan, connection)
    # The saved value it fingerprints may be the password itself: only the digest comes in here.
    if not external:
        pin = answers.get("guardCredentialSha256")
        if isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin):
            guard["credentialSha256"] = pin
        else:
            missing.append(NO_PIN)
    proof = {"scope": scope, "line": plan["number"], "prefix": plan["prefix"], "formIds": [],
             "guardDominatesAssignment": True, "soleRoute": True,
             "captureEvidenceRef": "owner-answers:onlyRoute"}
    records = {
        "appOrigin": origin,
        "locationName": facts["locationName"],
        "target": {
            "providerCompanyId": facts["companyId"], "url": plan["url"], "owner": plan["owner"],
            "backupOwner": plan["backupOwner"], "goal": plan["goal"],
            "goalFieldsDigest": digest(plan["goalFields"]), "goalEvidenceRef": "campaign-plan",
            "knowledgeBaseIds": [], "guidanceNeedsNativeAction": False},
        "routes": templates.routes(scope, plan["permissionRevision"], plan["installationId"], connection),
        "guard": guard,
        "seo": _seo(plan, job, answers),
        "workflowCapture": templates.workflow(plan),
        "skill44": proof,
    }
    if plan["goal"] == "book":
        for key, message in (("calendarRequiredFieldsKnown", "you know which customer details booking needs."),
                             ("calendarDepositRulesKnown", "you know whether booking needs a deposit."),
                             ("calendarStaffRoutingKnown", "you know which staff receive the booking.")):
            _confirmed(answers, key, message, missing)
        calendar = facts["calendar"]
        records["calendar"] = {
            "id": calendar["id"], "widgetSlug": calendar["widgetSlug"], "slotDuration": calendar["slotDuration"],
            "url": plan["goalFields"]["bookingLink"], "requiredFieldsKnown": True, "depositRulesKnown": True,
            "staffRoutingKnown": True}
    if external:
        return records
    playbook = _playbook(plan, scope)
    engine = _engine()
    parsed = engine.parse_playbook(playbook["content"])
    require(not engine.validate_playbook(parsed), "The campaign wording cannot be turned into a valid playbook.")
    contract = engine.write_build_contract(parsed, playbook["id"], playbook["ref"],
                                           ats_trigger=expected_ats_trigger(plan))
    manifest = dict(facts["needs"])
    for name in (f["name"] for f in contract["fields"]):
        manifest["custom_fields"] = sorted({*manifest.get("custom_fields", []), name})
    proof.update(reviewedPlaybook=playbook, dependencyManifest=manifest)
    actions, extra = _actions(plan, facts, answers, missing)
    hours = _answer(answers, "workingHours", "when it may reply.", missing)
    records["agentActionCapture"] = {
        "schema": "ats.ghl.actions-capture.v1", "scope": scope, "locationId": plan["locationId"],
        "revision": plan["revision"], "goal": plan["goal"], "knowledgeVersion": plan["knowledgeVersion"],
        "promptDigest": digest(plan["prompt"]),
        "translationReceipt": digest([plan["prompt"], actions]),
        "playbookRef": playbook["ref"], "playbookSha256": playbook["sha256"],
        "buildPromptRef": "campaign-plan-prompt:" + digest(plan["prompt"])[:12],
        "actions": actions, "workingHours": working_hours(hours or "always"),
        "actionBindings": {
            "payloadDigest": digest(actions), "owner": plan["owner"], "backupOwner": plan["backupOwner"],
            "goalFieldsDigest": digest(plan["goalFields"]), "evidenceRef": "campaign-plan:owner", **extra},
    }
    # The build runs this same check, so a record it would reject is never shown for approval.
    client = ManagedClient.__new__(ManagedClient)
    client.scope, client.location, client.profile = scope, plan["locationId"], records
    check_actions(client, plan, {"calendar": records.get("calendar"), "guidanceNeedsNativeAction": False})
    if not hours:
        records["agentActionCapture"]["workingHours"] = None  # shown as not given, never saved
    return records


def summary(records, plan, profile, value_digest=None):
    """The one page the owner reads."""
    lines = ["Please check what will be saved.", "",
             f"Business: {profile['companyName']}",
             f"CRM account: {records['locationName']} ({records['appOrigin']})",
             f"Page address: {plan['url']}",
             f"Text number: {plan['number']}    Code word: {plan['prefix'].rstrip('-')}",
             f"Goal: {GOALS[plan['goal']]}"]
    if plan["goal"] == "book":
        lines.append(f"Calendar: {plan['goalFields']['bookingLink']} ({plan['goalFields']['timeZone']})")
    if plan["goal"] == "qualify":
        lines.append(f"Question: {plan['goalFields']['question']}  Saved in: {plan['goalFields']['crmField']}")
    capture = records.get("agentActionCapture")
    if capture:
        lines += ["", "What the texting assistant is told, word for word:"]
        lines += ["  " + line for line in plan["prompt"].splitlines()]
        lines += ["", "What the assistant may do:"]
        for action in capture["actions"]:
            details = action["details"]
            what = {"stopBot": f"Stop when this happens: {details.get('stopBotTriggerCondition')}",
                    "humanHandOver": f"Hand over to {plan['owner']} when asked for a person, on a complaint "
                                     "or an unknown answer, and make a task.",
                    "appointmentBooking": "Book a time on the calendar above.",
                    "updateContactField": "Save the customer's answer on their CRM contact.",
                    "triggerWorkflow": "Start your payment-recording workflow "
                                       f"{', '.join(details.get('workflowIds', []))}."}[action["type"]]
            lines.append("  - " + what)
            if details.get("finalMessage"):
                lines.append(f"    Last message it sends: \"{details['finalMessage']}\"")
        user = next(a["details"].get("assignToUserId") for a in capture["actions"] if a["type"] == "humanHandOver")
        lines.append(f"  The conversation is assigned to CRM user {user}." if user else
                     "  The conversation is not assigned to a CRM user; a task is made instead.")
        hours = capture["workingHours"]
        open_days = [f"{day} {s['startHour']:02.0f}:{s['startMinute']:02.0f}-{s['endHour']:02.0f}:{s['endMinute']:02.0f}"
                     for day, row in (hours or {}).get("schedule", {}).items() for s in row["slots"]]
        lines.append(f"Backup owner on record: {plan['backupOwner']}")
        lines.append("Working hours: " + ("not given yet" if not hours else
                                          ", ".join(open_days) if hours["enabled"] else "any time"))
        lines.append("Follow-up messages: off")
        lines.append(f"Tag added to a texting contact: ats-priority-{plan['prefix'].rstrip('-').lower()}")
    else:
        lines += ["", f"Replies are handled by your own assistant ({plan['conversationResponder']}).",
                  f"A person takes over: {plan['owner']} (backup {plan['backupOwner']})."]
    seo = records["seo"]
    lines += ["", f"Page search title: {seo['title']}", f"Page search description: {seo['description']}",
              "Page keywords (" + ("the ones you supplied, not checked against the page"
                                   if seo["keyword_source"].startswith("phrases the owner")
                                   else "from your campaign wording, not researched") + "): " + ", ".join(seo["keywords"]),
              "", "This prepares one draft workflow" + (" and one assistant" if capture else "")
              + ". By itself it sends nothing and publishes nothing.",
              f"Attaching the domain makes the saved page reachable at its address: {plan['url']}",
              "", "By approving you also confirm:",
              f"  - Nothing else auto-replies on {plan['number']}.",
              f"  - No other workflow answers messages that start with {plan['prefix'].rstrip('-')}."]
    if plan["goal"] == "book":
        lines.append("  - You know the details booking needs, any deposit rule, and which staff get it.")
    if value_digest:
        lines += ["", f"Approve with: --approve {value_digest[:12]}"]
    return "\n".join(lines)


# ---- signed-in reads -------------------------------------------------------

def _sample_workflow(operator, paths, loc):
    matches, offset, total = [], 0, 1
    while offset < total:
        query = urlencode(dict(type="workflow", limit=100, offset=offset, sortBy="name", sortOrder="asc",
                               includeCustomObjects="true", includeObjectiveBuilder="true"))
        page = operator.transport.request("GET", paths.folder(loc) + "/list?" + query)
        if (not isinstance(page, dict) or page.get("_error") or not isinstance(page.get("rows"), list)
                or type(page.get("count")) is not int or not 0 <= page["count"] <= 10000
                or (not page["rows"] and offset < page["count"])):
            raise _unread("the workflow list")
        total = page["count"]
        matches += [row.get("id") for row in page["rows"] if isinstance(row, dict) and row.get("name") == SAMPLE
                    and row.get("locationId") == loc and row.get("deleted") is False]
        offset += len(page["rows"])
    require(matches, f'Make one switched-off workflow named "{SAMPLE}": a Customer Replied trigger on SMS '
                     "whose message contains one word, then one step, Update Conversation AI Bot and Status, "
                     "set to Active. Then run again with --session.")
    require(len(matches) == 1, f'More than one workflow is named "{SAMPLE}". Keep one, then run again.')
    return native_id(matches[0])


@contextmanager
def _environment(**updates):
    saved = {key: os.environ.get(key) for key in updates}
    try:
        os.environ.update(updates)
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def session(registry_dir, registration, profile, plan, records):
    """The reads that need the signed-in CRM session: the folder and the sample workflow."""
    scope, loc = identity(plan), plan["locationId"]
    company = records["target"]["providerCompanyId"]
    try:
        verify_host(registration / "command-center.env", profile)
        _, account = account_identity(profile)
        if profile["pilotOnly"]:
            config = read(registration / "provision-fields.json")
            binding = from_reviewed(private(config["ownerEvidenceDir"], True), private(config["pilotBoardDir"], True))
        else:
            binding = registry.approved_session_binding(registry_dir, scope, plan["permissionRevision"])
    except (OSError, KeyError, TypeError, ValueError, InstallationBlocked):
        raise InstallationBlocked(
            "The sitting approval is missing or out of date. " +
            ("Make the pilot grant, then run again." if profile["pilotOnly"] else
             "Get the session approval (python3 -m crm.session_request), then run again.")) from None
    adapter, paths, *_ = load_engine()
    operator = adapter.InternalAdapter(loc)
    with _environment(AD_TO_TEXT_CRM_CAPTURE_REGISTRY=str(registry_dir)), \
            reviewed_operator(registration, profile, account, company, operator.transport):
        reads = _ReadOperator(operator)
        folder_scope = dict(account, providerCompanyId=company, locationName=records["locationName"],
                            ownerSubject=profile["ownerSubject"])
        try:
            folder = directory(reads, paths, folder_scope)
        except InstallationBlocked:
            raise _unread("the workflow folder") from None
        require(folder, f'The Automations folder "{FOLDER}" does not exist yet. Ask for it with '
                        f"python3 -m crm.workflow_folder {registration} (it needs the owner's approval): "
                        + json.dumps(request_fields(folder_scope)))
        sample = _sample_workflow(reads, paths, loc)
        client = ManagedClient.__new__(ManagedClient)
        client.scope, client.location, client.location_name = scope, loc, records["locationName"]
        client.api = ReadOnlyHighLevel(loc)
        client.routes = records["routes"]
        client.profile = {"permissionRevision": plan["permissionRevision"], "target": records["target"],
                          "skill44": {"principalBinding": binding}}
        try:
            reference = read_reference(client, sample, operator=reads)
        except InstallationBlocked as exc:
            raise InstallationBlocked(f'Could not use "{SAMPLE}" ({exc}). Nothing was saved.') from None
    return {"principalBinding": binding, "reference": reference, "workflowFolderName": FOLDER,
            "workflowFolderId": folder, "folderEvidenceRef": "sha256:" + digest([scope, folder, FOLDER])}


# ---- saving ----------------------------------------------------------------

def _approval_path(registry_dir, scope, permission):
    record = registry._record_path(registry_dir, scope, permission)
    return record.with_name(record.stem + ".approval.json")


def _carried(before, now):
    """Signed-in reads kept from an earlier run, or why they are too old to use."""
    kept = {k: before["value"][k] for k in SESSION_FIELDS if k in before["value"]} if before else {}
    if not kept:
        return {}, None
    if not registry._fresh(before["observedAt"], now):
        return {}, ("The workflow folder and sample workflow were last read more than 24 hours ago. "
                    "Run again with --session to read them again.")
    if (kept.get("principalBinding") or {}).get("expiresAt", 0) <= now:
        return {}, ("The signed-in approval has expired (it lasts 30 minutes). Get a new one, then run again "
                    "with --session to read the workflow folder and sample workflow again.")
    return kept, None


def store(registry_dir, scope, permission, records, answers, session_fields=None, now=None):
    """Save through the registry's one writer, then remember what the owner approved.

    now is when this run's reads began. Returns why earlier signed-in reads were dropped, if they were."""
    now = time.time() if now is None else now
    path = registry._record_path(registry_dir, scope, permission)
    old = registry._record(path, scope, permission, create=True)["entries"]
    value_digest = digest(records)
    approval = "owner-approval:" + value_digest[:12]
    approval_path = _approval_path(registry_dir, scope, permission)
    earlier = registry.private_read(approval_path) if approval_path.exists() else {}
    stale = None
    observations = []
    for section, value in records.items():
        before = old.get(registry._key(section, None, None))
        entry = {"section": section, "value": value, "approved": True, "observedAt": now,
                 "approvalRef": approval, "evidenceRef": "record-producer:" + section}
        if section == "target":
            entry["value"] = dict(value, setupApprovalRef=approval)
        if section == "skill44":
            kept = {}
            if session_fields is None:
                kept, stale = _carried(before, now)
                if kept:
                    entry["observedAt"] = before["observedAt"]  # no new read, so no new time
            entry["value"] = {**value, **kept, **(session_fields or {})}
            binding = entry["value"].get("principalBinding") or {}
            # A client session approval pins this entry's time and reference; keep them.
            if before and binding.get("schema") == "ats.skill44.session-binding.v1":
                entry.update({k: before[k] for k in ("observedAt", "approvalRef", "evidenceRef")})
        if before and before["value"] != entry["value"]:
            entry["replacesDigest"] = digest(before["value"])
        observations.append(entry)
    registry.assemble(registry_dir, {"schema": registry.PATCH, "scope": scope, "permissionRevision": permission,
                                     "observations": observations}, now=now)
    same = earlier.get("digest") == value_digest
    write_json(approval_path,
               {"digest": value_digest, "sections": {k: digest(v) for k, v in records.items()},
                "answers": answers, "approvedAt": earlier.get("approvedAt", now) if same else now})
    return stale


def dry_compile(registry_dir, plan, receipt):
    """Build the workflow draft in memory from the saved records, exactly as the install will."""
    scope = identity(plan)
    saved, _ = registry.profile(registry_dir, scope, plan["permissionRevision"])
    external = is_external(plan)
    proof = saved.get("skill44", {})
    if not proof.get("workflowFolderId") or (not external and not proof.get("reference")):
        return None
    templates.require_settled(saved["workflowCapture"])
    client = ManagedClient.__new__(ManagedClient)
    client.scope, client.profile, client.location = scope, saved, plan["locationId"]
    client.routes = supported_routes(saved["routes"], scope, plan["permissionRevision"])
    client.check_location = lambda: None
    managed = {"workflowApi": client.routes["workflowApi"], "workflowDriver": client.routes["workflowDriver"]}
    if external:
        managed.update(conversationResponder=plan["conversationResponder"], responderDigest=plan["responderDigest"])
    else:
        # The assistant is created by the install, so the dry run stands in for its ID.
        managed.update(agentId="dry-run-agent", translationReceipt=receipt)
    return compile_draft(client, plan, managed)


def run(args, out=print):
    board, profile_path = Path(args.board), Path(args.profile).resolve()
    registry_dir = Path(args.registry)
    if args.command:
        require(args.command_revision, "--command needs --command-revision.")
        for name in ("handoff-active", "workflow-draft"):
            templates.recipe(name, {})  # neither ships yet, so this says so plainly
        raise InstallationBlocked("Saving the pause and archive records is not built yet. Nothing was saved.")
    profile = read(profile_path)
    if isinstance(profile, list):
        require(len(profile) == 1, "The profile file must hold one installation.")
        profile = profile[0]
    job = job_from_board(board, profile)
    require(os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION") == job["permissionRevision"],
            "The permission grant in this terminal differs from the saved profile.")
    plan = install_plan(job, "scope only")
    scope, permission = identity(plan), plan["permissionRevision"]
    approval_path = _approval_path(registry_dir, scope, permission)
    approved = registry.private_read(approval_path) if approval_path.exists() else {}
    if args.answers:
        answers = registry.private_read(Path(args.answers).resolve())
    else:
        answers = approved.get("answers") or {}  # none yet: the run lists what to answer
    started = time.time()  # saved times are when reading began, never when saving happened
    api = ReadOnlyHighLevel(plan["locationId"])
    missing = []
    facts = crm_facts(api, plan, missing)
    require(facts["locationName"] == profile["locationName"],
            "The CRM account name differs from the saved installation profile.")
    records = build(job, plan, facts, answers, missing)
    if missing:
        if args.session:
            try:
                session(registry_dir, profile_path.parent, profile, plan, records)
            except InstallationBlocked as exc:
                missing.append(str(exc))
        out(summary(records, plan, profile))
        out("\nNothing was saved. Still needed:\n" + "\n".join("  - " + item for item in missing)
            + "\nApprovals are filed by permission revision: after a new grant, run and approve again.")
        return 1
    value_digest = digest(records)
    if args.approve and args.approve != value_digest[:12]:
        out("What you approved is not what would be saved. Read the new summary.\n")
        out(summary(records, plan, profile, value_digest))
        return 2
    if not args.approve and approved.get("digest") != value_digest:
        if approved:
            seen, now = approved.get("sections", {}), {k: digest(v) for k, v in records.items()}
            changed = sorted(NAMES[k] for k in {*seen, *now} if seen.get(k) != now.get(k))
            out(f"These changed since you approved: {', '.join(changed)}. Review and approve again.\n")
        out(summary(records, plan, profile, value_digest))
        return 2
    session_fields = None
    if args.session:
        session_fields = session(registry_dir, profile_path.parent, profile, plan, records)
    stale = store(registry_dir, scope, permission, records, answers, session_fields, now=started)
    out("Saved.")
    if stale:
        out(f"REFUSED: {stale}")
        return 1
    receipt = records.get("agentActionCapture", {}).get("translationReceipt")
    try:
        draft = dry_compile(registry_dir, plan, receipt)
    except InstallationBlocked as exc:
        out(f"REFUSED: {exc}")
        return 1
    if draft is None:
        out("Still needed before the build: the workflow folder and sample workflow reads. "
            "Run again with --session at the sitting.")
        return 0
    out(f"COMPILED: {draft['name']} ({len(draft['templates'])} steps)")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m crm.capture", description=__doc__)
    parser.add_argument("--board", required=True, help="Command Center database, opened read-only")
    parser.add_argument("--profile", required=True, help="profile-fields.json in the private registration folder")
    parser.add_argument("--registry", required=True, help="private capture registry folder")
    parser.add_argument("--answers", help="owner-answers.json; remembered after the first approval")
    parser.add_argument("--approve", metavar="CODE", help="save exactly what was just shown")
    parser.add_argument("--session", action="store_true", help="also do the signed-in folder and sample reads")
    parser.add_argument("--command", choices=("pause", "archive", "restore", "rollback", "resume"))
    parser.add_argument("--command-revision", type=int)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        return run(args)
    except InstallationBlocked as exc:
        print(exc)
    except (OSError, KeyError, TypeError, ValueError):
        print("A saved input is missing, unreadable or not private.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
