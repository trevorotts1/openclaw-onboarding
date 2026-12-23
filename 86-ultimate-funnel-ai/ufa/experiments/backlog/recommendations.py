"""F41 next best change: rank a campaign's backlog and return one recommendation.

The entry point is `Recommendations.next_change(client_id, run_id)` (the `recommendations`
interface). Ideas live in the store as stored records of kind `backlog_idea`; `add_idea`
writes them and `backlog` reads them with their assessment.

Ranking follows the spec and the REA's choice of the next experiment:
  * safety repairs first;
  * then the earliest meaningful loss in the journey;
  * then expected useful outcomes per effort:
        affected people per week * recoverable share * value per outcome / effort.

F41-A1 refusals (a refused idea is kept in the backlog with its code and reason):
  * unsupported_causal_claim: a cause is claimed without a controlled test behind it.
  * uncontrolled_simultaneous_edits: more than one change at once, or a page with a test
    already running (F40 `experiments.active_test`).
  * hidden_creative_rewrite: a page/reminder change rewriting ad words, headline or
    picture, or an ad combination outside the promise's approved mixes (F17).
  * cheap_clicks_over_quality: cheap-click targets, accepted quality loss, a missing
    quality outcome, or a quality outcome F38 reports as not counted.
  * no_meaningful_loss: nobody is affected, or the expected useful outcomes are zero.

F38 `metrics.figures` supplies the measured figures for the period, F40
`experiments.active_test` the running page test, and F17 `creative_mix.allowed` the
approved combinations of a promise. The module never calls a provider and writes nothing
outside its own store records.
"""
from __future__ import annotations

import copy
import math
import re
from datetime import datetime, timezone

from ...core.contracts import interfaces, records, validate
from ...core.contracts.interfaces import NoClient, Refusal

STEP_ORDER = ("click", "visit", "start", "lead", "booking", "attendance", "purchase", "refund")
KINDS = ("ad", "page", "reminder")
CHEAP_CLICK_METRICS = frozenset({
    "clicks", "click", "ctr", "cpc", "cpm", "cost_per_click", "cost_per_click_cents",
    "impressions", "reach", "link_clicks", "cheap_clicks", "traffic",
})
REQUIRED = ("candidate_id", "kind", "step", "changes", "affected_group", "kept_the_same", "reason",
            "evidence", "affected_per_week", "recoverable_share", "value_per_outcome", "effort",
            "target_metric")
OPTIONAL = ("repair", "causal_claim", "support", "quality_metric", "accepts_quality_loss",
            "page_key", "promise_id", "combination", "creative_fields")
ALLOWED_KEYS = frozenset((*REQUIRED, *OPTIONAL, "assessment"))
CAUSAL_WORDS = re.compile(
    r"(?i)\b(because|caused by|causes|causing|due to|leads? to|drives|drove|results? from|"
    r"as a result of|explains why)\b")
RECOMMENDATION_FIELDS = ("action", "reason", "affected_group", "kept_the_same", "evidence")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _is_id(value):
    schema, name = validate.resolve("#/$defs/id", "common.json")
    return not validate.problems(value, schema, name)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _structural(idea):
    """Every way an idea breaks the backlog idea contract; empty when it is whole."""
    problems = []
    if not isinstance(idea, dict):
        return [validate.Problem("", "wrong_type", "an idea must be an object")]

    def check(value, ref, where):
        schema, name = validate.resolve("#/$defs/" + ref, "common.json")
        problems.extend(validate.problems(value, schema, name, where))

    for key in idea:
        if key not in ALLOWED_KEYS:
            problems.append(validate.Problem(key, "unknown_field", "is not a field of a backlog idea"))
    for key in REQUIRED:
        if key not in idea:
            problems.append(validate.Problem(key, "missing", "is required"))
    if problems:
        return problems
    check(idea["candidate_id"], "id", "candidate_id")
    if idea["kind"] not in KINDS:
        problems.append(validate.Problem("kind", "not_allowed", f"must be one of {', '.join(KINDS)}"))
    if idea["step"] not in STEP_ORDER:
        problems.append(validate.Problem("step", "not_allowed", f"must be one of {', '.join(STEP_ORDER)}"))
    if not isinstance(idea["changes"], list) or not idea["changes"]:
        problems.append(validate.Problem("changes", "too_small", "names the one change the idea makes"))
    else:
        for i, line in enumerate(idea["changes"]):
            check(line, "line", f"changes[{i}]")
    check(idea["affected_group"], "line", "affected_group")
    check(idea["reason"], "line", "reason")
    if not isinstance(idea["kept_the_same"], list) or not idea["kept_the_same"]:
        problems.append(validate.Problem("kept_the_same", "too_small", "names the frozen variables"))
    else:
        for i, line in enumerate(idea["kept_the_same"]):
            check(line, "line", f"kept_the_same[{i}]")
    check(idea["evidence"], "result_ref", "evidence")
    for key, low, high in (("affected_per_week", 0, None), ("recoverable_share", 0, 1),
                           ("value_per_outcome", 0, None), ("effort", 0, None)):
        value = idea[key]
        if not _is_number(value):
            problems.append(validate.Problem(key, "wrong_type", "must be a number"))
        elif value < low or (high is not None and value > high) or (key != "affected_per_week" and value <= 0):
            problems.append(validate.Problem(key, "out_of_range", f"{value!r} is out of range"))
    check(idea["target_metric"], "id", "target_metric")
    if idea.get("quality_metric") is not None:
        check(idea["quality_metric"], "id", "quality_metric")
    for key in ("repair", "causal_claim", "accepts_quality_loss"):
        if key in idea and not isinstance(idea[key], bool):
            problems.append(validate.Problem(key, "wrong_type", "must be a boolean"))
    if idea.get("support") not in (None, "observation", "controlled_test"):
        problems.append(validate.Problem("support", "not_allowed", "must be observation or controlled_test"))
    for key in ("page_key", "promise_id"):
        if idea.get(key) is not None:
            check(idea[key], "id", key)
    fields = idea.get("creative_fields", [])
    if not isinstance(fields, list) or any(not isinstance(item, str) or not item for item in fields):
        problems.append(validate.Problem("creative_fields", "wrong_type", "must hold field names"))
    if idea.get("combination") is not None:
        for found in records.shape_problems("combination", idea["combination"]):
            where = "combination" + (f".{found.where}" if found.where else "")
            problems.append(validate.Problem(where, found.code, found.message))
    return problems


def check_idea(idea, *, figures=None, active_tests=None, allowed=None):
    """(normalized node with score, None) for a valid idea, or (None, refusal).

    Every F41-A1 refusal is decided here, before ranking, so an invalid idea is never
    selected. `figures` are F38 figures for the period; `active_tests` maps page_key to
    the running F40 test or None; `allowed` maps promise_id to F17's approved combinations.
    """
    problems = _structural(idea)
    if problems:
        return None, {"code": "invalid_input", "reason": "; ".join(map(str, problems))}
    changes = idea["changes"]
    repair = idea.get("repair", False)
    texts = [idea["reason"], *changes]
    causal = bool(idea.get("causal_claim")) or any(CAUSAL_WORDS.search(text) for text in texts)
    if causal and idea.get("support") != "controlled_test":
        return None, {"code": "unsupported_causal_claim",
                      "reason": "a cause is claimed without a controlled test behind it; treat it as a question to test"}
    if len(changes) != 1:
        return None, {"code": "uncontrolled_simultaneous_edits",
                      "reason": f"the idea changes {len(changes)} things at once; freeze all but one"}
    page_key = idea.get("page_key")
    running = (active_tests or {}).get(page_key) if page_key is not None else None
    if running is not None:
        return None, {"code": "uncontrolled_simultaneous_edits",
                      "reason": f"a test is already running on page {page_key}; change nothing beside it"}
    creative_fields = idea.get("creative_fields") or []
    combination = idea.get("combination")
    if creative_fields or combination is not None:
        if idea["kind"] != "ad":
            return None, {"code": "hidden_creative_rewrite",
                          "reason": "a page or reminder change may not rewrite the ad's words, headline or picture"}
        promise_id = idea.get("promise_id")
        if not promise_id or combination is None:
            return None, {"code": "hidden_creative_rewrite",
                          "reason": "a creative change must name its promise and one approved combination"}
        approved = (allowed or {}).get(promise_id)
        if not approved or combination not in approved:
            return None, {"code": "hidden_creative_rewrite",
                          "reason": f"the combination is not one of the approved mixes for promise {promise_id}"}
    target = idea["target_metric"]
    if target in CHEAP_CLICK_METRICS:
        return None, {"code": "cheap_clicks_over_quality",
                      "reason": f"{target} is a cheap-click measure, not a useful outcome"}
    if idea.get("accepts_quality_loss"):
        return None, {"code": "cheap_clicks_over_quality",
                      "reason": "a gain that accepts a loss of quality is refused"}
    if not repair:
        quality = idea.get("quality_metric")
        if not quality:
            return None, {"code": "cheap_clicks_over_quality",
                          "reason": "an optimisation must name the quality outcome it protects"}
        if quality == target:
            return None, {"code": "cheap_clicks_over_quality",
                          "reason": "the quality check must measure a separate outcome"}
    else:
        quality = idea.get("quality_metric")
    if not repair:
        figure = {item.get("name"): item for item in (figures or []) if isinstance(item, dict)}.get(quality)
        if figure is None or figure.get("value") is None:
            return None, {"code": "cheap_clicks_over_quality",
                          "reason": f"quality outcome {quality} is not measured in this period; no gain can be recommended without it"}
    if idea["affected_per_week"] <= 0:
        return None, {"code": "no_meaningful_loss", "reason": "no people are affected, so there is no meaningful loss to fix"}
    score = (idea["affected_per_week"] * idea["recoverable_share"] * idea["value_per_outcome"]) / idea["effort"]
    node = {key: copy.deepcopy(idea[key]) for key in ALLOWED_KEYS if key in idea and key != "assessment"}
    node["changes"] = list(idea["changes"])
    node["kept_the_same"] = list(idea["kept_the_same"])
    node["repair"] = repair
    node["score"] = score
    return node, None


def recommend(ideas, *, figures=None, active_tests=None, allowed=None):
    """Evaluate and rank ideas without writing anything.

    Returns {"selected": node or None, "ranked": [...], "rejected": [...],
    "assessments": {candidate_id: assessment}}. Rejected ideas keep their code and reason.
    """
    assessments, rejected, valid = {}, [], []
    for idea in ideas:
        candidate_id = idea.get("candidate_id") if isinstance(idea, dict) else None
        node, refusal = check_idea(idea, figures=figures, active_tests=active_tests, allowed=allowed)
        if refusal is not None:
            assessments[candidate_id] = {"status": "rejected", "code": refusal["code"],
                                         "reason": refusal["reason"], "rank": None, "score": None}
            rejected.append({"candidate_id": candidate_id, **refusal})
        else:
            valid.append(node)
    valid.sort(key=lambda node: (0 if node["repair"] else 1, STEP_ORDER.index(node["step"]),
                                 -node["score"], -node["affected_per_week"], node["effort"],
                                 node["candidate_id"]))
    ranked = []
    for rank, node in enumerate(valid, 1):
        status = "selected" if rank == 1 else "queued"
        assessments[node["candidate_id"]] = {"status": status, "code": None, "reason": None,
                                             "rank": rank, "score": round(node["score"], 6)}
        ranked.append({"rank": rank, "candidate_id": node["candidate_id"], "step": node["step"],
                       "repair": node["repair"], "score": round(node["score"], 6),
                       "kind": node["kind"], "action": node["changes"][0]})
    return {"selected": valid[0] if valid else None, "ranked": ranked, "rejected": rejected,
            "assessments": assessments}


class Recommendations:
    """F41's `recommendations` interface: one next change per run, or None.

    `store` is F04's Records interface. `metrics` (F38), `experiments` (F40) and
    `creative_mix` (F17) are asked for this client and run only. `period` is the fixed
    period the metrics cover; it defaults to the frozen example period until F50 supplies
    one. `now` returns the present UTC datetime.
    """
    module = "recommendations"

    def __init__(self, store, *, metrics=None, experiments=None, creative_mix=None, period=None, now=None):
        self.store = store
        self.metrics = metrics
        self.experiments = experiments
        self.creative_mix = creative_mix
        self.period = period or interfaces.PERIOD
        self.now = now or (lambda: datetime.now(timezone.utc))

    def add_idea(self, client_id, run_id, idea):
        """Keep one backlog idea for a run; rejected ideas are kept too, with their reason."""
        client_id = _named(client_id)
        campaign = self.store.get(client_id, "campaign", run_id)
        if not campaign:
            raise Refusal(f"the run {run_id!r} has no campaign for this client")
        candidate_id = idea.get("candidate_id") if isinstance(idea, dict) else None
        if not isinstance(candidate_id, str) or not _is_id(candidate_id):
            raise Refusal("an idea needs a candidate_id shaped like an id")
        record_id = f"{run_id}:{candidate_id}"
        if not _is_id(record_id):
            raise Refusal("the run id and candidate id together are too long for a record id")
        body = {key: copy.deepcopy(value) for key, value in idea.items() if key != "assessment"}
        existing = self.store.get(client_id, "backlog_idea", record_id)
        if existing and existing["body"] == body:
            return existing
        revision = existing["revision"] + 1 if existing else 1
        record = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                             location_id=campaign["location_id"], run_id=run_id, kind="backlog_idea",
                             record_id=record_id, revision=revision, body=body)
        with self.store.transaction(client_id):
            return self.store.put("backlog_idea", record)

    def backlog(self, client_id, run_id):
        """The run's backlog ideas, each with its latest assessment."""
        return self.store.find(_named(client_id), "backlog_idea", run_id=run_id)

    def next_change(self, client_id, run_id):
        """The one recommendation stored record for this run, or None when nothing merits a test."""
        client_id = _named(client_id)
        campaign = self.store.get(client_id, "campaign", run_id)
        if not campaign:
            return None
        stored = self.store.find(client_id, "backlog_idea", run_id=run_id)
        if not stored:
            return None
        raw_by_id, ideas = {}, []
        for record in stored:
            body = {key: copy.deepcopy(value) for key, value in record["body"].items() if key != "assessment"}
            raw_by_id[body.get("candidate_id")] = (record, body)
            ideas.append(body)
        figures = self.metrics.figures(client_id, run_id, self.period) if self.metrics is not None else None
        active_tests = {}
        for idea in ideas:
            page_key = idea.get("page_key") if isinstance(idea, dict) else None
            if isinstance(page_key, str) and page_key not in active_tests and self.experiments is not None:
                active_tests[page_key] = self.experiments.active_test(client_id, run_id, page_key)
        allowed_by_promise = {}
        for idea in ideas:
            if not isinstance(idea, dict) or idea.get("kind") != "ad":
                continue
            if not (idea.get("creative_fields") or idea.get("combination") is not None):
                continue
            promise_id = idea.get("promise_id")
            if (isinstance(promise_id, str) and promise_id not in allowed_by_promise
                    and self.creative_mix is not None):
                allowed_by_promise[promise_id] = self.creative_mix.allowed(client_id, run_id, promise_id)
        report = recommend(ideas, figures=figures, active_tests=active_tests, allowed=allowed_by_promise)
        now_text = records.time_text(self.now())
        with self.store.transaction(client_id):
            for candidate_id, (record, body) in raw_by_id.items():
                assessment = report["assessments"].get(candidate_id)
                if assessment is None:
                    continue
                new_body = {**body, "assessment": assessment}
                if record["body"] == new_body:
                    continue
                updated = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                                      location_id=campaign["location_id"], run_id=run_id, kind="backlog_idea",
                                      record_id=record["record_id"], revision=record["revision"] + 1, body=new_body)
                self.store.put("backlog_idea", updated)
            selected = report["selected"]
            if selected is None:
                return None
            record_id = f"{run_id}:recommendation"
            existing = self.store.get(client_id, "recommendation", record_id)
            body = records.check_shape("recommendation", {
                "action": selected["changes"][0], "reason": selected["reason"],
                "affected_group": selected["affected_group"], "kept_the_same": list(selected["kept_the_same"]),
                "evidence": selected["evidence"], "made_at": now_text})
            if existing and all(existing["body"][key] == body[key] for key in RECOMMENDATION_FIELDS):
                return existing
            revision = existing["revision"] + 1 if existing else 1
            record = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                                 location_id=campaign["location_id"], run_id=run_id, kind="recommendation",
                                 record_id=record_id, revision=revision, body=body)
            return self.store.put("recommendation", record)
