"""Switch one campaign's route entry on, copying the approved ad message from Command Center.

Run on the box that runs Command Center and the receiver, after Build & Publish has started:

  python3 -B route_on.py RECEIVER_SETTINGS.json COMMAND_CENTER_DB CAMPAIGN_ID REVISION

The entry must already be in the route file. Nothing is written when the message cannot be copied.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

from ghl_ingress import live_routes
from isolation import private, scope
from provider_feed import private_file, require


def approved_text(board, campaign, revision):
    """The same text Command Center judges this revision's inbound texts against."""
    who = scope(os.environ)
    uri = Path(board).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        row = db.execute("""SELECT r.job FROM ats_campaign c JOIN ats_run r ON r.campaign=c.id
            WHERE c.id=? AND c.company=? AND c.location=? AND c.workspace=? AND r.revision=?""",
                         (campaign, who["companyId"], who["locationId"], who["workspaceId"], revision)).fetchone()
    text = json.loads(row[0]).get("answers", {}).get("draft") if row else None
    return text if isinstance(text, str) and text.strip() else None


def switch_on(board, campaign, revision):
    path = private(os.environ["AD_TO_TEXT_GHL_ROUTES"])
    config = private_file(str(path))
    entries = [r for r in config["campaigns"] if r.get("campaignId") == campaign]
    require(len(entries) == 1)
    text = approved_text(board, campaign, revision)
    if text is None:
        return False
    now = int(time.time())
    entries[0].update(enabled=True, revision=revision, adText=text, observedAt=now, expiresAt=now + 23 * 3600)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".route-")  # mode 0600
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(config, out)
        # The receiver's own check, before it sees the file: one bad entry stops every route.
        os.environ["AD_TO_TEXT_GHL_ROUTES"] = temp
        try:
            require(any(r["campaignId"] == campaign for r in live_routes()))
        finally:
            os.environ["AD_TO_TEXT_GHL_ROUTES"] = str(path)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return True


def main(argv):
    if len(argv) != 4 or not argv[3].isdigit():
        raise SystemExit(__doc__)
    settings, board, campaign, revision = argv
    os.environ.update(private_file(settings))
    if not switch_on(board, campaign, int(revision)):
        print("NOT switched on: Command Center has no approved ad message for this campaign and revision. "
              "Approve it there, start Build & Publish, then run this again.")
        return 1
    print("route switched on, approved ad message copied")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
