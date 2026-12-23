"""W01 and W02 entry restrictions, inspected by page, by form and by channel (F27-A1).

Each submission is taken only from the one selected form of the one location, on the channel that
form serves, for the page and version whose version mark it carries. A native lead form is
restricted to its Facebook page (Page Is) and its form (Form Is), or to its TikTok form.
"""
from __future__ import annotations

from . import marks, workflows

WEB_CHANNEL = "web_form"
NATIVE_CHANNELS = ("meta_lead", "tiktok_lead")
CHANNELS = (WEB_CHANNEL,) + NATIVE_CHANNELS
FORM_COPY = "form_copy"


def _id(value):
    return isinstance(value, str) and bool(marks.PAGE_KEY.match(value))


def entries(form_copies, native_forms=()):
    """The W01 entries (one per built form copy) and the W02 entries (one per native lead form).

    `form_copies` are stored records of the kind `form_copy`; `native_forms` are the mapped lead
    forms: {location_id, channel, page_key, version, form_id, page_id (Meta only)}.
    """
    rows = []
    for record in form_copies:
        body = record["body"]
        rows.append({"workflow": "W01", "location_id": record["location_id"], "page_key": body["page_key"],
                     "version": body["version"], "channel": WEB_CHANNEL, "form_id": body["form_id"],
                     "version_tag": body["version_tag"]})
    for native in native_forms:
        channel = native.get("channel")
        if channel not in NATIVE_CHANNELS:
            raise ValueError(f"{channel!r} is not a native lead channel")
        row = {"workflow": "W02", "location_id": native.get("location_id"), "page_key": native.get("page_key"),
               "version": native.get("version"), "channel": channel, "form_id": native.get("form_id")}
        try:
            row["version_tag"] = marks.version_tag(native.get("page_key"), native.get("version"))
        except ValueError:
            row["version_tag"] = None
        if channel == "meta_lead":
            row["page_id"] = native.get("page_id")
        rows.append(row)
    return rows


def inspect(rows):
    """Inspect every entry's restriction by page, by form and by channel.

    An entry is restricted when it names one page, one form of one location and one channel the
    workflow serves, and its version mark is that page and version's own. Returns
    {"ok": bool, "rows": [...], "problems": [...]}.
    """
    out, problems = [], []
    for row in rows:
        found = []
        workflow = row.get("workflow")
        location_id, page_key, version = row.get("location_id"), row.get("page_key"), row.get("version")
        channel, form_id = row.get("channel"), row.get("form_id")
        if workflow not in workflows.WORKFLOW_IDS:
            found.append(f"{workflow!r} is not W01 or W02")
        if channel not in CHANNELS:
            found.append(f"{channel!r} is not a form channel")
        elif workflow in workflows.WORKFLOW_IDS and channel not in workflows.WORKFLOW_CHANNELS[workflow]:
            found.append(f"{workflow} does not start on {channel}")
        if not _id(location_id):
            found.append("no location is named")
        if not isinstance(page_key, str) or not marks.PAGE_KEY.match(page_key):
            found.append("not restricted to one page")
        if version not in marks.VERSIONS:
            found.append("not restricted to one version")
        if not _id(form_id):
            found.append("not restricted to one selected form")
        tag = None
        if isinstance(page_key, str) and version in marks.VERSIONS:
            try:
                tag = marks.version_tag(page_key, version)
            except ValueError as exc:
                found.append(str(exc))
        if tag and row.get("version_tag") not in (None, tag):
            found.append(f"the version mark {row.get('version_tag')!r} does not belong to {page_key} {version}")
        if channel == "meta_lead" and not _id(row.get("page_id")):
            found.append("a Meta lead form is restricted by its Page Is and its Form Is")
        if channel == "tiktok_lead" and "page_id" in row:
            found.append("a TikTok lead form is restricted to its form, not a page")
        out.append({"workflow": workflow, "location_id": location_id, "page_key": page_key, "version": version,
                    "channel": channel, "form_id": form_id, "version_tag": tag,
                    **({"page_id": row.get("page_id")} if channel == "meta_lead" else {}),
                    "restricted": not found, "problems": found,
                    "restrictions": {"by_page": page_key, "by_form": form_id, "by_channel": channel}})

    def note(row, message):
        if message not in row["problems"]:
            row["problems"].append(message)
            row["restricted"] = False

    claims, forms_seen = {}, {}
    for row in out:
        claims.setdefault((row["location_id"], row["workflow"], row["page_key"], row["version"], row["channel"]), set()).add(row["form_id"])
        forms_seen.setdefault((row["location_id"], row["form_id"]), []).append(row)
    for (location_id, form_id), group in forms_seen.items():
        keys = {(row["workflow"], row["page_key"], row["version"], row["channel"]) for row in group}
        if len(keys) > 1:
            message = ("a native lead form cannot also be the web form" if len({key[0] for key in keys}) > 1
                       else "both versions of a page place their own copy of the form, never one form twice")
            for row in group:
                note(row, message)
    for rows_for_key in claims.values():
        if len(rows_for_key) > 1:
            for row in out:
                key = (row["location_id"], row["workflow"], row["page_key"], row["version"], row["channel"])
                if claims.get(key) is rows_for_key:
                    note(row, "two forms claim one page, version and channel")
    for row in out:
        problems.extend(f"{row['workflow']} {row['page_key']} {row['version']} {row['channel']}: {problem}"
                        for problem in row["problems"])
    return {"ok": not problems, "rows": out, "problems": problems}


def match(rows, submission):
    """The entry a submission belongs to: same location, channel and selected form (and page, for a Meta lead). None: no selected form fits."""
    for row in rows:
        if row.get("location_id") != submission.get("location_id"):
            continue
        if row.get("channel") != submission.get("channel") or row.get("form_id") != submission.get("form_id"):
            continue
        if row.get("channel") == "meta_lead" and row.get("page_id") != submission.get("page_id"):
            continue
        return row
    return None
