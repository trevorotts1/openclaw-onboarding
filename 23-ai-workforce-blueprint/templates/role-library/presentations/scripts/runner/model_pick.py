"""Ultra never refuses to start: a chosen model that is missing is swapped by the 02 R38 rule.

Spec 02 R38 (Ultra never refuses to start), R49 (writer order) and R61 (no model id typed in
here); 04 Part 4 note `model_swapped`; the lane contract RUN/CONTRACT.md.

The writer client (U8, writer_client.py) holds the 02 R49 table as code and picks every writer
role from the live model list for the box it is on. A run may also carry a CHOSEN model: the
model named for ultra's writing by the plan or a run request. If that chosen model is not on the
live list, ultra never refuses. It picks a named replacement by this rule and says so in one line:

    1. same family, newest  -- the chosen model's family is on a live list this box can reach;
                              the highest version number in the id wins, a tie keeps the
                              provider's own list order; the box's bulk provider is searched
                              first;
    2. else the next row down in the 02 R49 table for this box -- the next role's model in the
                              table's own order: bulk -> next (rung 3) -> strong (rung 4) ->
                              checker, taken from the writer client's picks();
    3. else the first flash model on the list -- the first paid id carrying "flash", in the
                              box's provider order;
    4. else (a safety net beyond the literal rule, so ultra still starts) the first paid model
       on the list.

    from runner import model_pick

    started = model_pick.start_ultra(box=box, live_models=live, chosen="made-up-model-9000",
                                     transport=transport, counter_dir=...)
    started.picks["bulk"].model   # the named replacement
    started.note                  # one plain line, or None when the chosen model was on the list
    started.client                # a WriterClient whose writes use the replacement
    Runner(run_dir, modules=[lane], writers=started.client, ...)

With no writer key the box has no model at all: `start_ultra` returns the `slow_provider`
decision record for the front door to open, and nothing refuses to start (02 R49 last row). When
a live list cannot be read, `Start.hold` names the provider and `Start.wait_seconds` says how
long to wait: a wait, not a refusal (02 R3).

The old engine's hard mode ceilings (JOB/model_router.py, ULTRA_OPERATOR_CEILING and
MODE_OPERATOR_CEILING) are not carried over: width now comes from the provider limit and the
computer's safe width (U7, U39, U8), and no ceiling here ever refuses a run or a model. No model
id, limit or price is typed in this file.
"""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from . import writer_client as wc
from .writer_client import Box, Pick, WriterClient, box_row, family_of

MODE = "ultra"
ROLES: Tuple[str, ...] = ("bulk", "next", "strong", "checker")
NOTE_ID = "model_swapped"
NOTE_LINE = "The writing model you picked is not there today. I am using {name} instead."


# --------------------------------------------------------------------------------------------------
# the 02 R38 rule, in small pieces
# --------------------------------------------------------------------------------------------------

def usable_providers(box: Box, mode: str = MODE) -> Tuple[str, ...]:
    """The live lists this box can reach, in the 02 R49 writer order (bulk provider first)."""
    row = box_row(box, mode)
    if row == "claude-nine":
        return (wc.ROUTER,)
    if row == "both":
        return (wc.DEEPSEEK, wc.OPENROUTER)
    if row == "deepseek-only":
        return (wc.DEEPSEEK,)
    if row == "openrouter-only":
        return (wc.OPENROUTER,)
    if row == "ollama-only":
        return (wc.OLLAMA,)
    return ()


def _live_ids(client: WriterClient, provider: str) -> List[str]:
    """Paid ids on one provider's live list, through the writer client's own reader (one cache)."""
    try:
        entries = client._models(provider)
    except wc._LiveModelsUnavailable:
        return []
    return wc._paid([str(entry["id"]) for entry in entries])


def on_live_list(chosen: str, client: WriterClient,
                 providers: Sequence[str]) -> Optional[Tuple[str, str]]:
    """(provider, id) when the chosen model is on a live list this box can reach."""
    want = str(chosen or "").strip()
    if not want:
        return None
    for provider in providers:
        for mid in _live_ids(client, provider):
            if mid == want:
                return provider, mid
    return None


def _version_tuple(model_id: str) -> Tuple[int, ...]:
    tail = str(model_id or "").rsplit("/", 1)[-1]
    return tuple(int(number) for number in re.findall(r"\d+", tail))


def newest_of_family(chosen: str, client: WriterClient,
                     providers: Sequence[str]) -> Optional[Tuple[str, str]]:
    """R38 step 1: the newest live model in the chosen model's family that this box can reach.

    "Newest" is the highest version number in the id ("v4.2" beats "v4.1"); two ids with the
    same numbers keep the order the provider's list gave them. The bulk provider is searched first.
    """
    wanted = family_of(chosen)
    if not wanted:
        return None
    for provider in providers:
        same = [mid for mid in _live_ids(client, provider) if family_of(mid) == wanted]
        if same:
            best, best_key = same[0], _version_tuple(same[0])
            for mid in same[1:]:
                key = _version_tuple(mid)
                if key > best_key:
                    best, best_key = mid, key
            return provider, best
    return None


def next_row_pick(role: str, picks: Optional[Mapping[str, Pick]]) -> Optional[Pick]:
    """R38 step 2: the next row down in the 02 R49 table for this box.

    The table lists, for one box, bulk writer -> next writer (rung 3) -> strong writer (rung 4)
    -> checker. The next role after `role` is the next row down. `picks` is the writer client's
    own 02 R49 table (WriterClient.picks()), or None when the table could not be built.
    """
    if not picks or role not in ROLES:
        return None
    for later in ROLES[ROLES.index(role) + 1:]:
        pick = picks.get(later)
        if pick is not None and pick.model:
            return pick
    return None


def first_flash(client: WriterClient, providers: Sequence[str]) -> Optional[Tuple[str, str]]:
    """R38 step 3: the first flash model on the list, in this box's provider order."""
    for provider in providers:
        for mid in _live_ids(client, provider):
            if "flash" in mid.lower():
                return provider, mid
    return None


def first_on_list(client: WriterClient, providers: Sequence[str]) -> Optional[Tuple[str, str]]:
    """Safety net after R38's three steps: the first paid model on the list, so ultra still starts."""
    for provider in providers:
        ids = _live_ids(client, provider)
        if ids:
            return provider, ids[0]
    return None


def brief_name(model_id: str) -> str:
    """The plain name for the one line a person reads: no slash, no dashes, no model id as typed."""
    tail = str(model_id or "").strip().rsplit("/", 1)[-1]
    words = [word for word in re.split(r"[-_:]+", tail) if word]
    return " ".join(word[:1].upper() + word[1:] for word in words) or "another model"


# --------------------------------------------------------------------------------------------------
# what start_ultra gives back
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Swap:
    """One chosen model that was not on the live list, and the named replacement ultra uses."""
    role: str
    chosen: str
    model: str
    provider: str
    rule: str
    note: str

    @property
    def note_id(self) -> str:
        return NOTE_ID

    def record(self) -> Dict[str, str]:
        """The 04 Part 4 `model_swapped` note shape a door or the plan screen shows: id and line."""
        return {"id": NOTE_ID, "line": self.note}


@dataclass(frozen=True)
class Start:
    """What ultra starts with: the writer client, the picks, any swap note, and the wait states."""
    mode: str
    client: WriterClient
    picks: Mapping[str, Pick] = field(default_factory=dict)
    swaps: Tuple[Swap, ...] = ()
    note: Optional[str] = None
    decision: Optional[Dict[str, Any]] = None   # the `slow_provider` question when no writer key
    hold: Optional[str] = None                  # provider whose live list could not be read
    wait_seconds: Optional[float] = None


def _chosen_roles(chosen: Optional[Union[str, Mapping[str, str]]]) -> Dict[str, str]:
    """The chosen model id (bulk writer) or a {role: model id} map, cleaned."""
    if isinstance(chosen, Mapping):
        return {str(role): model.strip() for role, model in chosen.items()
                if role in ROLES and isinstance(model, str) and model.strip()}
    if isinstance(chosen, str) and chosen.strip():
        return {"bulk": chosen.strip()}
    return {}


def _pick_for(client: WriterClient, role: str, provider: str, model: str) -> Pick:
    """A Pick for one model, using the writer client's own limit-key and thinking-kind rules."""
    source_role = role
    if (provider == wc.DEEPSEEK and role != "strong"
            and "pro" in model.lower() and "flash" not in model.lower()):
        source_role = "next"  # the writer client gives a pro id the pro limit on next/checker/strong
    pick = client._make_pick(source_role, provider, model)
    return pick if source_role == role else dataclasses.replace(pick, role=role)


def _swap(chosen: str, role: str, provider: str, model: str, rule: str) -> Swap:
    return Swap(role=role, chosen=chosen, model=model, provider=provider, rule=rule,
                note=NOTE_LINE.format(name=brief_name(model)))


def _replacement(client: WriterClient, chosen: str, role: str,
                 table: Optional[Mapping[str, Pick]],
                 providers: Sequence[str]) -> Optional[Tuple[Swap, Pick]]:
    """R38's rule for one chosen model that is not on the live list: (Swap, Pick), or None."""
    hit = newest_of_family(chosen, client, providers)
    if hit is not None:
        provider, model = hit
        return _swap(chosen, role, provider, model, "same-family-newest"), _pick_for(client, role, provider, model)
    nxt = next_row_pick(role, table)
    if nxt is not None:
        return _swap(chosen, role, nxt.provider, nxt.model, "next-row"), dataclasses.replace(nxt, role=role)
    flash = first_flash(client, providers)
    if flash is not None:
        provider, model = flash
        return _swap(chosen, role, provider, model, "first-flash"), _pick_for(client, role, provider, model)
    first = first_on_list(client, providers)
    if first is not None:
        provider, model = first
        return _swap(chosen, role, provider, model, "first-on-list"), _pick_for(client, role, provider, model)
    return None


def _table(client: WriterClient) -> Tuple[Optional[Dict[str, Pick]], Optional[str]]:
    """The box's 02 R49 picks (U8), or (None, provider) when a live list could not be read."""
    try:
        picks = client.picks()
    except wc._LiveModelsUnavailable as exc:
        return None, (exc.provider or "writer")
    return (dict(picks) if picks else None), None


def start_ultra(*, box: Optional[Box] = None, chosen: Optional[Union[str, Mapping[str, str]]] = None,
                client: Optional[WriterClient] = None, run: str = "",
                live_models: Optional[Mapping[str, Any]] = None,
                live_fetcher: Optional[Any] = None, **client_options: Any) -> Start:
    """Start an ultra run's writers (02 R38, R49). Never refuses and never sleeps on a missing model.

    `chosen` is the model id ultra was asked to use (or a {role: model id} map); it may be a made-up
    id. When it is not on the live list, the 02 R38 rule picks a named replacement and `note` holds
    the one plain line that says so. With no writer key, `decision` is the `slow_provider` question
    and the run still starts. When a live list cannot be read, `hold` and `wait_seconds` say how
    long to wait: a wait, not a refusal (02 R3). The returned `client` is a WriterClient whose
    writes use the swaps; U8's 02 R49 table stays underneath.
    """
    if client is None:
        if live_models is not None:
            client_options["live_models"] = live_models
        if live_fetcher is not None:
            client_options["live_fetcher"] = live_fetcher
        client_options.setdefault("mode", MODE)
        client = WriterClient(box=box if box is not None else wc.detect_box(), **client_options)
    mode = client.mode
    if box_row(client.box, mode) == "none":
        return Start(mode=mode, client=client, picks={},
                     decision=client.slow_provider_decision(run=run))

    providers = usable_providers(client.box, mode)
    table, hold = _table(client)
    picks: Dict[str, Pick] = dict(table or {})
    swaps: List[Swap] = []
    for role, wanted in _chosen_roles(chosen).items():
        found = on_live_list(wanted, client, providers)
        if found is not None:
            picks[role] = _pick_for(client, role, found[0], found[1])
            continue
        made = _replacement(client, wanted, role, table, providers)
        if made is None:
            continue  # nothing on any live list to swap to: Start.hold waits, never refuses
        swap, pick = made
        picks[role] = pick
        swaps.append(swap)
    if picks:
        # WriterClient.picks() hands back a copy: store the picks where every write() sees them.
        client._picks = dict(picks)
        client._picker_error = None
    note = " ".join(swap.note for swap in swaps) or None
    return Start(mode=mode, client=client, picks=dict(picks), swaps=tuple(swaps), note=note,
                 hold=None if picks else hold,
                 wait_seconds=None if picks else client.settings.unreachable_wait_seconds)
