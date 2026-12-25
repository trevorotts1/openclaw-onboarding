#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_launch_plan.py — fail-closed validator for a Signature Launch record
(spec 06 S49-02/S49-06; contracts doc 02 §2–§4).

JSON Schema (schema/launch.schema.json, mirrored in
shared-utils/signature_launch/domain/) states the SHAPE. This validator states
the DOMAIN law a shape cannot express:

  * extras implication: U1 disabled requires D1 and U2 disabled;
  * enabled slots are DEFINED and disabled slots are not smuggled in: an
    upsell_1 offer exists iff extras.upsell_1, a bump offer exists iff
    bump_enabled, etc. An approved plan must be internally consistent because
    approval binds to its hash — inconsistency discovered later is a re-plan,
    never a silent edit;
  * journey consistency: single_simple has exactly one main offer;
    multiple_options has at least two; folded_levels has at least two (levels
    folded into the signature page, no selection page); free_entry has at least one;
  * free entry discipline (BFL-001): a free_entry record names its free offer in
    `free_entry`, that offer's every price is zero, the opt-in path is stated and
    `delivery_ref` is present (null while no real reference exists yet) — the free
    item is given away, never routed through paid checkout — and no other journey
    mode carries `free_entry`;
  * production state (BFL-001): an offer's `production_state`, when present, is one
    of the unit receipt's ladder states or `failed`; absence or null records
    nothing, and no lane infers production from an offer merely being present;
  * U1 and D1 are mutually exclusive — when both are defined, each must list
    the other in `excludes`;
  * requires/excludes reference real offers, never self, and requires is
    acyclic;
  * the bump never duplicates the selected package: if the bump's
    entitlement_ids are a subset of a main offer's, that main+bump pair is
    rejected (the runtime suppression rule lives in S79; an exact duplicate
    in an approved plan is a plan defect, caught here);
  * money discipline: amount_minor is an integer minor-unit count or null —
    never a float, never a bool, and UNKNOWN IS NEVER ZERO: a null amount is
    only honest with approval_status "unknown"; an amount present with status
    "unknown" is a contradiction;
  * approval discipline: while status is approved/building,
    plan_approval_ref must be present and NO price may be unknown (an
    unknowable price can never be approved). A price with a stated amount
    keeps its provenance state (e.g. recommended_unapproved): approving the
    plan approves every stated price inside it, because the plan approval
    binds the whole plan document hash (doc 03 §9) — the ledger state then
    becomes approved_recommendation;
  * provenance: every offer carries source_kind + source_ref; test_only is
    uniform across the record (a live plan never mixes fixture offers in).

Deterministic, stdlib only. Exit 0 = valid, 2 = violation, 3 = usage.

Q12 REVISION (launch schema 1.1, S49): validate_launch accepts record
schema_version "1.0" and "1.1" (dual-version acceptance, all other checks
retained). A 1.1 record may carry prompt_policy_id, the governing prompt
policy's registry-minted name, top level beside brand_ref/brand_hash. When
the key is present its value must be a non-empty string: null or blank is
refused, and absence is the only encoding of "no policy" (absent, null,
and a value are three different plan hashes). The field is OPTIONAL and
stays out of REQUIRED_LAUNCH_FIELDS; plan_document_hash is unchanged and
binds the field automatically, since it excludes only status and
plan_approval_ref.

DELIVERY-BINDING REVISION (launch schema 1.2, S49; S82-DEC-DELIVERYURL-01):
validate_launch also accepts record schema_version "1.2". A 1.2 record may
carry delivery_bindings, an OPTIONAL top-level object keyed by
entitlement_id whose entries state delivery_kind (access / download /
schedule_included_service) and delivery_url (an https destination or null),
read by Skill 44's fulfillment-map producer (CR-S82-003) for granted
entitlements. The schema layer enforces the entry shape, the kind enum, and
the https pattern; this validator enforces what the schema cannot see: a
whitespace-only URL is refused, an empty bindings object is refused
(absence is the only encoding of "no bindings"), and a binding naming an
entitlement no offer grants fails, naming the id (R-DB-1). The field stays
out of REQUIRED_LAUNCH_FIELDS; plan_document_hash is unchanged and binds
the field automatically.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

EXIT_OK = 0
EXIT_VIOLATION = 2
EXIT_FAILCLOSED = 3

SLOTS = ("main", "bump", "upsell_1", "downsell_1", "upsell_2")
SOURCE_KINDS = ("owner", "existing_verified_catalog", "recommendation", "test_fixture")
PRICE_STATUSES = ("provided", "recommended_unapproved", "approved", "unknown")


def _shared_billing():
    """The one billing vocabulary (shared-utils/signature_launch_contract/billing.py), loaded by path
    (49 has same-named modules on sys.path). Missing raises ImportError (the caller falls back to the same words)."""
    import importlib.util
    mod = sys.modules.get("signature_launch_billing")
    if mod is None:
        path = (Path(__file__).resolve().parents[2] / "shared-utils" / "signature_launch_contract" / "billing.py")
        if not path.is_file():
            raise ImportError("the shared billing vocabulary (billing.py) is not installed, so a launch "
                              "record's billing types cannot be checked")
        spec = importlib.util.spec_from_file_location("signature_launch_billing", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["signature_launch_billing"] = mod
        spec.loader.exec_module(mod)
    return mod


try:
    _BILLING_VOCAB = _shared_billing()
except ImportError:  # a layout without shared-utils beside it: the same words, held to the shared ones by a test
    _BILLING_VOCAB = None
BILLING_TYPES = _BILLING_VOCAB.BILLING_TYPES if _BILLING_VOCAB else ("one_time", "recurring", "installment", "trial")
RECURRING_INTERVALS = (_BILLING_VOCAB.RECURRING_INTERVALS if _BILLING_VOCAB
                       else ("week", "month", "quarter", "year"))
JOURNEY_MODES = ("single_simple", "multiple_options", "free_entry", "folded_levels")
# The unit receipt's own ladder (83-black-friday-launcher/receipt.schema.json
# definitions.unit_receipt.status) plus "failed" — one vocabulary, never a second.
PRODUCTION_STATES = ("authored", "draft_delivered", "locally_verified",
                     "installed_test_verified", "ready_for_activation",
                     "live_verified", "failed")
LAUNCH_STATUSES = ("collecting", "awaiting_plan_approval", "approved", "building",
                   "blocked")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

REQUIRED_LAUNCH_FIELDS = (
    "schema_version", "tenant_id", "location_id", "launch_id", "revision",
    "journey_mode", "status", "brand_ref", "brand_hash", "route_graph_ref",
    "route_graph_hash", "plan_approval_ref", "offers", "extras",
    "bump_enabled", "image_provider", "source_refs", "test_only",
)
REQUIRED_OFFER_FIELDS = (
    "offer_id", "slot", "display_name", "deliverables", "exclusions",
    "entitlement_ids", "requires", "excludes", "native_product_id", "prices",
    "source_kind", "source_ref", "test_only",
)
REQUIRED_PRICE_FIELDS = (
    "price_choice_id", "currency", "amount_minor", "billing_type",
    "native_price_id", "schedule", "approval_status",
)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_launch(launch: Any) -> List[str]:
    fails: List[str] = []

    def fail(msg: str) -> None:
        fails.append(msg)

    if not isinstance(launch, dict):
        return ["launch record is not a JSON object"]
    for f in REQUIRED_LAUNCH_FIELDS:
        if f not in launch:
            fail(f"launch record is missing required field {f!r}")
    if fails:
        return fails
    if launch["schema_version"] not in ("1.0", "1.1", "1.2"):
        fail(f"schema_version is {launch['schema_version']!r}, expected "
             "'1.0', '1.1' or '1.2'")
    if "prompt_policy_id" in launch:
        pid = launch["prompt_policy_id"]
        if not isinstance(pid, str) or not pid.strip():
            fail("prompt_policy_id, when present, must be a non-empty "
                 "string — null or blank is refused; omit the key entirely "
                 "when no policy governs (absence is the only encoding of "
                 "'no policy')")
    if "delivery_bindings" in launch:
        bindings = launch["delivery_bindings"]
        if not isinstance(bindings, dict):
            fail("delivery_bindings, when present, must be an object "
                 "keyed by entitlement_id")
        elif not bindings:
            fail("delivery_bindings is an empty object — absence is the "
                 "only encoding of 'no bindings'; omit the key entirely "
                 "when no entitlement is bound")
        else:
            for eid, entry in bindings.items():
                if not isinstance(eid, str) or not eid.strip():
                    fail("delivery_bindings keys must be non-empty "
                         "entitlement ids")
                    continue
                if not isinstance(entry, dict):
                    fail(f"delivery binding for entitlement {eid!r} is "
                         "not an object")
                    continue
                url = entry.get("delivery_url")
                if isinstance(url, str) and not url.strip():
                    fail(f"delivery binding for entitlement {eid!r}: "
                         "delivery_url is blank — a whitespace-only URL "
                         "is refused (minLength cannot see it); state the "
                         "https destination or null")
    for f in ("tenant_id", "location_id", "launch_id", "brand_ref", "brand_hash",
              "route_graph_ref", "route_graph_hash"):
        if not isinstance(launch[f], str) or not launch[f].strip():
            fail(f"field {f!r} must be a non-empty string")
    if not _is_int(launch["revision"]) or launch["revision"] < 1:
        fail(f"revision must be an integer >= 1, got {launch['revision']!r}")
    if launch["journey_mode"] not in JOURNEY_MODES:
        fail(f"journey_mode {launch['journey_mode']!r} is not a launch mode")
    if launch["status"] not in LAUNCH_STATUSES:
        fail(f"status {launch['status']!r} is not a launch status")
    if launch["image_provider"] not in ("kie", "agnes", "other_explicit"):
        fail(f"image_provider {launch['image_provider']!r} is not a known provider")
    if type(launch["bump_enabled"]) is not bool:
        fail("bump_enabled must be a boolean")
    if type(launch["test_only"]) is not bool:
        fail("test_only must be a boolean")

    extras = launch["extras"]
    if not isinstance(extras, dict):
        return fails + ["extras is not an object"]
    for k in ("upsell_1", "downsell_1", "upsell_2"):
        if type(extras.get(k)) is not bool:
            fail(f"extras.{k} must be a boolean, got {extras.get(k)!r}")
    if fails:
        return fails
    if not extras["upsell_1"] and (extras["downsell_1"] or extras["upsell_2"]):
        fail("U1 disabled requires D1 and U2 disabled")

    offers = launch["offers"]
    if not isinstance(offers, list) or not offers:
        return fails + ["offers must be a non-empty array"]
    by_id: Dict[str, Dict[str, Any]] = {}
    by_slot: Dict[str, List[Dict[str, Any]]] = {s: [] for s in SLOTS}
    for o in offers:
        if not isinstance(o, dict):
            fail(f"an offer entry is not an object: {o!r}")
            continue
        oid = o.get("offer_id")
        for f in REQUIRED_OFFER_FIELDS:
            if f not in o:
                fail(f"offer {oid!r} is missing required field {f!r}")
        if not isinstance(oid, str) or not oid.strip():
            fail(f"an offer has no usable offer_id: {o!r}")
            continue
        if oid in by_id:
            fail(f"duplicate offer_id {oid!r}")
        by_id[oid] = o
        if o.get("slot") not in SLOTS:
            fail(f"offer {oid!r} has unknown slot {o.get('slot')!r}")
        else:
            by_slot[o["slot"]].append(o)
        if o.get("source_kind") not in SOURCE_KINDS:
            fail(f"offer {oid!r} source_kind {o.get('source_kind')!r} is not a "
                 "provenance kind (owner / existing_verified_catalog / "
                 "recommendation / test_fixture)")
        if not isinstance(o.get("source_ref"), str) or not o["source_ref"].strip():
            fail(f"offer {oid!r} carries no source_ref — provenance is required "
                 "for every offered fact")
        if type(o.get("test_only")) is bool and o["test_only"] != launch["test_only"]:
            fail(f"offer {oid!r} test_only={o['test_only']} contradicts the "
                 f"record's test_only={launch['test_only']} — a live plan never "
                 "mixes fixture offers in")
        state = o.get("production_state")
        if state is not None and state not in PRODUCTION_STATES:
            fail(f"offer {oid!r} production_state {state!r} is not a receipt "
                 "state (" + " / ".join(PRODUCTION_STATES) + "); absence or null "
                 "means nothing is recorded, and a lane never infers production")
        # Prices.
        prices = o.get("prices")
        if not isinstance(prices, list) or not prices:
            fail(f"offer {oid!r} carries no prices (at least one price choice "
                 "is required; an unknown price is stated as unknown, never "
                 "omitted and never zero-filled)")
        else:
            for p in prices:
                if not isinstance(p, dict):
                    fail(f"offer {oid!r} has a non-object price entry")
                    continue
                for f in REQUIRED_PRICE_FIELDS:
                    if f not in p:
                        fail(f"offer {oid!r} price is missing field {f!r}")
                amt = p.get("amount_minor")
                status = p.get("approval_status")
                if amt is not None and not _is_int(amt):
                    fail(f"offer {oid!r} price {p.get('price_choice_id')!r}: "
                         f"amount_minor {amt!r} is not an integer minor-unit "
                         "count (float dollars are forbidden)")
                if _is_int(amt) and amt < 0:
                    fail(f"offer {oid!r} price amount_minor is negative")
                if status not in PRICE_STATUSES:
                    fail(f"offer {oid!r} price approval_status {status!r} is "
                         "not a provenance state")
                if amt is None and status != "unknown":
                    fail(f"offer {oid!r} price has amount_minor null but status "
                         f"{status!r} — an unknown amount must be stated as "
                         "unknown (unknown is never silently zero or approved)")
                if amt is not None and status == "unknown":
                    fail(f"offer {oid!r} price states an amount AND status "
                         "unknown — a contradiction")
                cur = p.get("currency")
                if not isinstance(cur, str) or not _CURRENCY_RE.match(cur):
                    fail(f"offer {oid!r} price currency {cur!r} is not an "
                         "ISO 4217 code")
                if p.get("billing_type") not in BILLING_TYPES:
                    fail(f"offer {oid!r} price billing_type "
                         f"{p.get('billing_type')!r} is unknown")
                interval = p.get("recurring_interval")
                if p.get("billing_type") == "recurring" and interval is not None \
                        and interval not in RECURRING_INTERVALS:
                    fail(f"offer {oid!r} price recurring_interval {interval!r} is not "
                         f"one of {RECURRING_INTERVALS}")
                if p.get("billing_type") == "recurring" and interval is None \
                        and not p.get("schedule"):
                    fail(f"offer {oid!r} recurring price states neither a "
                         "recurring_interval nor a schedule — the billing "
                         "cadence is material disclosure and is never guessed")
                if p.get("billing_type") != "recurring" and interval is not None:
                    fail(f"offer {oid!r} price carries recurrence terms "
                         f"(recurring_interval {interval!r}) with billing_type "
                         f"{p.get('billing_type')!r}")

    # Delivery bindings: a binding may only name an entitlement some
    # offer grants (R-DB-1). An orphan binding is a record error, most
    # likely a mistyped id; it fails here, naming the id, rather than
    # surfacing at fulfillment time as a missing buyer link.
    if isinstance(launch.get("delivery_bindings"), dict):
        granted_ids = set()
        for o in by_id.values():
            ents = o.get("entitlement_ids")
            if isinstance(ents, list):
                granted_ids.update(e for e in ents if isinstance(e, str))
        for eid in launch["delivery_bindings"]:
            if eid not in granted_ids:
                fail(f"delivery_bindings names entitlement {eid!r}, "
                     "which no offer grants — an orphan binding fails "
                     "validation (R-DB-1)")

    # Slot/extras agreement.
    for slot, flag in (("upsell_1", extras["upsell_1"]),
                       ("downsell_1", extras["downsell_1"]),
                       ("upsell_2", extras["upsell_2"]),
                       ("bump", launch["bump_enabled"])):
        defined = len(by_slot[slot]) > 0
        if flag and not defined:
            fail(f"slot {slot!r} is ENABLED but no offer defines it")
        if defined and not flag:
            fail(f"slot {slot!r} has offer(s) defined but is DISABLED — an "
                 "approved plan may not carry smuggled offers")

    # Journey consistency.
    mains = by_slot["main"]
    if not mains:
        fail("no main offer is defined")
    if launch["journey_mode"] == "single_simple" and len(mains) != 1:
        fail(f"single_simple requires exactly one main offer, found {len(mains)}")
    if launch["journey_mode"] == "multiple_options" and len(mains) < 2:
        fail(f"multiple_options requires at least two main offers, "
             f"found {len(mains)}")
    if launch["journey_mode"] == "folded_levels" and len(mains) < 2:
        fail(f"folded_levels requires at least two main offers (the levels "
             f"folded into the signature page, no selection page), "
             f"found {len(mains)}")

    # Free entry (BFL-001). The free item is a real offer in this record, it is
    # actually free, and it is given away by its delivery reference instead of
    # being routed through paid checkout. A free_entry launch carries the
    # object; no other mode may smuggle one in.
    free = launch.get("free_entry")
    if launch["journey_mode"] == "free_entry":
        if not isinstance(free, dict):
            fail("journey_mode free_entry requires a free_entry object naming the "
                 "free product, its opt-in path and its delivery reference")
        else:
            fid = free.get("offer_id")
            if fid not in by_id:
                fail(f"free_entry.offer_id {fid!r} is not an offer in this record")
            else:
                amounts = [p.get("amount_minor") for p in by_id[fid].get("prices") or []]
                if not amounts or any(a != 0 for a in amounts):
                    fail(f"free_entry names offer {fid!r} but its price is not zero "
                         "— a free entry is given away and is never sold through "
                         "paid checkout")
            if not isinstance(free.get("opt_in_path"), str) or not free["opt_in_path"].strip():
                fail("free_entry.opt_in_path must be the non-empty opt-in the "
                     "client actually runs")
            if "delivery_ref" not in free:
                fail("free_entry.delivery_ref is required (null when no real "
                     "delivery reference exists yet; a missing key is not a "
                     "recorded gap)")
            if isinstance(free.get("delivery_ref"), str) and not free["delivery_ref"].strip():
                fail("free_entry.delivery_ref, when a string, must be the real "
                     "delivery reference; null is the recorded gap")
            if "source_ref" in free and (not isinstance(free["source_ref"], str)
                                         or not free["source_ref"].strip()):
                fail("free_entry.source_ref, when present, must resolve back to the "
                     "answers entry the free item came from")
    elif free is not None:
        fail(f"free_entry is present but journey_mode is {launch['journey_mode']!r} "
             "— only a free_entry launch carries a free item")

    # U1/D1 mutual exclusion must be DECLARED when both exist.
    for a, b in (("upsell_1", "downsell_1"), ("downsell_1", "upsell_1")):
        for o in by_slot[a]:
            for other in by_slot[b]:
                if other["offer_id"] not in (o.get("excludes") or []):
                    fail(f"offer {o['offer_id']!r} ({a}) must declare "
                         f"{other['offer_id']!r} ({b}) in excludes — U1 and D1 "
                         "are mutually exclusive")

    # requires/excludes reference discipline + requires acyclicity.
    graph: Dict[str, List[str]] = {}
    for oid, o in by_id.items():
        for field in ("requires", "excludes"):
            for ref in o.get(field) or []:
                if ref == oid:
                    fail(f"offer {oid!r} {field} itself")
                elif ref not in by_id:
                    fail(f"offer {oid!r} {field} unknown offer {ref!r}")
        graph[oid] = [r for r in (o.get("requires") or []) if r in by_id]
    visiting: List[str] = []

    def visit(node: str) -> None:
        if node in visiting:
            fail(f"requires cycle: {' -> '.join(visiting + [node])}")
            return
        visiting.append(node)
        for nxt in graph.get(node, []):
            visit(nxt)
        visiting.pop()

    for oid in graph:
        visit(oid)

    # Bump must not duplicate a main package's entitlements.
    for bump in by_slot["bump"]:
        bent = set(bump.get("entitlement_ids") or [])
        if not bent:
            fail(f"bump offer {bump['offer_id']!r} grants no entitlements")
        # A main the bump is included_in grants the bump by design (its order form does not sell it).
        hosts = set((bump.get("relationships") or {}).get("included_in") or [])
        for m in mains:
            if m["offer_id"] in hosts:
                continue
            if bent and bent <= set(m.get("entitlement_ids") or []):
                fail(f"bump offer {bump['offer_id']!r} entitlements are a "
                     f"subset of main offer {m['offer_id']!r} — the bump "
                     "would sell the buyer what they already selected")

    # UPS-25: U2 must add something new: its deliverables may not already be
    # included in the main offer, U1 or D1 (identical or renamed U1 fails).
    def _dset(o: Dict[str, Any]) -> set:
        d = o.get("deliverables")
        return {x.strip().casefold() for x in d if isinstance(x, str) and x.strip()} \
            if isinstance(d, list) else set()

    for u2 in by_slot["upsell_2"]:
        mine = _dset(u2)
        for other in mains + by_slot["upsell_1"] + by_slot["downsell_1"]:
            if mine and mine <= _dset(other):
                fail(f"upsell_2 offer {u2['offer_id']!r} deliverables are all "
                     f"already in {other['slot']} offer {other['offer_id']!r} — "
                     "U2 must differ from main, U1 and D1")

    # Approval discipline. The full binding (hash, identity, revocation) is
    # the approval GATE's job (assert_plan_build_approved below); this shape
    # rule only insists an approved/building record carries its approval
    # reference and no unknown money. A recommended_unapproved price inside
    # an approved record is covered by the plan approval itself, which binds
    # the whole plan hash — the recommendation was approved AS PART of the
    # plan, and its ledger state becomes approved_recommendation.
    if launch["status"] in ("approved", "building"):
        if not isinstance(launch["plan_approval_ref"], str) \
                or not launch["plan_approval_ref"].strip():
            fail(f"status is {launch['status']} but plan_approval_ref is "
                 "empty — no build without a recorded plan approval")
        for oid, o in by_id.items():
            for p in o.get("prices") or []:
                if p.get("approval_status") == "unknown":
                    fail(f"status is {launch['status']} but offer {oid!r} "
                         f"price {p.get('price_choice_id')!r} is still "
                         "unknown — approval cannot cover an unknowable price")
                if p.get("amount_minor") is None:
                    fail(f"status is {launch['status']} but offer {oid!r} "
                         "price amount is unknown")
    return fails


# ---------------------------------------------------------------------------
# Plan-approval gate (doc 03 §9). The hash binds the plan's CONTENT — offers,
# prices, route, revision, mode — never its lifecycle fields: `status` flips
# to approved BECAUSE the gate passed, and plan_approval_ref is written by
# the approval itself. Excluding both keeps one approval verifiable before
# and after the flip.
# ---------------------------------------------------------------------------
class ApprovalError(ValueError):
    pass


def plan_document_hash(launch: Dict[str, Any]) -> str:
    bindable = {k: v for k, v in launch.items()
                if k not in ("status", "plan_approval_ref")}
    return hashlib.sha256(json.dumps(bindable, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


APPROVAL_TYPES = ("launch_plan_build", "paid_asset_budget", "test_location_use",
                  "live_payment_test", "customer_send_activation",
                  "page_publication", "batch_merge", "release_publication",
                  "fleet_rollout")
VERIFICATION_CLASSES = ("authenticated_platform_record",)
# ENF-01: the old recorded_consent_not_cryptographically_sealed class was a
# JSON file the AI session wrote itself. It is retired: no override path.
_APPROVAL_RECORD = (Path(__file__).resolve().parents[2] / "shared-utils" /
                    "signature_launch_contract" / "approval_record.py")


def _approval_verifier():
    """Load the one approval verifier (shared-utils approval_record.py) by path
    (49 has same-named modules on sys.path). Missing = fail closed."""
    import importlib.util
    if not _APPROVAL_RECORD.is_file():
        raise ApprovalError(
            "approval not verified against platform record: the approval "
            "verifier (approval_record.py) is not installed")
    spec = importlib.util.spec_from_file_location("approval_record", _APPROVAL_RECORD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_approval_record(launch: Dict[str, Any], approval: Any, *,
                           expected_type: str,
                           client_identity_ref: str,
                           worker_identity_ref: str,
                           test_only: bool = False,
                           cap: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The single approval discipline (doc 03 §9, ENF-01), shared by the plan
    gate and every scoped approval. What the caller hands in is NEVER trusted:
    only its approval_id is used, and approval_record.verify fetches the record
    from Command Center (minted from the client's own reply carrying the plan
    hash prefix) and checks kind, the plan's own account, plan hash, client identity, cap,
    revocation and expiry. A hand-written JSON file or dict cannot satisfy it.
    test_only=True (explicit argument, and the plan must itself be test_only)
    lets verify read a local record; the result is then labeled
    'local_test_record', never 'authenticated_platform_record'."""
    if not isinstance(test_only, bool):
        raise ApprovalError("test_only must be exactly True or False")
    if test_only and launch.get("test_only") is not True:
        raise ApprovalError("a local test approval can only back a test_only plan")
    if not isinstance(client_identity_ref, str) or not client_identity_ref.strip():
        raise ApprovalError("approval names no client identity")
    if not isinstance(worker_identity_ref, str) or not worker_identity_ref.strip():
        raise ApprovalError("no worker identity")
    if client_identity_ref == worker_identity_ref:
        raise ApprovalError("the worker operating the run cannot approve its own "
                            "work (self-approval is refused)")
    if isinstance(approval, dict):
        approval_id, record = approval.get("approval_id"), approval
    else:
        approval_id, record = approval, None
    if isinstance(approval_id, Path):
        approval_id = str(approval_id)
    if not isinstance(approval_id, str) or not approval_id.strip():
        raise ApprovalError("approval not verified against platform record: "
                            "no approval_id")
    ver = _approval_verifier()
    try:
        out = ver.verify(approval_id, expected_type, plan_document_hash(launch),
                         [expected_type] if test_only else None,
                         client_identity=client_identity_ref, cap=cap, test_only=test_only,
                         record=record if test_only else None,
                         request=None if test_only else {"location_id": launch.get("location_id")})
    except (ver.ApprovalRefused, ver.ApprovalUnavailable) as exc:
        raise ApprovalError(
            f"approval not verified against platform record: {exc}") from exc
    res = {"ok": True, "approval_id": out["approval_id"],
           "subject_hash": out["plan_hash"],
           "verification_class": "authenticated_platform_record"
           if out.get("authority") == "command-center" else "local_test_record"}
    if cap:
        res.update(cap_minor=cap["cap_minor"], currency=cap["currency"])
    return res


def assert_plan_build_approved(launch: Dict[str, Any], approval: Any, *,
                               client_identity_ref: str,
                               worker_identity_ref: str,
                               test_only: bool = False) -> Dict[str, Any]:
    """Assert THIS launch plan may be built: a launch_plan_build approval
    verified against the platform record and bound to the current plan hash
    (any commercial change invalidates it). Raises ApprovalError otherwise."""
    return _check_approval_record(
        launch, approval, expected_type="launch_plan_build",
        client_identity_ref=client_identity_ref,
        worker_identity_ref=worker_identity_ref, test_only=test_only)


def assert_scoped_approval(launch: Dict[str, Any], approval: Any,
                           approval_type: str, *,
                           client_identity_ref: str,
                           worker_identity_ref: str,
                           test_only: bool = False,
                           cap: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Assert a SCOPED side-effect approval (test location use, page
    publication, paid_asset_budget, ...) with the plan gate's discipline.
    paid_asset_budget REQUIRES cap={"cap_minor": int, "currency": "USD"}: the
    verified record's own cap must cover it (IMG-03), and the result carries
    approval_id, cap_minor and currency. launch_plan_build is not a scoped
    approval and never substitutes for one."""
    if approval_type == "launch_plan_build":
        raise ApprovalError(
            "launch_plan_build is the plan gate, not a scoped approval — use "
            "assert_plan_build_approved")
    if approval_type not in APPROVAL_TYPES:
        raise ApprovalError(f"unknown approval type {approval_type!r}")
    if approval_type == "paid_asset_budget":
        if not (isinstance(cap, dict) and _is_int(cap.get("cap_minor"))
                and cap["cap_minor"] >= 0
                and isinstance(cap.get("currency"), str)
                and _CURRENCY_RE.match(cap["currency"])):
            raise ApprovalError("paid_asset_budget needs a spend cap "
                                "{cap_minor: int, currency: ISO code}")
    elif cap is not None:
        raise ApprovalError("only paid_asset_budget carries a spend cap")
    return _check_approval_record(
        launch, approval, expected_type=approval_type,
        client_identity_ref=client_identity_ref,
        worker_identity_ref=worker_identity_ref, test_only=test_only, cap=cap)


def _load_json(path: str) -> Any:
    if path == "-":
        return json.loads(sys.stdin.read())
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _self_test() -> int:
    ok = True

    def say(good: bool, msg: str) -> None:
        nonlocal ok
        ok = ok and good
        print(f"SELF-TEST {'ok' if good else 'FAIL'}: {msg}")

    def offer(oid: str, slot: str, amt: Optional[int] = 1000,
              status: str = "approved", ents=None, excludes=None) -> Dict[str, Any]:
        return {"offer_id": oid, "slot": slot, "display_name": oid,
                "deliverables": ["x"], "exclusions": [],
                "entitlement_ids": ents or [oid.lower()],
                "requires": [], "excludes": excludes or [],
                "native_product_id": None,
                "prices": [{"price_choice_id": f"{oid}-USD", "currency": "USD",
                            "amount_minor": amt, "billing_type": "one_time",
                            "native_price_id": None, "schedule": [],
                            "terms_source": None, "approval_status": status}],
                "source_kind": "owner", "source_ref": "self-test",
                "test_only": True}

    def plan_launch(offers, extras=None, mode="single_simple", status="approved",
               bump=False) -> Dict[str, Any]:
        return {"schema_version": "1.0", "tenant_id": "T", "location_id": "L",
                "launch_id": "X", "revision": 1, "journey_mode": mode,
                "status": status, "brand_ref": "B", "brand_hash": "H",
                "route_graph_ref": "r", "route_graph_hash": "h",
                "plan_approval_ref": "APPR-1" if status in ("approved", "building") else None,
                "offers": offers,
                "extras": extras or {"upsell_1": False, "downsell_1": False,
                                     "upsell_2": False},
                "bump_enabled": bump, "image_provider": "agnes",
                "source_refs": [], "test_only": True}

    good = plan_launch([offer("M", "main")])
    say(validate_launch(good) == [], "minimal approved single_simple plan validates")

    bad = plan_launch([offer("M", "main", amt=None, status="approved")])
    say(validate_launch(bad) != [], "null amount with status approved is refused")
    bad = plan_launch([offer("M", "main", amt=0, status="unknown")])
    say(validate_launch(bad) != [], "amount present with status unknown is refused")
    bad = plan_launch([offer("M", "main", amt=10.5)])
    say(validate_launch(bad) != [], "float amount_minor is refused (no float dollars)")
    bad = plan_launch([offer("M", "main", amt=None, status="unknown")])
    say(validate_launch(bad) != [], "approved launch with an unknown price is refused")
    covered = plan_launch([offer("M", "main", status="recommended_unapproved")])
    say(validate_launch(covered) == [],
        "a recommended price inside an approved record is covered by the plan "
        "approval that binds the whole plan hash")
    bad = plan_launch([offer("M", "main")],
                 extras={"upsell_1": True, "downsell_1": False, "upsell_2": False})
    say(validate_launch(bad) != [], "enabled U1 with no U1 offer is refused")
    bad = plan_launch([offer("M", "main"), offer("U1", "upsell_1")])
    say(validate_launch(bad) != [], "U1 offer defined while U1 disabled is refused")
    bad = plan_launch([offer("M", "main"),
                  offer("U1", "upsell_1"), offer("D1", "downsell_1")],
                 extras={"upsell_1": True, "downsell_1": True, "upsell_2": False})
    say(validate_launch(bad) != [], "U1/D1 without declared mutual exclusion is refused")
    good2 = plan_launch([offer("M", "main"),
                    offer("U1", "upsell_1", excludes=["D1"]),
                    offer("D1", "downsell_1", excludes=["U1"])],
                   extras={"upsell_1": True, "downsell_1": True, "upsell_2": False})
    say(validate_launch(good2) == [], "U1/D1 with declared exclusion validates")
    bad = plan_launch([offer("M", "main", ents=["a", "b"]),
                  offer("B", "bump", ents=["a"])], bump=True)
    say(validate_launch(bad) != [], "bump duplicating main entitlements is refused")
    pre = plan_launch([offer("M", "main", status="recommended_unapproved")],
                 status="awaiting_plan_approval")
    say(validate_launch(pre) == [],
        "pre-approval record with recommended_unapproved prices validates")

    # UPS-25: U2 may not repeat U1/D1/main deliverables.
    ext = {"upsell_1": True, "downsell_1": False, "upsell_2": True}
    u1, u2 = offer("U1", "upsell_1"), offer("U2", "upsell_2")
    u2["deliverables"] = ["x"]
    bad = plan_launch([offer("M", "main"), u1, u2], extras=ext)
    bad["offers"][0]["deliverables"] = ["m"]
    say(validate_launch(bad) != [], "U2 identical to U1 is refused (UPS-25)")
    u2["deliverables"] = ["y"]
    say(validate_launch(bad) == [], "U2 with its own deliverables validates")

    # Approval gate (ENF-01): only a verifier-confirmed record passes; the
    # verifier is stubbed here (the real one needs Command Center).
    from types import SimpleNamespace

    class _Refused(Exception):
        pass

    def _verify(aid, kind, plan_hash, scope, *, client_identity=None, cap=None,
                test_only=False, record=None, request=None):
        if aid != "MINTED-0001":
            raise _Refused("no such approval")
        return {"approval_id": aid, "plan_hash": plan_hash,
                "authority": "command-center"}

    global _approval_verifier
    real, _approval_verifier = _approval_verifier, lambda: SimpleNamespace(
        verify=_verify, ApprovalRefused=_Refused, ApprovalUnavailable=OSError)
    try:
        gate_kw = dict(client_identity_ref="client:acme",
                       worker_identity_ref="worker:s49")
        r = assert_plan_build_approved(good, "MINTED-0001", **gate_kw)
        say(r["verification_class"] == "authenticated_platform_record",
            "gate accepts an approval the verifier confirms")
        for label, ap in (("hand-written dict", {"approval_id": "made-up-1",
                                                 "source_message_ref": "msg-1"}),
                          ("blank id", "")):
            try:
                assert_plan_build_approved(good, ap, **gate_kw)
                say(False, f"gate refuses a {label}")
            except ApprovalError as exc:
                say("not verified against platform record" in str(exc),
                    f"gate refuses a {label}")
    finally:
        _approval_verifier = real
    print("SELF-TEST RESULT:", "PASS (exit 0)" if ok else "FAIL (exit 1)")
    return 0 if ok else 1


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Fail-closed Signature Launch plan validator. Exit 0 valid, "
                    "2 violation, 3 usage.")
    ap.add_argument("--launch", help="path to the launch record JSON")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if not args.launch:
        print("USAGE ERROR: pass --launch <launch.json> (or --self-test).")
        return EXIT_FAILCLOSED
    try:
        launch = _load_json(args.launch)
    except (OSError, ValueError) as exc:
        print(f"USAGE/IO ERROR: cannot load launch record: {exc}")
        return EXIT_FAILCLOSED
    fails = validate_launch(launch)
    if fails:
        print(f"FAIL: {len(fails)} plan violation(s):")
        for f in fails:
            print(f"  - {f}")
        return EXIT_VIOLATION
    print("PASS: launch plan is internally consistent (slots, provenance, "
          "money, exclusion, approval discipline).")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
