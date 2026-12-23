"""The small Skill 6 actions beside page installation: native form steps, split steps and split reads."""
from __future__ import annotations

from ufa.core.contracts import records
from .bridge import Skill6CallError, clip
from .guards import (APP_ORIGIN, FORM_OPS, SPLIT_OPS, SPLIT_READ_OPS, SURVEY_QUIZ_OPS, by_hand,
                     objects_from_result, safe_name, steps_of)


def _receipt(adapter, ctx, command, operation, result, **more):
    payload = {"operation": operation, "status": result.get("status"),
               "steps": [{"id": s.get("id"), "action": s.get("action"),
                          "status": (s.get("result") or {}).get("status") if isinstance(s.get("result"), dict) else None}
                         for s in steps_of(result)]}
    payload.update(more)
    return adapter._write_receipt(ctx, f"skill06/receipts/{safe_name(command['command_id'])}-{safe_name(operation)}.json", payload)


def step_inputs(command, ctx, operation, operation_inputs, *, plain_names):
    data = dict(operation_inputs or {})
    if "auth_activation" in data:
        raise Skill6CallError("refused", "Fresh account activation needs its own grant; this adapter never passes auth_activation.",
                              failure_code="not_authorized", retry="after_owner",
                              recovery="Ask the owner for a separate activation grant before using Skill 6's auth_activation.")
    if plain_names:
        data["plain_names"] = True
    elif "plain_names" in data:
        raise Skill6CallError("refused", "plain_names is not sent for a survey or a quiz.", failure_code="invalid_input",
                              retry="never", recovery="Drop plain_names from a survey or quiz call.")
    data["location_id"] = command["location_id"]
    data["location_name"] = ctx.location_name
    data.setdefault("start_url", f"{APP_ORIGIN}/v2/location/{command['location_id']}/")
    return data


def form_step(adapter, command, at):
    inputs = command["inputs"]
    operation, operation_inputs = inputs["operation"], inputs["operation_inputs"]
    if operation not in FORM_OPS + SURVEY_QUIZ_OPS:
        raise Skill6CallError("refused", f"{operation!r} is not a form, survey or quiz step.", failure_code="invalid_input",
                              retry="never", recovery="Name one of the form, survey or quiz operations.")
    ctx = adapter._context(command)
    data = step_inputs(command, ctx, operation, operation_inputs, plain_names=operation in FORM_OPS)
    evidence = f"skill06/evidence/{safe_name(command['command_id'])}/{safe_name(operation)}"
    result = adapter._recipe_result(command, ctx, operation, data, evidence)
    details = {"objects": objects_from_result(result), "receipt": _receipt(adapter, ctx, command, operation, result),
               "by_hand": by_hand(result)}
    return records.result_for(command, "done", clip(f"Skill 6 carried out {operation}."), at, details=details,
                              object_refs=[dict(command["target"])])


def split_step(adapter, command, at):
    inputs = command["inputs"]
    operation, operation_inputs = inputs["operation"], inputs["operation_inputs"]
    if operation not in SPLIT_OPS:
        raise Skill6CallError("refused", f"{operation!r} is not a split step.", failure_code="invalid_input",
                              retry="never", recovery="Name funnels.split_variant or funnels.split_finish.")
    ctx = adapter._context(command)
    data = step_inputs(command, ctx, operation, operation_inputs, plain_names=True)
    data.setdefault("start_url", adapter._funnels_url(command["location_id"]))
    evidence = f"skill06/evidence/{safe_name(command['command_id'])}/{safe_name(operation)}"
    result = adapter._recipe_result(command, ctx, operation, data, evidence)
    details = {"objects": objects_from_result(result), "receipt": _receipt(adapter, ctx, command, operation, result),
               "by_hand": by_hand(result)}
    return records.result_for(command, "done", clip(f"Skill 6 carried out {operation}."), at, details=details,
                              object_refs=[dict(command["target"])])


def split_read(adapter, command, at):
    inputs = command["inputs"]
    operation, operation_inputs = inputs["operation"], inputs["operation_inputs"]
    if operation not in SPLIT_READ_OPS:
        raise Skill6CallError("refused", f"{operation!r} is not a split read.", failure_code="invalid_input",
                              retry="never", recovery="Name funnels.split_stats.")
    ctx = adapter._context(command)
    data = step_inputs(command, ctx, operation, operation_inputs, plain_names=True)
    data.setdefault("start_url", adapter._funnels_url(command["location_id"]))
    evidence = f"skill06/evidence/{safe_name(command['command_id'])}/{safe_name(operation)}"
    result = adapter._recipe_result(command, ctx, operation, data, evidence)
    numbers = result.get("numbers") if isinstance(result.get("numbers"), list) else None
    if numbers is None:
        for step in steps_of(result):
            inner = step.get("result") if isinstance(step.get("result"), dict) else {}
            if isinstance(inner.get("numbers"), list):
                numbers = inner["numbers"]
                break
    if not isinstance(numbers, list) or not numbers:
        raise Skill6CallError("failed", "Skill 6 gave no numbers for the split.", failure_code="check_failed",
                              retry="after_reconcile", recovery="Read the split's numbers through Skill 6 or take them from the owner.")
    try:
        for number in numbers:
            records.check_shape("test_numbers", number)
    except records.ContractError as exc:
        raise Skill6CallError("failed", clip("Skill 6's split numbers are not in the frozen shape: " + str(exc)),
                              failure_code="check_failed", retry="after_reconcile",
                              recovery="Read the split's numbers again through Skill 6.") from None
    details = {"objects": objects_from_result(result), "receipt": _receipt(adapter, ctx, command, operation, result, numbers=numbers),
               "by_hand": by_hand(result), "numbers": numbers}
    return records.result_for(command, "done", clip(f"Skill 6 read the split's numbers for {operation}."), at, details=details,
                              object_refs=[dict(command["target"])])
