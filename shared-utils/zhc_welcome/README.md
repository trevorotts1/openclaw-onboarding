# ZHC update welcome

Sent once per box by its own CEO agent after the consolidation convert finishes
(`rosterModel: core-v1`, `coreCompanyPhase: retired`, `interviewComplete: true`, receipt
`completed: true`, no pending or failed steps; receipt `finished_phase` equal to `convert`; a
receipt without it, or a retire-only one, never opens the gate). A receipt `settings_proof_failure`
is a warning, not a block. A non-empty `zhcWelcomeHold` in build state holds both gates (`held: <reason>`).
Once the once-only marker shows message 1 already went out (status other than absent or `pending-send`,
or `sent_at` / `queue` / `index` / `answers` recorded), both gates refuse with `already-sent: <status>`.
Message 1 is a short welcome with the video and
document links. Then one question at a time: the CEO's name first, then each of
the 11 department heads, each with one plain sentence about the department.
"skip" keeps the standard name. The CEO passes only the name from the owner's reply; a reply that is a question or has no name is not saved. A name already set by the owner is never asked
about again. Names keep the title: "Mark, Head of Creative & Media",
"Queenie, CEO / Master Orchestrator".

Hosted assets (public, recorded in `assets.json`). Owner-facing media is hosted the way the
fleet already hosts it, as public GHL media-library files (BlackCEO LLC location), which serve
inline (`content-type: video/mp4` and `application/pdf`, `content-disposition: inline`) so a
tap plays the video or opens the page instead of downloading:

- Video sent to owners (720p, h264 + aac, 140.8 s): https://files.leadconnectorhq.com/file/6b21e38839cad0b849bc58bf/zhc-update-explainer-720p.mp4
  (sha256 `ca8c37f2...2180`, byte-identical to the approved 720p master)
- One-page guide (PDF made from `docs/zhc-update/ZHC-Update-One-Page-Explainer.md`): https://files.leadconnectorhq.com/file/6b21e388936e8e09aa19dffd/zhc-update-one-page-explainer.pdf
- Full 1080p master (download only, not sent to owners): https://github.com/trevorotts1/openclaw-onboarding/releases/download/zhc-update-explainer-v1/ZHC-Update-Explainer.mp4

Commands (`python3 zhc_welcome.py [--root <openclaw root>] ...`):

| command | does |
| --- | --- |
| `gate` | says whether the convert is verified complete (exit 0 yes, 3 no) |
| `start [--dry-run]` | sends welcome + first question once; `--dry-run` prints every message, sends and writes nothing |
| `answer --text "..."` | applies one owner reply (IDENTITY.md line 1, `openclaw agents set-identity` plus the roster name, Command Center agent card PATCH with the registered Host) and prints what the CEO says next |
| `next` | prints the question now waiting, or DONE |

The once-only marker is `workspace/.zhc-welcome.json` (`status` leaves
`pending-send` only after message 1 is delivered; a failed send retries, a
delivered one never repeats).

Delivery: the CEO is the agent core_roster.resolve_ceo_id picks (the owner-bound agent first) when
the box has it, else the same walk done locally. When the box has an owner chat on Telegram
(`channels.telegram.allowFrom`, same resolver rules as `shared-utils/resolve-owner-chat.sh`, operator chats
never) the turn is `openclaw agent --agent <ceo> --deliver --reply-channel telegram --reply-to <chat>`
with `--session-key agent:<ceo>:main`, plus `--reply-account <acct>` when the CEO's binding names one,
and the message read from stdin; otherwise it runs
in the CEO's main session (the app chat). A send counts only when it exits 0 and prints no delivery
failure; a failed welcome retries next run, and a first question that failed to send is resent next run.
A name write (IDENTITY.md, gateway name, Command Center card) that failed is retried on the next run
(up to 5 tries), and the owner is not told "Got it" while IDENTITY.md or the gateway name is unwritten.

Wiring: `update-skills.sh` runs `zhc_welcome.py start` through `oc_zhc_welcome_step` at the end of a
full update and on the content-current fast path (so a box whose convert finished on a later run still
gets it). It is a no-op until the gate passes and after the marker is written. `OC_ZHC_WELCOME=0`
turns it off (checked by the callers and by `start` itself); `BFR_ROLL_TAG` set (a fleet roll)
also skips the callers, so a roll never messages a client. This edits `update-skills.sh`, which the consolidation fix (#4619) also edits; the two
changes touch different lines.
