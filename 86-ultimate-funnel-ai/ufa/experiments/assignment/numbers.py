"""Visits and sign-ups per page and per version (F43-A6, F43-A7).

Every number is Convert & Flow's own count: its split numbers read through Skill 6's split read
(F25's `convert_flow.split_read`, the operation `funnels.split_stats`), or given by the owner and
labelled so with the date they were given. This product keeps no visit store, and nothing here writes
a visit record. A missing read is reported as not counted, never as zero, and freezes test decisions.
Sign-ups per version come from Convert & Flow's split numbers or from the hidden version mark on the
contact (F27, `marks.version_tag`); until the owner proof that the mark arrives is recorded on the
approved test location, the report says which source it used and why. The main page's visits include
everyone passed on to an audience page and are marked so.
"""
from __future__ import annotations

import copy

from ufa.core.contracts import records, validate
from ufa.journeys.forms import marks, proofs

MAIN_NOTE = "includes people passed on"
SOURCE_CONVERT = "convert_and_flow"
SOURCE_OWNER = "given_by_owner"
SOURCE_NONE = "not_counted"
SIGNUP_SPLIT = "split_numbers"
SIGNUP_MARK = "version_mark"
SPLIT_READ = "convert_flow.split_read"
VERSION_MARK_UNPROVEN = (
    "The hidden version mark on the contact is not proven yet (owner proof version_mark_arrives is unproven), "
    "so sign-ups per version come from Convert & Flow's split numbers."
)


class NumbersError(ValueError):
    """The counts given for a page cannot make a report."""


def _time_ok(text):
    return isinstance(text, str) and not validate.problems(text, {"$ref": "#/$defs/time"}, "common.json")


def _count(value, where):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise NumbersError(f"{where} must be a whole count of zero or more")
    return value


def _page_of(destination, page_key):
    records.check("destination", destination)
    page = next((item for item in destination["pages"] if item["page_key"] == page_key), None)
    if page is None:
        raise NumbersError(f"Page {page_key!r} is not in this campaign's destination.")
    versions = [slot["version"] for slot in page["versions"]]
    if not versions:
        raise NumbersError(f"Page {page_key!r} has no stored version to count.")
    return page, versions


def read_via_skill06(skill06, command):
    """Ask Skill 6 for the split's own numbers. Returns {"numbers", "read_at", "result"} or None.

    None means nothing was counted: Skill 6 refused, failed, did not answer, or left the read for the
    owner by hand. Pass the value as `skill06_read` to `numbers_report`.
    """
    result = records.check("result", skill06.handle(command))
    if result["state"] != "done":
        return None
    details = result.get("details") if isinstance(result.get("details"), dict) else {}
    if details.get("by_hand"):
        return None
    numbers = details.get("numbers")
    if not isinstance(numbers, list) or not numbers:
        return None
    checked = [copy.deepcopy(records.check_shape("test_numbers", row)) for row in numbers]
    return {"numbers": checked, "read_at": result["observed_at"], "result": result}


def contact_sign_ups(page_key, contacts):
    """Sign-ups per version from the hidden version mark on each contact, read from Convert & Flow (F27).

    A contact carries at most one version's hidden Tags mark (`marks.version_tag(page_key, version)`).
    Contacts are deduplicated by their own id when they have one. A contact with no mark for this page
    and a contact with both marks is refused.
    """
    wanted = {version: marks.version_tag(page_key, version) for version in ("A", "B")}
    counts = {version: 0 for version in ("A", "B")}
    seen = set()
    for contact in contacts or []:
        if not isinstance(contact, dict):
            raise NumbersError("Every contact row must be an object.")
        ident = contact.get("id")
        if ident is not None:
            if str(ident) in seen:
                continue
            seen.add(str(ident))
        tags = contact.get("tags")
        if not isinstance(tags, list):
            raise NumbersError("Every contact row needs its tags list.")
        found = [version for version in ("A", "B") if wanted[version] in tags]
        if len(found) > 1:
            raise NumbersError(f"A contact carries more than one version mark for page {page_key}.")
        if found:
            counts[found[0]] += 1
    return counts


def _from_skill06(read, versions):
    if read is None:
        return None
    if not isinstance(read, dict):
        raise NumbersError("The Skill 6 read must be an object.")
    numbers = read.get("numbers")
    if not isinstance(numbers, list) or not numbers:
        return None
    read_at = read.get("read_at")
    if read_at is not None and not _time_ok(read_at):
        raise NumbersError("The read time of the Skill 6 numbers is not a UTC time.")
    by_version = {}
    for row in numbers:
        checked = records.check_shape("test_numbers", row)
        by_version[checked["version"]] = checked
    if not any(version in by_version for version in versions):
        return None
    out = {}
    for version in versions:
        row = by_version.get(version)
        visits = row["visits"] if row else None
        sign_ups = row["sign_ups"] if row else None
        if visits is not None:
            visits = _count(visits, f"visits for version {version}")
        if sign_ups is not None:
            sign_ups = _count(sign_ups, f"sign-ups for version {version}")
        out[version] = {"visits": visits, "sign_ups": sign_ups}
    return {"source": SOURCE_CONVERT, "read_at": read_at, "numbers": out, "given_by_owner": False}


def _owner_field(values, versions, where, *, required):
    if values is None:
        if required:
            raise NumbersError(f"The owner's numbers need {where} for each version.")
        return None
    if not isinstance(values, dict):
        raise NumbersError(f"{where} must map each version to its count.")
    extra = sorted(set(values) - set(versions))
    if extra:
        raise NumbersError(f"{where} names versions this page does not have: {', '.join(extra)}")
    missing = [version for version in versions if version not in values]
    if missing:
        raise NumbersError(f"{where} has no count for version {', '.join(missing)}.")
    return {version: _count(values[version], f"{where}.{version}") for version in versions}


def _from_owner(owner, versions):
    if owner is None:
        return None
    if not isinstance(owner, dict):
        raise NumbersError("The owner's numbers must be an object.")
    read_at = owner.get("read_at")
    if not _time_ok(read_at):
        raise NumbersError("Numbers given by the owner need the date they were given (read_at).")
    visits = _owner_field(owner.get("visits"), versions, "owner visits", required=False)
    sign_ups = _owner_field(owner.get("sign_ups"), versions, "owner sign-ups", required=False)
    if visits is None and sign_ups is None:
        raise NumbersError("The owner's numbers need visits or sign-ups for each version.")
    return {
        "source": SOURCE_OWNER, "read_at": read_at,
        "numbers": {version: {"visits": visits[version] if visits else None,
                              "sign_ups": sign_ups[version] if sign_ups else None}
                    for version in versions},
        "given_by_owner": True,
    }


def _mark_proven(store, client_id, run_id):
    if store is None or not client_id or not run_id:
        return False
    return bool(proofs.trusted(store, client_id, run_id, proofs.VERSION_MARK_ARRIVES))


def _contact_counts(contact_sign_ups_value, versions):
    if contact_sign_ups_value is None:
        return None
    if not isinstance(contact_sign_ups_value, dict):
        raise NumbersError("The contact sign-ups must map each version to its count.")
    missing = [version for version in versions if version not in contact_sign_ups_value]
    if missing:
        raise NumbersError(f"The contact sign-ups have no count for version {', '.join(missing)}.")
    return {version: _count(contact_sign_ups_value[version], f"contact sign-ups.{version}") for version in versions}


def numbers_report(destination, page_key, *, skill06_read=None, owner_given=None, contact_sign_ups=None,
                   version_mark_trusted=None, store=None, client_id=None, run_id=None):
    """The checked visits and sign-ups report for one page and each of its versions.

    `skill06_read` comes from `read_via_skill06`; `owner_given` is {"visits": {...}, "sign_ups": {...},
    "read_at": time}. `contact_sign_ups` is `contact_sign_ups(page_key, contacts)`. When
    `version_mark_trusted` is None the owner proof is read from `store` for this client and run.
    """
    page, versions = _page_of(destination, page_key)
    is_main = page_key == destination["default_page_key"]
    owner_reading = _from_owner(owner_given, versions)
    reading = _from_skill06(skill06_read, versions)
    if (reading is None or not any(reading["numbers"][version]["visits"] is not None for version in versions)) \
            and owner_reading is not None and any(owner_reading["numbers"][version]["visits"] is not None for version in versions):
        reading = owner_reading
    visits = {version: (reading["numbers"][version]["visits"] if reading else None) for version in versions}
    visits_source = reading["source"] if reading else SOURCE_NONE
    visits_read_at = reading["read_at"] if reading else None

    trusted = _mark_proven(store, client_id or destination["client_id"], run_id) if version_mark_trusted is None else bool(version_mark_trusted)
    contacts = _contact_counts(contact_sign_ups, versions)
    missing = [f"Visits for {page_key} version {version}: not counted." for version in versions if visits[version] is None]
    sign_ups = {version: None for version in versions}
    sign_ups_given_by_owner = False
    if trusted and contacts is not None:
        sign_ups = dict(contacts)
        sign_ups_source = SIGNUP_MARK
        sign_ups_reason = (
            "The hidden version mark on the contact is proven on the approved test location, so sign-ups per "
            "version come from the contacts' version marks.")
    else:
        if trusted:
            sign_ups_reason = ("The hidden version mark on the contact is proven, but no contact version-mark counts "
                               "were given, so sign-ups per version come from Convert & Flow's split numbers.")
        elif contacts is not None:
            sign_ups_reason = VERSION_MARK_UNPROVEN + " The contact marks given were not used."
        else:
            sign_ups_reason = VERSION_MARK_UNPROVEN
        sign_reading = reading if reading and all(reading["numbers"][version]["sign_ups"] is not None for version in versions) else None
        if sign_reading is None and owner_reading and all(owner_reading["numbers"][version]["sign_ups"] is not None for version in versions):
            sign_reading = owner_reading
        if sign_reading is not None:
            sign_ups = {version: sign_reading["numbers"][version]["sign_ups"] for version in versions}
            sign_ups_source = SIGNUP_SPLIT
            sign_ups_given_by_owner = sign_reading["given_by_owner"]
            if sign_reading["given_by_owner"]:
                sign_ups_reason += f" They were given by the owner on {sign_reading['read_at']}."
        else:
            sign_ups_source = SOURCE_NONE
            sign_ups_reason += " Convert & Flow's split numbers for sign-ups were not counted either."
    missing.extend(f"Sign-ups for {page_key} version {version}: not counted."
                   for version in versions if sign_ups[version] is None)

    lines = []
    visit_text = ", ".join(f"version {version}: {visits[version]}" for version in versions if visits[version] is not None)
    lines.append(f"Visits for page {page_key}: {visit_text if visit_text else 'not counted'}.")
    if is_main:
        lines.append(f"The main page's visits {MAIN_NOTE}.")
    lines.append(f"Visits source: {visits_source}" + (f" (read at {visits_read_at})." if visits_read_at else "."))
    sign_text = ", ".join(f"version {version}: {sign_ups[version]}" for version in versions if sign_ups[version] is not None)
    lines.append(f"Sign-ups for page {page_key}: {sign_text if sign_text else 'not counted'}.")
    lines.append(f"Sign-ups source: {sign_ups_source}. {sign_ups_reason}")
    decision_frozen = bool(missing)
    return {
        "page_key": page_key,
        "page_role": "main" if is_main else "audience",
        "versions": list(versions),
        "visits": visits,
        "visits_source": visits_source,
        "visits_read_at": visits_read_at,
        "visits_includes_passed_on": bool(is_main),
        "visits_note": MAIN_NOTE if is_main else None,
        "sign_ups": sign_ups,
        "sign_ups_source": sign_ups_source,
        "sign_ups_reason": sign_ups_reason,
        "sign_ups_given_by_owner": sign_ups_given_by_owner,
        "missing": missing,
        "decision_frozen": decision_frozen,
        "frozen_reason": ("Test decisions are frozen: " + " ".join(missing)) if decision_frozen else None,
        "lines": lines,
    }
