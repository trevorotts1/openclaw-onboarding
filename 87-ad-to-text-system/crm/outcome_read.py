"""Single explicit trusted read-only provider adapter for outcome evidence.

All reads use the existing location-scoped high-level provider connection with
GET only. No writes, sends, new endpoints or raw record persistence occur here.
"""
from __future__ import annotations

from crm.highlevel import HighLevel, native_id
from crm.journal import InstallationBlocked


def _field(value, label):
    if (not isinstance(value, str) or not (0 < len(value) < 256)
            or value != value.strip() or any(ord(c) < 32 for c in value)):
        raise InstallationBlocked(f"Provider read is missing a valid {label}")
    return value


def _native(value, label):
    if not isinstance(value, str):
        raise InstallationBlocked(f"Provider read requires a valid {label}")
    try:
        return native_id(value)
    except InstallationBlocked:
        raise InstallationBlocked(f"Provider read requires a valid {label}") from None


def _complete(response):
    """Reject explicit provider pagination/count markers that show a partial read."""
    if not isinstance(response, dict):
        raise InstallationBlocked("Provider read returned an unexpected response")
    containers = [response]
    meta = response.get("meta")
    if isinstance(meta, dict):
        containers.append(meta)
    for container in containers:
        for key in ("total", "count"):
            if key in container and container[key] is not None:
                value = container[key]
                if type(value) is not int or value < 0:
                    raise InstallationBlocked("Provider read reported an invalid total")
        if container.get("hasMore") is True:
            raise InstallationBlocked("Provider read response is incomplete")
        if container.get("nextPage") not in (None, "", False):
            raise InstallationBlocked("Provider read response is incomplete")
    return response


class OutcomeReadAdapter:
    """Location-scoped GET-only reads used by the trusted outcome producers."""

    def __init__(self, scope, *, api=None):
        if not isinstance(scope, dict):
            raise InstallationBlocked("Outcome read requires an approved provider scope")
        location = scope.get("locationId")
        if not isinstance(location, str) or not location:
            raise InstallationBlocked("Outcome read requires an approved location scope")
        self.location_id = _native(location, "approved location identifier")
        provider = scope.get("provider", "ghl")
        if provider != "ghl":
            raise InstallationBlocked("Outcome read only supports the approved ghl provider")
        self.scope = {"locationId": self.location_id, "provider": "ghl"}
        if api is None:
            self.api = HighLevel(self.location_id)
        else:
            if not callable(getattr(api, "request", None)):
                raise InstallationBlocked("Provider read capability is unavailable")
            if getattr(api, "location", self.location_id) != self.location_id:
                raise InstallationBlocked("Provider read client belongs to another location")
            self.api = api

    def _get(self, path, *, query=None):
        try:
            result = (self.api.request("GET", path) if query is None
                      else self.api.request("GET", path, query=query))
        except InstallationBlocked:
            raise
        except Exception as error:
            raise InstallationBlocked(
                f"Provider read failed safely ({type(error).__name__})") from None
        return _complete(result)

    def location_contact_fields(self) -> tuple[dict, ...]:
        """GET /locations/{locationId}/customFields?model=contact.

        Returns the complete tuple of native field metadata records only when
        the response is proven to belong to the exact approved location.
        """
        location = self.location_id
        response = self._get(
            f"/locations/{location}/customFields", query={"model": "contact"})
        rows = response.get("customFields")
        if not isinstance(rows, list):
            raise InstallationBlocked(
                "Location contact-field metadata response is missing customFields")
        top_location = response.get("locationId")
        if top_location is not None and top_location != location:
            raise InstallationBlocked(
                "Location contact-field metadata belongs to another location")
        if "model" in response and response["model"] != "contact":
            raise InstallationBlocked(
                "Location contact-field metadata does not match the contact model")
        meta = response.get("meta") if isinstance(response.get("meta"), dict) else {}
        for container in (response, meta):
            for key in ("total", "count"):
                if key in container and container[key] is not None:
                    total = container[key]
                    if type(total) is not int or total != len(rows):
                        raise InstallationBlocked(
                            "Location contact-field metadata response is incomplete")
        fields = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise InstallationBlocked("Location contact-field metadata record is malformed")
            field_id = _field(row.get("id"), "native contact field id")
            if field_id in seen:
                raise InstallationBlocked(
                    "Location contact-field metadata contains duplicate identifiers")
            seen.add(field_id)
            row_location = row.get("locationId")
            if row_location is not None and row_location != location:
                raise InstallationBlocked(
                    "Location contact-field metadata record belongs to another location")
            if "model" in row and row["model"] != "contact":
                raise InstallationBlocked(
                    "Location contact-field metadata record does not match the contact model")
            fields.append(row)
        proven = top_location == location or (
            bool(rows) and all(row.get("locationId") == location for row in rows))
        if not proven:
            raise InstallationBlocked(
                "Location contact-field metadata does not bind the approved location")
        return tuple(fields)

    def contact(self, contact_id: str) -> dict:
        """GET /contacts/{contact_id}; require the exact id and locationId."""
        cid = _native(contact_id, "contact identifier")
        response = self._get(f"/contacts/{cid}")
        contact = response.get("contact")
        if not isinstance(contact, dict):
            raise InstallationBlocked("Provider contact response is missing the contact record")
        if contact.get("id") != cid or contact.get("locationId") != self.location_id:
            raise InstallationBlocked(
                "Provider contact does not match the approved contact and location scope")
        return contact

    def conversation_messages(self, conversation_id: str) -> tuple[dict, ...]:
        """GET /conversations/{conversation_id}/messages.

        Returns the complete tuple of message records for the exact approved
        conversation and location; partial, ambiguous or foreign data is blocked.
        """
        thread = _native(conversation_id, "conversation identifier")
        response = self._get(f"/conversations/{thread}/messages")
        rows = response.get("messages")
        if isinstance(rows, dict):
            _complete(rows)
            rows = rows.get("messages")
        if not isinstance(rows, list):
            raise InstallationBlocked("Conversation message response is missing messages")
        if "locationId" in response and response["locationId"] != self.location_id:
            raise InstallationBlocked("Conversation message response belongs to another location")
        if "conversationId" in response and response["conversationId"] != thread:
            raise InstallationBlocked(
                "Conversation message response belongs to another conversation")
        meta = response.get("meta") if isinstance(response.get("meta"), dict) else {}
        for container in (response, meta):
            for key in ("total", "count"):
                if key in container and container[key] is not None:
                    total = container[key]
                    if type(total) is not int or total != len(rows):
                        raise InstallationBlocked("Conversation message response is incomplete")
        messages = []
        seen = set()
        contacts = set()
        for row in rows:
            if not isinstance(row, dict):
                raise InstallationBlocked("Conversation message record is malformed")
            message_id = _field(row.get("id"), "provider message identifier")
            if message_id in seen:
                raise InstallationBlocked(
                    "Conversation message response contains duplicate identifiers")
            seen.add(message_id)
            if row.get("conversationId") != thread:
                raise InstallationBlocked(
                    "Conversation message belongs to another conversation")
            if row.get("locationId") != self.location_id:
                raise InstallationBlocked("Conversation message belongs to another location")
            contacts.add(_field(row.get("contactId"), "message contact identifier"))
            messages.append(row)
        if len(contacts) > 1:
            raise InstallationBlocked(
                "Conversation message response contains multiple contacts")
        return tuple(messages)

    def message(self, conversation_id: str, message_id: str) -> dict:
        """Return the exact unique message record from the approved conversation."""
        thread = _native(conversation_id, "conversation identifier")
        mid = _native(message_id, "message identifier")
        matches = [row for row in self.conversation_messages(thread) if row.get("id") == mid]
        if len(matches) != 1:
            raise InstallationBlocked(
                "Conversation does not contain exactly one matching message")
        return matches[0]
