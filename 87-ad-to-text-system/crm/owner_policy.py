"""Messaging permission and ownership from CRM reads plus one signed owner statement.

For a one-contact pilot only. The statement covers only what no read can show. It is what
the owner said, never a provider read, and it can never grant a reply. A failed or partial
read refuses.
"""
from __future__ import annotations

import argparse
import hmac
import os
import re
import time

from provider_feed import installation, parse, pilot_contacts, private_file, require, signed, source_key, state_dir

from .highlevel import native_id
from .inbound import E164, STOP, _timestamp, sms_kind
from .journal import digest, write_json

SCHEMA = "ats.owner-statement.v1"
STATEMENTS = ["Texting is not blocked for this test contact.",
              "No other bot is answering this test contact."]
MAX_AGE = 30 * 86400
PAGES = 50  # shortcut: 5,000 messages; a longer conversation is refused until history is read another way
# Deliberately wide: a wrong refusal is fine for one test contact, a missed stop is not.
MAYBE_STOP = re.compile(r"stop|unsubscri|cancel|quit|remov|block|spam|opt(?:ed|ing|s)?[\W_]*out", re.IGNORECASE)
NEGATION = re.compile(r"\b(?:no|not|don'?t)\b", re.IGNORECASE)
CONTACTING = re.compile(r"text|txt|messag|msg|contact|call", re.IGNORECASE)


def _might_be_stop(body):
    body = body.replace("\u2019", "'")
    return bool(MAYBE_STOP.search(body) or (NEGATION.search(body) and CONTACTING.search(body)))


def _other_channel(row):
    """Both the number and the label must say this is not a text. A record that is unclear is checked."""
    kind, label = row.get("type"), row.get("messageType")
    return type(kind) is int and kind not in (2, 20) and isinstance(label, str) and "SMS" not in label.upper()


def _path(campaign):
    return state_dir() / "owner-statements" / (native_id(campaign) + ".json")


def record(campaign, revision, line, contact, stated_by, approval_ref, *, now=None):
    now = int(time.time() if now is None else now)
    require(type(revision) is int and revision > 0 and E164.fullmatch(line)
            and stated_by.strip() and approval_ref.strip())
    scope = installation()
    document = {"schema": SCHEMA, "locationId": scope["locationId"], "line": line,
                "contactId": native_id(contact), "campaignId": campaign, "revision": revision,
                "statedBy": stated_by.strip(),
                "approvalRef": approval_ref.strip(), "statedAt": now, "expiresAt": now + MAX_AGE,
                "statements": STATEMENTS}
    path = _path(campaign)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    write_json(path, signed(document))
    return document


def withdraw(campaign):
    _path(campaign).unlink(missing_ok=True)


def load(location, route, contact):
    """None when no statement applies here. A stale or altered one refuses.

    It applies only in pilot mode, on a pilot route, with exactly one pilot contact, and only
    for the contact and location it names. Otherwise nothing changes.
    """
    if not os.environ.get("AD_TO_TEXT_CRM_STATE_DIR"):
        return None  # no private state volume, so no statement can exist
    path = _path(route["campaignId"])
    if not path.exists():
        return None
    if route["pilot"] is not True or pilot_contacts() != [contact]:
        return None  # decided before the file is opened, so it cannot affect anything else
    envelope = private_file(path)
    require(hmac.compare_digest(hmac.new(source_key(), envelope["payload"].encode(), "sha256").hexdigest(),
                                envelope["signature"]))
    document = parse(envelope["payload"])
    if document.get("contactId") != contact or document.get("locationId") != location:
        return None  # made for someone else
    require(document["schema"] == SCHEMA and document["serviceScope"] == installation()
            and document["line"] == route["number"]
            and document["campaignId"] == route["campaignId"] and document["revision"] == route["revision"]
            and document["statements"] == STATEMENTS
            and document["statedAt"] <= time.time() < document["expiresAt"] <= document["statedAt"] + MAX_AGE)
    return document


def history(api, thread):
    rows, last = [], None
    for _ in range(PAGES):
        page = api.request("GET", "/conversations/" + thread + "/messages",
                           query={"limit": 100, **({"lastMessageId": last} if last else {})})["messages"]
        batch = page["messages"]
        require(isinstance(batch, list) and all(row.get("conversationId") == thread for row in batch))
        rows += batch
        if page["nextPage"] is False:
            return rows
        require(page["nextPage"] is True and batch)
        last = page["lastMessageId"]
    require(False)


def read(api, statement, identity, contact, message, dnd):
    """The two objects the policy source supplies. `contact` and `message` were just read."""
    thread = native_id(identity["conversationId"])
    rows = history(api, thread)
    require(any(row.get("id") == identity["messageId"] for row in rows))
    answer = api.request("GET", "/conversations/" + thread)
    conversation = answer["conversation"] if isinstance(answer.get("conversation"), dict) else answer
    require(conversation["id"] == thread and conversation["contactId"] == identity["contactId"]
            and conversation["locationId"] == identity["locationId"])
    # Main's opt-out rules: the first word, or an opted-out status on any record.
    stopped = any(str(row.get("status")).strip().lower() in ("opt_out", "opt-out")
                  or row.get("direction") != "outbound" and STOP.match(row.get("body") or "")
                  for row in (message, *rows))  # the by-id read can say more than the list
    # An exact stop is reported as an opt-out. Anything that only might be one gives no claim.
    require(stopped or not any(row.get("direction") != "outbound" and _might_be_stop(row.get("body") or "")
                               for row in (message, *(r for r in rows if not _other_channel(r)))))
    at = _timestamp(message["dateAdded"])
    answered = any(row.get("direction") == "outbound" and sms_kind(row, webhook=False) is not None
                   and _timestamp(row.get("dateAdded")) >= at for row in rows)
    # Permission to reply comes only from the customer's own text, never from the statement.
    own_text = message["direction"] == "inbound" and message["from"] == contact["phone"]
    owner = ("human" if contact.get("assignedTo") or conversation.get("assignedTo")
             else "other-bot" if answered else "none")
    keys = {"locationId": identity["locationId"], "contactId": identity["contactId"],
            "conversationId": thread, "receivingNumber": identity["to"],
            "observedAtMs": int(time.time() * 1000)}
    basis = digest([rows, contact, conversation]) + "+owner-statement:" + digest(statement)
    return {"permission": {**keys, "evidenceRef": "ghl:permission:" + basis,
                           "replyPermitted": own_text and not (stopped or dnd["globalDnd"] or dnd["smsDnd"]),
                           "globalDnd": dnd["globalDnd"], "smsDnd": dnd["smsDnd"],
                           "locationSuppressed": False, "smsOptOut": stopped},
            "ownership": {**keys, "evidenceRef": "ghl:ownership:" + basis, "owner": owner}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="The owner's statement for one campaign line.")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("record", help="save what the owner said; replaces any earlier one")
    for name in ("--campaign", "--line", "--contact", "--stated-by", "--approval-ref"):
        make.add_argument(name, required=True)
    make.add_argument("--revision", required=True, type=int)
    for name in ("show", "withdraw"):
        commands.add_parser(name).add_argument("--campaign", required=True)
    args = parser.parse_args(argv)
    if args.command == "record":
        record(args.campaign, args.revision, args.line, args.contact, args.stated_by, args.approval_ref)
    if args.command == "withdraw":
        withdraw(args.campaign)
    path = _path(args.campaign)
    if not path.exists():
        print("No owner statement. Claims for this campaign need the private source.")
        return
    document = parse(private_file(path)["payload"])
    print("OWNER STATEMENT (what the owner said, not read from the CRM)")
    for key in ("statedBy", "approvalRef", "locationId", "contactId", "line", "campaignId", "revision"):
        print(f"{key}: {document[key]}")
    for key in ("statedAt", "expiresAt"):
        print(f"{key}: {time.strftime('%b %d %Y %I:%M %p %Z', time.localtime(document[key]))}")
    print(*document["statements"], sep="\n")


if __name__ == "__main__":
    main()
