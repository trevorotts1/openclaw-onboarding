"""F40 — experiment registration.

The `experiments` module registers one test between the two stored versions of one audience page
(action `test.register`) and answers which test is active on a page (`active_test`).

Registration records the hypothesis, the randomisation unit, the primary metric, baseline, useful gain,
sample target, deadlines, outcome delay, quality rule, spend bounds, eligible population, predeclared
exclusions and rollback plan as one frozen plan. A plan cannot change once registered, and no threshold
can be lowered to force a result. A test covers one page only: a second active test on that page is
refused, and so is a test without two stored versions behind it or without the Version B record that
names its one idea, reason and number to move.

    from ufa.experiments.plan import Experiments, sample_forecast
"""
from __future__ import annotations

import copy
import math
from datetime import timedelta
from statistics import NormalDist

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

MODULE = "experiments"
ACTION = "test.register"
ALPHA = 0.05
POWER = 0.80
TRAFFIC_WINDOW_DAYS = 7
# A test holds its page's splitter from registration until it is verified or restored. `none` is a
# campaign's starting state, not a test. An unresolved test still holds the page until it is repaired.
ACTIVE_STATES = ("planned", "collecting", "holding", "closed_to_analysis", "awaiting_outcome_maturity",
                 "awaiting_decision", "switching", "unresolved")
# Declared exclusions, fixed before the first visitor (SuperFunnel REA section 5): an audience-specific
# test counts only its own page's known visitors through the enrollment cutoff.
EXCLUSIONS = (
    "Visitors of any other page are never enrolled.",
    "Visits from unknown sources are not enrolled and are recorded separately.",
    "Test traffic is not enrolled.",
    "Visits before the test starts or after enrollment closes are not enrolled.",
)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _one_line(text, limit=300):
    line = " ".join(str(text).split())[:limit]
    return line or "No details."


def _show(value):
    return f"{float(value):g}"


def predeclared_exclusions():
    """The exclusions every plan declares before enrollment, as a fresh list."""
    return list(EXCLUSIONS)


def sample_forecast(baseline_rate, min_gain_points, target_total, *, alpha=ALPHA, power=POWER):
    """Visitors needed per version and in total to show `min_gain_points` over `baseline_rate`.

    A fixed two-proportion sample: two-sided alpha 5 percent and 80 percent power, using the pooled
    standard error under the null and the separate error under the alternative. A baseline of 10
    percent and a 5-point useful gain asks for 686 people per version (1,372 in total), the figure
    the REA rounds up to 1,400. A null baseline leaves the required sample unknown, never zero.
    """
    if baseline_rate is None:
        return {"baseline_rate": None, "target_rate": None, "min_gain_points": min_gain_points, "per_arm": None,
                "total": None, "target_total": target_total, "feasible": None, "alpha": alpha, "power": power,
                "note": "No baseline was given, so the required sample is not known."}
    first = float(baseline_rate)
    second = round(first + float(min_gain_points) / 100.0, 10)
    if not (0.0 <= first < 1.0) or not (first < second <= 1.0):
        raise ValueError("the baseline and useful gain do not make a rate between 0 and 1")
    z_alpha = NormalDist().inv_cdf(1 - alpha / 2)
    z_power = NormalDist().inv_cdf(power)
    pooled = (first + second) / 2
    standard_0 = math.sqrt(2 * pooled * (1 - pooled))
    standard_1 = math.sqrt(first * (1 - first) + second * (1 - second))
    per_arm = math.ceil(((z_alpha * standard_0 + z_power * standard_1) / (second - first)) ** 2)
    total = 2 * per_arm
    return {"baseline_rate": first, "target_rate": second, "min_gain_points": min_gain_points, "per_arm": per_arm,
            "total": total, "target_total": target_total, "feasible": target_total >= total, "alpha": alpha,
            "power": power}


class _Refuse(Exception):
    """A refusal that becomes a checked refused Result; nothing is written."""

    def __init__(self, code, message, *, retry="never", recovery=None):
        super().__init__(message)
        self.code, self.message, self.retry, self.recovery = code, message, retry, recovery


def _weakened(existing, args):
    """Every way the request lowers the registered bar to force a result."""
    found = []
    quality, old_quality = args["quality"], existing["quality"]
    if args["min_gain_points"] < existing["outcome"]["min_gain_points"]:
        found.append(f"min_gain_points {_show(existing['outcome']['min_gain_points'])} to {_show(args['min_gain_points'])}")
    if args["target_total"] < existing["stopping_rule"]["target_total"]:
        found.append(f"target_total {existing['stopping_rule']['target_total']} to {args['target_total']}")
    if args["min_days"] < existing["stopping_rule"]["min_days"]:
        found.append(f"min_days {existing['stopping_rule']['min_days']} to {args['min_days']}")
    if args["outcome_window_days"] < existing["outcome"]["window_days"]:
        found.append(f"outcome_window_days {existing['outcome']['window_days']} to {args['outcome_window_days']}")
    if quality["max_loss_points"] > old_quality["max_loss_points"]:
        found.append(f"max_loss_points {_show(old_quality['max_loss_points'])} to {_show(quality['max_loss_points'])}")
    if quality["min_mature_per_arm"] < old_quality["min_mature_per_arm"]:
        found.append(f"min_mature_per_arm {old_quality['min_mature_per_arm']} to {quality['min_mature_per_arm']}")
    if quality["window_days"] < old_quality["window_days"]:
        found.append(f"quality window_days {old_quality['window_days']} to {quality['window_days']}")
    return found


def _same_plan(existing, args, page_key):
    return (existing["route"]["page_key"] == page_key
            and existing["baseline"] == {"version": "A", "revision": args["baseline_revision"]}
            and existing["challenger"] == {"version": "B", "revision": args["challenger_revision"]}
            and existing["version_b"] == args["version_b"]
            and existing["outcome"] == {"metric": args["metric"], "window_days": args["outcome_window_days"],
                                        "min_gain_points": args["min_gain_points"]}
            and existing["stopping_rule"] == {"min_days": args["min_days"], "max_enrollment_days": args["max_enrollment_days"],
                                              "target_total": args["target_total"]}
            and existing["baseline_rate"] == args["baseline_rate"]
            and existing["spend_limit"] == args["spend_limit"]
            and existing["quality"] == args["quality"])


class Experiments:
    """Experiment registration (the `experiments` interface, F40)."""

    module = MODULE
    ACTIONS = (ACTION,)

    def __init__(self, store, history, playbooks, outcomes, learning_ledger, now):
        self.store, self.history, self.playbooks = store, history, playbooks
        self.outcomes, self.learning_ledger, self.now = outcomes, learning_ledger, now

    def _at(self):
        return records.time_text(self.now())

    # ---- the frozen `experiments` question ---------------------------------------------------------------
    def active_test(self, client_id, run_id, page_key):
        """The one Experiment now running on this page: registered and not finished yet; else None."""
        _named(client_id)
        found = [experiment for experiment in self.store.find(client_id, "experiment", run_id=run_id)
                 if experiment["route"]["page_key"] == page_key and experiment["state"] in ACTIVE_STATES]
        return found[-1] if found else None

    # ---- the one door for commands -------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        if command["action"] != ACTION:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            return self._register(command)
        except _Refuse as exc:
            return records.result_for(command, "refused", _one_line(exc.message), self._at(), failure_code=exc.code,
                                      retry=exc.retry,
                                      recovery_action=_one_line(exc.recovery or "Correct the request and send it again."))
        except Refusal as exc:
            return records.result_for(command, "refused", _one_line(str(exc)), self._at(), failure_code=exc.code,
                                      recovery_action=_one_line(str(exc)))

    def _stale(self, command, expected, observed):
        return records.result_for(command, "refused", "The experiment has changed since you last saw it.", self._at(),
                                  failure_code="stale_revision", retry="after_fresh_diff",
                                  recovery_action="Read the experiment's present revision before changing its plan.",
                                  prior_version=expected, observed_version=observed)

    def _done(self, command, experiment_id, page_key, baseline_revision, challenger_revision, revision, *, already=False):
        if already:
            message = f"Test {experiment_id} is already registered on page {page_key}."
        else:
            message = (f"Registered test {experiment_id} on page {page_key}: version A revision {baseline_revision} "
                       f"against version B revision {challenger_revision}.")
        return records.result_for(command, "done", _one_line(message), self._at(),
                                  details={"experiment_id": experiment_id, "page_key": page_key},
                                  object_refs=[{"kind": "experiment", "id": experiment_id, "revision": revision}],
                                  prior_version=(revision if already else 0), observed_version=revision)

    def _traffic_forecast(self, client_id, location_id, run_id, target_total, max_enrollment_days):
        end = self.now()
        period = {"start": records.time_text(end - timedelta(days=TRAFFIC_WINDOW_DAYS)), "end": records.time_text(end)}
        assigned = None
        try:
            counts = self.outcomes.counts(client_id, location_id, run_id, period=period)
        except Refusal:
            counts = None
        if counts:
            assigned = counts.get("assigned")
        known = isinstance(assigned, int) and not isinstance(assigned, bool) and assigned > 0
        daily = assigned / TRAFFIC_WINDOW_DAYS if known else None
        days = math.ceil(target_total * TRAFFIC_WINDOW_DAYS / assigned) if known else None
        return {"window_days": TRAFFIC_WINDOW_DAYS, "period": period, "assigned": assigned, "daily_visitors": daily,
                "days_to_target": days, "feasible": None if days is None else days <= max_enrollment_days}

    def _register(self, command):
        args, target = command["inputs"], command["target"]
        client_id, location_id, run_id = command["client_id"], command["location_id"], command["run_id"]
        experiment_id, page_key = target["id"], args["page_key"]
        if target.get("kind") != "experiment":
            raise _Refuse("invalid_input", "A registered test names an experiment as its target.",
                          recovery="Send the command with an experiment target.")

        existing = self.store.get(client_id, "experiment", experiment_id)
        if existing is not None:
            if existing.get("run_id") != run_id:
                raise _Refuse("conflict", "That experiment id is already used in another campaign.",
                              recovery="Choose a new experiment id for this campaign.")
            lowered = _weakened(existing, args)
            if lowered:
                raise _Refuse("conflict",
                              "No threshold can be lowered after the plan is registered: " + "; ".join(lowered) + ".",
                              recovery="Register a new test under a new experiment id after this one ends.")
            if _same_plan(existing, args, page_key):
                if command["expected_revision"] not in (0, existing["revision"]):
                    return self._stale(command, command["expected_revision"], existing["revision"])
                return self._done(command, experiment_id, page_key, existing["baseline"]["revision"],
                                  existing["challenger"]["revision"], existing["revision"], already=True)
            if command["expected_revision"] != existing["revision"]:
                return self._stale(command, command["expected_revision"], existing["revision"])
            raise _Refuse("conflict", "The plan is frozen after enrollment and cannot be changed.",
                          recovery="Register a new test under a new experiment id after this one ends.")
        if command["expected_revision"] != 0:
            return self._stale(command, command["expected_revision"], 0)

        gain, baseline, quality = args["min_gain_points"], args["baseline_rate"], args["quality"]
        if gain <= 0:
            raise _Refuse("invalid_input",
                          "A useful gain must be above zero; a zero or negative threshold would force a result.",
                          recovery="Set min_gain_points to the smallest gain worth switching for.")
        if gain > 100:
            raise _Refuse("invalid_input", "A useful gain cannot be more than 100 percentage points.",
                          recovery="Give a useful gain from above 0 to 100.")
        if args["target_total"] < 2:
            raise _Refuse("invalid_input", "A two-version test needs a sample target of at least two visitors.",
                          recovery="Raise target_total.")
        if args["min_days"] > args["max_enrollment_days"]:
            raise _Refuse("invalid_input", "The minimum days cannot be longer than the enrollment deadline.",
                          recovery="Set max_enrollment_days at or above min_days.")
        if baseline is not None and not (0.0 <= baseline < 1.0):
            raise _Refuse("invalid_input", "The baseline rate must be from 0 up to, but not including, 1.",
                          recovery="Give baseline_rate as a share from 0 to 1.")
        if quality["metric"] == args["metric"]:
            raise _Refuse("invalid_input",
                          "The quality measure must be an independent event, not the metric the test moves.",
                          recovery="Name a separate quality event such as attendance.")
        if quality["max_loss_points"] < 0 or quality["max_loss_points"] >= 100:
            raise _Refuse("invalid_input",
                          "The allowed quality loss must be from 0 up to, but not including, 100 percentage points.",
                          recovery="Set max_loss_points to a real quality gate.")
        if quality["min_mature_per_arm"] < 1:
            raise _Refuse("invalid_input",
                          "At least one mature result per version is needed for independent quality evidence.",
                          recovery="Set min_mature_per_arm to the fewest mature results quality is judged on.")

        destinations = [found for found in self.store.find(client_id, "destination", run_id=run_id)
                        if any(page["page_key"] == page_key for page in found["pages"])]
        if not destinations:
            raise _Refuse("missing_prerequisite",
                          f"Page {page_key} is not in this campaign's destination, so there is no page to test.",
                          retry="after_fresh_diff", recovery="Save the page in the campaign's destination first.")
        if len(destinations) > 1:
            raise _Refuse("conflict",
                          f"Page {page_key} is in more than one destination; one test covers one page only.",
                          retry="after_fresh_diff", recovery="Keep each page in one destination before registering a test.")
        destination = destinations[0]
        page = next(entry for entry in destination["pages"] if entry["page_key"] == page_key)
        slots = {slot["version"]: slot for slot in page["versions"]}
        labels = [slot["version"] for slot in page["versions"]]
        if sorted(labels) != ["A", "B"]:
            raise _Refuse("missing_prerequisite",
                          f"Page {page_key} needs two different stored versions, A and B, before a test can be registered; "
                          f"it has {', '.join(labels) or 'none'}.",
                          retry="after_fresh_diff", recovery="Build and store both versions of the page first.")
        if slots["A"]["page_id"] is not None and slots["A"]["page_id"] == slots["B"]["page_id"]:
            raise _Refuse("conflict",
                          "Versions A and B point at the same page, so the baseline and challenger are the same version.",
                          retry="after_fresh_diff", recovery="Store version B on its own page before registering the test.")
        if slots["A"]["revision"] != args["baseline_revision"] or slots["B"]["revision"] != args["challenger_revision"]:
            raise _Refuse("stale_revision",
                          f"The destination names version A revision {slots['A']['revision']} and version B revision "
                          f"{slots['B']['revision']}; the test asks for revisions {args['baseline_revision']} and "
                          f"{args['challenger_revision']}.",
                          retry="after_fresh_diff", recovery="Read the destination's two versions, then register those revisions.")

        a_ref = self.history.page_revision(client_id, run_id, f"{run_id}:{page_key}:A",
                                           revision=args["baseline_revision"])
        if a_ref is None:
            raise _Refuse("missing_prerequisite",
                          f"Version A revision {args['baseline_revision']} is not stored for page {page_key}; a test needs two stored versions behind it.",
                          retry="after_fresh_diff", recovery="Store version A's page revision first.")
        b_ref = self.history.page_revision(client_id, run_id, f"{run_id}:{page_key}:B",
                                           revision=args["challenger_revision"])
        if b_ref is None:
            raise _Refuse("missing_prerequisite",
                          f"Version B revision {args['challenger_revision']} is not stored for page {page_key}; a test needs two stored versions behind it.",
                          retry="after_fresh_diff", recovery="Build and store version B's page revision first.")
        a_body, b_body = a_ref["body"], b_ref["body"]
        if a_ref.get("kind") != "page_revision" or a_body.get("page_key") != page_key or a_body.get("version") != "A":
            raise _Refuse("missing_prerequisite", f"The stored revision for version A is not page {page_key}'s version A.",
                          retry="after_fresh_diff", recovery="Store version A's page revision under this page.")
        if b_ref.get("kind") != "page_revision" or b_body.get("page_key") != page_key or b_body.get("version") != "B":
            raise _Refuse("missing_prerequisite", f"The stored revision for version B is not page {page_key}'s version B.",
                          retry="after_fresh_diff", recovery="Store version B's page revision under this page.")

        version_b = args["version_b"]
        stored_version_b = b_body.get("version_b")
        if stored_version_b is None:
            raise _Refuse("missing_prerequisite",
                          "Version B carries no Version B record (its idea, reason and number to move), so no test is registered from it.",
                          retry="after_fresh_diff", recovery="Build version B as one named idea with its version-b record first.")
        if stored_version_b != version_b:
            raise _Refuse("invalid_input", "The Version B record given is not the one stored with version B's revision.",
                          recovery="Register from the Version B record stored with version B.")

        page_kind = a_body.get("page_kind")
        temperature = a_body.get("visitor_temperature") or "cold"
        if b_body.get("page_kind") != page_kind:
            raise _Refuse("invalid_input", "The two stored versions are not the same kind of page.",
                          recovery="Store both versions as the same page kind.")
        if (b_body.get("visitor_temperature") or "cold") != temperature:
            raise _Refuse("invalid_input", "The two stored versions name different visitor temperatures.",
                          recovery="Store both versions for the same visitor temperature.")

        try:
            rules = self.playbooks.rules(client_id, run_id)
        except NotAvailable as exc:
            raise _Refuse("unavailable", f"The playbook rules cannot be read: {exc}.", retry="same_request",
                          recovery="Make the campaign's confirmed offer available first.") from None
        if not rules:
            raise _Refuse("missing_prerequisite",
                          "The playbook rules are not known for this campaign, so the test's metric and quality event cannot be checked.",
                          retry="after_fresh_diff", recovery="Confirm the offer so the playbook rules exist.")
        if args["metric"] != rules["primary_record"]:
            raise _Refuse("invalid_input",
                          f"This campaign's playbook counts {rules['primary_record']} as its result, not {args['metric']}.",
                          recovery="Set metric to the playbook's primary record.")
        if version_b["number_to_move"] != args["metric"]:
            raise _Refuse("invalid_input",
                          f"The Version B record moves {version_b['number_to_move']}, which is not the test's metric {args['metric']}.",
                          recovery="Register the test for the one number the Version B record names.")
        if quality["metric"] != rules["quality_event"]:
            raise _Refuse("invalid_input",
                          f"This campaign's playbook measures quality by {rules['quality_event']}, not {quality['metric']}.",
                          recovery="Set the quality metric to the playbook's quality event.")

        try:
            next_idea = self.learning_ledger.next_idea(client_id, page_kind, temperature)
            # B2 needs a paid picture and B8 real proof: an owner may have neither, so the idea after them is good too
            without = self.learning_ledger.next_idea(client_id, page_kind, temperature, not_possible=("B2", "B8"))
        except NotAvailable as exc:
            raise _Refuse("unavailable", f"The learning ledger cannot be read: {exc}.", retry="same_request",
                          recovery="Make the client's learning ledger available first.") from None
        if next_idea is None:
            raise _Refuse("conflict", "The learning ledger has no untested idea left for this page kind and visitor temperature.",
                          recovery="Choose another page kind or review the ledger's finished tests.")
        if version_b["idea"] not in (next_idea, without):
            raise _Refuse("invalid_input",
                          f"The learning ledger picks idea {next_idea} next for this page kind and visitor temperature, not {version_b['idea']}.",
                          recovery=f"Build version B with idea {next_idea}, or finish the earlier tests first.")

        if baseline is not None:
            target_rate = round(baseline + gain / 100.0, 10)
            if target_rate > 1.0:
                raise _Refuse("invalid_input",
                              f"A {_show(gain)}-point gain over a {_show(baseline * 100)}% baseline goes past 100%.",
                              recovery="Lower the useful gain or use a baseline where the gain can happen.")
            if target_rate <= baseline:
                raise _Refuse("invalid_input",
                              "A useful gain that small rounds away; it cannot set a measurable threshold.",
                              recovery="Give min_gain_points as a real percentage-point gain.")
        forecast = sample_forecast(baseline, gain, args["target_total"])
        if forecast["feasible"] is False:
            raise _Refuse("invalid_input",
                          f"This plan cannot show a {_show(gain)}-point gain over a {_show(baseline * 100)}% baseline: about "
                          f"{forecast['total']} visitors ({forecast['per_arm']} per version) are needed, but the sample target is {args['target_total']}.",
                          recovery="Raise the sample target, choose a smaller useful gain, or test a higher-traffic page.")
        traffic = self._traffic_forecast(client_id, location_id, run_id, args["target_total"], args["max_enrollment_days"])
        if traffic["feasible"] is False:
            raise _Refuse("invalid_input",
                          f"At {traffic['assigned']} visitors in the last {TRAFFIC_WINDOW_DAYS} days, reaching {args['target_total']} takes about "
                          f"{traffic['days_to_target']} days; this plan allows only {args['max_enrollment_days']} days for enrollment.",
                          recovery="Raise the enrollment deadline, lower the sample target, or use a higher-traffic page.")

        baseline_slot, challenger_slot = slots["A"], slots["B"]
        at = self._at()
        experiment = records.new(
            "experiment", **{key: command[key] for key in records.SCOPE},
            experiment_id=experiment_id, revision=1, state="planned",
            route={"destination_id": destination["destination_id"], "page_key": page_key},
            page_kind=page_kind, visitor_temperature=temperature, owner=command["principal"]["id"],
            hypothesis=_one_line(f"{version_b['idea']} should move {version_b['number_to_move']}: {version_b['reason']}"),
            unit="visitor",
            eligible=_one_line(f"Visitors of page {page_key} only; other pages, unknown sources, test traffic and visits "
                               f"outside the enrollment window are not enrolled."),
            baseline_rate=baseline, spend_limit=copy.deepcopy(args["spend_limit"]),
            undo=_one_line(f"Version A revision {args['baseline_revision']} stays stored and goes back in if the test is stopped or fails verification."),
            baseline={"version": "A", "revision": args["baseline_revision"]},
            challenger={"version": "B", "revision": args["challenger_revision"]},
            version_b=copy.deepcopy(version_b),
            stopping_rule={"min_days": args["min_days"], "max_enrollment_days": args["max_enrollment_days"],
                           "target_total": args["target_total"]},
            outcome={"metric": args["metric"], "window_days": args["outcome_window_days"], "min_gain_points": gain},
            quality=copy.deepcopy(quality), decision=None, frozen_evidence=None, authority="ask_owner",
            old_route=baseline_slot["page_id"], new_route=None, recovery_status="ready")
        plan_id = f"{run_id}:{experiment_id}:plan"
        plan = records.new(
            "stored_record", **{key: command[key] for key in records.SCOPE}, kind="experiment_plan",
            record_id=plan_id, revision=1,
            body={"experiment_id": experiment_id, "page_key": page_key,
                  "destination_id": destination["destination_id"],
                  "baseline": {"version": "A", "revision": args["baseline_revision"]},
                  "challenger": {"version": "B", "revision": args["challenger_revision"]},
                  "version_b": copy.deepcopy(version_b), "metric": args["metric"], "min_gain_points": gain,
                  "baseline_rate": baseline, "spend_limit": copy.deepcopy(args["spend_limit"]),
                  "target_total": args["target_total"], "min_days": args["min_days"],
                  "max_enrollment_days": args["max_enrollment_days"], "outcome_window_days": args["outcome_window_days"],
                  "quality": copy.deepcopy(quality), "split": [50, 50], "exclusions": predeclared_exclusions(),
                  "sample_forecast": forecast, "traffic_forecast": traffic,
                  "thresholds": {"min_gain_points": gain, "target_total": args["target_total"], "min_days": args["min_days"],
                                 "max_enrollment_days": args["max_enrollment_days"],
                                 "outcome_window_days": args["outcome_window_days"],
                                 "max_loss_points": quality["max_loss_points"],
                                 "min_mature_per_arm": quality["min_mature_per_arm"],
                                 "quality_window_days": quality["window_days"]},
                  "frozen_at": at})
        with self.store.transaction(client_id):
            if self.store.get(client_id, "experiment", experiment_id) is not None:
                raise _Refuse("conflict", "The experiment was registered by another request.",
                              recovery="Read the experiment's present revision.")
            if self.store.get(client_id, "experiment_plan", plan_id) is not None:
                raise _Refuse("conflict", "A plan is already stored for this experiment id.",
                              recovery="Choose a new experiment id.")
            active = self.active_test(client_id, run_id, page_key)
            if active is not None:
                raise _Refuse("conflict",
                              f"Another test is already active on page {page_key} (experiment {active['experiment_id']}); "
                              f"one active splitter is allowed per page.",
                              retry="after_fresh_diff", recovery="Wait for the active test to finish or pick another page.")
            self.store.put("experiment", experiment)
            self.store.put("experiment_plan", plan)
        return self._done(command, experiment_id, page_key, args["baseline_revision"], args["challenger_revision"], 1)
