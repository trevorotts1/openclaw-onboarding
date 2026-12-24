"""F44 decision calculation: turn the frozen experiment and arm counts into one Decision record.

    from ufa.experiments.evaluate.decision import DecisionCalculator
    record = DecisionCalculator(now=clock).decide(experiment, counts_a, counts_b, reconciliation)

The verdict comes only from the arithmetic in evaluate.py. No written statement, model sentence or
claim in the experiment is read for it, and every record returned passes records.check("decision").
"""
from __future__ import annotations

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal
from ufa.experiments.evaluate import evaluate as calc


def _line(text):
    """One plain line for a decision's reason: no newlines, at most 300 characters."""
    clean = " ".join(str(text).split())
    return clean[:300] if clean else "No reason was given."


def _number(value):
    return f"{float(value):g}"


def evidence_file(experiment):
    """The decision's own file in the run folder: a planned test's id holds colons, and a path carries none."""
    return f"tests/{experiment['experiment_id'].replace(':', '+')}.json"


def _record(experiment, decided_at, cutoff, verdict, number_verdict, reason):
    return records.new(
        "decision",
        **{key: experiment[key] for key in records.SCOPE},
        decision_id=f"decision:{experiment['experiment_id']}",
        experiment_id=experiment["experiment_id"],
        page_key=experiment["route"]["page_key"],
        idea=experiment["version_b"]["idea"],
        page_kind=experiment["page_kind"],
        visitor_temperature=experiment["visitor_temperature"],
        metric=experiment["outcome"]["metric"],
        verdict=verdict,
        number_verdict=number_verdict,
        reason=_line(reason),
        cutoff=cutoff,
        decided_at=decided_at,
        evidence=f"runs/{experiment['run_id'].replace(':', '+')}/{evidence_file(experiment)}",
    )


class DecisionCalculator:
    """F44 behind F01's `decisions` interface: one pure calculation over frozen records."""

    def __init__(self, *, now, started_at_of=None):
        """`started_at_of(experiment)` gives the test's recorded start time text, or None."""
        if not callable(now):
            raise Refusal("now must be a function that returns the present UTC datetime")
        self.now, self.started_at_of = now, started_at_of

    def decide(self, experiment, a, b, reconciliation, *, cutoff=None, started_at=None,
               enrollment_ended_at=None):
        """The Decision for one test from its two arms' outcome_counts and its reconciliation.

        `started_at`, or else `started_at_of`, turns on the time boundary from the plan's stopping
        rule. `cutoff` records the cohort cutoff; when none is given the decision time is its own cutoff.
        """
        experiment = records.check("experiment", experiment)
        a = records.check_shape("outcome_counts", a)
        b = records.check_shape("outcome_counts", b)
        reconciliation = records.check_shape("reconciliation", reconciliation)
        at = calc.parse_time(self.now())
        at_text = records.time_text(at)
        chosen_cutoff = records.time_text(calc.parse_time(cutoff)) if cutoff is not None else None
        if started_at is None and self.started_at_of is not None:
            started_at = self.started_at_of(experiment)
            if started_at is None:
                return _record(experiment, at_text, chosen_cutoff or at_text, "wait", None,
                               "The test has no recorded start, so the clock cannot be checked.")
        if enrollment_ended_at is not None and started_at is None:
            raise Refusal("enrollment_ended_at needs started_at")

        if started_at is not None:
            assigned = sum(n for n in (a["assigned"], b["assigned"]) if isinstance(n, int))
            boundary = calc.time_boundary(experiment, started_at=started_at, as_of=at,
                                          enrollment_ended_at=enrollment_ended_at, assigned=assigned)
            record_cutoff = chosen_cutoff or boundary.enrollment_ends_at
            if boundary.state != "ready":
                return _record(experiment, at_text, record_cutoff, "wait", None,
                               f"The clock is not ready: {boundary.reason}.")
        else:
            record_cutoff = chosen_cutoff or at_text

        if not reconciliation["trusted"]:
            gaps = "; ".join(reconciliation["gaps"]) or "a source is missing or stale"
            return _record(experiment, at_text, record_cutoff, "repair", None,
                           f"The numbers cannot be trusted yet: {gaps}. Fix the sources before deciding.")

        metric = experiment["outcome"]["metric"]
        arm_a, arm_b = calc.eligible_counts(a, metric), calc.eligible_counts(b, metric)
        for label, arm in (("A", arm_a), ("B", arm_b)):
            if arm.problem:
                verdict, why = arm.problem
                return _record(experiment, at_text, record_cutoff, verdict, None, f"{label}: {why}.")

        for label, arm in (("A", arm_a), ("B", arm_b)):
            why = calc.low_counts(arm.visitors, arm.outcomes)
            if why:
                return _record(experiment, at_text, record_cutoff, "wait", None,
                               f"{label}: {why}; too few to decide yet.")

        total = arm_a.visitors + arm_b.visitors
        target = experiment["stopping_rule"]["target_total"]
        if total < target:
            return _record(experiment, at_text, record_cutoff, "wait", None,
                           f"The test has {total} of its {target} planned assigned units; do not declare a winner on a low sample.")

        spread = calc.imbalance(arm_a.visitors, arm_b.visitors)
        if spread > calc.IMBALANCE_LIMIT:
            return _record(experiment, at_text, record_cutoff, "repair", None,
                           f"Traffic is imbalanced: (A {arm_a.visitors} - B {arm_b.visitors}) squared over {total} "
                           f"is {round(spread, 3)}, above {calc.IMBALANCE_LIMIT}. Investigate before deciding.")

        numbers = calc.difference_test(arm_a.visitors, arm_a.outcomes, arm_b.visitors, arm_b.outcomes)
        quality_ok, quality_why = calc.quality_gate(experiment, a, b)
        numbers["quality_ok"] = quality_ok
        points, z = numbers["difference_points"], numbers["z"]
        minimum = _number(experiment["outcome"]["min_gain_points"])
        verdict = calc.pick_verdict(z, points, experiment["outcome"]["min_gain_points"], quality_ok)
        if verdict == "recommend_b":
            numbers["winner"] = "B"
            reason = (f"B is ahead by {points} points (z {z}), past the {minimum} point minimum, "
                      "and the quality check passed.")
        elif verdict == "keep_a":
            numbers["winner"] = "A"
            reason = f"B is behind by {abs(points)} points (z {z}); A is clearly ahead."
        elif verdict == "inconclusive":
            numbers["winner"] = None
            if z >= calc.Z_THRESHOLD:
                reason = (f"B is ahead by {points} points (z {z}), short of the {minimum} point minimum; "
                          "no clear winner, so A stays.")
            else:
                reason = f"The difference is {points} points (z {z}); no clear winner, so A stays."
        elif verdict == "repair":
            numbers["winner"] = None
            reason = f"B is ahead by {points} points (z {z}) but {quality_why}; repair before recommending it."
        else:  # wait for mature quality records
            numbers["winner"] = None
            reason = f"B is ahead by {points} points (z {z}) but {quality_why}; wait for mature records."
        return _record(experiment, at_text, record_cutoff, verdict, numbers, reason)


def decide(experiment, a, b, reconciliation, *, now, cutoff=None, started_at=None, enrollment_ended_at=None):
    """Module entry point: the same calculation with the clock passed in."""
    return DecisionCalculator(now=now).decide(experiment, a, b, reconciliation, cutoff=cutoff,
                                               started_at=started_at, enrollment_ended_at=enrollment_ended_at)
