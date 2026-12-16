# ZHC update welcome

Sent once per box by its own CEO agent after the consolidation convert finishes
(`rosterModel: core-v1`, `coreCompanyPhase: retired`, receipt `completed: true`,
no pending or failed steps). Message 1 is a short welcome with the video and
document links. Then one question at a time: the CEO's name first, then each of
the 11 department heads, each with one plain sentence about the department.
"skip" keeps the standard name. A name already set by the owner is never asked
about again. Names keep the title: "Mark, Head of Creative & Media",
"Queenie, CEO / Master Orchestrator".

Hosted assets (public, recorded in `assets.json`):

- Video (sent to owners, 720p): https://github.com/trevorotts1/openclaw-onboarding/releases/download/zhc-update-explainer-v1/ZHC-Update-Explainer-720p.mp4
- Video (full master): https://github.com/trevorotts1/openclaw-onboarding/releases/download/zhc-update-explainer-v1/ZHC-Update-Explainer.mp4
- One-page guide: https://github.com/trevorotts1/openclaw-onboarding/blob/main/docs/zhc-update/ZHC-Update-One-Page-Explainer.md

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

Wiring: run `python3 <skills>/shared-utils/zhc_welcome/zhc_welcome.py start`
as the last step of an update run, after the convert. It is a no-op until the
gate passes and after the marker is written. This PR does not edit
`update-skills.sh` or `core-company-convert.py` (both changed by #4619).
