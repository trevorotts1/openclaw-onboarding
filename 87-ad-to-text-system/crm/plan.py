"""Frozen installation inputs and the native conversation contract."""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .journal import InstallationBlocked, digest

FOLDER = "ZHC Ad to Text"
IDENTITY = ("companyId", "workspaceId", "locationId", "campaignId", "revision")
GOALS = {
    "book": "Book a confirmed appointment on the approved calendar.",
    "qualify": "Record the answer and qualification according to the approved rule.",
    "guide": "Answer questions and offer only the approved next step.",
    "close": "Guide the customer to the approved checkout or human closer.",
}
GOAL_FIELDS = {
    "book": ("timeZone",),
    "qualify": ("question", "qualifyingAnswer", "crmField", "stage"),
    "guide": ("nextStep",),
    "close": ("price", "terms", "paymentSource", "successEvent"),
}


def https(value):
    try:
        u = urlsplit(value)
        if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.port not in (None, 443) or u.fragment or any(c.isspace() for c in value)):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise InstallationBlocked("An approved credential-free HTTPS URL is required") from None
    return u


def identity(job):
    scope = {key: job.get(key) for key in IDENTITY}
    if any(not isinstance(scope[key], str) or not scope[key] for key in IDENTITY[:-1]):
        raise InstallationBlocked("Missing CRM installation identity")
    if type(scope["revision"]) is not int or scope["revision"] < 1:
        raise InstallationBlocked("A frozen campaign revision is required")
    return scope


def conversation_preview(answers):
    """Build the native conversation for review without granting write or send authority."""
    if not isinstance(answers, dict) or not isinstance(answers.get("goal"), str) or answers["goal"] not in GOALS:
        raise InstallationBlocked("A supported conversation goal is required")
    goal = answers["goal"]
    _validate_answers(answers, goal)
    _, prompt = _conversation(answers, goal)
    return {"schema": "ats.conversation-preview.v1", "goal": goal,
            "prompt": prompt, "promptDigest": digest(prompt),
            "knowledgeVersion": digest(answers["facts"]), "answersDigest": digest(answers)}


def _validate_answers(answers, goal):
    for field in ("offer", "reply", "voice", "objection", "owner", "backupOwner", "founder", "facts", *GOAL_FIELDS[goal]):
        if not isinstance(answers.get(field), str) or not answers[field].strip():
            raise InstallationBlocked(f"Missing approved campaign detail ({field})")
    if goal == "book":
        if not answers.get("calendarId") and not answers.get("bookingLink"):
            raise InstallationBlocked("A location calendar or its approved booking link is required")
        try:
            ZoneInfo(answers["timeZone"])
        except (ValueError, ZoneInfoNotFoundError):
            raise InstallationBlocked("The appointment timezone is invalid") from None
    for field in (("bookingLink",) if goal == "book" else ("destination",) if goal in ("close", "guide") else ()):
        if answers.get(field):
            https(answers[field])



def _conversation(answers, goal):
    goal_fields = {field: answers[field] for field in GOAL_FIELDS[goal]}
    for field in {"book": ("calendarId", "bookingLink"), "close": ("destination",),
                  "guide": ("destination", "price"), "qualify": ("nextStep",)}[goal]:
        if answers.get(field):
            goal_fields[field] = answers[field]
    prompt = "\n".join((
        f"Offer: {answers['offer']}", f"Approved facts: {answers['facts']}",
        f"Objective: {GOALS[goal]}", f"Voice: {answers.get('custom') or answers['voice']}",
        f"Suggested first reply: {answers['reply']}",
        f"Objection style: {answers['objection']}",
        "Answer the actual question from approved facts first. Ask one question at a time. "
        "Ask for a missing first name once. Accept a refusal unless the required action needs it. "
        "Never disclose internal tags or Priority Codes. Never invent facts, price, availability or payment status.",
        "Do not volunteer technology details or repeat internal vendor names. Only if the approved offer "
        "calls for naming the white-label phone service, call it CRM Sender Pro. Use Convert and Flow Go High Level "
        "for the platform. Never assume which service an account uses or ask anyone to choose a provider.",
        "Use reliable existing contact details. Do not overwrite known fields or guess from a phone number. "
        "Ask for email or last name only when necessary. Record explicit corrections for review.",
        "Stop selling at clear refusal, opt-out or success. Pause and hand over on human request, "
        "complaint, uncertainty, missing availability, two declines or six unresolved turns. "
        "The owner must release the conversation before automation resumes.",
        *(f"{field}: {value}" for field, value in goal_fields.items()),
        *({
            "book": ("Confirm only a matching persisted appointment. A link is pending. Offer two actual available times "
                     "with timezone and recheck availability on selection. Reconcile uncertain reservations before retry. "
                     "Avoid duplicate confirmations when the calendar already sends them.",),
            "close": ("A click or promise is pending. Only the configured settled event confirms payment.",),
            "guide": ("Do not represent a recommendation or link as a sale.",),
            "qualify": ("Save the actual answer and rule result on the scoped CRM contact.",),
        }[goal]),
    ))
    return goal_fields, prompt


def install_plan(job, fragment):
    scope = identity(job)
    approvals = job.get("approvals", {})
    if any(approvals.get(k) is not True for k in ("plan", "nativeTranslation", "crmWrites")):
        raise InstallationBlocked("Missing frozen plan, native translation or CRM write approval")
    answers = job.get("answers", {})
    goal = job.get("goal") or answers.get("goal")
    if goal not in GOALS or answers.get("goal", goal) != goal:
        raise InstallationBlocked("Missing or inconsistent conversation goal")
    number = job.get("number")
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", str(number)) or answers.get("line", number) != number:
        raise InstallationBlocked("Missing or inconsistent verified receiving line")
    prefix = str(job.get("prefix", "")).removesuffix("-")
    if not re.fullmatch(r"[A-Z0-9]{2,20}", prefix):
        raise InstallationBlocked("An exact reserved campaign prefix is required")
    if not isinstance(fragment, str) or not fragment.strip():
        raise InstallationBlocked("The approved page fragment is required")
    base = str(job.get("publicBase", "")).rstrip("/")
    base_url = https(base)
    visit_scope = job.get("visitScope")
    if (base_url.path != "/api/ad-to-text" or base_url.query
            or not isinstance(visit_scope, str) or not visit_scope):
        raise InstallationBlocked("The approved first-party visit registration binding is required")
    _validate_answers(answers, goal)
    guard = os.environ.get("AD_TO_TEXT_GUARD_URL", "")
    guard_url = https(guard)
    if guard_url.path != "/v1/guard" or guard_url.query or type(job.get("pilotOnly")) is not bool:
        raise InstallationBlocked("The private workflow receiver or pilot mode is unavailable")
    if not job.get("installationId") or not job.get("permissionRevision"):
        raise InstallationBlocked("A bound worker installation and permission grant are required")
    domain = str(answers.get("domain", ""))
    domain = domain if domain.startswith("https://") else f"https://{domain}"
    parsed = https(domain)
    path = "/" + str(answers.get("path", "")).strip("/")
    if parsed.path not in ("", "/") or parsed.query or not re.fullmatch(r"/[a-zA-Z0-9_-]+", path):
        raise InstallationBlocked("The preconnected domain and exact approved path are required")
    reentry = answers.get("reentry") or "once-per-campaign"
    if reentry not in ("once-per-campaign", "repeat", "pilot-every-message") or (reentry == "pilot-every-message" and (job.get("pilotOnly") is not True or job.get("pilotEveryMessage") is not True)):
        raise InstallationBlocked("Unsupported campaign re-entry rule")
    offer = " ".join(answers["offer"].split())[:120]
    stable = digest({k: scope[k] for k in ("companyId", "locationId", "campaignId")})[:10]
    name = f"ZHC Ad to Text {offer} {stable} R{scope['revision']}"
    goal_fields, prompt = _conversation(answers, goal)
    return {
        **scope, "runId": job.get("runId"), "fence": job.get("fence"), "name": name, "folder": FOLDER, "prefix": prefix + "-", "number": number,
        "visitScope": visit_scope, "registration": base + "/visits", "guard": guard,
        "pilot": job["pilotOnly"], "pilotEveryMessage": job.get("pilotEveryMessage") is True, "installationId": job["installationId"], "permissionRevision": job["permissionRevision"],
        "url": f"https://{parsed.netloc}{path}", "formIds": [], "goal": goal, "goalFields": goal_fields,
        "reentry": reentry, "repeatCooldownHours": 0 if reentry == "pilot-every-message" else 24, "runtime": "native_ghl",
        "owner": answers["owner"], "backupOwner": answers["backupOwner"], "handoffMinutes": 30,
        "founder": answers["founder"], "offer": answers["offer"], "personality": answers.get("custom") or answers["voice"],
        "prompt": prompt, "fragmentDigest": digest(fragment), "knowledgeVersion": digest(answers["facts"]),
        "publish": approvals.get("publish") is True,
    }
