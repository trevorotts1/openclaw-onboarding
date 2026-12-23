"""What a snapshot install would do, worked out from three things and nothing else:

* the clean template: F31's manifest;
* what was bound here before: the body of the binding record (`EMPTY` when there is none);
* what the target location holds now: the inventory, {class: {"complete", "rows"}}. A class that nobody
  could read is not in it. A row is {"id", "name", "definition", "version", "active"}; a definition of
  None means it cannot be read, never that it is empty.

Pure functions: no store, no provider, no clock. Every template asset gets one row whose action is
create, reuse, skip or conflict. A conflict is left exactly as it is.
"""
from __future__ import annotations

import copy
import re

from ufa.installation.snapshot import SnapshotRefusal, digest

EMPTY = {"assets": {}, "pending": {}, "superseded": [], "retiring": [], "retired": [], "switched_on": [], "rollback": None}
ACTIONS = ("create", "reuse", "skip", "conflict")
REASONS = {
    "missing": "It is not there yet.",
    "new_version": "The template has a newer version and nobody changed this one, so the new one is made beside it.",
    "fits": "One that fits is already there, so that one is used.",
    "already_installed": "It is already installed.",
    "already_current": "What is there already matches the new template.",
    "kept_client_edit": "It was changed here, so it stays as it is.",
    "left_out_of_template": "The template no longer has it; what is there stays.",
    "duplicate_in_target": "There is more than one of this name here, as after an import that ran twice.",
    "schema_conflict": "Another one has this name and is built differently.",
    "naming_conflict": "One with almost the same name is already there.",
    "cannot_compare": "One has this name, and it cannot be seen whether it is the same.",
    "ambiguous_reuse": "More than one here would fit, so somebody has to choose.",
    "same_target": "Two parts of the template would use the same one.",
    "client_edit": "It was changed here, or may have been, and the template changed too.",
    "removed_in_target": "It was removed here after it was installed, so it is not put back by itself.",
    "list_incomplete": "The list of what is here is not complete, so it is not known to be missing.",
    "not_readable": "No program can list these; the owner has to give the full list first.",
}


# ---- the clean template ---------------------------------------------------------------------------------
def template_assets(manifest):
    """Every asset of F31's manifest with its logical id, its name in the target and what is known of its
    definition. Two assets that would become one thing are refused."""
    workflows = {row["workflow_id"]: row for row in manifest["workflows"]}
    assets, seen = [], set()
    for entry in manifest["entries"]:
        for item in entry["items"]:
            name, definition, source = f"UFA {item}", None, None
            if entry["class"] == "crm_tag":
                name, definition = item, {}  # a tag is its name
            elif entry["class"] == "crm_pipeline":
                definition = {"stages": list(entry["stages"])}
            elif entry["class"] == "workflow_skeleton":
                name, source = f"UFA {item} {workflows[item]['name']}", workflows[item]["sha256"]
            asset = {"logical_id": f"{entry['class']}:{item}", "class": entry["class"], "name": name, "definition": definition,
                     "sha256": digest([name, definition, source])}
            for mark in (asset["logical_id"], (entry["class"], _loose(name))):
                if mark in seen:
                    raise SnapshotRefusal(f"the template holds {name!r} twice", code="conflict")
                seen.add(mark)
            assets.append(asset)
    return assets


# ---- one thing against another ----------------------------------------------------------------------------
def _loose(name):
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def fits(definition, row):
    """Whether a target row can serve as `definition`; None when one of the two cannot be read."""
    if definition is None or row["definition"] is None:
        return None
    if "stages" in definition:  # extra stages do no harm; the template's own must be there, in order
        have = iter([stage.strip().casefold() for stage in row["definition"]["stages"]])
        return all(any(stage.casefold() == other for other in have) for stage in definition["stages"])
    return definition == row["definition"]


def fingerprint(row):
    """What tells one state of a target row from the next, or None when nothing does."""
    if row["definition"] is not None:
        return digest(row["definition"])
    return f"version:{row['version']}" if row["version"] else None


def edited(bound, row):
    """True, False, or None when it cannot be told."""
    if row["name"] != bound["name"]:
        return True
    now = fingerprint(row)
    return None if now is None or bound["fingerprint"] is None else now != bound["fingerprint"]


# ---- the plan ------------------------------------------------------------------------------------------------
def compare(assets, state, inventory):
    """One row for each template asset in the template's order, then one for each bound asset it left out."""
    rows = [_row(asset, state["assets"].get(asset["logical_id"]), inventory.get(asset["class"])) for asset in assets]
    claimed = [bound["target_id"] for bound in state["assets"].values()] + [r["target_id"] for r in rows if r["action"] == "reuse"]
    for row in rows:
        if row["action"] == "reuse" and claimed.count(row["target_id"]) > 1:
            row.update(action="conflict", reason="same_target")
    known = {asset["logical_id"] for asset in assets}
    return rows + [_say({"logical_id": logical_id, "class": bound["class"], "name": bound["name"]}, "skip", "left_out_of_template", bound["target_id"])
                   for logical_id, bound in state["assets"].items() if logical_id not in known]


def _say(asset, action, reason, target_id=None, **more):
    return {"logical_id": asset["logical_id"], "class": asset["class"], "name": asset["name"], "action": action, "reason": reason,
            "target_id": target_id, **more}


def _create(asset, reason, **more):
    return _say(asset, "create", reason, definition=asset["definition"], sha256=asset["sha256"], **more)


def _row(asset, bound, section):
    changed = bool(bound) and bound["template_sha256"] != asset["sha256"]
    if section is None:
        return _say(asset, "conflict", "not_readable", bound and bound["target_id"]) if changed or not bound else \
            _say(asset, "skip", "already_installed", bound["target_id"])
    if bound:
        here = next((row for row in section["rows"] if row["id"] == bound["target_id"]), None)
        if here:
            return _bound_row(asset, bound, here, changed, section["rows"])
        if not section["complete"]:
            return _say(asset, "conflict" if changed else "skip", "list_incomplete" if changed else "already_installed", bound["target_id"])
    return _new_row(asset, section, was_bound=bool(bound))


def _bound_row(asset, bound, here, changed, rows):
    """Three ways: what was installed, what is there now, and what the template says today."""
    if any(row["name"] == here["name"] and row["id"] != here["id"] for row in rows):
        return _say(asset, "conflict", "duplicate_in_target", here["id"])
    touched = edited(bound, here)
    if not changed:
        return _say(asset, "skip", "kept_client_edit" if touched else "already_installed", here["id"])
    if fits(asset["definition"], here):
        return _say(asset, "skip", "already_current", here["id"])
    if not bound["owned"] or touched is not False:
        return _say(asset, "conflict", "client_edit", here["id"])
    taken, name, number = {_loose(row["name"]) for row in rows}, asset["name"], 2
    while _loose(name) in taken:
        name, number = f"{asset['name']} v{number}", number + 1
    return _create({**asset, "name": name}, "new_version", replaces=here["id"])


def _new_row(asset, section, *, was_bound):
    rows = section["rows"]
    same = [row for row in rows if row["name"] == asset["name"]]
    if len(same) > 1:
        return _say(asset, "conflict", "duplicate_in_target")
    if same:
        answer = fits(asset["definition"], same[0]) if same[0]["id"] else None
        return _reuse(asset, same[0]) if answer else \
            _say(asset, "conflict", "cannot_compare" if answer is None else "schema_conflict", same[0]["id"])
    alike = [row for row in rows if _loose(row["name"]) == _loose(asset["name"])]
    if alike:
        return _say(asset, "conflict", "naming_conflict", alike[0]["id"])
    if asset["class"] == "crm_pipeline":  # a client's own pipeline that fits comes before a new one
        fitting = [row for row in rows if row["id"] and fits(asset["definition"], row)]
        if fitting:
            return _reuse(asset, fitting[0]) if len(fitting) == 1 else _say(asset, "conflict", "ambiguous_reuse")
    if not section["complete"]:
        return _say(asset, "conflict", "list_incomplete")
    return _say(asset, "conflict", "removed_in_target") if was_bound else _create(asset, "missing")


def _reuse(asset, row):
    return _say(asset, "reuse", "fits", row["id"], target_name=row["name"], sha256=asset["sha256"], fingerprint=fingerprint(row))


# ---- the binding record ----------------------------------------------------------------------------------------
def bind(state, logical_id, asked, row, *, owned):
    """Map a logical id to the real one. The one it replaces is kept as the way back."""
    before = state["assets"].get(logical_id)
    if before and before["owned"] and before["target_id"] != row["id"]:
        state["superseded"].append({"logical_id": logical_id, **before})
    state["assets"][logical_id] = {"class": asked["class"], "name": row["name"], "target_id": row["id"], "owned": owned,
                                   "template_sha256": asked["sha256"], "fingerprint": fingerprint(row), "plan_id": asked["plan_id"]}
    state["pending"].pop(logical_id, None)


def settle(state, inventory):
    """The record's body after everything asked for earlier was looked up in the target. Something asked for
    that is there now is ours; a program's write that a complete list does not show never happened; what
    cannot be seen stays pending. What arrived switched on is listed until it is seen switched off."""
    state = copy.deepcopy(state)
    for logical_id, asked in list(state["pending"].items()):
        section = inventory.get(asked["class"])
        if section is None:
            continue
        taken = {bound["target_id"] for bound in state["assets"].values()}
        found = [row for row in section["rows"] if row["name"] == asked["name"] and row["id"] and row["id"] not in taken]
        if len(found) == 1 and fits(asked["definition"], found[0]) is not False:
            bind(state, logical_id, asked, found[0], owned=True)
            if found[0]["active"]:
                state["switched_on"].append(logical_id)
        elif not found and section["complete"] and asked["by_program"]:
            del state["pending"][logical_id]
    for target_id in list(state["retiring"]):
        entry = _ours(state, target_id)
        section = inventory.get(entry["class"])
        if section and section["complete"] and target_id not in [row["id"] for row in section["rows"]]:
            _drop(state, entry, section)
    off = {row["id"] for section in inventory.values() for row in section["rows"] if not row["active"]}
    state["switched_on"] = [i for i in state["switched_on"] if i in state["assets"] and state["assets"][i]["target_id"] not in off]
    return state


def _ours(state, target_id):
    everything = [{"logical_id": logical_id, **bound} for logical_id, bound in state["assets"].items()] + state["superseded"]
    return next((entry for entry in everything if entry["target_id"] == target_id), None)


def _drop(state, entry, section):
    """It is gone: the version before it, when that is still there, is the bound one again."""
    logical_id, target_id = entry["logical_id"], entry["target_id"]
    state["retiring"].remove(target_id)
    state["retired"].append({"logical_id": logical_id, "name": entry["name"], "target_id": target_id})
    state["superseded"] = [old for old in state["superseded"] if old["target_id"] != target_id]
    if state["assets"].get(logical_id, {}).get("target_id") != target_id:
        return
    del state["assets"][logical_id]
    here = [row["id"] for row in section["rows"]]
    earlier = [old for old in state["superseded"] if old["logical_id"] == logical_id and old["target_id"] in here]
    if earlier:
        state["superseded"].remove(earlier[-1])
        state["assets"][logical_id] = {key: value for key, value in earlier[-1].items() if key != "logical_id"}


def why_not_retire(state, target_id, inventory):
    """None when this may be retired: this snapshot made it here, it is still there and nobody changed it."""
    entry = _ours(state, target_id)
    if not entry or not entry["owned"]:
        return "this snapshot did not make it"
    section = inventory.get(entry["class"])
    row = next((row for row in section["rows"] if row["id"] == target_id), None) if section else None
    if not row:
        return "it could not be found here"
    touched = edited(entry, row)
    return None if touched is False else "it was changed here" if touched else "it cannot be shown to be unchanged"
