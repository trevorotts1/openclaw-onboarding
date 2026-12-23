"""F17 dynamic combinations: every image, headline and body mix stays inside its promise and its
compatible set (F17-A1), and the rotation that was allowed is frozen and checked for drift.

    from ufa.campaign.creative_matrix import CreativeMix, allowed_combinations, split_incompatible

A Creative (the frozen contract, written by F12) is one ad in its real words: `headline`,
`approved_text` (the body) and `image`. `compatible_with` names the other creatives it may be mixed
with; compatibility is mutual, only ever within one promise, and a creative is always compatible with
itself. A creative with no stored picture (`image` null) gives its headline and body but no picture.
"""
from __future__ import annotations

from itertools import product

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, Refusal

# The stored_record kind that keeps one promise's frozen allowed rotation.
ROTATION_KIND = "creative_rotation"
# The parts of a frozen plan that must match when it is frozen again; `frozen_at` is not one of them.
PLAN_FIELDS = ("promise_id", "creative_ids", "creative_revisions", "groups", "combinations", "combination_count")
# The three sources a combination names (the frozen `combination` shape).
COMBINATION_FIELDS = ("headline_from", "text_from", "picture_from")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _named_part(name, value):
    if not isinstance(value, str) or not value.strip():
        raise Refusal(f"no {name} is named")
    return value


def _latest(creatives):
    """The checked creative records, the latest revision of each creative_id, in first-seen order."""
    found, order = {}, []
    for creative in creatives:
        records.check("creative", creative)
        key = creative["creative_id"]
        if key not in found:
            order.append(key)
            found[key] = creative
        elif creative["revision"] > found[key]["revision"]:
            found[key] = creative
    return [found[key] for key in order]


def compatible(a, b):
    """Whether creative a and creative b may be mixed: same promise, and each names the other."""
    if a["creative_id"] == b["creative_id"]:
        return True
    if a["promise_id"] != b["promise_id"]:
        return False
    return b["creative_id"] in a["compatible_with"] and a["creative_id"] in b["compatible_with"]


def split_incompatible(creatives):
    """Split the checked creative records into sets whose members may all be mixed together.

    Order follows the records given: a creative joins the first set it is compatible with on every
    member, otherwise it starts a new set. Creatives of different promises never share a set, and so
    do two creatives that do not name each other.
    """
    groups = []
    for creative in _latest(creatives):
        for group in groups:
            if all(compatible(creative, member) for member in group):
                group.append(creative)
                break
        else:
            groups.append([creative])
    return groups


def _combinations(group):
    """Every image, headline and body combination of one compatible set, from the set's own parts."""
    pictures = [creative for creative in group if creative["image"] is not None]
    if not pictures:
        return []
    return [records.check_shape("combination", {
        "headline_from": head["creative_id"],
        "text_from": text["creative_id"],
        "picture_from": picture["creative_id"],
    }) for head, text, picture in product(group, group, pictures)]


def allowed_combinations(creatives, promise_id):
    """Every checked `combination` shape inside `promise_id`, from the compatible sets of `creatives`.

    A mixed-promise list is split first, so no combination ever draws a part from another promise or
    from an incompatible set. Empty when no creative carries this promise.
    """
    _named_part("promise", promise_id)
    mine = [creative for creative in _latest(creatives) if creative["promise_id"] == promise_id]
    return [combination for group in split_incompatible(mine) for combination in _combinations(group)]


def combination_problems(combination, creatives):
    """Every way one `combination` breaks its contract or its promise, as [(where, why)].

    Empty list: a valid `combination` shape whose three sources are the latest revision of creatives
    carrying one promise, mutually compatible, with a stored picture for the picture source. A
    mixed-promise or incompatible combination is refused here and never returned by allowed_combinations.
    """
    broken = [(problem.where or "combination", problem.message)
              for problem in records.shape_problems("combination", combination)]
    if broken:
        return broken
    by_id = {creative["creative_id"]: creative for creative in _latest(creatives)}
    missing = [(field, f"names no creative {combination[field]!r} of this run") for field in COMBINATION_FIELDS
               if combination[field] not in by_id]
    if missing:
        return missing
    sources = [by_id[combination[field]] for field in COMBINATION_FIELDS]
    promises = {source["promise_id"] for source in sources}
    if len(promises) != 1:
        return [("promise_id", "the parts carry different promises: " + ", ".join(sorted(promises)))]
    for index, left in enumerate(sources):
        for right in sources[index + 1:]:
            if not compatible(left, right):
                return [("compatible_with", f"{left['creative_id']!r} and {right['creative_id']!r} may not be mixed")]
    if by_id[combination["picture_from"]]["image"] is None:
        return [("picture_from", f"{combination['picture_from']!r} has no stored picture")]
    return []


class CreativeMix:
    """The `creative_mix` interface of the frozen contracts: the allowed combinations of one promise.

    `records_store` is F04's store (or its stand-in). Creatives are read from that client's `creative`
    records for the run and nothing is written; another client's creatives are never returned.
    """

    module = "creative_mix"

    def __init__(self, records_store):
        self.records = records_store

    def allowed(self, client_id, run_id, promise_id):
        """The `combination` shapes that keep one promise, or None when the run has no creative for it."""
        _named(client_id)
        _named_part("run", run_id)
        _named_part("promise", promise_id)
        found = self.records.find(client_id, "creative", run_id=run_id)
        mine = [creative for creative in found if creative["promise_id"] == promise_id]
        if not mine:
            return None
        return allowed_combinations(mine, promise_id)


def _mine(store, client_id, run_id, promise_id, creatives):
    """The latest revision of every creative of this promise, from the store or the records given."""
    if creatives is None:
        found = list(store.find(client_id, "creative", run_id=run_id))
    else:
        found = list(creatives)
        for creative in found:
            records.check("creative", creative)
            if creative["client_id"] != client_id or creative["run_id"] != run_id:
                raise Refusal("a creative belongs to another client or run")
    return [creative for creative in _latest(found) if creative["promise_id"] == promise_id]


def _scope(store, client_id, run_id, mine):
    """The workspace and location id of the run, from its campaign when stored and else its creatives."""
    campaign = store.get(client_id, "campaign", run_id)
    if campaign:
        return campaign["workspace_id"], campaign["location_id"]
    if mine:
        return mine[0]["workspace_id"], mine[0]["location_id"]
    raise Refusal("no campaign or creative is stored for this run")


def _plan_body(mine, promise_id, now):
    combinations = allowed_combinations(mine, promise_id)
    return {
        "promise_id": promise_id,
        "creative_ids": [creative["creative_id"] for creative in mine],
        "creative_revisions": {creative["creative_id"]: creative["revision"] for creative in mine},
        "groups": [[member["creative_id"] for member in group] for group in split_incompatible(mine)],
        "combinations": combinations,
        "combination_count": len(combinations),
        "frozen_at": records.time_text(now()),
    }


def freeze_rotation(store, client_id, run_id, promise_id, *, now, creatives=None):
    """Freeze the allowed rotation of one promise as a stored record, and return it.

    `creatives` defaults to the client's latest `creative` records for the run. The plan holds the
    compatible groups, the checked allowed combinations and the creative revisions it was drawn from,
    stored once as the stored_record kind `creative_rotation` under `<run_id>:<promise_id>`. Freezing
    the same mix again returns the stored plan and writes nothing; a changed mix is refused instead
    of overwritten, because a changed mix puts decisions on hold until a new plan is made.
    """
    _named(client_id)
    _named_part("run", run_id)
    _named_part("promise", promise_id)
    mine = _mine(store, client_id, run_id, promise_id, creatives)
    if not mine:
        raise Refusal(f"no creative carries the promise {promise_id!r} in this run")
    workspace_id, location_id = _scope(store, client_id, run_id, mine)
    body = _plan_body(mine, promise_id, now)
    record_id = f"{run_id}:{promise_id}"
    existing = store.get(client_id, ROTATION_KIND, record_id)
    if existing:
        old = existing["body"]
        if all(old.get(field) == body[field] for field in PLAN_FIELDS):
            return existing
        raise Refusal("the allowed rotation has changed since it was frozen; decisions stay on hold until a new plan is frozen")
    plan = records.new("stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                       run_id=run_id, kind=ROTATION_KIND, record_id=record_id, revision=1, body=body)
    return store.put(ROTATION_KIND, plan)


def rotation_changes(store, client_id, run_id, promise_id, *, creatives=None):
    """What has changed since the allowed rotation was frozen for this promise.

    Returns {"frozen", "changed", "added_creatives", "retired_creatives", "added_combinations",
    "removed_combinations", "line"}. A changed mix (`changed` true) puts decisions on hold until a new
    plan is frozen; nothing is written here.
    """
    _named(client_id)
    _named_part("run", run_id)
    _named_part("promise", promise_id)
    mine = _mine(store, client_id, run_id, promise_id, creatives)
    existing = store.get(client_id, ROTATION_KIND, f"{run_id}:{promise_id}")
    if not existing:
        return {"frozen": False, "changed": False, "added_creatives": [], "retired_creatives": [],
                "added_combinations": [], "removed_combinations": [],
                "line": "No rotation is frozen for this promise yet."}
    old = existing["body"]
    current = allowed_combinations(mine, promise_id)
    old_ids, new_ids = list(old["creative_ids"]), [creative["creative_id"] for creative in mine]
    added_ids = [cid for cid in new_ids if cid not in old_ids]
    retired_ids = [cid for cid in old_ids if cid not in new_ids]
    old_set = {tuple(c[f] for f in COMBINATION_FIELDS) for c in old["combinations"]}
    new_set = {tuple(c[f] for f in COMBINATION_FIELDS) for c in current}
    added = [combination for combination in current if tuple(combination[f] for f in COMBINATION_FIELDS) not in old_set]
    removed = [combination for combination in old["combinations"] if tuple(combination[f] for f in COMBINATION_FIELDS) not in new_set]
    changed = bool(added_ids or retired_ids or added or removed)
    line = ("The material mix has changed since the rotation was frozen; decisions stay on hold." if changed
            else "The frozen rotation still matches the creatives.")
    return {"frozen": True, "changed": changed, "added_creatives": added_ids, "retired_creatives": retired_ids,
            "added_combinations": added, "removed_combinations": removed, "line": line}
