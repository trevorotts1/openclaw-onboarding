"""Shared stand-ins and fixtures for the F28 conversation entry tests."""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
REPOSITORY = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import contract_tests, stand_ins  # noqa: E402
from ufa.journeys.conversation import skill38  # noqa: E402

CLIENT, WORKSPACE, LOCATION, RUN = "client-a", "workspace-a", "location-a", "run-a"
T0 = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)


def ms(moment):
    return int(moment.timestamp() * 1000)


def parsed_playbook(**changes):
    """Skill 38's parsed playbook answer; the shape playbook_engine.py parse prints."""
    base = {
        "header": {"persona": None, "model_tier": "realtime-standard"},
        "declares": {"tools-used": ["reference_documents", "update_contact", "update_tags", "escalate_to_human"],
                     "exits-used": ["already-served", "talk-to-human"], "fields-used": ["contact.email"],
                     "tags-used": ["ZHC-ai-handoff (applies)"], "calendars": ["default: CAL_ID_A"],
                     "pipeline": "PIPELINE_ID", "stage-map": ["win: Served"]},
        "phases": [{"number": 1, "name": "Answer the explicit request"}],
        "exit_rules": [{"tag": "talk-to-human", "action": "handoff", "closing": None, "target": None}],
        "win_action": "Offer the approved next step for this campaign.",
    }
    base.update(changes)
    return base


class ScriptedSkill38:
    """Skill 38's playbook engine in memory: answers, refuses or never answers as the world says."""
    def __init__(self, world="works", parsed=None):
        self.world, self.parsed, self.calls = world, parsed if parsed is not None else parsed_playbook(), []

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        self.calls.append(list(argv))
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return {"exit_code": 1, "output": "", "error_output": "INVALID: 1 defect(s)", "timed_out": False}
        return {"exit_code": 0, "output": json.dumps(self.parsed), "error_output": "", "timed_out": False}


class RecordingRoutes:
    """F21's Routes.resolve in memory: records the labels and answers one resolved_source."""
    def __init__(self, answer=None):
        self.calls, self.answer = [], answer

    def resolve(self, client_id, run_id, labels):
        self.calls.append((client_id, run_id, dict(labels)))
        if self.answer is not None:
            return dict(self.answer)
        precision = "ad" if "ad" in labels else ("ad_set" if "ad_group" in labels else "campaign")
        return {"promise_id": "promise-1", "destination_id": "destination-1",
                "source_precision": precision, "link_version": 1}


def build(test, *, world="works", child=None, parsed=None, routes=None, conversation_rules=None, skills=True):
    """A Skill38 module wired to stand-ins and a scripted Skill 38 playbook engine."""
    tmp = tempfile.TemporaryDirectory(prefix="f28-host-")
    test.addCleanup(tmp.cleanup)
    clock = stand_ins.Clock()
    skill = child if child is not None else ScriptedSkill38(world, parsed=parsed)
    host = stand_ins.OpenClawHostStandIn(
        tmp.name, skills={38: os.path.join(tmp.name, "38-conversational-ai-system")} if skills else {}, child=skill)
    store = stand_ins.StoreStandIn(now=clock)
    test.host, test.clock, test.store, test.child = host, clock, store, skill
    return skill38.Skill38(host=host, store=store, routes=routes, conversation_rules=conversation_rules, now=clock)


def ask(conversation_id="conversation-1", message_id="message-1", channel="messenger", source_precision="ad",
        **changes):
    cmd = contract_tests.command("conversation.assign", **changes)
    cmd["inputs"] = {"conversation_id": conversation_id, "message_id": message_id, "channel": channel,
                     "source_precision": source_precision}
    return cmd


def accept(module, payload, **more):
    args = {"client_id": CLIENT, "workspace_id": WORKSPACE, "location_id": LOCATION, "run_id": RUN, **more}
    return module.accept_webhook(payload, **args)


def payload(item, *, object_type="page", entry_id="page-1"):
    return {"object": object_type, "entry": [{"id": entry_id, "time": ms(T0), "messaging": [item]}]}


def message_payload(mid="message-1", text="Hello, can you send the chapter?", *, thread_id="conversation-1",
                    item_extra=None, msg_extra=None, object_type="page", entry_id="page-1"):
    message = {"mid": mid, "text": text}
    message.update(msg_extra or {})
    item = {"sender": {"id": "sender-1"}, "recipient": {"id": entry_id}, "thread_id": thread_id,
            "timestamp": ms(T0), "message": message}
    item.update(item_extra or {})
    return payload(item, object_type=object_type, entry_id=entry_id)


def open_item(thread_id="conversation-1", referral=None):
    return {"sender": {"id": "sender-1"}, "recipient": {"id": "page-1"}, "thread_id": thread_id,
            "timestamp": ms(T0),
            "referral": referral or {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "ad-1",
                                     "ads_context_data": {"ad_title": "Free class"}}}
