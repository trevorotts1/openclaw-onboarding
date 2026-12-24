"""Recall: after two verified successes made the same way, offer to keep that way as a recipe.

A saved step holds the action and the choices its input schema closes (one of a fixed list, or yes and
no). Every id, revision, address, text, amount and approval is left out by that rule, not by a list of
bad words, so a credential, a private answer, a stale id or a permission has no place to stand.
"""
from __future__ import annotations

from ufa.core.contracts import records, validate

from .events import digest


def _closed(schema, file="actions.json"):
    if "$ref" in schema:
        return _closed(*validate.resolve(schema["$ref"], file))
    if "anyOf" in schema:
        return all(part == {"type": "null"} or _closed(part, file) for part in schema["anyOf"])
    if schema.get("type") == "array":
        return "items" in schema and _closed(schema["items"], file)
    return "enum" in schema or schema.get("type") == "boolean"


def step(action, inputs, schema):
    """The part of a command that may be saved."""
    parts = schema.get("properties", {})
    return {"action": action, "inputs": {name: inputs[name] for name in sorted(inputs) if name in parts and _closed(parts[name])}}


def recipe_id(saved):
    return f"recipe:{digest(saved)}"


def verified(result):
    """Done, with something read back or kept that shows it."""
    return result["state"] == "done" and (result["evidence"] is not None or result["observed_version"] is not None)


def successes(store, client_id, wanted):
    return [r for r in store.find(client_id, "recipe_step") if recipe_id(r["body"]) == wanted]


def _put(store, kind, command, record_id, body):
    return store.put(kind, records.new("stored_record", **{name: command[name] for name in records.SCOPE}, kind=kind,
                                       record_id=record_id, revision=1, body=body))


def remember(store, command, saved):
    _put(store, "recipe_step", command, f"step:{digest(command['request_key'])}", saved)


def proven(store, command):
    """The saved step of the request the command names, once it was done that way twice; otherwise None."""
    done = store.get(command["client_id"], "recipe_step", f"step:{digest(command['inputs']['request_key'])}")
    return done if done and len(successes(store, command["client_id"], recipe_id(done["body"]))) >= 2 else None


def keep(store, command):
    """The recipe id, once the owner has asked for it by naming a request that was done that way."""
    done = proven(store, command)
    if not done:
        return None
    wanted = recipe_id(done["body"])
    if not store.get(command["client_id"], "recipe", wanted):
        _put(store, "recipe", command, wanted, done["body"])
    return wanted


def reuse(store, command, schemas):
    """The saved choices, the ids looked up again for this campaign, and what still has to be asked."""
    kept = store.get(command["client_id"], "recipe", command["inputs"]["recipe_id"])
    if not kept or kept["body"]["action"] not in schemas:
        return None
    action, schema = kept["body"]["action"], schemas[kept["body"]["action"]]
    parts = schema.get("properties", {})
    inputs = {name: value for name, value in kept["body"]["inputs"].items()
              if name in parts and not validate.problems(value, parts[name], "actions.json")}
    campaign = store.get(command["client_id"], "campaign", command["run_id"])
    if "offer_revision" in parts and campaign:
        inputs["offer_revision"] = campaign["offer_revision"]
    for name, kind, field in (("destination_id", "destination", "destination_id"), ("promise_id", "destination", "promise_id"),
                              ("experiment_id", "experiment", "experiment_id")):
        now = store.find(command["client_id"], kind, run_id=command["run_id"]) if name in parts else []
        if len(now) == 1:
            inputs[name] = now[0][field]
    return {"action": action, "inputs": inputs, "ask": [name for name in schema.get("required", ()) if name not in inputs]}
