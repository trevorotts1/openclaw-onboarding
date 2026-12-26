"""F61 - Audience set and page plan: the `personas` campaign module.

An audience is a group the owner chooses to speak to, described by role, goal, stage of business or
interest. From one request this module:

    propose(client_id, run_id, request=None)   a small set of audiences from the confirmed intake facts,
                                               each with its reason, stored as a stored_record of kind
                                               `audience_set` with status `proposed`; nothing is planned
    decide(client_id, run_id, decisions, ...)  the owner keeps, changes or drops each proposed audience;
                                               stores the `audience_set` as `confirmed`; nothing is built
    build_plan(client_id, run_id, ...)         for every kept audience: asks F22 for version A of its page,
                                               asks Skill 71's Version B builder (D15) for version B as one
                                               named idea, saves the destination (F21), registers the test
                                               (F40), adds the one question to the default page (F22),
                                               writes the labeled links and stores the `page_plan`
    plan(client_id, run_id)                    the stored `page_plan`, or None
    verify_plan(client_id, run_id, plan)       refuses a plan whose tests do not name two stored revisions
                                               with passing look receipts; called before a plan is offered

Every call names its client. Nothing here reads a visitor, a click, a cookie or a device: an audience
comes only from the confirmed facts of the intake (F06) and the owner's own decision. Page copy says
who a page is for (`for_whom`) and never tells a visitor what they are. An offer marked housing,
employment or financial gets no age or gender split, and the plan says why.

When no domain is connected (F02's report says no or unknown) the plan lists connecting one as its
first set-up step and still builds both versions and the test. Page addresses and links are those
pages' own Convert & Flow addresses on the client's bound domain; no hosting account outside Convert &
Flow is named anywhere.
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import Conflict, NoClient, NotAvailable, Refusal

from . import rules

MODULE = "personas"
AUDIENCE_SET_KIND = "audience_set"
PLAN_KIND = "page_plan"
LANDING_KINDS = ("opt_in", "sales", "webinar", "booking", "challenge")
PRINCIPAL_KINDS = ("owner", "agent", "engine")
STOPPING_RULE = {"min_days": 14, "max_enrollment_days": 42, "target_total": 1400}
MIN_GAIN_POINTS = 5
OUTCOME_WINDOW_DAYS = 7
QUALITY_POLICY = {"window_days": 7, "max_loss_points": 5, "min_mature_per_arm": 50}
CONNECT_DOMAIN_SAY = ("Set-up step: connect a domain in Convert & Flow's settings. No program here can connect "
                      "one; add the domain and its DNS record yourself. "
                      "A new funnel starts without a domain: choose it in the funnel itself, Sites, Funnels, your funnel, Settings, Domain, Save.")
CONNECT_DOMAIN_WHY = "A split test needs your own web address connected in Convert & Flow."
ADDRESS_NOTE = ("These are the planned addresses of pages that are not live. Each one is proven only when its page is installed "
                "at that path and read back.")
NO_RESULT_NOTE = "This plan states no result: it claims no visits, sign-ups, winners or lift."


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _bounded_id(*parts, prefix="r"):
    raw = ":".join(str(p) for p in parts)
    if len(raw) <= 128 and rules.ID.match(raw):
        return raw
    return f"{prefix}:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _id_problem(value, what):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/id"}, "common.json"):
        return f"{value!r} is not a valid {what} id"
    return None


def _clean(text, limit=300):
    return " ".join(str(text).split())[:limit]


def _done(result, what):
    """The checked Result when it is done; otherwise a Refusal carrying what the module said."""
    if isinstance(result, dict) and result.get("state") == "done":
        return result
    state = result.get("state") if isinstance(result, dict) else "no answer"
    message = (result or {}).get("message") if isinstance(result, dict) else None
    code = (result or {}).get("failure_code") if isinstance(result, dict) else None
    text = f"{what} did not finish ({state}): {message or 'no answer came back'}"
    if code == "unavailable":
        raise NotAvailable(text)
    raise Refusal(text)


def _set_id(run_id):
    return _bounded_id(run_id, "audiences", prefix="set")


def confirmed_set(store, client_id, run_id):
    """The record of the audiences the owner confirmed, and those audiences; refuses while there are none."""
    existing = store.get(client_id, AUDIENCE_SET_KIND, _set_id(run_id))
    if existing is None or existing["body"].get("status") != "confirmed":
        raise Refusal("no audience set is confirmed yet; nothing is planned or built until the owner keeps, "
                      "changes or drops each proposed audience")
    audiences = existing["body"].get("audiences") or []
    if not audiences:
        raise Refusal("the confirmed audience set keeps no audience, so there is nothing to plan")
    return existing, audiences


class Personas:
    """F61 - the audience set and the page plan. `store` is F04's Records interface (or its stand-in)."""

    module = MODULE

    def __init__(self, store, *, intake=None, playbooks=None, routes=None, skill71=None, history=None,
                 experiments=None, learning_ledger=None, access=None, now=None, labels=None):
        self.store = store
        self.intake, self.playbooks, self.routes = intake, playbooks, routes
        self.skill71, self.history, self.experiments = skill71, history, experiments
        self.learning_ledger, self.access = learning_ledger, access
        self.now = now or (lambda: datetime.now(timezone.utc))
        rows = rules.load_label_rows() if labels is None else labels
        problems = rules.label_table_problems(rows)
        if problems:
            raise Refusal("the platform label table is not whole: " + "; ".join(problems))
        self.label_rows = copy.deepcopy(rows)

    # ---- small helpers ---------------------------------------------------------------------------------
    def _at(self):
        return records.time_text(self.now())

    def _set_id(self, run_id):
        return _set_id(run_id)

    def _plan_id(self, run_id):
        return _bounded_id(run_id, "page-plan", prefix="plan")

    def _scope(self, client_id, run_id):
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            raise Refusal(f"the campaign {run_id!r} is not stored for this client")
        return campaign, {key: campaign[key] for key in records.SCOPE}

    def _need(self, module, name):
        if module is None:
            raise Refusal(f"the {name} module is not connected to this feature")
        return module

    def _offer_body(self, client_id, run_id):
        intake = self._need(self.intake, "intake")
        record = intake.offer(client_id, run_id)
        if not isinstance(record, dict) or record.get("kind") != "offer" or not isinstance(record.get("body"), dict):
            raise Refusal("there is no confirmed offer for this campaign yet; read and confirm the offer first (F06)")
        return record

    def _rules(self, client_id, run_id, *, required=False):
        if self.playbooks is None:
            if required:
                raise Refusal("the playbook rules are not connected to this feature")
            return None
        try:
            found = self.playbooks.rules(client_id, run_id)
        except NotAvailable as exc:
            if required:
                raise NotAvailable(f"the playbook rules cannot be read: {exc}") from None
            return None
        if found is None and required:
            raise Refusal("the playbook rules are not known for this campaign, so the number to move and the "
                          "quality outcome cannot be set")
        return found

    def _restricted(self, client_id, run_id, offer_body, rules_record=None):
        return rules.restricted_category(offer_body, rules_record)

    def _run(self, module, action, target_kind, target_id, inputs, what, *, scope, binding_id, principal, digest):
        """Carry out one action once, through F04's command log, and return its details.

        A retry of the same plan gets the earlier Result of every step already done, so a page is never built
        twice and a registered test keeps the revisions it names. A step that failed or was refused is asked
        again under a new key. A step whose answer never came is not sent again."""
        client_id = scope["client_id"]
        seed = hashlib.sha256(records.canonical([digest, action, target_kind, target_id, inputs]).encode("utf-8")).hexdigest()[:40]
        attempt, known = 1, None
        while True:
            key = f"p61:{seed}:{attempt}"
            known = self.store.result_of(client_id, key)
            if known is None or known["state"] not in ("failed", "refused", "cancelled"):
                break
            attempt += 1
        if known is None:
            current = self.store.get(client_id, records.TARGET_RECORDS[target_kind], target_id)
            command = records.new(
                "command", **scope, command_id=f"cmd:{key}", request_key=key, source_channel="chat",
                principal=dict(principal), binding_id=binding_id, action=action,
                target={"kind": target_kind, "id": target_id},
                expected_revision=current["revision"] if current else 0, inputs=inputs, approval_refs=[])
            known = self.store.begin_command(command) or self.store.finish_command(module.handle(command))
        return _done(known, what)["details"]

    # ---- readers ---------------------------------------------------------------------------------------
    def audience_set(self, client_id, run_id):
        """The stored `audience_set` record of this run, or None."""
        _named(client_id)
        return self.store.get(client_id, AUDIENCE_SET_KIND, self._set_id(run_id))

    def plan(self, client_id, run_id):
        """The stored `page_plan` record of this run, or None."""
        _named(client_id)
        return self.store.get(client_id, PLAN_KIND, self._plan_id(run_id))

    # ---- 1. propose audiences from the confirmed intake -------------------------------------------------
    def propose(self, client_id, run_id, request=None):
        """Propose a small set of audiences from the confirmed intake, each with its reason. Nothing is
        planned or built here: only the `audience_set` proposal is stored."""
        client_id = _named(client_id)
        campaign, scope = self._scope(client_id, run_id)
        if request is not None:
            bad = rules.line_problem(request)
            if bad:
                raise Refusal("the request must be one plain line of at most 300 characters: " + bad)
        offer = self._offer_body(client_id, run_id)
        offer_body = offer["body"]
        if offer_body.get("confirmed") is not True:
            raise Refusal("the offer intake is not confirmed yet, so no audience is proposed from it")
        rules_record = self._rules(client_id, run_id)
        category = self._restricted(client_id, run_id, offer_body, rules_record)
        candidates, left_out = rules.audience_candidates(offer_body)
        if not candidates:
            raise Refusal("the confirmed intake names no audience to propose; ask the owner who the offer is for, "
                          "then send offer.answer with the name audience_profile and the groups as its value, separated by commas")
        for candidate in candidates:
            problems = rules.audience_problems(candidate, category)
            if problems:
                raise Refusal("an audience proposed from the confirmed intake is refused: " + "; ".join(problems))
        existing = self.store.get(client_id, AUDIENCE_SET_KIND, self._set_id(run_id))
        if existing is not None:
            prior = existing["body"]
            if prior.get("status") == "confirmed":
                if prior.get("audiences") == candidates:
                    return existing
                raise Refusal("the audience set is already confirmed; it is not proposed again here")
            if prior.get("audiences") == candidates and prior.get("request") == request:
                return existing
        record = records.new(
            "stored_record", **scope, kind=AUDIENCE_SET_KIND, record_id=self._set_id(run_id),
            revision=(existing["revision"] + 1 if existing is not None else 1),
            body={"schema_version": "1.0", "status": "proposed", "request": request, "audiences": candidates,
                  "left_out": left_out, "restricted_category": category, "proposed_at": self._at(),
                  "confirmed_at": None, "dropped": []})
        with self.store.transaction(client_id):
            kept = self.store.put(AUDIENCE_SET_KIND, record)
        return kept

    # ---- 2. the owner keeps, changes or drops each audience ---------------------------------------------
    def decide(self, client_id, run_id, decisions, *, principal):
        """The owner's decision on each proposed audience. `decisions` is one entry per proposed audience:
        {"tag": <proposed tag>, "decision": "keep" | "drop"}, or "change" with at least one of new_tag, name,
        angle or button. `principal` is who decided and must be the owner; it is kept with the set. A confirmed
        set is stored and returned; nothing is planned or built until then."""
        client_id = _named(client_id)
        if not isinstance(principal, dict) or principal.get("kind") != "owner" or _id_problem(principal.get("id"), "principal"):
            raise Refusal("only the owner keeps, changes or drops an audience")
        campaign, scope = self._scope(client_id, run_id)
        existing = self.store.get(client_id, AUDIENCE_SET_KIND, self._set_id(run_id))
        if existing is None:
            raise Refusal("there is no proposed audience set for this campaign; propose audiences first")
        prior = existing["body"]
        proposed = prior.get("audiences") or []
        by_tag = {item["tag"]: item for item in proposed}
        if not isinstance(decisions, (list, tuple)) or not decisions:
            raise Refusal("give one keep, change or drop decision for each proposed audience")
        allowed = {"tag", "decision", "new_tag", "name", "angle", "button"}
        answered = {}
        for number, decision in enumerate(decisions, 1):
            if not isinstance(decision, dict):
                raise Refusal(f"decision {number} must be an object")
            extra = sorted(set(decision) - allowed)
            if extra:
                raise Refusal(f"decision {number} carries fields this feature does not take: {', '.join(extra)}")
            tag, choice = decision.get("tag"), decision.get("decision")
            if tag not in by_tag:
                raise Refusal(f"decision {number} names {tag!r}, which is not a proposed audience")
            if tag in answered:
                raise Refusal(f"decision {number} names {tag!r} twice")
            if choice not in ("keep", "change", "drop"):
                raise Refusal(f"decision for {tag!r} must be keep, change or drop, not {choice!r}")
            fields = ("new_tag", "name", "angle", "button")
            if choice == "drop" and any(decision.get(key) is not None for key in fields):
                raise Refusal(f"a dropped audience ({tag!r}) carries no changes")
            if choice == "keep" and any(decision.get(key) is not None for key in fields):
                raise Refusal(f"a kept audience ({tag!r}) is unchanged; use change to alter it")
            if choice == "change" and not any(decision.get(key) is not None for key in fields):
                raise Refusal(f"a change to {tag!r} names at least one of new_tag, name, angle or button")
            answered[tag] = decision
        missing = [tag for tag in by_tag if tag not in answered]
        if missing:
            raise Refusal("every proposed audience must be kept, changed or dropped; not decided: " + ", ".join(missing))
        kept, dropped, changed = [], [], []
        for before in proposed:
            decision = answered[before["tag"]]
            if decision["decision"] == "drop":
                dropped.append(before["tag"])
                continue
            if decision["decision"] == "keep":
                kept.append(copy.deepcopy(before))
                continue
            updated = copy.deepcopy(before)
            if decision.get("new_tag") is not None:
                updated["tag"] = decision["new_tag"]
            if decision.get("name") is not None:
                updated["name"] = decision["name"]
            if decision.get("angle") is not None:
                updated["angle"] = decision["angle"]
            elif decision.get("name") is not None and before.get("angle") == before.get("name"):
                updated["angle"] = decision["name"]
            if decision.get("button") is not None:
                updated["button"] = decision["button"]
            elif decision.get("name") is not None and before.get("button") == before.get("name"):
                updated["button"] = decision["name"]
            updated["for_whom"] = f"For {updated['name']}."
            kept.append(updated)
            changed.append(before["tag"])
        if not kept:
            raise Refusal("keep at least one audience; nothing is planned or built from an empty set")
        category = prior.get("restricted_category")
        if self.intake is not None:
            offer_record = self.intake.offer(client_id, run_id)
            if isinstance(offer_record, dict) and isinstance(offer_record.get("body"), dict):
                category = self._restricted(client_id, run_id, offer_record["body"],
                                            self._rules(client_id, run_id)) or category
        seen_tags, seen_keys = set(), set()
        for audience in kept:
            problems = rules.audience_problems(audience, category)
            if problems:
                raise Refusal(f"audience {audience.get('tag')!r} is refused: " + "; ".join(problems))
            if audience["tag"] in seen_tags:
                raise Refusal(f"two kept audiences share the tag {audience['tag']!r}")
            seen_tags.add(audience["tag"])
            key = rules.page_key_for(audience["tag"])
            if key in seen_keys:
                raise Refusal(f"two kept audiences give the same page key {key!r}")
            seen_keys.add(key)
        if prior.get("status") == "confirmed":
            if prior.get("audiences") == kept and sorted(prior.get("dropped") or []) == sorted(dropped):
                return existing
            raise Refusal("the audience set is already confirmed; it was not changed")
        body = {"schema_version": "1.0", "status": "confirmed", "request": prior.get("request"),
                "audiences": kept, "dropped": dropped, "changed": changed,
                "left_out": prior.get("left_out") or [], "restricted_category": category,
                "proposed_at": prior.get("proposed_at"), "confirmed_at": self._at(),
                "confirmed_by": {"kind": "owner", "id": principal["id"]}, "proposal_revision": existing["revision"]}
        record = records.new("stored_record", **scope, kind=AUDIENCE_SET_KIND, record_id=self._set_id(run_id),
                             revision=existing["revision"] + 1, body=body)
        with self.store.transaction(client_id):
            saved = self.store.put(AUDIENCE_SET_KIND, record)
        return saved

    # ---- 3. the page plan --------------------------------------------------------------------------------
    def _request_digest(self, client_id, run_id, campaign, set_record, audiences, *, promise_id, page_kind,
                        binding_id, principal, picture_approval_id, host, ad_match_brief, form_id):
        payload = {
            "client_id": client_id, "run_id": run_id, "offer_revision": campaign["offer_revision"],
            "promise_id": promise_id, "page_kind": page_kind, "binding_id": binding_id, "host": host,
            "principal": principal, "picture_approval_id": picture_approval_id,
            "ad_match_brief": ad_match_brief, "form_id": form_id,
            "audiences": audiences, "dropped": set_record["body"].get("dropped") or [],
            "labels": self.label_rows,
        }
        return hashlib.sha256(records.canonical(payload).encode("utf-8")).hexdigest()

    def _addresses(self, client_id, binding_id):
        """(host, connected, say): the bound domain name, whether F02's report says it is connected, and its own
        next-step wording for a domain that is not connected."""
        host, connected, say = None, "unknown", None
        if self.access is not None:
            binding = self.access.binding(client_id, binding_id)
            report = self.access.report(client_id, binding_id)
            if not isinstance(binding, dict):
                raise Refusal(f"the binding {binding_id!r} is not stored for this client")
            host = binding.get("domain")
            if isinstance(report, dict) and isinstance(report.get("domain"), dict):
                connected = report["domain"].get("connected") or "unknown"
                say = report["domain"].get("next_step")
        if host is not None and (not isinstance(host, str) or not rules.HOST.match(host)):
            raise Refusal(f"the bound domain {host!r} is not a plain domain name")
        return host, connected, say

    def build_plan(self, client_id, run_id, *, promise_id, binding_id, page_kind="opt_in", principal=None,
                   picture_approval_id=None, ad_match_brief=None, form_id=None):
        """Build the plan for every kept audience and store it as the `page_plan` stored record.

        The same request returns the plan already stored (nothing is built twice). A plan that names a
        test with fewer than two stored passing page revisions, or a pair without both look receipts, is
        refused and never stored.
        """
        client_id = _named(client_id)
        campaign, scope = self._scope(client_id, run_id)
        for value, what in ((promise_id, "promise"), (binding_id, "binding"), (picture_approval_id, "approval"),
                            (form_id, "form")):
            if value is not None or what in ("promise", "binding"):
                bad = _id_problem(value, what)
                if bad:
                    raise Refusal(bad)
        if page_kind not in LANDING_KINDS:
            raise Refusal(f"page_kind must be one of {', '.join(LANDING_KINDS)}, not {page_kind!r}")
        principal = dict(principal) if principal is not None else {"kind": "engine", "id": "ufa.personas"}
        if principal.get("kind") not in PRINCIPAL_KINDS or _id_problem(principal.get("id"), "principal"):
            raise Refusal("the principal must be an owner, agent or engine with an id")
        if ad_match_brief is not None:
            records.check_shape("ad_match_brief", ad_match_brief)
        set_record, audiences = confirmed_set(self.store, client_id, run_id)
        offer_body = self._offer_body(client_id, run_id)["body"]
        rules_record = self._rules(client_id, run_id, required=True)
        category = self._restricted(client_id, run_id, offer_body, rules_record)
        if category:
            for audience in audiences:
                problems = rules.audience_problems(audience, category)
                if problems:
                    raise Refusal(f"audience {audience['tag']!r} is refused: " + "; ".join(problems))
        metric, quality_metric = rules_record["primary_record"], rules_record["quality_event"]
        temperature = campaign.get("visitor_temperature") or "cold"
        offer_revision = campaign["offer_revision"]
        host_value, connected, domain_say = self._addresses(client_id, binding_id)
        digest = self._request_digest(client_id, run_id, campaign, set_record, audiences, promise_id=promise_id,
                                      page_kind=page_kind, binding_id=binding_id, principal=principal,
                                      picture_approval_id=picture_approval_id, host=host_value,
                                      ad_match_brief=ad_match_brief, form_id=form_id)
        existing_plan = self.store.get(client_id, PLAN_KIND, self._plan_id(run_id))
        if existing_plan is not None:
            if existing_plan["body"].get("request_digest") == digest:
                self.verify_plan(client_id, run_id, existing_plan)
                return existing_plan
            raise Conflict("this campaign already has a page plan for another audience set or request; nothing was changed")

        skill71 = self._need(self.skill71, "skill71")
        experiments = self._need(self.experiments, "experiments")
        routes = self._need(self.routes, "routes")
        learning_ledger = self._need(self.learning_ledger, "learning_ledger")
        idea = learning_ledger.next_idea(client_id, page_kind, temperature)
        if idea == "B2" and not picture_approval_id:  # a paid picture is made only on the owner's yes; without one the next idea is tested
            idea = learning_ledger.next_idea(client_id, page_kind, temperature, not_possible=("B2",))
        if idea is None:
            raise Refusal("the learning ledger has no untested idea left for this page kind and visitor temperature")

        at = self._at()

        def run(module, action, target_kind, target_id, inputs, what):
            return self._run(module, action, target_kind, target_id, inputs, what, scope=scope,
                             binding_id=binding_id, principal=principal, digest=digest)

        # 1. The default page: version A only, the page that carries the one question.
        main_key = rules.DEFAULT_PAGE_KEY
        main_address = rules.page_address(host_value, main_key)
        main_inputs = {"page_key": main_key, "page_kind": page_kind, "promise_id": promise_id,
                       "offer_revision": offer_revision, "design_system": 2, "visitor_temperature": temperature,
                       "ad_match_brief": ad_match_brief, "form_id": form_id, "picture_limit": 0,
                       "picture_approval_id": None}
        main_details = run(skill71, "page.build", "page", f"{run_id}:{main_key}:A", main_inputs, "building the default page")
        main_rev = main_details["revision"]

        # 2. Each kept audience: version A, then version B as one named idea (D15).
        built, destination_pages = {}, [
            {"page_key": main_key, "address": main_address, "rules": {}, "state": "draft",
             "versions": [{"version": "A", "revision": main_rev, "page_id": None}]}]
        for audience in audiences:
            tag = audience["tag"]
            page_key = rules.page_key_for(tag)
            address = rules.page_address(host_value, page_key)
            a_inputs = dict(main_inputs, page_key=page_key)
            a_details = run(skill71, "page.build", "page", f"{run_id}:{page_key}:A", a_inputs,
                            f"building version A of the page for {audience['name']}")
            rev_a = a_details["revision"]
            reason = (f"Second angle for {audience['name']}: {audience['angle']}" if idea == "B0"
                      else f"Idea {idea} for {audience['name']}: {audience['angle']}")
            # Skill 71's builder takes a reason of exactly one sentence; a name or an angle may hold more
            reason = _clean(re.sub(r"[.!?]+([\"')”’]?)\s+", r"\1, ", reason.strip()).rstrip(".!?") + ".")
            b_inputs = {"page_key": page_key, "from_revision": rev_a, "idea": idea, "reason": reason,
                        "number_to_move": metric,
                        "picture_approval_id": picture_approval_id if idea == "B2" else None}
            b_details = run(skill71, "page.build_version_b", "page", f"{run_id}:{page_key}:B", b_inputs,
                            f"building version B of the page for {audience['name']}")
            rev_b = b_details["revision"]
            version_b = b_details.get("version_b")
            if not isinstance(version_b, dict):
                raise Refusal(f"version B of the page for {audience['name']} carries no Version B record; the pair is refused")
            built[tag] = {"tag": tag, "page_key": page_key, "name": audience["name"], "angle": audience["angle"],
                          "button": audience["button"], "for_whom": audience["for_whom"], "reason": audience["reason"],
                          "sources": audience["sources"], "address": address, "rev_a": rev_a, "rev_b": rev_b,
                          "a_details": a_details, "b_details": b_details, "version_b": version_b,
                          "visit": rules.visit_reference(tag, audience["angle"])}
            destination_pages.append({
                "page_key": page_key, "address": address, "rules": {"audience_tag": tag}, "state": "draft",
                "versions": [{"version": "A", "revision": rev_a, "page_id": None},
                             {"version": "B", "revision": rev_b, "page_id": None}]})

        # 3. The Destination (F21 owns it and is its only writer).
        destination_id = _bounded_id(run_id, "destination", prefix="dest")
        main_ref = main_address or main_key
        destination_inputs = {
            "destination_id": None, "promise_id": promise_id,
            "target": {"kind": "page", "ref": main_ref},
            "approved_tags": [a["tag"] for a in audiences], "default_page_key": main_key,
            "default_approval_id": None, "pages": destination_pages}
        destination_rev = run(routes, "destination.save", "destination", destination_id, destination_inputs,
                              "saving the campaign destination")["revision"]

        # 4. One registered test per kept audience (F40).
        for audience in audiences:
            info = built[audience["tag"]]
            page_key = info["page_key"]
            experiment_id = _bounded_id(run_id, page_key, "test", prefix="test")
            quality = {"metric": quality_metric, "window_days": QUALITY_POLICY["window_days"],
                       "max_loss_points": QUALITY_POLICY["max_loss_points"],
                       "min_mature_per_arm": QUALITY_POLICY["min_mature_per_arm"]}
            test_inputs = {
                "page_key": page_key, "baseline_revision": info["rev_a"], "challenger_revision": info["rev_b"],
                "version_b": info["version_b"], "metric": metric, "min_gain_points": MIN_GAIN_POINTS,
                "target_total": STOPPING_RULE["target_total"], "min_days": STOPPING_RULE["min_days"],
                "max_enrollment_days": STOPPING_RULE["max_enrollment_days"],
                "outcome_window_days": OUTCOME_WINDOW_DAYS, "baseline_rate": None, "spend_limit": None,
                "quality": quality}
            test_details = run(experiments, "test.register", "experiment", experiment_id, test_inputs,
                               f"registering the test on the page for {audience['name']}")
            info["experiment_id"] = test_details["experiment_id"]
            info["test_inputs"] = copy.deepcopy(test_inputs)

        # 5. The one question on the default page only (F22 adds it, as plain links, no script).
        choices = []
        for audience in audiences:
            info = built[audience["tag"]]
            if info["address"] is not None:
                choices.append({"tag": info["tag"], "label": info["button"],
                                "address": rules.question_address(info["address"], info["tag"])})
        question = {"for_page_key": main_key, "question": rules.QUESTION_TEXT, "choices": choices, "added": False,
                    "revision": None, "why_not": None, "quiz_offered": False}
        if len(choices) == len(audiences) and len(choices) >= 2:
            question_inputs = {"page_key": main_key, "version": "A", "revision": main_rev,
                               "question": rules.QUESTION_TEXT,
                               "choices": [{"label": c["label"], "address": c["address"]} for c in choices]}
            q_details = run(skill71, "page.add_question", "page", f"{run_id}:{main_key}:A", question_inputs,
                            "adding the one question to the default page")
            question["added"] = bool(q_details.get("added"))
            question["why_not"] = q_details.get("why_not")
            question["revision"] = q_details.get("revision") if question["added"] else None
            question["quiz_offered"] = not question["added"]
            if question["added"]:  # the destination names the revision that carries the question
                main_rev = question["revision"]
                destination_pages[0]["versions"][0]["revision"] = main_rev
                destination_rev = run(routes, "destination.save", "destination", destination_id,
                                      dict(destination_inputs, destination_id=destination_id, pages=destination_pages),
                                      "saving the default page's revision with the question")["revision"]
        elif len(audiences) < 2:
            question["why_not"] = "A question needs at least two audience pages; only one audience is kept."
        else:
            question["why_not"] = "Each audience page needs its own address first: connect a domain in Convert & Flow settings."

        # 6. The links: each page's own address, its approved tag, confirmed platform labels and the visit reference.
        tagged_links, links = [], []
        for audience in audiences:
            info = built[audience["tag"]]
            if info["address"] is None:
                continue
            for place in rules.PLACES:
                carried, left_off = rules.link_labels(self.label_rows, place)
                address = rules.tagged_address(info["address"], info["tag"], info["visit"]["value"], carried)
                tagged_links.append({"page_key": info["page_key"], "audience_tag": info["tag"], "place": place,
                                     "address": address, "labels": carried, "labels_left_off": left_off})
                links.append(records.check_shape("link", {"page_key": info["page_key"], "audience_tag": info["tag"],
                                                          "place": place, "address": address}))

        set_up_steps = []
        if connected != "yes" or host_value is None:
            say = _clean(domain_say or CONNECT_DOMAIN_SAY)
            set_up_steps.append({"step": "connect_domain", "say": say, "why": CONNECT_DOMAIN_WHY})

        plan_audiences = []
        for audience in audiences:
            info = built[audience["tag"]]
            plan_audiences.append({
                "tag": info["tag"], "page_key": info["page_key"], "name": info["name"], "angle": info["angle"],
                "button": info["button"], "for_whom": info["for_whom"], "reason": info["reason"],
                "sources": copy.deepcopy(info["sources"]), "page_address": info["address"],
                "visit_reference": info["visit"],
                "page_revisions": {
                    "A": {"record_id": f"{run_id}:{info['page_key']}:A", "revision": info["rev_a"],
                          "html_file": info["a_details"]["html_file"],
                          "look_receipt": copy.deepcopy(info["a_details"]["look_receipt"])},
                    "B": {"record_id": f"{run_id}:{info['page_key']}:B", "revision": info["rev_b"],
                          "html_file": info["b_details"]["html_file"],
                          "look_receipt": copy.deepcopy(info["b_details"]["look_receipt"]),
                          "version_b": copy.deepcopy(info["version_b"])},
                },
                "test": {"experiment_id": info["experiment_id"], "page_key": info["page_key"],
                         "route": {"destination_id": destination_id, "page_key": info["page_key"]},
                         "idea": info["version_b"]["idea"], "version_b": copy.deepcopy(info["version_b"]),
                         "metric": info["test_inputs"]["metric"],
                         "quality_metric": info["test_inputs"]["quality"]["metric"],
                         "min_gain_points": info["test_inputs"]["min_gain_points"],
                         "target_total": info["test_inputs"]["target_total"],
                         "min_days": info["test_inputs"]["min_days"],
                         "max_enrollment_days": info["test_inputs"]["max_enrollment_days"],
                         "outcome_window_days": info["test_inputs"]["outcome_window_days"],
                         "baseline_rate": info["test_inputs"]["baseline_rate"],
                         "spend_limit": info["test_inputs"]["spend_limit"],
                         "quality": copy.deepcopy(info["test_inputs"]["quality"])},
                "question_link": (rules.question_address(info["address"], info["tag"])
                                  if info["address"] is not None else None),
            })
        restricted_block = {
            "marked": bool(category), "category": category, "age_gender_split": False,
            "why": rules.RESTRICTED_WHY.format(category=category) if category else None,
        }
        main_record = self._need(self.history, "history").page_revision(client_id, run_id, f"{run_id}:{main_key}:A", revision=main_rev)
        if main_record is None:
            raise Refusal(f"the default page's revision {main_rev} is not stored, so the plan is refused")
        main_body = main_record["body"]
        plan_body = {
            "schema_version": "1.0", "run_id": run_id, "promise_id": promise_id, "offer_revision": offer_revision,
            "page_kind": page_kind, "visitor_temperature": temperature, "request_digest": digest,
            "generated_at": at,
            "confirmed_audience_set": {"record_id": set_record["record_id"], "revision": set_record["revision"],
                                       "confirmed_at": set_record["body"].get("confirmed_at")},
            "default_page": {
                "page_key": main_key, "address": main_address,
                "page_revision": {"record_id": f"{run_id}:{main_key}:A", "revision": main_rev,
                                  "html_file": main_body["html_file"],
                                  "look_receipt": copy.deepcopy(main_body["look_receipt"]),
                                  "needs_look": main_body["needs_look"]},
            },
            "audiences": plan_audiences,
            "destination": {"destination_id": destination_id, "revision": destination_rev,
                            "approved_tags": [a["tag"] for a in audiences], "default_page_key": main_key},
            "address_note": ADDRESS_NOTE if host_value else None,
            "links": links,
            "tagged_links": tagged_links,
            "question": question,
            "platform_labels": rules.platform_labels(self.label_rows),
            "restricted_offer": restricted_block,
            "set_up_steps": set_up_steps,
            "no_result_note": NO_RESULT_NOTE,
        }
        record = records.new("stored_record", **scope, kind=PLAN_KIND, record_id=self._plan_id(run_id),
                             revision=1, body=plan_body)
        self.verify_plan(client_id, run_id, record)
        with self.store.transaction(client_id):
            kept = self.store.put(PLAN_KIND, record)
        return kept

    # ---- 4. the plan is offered only when it holds up ------------------------------------------------
    def _host(self):
        """The workspace file access the store (F04) or the history module (F39) was given."""
        host = getattr(self.history, "host", None) or getattr(self.store, "host", None)
        if host is None or not callable(getattr(host, "fetch_file", None)):
            raise Refusal("the stored page words cannot be read: no workspace file access is connected to "
                          "this feature, so the pair's word scope cannot be checked")
        return host

    def _page_words(self, host, client_id, run_id, body, page_key, version):
        """The stored HTML of one page revision as text; a refusal when it cannot be read."""
        path = body.get("html_file")
        if not isinstance(path, str) or not path:
            raise Refusal(f"page {page_key} version {version} names no stored page file, so its words cannot be read")
        try:
            raw = host.fetch_file(client_id, run_id, path)
        except (Refusal, OSError, ValueError, KeyError) as exc:
            raise Refusal(f"the stored page words of page {page_key} version {version} cannot be read: {exc}") from None
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw).decode("utf-8", errors="replace")
        if isinstance(raw, str):
            return raw
        raise Refusal(f"the stored page words of page {page_key} version {version} cannot be read")

    def verify_plan(self, client_id, run_id, plan):
        """Refuse a plan whose tests do not name two stored revisions, whose pair lacks both passing look
        receipts, or whose two stored pages differ in words outside the part the one named idea names.
        Returns True when the plan holds; raises Refusal with the reason otherwise."""
        client_id = _named(client_id)
        body = plan.get("body") if isinstance(plan, dict) and plan.get("kind") == PLAN_KIND else plan
        if not isinstance(body, dict):
            raise Refusal("the page plan is not readable")
        audiences = body.get("audiences") or []
        if not audiences:
            raise Refusal("a page plan that keeps no audience is refused")
        destination_id = (body.get("destination") or {}).get("destination_id")
        history = self._need(self.history, "history")
        for audience in audiences:
            page_key = audience.get("page_key") or rules.page_key_for(audience.get("tag"))
            revisions = audience.get("page_revisions") or {}
            stored = {}
            for version in ("A", "B"):
                ref = revisions.get(version) or {}
                revision = ref.get("revision")
                record_id = ref.get("record_id") or f"{run_id}:{page_key}:{version}"
                if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
                    raise Refusal(f"the test on page {page_key} does not name a stored version {version}")
                found = history.page_revision(client_id, run_id, record_id, revision=revision)
                if found is None:
                    raise Refusal(f"the test on page {page_key} names two stored revisions; only one stored "
                                  f"revision was found (version {version} revision {revision} is not stored)")
                if found["body"].get("page_key") != page_key or found["body"].get("version") != version:
                    raise Refusal(f"the stored revision {record_id} is not page {page_key} version {version}")
                stored[version] = found
            a_body, b_body = stored["A"]["body"], stored["B"]["body"]
            test = audience.get("test") or {}
            experiment_id = test.get("experiment_id")
            if not isinstance(experiment_id, str) or not experiment_id:
                raise Refusal(f"page {page_key} names no registered test")
            experiment = self.store.get(client_id, "experiment", experiment_id)
            if experiment is None and self.experiments is not None:
                candidate = self.experiments.active_test(client_id, run_id, page_key)
                if isinstance(candidate, dict) and candidate.get("experiment_id") == experiment_id:
                    experiment = candidate
            if experiment is None:
                raise Refusal(f"the test {experiment_id} on page {page_key} is not stored, so the plan is refused")
            if experiment.get("route") != {"destination_id": destination_id, "page_key": page_key}:
                raise Refusal(f"the registered test on page {page_key} does not cover that page only")
            if experiment.get("baseline") != {"version": "A", "revision": revisions["A"]["revision"]}:
                raise Refusal(f"the registered test on page {page_key} does not name version A revision "
                              f"{revisions['A']['revision']}")
            if experiment.get("challenger") != {"version": "B", "revision": revisions["B"]["revision"]}:
                raise Refusal(f"the registered test on page {page_key} does not name version B revision "
                              f"{revisions['B']['revision']}")
            if not b_body.get("version_b") or experiment.get("version_b") != b_body.get("version_b"):
                raise Refusal(f"version B of page {page_key} carries no Version B record that the test names")
            idea = b_body["version_b"].get("idea")
            if test.get("idea") is not None and test["idea"] != idea:
                raise Refusal(f"the test on page {page_key} names idea {test['idea']!r}, not the idea version B was built from")
            if idea == "B0":
                changed = rules.changed_beyond_the_words(a_body, b_body)
                if changed:
                    raise Refusal(f"the first test on page {page_key} may change only the words of the hero, one "
                                  f"statement band and the form headline; version B also changes: {', '.join(changed)}")
            host = self._host()
            a_html = self._page_words(host, client_id, run_id, a_body, page_key, "A")
            b_html = self._page_words(host, client_id, run_id, b_body, page_key, "B")
            if not rules.page_word_parts(a_html) or not rules.page_word_parts(b_html):
                raise Refusal(f"the stored page words of page {page_key} cannot be read, so version B's word "
                              f"scope cannot be checked")
            beyond = rules.words_beyond_the_idea(idea, a_html, b_html)
            if beyond:
                if idea == "B0":
                    raise Refusal(f"the first test on page {page_key} may change only the words of the hero, one "
                                  f"statement band and the form headline; version B also changes the words in: "
                                  f"{', '.join(beyond)}")
                raise Refusal(f"version B on page {page_key} is idea {idea}, which allows only "
                              f"{rules.IDEA_WORD_SCOPES.get(idea, 'the part it names')}; it also changes the words in: "
                              f"{', '.join(beyond)}")
            for version, part in (("A", a_body), ("B", b_body)):
                receipt = part.get("look_receipt")
                if not isinstance(receipt, dict) or receipt.get("status") != "passed" or part.get("needs_look"):
                    raise Refusal(f"page {page_key} version {version} has no passing look receipt; a pair "
                                  f"without both is refused")
        return True
