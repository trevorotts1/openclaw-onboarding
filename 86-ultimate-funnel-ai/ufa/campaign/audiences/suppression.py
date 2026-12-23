"""F20: retargeting, exclusions and the `suppression` interface.

Entry points:
  Suppression(playbooks, authority, *, store=None, now=None, routes=None, contacts=())
    .check(client_id, contact_id, purpose)    -> the frozen `suppression` shape, or None when the contact is not known
    .remember(contact)                        -> keep or update one contact's facts
    .build_audience(client_id, spec)          -> one audience plan (always a draft: every mutation needs review)
    .reconcile(client_id, plan, updates)      -> the plan after provider updates, at the next revision when changed
    .gate_upload(client_id, plan, command)    -> the payload for one approved upload; sends nothing itself
  exclusion_for(contact, purpose, goal_ids=None, *, provider_removed=False)
  may_send(answer)
  retry_delay(attempt, base_seconds=2, max_seconds=60)

Outputs: the `suppression` shape of F01; an audience plan (see `build_audience`); an upload payload of opaque
contact ids only; and, for every contact a provider update names, one stored_record of kind `contact_fact` in
F04's store, under the opaque contact id, so an opt-out outlives the process that learned it. Nothing here
contacts a provider, reads a credential or keeps a personal detail.

Failure paths: NoClient (a blank client), NotAuthorized (no current owner yes on this exact plan revision),
Refusal (bad input, an out-of-date plan, rules that cannot be enforced), records.ContractError (a malformed
command, rule record or link).

Exclusion precedence, highest first (EXCLUSION_PRECEDENCE): suppressed, consent_denied, completed_goal,
provider_removed, consent_unknown. Consent is granted only by the word "granted": anything else is unknown,
and `excluded: null` means consent is not known, so do not send. A restricted category or unsettled
classification (F10) keeps the audience in draft for the owner's review; rules that cannot be read keep it
in draft for good.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

CONSENT_STATES = ("granted", "denied", "unknown")
RESTRICTED_CATEGORIES = ("housing", "employment", "financial", "other")
EXCLUSION_PRECEDENCE = ("suppressed", "consent_denied", "completed_goal", "provider_removed", "consent_unknown")
FACT_KIND = "contact_fact"
UPLOAD_ACTION = "audience.upload"
# An uploaded audience is a paid targeting change: its review is a paid_launch yes on the exact plan revision.
UPLOAD_APPROVAL_KIND = "paid_launch"
MAX_RETRY_SECONDS = 60

_TIME = "%Y-%m-%dT%H:%M:%SZ"
_C_FIELDS = frozenset(("client_id", "contact_id", "run_id", "consent", "suppressed", "completed_goals",
                       "behaviors", "returning", "visits", "provider"))
_S_FIELDS = frozenset(("audience_id", "run_id", "purpose", "behaviors", "lookback_days", "permitted_sources",
                       "goal_ids", "audience_tag"))
_U_FIELDS = frozenset(("update_id", "contact_id", "kind", "event_at", "source", "value"))
_PLAN_FIELDS = frozenset(("client_id", "audience_id", "run_id", "purpose", "spec", "revision", "state",
                          "requires_review", "enforceable", "needs_review", "blocked_codes", "blocked_reasons",
                          "eligible", "excluded", "not_qualified", "links"))
_UPDATE_KINDS = ("add", "remove", "opt_out", "consent", "goal_completed")
_KIND_RANK = {"opt_out": 0, "remove": 1, "goal_completed": 2, "consent": 3, "add": 4}
_CONSENT_RANK = {"granted": 0, "unknown": 1, "denied": 2}
# A block an owner's review can lift (restricted category, unsettled classification) is soft. The hard
# blocks below mean the exclusions or category rules cannot be enforced at all: the audience stays a draft.
_HARD_BLOCKS = ("rules_unavailable", "rules_invalid", "tag_without_link")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _line(text):
    return " ".join(str(text).split())[:300]


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "common.json#/$defs/id"}, "common.json")


def _is_time(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "common.json#/$defs/time"}, "common.json")


def _is_tag(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "common.json#/$defs/tag"}, "common.json")


def _parse_time(text):
    try:
        return datetime.strptime(text, _TIME).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _consent_of(value):
    """Only granted and denied are taken as stated; anything else is unknown, never granted by accident."""
    return value if value in CONSENT_STATES else "unknown"


def _consent_for(fact, purpose, unstated="unknown"):
    cons = fact.get("consent")
    if isinstance(cons, str):
        return _consent_of(cons)
    if isinstance(cons, dict):
        keys = [purpose]
        if ":" in purpose:
            keys.append(purpose.split(":", 1)[0])
        keys.append("*")
        for key in keys:
            if key in cons:
                return _consent_of(cons[key])
    return unstated


def _objectives(purpose, goal_ids):
    """(retargeting, goals): goals None means any completed goal counts, a set names the goals that count."""
    if goal_ids is not None:
        return True, set(goal_ids)
    if purpose == "retargeting":
        return True, None
    if purpose.startswith("retargeting:") and len(purpose) > len("retargeting:"):
        return True, {purpose.split(":", 1)[1]}
    return False, set()


def _is_returning(fact):
    return fact.get("returning") is True or (isinstance(fact.get("visits"), int) and fact["visits"] > 1)


def may_send(answer):
    """True only when the suppression answer is present and says the contact is not excluded."""
    return bool(answer) and answer.get("excluded") is False


def retry_delay(attempt, base_seconds=2, max_seconds=MAX_RETRY_SECONDS):
    """Seconds to wait before re-reading a provider after a retriable failure, bounded by max_seconds."""
    for name, value in (("attempt", attempt), ("base_seconds", base_seconds), ("max_seconds", max_seconds)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise Refusal(f"{name} must be a whole number")
    if attempt < 1:
        raise Refusal("attempt counts from 1")
    if base_seconds < 1 or max_seconds < base_seconds:
        raise Refusal("the delay starts at one second and its ceiling cannot be below the start")
    if attempt > 30:
        return max_seconds
    return min(max_seconds, base_seconds * (2 ** (attempt - 1)))


def exclusion_for(contact, purpose, goal_ids=None, *, provider_removed=False):
    """(code, excluded, reason) of the highest-precedence exclusion for one contact and purpose, or None.

    Precedence, highest first: suppressed, consent_denied, completed_goal, provider_removed, consent_unknown.
    `excluded` is true for every code except consent_unknown, whose null says: consent is not known, so do not
    send. `goal_ids` names the goals whose completion excludes; None reads them from a retargeting purpose.
    """
    if not isinstance(contact, dict):
        raise Refusal("a contact is an object")
    if not isinstance(purpose, str) or not purpose.strip():
        raise Refusal("a purpose is needed")
    if contact.get("suppressed") is True:
        return ("suppressed", True, "The contact is on the suppression list or asked to stop, so nothing is sent.")
    consent = _consent_for(contact, purpose)
    if consent == "denied":
        return ("consent_denied", True, _line(f"Consent for {purpose} was denied."))
    retargeting, goals = _objectives(purpose, goal_ids)
    completed = set(contact.get("completed_goals") or ())
    if retargeting and completed and (goals is None or completed & goals):
        named = sorted(completed if goals is None else completed & goals)[0]
        return ("completed_goal", True, _line(f"The contact already completed the goal {named}."))
    if provider_removed:
        return ("provider_removed", True, "The provider removed the contact from this audience.")
    if consent != "granted":
        return ("consent_unknown", None, _line(f"Consent for {purpose} is not known, so do not send."))
    return None


def _provider_map(value):
    if not isinstance(value, dict):
        raise Refusal("provider membership is a map of audience id to state")
    out = {}
    for audience_id, state in value.items():
        if not _is_id(audience_id):
            raise Refusal("provider membership keys are audience ids")
        if not isinstance(state, dict) or set(state) != {"value", "at", "source"}:
            raise Refusal("provider membership is {value, at, source}")
        if state["value"] not in ("added", "removed") or not _is_time(state["at"]) or not isinstance(state["source"], str):
            raise Refusal("provider membership is added or removed, with a UTC time and a source")
        out[audience_id] = dict(state)
    return out


def _contact(fact):
    """One contact fact, checked and normalized. Unknown fields are refused, so no contact detail is kept."""
    if not isinstance(fact, dict):
        raise Refusal("a contact fact must be an object")
    unknown = sorted(set(fact) - _C_FIELDS)
    if unknown:
        raise Refusal(f"a contact fact holds no field named {', '.join(unknown)}")
    for field in ("client_id", "contact_id"):
        if not _is_id(fact.get(field)):
            raise Refusal(f"a contact fact needs an id in {field}")
    out = {"client_id": fact["client_id"], "contact_id": fact["contact_id"]}
    if "run_id" in fact:
        if fact["run_id"] is not None and not _is_id(fact["run_id"]):
            raise Refusal("run_id must be an id or null")
        out["run_id"] = fact["run_id"]
    if "consent" in fact:
        value = fact["consent"]
        if value is None or isinstance(value, str):
            out["consent"] = {"*": _consent_of(value)}
        elif isinstance(value, dict):
            cons = {}
            for purpose, state in value.items():
                if not isinstance(purpose, str) or not purpose.strip():
                    raise Refusal("a consent key must name a purpose")
                cons[purpose] = _consent_of(state)
            out["consent"] = cons
        else:
            raise Refusal("consent is a state or a map of purpose to state")
    if "suppressed" in fact:
        if not isinstance(fact["suppressed"], bool):
            raise Refusal("suppressed must be true or false")
        out["suppressed"] = fact["suppressed"]
    if "completed_goals" in fact:
        goals = fact["completed_goals"]
        if not isinstance(goals, list) or any(not _is_id(goal) for goal in goals):
            raise Refusal("completed_goals must be a list of ids")
        out["completed_goals"] = sorted(set(goals))
    if "behaviors" in fact:
        rows = fact["behaviors"]
        if not isinstance(rows, list):
            raise Refusal("behaviors must be a list")
        clean = []
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"behavior", "at", "source"}:
                raise Refusal("a behavior is {behavior, at, source} and nothing else")
            if not isinstance(row["behavior"], str) or not row["behavior"].strip():
                raise Refusal("a behavior needs a name")
            if not _is_time(row["at"]):
                raise Refusal("a behavior needs a UTC time in at")
            if not isinstance(row["source"], str) or not row["source"].strip():
                raise Refusal("a behavior needs a source")
            clean.append({"behavior": row["behavior"], "at": row["at"], "source": row["source"]})
        out["behaviors"] = clean
    if "returning" in fact:
        if not isinstance(fact["returning"], bool):
            raise Refusal("returning must be true or false")
        out["returning"] = fact["returning"]
    if "visits" in fact:
        if isinstance(fact["visits"], bool) or not isinstance(fact["visits"], int) or fact["visits"] < 0:
            raise Refusal("visits must be a whole number")
        out["visits"] = fact["visits"]
    if "provider" in fact:
        out["provider"] = _provider_map(fact["provider"])
    return out


def _merge(old, new):
    if old is None:
        base = {"consent": {}, "suppressed": False, "completed_goals": [], "behaviors": [], "returning": False,
                "visits": 0, "provider": {}}
        base.update({key: copy.deepcopy(value) for key, value in new.items() if key not in ("client_id", "contact_id")})
        return {**base, "client_id": new["client_id"], "contact_id": new["contact_id"]}
    merged = copy.deepcopy(old)
    for key, value in new.items():
        if key in ("client_id", "contact_id"):
            continue
        if key == "consent":
            if set(value) == {"*"}:
                merged["consent"] = dict(value)
                merged.pop("consent_at", None)
            else:
                merged["consent"] = {**merged.get("consent", {}), **value}
        elif key == "completed_goals":
            merged["completed_goals"] = sorted(set(merged.get("completed_goals", [])) | set(value))
        elif key == "provider":
            merged["provider"] = {**merged.get("provider", {}), **copy.deepcopy(value)}
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _together(kept, told):
    """One fact from the one the store keeps and the one this object was told; either may be None.

    An old contact list can be told again after an opt-out was learned, so a stop on either side stands.
    """
    if kept is None or told is None:
        return told if kept is None else kept
    consent = {purpose: max((state for state in (_consent_for(kept, purpose, None), _consent_for(told, purpose, None))
                             if state), key=_CONSENT_RANK.get) for purpose in {**kept["consent"], **told["consent"]}}
    provider = {audience_id: max((side["provider"][audience_id] for side in (kept, told) if audience_id in side["provider"]),
                                 key=lambda state: (state["at"], state["value"] == "removed"))
                for audience_id in {**kept["provider"], **told["provider"]}}
    stamps = {**told.get("consent_at", {}), **kept.get("consent_at", {})}
    return {**kept, **told, "suppressed": kept["suppressed"] or told["suppressed"], "consent": consent,
            "completed_goals": sorted({*kept["completed_goals"], *told["completed_goals"]}), "provider": provider,
            **({"consent_at": stamps} if stamps else {})}


def _spec(spec):
    """One audience request, checked. Only the fields below are allowed: nothing here filters by a person."""
    if not isinstance(spec, dict):
        raise Refusal("an audience spec must be an object")
    unknown = sorted(set(spec) - _S_FIELDS)
    if unknown:
        raise Refusal(f"an audience spec holds no field named {', '.join(unknown)}")
    for field in ("audience_id", "run_id"):
        if not _is_id(spec.get(field)):
            raise Refusal(f"an audience spec needs an id in {field}")
    purpose = spec.get("purpose")
    if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 60 or any(c.isspace() for c in purpose):
        raise Refusal("purpose is one plain word such as retargeting or retargeting:registration")

    def names(field):
        value = spec.get(field)
        if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item.strip() for item in value):
            raise Refusal(f"{field} is a non-empty list of names")
        return sorted(set(value))

    behaviors, sources = names("behaviors"), names("permitted_sources")
    goals = spec.get("goal_ids")
    if not isinstance(goals, list) or not goals or any(not _is_id(goal) for goal in goals):
        raise Refusal("goal_ids names at least one goal whose completion leaves the audience")
    lookback = spec.get("lookback_days")
    if isinstance(lookback, bool) or not isinstance(lookback, int) or not 1 <= lookback <= 3650:
        raise Refusal("lookback_days is a whole number of days from 1 to 3650")
    out = {"audience_id": spec["audience_id"], "run_id": spec["run_id"], "purpose": purpose.strip(),
           "behaviors": behaviors, "lookback_days": lookback, "permitted_sources": sources,
           "goal_ids": sorted(set(goals))}
    if "audience_tag" in spec:
        if not _is_tag(spec["audience_tag"]):
            raise Refusal("audience_tag must be a lowercase audience tag")
        out["audience_tag"] = spec["audience_tag"]
    return out


def _updates(updates, now):
    """Every provider update checked before anything changes; duplicates by update_id count once."""
    if not isinstance(updates, (list, tuple)):
        raise Refusal("updates is a list")
    out, seen = [], {}
    for row in updates:
        if not isinstance(row, dict):
            raise Refusal("an update must be an object")
        unknown = sorted(set(row) - _U_FIELDS)
        if unknown:
            raise Refusal(f"an update holds no field named {', '.join(unknown)}")
        if not _is_id(row.get("contact_id")):
            raise Refusal("an update needs an id in contact_id")
        kind = row.get("kind")
        if kind not in _UPDATE_KINDS:
            raise Refusal("an update is add, remove, opt_out, consent or goal_completed")
        if not _is_time(row.get("event_at")):
            raise Refusal("an update needs a UTC time in event_at")
        if _parse_time(row["event_at"]) > now:
            raise Refusal("an update dated in the future is not trusted")
        source = row.get("source")
        if not isinstance(source, str) or not source.strip():
            raise Refusal("an update needs a source")
        value = row.get("value")
        if kind == "consent" and value not in CONSENT_STATES:
            raise Refusal("a consent update is granted, denied or unknown")
        if kind == "goal_completed" and not _is_id(value):
            raise Refusal("a goal_completed update needs the goal id in value")
        if kind in ("add", "remove", "opt_out") and value is not None:
            raise Refusal("this update kind takes no value")
        update_id = row.get("update_id")
        if "update_id" in row and not _is_id(update_id):
            raise Refusal("update_id must be an id")
        item = {"update_id": update_id or "", "contact_id": row["contact_id"], "kind": kind,
                "event_at": row["event_at"], "source": source.strip(), "value": value}
        if update_id is not None:
            if update_id in seen:
                if seen[update_id] != item:
                    raise Refusal("two updates used one update_id with different content")
                continue
            seen[update_id] = item
        out.append(item)
    return sorted(out, key=lambda item: (item["event_at"], _KIND_RANK[item["kind"]],
                                         _CONSENT_RANK.get(item["value"], 0) if item["kind"] == "consent" else 0,
                                         item["update_id"]))


def _check_plan(client_id, plan):
    """One audience plan made by build_audience, checked before it is reconciled or uploaded."""
    if not isinstance(plan, dict) or set(plan) != _PLAN_FIELDS:
        raise Refusal("this is not an audience plan made by build_audience")
    if plan["client_id"] != client_id:
        raise Refusal("this audience plan belongs to another client")
    if not _is_id(plan.get("audience_id")) or not _is_id(plan.get("run_id")):
        raise Refusal("an audience plan needs its audience and run ids")
    revision = plan.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise Refusal("an audience plan has a revision from 1")
    clean = _spec(plan.get("spec"))
    if (clean["audience_id"], clean["run_id"]) != (plan["audience_id"], plan["run_id"]):
        raise Refusal("the audience plan's spec names another audience or run")
    eligible = plan.get("eligible")
    if not isinstance(eligible, dict) or set(eligible) != {"first_time", "returning"} or any(
            not isinstance(eligible[key], list) or any(not _is_id(c) for c in eligible[key]) for key in eligible):
        raise Refusal("the audience plan's eligible groups are lists of contact ids")
    return clean


def _body(plan):
    return {key: value for key, value in plan.items() if key != "revision"}


class Suppression:
    """F20: the `suppression` interface of the frozen contracts, and the retargeting audience rules.

    `playbooks` is F10's module (or its stand-in), `authority` is F03's (or its stand-in), `routes` is F21's
    (or its stand-in), `store` is F04's; `now` returns the present UTC datetime. `contacts` is a list to start
    from: it never lifts a stop the store keeps. Without a store the facts last only as long as this object.
    Every read names its client.
    """
    module = "suppression"

    def __init__(self, playbooks, authority, *, store=None, now=None, routes=None, contacts=()):
        self.playbooks, self.authority, self.store, self.routes = playbooks, authority, store, routes
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._contacts = {}
        for fact in map(_contact, contacts):
            told = self._contacts.setdefault(fact["client_id"], {})
            told[fact["contact_id"]] = _merge(told.get(fact["contact_id"]), fact)

    # ---- facts ------------------------------------------------------------------------------------
    def remember(self, contact):
        """Keep or update one contact's facts for its client. Unknown fields are refused.

        This is said now, so it also replaces what the store keeps of this contact, when it keeps one.
        """
        told = _contact(contact)
        client_id, contact_id = told["client_id"], told["contact_id"]
        fact = _merge(self._fact(client_id, contact_id), told)
        kept = self._kept(client_id, contact_id)
        if kept:
            self._put(kept, kept, fact)
        self._contacts.setdefault(client_id, {})[contact_id] = fact
        return copy.deepcopy(fact)

    def _kept(self, client_id, contact_id):
        """The stored record of this client's contact, or None. Read every time: another process may have learned more."""
        return self.store.get(client_id, FACT_KIND, contact_id) if self.store is not None else None

    def _fact(self, client_id, contact_id):
        kept = self._kept(client_id, contact_id)
        return _together(kept and kept["body"], self._contacts.get(client_id, {}).get(contact_id))

    def _put(self, scope, kept, fact):
        """Keep the next revision of one contact's fact; the same fact again writes nothing."""
        if kept is None or kept["body"] != fact:
            self.store.put(FACT_KIND, records.new(
                "stored_record", **{key: scope[key] for key in records.SCOPE}, kind=FACT_KIND,
                record_id=fact["contact_id"], revision=kept["revision"] + 1 if kept else 1, body=fact))

    # ---- the frozen interface ----------------------------------------------------------------------
    def check(self, client_id, contact_id, purpose):
        """The `suppression` shape for this contact and purpose, or None when the contact is not known.

        Unknown consent is `excluded: null`: do not send. None also means do not send.
        """
        _named(client_id)
        if not isinstance(purpose, str) or not purpose.strip():
            raise Refusal("a purpose is needed")
        fact = self._fact(client_id, contact_id) if isinstance(contact_id, str) else None
        if fact is None:
            return None
        removed = False
        if _objectives(purpose, None)[0]:
            removed = any(state["value"] == "removed" for state in fact.get("provider", {}).values())
        found = exclusion_for(fact, purpose, None, provider_removed=removed)
        if found:
            return records.check_shape("suppression", {"excluded": found[1], "reason": _line(found[2])})
        return records.check_shape("suppression", {
            "excluded": False, "reason": _line(f"Consent for {purpose} is granted and nothing excludes this contact.")})

    # ---- building, reviewing and reconciling one audience -------------------------------------------
    def build_audience(self, client_id, spec):
        """Build one audience plan from the remembered facts. It is always a draft: every audience
        mutation needs the owner's review before it is used."""
        _named(client_id)
        return self._evaluate(client_id, _spec(spec), 1)

    def reconcile(self, client_id, plan, updates):
        """Merge provider updates into the client's facts and the plan.

        Updates apply by event time, never by arrival order; an exclusion outranks an inclusion at the same
        moment; a late exclusion still applies; an unpermitted source can never add or grant consent, while
        a denial, a removal or an opt-out from any source is always honoured. Every contact named is kept in
        the store, all or none of them. Returns the same plan when nothing changed, otherwise the next
        revision, still a draft needing review.
        """
        _named(client_id)
        _check_plan(client_id, plan)
        updates = _updates(updates, self.now())
        if self.store is None:
            learned = self._learn(client_id, plan, updates)
        else:
            with self.store.transaction(client_id):
                learned = self._learn(client_id, plan, updates)
        self._contacts.setdefault(client_id, {}).update(learned)
        candidate = self._evaluate(client_id, plan["spec"], plan["revision"])
        if _body(candidate) == _body(plan):
            return copy.deepcopy(plan)
        candidate["revision"] = plan["revision"] + 1
        return candidate

    def gate_upload(self, client_id, plan, command):
        """The one gate every upload of an audience's contact ids passes.

        It asks F03 again at this moment for the owner's yes on this exact plan revision (kind paid_launch,
        action audience.upload), re-reads the playbook rules and checks every eligible contact against the
        current facts. Returns the payload a provider may be given (opaque ids only) and sends nothing
        itself; NotAuthorized or Refusal means nothing is uploaded.
        """
        _named(client_id)
        records.check("command", command)
        spec = _check_plan(client_id, plan)
        if command["client_id"] != client_id or command["run_id"] != plan["run_id"]:
            raise Refusal("the command and the audience plan are for different clients or campaigns")
        if command["action"] != UPLOAD_ACTION:
            raise Refusal(f"an audience upload is named {UPLOAD_ACTION}")
        if command["target"] != {"kind": "audience_plan", "id": plan["audience_id"]}:
            raise Refusal("the command must target the exact audience plan it uploads")
        object_ref = {"kind": "audience_plan", "id": plan["audience_id"], "revision": plan["revision"]}
        grant = self.authority.check(command, UPLOAD_APPROVAL_KIND, object_ref)
        current = self._evaluate(client_id, spec, plan["revision"],
                                 {*plan["eligible"]["first_time"], *plan["eligible"]["returning"]})
        if not current["enforceable"]:
            raise Refusal("the exclusions or category rules cannot be enforced, so this audience stays in draft: "
                          + "; ".join(current["blocked_reasons"]))
        if (current["blocked_codes"] != plan["blocked_codes"] or current["needs_review"] != plan["needs_review"]
                or current["enforceable"] != plan["enforceable"] or current["eligible"] != plan["eligible"]
                or current["links"] != plan["links"]):
            raise Refusal("the audience has changed since it was reviewed; rebuild it before any upload")
        ids = sorted(set(plan["eligible"]["first_time"]) | set(plan["eligible"]["returning"]))
        return {
            "sent": False, "audience_id": plan["audience_id"], "revision": plan["revision"],
            "purpose": plan["purpose"], "approval_id": grant["approval_id"], "grant_id": grant["grant_id"],
            "groups": {"first_time": list(plan["eligible"]["first_time"]),
                       "returning": list(plan["eligible"]["returning"])},
            "contact_ids": ids,
        }

    # ---- inside -----------------------------------------------------------------------------------
    def _blocks(self, client_id, spec):
        """(blocks, links, enforceable, needs_review) from F10's rules and F21's link list."""
        blocks = []
        try:
            rules = self.playbooks.rules(client_id, spec["run_id"])
        except NotAvailable:
            rules = None
            blocks.append({"code": "rules_unavailable",
                           "reason": "The playbook rules cannot be read now, so the exclusions cannot be enforced."})
        if rules is None and not blocks:
            blocks.append({"code": "rules_unavailable",
                           "reason": "The playbook rules are not known, so the exclusions cannot be enforced."})
        if rules is not None:
            try:
                rules = records.check_shape("playbook_rules", rules)
            except records.ContractError:
                blocks.append({"code": "rules_invalid",
                               "reason": "The playbook rules do not keep their shape, so the exclusions cannot be enforced."})
            else:
                category = rules["restricted_category"]
                if category:
                    blocks.append({"code": "category_restricted", "reason": _line(
                        f"The offer is in the restricted category {category}; review the audience before it is used.")})
                if rules["needs_review"]:
                    blocks.append({"code": "classification_review",
                                   "reason": "The offer's classification is not settled, so the audience needs review."})
        links = []
        if spec.get("audience_tag"):
            found = []
            if self.routes is not None:
                try:
                    found = self.routes.links(client_id, spec["run_id"]) or []
                except NotAvailable:
                    found = []
            links = [records.check_shape("link", row) for row in found
                     if isinstance(row, dict) and row.get("audience_tag") == spec["audience_tag"]]
            if not links:
                blocks.append({"code": "tag_without_link", "reason": _line(
                    f"No approved page link carries the audience tag {spec['audience_tag']}.")})
        enforceable = not any(block["code"] in _HARD_BLOCKS for block in blocks)
        return blocks, links, enforceable, bool(blocks)

    def _evaluate(self, client_id, spec, revision, named=()):
        """The plan for the contacts this object knows and those `named`, whose facts may be in the store alone."""
        blocks, links, enforceable, needs_review = self._blocks(client_id, spec)
        now = self.now()
        start = now - timedelta(days=spec["lookback_days"])
        told = self._contacts.get(client_id, {})
        kept = {} if self.store is None else {
            row["record_id"]: row["body"] for row in self.store.find(client_id, FACT_KIND)}
        first_time, returning, excluded, not_qualified = [], [], [], []
        for contact_id in sorted({*told, *named}):
            fact = _together(kept.get(contact_id), told.get(contact_id))
            if fact is None or fact.get("run_id") not in (None, spec["run_id"]):
                continue
            state = fact.get("provider", {}).get(spec["audience_id"])
            removed = bool(state and state["value"] == "removed")
            found = exclusion_for(fact, spec["purpose"], spec["goal_ids"], provider_removed=removed)
            if found:
                excluded.append({"contact_id": contact_id, "code": found[0], "excluded": found[1],
                                 "reason": _line(found[2])})
                continue
            if self._qualifies(fact, spec, start, now, state):
                (returning if _is_returning(fact) else first_time).append(contact_id)
            else:
                not_qualified.append(contact_id)
        return {
            "client_id": client_id, "audience_id": spec["audience_id"], "run_id": spec["run_id"],
            "purpose": spec["purpose"], "spec": copy.deepcopy(spec), "revision": revision,
            "state": "draft", "requires_review": True, "enforceable": enforceable, "needs_review": needs_review,
            "blocked_codes": [block["code"] for block in blocks],
            "blocked_reasons": [block["reason"] for block in blocks],
            "eligible": {"first_time": first_time, "returning": returning},
            "excluded": excluded, "not_qualified": not_qualified, "links": links,
        }

    @staticmethod
    def _qualifies(fact, spec, start, now, provider_state):
        if provider_state and provider_state["value"] == "added" and provider_state["source"] in spec["permitted_sources"]:
            at = _parse_time(provider_state["at"])
            if at is not None and start <= at <= now:
                return True
        for row in fact.get("behaviors", []):
            if row["behavior"] in spec["behaviors"] and row["source"] in spec["permitted_sources"]:
                at = _parse_time(row["at"])
                if at is not None and start <= at <= now:
                    return True
        return False

    def _learn(self, client_id, plan, updates):
        """{contact id: its fact after these updates}, each one written to the store when there is one."""
        learned = {}
        for update in updates:
            contact_id = update["contact_id"]
            if contact_id not in learned:
                learned[contact_id] = copy.deepcopy(self._fact(client_id, contact_id)) or {
                    "client_id": client_id, "contact_id": contact_id, "run_id": plan["run_id"], "consent": {},
                    "suppressed": False, "completed_goals": [], "behaviors": [], "returning": False, "visits": 0,
                    "provider": {}}
            self._apply(plan["spec"], learned[contact_id], update)
        if self.store is not None and learned:
            campaign = self.store.get(client_id, "campaign", plan["run_id"])
            if campaign is None:
                raise Refusal("the store has no campaign for this run, so what the provider said cannot be kept")
            for contact_id, fact in learned.items():
                self._put(campaign, self._kept(client_id, contact_id), fact)
        return learned

    @staticmethod
    def _apply(spec, fact, update):
        kind, source, stamp, value = update["kind"], update["source"], update["event_at"], update["value"]
        if kind == "opt_out":
            fact["suppressed"] = True
        elif kind == "goal_completed":
            fact["completed_goals"] = sorted(set(fact.get("completed_goals", [])) | {value})
        elif kind == "consent":
            if value == "granted" and source not in spec["permitted_sources"]:
                return  # only a permitted source can grant; a denial or unknown is always honoured
            purpose = spec["purpose"]
            purposes = fact.setdefault("consent", {})
            stamps = fact.setdefault("consent_at", {})
            old = (stamps.get(purpose, ""), _CONSENT_RANK.get(purposes.get(purpose, ""), -1))
            if (stamp, _CONSENT_RANK[value]) > old:
                purposes[purpose] = _consent_of(value)
                stamps[purpose] = stamp
        else:  # add or remove provider membership for this audience
            if kind == "add" and source not in spec["permitted_sources"]:
                return
            wanted = {"value": "added" if kind == "add" else "removed", "at": stamp, "source": source}
            held = fact.setdefault("provider", {}).get(spec["audience_id"])
            new_rank = (stamp, 1 if kind == "remove" else 0)
            old_rank = (held["at"], 1 if held["value"] == "removed" else 0) if held else ("", -1)
            if new_rank > old_rank:
                fact["provider"][spec["audience_id"]] = wanted
