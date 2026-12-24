# The lane contract

A run is cut into small **units**. One unit makes one file. A **lane** is all the units of one deliverable. You write the units. The runner starts them, writes the ledger, sets how many run at once, and tries again when one fails.

The code for this page is `unit_api.py`, beside it. Put the `scripts` folder on the Python path and import `runner.unit_api`.

## A whole lane

```python
from runner.unit_api import Unit

AFTER = ("plan/outline",)

def write_copy(given):
    outline = given.inputs["plan/outline"].read_text()
    answer = given.writer.write("You write one slide.", outline)
    return given.save(answer.text)

def units(run_dir, asked):
    return [Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", write_copy, needs=("plan/outline",))]
```

A lane is one file in `lanes/` (`bundle.py` and `deliver.py` sit one folder up and follow the same rules). The runner looks for two things in it:

- `AFTER`: names of units that must be `done` before the runner asks you for yours. Leave it out to be asked at the start.
- `units(run_dir, asked)`: gives back your list. `asked` holds the lanes this run builds. Make units only for those. Give the same list every time for the same plan, because the runner asks again after a restart.

## Declare a unit

| Field | Must you set it | What it is |
|---|---|---|
| `name` | yes | `step/piece`, small letters. Slides have three digits: `picture/slide-014`. One name is one unit for the whole run. |
| `lane` | yes | One name from the lane list below. |
| `kind` | yes | One name from the kind table below. |
| `makes` | yes | The one file it makes, in one of these folders of the run folder: `plan`, `copy`, `prompts`, `renders`, `checks`, `speech`, `audio`, `clips`, `pages`, `extras`, `delivery`. |
| `work` | yes | Your function. It takes `given` and returns `Done` or `Failed`. |
| `needs` | no | A tuple of unit names that must be `done` first. Your unit starts the moment they are. |
| `heavy` | no | "I am a heavy job." See below. |
| `at_once` | no | A function that returns how many units of this step may run together right now. Use it only when your service or the computer has a limit of its own. Read the number, never type it. |

Lanes: `plan`, `deck`, `speech`, `video`, `sales_page`, `checkout_page`, `vsl_page`, `workbook`, `infographic`, `emails`, `motion`, `bundle`. The thank-you page belongs to `checkout_page`. Look samples belong to `plan`.

The kind tells the runner which limit holds the unit back, how long it may be silent, and if it costs money.

| Kind | Use it for | `given.writer` is | Costs money |
|---|---|---|---|
| `bulk` | one small piece of writing | the bulk writer | yes |
| `strong` | planning, smoothing | the strong writer | yes |
| `check` | judging what another unit made | a model from a different family than the one that wrote your `needs` | yes |
| `picture` | one picture, in any lane | `None` | yes |
| `voice` | one voice file | `None` | yes |
| `page_install` | putting one page in as a draft | `None` | no |
| `local` | work on this computer only | `None` | no |

## What you are handed

| On `given` | What it is |
|---|---|
| `unit` | The unit you declared. |
| `run_dir` | The run folder. Read the plan and the rules from its `plan` folder, never from the repo: that copy does not change during a run. `RUN.json` says what was asked for. |
| `inputs` | Unit name to file path, one for each name in `needs`. |
| `writer` | The writer client. Call `write(shared, own, pictures=())`. `shared` is the text that is the same for every unit, `own` is this unit's part, `pictures` are files to look at. The answer has `.text`. You never pick a writer model. If it cannot answer it raises: let that go up. |
| `send(event, **fields)` | Writes one ledger line and comes back when the line is on disk. If it raises, do not make the paid call. |
| `save(data, credits, dollars)` | Puts words, bytes or a finished `new_part()` file in place as your file, by rename, and gives you `Done`. |
| `new_part()` | A temporary path for a program that writes its own file. Hand it to `save`. |
| `new_tag()` | A fresh tag for one paid start. |
| `run_program(argv)` | Runs a program and waits. You get `returncode`, `stdout` and `stderr`. |
| `alive()` | "I am still working." Call it in long work that sends no line and streams no words. Asking a service "is it done yet?" is not a reason to call it. |
| `overdue()` | True when the job you started has been silent too long and was not started again yet. Start it once more, send `resent`, and ask about both. |
| `rung` | 1: first try and plain repeats. 2: repair your input using `last_reason`. 3: you hold the next writer; a picture unit uses the other picture model. 4: you hold the strong writer. Only writing units see 2 and 4. |
| `last_reason` | Why the last try failed, or why a check sent you back. Empty the first time. |
| `task_ids` | Ids of paid jobs you started that may still answer. If there are any, ask about them. Do not start a new one. Empty again after `done`, `failed` or `rung_up`. |
| `open_tag` | The tag of a start that was written down and never answered. The runner died, or the call went silent. |
| `answer` | The decision, once the person has answered it. Its fields are under "What the Command Center card reads". |
| `write_line` | The ledger queue behind `send`. Use `send`, never this. |

When a unit is silent too long the runner gives up on that try, writes `lost` and starts a new one. In the old try `send`, `save` and `alive` then raise. Let that go up.

## What you give back

`Done`, from `given.save(...)`. The file must be there and not empty, or the try counts as failed. Add `credits` or `dollars` for what your own calls cost. The writer client counts its own.

Or `Failed("the plain reason")`. A person reads the reason: plain words, no codes, no paths. An error you do not catch also counts as failed.

| Field of `Failed` | What it does |
|---|---|
| `reason` | On its own, it sends the unit to its next try or rung. After the last rung the runner asks the person. |
| `detail` | Codes and errors, for the log only. Never a key. |
| `tag` | The tag of a start the service clearly refused, so nothing was paid. Leave it out when you are not sure. |
| `hold` | The name of a service that is down or says slow down, such as `kie`. No rung is used. The unit goes to the front of the line, and the runner writes `provider_slow_down` with your `tag`, not `failed`. |
| `wait_seconds` | How long the service asked you to wait. The runner waits that long first. |
| `redo` | For a check: the name in `needs` that must be made again. That unit gets your reason and its next try. Then you run again. If the person keeps it as it is, you run with that `answer`: write your file and pass. |
| `ask` | Only the person can fix it. The id of the decision to open, such as `credits_out`. The unit is `asking`. After the answer you run again. |
| `best` | The best try so far, a file in the run folder. If the person says "use this one", the runner puts it in place and the unit is `done`. |
| `credits` | What this try cost in picture credits. |
| `dollars` | What this try cost in dollars. |

Deep inside a lane you may `raise UnitFailed(Failed(...))`. It means the same.

## Events

This is a ledger line. The runner adds the time. `send` adds the lane, the unit and the rung. You give only the fields in the table.

```json
{"t": "2026-12-22T21:15:04-05:00", "lane": "deck", "unit": "picture/slide-014", "event": "submitted", "rung": 1, "tag": "9f2c", "task_id": "abc"}
```

These are all the events a unit may send:

| Event | When | Must carry | May carry |
|---|---|---|---|
| `submitting` | Before every paid call you make yourself. | `tag` | `model` |
| `submitted` | The moment the task id comes back, before anything else. | `tag`, `task_id` | `model` |
| `resent` | In place of `submitted`, when `overdue()` made you start again. | `tag`, `task_id` | `model` |
| `found_by_tag` | You looked up `open_tag` and found the job. Ask about it. | `tag`, `task_id` | |
| `possible_double_pay` | `open_tag` cannot be looked up, so you start the job once more. | `tag` | |
| `provider_slow_down` | The service said slow down and you wait inside `work`. | `provider` | `wait_seconds`, `tag` |
| `thinking_used_all_room` | Never by you. The writer client sends it for your unit. | `level` | |

The writer client sends `submitting` for its own calls. A tag stays open until a later line of the same unit carries it, or the unit is `done`.

The runner and the decision module write the rest: `ready`, `started`, `done` (with `file`, `credits`, `dollars`), `failed` (with `reason`, `tag`, `redo`, `credits`, `dollars`), `lost`, `rung_up`, `width_changed`, `computer_busy`, `decision_opened`, `decision_answered`, `picked_for_you`, `reminder_sent`, `runner_restarted`, `skipped_done`.

A unit is always in one of five states: `waiting`, `ready`, `started`, `done`, `asking`. There is no failed state. A failed try is an event, and the unit goes back to `ready`.

## Pay once

Every unit that starts a paid job itself does it like this. `kie` stands for your picture or voice service. Before a KIE start, take a turn from the one shared KIE counter.

```python
from runner.unit_api import Failed, UnitFailed

def start(given, event):
    tag = given.new_tag()
    given.send("submitting", tag=tag)
    reply = kie.start(tag)
    if reply.refused:
        raise UnitFailed(Failed(reply.reason, tag=tag, hold=reply.slow_down))
    given.send(event, tag=tag, task_id=reply.task_id)
    return reply.task_id

def make_picture(given):
    ids = list(given.task_ids)
    if not ids:
        if given.open_tag:
            given.send("possible_double_pay", tag=given.open_tag)
        ids.append(start(given, "submitted"))
    while True:
        for task_id in ids:
            picture = kie.look(task_id)
            if picture:
                return given.save(picture)
        if given.overdue():
            ids.append(start(given, "resent"))
        kie.wait()
```

## I am a heavy job

Video clips, building the PowerPoint and helper agents use a lot of this computer. Set `heavy` to a short name for the kind of job, such as `heavy="clip"`. Units with the same name are measured together. Start the program with `given.run_program(...)` and nothing else, so the runner can measure it, pause it and start it over.

## Rules for every unit

1. `work` runs in its own thread, with hundreds of others. Change no globals. Start no threads. Set no width.
2. It may run again at any time. The same unit always makes the same file.
3. Never wait for another unit inside `work`. Name it in `needs`.
4. Never write `RUN.json`, `RESUME.md`, `ledger.jsonl`, `units.json` or `decisions.jsonl`. Never write outside the run folder. Only `deliver.py` copies finished files out of it.
5. When a rule in the run's `rules.json` fails: `repair` means `Failed(reason)`, `ask` means `Failed(reason, ask="unit_fix")`.
6. Type no model id, limit or price. Put no key or client name in anything you send, save or give back. Put no computer path in a reason or a ledger line.
7. Publishing a page needs the person's own yes. In `given.answer` that is `state` `answered`. When it is `picked_for_you`, the timer answered, and that is never a yes to publish or to spend more.

## Names other lanes count on

Use these names exactly. Need the check as well as the thing it checks, so nobody builds on work that did not pass. You may add steps of your own.

| Unit | Lane | File | Bar |
|---|---|---|---|
| `plan/outline` | `plan` | `plan/outline.json` | |
| `plan/offer` | `plan` | `plan/offer.json` | |
| `copy/slide-014` | `deck` | `copy/slide-014.json` | Copy |
| `copy_check/slide-014` | `deck` | `checks/copy-slide-014.json` | |
| `prompt/slide-014` | `deck` | `prompts/slide-014.txt` | Prompts |
| `picture/slide-014` | `deck` | `renders/slide-014.png` | Pictures |
| `picture_check/slide-014` | `deck` | `checks/picture-slide-014.json` | |
| `powerpoint/deck` | `deck` | `delivery/deck.pptx` | |
| `pdf/deck` | `deck` | `delivery/deck.pdf` | |
| `script/slide-014` | `speech` | `speech/slide-014.txt` | Speech |
| `voice/slide-014` | `speech` | `audio/slide-014.mp3` | |
| `clip/slide-014` | `video` | `clips/slide-014.mp4` | Video |
| `page/sales` | `sales_page` | `pages/sales.html` | |
| `page/checkout` | `checkout_page` | `pages/checkout.html` | |
| `page/vsl` | `vsl_page` | `pages/vsl.html` | |
| `install/sales`, and the same for `checkout` and `vsl` | as above | `pages/sales-install.json` | Pages |
| `workbook/page-003` | `workbook` | `extras/workbook-page-003.png` | Workbook |
| `infographic/main` | `infographic` | `extras/infographic.png` | Infographic |
| `email/email-001` | `emails` | `extras/email-001.json` | Emails |
| `motion/slide-014` | `motion` | `extras/motion-slide-014.mp4` | Moving graphics |
| `receipt/deck`, and one for each other lane asked for | `bundle` | `delivery/deck-receipt.json` | |

## What the Command Center card reads

The card, the progress page and the terminal line read the run folder and show the same numbers. They never write to it.

**`RUN.json`** has `run`, `title` and `state`. The state is `asking`, `working`, `working_and_waiting_on_you`, `done` or `stopped_by_you`.

**`units.json`** has every unit as it is now. `file` is `null` until the file is made:

```json
{"run": "run-1", "units": {
  "copy/slide-001": {"lane": "deck", "state": "done", "file": "copy/slide-001.json"},
  "copy/slide-002": {"lane": "deck", "state": "done", "file": "copy/slide-002.json"},
  "picture/slide-001": {"lane": "deck", "state": "done", "file": "renders/slide-001.png"},
  "picture/slide-002": {"lane": "deck", "state": "asking", "file": null}}}
```

To draw the bars, take the first part of each name and find its bar in the table above. The total is every unit of that bar. The done number is those whose state is `done`. Keep the order of the table. Leave out a bar with no units. The four units here give `Copy 2/2` and `Pictures 1/2`. In Python this is `unit_api.bars(units)`.

**`decisions.jsonl`** gets one line each time a question is opened or answered. The last line for the same `id` and `unit` counts. Show it while its `state` is `open`. A line has `id`, `unit`, `run`, `state`, `opened_at`, `question`, `choices` (each with `key`, `label` and maybe `image` and `recommended`), `recommended`, `auto_pick_after_seconds`, `person_only`, `allow_typed_answer`, `blocks`, `answer`, `answered_at`, `answered_by` and `answered_from`.

**`delivery/deck-receipt.json`**, one for each finished lane, links the files. `to` is `chat`, `media_library`, `downloads` or `link`.

```json
{"lane": "deck", "files": [{"what": "PowerPoint", "file": "delivery/deck.pptx", "bytes": 48211}],
 "sent": [{"to": "chat", "t": "2026-12-22T22:01:09-05:00", "id": "msg-1"}],
 "notes": ["Slide 14 was picked for you."]}
```

## Changing this page

Once it is accepted, the only change allowed is one more optional field. The owner says yes first, and one worker makes the change.

1. Add the field last, with a default that means "as before". For an event, add it to "May carry".
2. Add its row to the table here.
3. Never rename, remove or move a field, a name or an event. Never change what one means.
4. A reader skips a field it does not know.
