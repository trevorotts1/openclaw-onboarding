# U57: today's chat card, run on main

For the builders of U17 (the questions file) and U18 (the answer command).

Measured on 23 December 2026, Skill 75 v2.9.238, main at commit `d89fe0484`. The card ran in a throwaway copy with the network off, an empty home folder and no keys. No client, no credits, no product code changed.

| Round 1 bug | On main | In short |
| --- | --- | --- |
| 1. A reply needs hidden values | still there | Narrower than round 1 wrote. With a run folder, a plain reply is saved. It is not saved when the price reaches the card late, or when there is no run folder. |
| 2. "recommended" is refused | still there | Refused on 7 questions and on the recap. Two of the 7 are ordinary choice questions: AGNES and BUDGET. |
| 3. The count changes | still there | One order was told "of 10", "of 9", "of 10", "of 11", then "of 14". |

The order a client sees: PURPOSE is the 14th question in the file, but it is shown first, on the page and in a chat that has a run folder.

## How it was run

From `75-drama-song-ad-factory/`, in bash. These helpers only shorten the lines below. `card` makes one real call and prints the exit code, the card's own code, the question now open and the first line the client would read. `walk` opens a card and sends one reply per call.

```bash
card() {
  python3 scripts/core/intake_preflight/factory.py card --step --format session-json --run-dir "$@" $FLAGS > out.json
  local code=$?
  python3 -c 'import json, sys; d = json.load(open("out.json")); print("exit", sys.argv[1], "|", d["reason_code"], "|", d["question_id"], "|", d["message"].splitlines()[0])' $code
  return $code
}
walk() { local run=$1 reply; shift; card "$run"; for reply in "$@"; do card "$run" --reply "$reply"; done; }
field() { python3 -c 'import json, sys; print(json.load(open("out.json"))[sys.argv[1]])' "$1"; }
OFFER="Sweet Details Class https://example.com" WHO="Moms at home" CAST="Tasha, 40, a braider"
```

## Bug 1: a reply needs hidden values

Verdict: still there

**What works.** With `--run-dir`, a plain `--reply` is saved. No question ID, digest, source or message reference is needed.

```console
$ card b1
exit 0 | INTAKE_WAITING | purpose | Question 1 of 10 - PURPOSE
$ card b1 --reply 3
exit 0 | INTAKE_ANSWER_SAVED | offer | Question 2 of 9 - OFFER
```

**Where it fails, case 1: the price reaches the card while BUDGET is open.** The price depends on the length, so it is not known at the start. After the change, a number is refused until the agent also sends both `--question-id` and `--question-digest`. The other two flags do not help. The default text output prints neither value and gives no reason. The client only sees BUDGET again.

```console
$ walk b1 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | spend | Question 10 of 10 - BUDGET
$ card b1 --price 40
exit 2 | CARD_REVISION_CHANGED | spend | Question 10 of 10 - BUDGET
$ python3 scripts/core/intake_preflight/factory.py card --step --run-dir b1 --price 40 --reply 1; echo "exit $?"
Question 10 of 10 - BUDGET
This keeps you in control of the cost.

What's the most you want to spend on this video?
1. $40.00 - the estimated price for your video, including a 50% allowance for redoing shots (RECOMMENDED)
2. A different maximum - reply with a dollar amount, like $25

I recommend option 1 ($40.00) because it covers the whole price, with room to redo shots.
Reply with a number, or say "recommended".
exit 2
$ card b1 --price 40 --reply 1 --reply-source client --answer-source-ref message-12
exit 2 | QUESTION_IDENTITY_REQUIRED | spend | Question 10 of 10 - BUDGET
$ card b1 --price 40 --reply 1 --question-id spend --question-digest "$(field question_digest)"
exit 0 | INTAKE_ANSWER_SAVED | recap | Here is what you picked:
```

Leaving `--price` off the reply does the same, because BUDGET changes back. A typed amount is still taken:

```console
$ FLAGS="--price 40" walk b1x 3 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | spend | Question 10 of 10 - BUDGET
$ card b1x --reply 1
exit 2 | CARD_REVISION_CHANGED | spend | Question 10 of 10 - BUDGET
$ card b1x --reply 1
exit 2 | QUESTION_IDENTITY_REQUIRED | spend | Question 10 of 10 - BUDGET
$ card b1x --reply '$25'
exit 0 | INTAKE_ANSWER_SAVED | recap | Here is what you picked:
```

**Where it fails, case 2: no run folder.** The `drama-studio` skill in the 999 repository tells the agent to run plain `factory.py card --step`, "one question at a time". Without `--run-dir` the card has no memory. Unless every earlier reply is sent again too, a new reply is read as the answer to question 1. The exit code is 0, and the four hidden values are ignored.

```console
$ python3 scripts/core/intake_preflight/factory.py card --step --reply "$OFFER" > out.txt; echo "exit $?"; head -n 1 out.txt
exit 0
Question 2 of 10 - OFFER LINK
$ python3 scripts/core/intake_preflight/factory.py card --step --reply "$WHO" > out.txt; echo "exit $?"; head -n 1 out.txt
exit 0
Question 2 of 10 - OFFER LINK
$ python3 scripts/core/intake_preflight/factory.py card --step --reply "$WHO" --question-id audience --question-digest "$(field question_digest)" --reply-source client --answer-source-ref message-3 > out.txt; echo "exit $?"; head -n 1 out.txt
exit 0
Question 2 of 10 - OFFER LINK
```

Round 1 wrote that all four values are always needed and that the exit code is 0. Case 2 is the only place here where a new reply was lost with exit code 0. Round 1 did not record its commands, so case 2 is the likely cause, not a proven one. Nothing was fixed in between: every command in this report prints the same on v2.9.230, the copy round 1 tested.

**For U18.** The two refusals are `CARD_REVISION_CHANGED` and `QUESTION_IDENTITY_REQUIRED` in `intake_session.py`, lines 642 and 683. They stop a number from being matched to a menu the client did not see, and here that menu is money. So `factory.py answer` should show the changed question once, then take the reply without asking for values. It should refuse a call with no run folder.

## Bug 2: "recommended" is refused

Verdict: still there

Each question first gets "recommended". Where that is refused, it then gets a real answer.

```console
$ card b2; for real in 1 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 '$25'; do card b2 --reply recommended || card b2 --reply "$real"; done; card b2 --reply recommended
exit 0 | INTAKE_WAITING | purpose | Question 1 of 10 - PURPOSE
exit 0 | INTAKE_ANSWER_SAVED | offer | Question 2 of 9 - OFFER
exit 2 | INVALID_OPTION | offer | Sorry, I didn't catch that. Reply with the number or the name of one of these:
exit 0 | INTAKE_ANSWER_SAVED | audience | Question 3 of 9 - AUDIENCE
exit 2 | INVALID_OPTION | audience | Sorry, I didn't catch that. Reply with the number or the name of one of these:
exit 0 | INTAKE_ANSWER_SAVED | character | Question 4 of 9 - CHARACTER
exit 2 | INVALID_OPTION | character | Sorry, I didn't catch that. Reply with the number or the name of one of these:
exit 0 | INTAKE_ANSWER_SAVED | episode_length | Question 5 of 9 - EPISODE LENGTH
exit 0 | INTAKE_ANSWER_SAVED | music | Question 6 of 10 - MUSIC STYLE
exit 0 | INTAKE_ANSWER_SAVED | look | Question 7 of 10 - VIDEO STYLE
exit 0 | INTAKE_ANSWER_SAVED | agnes | Question 8 of 10 - AGNES
exit 2 | INVALID_OPTION | agnes | Sorry, I didn't catch that. Reply with the number or the name of one of these:
exit 0 | INTAKE_ANSWER_SAVED | checkpoints | Question 9 of 10 - CHECKPOINTS
exit 0 | INTAKE_ANSWER_SAVED | spend | Question 10 of 10 - BUDGET
exit 2 | INVALID_OPTION | spend | Sorry, I didn't catch that. Reply with the number or the name of one of these:
exit 0 | INTAKE_ANSWER_SAVED | recap | Here is what you picked:
exit 2 | INVALID_RECAP_REPLY | recap | Here is what you picked:
$ walk b2p 2 recommended | tail -n 1
exit 2 | INVALID_OPTION | permission | Sorry, I didn't catch that. Reply with the number or the name of one of these:
$ walk b2q 4 recommended | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | offer | Question 3 of 10 - OFFER
$ walk b2k 3 "Sweet Details Class" recommended | tail -n 1
exit 2 | INVALID_OPTION | link | Sorry, I didn't catch that. Reply with the number or the name of one of these:
$ walk b2m 3 "$OFFER" "$WHO" "$CAST" 1 4 recommended | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | look | Question 8 of 11 - VIDEO STYLE
$ walk b2c 3 "$OFFER" "$WHO" "$CAST" 1 1 1 1 4 recommended recommended recommended | tail -n 3
exit 0 | INTAKE_ANSWER_SAVED | song | Question 11 of 13 - SONG APPROVAL
exit 0 | INTAKE_ANSWER_SAVED | script | Question 12 of 13 - SCRIPT APPROVAL
exit 0 | INTAKE_ANSWER_SAVED | spend | Question 13 of 13 - BUDGET
```

| "recommended" | Questions |
| --- | --- |
| Saved | PURPOSE, WHERE, LENGTH or EPISODE LENGTH, MUSIC STYLE (short and full list), VIDEO STYLE, CHECKPOINTS, the three approval questions |
| Refused, a choice question | AGNES, BUDGET with no price, PERMISSION |
| Refused, a typed question | OFFER, OFFER LINK, AUDIENCE, CHARACTER |
| Refused | the recap |

The saved-character question was not tried. It only shows for a client who has saved characters.

BUDGET takes it once the card knows a price:

```console
$ FLAGS="--price 40" walk b2b 3 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 recommended | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | recap | Here is what you picked:
```

**For U17.** BUDGET needs a stored recommended answer. AGNES leaves the question list in the new design. PERMISSION is meant to have no recommended answer (R-INT-2).

**For U18.** The refusal does add a first line now, but on a typed question it points to a list that is not there:

```console
$ walk b2o 3 | tail -n 1
exit 0 | INTAKE_ANSWER_SAVED | offer | Question 2 of 9 - OFFER
$ python3 scripts/core/intake_preflight/factory.py card --step --run-dir b2o --reply recommended; echo "exit $?"
Sorry, I didn't catch that. Reply with the number or the name of one of these:

Question 2 of 9 - OFFER
The story, the song and the call to action are all built around this.

What are we promoting, and where should the video send people? Give the exact name, then paste the web address.
Reply with your own words.
exit 2
```

A refused reply at the recap adds nothing: the same recap prints again. And BUDGET with no price lists one choice, "1. A different maximum", then refuses "1":

```console
$ walk b2n 3 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 1 | tail -n 2
exit 0 | INTAKE_ANSWER_SAVED | spend | Question 10 of 10 - BUDGET
exit 2 | INVALID_OPTION | spend | Sorry, I didn't catch that. Reply with the number or the name of one of these:
```

## Bug 3: the count changes

Verdict: still there

```console
$ walk b3 3 "Sweet Details Class" https://example.com "$WHO" "$CAST" 1 1 1 1 4
exit 0 | INTAKE_WAITING | purpose | Question 1 of 10 - PURPOSE
exit 0 | INTAKE_ANSWER_SAVED | offer | Question 2 of 9 - OFFER
exit 0 | INTAKE_ANSWER_SAVED | link | Question 3 of 10 - OFFER LINK
exit 0 | INTAKE_ANSWER_SAVED | audience | Question 4 of 10 - AUDIENCE
exit 0 | INTAKE_ANSWER_SAVED | character | Question 5 of 10 - CHARACTER
exit 0 | INTAKE_ANSWER_SAVED | length | Question 6 of 10 - LENGTH
exit 0 | INTAKE_ANSWER_SAVED | music | Question 7 of 11 - MUSIC STYLE
exit 0 | INTAKE_ANSWER_SAVED | look | Question 8 of 11 - VIDEO STYLE
exit 0 | INTAKE_ANSWER_SAVED | agnes | Question 9 of 11 - AGNES
exit 0 | INTAKE_ANSWER_SAVED | checkpoints | Question 10 of 11 - CHECKPOINTS
exit 0 | INTAKE_ANSWER_SAVED | storyboard | Question 11 of 14 - STORYBOARD APPROVAL
```

The total goes down once and changes four times. R-INT-4 allows no drop and two changes.

- PURPOSE says "of 10" because OFFER LINK is counted. It is dropped after PURPOSE, and comes back if the offer reply has no web address.
- AGNES is added after LENGTH, because it is only asked for 5 minutes or less.
- CHECKPOINTS choice 4 adds three approval questions.

The intro gives one more number, 9, just before "Question 1 of 10":

```console
$ python3 scripts/core/intake_preflight/factory.py card --step --run-dir b3i --run-state-file b3i/run-state.json | sed -n 3p
I'll ask about 9 short questions, and we handle the rest:
$ python3 scripts/core/intake_preflight/factory.py card --step --run-dir b3i --run-state-file b3i/run-state.json | head -n 1
Question 1 of 10 - PURPOSE
```

## The order questions really show in

**In the file:**

```console
$ python3 scripts/core/choice_card/intake_card/intake_card.py --format studio-json > studio.json; python3 -c 'import json; d = json.load(open("studio.json")); print(d["question_count"], *[q["id"] for q in d["questions"]])'
18 offer link audience character models length music look checkpoints spend model shape photos purpose episode_length permission where agnes
```

**In the chat,** one walk for each PURPOSE, always with a web address in the offer:

```console
$ walk p1 1 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 '$25' | cut -d '|' -f 3 | xargs
purpose offer audience character episode_length music look agnes checkpoints spend recap
$ walk p2 2 1 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 '$25' | cut -d '|' -f 3 | xargs
purpose permission offer audience character length music look agnes checkpoints spend recap
$ walk p3 3 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 '$25' | cut -d '|' -f 3 | xargs
purpose offer audience character length music look agnes checkpoints spend recap
$ walk p4 4 1 "$OFFER" "$WHO" "$CAST" 1 1 1 1 1 '$25' | cut -d '|' -f 3 | xargs
purpose where offer audience character length music look agnes checkpoints spend recap
```

OFFER LINK is asked right after OFFER, only when the offer reply has no web address (Bug 3 shows it).

Four questions in the file are not asked in the chat: `models`, `model`, `shape` and `photos`. They are filled in and shown on the recap:

```console
$ python3 scripts/core/intake_preflight/factory.py card --step --run-dir p3 | tail -n 6
12. AI setup: MiMo 2.6 Pro builds, GLM 5.3 checks (default - reply 12 to change)
13. Video model: MiniMax H3 - about $4.14 (default - reply 13 to change)
14. Shape: Vertical (default - reply 14 to change)
15. Photos: none yet - send them any time (default - reply 15 to change)

Reply "yes" to start, or the number of a line to change it.
```

Without a run folder the card starts at OFFER and has no PURPOSE question:

```console
$ python3 scripts/core/intake_preflight/factory.py card --step | head -n 1
Question 1 of 10 - OFFER
```

**On the mini app page.** The page saves a choice as its number and its words ("1. Grow my business"), but its "shows when" rules compare that with the number alone. So after PURPOSE is answered, the questions that depend on it are hidden. This script asks the shipped page code which screens are on, first for a bare number, then for what the page saves:

```bash
cat > page-order.mjs <<'JS'
import { readFileSync } from "node:fs";
import { answerReply, visibleScreens } from "./mini-app/ui/studio.js";
const all = JSON.parse(readFileSync("mini-app/ui/questions.json", "utf8")).questions;
const purpose = all.find((q) => q.id === "purpose");
for (const n of ["1", "2", "3", "4"])
  for (const reply of [n, answerReply(purpose, n, "")])
    console.log(JSON.stringify(reply), "=>", ...visibleScreens(all, [reply]).map((q) => q.id));
JS
```

```console
$ node page-order.mjs
"1" => purpose offer link audience character models episode_length shape music look checkpoints spend model photos
"1. Grow my business" => purpose offer link audience character models music look checkpoints spend model photos
"2" => purpose permission offer link audience character models length shape music look checkpoints spend model photos
"2. Tell a client's success story" => purpose offer link audience character models music look checkpoints spend model photos
"3" => purpose offer link audience character models length shape music look checkpoints spend model photos
"3. Teach a lesson" => purpose offer link audience character models music look checkpoints spend model photos
"4" => purpose where offer link audience character models length music look checkpoints spend model photos
"4. A video for social media" => purpose offer link audience character models music look checkpoints spend model photos
```

The second line of each pair is what a client gets: 12 screens, and never LENGTH, EPISODE LENGTH, PERMISSION, WHERE, SHAPE or AGNES. Tapping through the shipped page with a fake document and a fake service gave the same 12 screens for all four purposes. The rule is in `mini-app/ui/studio.js`, lines 188 to 190; the saved form is made in `answerReply`, line 522. `checks/plain-questions-check.mjs` sends bare numbers, so it does not see this. A live browser was not opened, and what the studio computer does with such an order was not checked.

## Also seen, for U17

The committed `mini-app/ui/questions.json` is not today's export. It lacks one look the chat offers, and its spending limit is out of date. No GitHub check runs `questions-drift.mjs`.

```console
$ python3 -c 'import json; a, b = (json.load(open(f))["questions"] for f in ("studio.json", "mini-app/ui/questions.json")); print("export:   ", [o["text"] for o in a[7]["options"]], a[9]["options"][0]["text"]); print("committed:", [o["text"] for o in b[7]["options"]], b[9]["options"][0]["text"])'
export:    ['Lifelike 3D', '2D Hand-Painted', 'Sketch to Life (Hybrid)', 'Canvas to Life', 'Canvas to 3D', 'Stylized 3D'] Use the recommended limit - about $4.14
committed: ['Lifelike 3D', '2D Hand-Painted', 'Sketch to Life (Hybrid)', 'Canvas to Life', 'Canvas to 3D'] Use the recommended limit - about $4.02
```
