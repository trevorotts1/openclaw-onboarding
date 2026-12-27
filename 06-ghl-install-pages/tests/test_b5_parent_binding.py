"""Isolated offline checks for B5 parent binding (Sites -> Funnels parent).

Covers: optional parentId in funnel_create_body/funnel_create, pre-write
payload scope refusal in the recipe runner, and parentId readback.
No network, browser, credentials or provider calls.
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"
)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import ghl_recipe_objects as ro  # noqa: E402
import ghl_recipe_runner as rr  # noqa: E402
import ghl_rest_canvas as canvas  # noqa: E402

LOC = "loc-fixture-0001"
OTHER_LOC = "loc-fixture-0002"


def test_funnel_create_body_carries_optional_parent_id():
    root = canvas.funnel_create_body(LOC, "ZHC One")
    assert root == {"locationId": LOC, "name": "ZHC One", "type": "funnel"}
    assert "parentId" not in root
    child = canvas.funnel_create_body(LOC, "ZHC One", "funnel",
                                      parent_id="folder-1")
    assert child["locationId"] == LOC
    assert child["parentId"] == "folder-1"
    assert child["type"] == "funnel"
    for bad in ("", "   "):
        with pytest.raises(ValueError, match="parent_id"):
            canvas.funnel_create_body(LOC, "ZHC One", parent_id=bad)


def test_funnel_create_binds_parent_and_requires_placement_readback():
    step = canvas.funnel_create(LOC, "ZHC One", parent_id="folder-1")
    assert step["body"]["parentId"] == "folder-1"
    assert step["expect"]["parent_id_field"] == "parentId"
    assert step["expect"]["parent_id"] == "folder-1"
    assert "parentId" in step["expect"]["verify"]
    root = canvas.funnel_create(LOC, "ZHC Root")
    assert "parentId" not in root["body"]
    assert "parent_id_field" not in root["expect"]


def _contract():
    return ro.recipe_contract_for(
        ro.KIND_FUNNEL, location_id=LOC, parent_id="folder-1",
        parent_kind=ro.KIND_FUNNEL_FOLDER, scoped_approval="APPROVED-test")


def test_payload_scope_guard_rejects_wrong_location_and_parent():
    contract = _contract()
    good = {"locationId": LOC, "name": "ZHC One", "type": "funnel",
            "parentId": "folder-1"}
    assert ro.assert_payload_scope(good, contract) is good
    for bad, needle in (
        ({"locationId": OTHER_LOC, "name": "ZHC One", "type": "funnel",
          "parentId": "folder-1"}, "!= contract location"),
        ({"name": "ZHC One", "type": "funnel", "parentId": "folder-1"},
         "must bind its location"),
        ({"locationId": LOC, "name": "ZHC One", "type": "funnel"},
         "unparented object"),
        ({"locationId": LOC, "name": "ZHC One", "type": "funnel",
          "folderId": "folder-1"}, "unparented object"),
        ({"locationId": LOC, "name": "ZHC One", "type": "funnel",
          "parentId": "folder-2"}, "!= contract parent"),
    ):
        with pytest.raises(ro.ContractError, match=needle):
            ro.assert_payload_scope(bad, contract)


def test_runner_refuses_wrong_scope_before_any_create():
    contract = _contract()
    creates = []
    for payload in (
        {"locationId": OTHER_LOC, "name": "ZHC One", "type": "funnel",
         "parentId": "folder-1"},
        {"name": "ZHC One", "type": "funnel", "parentId": "folder-1"},
        {"locationId": LOC, "name": "ZHC One", "type": "funnel"},
        {"locationId": LOC, "name": "ZHC One", "type": "funnel",
         "folderId": "folder-1"},
        {"locationId": LOC, "name": "ZHC One", "type": "funnel",
         "parentId": "folder-2"},
    ):
        run = rr.run_recipe(
            contract,
            inputs={"name": "ZHC One", "slug": "one"},
            inventory=lambda: {"rows": [], "complete": True},
            create=lambda p: creates.append(p) or {"id": "funnel-1"},
            readback=lambda i: {"id": i, "locationId": LOC,
                                "parentId": "folder-1"},
            payload=payload,
        )
        assert run.outcome == rr.REFUSED
        assert ("must bind its location" in run.error
                or "unparented object" in run.error
                or "!= contract" in run.error)
    assert creates == []


def test_readback_requires_parent_id_for_folder_child():
    with pytest.raises(ro.ReadbackIncomplete, match="wrong-parent"):
        ro.assert_readback(
            ro.KIND_FUNNEL, {"id": "funnel-1"},
            {"id": "funnel-1", "locationId": LOC},
            location_id=LOC, parent_id="folder-1")
    assert "parentId" in ro.schema_for(ro.KIND_FUNNEL).readback
