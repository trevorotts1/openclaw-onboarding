"""The deterministic arithmetic of REA section 5: eligibility, imbalance, maturity, the pooled
two-proportion z test, the 95% interval, useful gain and the quality gate.

Every number comes from the frozen records passed in. No model, provider or clock is read here;
time is compared only when the caller gives the plan's dates.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import NamedTuple, Optional, Tuple

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal

Z_THRESHOLD = 1.96        # REA rule 7: B needs z >= 1.96
Z_CRITICAL_95 = 1.96      # REA rule 6: a 95% interval
IMBALANCE_LIMIT = 10.828  # REA rule 5: flag (A - B)^2 / total above this
LOW_COUNT = 10            # REA rule 6: no promotion with fewer than 10 successes or 10 failures
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class Arm(NamedTuple):
    """One arm's denominator and confirmed outcomes, or the reason it cannot be judged yet."""
    visitors: Optional[int]
    outcomes: Optional[int]
    problem: Optional[Tuple[str, str]]


class Boundary(NamedTuple):
    """Where a test stands on its clock."""
    state: str
    enrollment_ends_at: str
    decides_at: str
    reason: str


def parse_time(value):
    """A UTC datetime from a frozen time string or a datetime that names its zone."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise Refusal("a time must name its zone")
        return value.astimezone(timezone.utc).replace(microsecond=0)
    if not isinstance(value, str):
        raise Refusal(f"{value!r} is not a UTC time")
    try:
        return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        raise Refusal(f"{value!r} is not a UTC time in the form YYYY-MM-DDTHH:MM:SSZ") from None


def eligible_counts(counts, metric):
    """One arm's denominator (eligible units assigned once) and confirmed outcomes for `metric`.

    None is never read as nought: an uncounted total or metric waits, and outcomes above the
    assigned units are corrupted data that needs repair.
    """
    visitors = counts["assigned"]
    if visitors is None:
        return Arm(None, None, ("wait", "the assigned eligible units are not counted yet"))
    if visitors == 0:
        return Arm(0, 0, ("wait", "no eligible visitors have been assigned yet"))
    by_kind = counts["by_kind"]
    if metric in by_kind and by_kind[metric] is None:
        return Arm(visitors, None, ("wait", f"the confirmed {metric} outcomes are not counted yet"))
    outcomes = by_kind.get(metric, 0)
    if outcomes > visitors:
        return Arm(visitors, outcomes,
                   ("repair", f"{outcomes} confirmed {metric} outcomes exceed {visitors} assigned eligible units"))
    return Arm(visitors, outcomes, None)


def low_counts(visitors, outcomes):
    """A reason when fewer than ten successes or ten failures sit in the arm; else None."""
    if outcomes < LOW_COUNT or visitors - outcomes < LOW_COUNT:
        return f"fewer than {LOW_COUNT} successes or {LOW_COUNT} failures ({outcomes} of {visitors})"
    return None


def imbalance(a_count, b_count):
    """(A - B)^2 / total for a planned equal split: the daily diagnostic of REA rule 5."""
    total = a_count + b_count
    return 0.0 if total == 0 else (a_count - b_count) ** 2 / total


def time_boundary(experiment, *, started_at, as_of, enrollment_ended_at=None, assigned=None):
    """Where the test stands on its clock: enrolling, waiting, or ready to decide once.

    Enrollment runs to the first daily cutoff with the planned total and min_days behind it, and
    never past max_enrollment_days. The longer of the outcome and quality windows then runs before
    the one decision (REA rule 4). Without an explicit enrollment end the latest legal day is used:
    running totals alone never show the first cutoff at which the sample target was reached.
    """
    rule = experiment["stopping_rule"]
    min_days, max_days = rule["min_days"], rule["max_enrollment_days"]
    if max_days < min_days:
        raise Refusal("the plan's max_enrollment_days is before its min_days")
    start, now = parse_time(started_at), parse_time(as_of)
    if now < start:
        raise Refusal("as_of is before the test started")
    earliest = start + timedelta(days=min_days)
    latest = start + timedelta(days=max_days)
    if enrollment_ended_at is not None:
        ended = parse_time(enrollment_ended_at)
        if ended < start:
            raise Refusal("enrollment cannot end before the test starts")
        if ended > latest:
            raise Refusal("enrollment cannot run past max_enrollment_days")
    else:
        ended = latest
    window = max(experiment["outcome"]["window_days"], experiment["quality"]["window_days"])
    decides = max(ended, earliest) + timedelta(days=window)
    ended_text, decides_text = records.time_text(ended), records.time_text(decides)
    if now < ended:
        return Boundary("enrolling", ended_text, decides_text,
                        f"enrollment is still open until {ended_text}; do not declare a winner before the cutoff")
    if now < decides:
        return Boundary("waiting", ended_text, decides_text,
                        f"enrollment ended at {ended_text}; wait until {decides_text} for the result and quality windows to close")
    return Boundary("ready", ended_text, decides_text, "the time boundary has passed")


def difference_points(n_a, s_a, n_b, s_b):
    """Difference in percentage points, signed B minus A."""
    if n_a <= 0 or n_b <= 0:
        raise Refusal("a difference needs a visitor in each arm")
    return float((Fraction(s_b, n_b) - Fraction(s_a, n_a)) * 100)


def pooled_z(n_a, s_a, n_b, s_b):
    """The pooled two-proportion z test (REA rule 6); positive means B is ahead."""
    if n_a <= 0 or n_b <= 0:
        raise Refusal("a pooled test needs a visitor in each arm")
    pooled = Fraction(s_a + s_b, n_a + n_b)
    if pooled in (0, 1):
        return 0.0
    p = float(pooled)
    return float(Fraction(s_b, n_b) - Fraction(s_a, n_a)) / math.sqrt(p * (1.0 - p) * (1.0 / n_a + 1.0 / n_b))


def interval_points(n_a, s_a, n_b, s_b, *, z=Z_CRITICAL_95):
    """The 95% interval of B minus A in points, from each arm's own variance (REA rule 6)."""
    if n_a <= 0 or n_b <= 0:
        raise Refusal("an interval needs a visitor in each arm")
    r_a, r_b = Fraction(s_a, n_a), Fraction(s_b, n_b)
    half = z * math.sqrt(float(r_a * (1 - r_a)) / n_a + float(r_b * (1 - r_b)) / n_b) * 100
    points = difference_points(n_a, s_a, n_b, s_b)
    return [points - half, points + half]


def useful_gain(points, min_gain_points):
    """B must reach the predeclared minimum observed gain as well as the z threshold."""
    return points >= min_gain_points


def difference_test(n_a, s_a, n_b, s_b):
    """The frozen numbers of one test: rates, signed difference, z and the 95% interval."""
    points = round(difference_points(n_a, s_a, n_b, s_b), 6)
    z = round(pooled_z(n_a, s_a, n_b, s_b), 6)
    low, high = interval_points(n_a, s_a, n_b, s_b)
    return {
        "a": {"visitors": n_a, "outcomes": s_a, "rate": round(s_a / n_a, 6)},
        "b": {"visitors": n_b, "outcomes": s_b, "rate": round(s_b / n_b, 6)},
        "difference_points": points,
        "z": z,
        "interval_points": [round(low, 6), round(high, 6)],
        "winner": None,
        "quality_ok": None,
    }


def maturity(experiment, a, b):
    """(mature, reason): both arms hold the planned mature primary records and the quality metric."""
    rule = experiment["quality"]
    m_a, m_b = a.get("mature_by_kind"), b.get("mature_by_kind")
    if m_a is None or m_b is None:
        return False, "the outcome counts hold no mature records yet"
    metric, base = rule["metric"], experiment["outcome"]["metric"]
    base_a, base_b = m_a.get(base, 0), m_b.get(base, 0)
    if base_a == 0 or base_b == 0:
        return False, f"no mature {base} records are counted in an arm yet ({base_a} and {base_b})"
    if base_a < rule["min_mature_per_arm"] or base_b < rule["min_mature_per_arm"]:
        return False, (f"fewer than {rule['min_mature_per_arm']} mature {base} records in an arm "
                       f"({base_a} and {base_b})")
    if metric not in m_a or metric not in m_b:
        return False, f"no mature {metric} records are counted yet"
    return True, f"at least {rule['min_mature_per_arm']} mature {base} records in each arm"


def quality_gate(experiment, a, b):
    """(quality_ok, reason). None: mature records are not there yet; False: the quality fall is too large.

    REA rule 7: complete, mature records and no fall greater than the plan's allowance in the quality
    metric per primary result, with the planned number of mature primary records in each arm.
    """
    ready, why = maturity(experiment, a, b)
    if not ready:
        return None, why
    rule = experiment["quality"]
    metric, base = rule["metric"], experiment["outcome"]["metric"]
    rate_a = Fraction(a["mature_by_kind"][metric], a["mature_by_kind"][base])
    rate_b = Fraction(b["mature_by_kind"][metric], b["mature_by_kind"][base])
    loss = float((rate_a - rate_b) * 100)
    if loss > rule["max_loss_points"]:
        return False, f"{metric} fell by {round(loss, 6)} points, more than the {rule['max_loss_points']} allowed"
    return True, f"{metric} moved by {round(float((rate_b - rate_a) * 100), 6)} points; {why}"


def pick_verdict(z, points, min_gain_points, quality_ok):
    """The verdict from the frozen numbers: B needs both the z threshold and the useful gain."""
    if z >= Z_THRESHOLD and useful_gain(points, min_gain_points):
        if quality_ok is True:
            return "recommend_b"
        if quality_ok is False:
            return "repair"
        return "wait"
    if z <= -Z_THRESHOLD:
        return "keep_a"
    return "inconclusive"
