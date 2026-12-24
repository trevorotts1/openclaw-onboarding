"""RUN-CONTROL: opening the campaign, the sign-in link, a yes acted on and a refused read, by the run script on a registered box.

The box of `test_only_in_tests.py`. Command Center answers its funnel-runs routes too, and only a call that carries the box's own
public Host, as the real one does once its register of tenants is filled in.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_only_in_tests as only  # noqa: E402
import test_real_entry as entry  # noqa: E402

HOST, OPEN = "cc.example.com", "/funnel-runs/run-a/studio"
OPENCLAW = '''import json, sys
from pathlib import Path
with (Path(__file__).parent / "openclaw.jsonl").open("a") as book:
    book.write(json.dumps(sys.argv[1:]) + "\\n")
print(json.dumps({"payload": {"messageId": "77"}}))
'''
# The scheduler's own turn, eight days on: the week's report is written and the owner is asked to let it go out.
A_WEEK_ON = '''from datetime import datetime, timedelta, timezone
from ufa.campaign.composition import compose
for days in (0, 8):
    compose(now=lambda: datetime.now(timezone.utc) + timedelta(days=days)).scheduler.tick("client-a")
'''


class TestRunControl(only.TestWhatOnlyATestWroteBefore):
    def setUp(self):
        super().setUp()
        self.inbox = self.owners_inbox()
        answer = self.inbox.request

        def request(method, url, headers, body, timeout):
            if headers.get("Host") != HOST:
                return 403, {"error": "unverified_tenant_registration"}
            if "/api/funnel-runs" not in url:
                return answer(method, url, headers, body, timeout)
            return (201, {"ok": True}) if method == "POST" else (200, {"mode": None, "pending_actions": [], "app": True, "open_path": OPEN, "events": []})
        self.inbox.request = request
        center = self.folder / "home/projects/command-center"
        (center / "scripts").mkdir(parents=True)
        (center / "scripts/mint-owner-login.ts").write_text("", encoding="utf-8")
        register = json.dumps({HOST: {"kind": "self", "tenantId": "self", "companyId": entry.CLIENT, "installationId": "box-1"}})
        (center / ".env.local").write_text(f"MC_TENANT_PUBLIC_URL=https://{HOST}\nMC_TENANT_REGISTRY_JSON='{register}'\n", encoding="utf-8")

    def test_the_campaign_opens_and_the_real_sender_finds_the_owners_chat_in_the_setting(self):
        self.lay("23-ai-workforce-blueprint/scripts", {})
        (self.box / "platform").symlink_to(entry.REPO / "platform")
        (self.box / "skills/shared-utils/resolve-owner-chat.sh").symlink_to(entry.REPO / "shared-utils/resolve-owner-chat.sh")
        (self.box / "openclaw.json").write_text("{}", encoding="utf-8")
        self.env["OPENCLAW_OWNER_CHAT_ID"] = only.OWNER_CHAT
        self.program("bin/openclaw.py", OPENCLAW)
        self.program("bin/npx", f"#!/bin/sh\necho https://{HOST}/login/once\n")
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.assertEqual({"app_turned_on": True, "open_path": OPEN, "say": "Your campaign is open here."}, self.ask("campaign.open_workspace", {}))
        self.assertEqual({"sent": True}, self.ask("campaign.send_link", {}))
        sent = self.openclaw()[-1]
        self.assertEqual(only.OWNER_CHAT, sent[sent.index("--target") + 1])
        self.assertIn(f"https://{HOST}/login/once", sent[sent.index("--message") + 1])

    def test_a_yes_that_names_no_version_is_carried_out_once_for_the_version_that_stands(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        go = {"approval_id": self.yes(self.inbox, "plan_build", "campaign.set_mode", {"kind": "campaign", "id": entry.RUN})[1]}
        self.assertIn("The yes does not say: working_mode", self.refused("approval.act", go))
        go = {"approval_id": self.yes(self.inbox, "plan_build", "campaign.go", {"kind": "campaign", "id": entry.RUN})[1]}
        first = self.ask("approval.act", go)
        self.ask("campaign.set_mode", {"working_mode": "drive_it_myself"})  # the campaign moves on, and the same yes is pressed again
        self.assertEqual(first, self.ask("approval.act", go))
        # the schedule asks for its weekly report without a version: the owner's yes reaches the sender, which says what is missing
        subprocess.run([sys.executable, "-c", A_WEEK_ON], cwd=entry.ENGINE, env=self.env, check=True, capture_output=True, timeout=300)
        report, = self.kept("report")
        asked, = [r for r in self.inbox.requests.values() if r["object_key"] == report["report_id"]]
        self.inbox.owner_decides(asked["request_id"])
        self.assertIn("No proven email channel is connected", self.refused("approval.act", {"approval_id": asked["request_id"]}))

    def test_a_refused_read_says_why_and_not_cafs_own_notice(self):
        self.connect()
        self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.program("box/tools/convert-and-flow-cli/.venv/bin/python", "#!/bin/sh\necho 'Error: 401 the access key has ended' >&2\nexit 1\n")
        self.assertIn("401 the access key has ended", self.refused("records.read", {"what": "tags", "filter": {}}, code=4))


for name in dir(only.TestWhatOnlyATestWroteBefore):  # that file runs its own
    if name.startswith("test_"):
        setattr(TestRunControl, name, None)

if __name__ == "__main__":
    entry.unittest.main()
