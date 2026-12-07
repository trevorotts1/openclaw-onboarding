# Client messages for Skill 57 stops (PLAIN_STOP_MESSAGE_V1)

One row per stop code the client can hear about. The rule, the limits and the checker live in
`shared-utils/plain_stop.py` and the `PLAIN_STOP_MESSAGE_V1` block in `AGENTS.md`.

- `client` — the client can act. The message names the exact reply or button in **Best next step:**.
- `agent` — the agent fixes it alone. The client is told once, in plain words, and asked nothing;
  the message ends with **Nothing for you to do.**

Codes stay in logs, receipts and `--json`. They are never spoken to the client.
`scripts/preflight_gate.py` renders these rows for a readiness failure. `;;` separates choices.

| code | class | what_happened | why_it_matters | best_next_step | other_choices |
|------|-------|---------------|----------------|----------------|---------------|
| AF-SM-PREFLIGHT-CREDITS | client | Your picture credit is low. You have {balance}. This week needs {required}. | Pictures need credit. I stop so nothing half-made goes out. | Reply **Add credit** for a top-up link. | Reply **Use fewer pictures** for a smaller week.;;Reply **Show me the plan** for this week's cost. |
| AF-SM-PREFLIGHT-BALANCE | client | Your writing credit is low. You have {balance}. This week needs {required}. | Words need credit. I stop so nothing half-written goes out. | Reply **Add credit** for a top-up link. | Reply **Use a cheaper writer** for this week.;;Reply **Show me the plan** for this week's cost. |
| AF-SM-PREFLIGHT-TOKEN | client | Your sign-in to your social account stopped working. | I cannot post under your name until it works. | Reply **Fix sign-in** for one sign-in link. | Reply **Wait a day** and I try tomorrow.;;Reply **Show me the plan** and I hold the week ready. |
| AF-SM-CRED-CONFLICT | client | Two saved sign-ins for your account do not match. | I never guess a sign-in. Nothing goes to the wrong place. | Reply **Which sign-in** and I show you both. | Reply **Use the newest** and I keep that one.;;Reply **Nothing yet** and I wait. |
| AF-SM-PREFLIGHT-CONFIG | client | One setting for this week is missing. I stopped before starting. | A missing setting sends the week to the wrong place. | Reply **Fix setting** and I ask one question. | Reply **Show me the plan** for the settings this week uses.;;Reply **Nothing yet** and I wait. |
| AF-SM-PREFLIGHT-STATUS | client | Your plan is not marked as paid. The week is on hold. | I only run a paid week. You are never charged by surprise. | Reply **Check my plan** and I look it up. | Reply **Show me the plan** for this week's cost.;;Reply **Nothing yet** and I wait. |
| AF-SM-PREFLIGHT-CAPABILITY | client | This week asks for {capability}. That part is not set up. | I skip only that part. You still get a full week. | Reply **Set it up** for one setup link. | Reply **Skip it** and I drop just that part.;;Reply **Show me the plan** for this week's parts. |
| AF-SM-DISCOVERY-DRIFT | client | One social account is not connected. I left it out. | Your other accounts still post. You are not held up. | Reply **Connect it** for one link. | Reply **Leave it out** and I keep going.;;Reply **Show me the plan** for which accounts post. |
| AF-SM-PUBLISH-RESULT | client | Your post did not go out. It failed on the way. | Nothing is charged for a failed post. Your words are saved. | Reply **Try again** and I send it now. | Reply **Check my account** for one link.;;Reply **Show me the post** and I paste it here. |
| AF-SM-PUBLISH-UNVERIFIED | client | I sent your post. I could not see it land yet. | I never call a post done until I see it. | Reply **Check again** and I look once more. | Reply **Show me the post** and I paste it here.;;Reply **Try again** and I send it again. |
| AF-SM-DOUBLE-POST | agent | One post went out twice. I stopped the rest. | A double post looks bad on your page. | Nothing for you to do. | |
| AF-SM-CAPTION-BAND | agent | One caption came back the wrong length. I asked again. | The words read the same. Nothing went out wrong. | Nothing for you to do. | |
| AF-SM-CONTRACT-SCHEMA | agent | One file for this week was the wrong shape. I rebuilt it. | Your week still goes out the same way. | Nothing for you to do. | |
| AF-SM-* | agent | I hit a snag on one small part. I am sorting it out. | I fix it instead of sending you half-done work. | Nothing for you to do. | |
