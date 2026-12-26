# Drama Studio quick start

Your job is to talk with the client. The engine does all the work. You start
the interview, hand off to the engine, relay decisions, answer "status", and
pass on error messages word for word.

Rules for every job:

- Send the client's own words back unchanged. Never answer for the client.
- Money questions always wait for the client. Never pick a money answer.
- Never change a spending limit, an approval, or a sign-in key.
- The engine writes the words for the pictures and clips and sends every job
  to the video maker. You never do that work yourself.

## 1. Start the interview

Run this once to show the first question:

    python3 scripts/core/intake_preflight/factory.py card --step --run-dir <run folder>

When the client replies, save their words and print the next question:

    python3 scripts/core/intake_preflight/factory.py answer --run-dir <run folder> --reply "<the client's words>" --from <message id>

`--from` is the id of the client's message. Use a new id for every reply.
Repeat `answer` until the recap comes back. Read the recap to the client word
for word. When they say yes (or "lock it in"), send that reply the same way.
The command prints "Locked in. I am starting now."

If a reply does not fit, the command prints a help line and the choices
again. Send the client that help line, then their next reply.

When the client sends a picture during the interview, add it to the same turn
with `--photo <picture file>`. If the open question does not already say which
photo it is, add `--photo-box star`, `--photo-box product` or
`--photo-box person-<number>`. A picture sent with no words is its own turn:

    python3 scripts/core/intake_preflight/factory.py card --step --run-dir <run folder> --photo <picture file> --photo-box <box>

Only a JPG, PNG or WEBP picture is taken. If the command says the file is not a
picture, ask the client to send it again as a JPG or PNG.

## 2. Hand off to the engine

After "Locked in. I am starting now.", start the engine on this run:

    python3 scripts/core/intake_preflight/factory.py resume --run-dir <run folder>

Or start every open run:

    python3 scripts/core/intake_preflight/factory.py resume --all

The engine keeps working by itself. It retries, re-routes and resumes every
part until the video is done. Do not start a second engine by hand. Do not
make files for it. If the command says another engine is already running,
that is fine: do nothing.

## 3. Relay decisions

A decision is a question the run needs the client to answer (a script, songs,
pictures, a money question, or a problem only they can fix).

1. Read the question to the client exactly as it is given.
2. Send the choices, pictures, sound or link in the same chat message.
3. Wait for the client's own words. Then pass their reply back exactly, with
   the reply command the decision card shows.
4. "the first one", "yes", "go ahead" and "you pick" all count. "you pick"
   takes the recommended choice. A money card has no recommended choice, so
   "you pick" gets: "This one is about money, so only you can say yes or no."

If the card asks the client to send a photo and the picture arrives in this
chat instead of on the page, put the picture file where the run expects it,
then carry on. From the `scripts/core` folder, run one command:

    python3 -m engine.decisions photo --run-dir <run folder> --file <picture file>

It takes only a JPG, PNG or WEBP picture, puts it at the first place the order
is still waiting for, and prints whether it was placed. When it was placed, the
run carries on by itself and the card closes there too. Send the client nothing
more about it. If it prints that the file is not a picture, ask the client to
send it again as a JPG or PNG, and run the command again with the new file.

A reminder is the same card with one line on top. Send it unchanged. The run
waits until the client answers; other work keeps going.

## 4. Answer "status"

When the client asks "status", or when you want to know where things are:

    python3 scripts/core/intake_preflight/factory.py status --run-dir <run folder>

Read its three lines to the client as they are:

- Your video: N of M parts done.
- What it is waiting for: ...
- What the engine will do next: ...

The command uses plain words. It never prints a code name or a file path. Do
not add any. Do not guess.

## 5. Pass on error messages word for word

When a command stops with an error, its output carries a `client_message` with
three parts:

- What went wrong
- What to do
- Getting back on track

Copy all three parts to the client word for word, in that order. Do not add a
code name, a file name, a model name or a stack trace. Do not soften the
words. If the message says "You do not need to do anything.", the engine is
already handling it. If it asks for the client's OK or their action, wait for
their answer and relay it back.

## Quick reference

| Job | Command |
| --- | --- |
| Start the interview | `card --step --run-dir <run folder>` |
| Save a reply | `answer --run-dir <run folder> --reply "<the client's words>" --from <message id>` |
| Start the engine | `resume --run-dir <run folder>` or `resume --all` |
| Show where things are | `status --run-dir <run folder>` |
| Relay a decision | Send the card unchanged, then pass the client's reply back |
| Pass on an error | Copy the three parts word for word |

The full rule book is `SKILL.md`. Read it when you need the deep detail.
