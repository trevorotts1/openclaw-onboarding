"""Word-choice {a|b|c} groups are resolved before any SMS/email leaves Skill 44.

Offline: requests.post and the write gate are patched; no network, no credentials.
Run: python3 -m pytest tests/test_spintax_send_boundary.py -q
"""
from __future__ import annotations

import os
import sys
from unittest.mock import patch

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINE = os.path.normpath(os.path.join(_HERE, ".."))
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

from cli_anything.gohighlevel.utils import ghl_client  # noqa: E402
from cli_anything.gohighlevel.utils import workflow_builder as wb  # noqa: E402


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {}


def test_cli_post_resolves_word_choices_before_a_conversation_send(monkeypatch):
    monkeypatch.setenv("GHL_API_KEY", "pit-" + "x" * 34)
    sent = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent["url"], sent["body"] = url, json
        return _Response()

    with patch.object(ghl_client, "check_write"), \
            patch.object(ghl_client._SESSION, "post", side_effect=fake_post):
        ghl_client.post("/conversations/messages", {
            "type": "SMS", "contactId": "contact_1",
            "message": "{Hey|Hi} {first_name}, {it's|this is} ready."})

    assert sent["url"].endswith("/conversations/messages")
    assert sent["body"]["message"] == "Hey {first_name}, it's ready."


def test_cli_post_keeps_plain_text_and_other_paths_untouched(monkeypatch):
    monkeypatch.setenv("GHL_API_KEY", "pit-" + "x" * 34)
    bodies = []

    def fake_post(url, headers=None, json=None, timeout=None):
        bodies.append(json)
        return _Response()

    with patch.object(ghl_client, "check_write"), \
            patch.object(ghl_client._SESSION, "post", side_effect=fake_post):
        ghl_client.post("/conversations/messages", {
            "type": "SMS", "contactId": "contact_1", "message": "Hi {first_name}"})
        ghl_client.post("/contacts/", {"message": "{Hey|Hi}"})

    assert bodies[0]["message"] == "Hi {first_name}"
    assert bodies[1]["message"] == "{Hey|Hi}"


def test_workflow_step_builders_resolve_word_choices():
    sms = wb.sms_step("first", "{Hey|Hi} {first_name}")
    assert sms["attributes"]["body"] == "Hey {first_name}"

    email = wb.email_step("first", "{Hello|Hi} {first_name}", "{Hey|Hi} there")
    assert email["attributes"]["subject"] == "Hello {first_name}"
    assert "Hey there" in email["attributes"]["html"]
    assert "{" not in email["attributes"]["html"]

    plain = wb.sms_step("plain", "Hi {first_name}")
    assert plain["attributes"]["body"] == "Hi {first_name}"


def test_resolve_step_text_resolves_bound_copy():
    steps = [{"id": "1", "type": "sms", "attributes": {"body": "{Hey|Hi}!", "copy_pending": False}}]
    wb.resolve_step_text(steps)
    assert steps[0]["attributes"]["body"] == "Hey!"
    assert steps[0]["attributes"]["copy_pending"] is False
