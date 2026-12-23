"""Voice, typing and buttons become one and the same Command, at the same revision."""
from __future__ import annotations

import re
import uuid

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal

from .dispatcher import present_revision

DRIVE, DO_IT = ("campaign.set_mode", {"working_mode": "drive_it_myself"}), ("campaign.set_mode", {"working_mode": "do_it_for_me"})
PHRASES = {
    "let me drive": DRIVE, "manual mode": DRIVE, "drive it myself": DRIVE, "you do it": DO_IT, "do it for me": DO_IT,
    "open my campaign": ("campaign.open_workspace", {}), "send me the link": ("campaign.send_link", {}),
    "stop": ("campaign.stop", {}), "go": ("campaign.go", {}),
}


def understood(said):
    """(action, inputs) for one of the fixed phrases, spoken or typed; None: the agent has to work it out."""
    return PHRASES.get(" ".join(re.sub(r"[^\w\s]", " ", said.casefold()).split()))


def command_for(store, client_id, run_id, *, binding_id, principal, source_channel, request_key, said=None, action=None, inputs=None,
                target=None, seen_revision=None, approval_refs=(), origin=None):
    """The Command for words (`said`) or for a button (`action` and `inputs`), or None when the words are
    not a fixed phrase. `seen_revision` is the version the owner was looking at, when the door knows it."""
    if said is not None:
        found = understood(said)
        if not found:
            return None
        action, inputs = found
    campaign = store.get(client_id, "campaign", run_id)
    if not campaign:
        raise Refusal("There is no such campaign.")
    target = target or {"kind": "campaign", "id": run_id}
    return records.new("command", **{name: campaign[name] for name in records.SCOPE}, command_id=f"command:{uuid.uuid4().hex}", request_key=request_key,
                       source_channel=source_channel, principal=principal, binding_id=binding_id, action=action, target=target,
                       expected_revision=present_revision(store, client_id, target) if seen_revision is None else seen_revision,
                       inputs=dict(inputs or {}), approval_refs=list(approval_refs), **({"origin": origin} if origin else {}))


def corrected(store, command, inputs, request_key):
    """The same request with new inputs. A yes was given for the old ones, so none is carried over."""
    return records.check("command", {**command, "command_id": f"command:{uuid.uuid4().hex}", "request_key": request_key, "inputs": dict(inputs),
                                     "expected_revision": present_revision(store, command["client_id"], command["target"]), "approval_refs": []})
