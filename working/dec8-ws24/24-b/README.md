# mac-app-check — WS24-b candidate

Status row P3 / audit P10#28: "the app broke twice on December 8 and the check exists only inside rolls."
Order: Addendum Part C, WS24-b — a stand-alone `~/.claude/tools/mac-app-check.sh`, built as a candidate in the lane.

**This is a candidate. Nothing is installed and nothing live is edited.** Installing it is Part D line 21 (Trevor's word),
done by the main session, announced in the same message, with the live file's path named.

## Files

- Candidate: `working/dec8-ws24/24-b/mac-app-check.sh` (this folder in the repo; the lane copy is
  `lanes/WS24/candidates/24-b/mac-app-check.sh`)
- Would install to: `~/.claude/tools/mac-app-check.sh`
- Test: `tests/unit/dec8-ws24-b-mac-app-check.test.sh`

## The rule (the same one the in-flight roll check uses, unchanged)

Source: `lanes/WS9/candidate/bfr-roll.py` `APPLOG_SRC` / `app_login_verdict` (in-flight, not merged).

- **BAD**: after the restart time, the gateway log holds
  `[ws] closed before connect ... code=4008 reason=native authorization unavailable` — the app's dashboard webview was
  refused native authorization and shows openclaw.ai's public page ("Conversation unavailable / Log in").
- **GOOD**: a later `[ws] client connected ... client=openclaw-macos ... mode=ui role=operator ... build=<real build id>`
  proves the window came back. The app's own native client is logged `build=legacy` and proves nothing about the window;
  neither does a later CLI connection.
- **UNREAD**: the log is missing, too large to read back to the restart, the restart time cannot be read, or (default
  mode) the window was not seen.

Plus **one silent window capture** (`screencapture -x -o -l <window number>` from the CoreGraphics list; the app is
never brought forward). A person must look at the image.

## Output

First line is exactly `APP OK`, `APP STUCK` or `APP UNREAD`; exit 0 / 1 / 2. Then the reason, the restart time (US
Eastern, 12-hour), the app version seen, the capture path, and the log path.

## Versions and the upstream fix

The upstream fix is openclaw/openclaw PR 197197; it ships in **OpenClaw 2026.12.6-beta.3** and is **NOT in stable
2026.12.5**. The script never assumes the fix is present: it reads the version the app actually connected with and
says so in plain words ("stable 2026.12.5 ... here it is absent").

## Modes

- default: the log rule AND the window capture. A clean log with no window seen is `APP UNREAD` (the log alone cannot
  see a stuck window: on Dec 8 ~10:00 AM the app sat on "could not connect" while the log was quiet).
- `--log-only`: the log rule alone; the `window:` line says `not checked (--log-only)`.
- `--since <when>`: `YYYY-MM-DDTHH:MM:SS` local, `HH:MM:SS` today, or `-90s|-5m|-2h`. Omitted = the newest
  `[gateway] starting...` line (NOT `[gateway] ready`: on Dec 8 the 15:59:24 refusal came before the 16:00:08 ready
  line, so a ready-based default would miss the very breakage this checks for).
- `--until <when>`: stop reading at that time — used to judge one restart window up to the next restart.

## Proof (lane, live log read-only; no side effects)

Real log: `~/Library/Logs/openclaw/gateway.log`, read-only. The four restart times asked for, each judged with the log
truncated at the moment of its own 4008 (no good connect could yet exist):

| restart before | log cut at | verdict | exit |
|---|---|---|---|
| 07:58:25 | 07:58:25.064 4008 | `APP STUCK` | 1 |
| 11:34:14 | 11:34:14.777 4008 | `APP STUCK` | 1 |
| 15:59:24 | 15:59:24.954 4008 | `APP STUCK` | 1 |
| 17:12:30 | 17:12:30.803 4008 | `APP STUCK` | 1 |

And the recovery arm on the same real log: the same cut plus the first good dashboard connect after it gives `APP OK`
exit 0 for all four (07:58:52 node line alone is NOT recovery — the first real webview connect is at 08:05:18; 11:35:54,
15:59:51 is legacy `mode=ui` with `build=legacy` and is NOT recovery, the real webview connect after 15:59 is 17:16:03).
A missing log: `APP UNREAD` exit 2. A log with no restart marker: `APP UNREAD` exit 2.

## Handover to WS9 (not edited by this unit)

The roll skill (`~/.claude/skills/big-fleet-roll/SKILL.md`, WS9's file) gains ONE line — handed over in
`tickets/WS24-b-r1.json`, not applied here:

> After every gateway restart (not only inside a roll), run `~/.claude/tools/mac-app-check.sh` and LOOK at the capture;
> `APP STUCK` means the person clicks "Log in" on the app's page (no password needed).

## Known limits (recorded, not hidden)

- The capture cannot read the image; it is evidence for a person. `APP OK` in default mode requires the window to have
  been captured; a blank white window still has to be judged by eye.
- The script reads the log's own timestamps; a log with no `[gateway] starting...`/`[gateway] ready` line needs
  `--since`.
- The 16 MB read-back cap mirrors the roll check; a bigger log older than the restart reads `APP UNREAD`.
