"""F06 - Offer and audience intake: the `intake` module of the engine.

The offer lives in one versioned stored record of the kind `offer` (record_id `<run_id>:offer`),
whose revision is the campaign's `offer_revision`. Every fact in it carries the document or address
it came from. Facts read from a website wait `unconfirmed` (or `old`) until the owner confirms or
corrects them; only the owner's answers, client overrides, the approved Skill 55 product bio and the
workforce interview answers are `confirmed` at once.

Entry points:
    handle(command)                 the two frozen actions: offer.read_profile, offer.scan_page
    offer(client_id, run_id)        the stored `offer` record (the Intake interface)

Reading the sources before asking anything:
    read_profile(client_id, run_id)      Skill 55's product bio and the workforce interview, from
                                         the run folder (`profile/product-bio.json`,
                                         `profile/workforce-interview-answers.md`) through the host
    scan_site(client_id, run_id, address)  the site's home page and up to MAX_PAGES - 1 pages it
                                         links to on the same site, plain HTTPS, robots respected

Asking one question at a time, and the owner's answers:
    next_question(client_id, run_id)     the one most important missing fact, or None
    answer(client_id, run_id, name, value)      the owner's answer (confirmed)
    override(client_id, run_id, name, value)    a client override (confirmed, wins over every source)
    confirm(client_id, run_id, name, value=None)  the owner confirms or corrects a scanned fact
    missing_sources(client_id, run_id)   every fact looked for and not found, with where it was looked
    correct_date(client_id, run_id, new_date, old_date=None)  a date correction followed to every
                                         fact and term that mentions the old date (F06-A1)
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

from . import rules, website

BIO_PATH = "profile/product-bio.json"
INTERVIEW_PATH = "profile/workforce-interview-answers.md"
SOURCE_NOTES = ("product_bio", "workforce_interview")
NONE_WORDS = ("none", "none yet", "no", "n/a", "not applicable", "nothing")
CORE_QUESTIONS = (
    ("offer_name", "What are you offering? Give the offer's name."),
    ("primary_action", "What should a person do next?"),
    ("quality_outcome", "What result shows the offer worked?"),
    ("terms", "What terms apply to this offer? Say none when there are none."),
    ("start_date", "When does the offer start? Give a date as YYYY-MM-DD, or say none."),
)
CORE_NAMES = tuple(name for name, _ in CORE_QUESTIONS)
# How one workforce-interview answer id becomes an intake fact, and how Skill 55's bio maps.
INTERVIEW_FACTS = {
    "company_name": "business_name",
    "what_you_sell": "offer_description",
    "ideal_customer": "audience_profile",
    "unique_differentiator": "differentiator",
    "customer_feeling": "customer_feeling",
    "brand_descriptors": "brand_descriptors",
    "brand_evokes": "brand_evokes",
    "brand_voice": "tone_of_writing",
    "brand_primary_color": "brand_colour",
    "brand_logo": "logo",
}
BIO_FACTS = {"product_name": "offer_name", "product_description": "offer_description"}
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
RESTRICTED = ("housing", "employment", "financial", "other")
RETRY = {"stale_revision": "after_fresh_diff", "conflict": "after_fresh_diff", "not_authorized": "after_owner",
         "unavailable": "same_request"}


def _now_utc():
    return datetime.now(timezone.utc)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _answer_values(text):
    """{QID: answer} from the workforce interview answers file (one `**QID:**` block per answer)."""
    found, qid, lines = {}, None, []

    def flush():
        if qid is not None:
            answer = " ".join(l.strip() for l in lines if l.strip()).strip()
            if answer:
                found[qid] = answer

    for raw in (text or "").splitlines():
        line = raw.strip().lstrip(">").strip()
        match = re.match(r"^\*\*(QID|Q|A|Logged):\*\*\s*(.*)$", line)
        if match:
            field, rest = match.groups()
            if field == "QID":
                flush()
                qid, lines = rest.strip(), []
            elif field == "A":
                lines.append(rest)
            continue
        if line == "---":
            continue
        if qid is not None and lines:  # a wrapped answer line
            lines.append(line)
    flush()
    return found


class Intake:
    """The intake module. `store` is the F04 store (or its stand-in), `host` the F02/F57 host."""

    module = "intake"

    def __init__(self, store, host=None, *, now=_now_utc, fetch=None, max_pages=website.MAX_PAGES,
                 time_limit=website.TIME_LIMIT):
        self.store, self.host, self.now = store, host, now
        self.fetch = fetch or website.default_fetch
        self.max_pages, self.time_limit = max_pages, time_limit

    # ---- reading the offer -------------------------------------------------------------------------
    def _record_id(self, run_id):
        return f"{run_id}:offer"

    def offer(self, client_id, run_id):
        """The stored_record of kind `offer` as it stands now, or None."""
        _named(client_id)
        return self.store.get(client_id, "offer", self._record_id(run_id))

    def _facts(self, client_id, run_id):
        record = self.offer(client_id, run_id)
        return copy.deepcopy(record["body"]["facts"]) if record else []

    def _scope(self, client_id, run_id, command=None):
        if command is not None:
            return command["workspace_id"], command["location_id"]
        campaign = self.store.get(client_id, "campaign", run_id)
        if not campaign:
            raise Refusal("the campaign for this run is not stored, so the offer cannot be kept yet")
        return campaign["workspace_id"], campaign["location_id"]

    # ---- what the record says ------------------------------------------------------------------------
    @staticmethod
    def _confirmed(facts, name):
        return next((f for f in facts if f["name"] == name and f["state"] == "confirmed"), None)

    def _body(self, run_id, facts):
        def text(name, none_words=()):
            found = self._confirmed(facts, name)
            if not found:
                return None
            value = found["value"].strip()
            return None if value.lower().strip(" .!") in none_words else value

        name = text("offer_name", NONE_WORDS) or text("business_name", NONE_WORDS)
        if not name:
            host = next((urlsplit(f["source"]).hostname for f in facts if str(f["source"]).startswith("https://")), None)
            name = host or run_id
        explicit = self._confirmed(facts, "restricted_category")
        if explicit:
            value = explicit["value"].strip().lower()
            category = value if value in RESTRICTED else None
        else:
            words = [name] + [f["value"] for f in facts if f["name"] in (
                "business_name", "offer_description", "what_you_sell", "product_or_offer", "industry")]
            category = rules.restricted_category(*words)
        primary, outcome, terms = text("primary_action"), text("quality_outcome"), text("terms", NONE_WORDS)
        asked = all(self._confirmed(facts, core) for core in CORE_NAMES)
        settled = all(f["state"] == "confirmed" for f in facts if f["name"] not in SOURCE_NOTES)
        return records.check_shape("offer", {
            "name": rules.line(name), "facts": [dict(f) for f in facts],
            "primary_action": rules.line(primary) if primary else None,
            "quality_outcome": rules.line(outcome) if outcome else None,
            "terms": terms, "restricted_category": category, "confirmed": bool(asked and settled),
        })

    def _save(self, client_id, run_id, facts, *, command=None):
        """Store the next revision of the offer when anything changed, and keep the campaign's
        `offer_revision` on the same number as the offer record's revision."""
        workspace_id, location_id = self._scope(client_id, run_id, command)
        existing = self.offer(client_id, run_id)
        body = self._body(run_id, facts)
        with self.store.transaction(client_id):
            if existing and records.canonical(existing["body"]) == records.canonical(body):
                kept = existing
            else:
                revision = (existing["revision"] if existing else 0) + 1
                record = records.new("stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                                     run_id=run_id, kind="offer", record_id=self._record_id(run_id), revision=revision, body=body)
                kept = self.store.put("offer", record)
            campaign = self.store.get(client_id, "campaign", run_id)
            if campaign and campaign.get("offer_revision") != kept["revision"]:
                self.store.put("campaign", records.check("campaign", dict(campaign, revision=campaign["revision"] + 1,
                                                                          offer_revision=kept["revision"])))
        return kept

    # ---- reading the existing profile before asking anything -------------------------------------------
    def _profile_file(self, client_id, run_id, path):
        if self.host is None:
            return None
        try:
            return self.host.fetch_file(client_id, run_id, path).decode("utf-8", "replace")
        except NotAvailable:
            return None

    def read_profile(self, client_id, run_id):
        """Facts from the approved Skill 55 product bio and the workforce interview, read before anything
        is asked. A source that is not there surfaces as a `not_found` fact naming where it was looked."""
        _named(client_id)
        found, notes = [], []
        bio = self._profile_file(client_id, run_id, BIO_PATH)
        bio_facts = []
        if bio is not None:
            try:
                data = json.loads(bio)
            except ValueError:
                data = None
            if isinstance(data, dict):
                for key, name in BIO_FACTS.items():
                    value = data.get(key)
                    if isinstance(value, str) and value.strip():
                        bio_facts.append(rules.check_fact(rules.make_fact(name, value.strip(), rules.BIO_SOURCE, "confirmed")))
        if bio_facts:
            found += bio_facts
        else:
            notes.append(rules.not_found("product_bio", rules.BIO_SOURCE))

        interview = self._profile_file(client_id, run_id, INTERVIEW_PATH)
        interview_facts = []
        if interview is not None:
            answers = _answer_values(interview)
            for qid, name in INTERVIEW_FACTS.items():
                value = answers.get(qid)
                if value:
                    interview_facts.append(rules.check_fact(rules.make_fact(name, value.strip(), rules.INTERVIEW_SOURCE, "confirmed")))
        if interview_facts:
            found += interview_facts
        else:
            notes.append(rules.not_found("workforce_interview", rules.INTERVIEW_SOURCE))

        existing = self._facts(client_id, run_id)
        if found or existing:
            kept = self._save(client_id, run_id, rules.merge_facts(existing, found + notes))
            return kept["body"]["facts"]
        return [dict(f) for f in notes]

    # ---- the website scan ----------------------------------------------------------------------------
    def scan_site(self, client_id, run_id, address, *, command=None):
        """The home page and a small fixed number of same-site pages it links to, stored unconfirmed."""
        _named(client_id)
        if not isinstance(address, str) or not address.startswith("https://"):
            raise Refusal("give the business's web address as an https address")
        result = website.scan_site(address, self.fetch, now=self.now, time_limit=self.time_limit, max_pages=self.max_pages)
        if result["facts"]:
            kept = self._save(client_id, run_id, rules.merge_facts(self._facts(client_id, run_id), result["facts"]), command=command)
            result = dict(result, revision=kept["revision"])
        return result

    def scan_page(self, client_id, run_id, address, own_site, *, command=None):
        """Read one page. `own_site` false keeps only the order and kind of its sections."""
        _named(client_id)
        result = website.scan_page(address, own_site, self.fetch, now=self.now, time_limit=self.time_limit)
        if own_site and result["facts"]:
            kept = self._save(client_id, run_id, rules.merge_facts(self._facts(client_id, run_id), result["facts"]), command=command)
            result = dict(result, revision=kept["revision"])
        return result

    # ---- answers, overrides, confirmations ------------------------------------------------------------
    def _typed(self, client_id, run_id, name, value, source, *, command=None):
        _named(client_id)
        if not isinstance(name, str) or not ID.match(name):
            raise Refusal(f"{name!r} is not a fact name")
        if not isinstance(value, str) or not value.strip():
            raise Refusal("give the value as plain words")
        fact = rules.check_fact(rules.make_fact(name, value.strip(), source, "confirmed"))
        facts = rules.merge_facts(self._facts(client_id, run_id), [fact])
        return self._save(client_id, run_id, facts, command=command)

    def answer(self, client_id, run_id, name, value, *, command=None):
        """The owner's answer to one question: confirmed, and wins over any other source."""
        return self._typed(client_id, run_id, name, value, rules.OWNER_SOURCE, command=command)

    def clear(self, client_id, run_id, name, *, command=None):
        """Take the owner's confirmed answer to one question out of the offer; the question is open again."""
        _named(client_id)
        facts = [f for f in self._facts(client_id, run_id) if not (f["name"] == name and f["state"] == "confirmed")]
        return self._save(client_id, run_id, facts, command=command)

    def override(self, client_id, run_id, name, value, *, command=None):
        """A client override for one fact: confirmed, and wins over every source."""
        return self._typed(client_id, run_id, name, value, rules.OVERRIDE_SOURCE, command=command)

    def confirm(self, client_id, run_id, name, value=None, *, command=None):
        """The owner confirms every fact of this name as it stands, or corrects it to `value`."""
        _named(client_id)
        facts = self._facts(client_id, run_id)
        mine = [f for f in facts if f["name"] == name]
        if not mine:
            raise Refusal(f"there is nothing called {name!r} to confirm")
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise Refusal("give the corrected value as plain words")
            corrected = rules.check_fact(rules.make_fact(name, value.strip(), rules.OWNER_SOURCE, "confirmed"))
            updated, placed = [], False
            for fact in facts:
                if fact["name"] == name:
                    if not placed:
                        updated.append(corrected)
                        placed = True
                else:
                    updated.append(fact)
            return self._save(client_id, run_id, updated, command=command)
        updated = []
        for fact in facts:
            if fact["name"] == name:
                if fact["state"] == "not_found":
                    raise Refusal(f"{name!r} was not found; give its value, or say none")
                updated.append(rules.check_fact(dict(fact, state="confirmed")))
            else:
                updated.append(fact)
        return self._save(client_id, run_id, updated, command=command)

    # ---- missing information, one question at a time ----------------------------------------------------
    def missing_sources(self, client_id, run_id):
        """Every fact looked for and not found, with the address or document where it was looked for."""
        _named(client_id)
        return [dict(f) for f in self._facts(client_id, run_id) if f["state"] == "not_found"]

    def next_question(self, client_id, run_id):
        """The single most important missing fact as {"name", "question", "why"}, or None when all is known."""
        _named(client_id)
        facts = self._facts(client_id, run_id)
        for name, question in CORE_QUESTIONS:
            if self._confirmed(facts, name):
                continue
            if name == "offer_name":
                seen = [f["value"] for f in facts if f["name"] == "product_or_offer" and f["value"] != rules.NOT_FOUND]
                if seen:
                    question = rules.line(question + " We saw on the site: " + "; ".join(seen[:3]) + ".")
            return {"name": name, "question": question, "why": "missing"}
        for fact in facts:
            if fact["name"] in SOURCE_NOTES or fact["state"] == "confirmed":
                continue
            if fact["state"] == "not_found":
                question = f"We could not find {fact['name']} at {fact['source']}. What should it be? Say none if there is none."
            elif fact["state"] == "old":
                question = f"{fact['name']} still says {fact['value']} from {fact['source']}, which may be out of date. Is it still right? Say yes, or give the right answer."
            else:
                question = f"We read {fact['name']} as {fact['value']} from {fact['source']}. Is that right? Say yes, or give the right answer."
            return {"name": fact["name"], "question": rules.line(question), "why": fact["state"]}
        return None

    # ---- a date correction, followed to every dependent reference (F06-A1) -----------------------------
    def correct_date(self, client_id, run_id, new_date, old_date=None, *, command=None):
        """The owner corrects the offer's date. Every fact, term or dependent reference that mentions
        the old date follows it; a scanned fact that referred to it is marked `old` for rechecking."""
        _named(client_id)
        new_day = rules.check_day(new_date)
        existing = self.offer(client_id, run_id)
        if not existing:
            raise Refusal("there is no offer yet, so there is no date to correct")
        facts = copy.deepcopy(existing["body"]["facts"])
        explicit = old_date is not None
        if old_date is None:
            start = self._confirmed(facts, "start_date")
            if not start or not re.search(r"\d{4}-\d{2}-\d{2}", start["value"]):
                raise Refusal("there is no start date like YYYY-MM-DD to correct; give the old date too")
            match = re.search(r"\d{4}-\d{2}-\d{2}", start["value"])
            old_date = match.group(0)
        old_day = rules.check_day(old_date)
        if old_day == new_day:
            return existing
        changed, updated = [], []
        for fact in facts:
            if fact["name"] == "start_date":
                if not explicit or rules.mentions_day(fact["value"], old_day):
                    updated.append(rules.check_fact(rules.make_fact("start_date", new_day.isoformat(), rules.OWNER_SOURCE, "confirmed")))
                    changed.append("start_date")
                else:
                    updated.append(fact)
                continue
            if rules.mentions_day(fact["value"], old_day):
                value = rules.replace_day(fact["value"], old_day, new_day)
                state = fact["state"] if fact["state"] in ("confirmed", "old") else "old"
                updated.append(rules.check_fact(dict(fact, value=value, state=state)))
                changed.append(fact["name"])
                continue
            updated.append(fact)
        if not changed:
            raise Refusal("no fact mentions that date, so there was nothing to follow")
        kept = self._save(client_id, run_id, updated, command=command)
        return kept

    # ---- the Intake module's actions --------------------------------------------------------------------
    def _now_text(self):
        return records.time_text(self.now())

    @staticmethod
    def _refused(command, exc, at):
        code = getattr(exc, "code", "invalid_input")
        return records.result_for(command, "refused", rules.line(str(exc)), at, failure_code=code,
                                  retry=RETRY.get(code, "never"),
                                  recovery_action=rules.line(str(exc) + " Correct it and send it again."))

    def handle(self, command):
        """Carry out one checked Command: offer.read_profile or offer.scan_page."""
        records.check("command", command)
        action = tables.actions().get(command["action"])
        if not action or action["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", self._now_text(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        at = self._now_text()
        client_id, run_id = command["client_id"], command["run_id"]
        try:
            if command["action"] == "offer.read_profile":
                facts = self.read_profile(client_id, run_id)
                details = {"facts": facts}
                record = self.offer(client_id, run_id)
                message = "Read what is already known about the offer."
            elif command["action"] == "offer.scan_page":
                asked = command["inputs"]
                result = self.scan_page(client_id, run_id, asked["address"], asked["own_site"], command=command)
                details = {"facts": result["facts"], "section_order": result["section_order"], "refused": result["refused"]}
                record = self.offer(client_id, run_id)
                message = "The page could not be read: " + result["refused"] if result["refused"] else action["words"] + ": done."
            else:
                return records.result_for(command, "refused", "This is not something this part can do.", at,
                                          failure_code="unsupported", recovery_action="Ask for it in another way.")
        except (Refusal, records.ContractError) as exc:
            return self._refused(command, exc, at)
        refs = [{"kind": "offer", "id": run_id, "revision": record["revision"]}] if record else []
        return records.result_for(command, "done", rules.line(message), at, details=details, object_refs=refs,
                                  observed_version=record["revision"] if record else None)
