"""F11 — Meta concept selection: the `skill48_selection` module of actions.json.

Two actions of the frozen actions.json:

    ads.propose  Rank the existing S1 overlay lines by fit to the confirmed offer (F06), the
                 playbook rules (F10) and the goal; offer the top ten and keep the full ranked
                 set in the run so the owner may swap any pick for a line from the full set.
    ads.choose   Keep the ads the owner picked and bind the chosen creative ids and their
                 revision to the owner's current human PICK-10 receipt (ad_selection.py).

The S1 overlays (`working/s1-overlays.md`) and their receipt (`working/checkpoints/s1-receipt.json`)
are the existing S1 overlay generator's output; this module only ranks and binds them. A
recommendation never writes `working/s1-selection.json`: only the owner's captured PICK-10 reply
does. Choosing re-checks that human receipt at the moment of action. A missing or worker-written
receipt, a duplicate, an id that was never offered or never picked, a receipt captured before
S1 changed, and an expired/revoked approval named on the command are all refused. Nothing here
sends an event, starts a child or spends money.

Failure path: a refusal or failure is a checked Result (`records.result_for`) with its failure
code, retry class and recovery step; a Command that breaks its contract raises
`records.ContractError` before anything runs.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NotAuthorized, NotAvailable, Refusal

MODULE = "skill48_selection"
SELECTION_COUNT = 10
OVERLAYS_PATH = "working/s1-overlays.md"
S1_RECEIPT_PATH = "working/checkpoints/s1-receipt.json"
SELECTION_PATH = "working/s1-selection.json"
AD_SET_PATH = "ads/ad-set.json"
OWNER_CHOICE_PATH = "ads/s1-selection.json"
RECEIPT_SOURCE = "owner_pick10"
APPROVAL_KINDS = tuple(validate.load("shapes.json")["$defs"]["approval_kind"]["enum"])
STOP_WORDS = frozenset((
    "the", "and", "for", "with", "that", "this", "your", "you", "from", "into", "are", "our", "will",
    "not", "but", "all", "can", "has", "have", "was", "were", "they", "them", "their", "its", "his",
    "her", "she", "him", "who", "what", "when", "where", "how", "why", "more", "most", "very", "just",
    "about", "over", "under", "then", "than", "also", "make", "made", "get", "got", "one", "two", "out",
    "use", "uses", "used", "new", "now", "today", "people", "person", "any", "each", "every", "own",
))


def _now_utc():
    return datetime.now(timezone.utc)


def _line(text, fallback="Done."):
    """One plain line: no newlines, at most 300 characters."""
    clean = re.sub(r"[\r\n]+", " ", str(text or "")).strip()
    clean = re.sub(r"\s{2,}", " ", clean)
    return (clean or fallback)[:300]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _parse_json(raw: bytes):
    """(value, None) or (None, why-it-is-not-readable)."""
    try:
        return json.loads(raw.decode("utf-8")), None
    except (ValueError, UnicodeDecodeError):
        return None, "is not readable JSON"


def overlay_texts(text: str) -> list:
    """The overlay lines in order, measured the same way ad_build_check.measure_overlays counts
    them: headers, blanks, rules and list marks are not content."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or set(line) <= {"-", "*", "_", "="}:
            continue
        match = re.match(r"^\d+[.)]\s+(.*)$", line)
        body = match.group(1) if match else line
        body = re.sub(r"^[-*]\s+", "", body).strip()
        if body:
            out.append(body)
    return out


def parse_reply(reply: str) -> list:
    """The overlay numbers in an owner's PICK-10 reply, de-duplicated in order; the same
    rules as ad_selection.parse_reply."""
    body = re.sub(r"(?i)^\s*pick\s*:?", "", reply).strip()
    nums = [int(n) for n in re.findall(r"\d+", body)]
    seen, out = set(), []
    for n in nums:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _tokens(text) -> set:
    return {word for word in re.findall(r"[a-z0-9]+", str(text or "").lower())
            if len(word) >= 3 and word not in STOP_WORDS}


def _matches(fit_word: str, line_word: str) -> bool:
    if fit_word == line_word:
        return True
    if len(fit_word) >= 4 and len(line_word) >= 4 and (
            fit_word.startswith(line_word) or line_word.startswith(fit_word)):
        return True
    return len(fit_word) >= 5 and len(line_word) >= 5 and fit_word[:5] == line_word[:5]


def _fit_line(promise_ids, score: int) -> str:
    named = ", ".join(str(promise) for promise in list(promise_ids)[:3])
    if len(promise_ids) > 3:
        named += " and others"
    if len(named) > 110:
        named = named[:107] + "..."
    if named:
        said = (f"Fits {named}: shares {score} word(s) with the goal and offer." if score
                else f"Fits {named}: next in the overlay order; no shared goal words.")
    else:
        said = (f"Fits the goal and offer: shares {score} word(s)." if score
                else "Next in the overlay order: shares no goal words.")
    return _line(said, "Fits the offer.")


def rank_overlays(texts, *, fit_words=(), promise_ids=(), offer_words=()) -> list:
    """Every overlay line in fit order: more shared words with the goal and offer first,
    then the S1 order. A pure function of its inputs."""
    corpus = list(fit_words) + list(offer_words)
    fit_tokens = set()
    for word in corpus:
        fit_tokens |= _tokens(word)
    ranked = []
    for index, text in enumerate(texts, 1):
        line_tokens = _tokens(text)
        score = sum(1 for token in fit_tokens
                    if any(_matches(token, word) for word in line_tokens))
        ranked.append({"overlay_index": index, "creative_id": f"creative-{index}", "overlay": text,
                       "score": score, "fit": _fit_line(promise_ids, score)})
    ranked.sort(key=lambda row: (-row["score"], row["overlay_index"]))
    return ranked


class Skill48Selection:
    """The `skill48_selection` module (interfaces.Module): handle(command) -> checked Result.

    `host` is the F01/F02 host; `intake` F06's confirmed offer; `playbooks` F10's rules;
    `authority` is the F03 check used when a Command names owner approvals."""

    module = MODULE

    def __init__(self, *, host, intake, playbooks, authority=None, now=None):
        self.host, self.intake, self.playbooks = host, intake, playbooks
        self.authority = authority
        self.now = now or _now_utc

    def _at(self) -> str:
        return records.time_text(self.now())

    # ---- checked Results -----------------------------------------------------------------------
    def _refused(self, command, message, *, failure_code="invalid_input", retry="never",
                 recovery_action=None, **more):
        return records.result_for(command, "refused", _line(message, "Refused."), self._at(),
                                  failure_code=failure_code, retry=retry,
                                  recovery_action=_line(recovery_action or "Correct the request and send it again."),
                                  **more)

    def _failed(self, command, message, *, failure_code="check_failed", retry="never",
                recovery_action=None, **more):
        return records.result_for(command, "failed", _line(message, "Failed."), self._at(),
                                  failure_code=failure_code, retry=retry,
                                  recovery_action=_line(recovery_action or "Read the message and fix it before trying again."),
                                  **more)

    def _done(self, command, message, details, *, object_refs, evidence=None, observed_version=None,
              prior_version=None):
        return records.result_for(command, "done", _line(message), self._at(), details=details,
                                  object_refs=list(object_refs), evidence=evidence,
                                  observed_version=observed_version, prior_version=prior_version)

    # ---- files of the run ----------------------------------------------------------------------
    def _keep_json(self, client_id, run_id, path, value) -> str:
        return self.host.keep_file(client_id, run_id, path, _json_bytes(value))

    def _read_json(self, client_id, run_id, path):
        """(value, problem). Absent: (None, 'missing'); unreadable: (None, why)."""
        try:
            raw = self.host.fetch_file(client_id, run_id, path)
        except NotAvailable:
            return None, "missing"
        value, problem = _parse_json(raw)
        if problem:
            return None, f"{path} {problem}"
        return value, None

    def _s1(self, command):
        """(state, None) or (None, refused_Result) for the current S1 overlay set."""
        client_id, run_id = command["client_id"], command["run_id"]
        try:
            overlay_raw = self.host.fetch_file(client_id, run_id, OVERLAYS_PATH)
        except NotAvailable:
            return None, self._refused(
                command, "The S1 overlays file working/s1-overlays.md is not in this run; produce the S1 overlays first.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Produce and attest the S1 overlays, then offer ideas again.")
        try:
            receipt_raw = self.host.fetch_file(client_id, run_id, S1_RECEIPT_PATH)
        except NotAvailable:
            return None, self._refused(
                command, "The S1 receipt working/checkpoints/s1-receipt.json is not in this run; the S1 overlays are not attested.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Produce and attest the S1 overlays with their receipt, then offer ideas again.")
        receipt, problem = _parse_json(receipt_raw)
        if problem or not isinstance(receipt, dict):
            return None, self._failed(
                command, f"The S1 receipt {problem or 'is not an object'}.",
                failure_code="check_failed",
                recovery_action="Correct working/checkpoints/s1-receipt.json so it attests the overlay set.")
        texts = overlay_texts(overlay_raw.decode("utf-8", "replace"))
        count = receipt.get("overlay_count")
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            return None, self._failed(
                command, "The S1 receipt carries no positive integer overlay_count.",
                failure_code="check_failed",
                recovery_action="Attest the S1 overlay count in working/checkpoints/s1-receipt.json.")
        if count != len(texts):
            return None, self._failed(
                command, f"The S1 receipt says overlay_count {count} but s1-overlays.md carries {len(texts)} line(s).",
                failure_code="check_failed",
                recovery_action="Re-measure s1-overlays.md and make the S1 receipt match the real file.")
        counts = receipt.get("word_counts")
        if counts is not None and (not isinstance(counts, list) or len(counts) != count):
            return None, self._failed(
                command, "The S1 receipt word_counts does not match the overlay count.",
                failure_code="check_failed",
                recovery_action="Attest one word count per overlay line in working/checkpoints/s1-receipt.json.")
        if count < SELECTION_COUNT:
            return None, self._refused(
                command, f"The S1 overlays carry {count} line(s); ten are needed to offer ten ideas.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Produce the full S1 overlay set before offering ideas.")
        return {"texts": texts, "count": count, "overlays_sha256": _sha256(overlay_raw),
                "s1_receipt_sha256": _sha256(receipt_raw), "receipt": receipt}, None

    # ---- F06 and F10 ---------------------------------------------------------------------------
    def _confirmed_offer(self, command):
        client_id, run_id = command["client_id"], command["run_id"]
        try:
            offer = self.intake.offer(client_id, run_id)
        except (NotAvailable, Refusal) as exc:
            return None, self._failed(
                command, f"The confirmed offer cannot be read: {exc}", failure_code="unavailable",
                recovery_action="Confirm the offer with intake, then offer ideas again.")
        if offer is None:
            return None, self._refused(
                command, "No offer is stored for this run; offer ideas after the offer is confirmed.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Confirm the offer with intake first.")
        try:
            records.check("stored_record", offer)
        except records.ContractError as exc:
            return None, self._failed(
                command, f"The stored offer is not a valid record: {exc}", failure_code="check_failed",
                recovery_action="Fix the stored offer record before offering ideas.")
        if (offer.get("client_id"), offer.get("run_id"), offer.get("kind")) != (client_id, run_id, "offer") \
                or offer["body"].get("confirmed") is not True:
            return None, self._refused(
                command, "The offer is not confirmed for this run; a recommendation needs the confirmed offer.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Confirm the offer with intake first.")
        return offer, None

    def _playbook(self, command):
        client_id, run_id = command["client_id"], command["run_id"]
        try:
            rules = self.playbooks.rules(client_id, run_id)
        except NotAvailable as exc:
            return None, self._failed(
                command, f"The playbook rules cannot be read: {exc}", failure_code="unavailable",
                recovery_action="Make the playbook rules answer for the run, then offer ideas again.")
        except Refusal as exc:
            return None, self._refused(
                command, f"The playbook rules refused this offer: {exc}", failure_code="check_failed",
                retry="after_owner",
                recovery_action="Fix the offer or the playbook rules, then offer ideas again.")
        if rules is None:
            return None, self._refused(
                command, "The playbook rules are not known for this run; offer ideas after the playbook is classified.",
                failure_code="missing_prerequisite", retry="after_owner",
                recovery_action="Classify the offer's playbook first.")
        try:
            rules = records.check_shape("playbook_rules", rules)
        except records.ContractError as exc:
            return None, self._failed(
                command, f"The playbook rules are not a valid answer: {exc}", failure_code="check_failed",
                recovery_action="Fix the playbook rules answer before offering ideas.")
        if rules["restricted_category"] is not None or rules["needs_review"] is True:
            return None, self._refused(
                command, "The playbook needs a person's review before ads are drafted (restricted or unknown category).",
                failure_code="check_failed", retry="after_owner",
                recovery_action="Have a person review the playbook rules, then offer ideas again.")
        return rules, None

    @staticmethod
    def _offer_words(offer) -> list:
        body = offer["body"]
        words = [body.get("name"), body.get("primary_action"), body.get("quality_outcome"), body.get("terms")]
        words += [fact.get("value") for fact in body.get("facts", []) if fact.get("state") == "confirmed"]
        return [word for word in words if isinstance(word, str) and word.strip()]

    # ---- the ad set in the run -----------------------------------------------------------------
    def _read_ad_set(self, client_id, run_id):
        """(ad_set, problem). problem is None when absent or when the ad set is readable."""
        value, problem = self._read_json(client_id, run_id, AD_SET_PATH)
        if problem == "missing":
            return None, None
        if problem:
            return None, f"the offered ad set {problem}"
        if not isinstance(value, dict) or not isinstance(value.get("ideas"), list) \
                or not isinstance(value.get("revision"), int) or isinstance(value.get("revision"), bool):
            return None, "the offered ad set in ads/ad-set.json is not readable"
        for idea in value["ideas"]:
            if not isinstance(idea, dict) or not isinstance(idea.get("creative_id"), str) \
                    or not isinstance(idea.get("overlay_index"), int) or isinstance(idea.get("overlay_index"), bool) \
                    or not isinstance(idea.get("overlay"), str):
                return None, "the offered ad set in ads/ad-set.json is not readable"
        return value, None

    # ---- one door: every action ----------------------------------------------------------------
    def handle(self, command: dict) -> dict:
        records.check("command", command)  # ContractError before anything is begun or carried out
        action = tables.actions().get(command["action"])
        if not action or action["module"] != self.module:
            return self._refused(command, "This is not something concept selection can do.",
                                 failure_code="unsupported",
                                 recovery_action="Ask for ads.propose or ads.choose.")
        if command["action"] == "ads.propose":
            return self._propose(command)
        return self._choose(command)

    # ---- ads.propose ---------------------------------------------------------------------------
    def _propose(self, command: dict) -> dict:
        inputs = command["inputs"]
        client_id, run_id = command["client_id"], command["run_id"]
        if command["target"]["kind"] != "ad_set":
            return self._refused(command, "The target of ads.propose must be an ad_set.",
                                 failure_code="invalid_input",
                                 recovery_action="Name the ad_set the ideas are offered for.")
        ad_set_id = command["target"]["id"]
        s1, refused = self._s1(command)
        if refused:
            return refused
        offer, refused = self._confirmed_offer(command)
        if refused:
            return refused
        rules, refused = self._playbook(command)
        if refused:
            return refused
        promise_ids = list(inputs["promise_ids"])
        goal = inputs["goal"]
        fit_words = [goal, rules["primary_record"], rules["quality_event"]]
        ranked = rank_overlays(s1["texts"], fit_words=fit_words, promise_ids=promise_ids,
                               offer_words=self._offer_words(offer))
        content = {
            "ad_set_id": ad_set_id, "promise_ids": promise_ids, "goal": goal,
            "overlays_sha256": s1["overlays_sha256"], "s1_receipt_sha256": s1["s1_receipt_sha256"],
            "overlay_count": s1["count"], "playbook_path": rules["path"],
            "ideas": [{key: idea[key] for key in ("creative_id", "overlay_index", "overlay", "fit", "score")}
                      for idea in ranked],
        }
        existing, problem = self._read_ad_set(client_id, run_id)
        if problem:
            return self._failed(command, f"The offered ad set cannot be read: {problem}.",
                                failure_code="check_failed",
                                recovery_action="Offer ideas again so the ad set file is written cleanly.")
        if existing is not None and existing.get("ad_set_id") == ad_set_id \
                and records.canonical({key: existing.get(key) for key in content}) == records.canonical(content):
            stored, prior = existing, None
        else:
            prior = existing["revision"] if existing is not None else None
            stored = dict(content, revision=(prior + 1 if prior is not None else 1), made_at=self._at())
            self._keep_json(client_id, run_id, AD_SET_PATH, stored)
        top = stored["ideas"][:SELECTION_COUNT]
        details = {"ad_set_id": ad_set_id,
                   "ideas": [{"creative_id": idea["creative_id"], "overlay": idea["overlay"], "fit": idea["fit"]}
                             for idea in top]}
        return self._done(
            command, f"Offered the top {len(top)} of {s1['count']} ideas; the full ranked set can be swapped in.",
            details, object_refs=[{"kind": "ad_set", "id": ad_set_id, "revision": stored["revision"]}],
            observed_version=stored["revision"], prior_version=prior)

    # ---- ads.choose ----------------------------------------------------------------------------
    def _approval_grant(self, command, ad_set):
        """Any owner approval named on the command is re-checked now through F03 (or refused)."""
        refs = command.get("approval_refs") or []
        if not refs:
            return None
        if self.authority is None:
            return self._refused(command, "The owner approval named on this command cannot be checked here.",
                                 failure_code="not_authorized", retry="after_owner",
                                 recovery_action="Ask the owner for a current yes and check it through the authority.")
        object_ref = {"kind": "ad_set", "id": ad_set["ad_set_id"], "revision": ad_set["revision"]}
        for kind in APPROVAL_KINDS:
            try:
                records.check_shape("grant", self.authority.check(command, kind, object_ref))
                return None
            except NotAuthorized:
                continue
            except NotAvailable as exc:  # the yes could not be read: that is not a missing yes
                return self._refused(command, str(exc), failure_code="unavailable", retry="same_request",
                                     recovery_action="Send the request again in a few minutes.")
            except Refusal:
                continue
        return self._refused(
            command, "The owner approval named on this command is missing, stale, revoked, expired or for another ad set revision.",
            failure_code="not_authorized", retry="after_owner",
            recovery_action="Ask the owner for a current yes covering this ad set revision, then send the request again.")

    def _choose(self, command: dict, *, keep=True) -> dict:
        """Every check of the owner's choice, and with `keep` the choice itself; without it nothing is written."""
        inputs = command["inputs"]
        client_id, run_id = command["client_id"], command["run_id"]
        ad_set_id = inputs["ad_set_id"]
        if command["target"]["kind"] != "ad_set" or command["target"]["id"] != ad_set_id:
            return self._refused(command, "The target and ad_set_id must name the same ad_set.",
                                 failure_code="invalid_input",
                                 recovery_action="Send the ad_set_id as the command's ad_set target.")
        if command["principal"]["kind"] != "owner":
            return self._refused(
                command, "Only the owner picks the ads; a worker cannot approve its own proposal.",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Ask the owner to pick the ads (PICK-10), then send the request as the owner.")
        ad_set, problem = self._read_ad_set(client_id, run_id)
        if problem:
            return self._failed(command, f"The offered ad set cannot be read: {problem}.",
                                failure_code="check_failed",
                                recovery_action="Offer ideas again so the ad set file is written cleanly.")
        if ad_set is None:
            return self._refused(command, "No ideas have been offered for this run; offer ideas before choosing.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Run ads.propose first, then keep the owner's picks.")
        if ad_set.get("ad_set_id") != ad_set_id:
            return self._refused(command, f"There is no offered ad set {ad_set_id!r} for this run.",
                                 failure_code="missing_prerequisite", retry="after_owner",
                                 recovery_action="Name the ad set that ads.propose offered for this run.")
        refused = self._approval_grant(command, ad_set)
        if refused:
            return refused

        receipt, problem = self._read_json(client_id, run_id, SELECTION_PATH)
        if problem == "missing":
            return self._refused(
                command, "The owner has not replied with a PICK-10 selection; a recommendation or a worker's choice is not the owner's approval.",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Capture the owner's PICK-10 reply with ad_selection.py, then choose from the owner's picks.")
        if problem or not isinstance(receipt, dict):
            return self._refused(
                command, "working/s1-selection.json cannot be read as the owner's PICK-10 receipt.",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Have the owner reply PICK-10 again and capture it with ad_selection.py.")
        if receipt.get("source") != RECEIPT_SOURCE or not isinstance(receipt.get("human_reply"), str) \
                or not receipt["human_reply"].strip():
            return self._refused(
                command, "The selection file is not the owner's captured PICK-10 reply; a recommendation is not a selection.",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Capture the owner's own PICK-10 reply with ad_selection.py; never approve a selection on the owner's behalf.")
        picks = receipt.get("selection")
        selected_ids = receipt.get("selected_ids")
        revision = receipt.get("revision")
        if not isinstance(picks, list) or len(picks) != SELECTION_COUNT or len(set(picks)) != SELECTION_COUNT \
                or any(not isinstance(pick, int) or isinstance(pick, bool) for pick in picks):
            return self._refused(command, f"The PICK-10 receipt does not hold {SELECTION_COUNT} distinct picks.",
                                 failure_code="not_authorized", retry="after_owner",
                                 recovery_action="Have the owner reply PICK-10 with ten distinct numbers.")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            return self._refused(command, "The PICK-10 receipt carries no revision.",
                                 failure_code="not_authorized", retry="after_owner",
                                 recovery_action="Have the owner reply PICK-10 again and capture it with ad_selection.py.")
        if selected_ids != [f"creative-{pick}" for pick in picks]:
            return self._refused(command, "The PICK-10 receipt's selected ids are not bound to its picks.",
                                 failure_code="not_authorized", retry="after_owner",
                                 recovery_action="Have the owner reply PICK-10 again and capture it with ad_selection.py.")
        if parse_reply(receipt["human_reply"]) != picks:
            return self._refused(
                command, "The owner's human PICK-10 reply does not match the recorded selection.",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Have the owner reply PICK-10 again and capture it with ad_selection.py.")

        s1, refused = self._s1(command)
        if refused:
            return refused
        stale = (
            receipt.get("overlay_count") != s1["count"]
            or receipt.get("overlays_sha256") != s1["overlays_sha256"]
            or receipt.get("s1_receipt_sha256") != s1["s1_receipt_sha256"]
            or ad_set.get("overlay_count") != s1["count"]
            or ad_set.get("overlays_sha256") != s1["overlays_sha256"]
            or ad_set.get("s1_receipt_sha256") != s1["s1_receipt_sha256"]
        )
        if stale:
            return self._refused(
                command, "The S1 overlays or the offered ad set changed after the owner picked; the PICK-10 approval is stale.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Ask the owner to reply PICK-10 again for the current overlays and ad set.")
        if any(pick < 1 or pick > s1["count"] for pick in picks):
            return self._refused(command, "The PICK-10 receipt names an overlay that is not in the current S1 set.",
                                 failure_code="invalid_input",
                                 recovery_action="Have the owner reply PICK-10 again for the current overlays.")
        expected_overlays = [{"creative_id": f"creative-{pick}", "overlay_index": pick,
                              "overlay": s1["texts"][pick - 1]} for pick in picks]
        if receipt.get("selected_overlays") != expected_overlays:
            return self._refused(
                command, "The selected overlay words changed after the owner picked; the PICK-10 approval is stale.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Ask the owner to reply PICK-10 again for the current overlay words.")
        if receipt.get("ad_set_id") is not None and receipt.get("ad_set_id") != ad_set_id:
            return self._refused(
                command, "The owner's PICK-10 approval is bound to another ad set.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Ask the owner to reply PICK-10 for this ad set, or name the ad set the receipt bound.")
        if receipt.get("ad_set_revision") is not None and receipt.get("ad_set_revision") != ad_set["revision"]:
            return self._refused(
                command, "The offered ad set changed after the owner picked; the PICK-10 approval is stale.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Ask the owner to reply PICK-10 again for the current ad set revision.")

        chosen = list(inputs["creative_ids"])
        if len(set(chosen)) != len(chosen):
            return self._refused(command, "The same creative id is chosen twice; a selection has no duplicates.",
                                 failure_code="invalid_input",
                                 recovery_action="Choose each creative id once.")
        offered = {idea["creative_id"]: idea for idea in ad_set["ideas"] if isinstance(idea, dict) and "creative_id" in idea}
        invented = [cid for cid in chosen if cid not in offered]
        if invented:
            return self._refused(command, "These creative ids were never offered: " + ", ".join(invented[:5]) + ".",
                                 failure_code="invalid_input",
                                 recovery_action="Choose ids from the offered ideas (ads.propose).")
        not_picked = [cid for cid in chosen if cid not in set(selected_ids)]
        if not_picked:
            return self._refused(
                command, "These creative ids are not among the owner's ten picks: " + ", ".join(not_picked[:5]) + ".",
                failure_code="not_authorized", retry="after_owner",
                recovery_action="Ask the owner to pick them in PICK-10, or choose only ids the owner picked.")
        verified = {row["creative_id"]: row for row in expected_overlays}
        tampered = [cid for cid in chosen
                    if offered[cid]["overlay_index"] != verified[cid]["overlay_index"]
                    or offered[cid]["overlay"] != verified[cid]["overlay"]]
        if tampered:
            return self._refused(
                command, "The offered ad set no longer matches the current S1 overlay lines for: "
                + ", ".join(tampered[:5]) + ".",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Offer the ideas again (ads.propose) so the ad set matches the current S1 overlays, then choose.")

        choice = {
            "ad_set_id": ad_set_id, "creative_ids": chosen,
            "selected_overlays": [dict(verified[cid]) for cid in chosen],
            "selection_revision": revision, "ad_set_revision": ad_set["revision"],
            "overlays_sha256": s1["overlays_sha256"], "s1_receipt_sha256": s1["s1_receipt_sha256"],
            "human_reply_sha256": _sha256(receipt["human_reply"].encode("utf-8")),
            "source": RECEIPT_SOURCE, "picked_at": receipt.get("picked_at"),
        }
        kept = self._keep_json(client_id, run_id, OWNER_CHOICE_PATH, choice) if keep else OWNER_CHOICE_PATH
        return self._done(
            command, f"Kept {len(chosen)} ad(s) from the owner's PICK-10 picks.",
            {"ad_set_id": ad_set_id, "creative_ids": chosen, "owner_choice": kept},
            object_refs=[{"kind": "ad_set", "id": ad_set_id, "revision": ad_set["revision"]}],
            evidence=kept, observed_version=ad_set["revision"])
