"""F17 ad tests: delivered results are reported at the level the platform actually gave (F17-A2), no
causal claim is made from unequal rotation (F17-A3), and Optimize for Me activity is logged.

    from ufa.campaign.creative_matrix import delivery_report, controlled_plan, assess_ad_results
    from ufa.campaign.creative_matrix import log_optimize_for_me

Nothing here calls an ad platform. The readings and arms are what F16's read-back and the platform's
own reports hand over; these rules say what may honestly be reported and claimed from them.
"""
from __future__ import annotations

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, Refusal

# What a delivery reading carries at group level and, when the platform gives it, per creative.
DELIVERY_METRICS = ("impressions", "clicks", "spend", "results")
# Only Meta's own split test is documented in the reviewed REA (section 4). Every other channel stays
# switched off until its own platform documentation is checked; a matching comparison is never assumed.
CONTROLLED_SUPPORT = {"meta": True, "google_search": False, "youtube": False, "tiktok": False}
REQUIRED_ARM_SETTINGS = ("destination_id", "goal", "start", "end")

# Optimize for Me: the guide covers Meta and Google Search campaigns and excludes YouTube, TikTok and
# Performance Max. It needs at least seven days of real data before it changes anything, and its timing
# is unrelated to the page test.
OPTIMIZE_KIND = "optimize_for_me"
OPTIMIZE_CHANNELS = ("meta", "google_search")
EXCLUDED_OPTIMIZE_CHANNELS = ("youtube", "tiktok")
OPTIMIZE_STATES = ("on", "off", "not_available", "unknown")
OPTIMIZE_ENTRY_FIELDS = ("channel", "state", "available_for_account", "changes", "campaign_type")
MIN_DAYS_OF_DATA = 7


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _named_part(name, value):
    if not isinstance(value, str) or not value.strip():
        raise Refusal(f"no {name} is named")
    return value


def _line(value, where):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "\n" in value or "\r" in value:
        raise Refusal(f"{where} must be one plain line of 1 to 300 characters")
    return value


# ---- F17-A2: delivered results stay at the level actually reported -----------------------------------
def _missing_delivery(row):
    return any(row.get(metric) is None for metric in DELIVERY_METRICS)


def delivery_report(group, creatives=None):
    """Delivered results at the level the ad platform actually reported them (F17-A2).

    `group` is the ad group's reading: {"impressions", "clicks", "spend", "results"}, each a number or
    None when the platform did not report it. `creatives` is the per-creative reading the platform
    gave, or None when it gave none: [{"creative_id", "impressions", "clicks", "spend", "results"}].

    When per-creative delivery is missing for any creative, the report stays at `level: "group"`: the
    group total is shown exactly as reported, every creative's `delivered` is None (never nought and
    never an allocated share of the group) and `missing_per_creative` names what is absent. Only when
    every creative has every metric does the level become `creative`. A platform report never says
    which exact headline, text and picture combination a visitor saw, so `combination_level` is False.
    """
    if not isinstance(group, dict):
        raise Refusal("the group reading must be an object")
    rows = [] if creatives is None else list(creatives)
    group_reading = {metric: group.get(metric) for metric in DELIVERY_METRICS}
    missing = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("creative_id"), str) or not row["creative_id"].strip():
            raise Refusal("every per-creative row names its creative_id")
        if _missing_delivery(row):
            missing.append(row["creative_id"])
    complete = bool(rows) and not missing
    report = {
        "level": "creative" if complete else "group",
        "group": group_reading,
        "creatives": [],
        "missing_per_creative": missing,
        "combination_level": False,
        "line": None,
    }
    for row in rows:
        if complete:
            report["creatives"].append({"creative_id": row["creative_id"],
                                        "delivered": {metric: row[metric] for metric in DELIVERY_METRICS},
                                        "missing": False})
        else:
            report["creatives"].append({"creative_id": row["creative_id"], "delivered": None,
                                        "missing": _missing_delivery(row)})
    if complete:
        report["line"] = "Per-creative delivery was reported for every creative; the group total stays as reported."
    elif rows:
        report["line"] = ("Per-creative delivery is missing for "
                          + ", ".join(missing or ["every creative"]) + "; the report stays at group level.")
    else:
        report["line"] = "The platform gave no per-creative delivery; the report stays at group level."
    return report


# ---- F17-A3: no causal claim from unequal rotation, and controlled tests only where supported -------
def controlled_support(channel):
    """Whether `channel` is documented as supporting a matched controlled ad comparison."""
    supported = isinstance(channel, str) and bool(CONTROLLED_SUPPORT.get(channel, False))
    return {
        "channel": channel,
        "supported": supported,
        "reason": ("The platform supports a matched randomized comparison with mutually exclusive groups." if supported
                   else "This channel is not documented as supporting a matched controlled ad comparison; it stays switched off."),
    }


def _settings(arm):
    return {key: value for key, value in arm.items()
            if key not in ("creative_id", "exclusive_group", *DELIVERY_METRICS)}


def controlled_plan(channel, arms, *, assignment_confirmed=False, outcome_reporting_confirmed=False):
    """Check whether a matched controlled ad comparison may be used on this platform.

    A matched comparison is a platform-run randomized experiment with mutually exclusive groups: each
    arm names its own `exclusive_group`, and every setting other than the creative and the group is
    identical across arms: destination_id, goal, start, end and anything else given. Assignment and
    outcome reporting must both be confirmed before any winner is called. Returns
    {"allowed", "channel", "creative_ids", "reasons"}; nothing is sent and no platform is called.
    """
    reasons = []
    if not isinstance(channel, str) or not channel.strip():
        reasons.append("no channel is named")
    elif channel not in CONTROLLED_SUPPORT:
        reasons.append(f"{channel!r} is not a channel with a documented controlled comparison; it stays switched off.")
    elif not controlled_support(channel)["supported"]:
        reasons.append(controlled_support(channel)["reason"])
    if not isinstance(arms, list):
        raise Refusal("arms must be a list")
    if len(arms) < 2:
        reasons.append("a comparison needs at least two arms")
        return {"allowed": False, "channel": channel, "creative_ids": [], "reasons": reasons}
    ids, groups = [], []
    for arm in arms:
        if not isinstance(arm, dict) or not isinstance(arm.get("creative_id"), str) or not arm["creative_id"].strip():
            reasons.append("every arm names its creative_id")
            return {"allowed": False, "channel": channel, "creative_ids": [], "reasons": reasons}
        ids.append(arm["creative_id"])
        groups.append(arm.get("exclusive_group"))
    if len(set(ids)) != len(ids):
        reasons.append("the arms must be different creatives")
    if any(not isinstance(group, str) or not group.strip() for group in groups):
        reasons.append("every arm names its exclusive_group")
    elif len(set(groups)) != len(groups):
        reasons.append("the arms are not mutually exclusive groups")
    for arm in arms:
        missing = [key for key in REQUIRED_ARM_SETTINGS if arm.get(key) is None or arm.get(key) == ""]
        if missing:
            reasons.append(f"{arm['creative_id']} is missing the setting(s) {', '.join(missing)}")
    if all(all(arm.get(key) not in (None, "") for key in REQUIRED_ARM_SETTINGS) for arm in arms):
        settings = [_settings(arm) for arm in arms]
        first = settings[0]
        differing = sorted({key for other in settings[1:] for key in set(first) | set(other)
                            if (key in first) != (key in other) or first.get(key) != other.get(key)})
        if differing:
            reasons.append("the arms differ in the setting(s) " + ", ".join(differing) + "; the comparison is not matched")
    if not assignment_confirmed:
        reasons.append("assignment is not confirmed")
    if not outcome_reporting_confirmed:
        reasons.append("outcome reporting is not confirmed")
    return {"allowed": not reasons, "channel": channel, "creative_ids": ids, "reasons": reasons}


def rotation_balance(arms):
    """'equal', 'unequal' or 'unknown' from the impressions each arm actually got."""
    counts = []
    for arm in arms:
        value = arm.get("impressions") if isinstance(arm, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return "unknown"
        counts.append(value)
    if len(counts) < 2 or not any(counts):
        return "unknown"
    return "equal" if len(set(counts)) == 1 else "unequal"


def _results(arms):
    """Each arm's results count, or None when any arm's results are not counted."""
    counts = []
    for arm in arms:
        value = arm.get("results") if isinstance(arm, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        counts.append(value)
    return counts


def _leader(arms, counts):
    """The creative with the strictly strongest observed result, or None when tied or no counts."""
    if not counts:
        return None
    top = max(counts)
    leaders = [arm["creative_id"] for arm, count in zip(arms, counts) if count == top]
    return leaders[0] if len(leaders) == 1 else None


def assess_ad_results(arms, *, channel, comparison=None):
    """What may honestly be claimed from the actual delivered results of these ad arms (F17-A3).

    `arms`: [{"creative_id", "impressions", "results"}] as the platform reported them (missing is None).
    `comparison`: the result of `controlled_plan`, or None when the arms came from automatic rotation.

    A causal claim (naming a winning creative) needs ALL of: a platform-supported matched controlled
    comparison with confirmed assignment and outcome reporting, equal delivery across the arms, and a
    counted result for every arm with one strictly strongest arm. Otherwise the result is only an
    observed one: the stronger arm may be shown, never called a cause, and a matched controlled test is
    proposed where the platform supports it. Unequal rotation never gives a causal claim.
    """
    if not isinstance(arms, list) or len(arms) < 2:
        raise Refusal("an ad comparison needs at least two arms")
    for arm in arms:
        if not isinstance(arm, dict) or not isinstance(arm.get("creative_id"), str) or not arm["creative_id"].strip():
            raise Refusal("every arm names its creative_id")
    _named_part("channel", channel)
    balance = rotation_balance(arms)
    counts = _results(arms)
    stronger = _leader(arms, counts) if counts is not None else None
    support = controlled_support(channel)["supported"]
    controlled = (isinstance(comparison, dict) and comparison.get("allowed") is True
                  and comparison.get("channel") == channel
                  and comparison.get("creative_ids") == [arm["creative_id"] for arm in arms])
    reasons = []
    if controlled:
        if balance == "unequal":
            reasons.append("The arms were delivered unevenly, so no causal claim may be made from this rotation.")
        elif balance == "unknown":
            reasons.append("Delivery for every arm was not reported, so a causal claim cannot be checked.")
        if counts is None:
            reasons.append("Results are not counted for every arm.")
        elif stronger is None:
            reasons.append("The arms are level on the observed result; no winner is named.")
    else:
        if isinstance(comparison, dict):
            reasons.extend(comparison.get("reasons") or ["The comparison plan does not cover these arms and channel."])
        else:
            reasons.append("The delivery came from the ad network's automatic rotation, not a matched controlled comparison.")
        if balance == "unequal":
            reasons.append("The creatives were delivered unevenly; the difference is an observed result and never proof of cause.")
        elif balance == "unknown":
            reasons.append("Delivery for every arm was not reported; rotation cannot be shown to be balanced.")
        if counts is None:
            reasons.append("Results are not counted for every arm.")
        elif stronger is None:
            reasons.append("The arms are level on the observed result; no winner is named.")
    causal = controlled and balance == "equal" and stronger is not None
    if causal:
        reasons = [f"A matched controlled comparison on {channel} delivered both arms equally; the stronger arm may be named."]
        next_step = None
    elif stronger is not None and support:
        next_step = "Show the stronger observed result and propose a matched controlled test."
    elif stronger is not None:
        next_step = "Show the stronger observed result only; this channel has no supported controlled comparison."
    elif support:
        next_step = "Propose a matched controlled test if a winner is needed."
    else:
        next_step = None
    return {
        "channel": channel,
        "claim": "causal" if causal else ("observed" if stronger is not None else "none"),
        "causal_claim": causal,
        "winner": stronger if causal else None,
        "stronger_observed": stronger,
        "rotation": balance,
        "controlled": controlled,
        "supported_comparison": support,
        "reasons": reasons,
        "next_step": next_step,
        "propose_controlled_test": not causal and support,
    }


# ---- Optimize for Me activity -------------------------------------------------------------------------
def _optimize_entry(entry):
    """The checked fields of one Optimize for Me log entry."""
    if not isinstance(entry, dict):
        raise Refusal("an Optimize for Me entry must be an object")
    unknown = sorted(set(entry) - set(OPTIMIZE_ENTRY_FIELDS))
    if unknown:
        raise Refusal("unknown field(s) in an Optimize for Me entry: " + ", ".join(unknown))
    missing = [field for field in ("channel", "state", "available_for_account", "changes") if field not in entry]
    if missing:
        raise Refusal("missing field(s) in an Optimize for Me entry: " + ", ".join(missing))
    channel, state = entry["channel"], entry["state"]
    if channel in EXCLUDED_OPTIMIZE_CHANNELS:
        raise Refusal(f"Optimize for Me does not cover {channel}; it is for Meta and Google Search campaigns only")
    if channel not in OPTIMIZE_CHANNELS:
        raise Refusal(f"{channel!r} is not a channel Optimize for Me covers")
    campaign_type = entry.get("campaign_type")
    if campaign_type is not None:
        campaign_type = _line(campaign_type, "campaign_type")
        if campaign_type.strip().lower() in ("performance_max", "performance max"):
            raise Refusal("Optimize for Me does not cover Performance Max")
    if state not in OPTIMIZE_STATES:
        raise Refusal(f"an Optimize for Me state is one of {', '.join(OPTIMIZE_STATES)}, not {state!r}")
    available = entry["available_for_account"]
    if not isinstance(available, bool):
        raise Refusal("available_for_account says whether Optimize for Me is available for this account")
    if not isinstance(entry["changes"], list):
        raise Refusal("changes must be a list of plain lines")
    changes = [_line(change, f"changes[{index}]") for index, change in enumerate(entry["changes"])]
    return {"channel": channel, "state": state, "available_for_account": available,
            "changes": changes, "campaign_type": campaign_type}


def log_optimize_for_me(store, client_id, run_id, entry, *, now):
    """Record one observed Optimize for Me state or change in the run's stored log, and return it.

    Only Meta and Google Search are covered; YouTube, TikTok and Performance Max are refused and never
    logged as available. `entry` holds channel, state (on, off, not_available or unknown),
    available_for_account (verified for this account) and changes (plain lines), with optional
    campaign_type. The line notes the seven days of real data it needs and that its timing is unrelated
    to the page test (affects_page_test false). An entry already logged for this run (same channel,
    state, availability, campaign type and changes) is returned, not written twice. The stored_record
    kind is `optimize_for_me`.
    """
    _named(client_id)
    _named_part("run", run_id)
    fields = _optimize_entry(entry)
    campaign = store.get(client_id, "campaign", run_id)
    if not campaign:
        raise Refusal("the campaign for this run is not stored")
    body = {**fields, "min_days_of_data": MIN_DAYS_OF_DATA, "affects_page_test": False,
            "observed_at": records.time_text(now())}
    logged = store.find(client_id, OPTIMIZE_KIND, run_id=run_id)
    given = {key: value for key, value in body.items() if key != "observed_at"}
    for existing in logged:
        if {key: value for key, value in existing["body"].items() if key != "observed_at"} == given:
            return existing
    record = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                         location_id=campaign["location_id"], run_id=run_id, kind=OPTIMIZE_KIND,
                         record_id=f"{run_id}:{len(logged) + 1:04d}", revision=1, body=body)
    return store.put(OPTIMIZE_KIND, record)
