#!/usr/bin/env python3
# tests/unit/rescue-desk-wording-e15f.test.py
#
# RR-E15f — the Rescue Rangers department sheets and the instruction text of
# Skills 60 and 61 describe the support desk that is actually live (7E.6):
#
#   1. Tickets arrive by email in support@blackceo.com through the mail slot;
#      the desk numbers them, coaches the client's agent over a remote login,
#      checks at 15/30/45/60 minutes and takes over after an hour.
#   2. The owner is told only through the client's own agent (a notice the
#      agent posts word for word in the owner's normal chat).
#   3. No sheet names a Telegram group as the way an answer arrives, and no
#      sheet outside a frozen SOP drill names a 2-minute pick-up poll or the
#      old n8n coaching queue.
#   4. A repeat of the same problem from the same box folds into its open
#      ticket (duplicate_ignored), including machine-filed alerts.
#
# The `### SOP ...` drill sections are hash-pinned by the repo's own SOP
# baseline (sop_zero_loss.py refuses a changed section body), so the prose
# checks skip those bodies; the SOP-CHANGES fragment records this unit's file
# bytes and the SOP-LINE-EXCEPTIONS record carries each reworded line.
#
# Fails before the change (the sheets still describe the pull poller and the
# group answer), passes after. Hermetic: file reads only.
#
# Run: python3 tests/unit/rescue-desk-wording-e15f.test.py
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
RR = os.path.join(REPO, "23-ai-workforce-blueprint", "templates", "role-library", "rescue-rangers")

SHEETS = [
    "director-of-rescue-rangers.md",
    "diagnostician--rescue-rangers.md",
    "ticket-clerk--rescue-rangers.md",
    "structured-fix-operator--rescue-rangers.md",
    "qc-postmortem-specialist--rescue-rangers.md",
    "how-to-use-this-department.md",
    "TOOLS.md",
    "RELAY-BRAIN-PATCH.md",
    "contract/PUBLIC-CLIENT-CONTRACT.md",
    "contract/IDENTITY-ADMISSION-CONTRACT.md",
    "contract/HEARTBEAT-TRUTH-CONTRACT.md",
]

PASS = 0
FAIL = 0


def ok(name):
    global PASS
    PASS += 1
    print("  ok " + name)


def fail(name, detail=""):
    global FAIL
    FAIL += 1
    print("  FAIL " + name + (("\n       " + detail) if detail else ""))


def check(cond, name, detail=""):
    if cond:
        ok(name)
    else:
        fail(name, detail)


def read(rel):
    path = os.path.join(RR, rel)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def outside_sop(body):
    """Drop every '### SOP ...' section body (hash-pinned by the SOP baseline)."""
    out, skip = [], False
    for line in body.splitlines():
        if line.startswith("### SOP"):
            skip = True
            continue
        if skip and re.match(r"^#{1,3} ", line):
            skip = False
        if not skip:
            out.append(line)
    return "\n".join(out)


print("== RR-E15f: the instruction sheets exist ==")
texts = {}
for sheet in SHEETS:
    body = read(sheet)
    check(body is not None, sheet + " exists in the department")
    if body is not None:
        texts[sheet] = body

if FAIL:
    print("pass=%d fail=%d" % (PASS, FAIL))
    sys.exit(1)

print("== RR-E15f: the department describes the live desk ==")
how = texts["how-to-use-this-department.md"]
check("support@blackceo.com" in how, "the how-to says tickets arrive in support@blackceo.com")
check("mail slot" in how, "the how-to names the mail slot that turns a ticket into one email")
check(re.search(r"15, ?30, ?45 and 60\s+minutes", how) is not None,
      "the how-to names the 15/30/45/60 minute checks")
check("takes over after an hour" in how, "the how-to says the desk takes over after an hour")
check("duplicate_ignored" in how, "the how-to names duplicate_ignored (a repeat folds into the open ticket)")
check("word for word" in how, "the how-to says the client's agent posts the notice word for word")

dir_text = texts["director-of-rescue-rangers.md"]
check("support@blackceo.com" in dir_text, "the director sheet knows the support address")
check("duplicate_ignored" in dir_text, "the director sheet folds a repeat into the open ticket")

tools = texts["TOOLS.md"]
check("support@blackceo.com" in tools, "TOOLS.md names the support address as the intake")
check("mail slot" in tools, "TOOLS.md names the mail slot")

pub = texts["contract/PUBLIC-CLIENT-CONTRACT.md"]
check("support@blackceo.com" in pub, "the public client contract names the support address")

print("== RR-E15f: no Telegram group as the way an answer arrives ==")
for sheet, body in texts.items():
    hits = [ln for ln in outside_sop(body).splitlines()
            if re.search(r"telegram", ln, re.I)
            and re.search(r"answer|reply|arrive|outcome|rescue group|rescue-rangers group", ln, re.I)]
    check(not hits, sheet + " names no Telegram group as the answer path",
          "; ".join(h.strip()[:110] for h in hits[:2]))

print("== RR-E15f: no 2-minute pick-up poll, no old n8n coaching queue ==")
for sheet, body in texts.items():
    prose = outside_sop(body)
    check(not re.search(r"2-minute poll|2 minute poll|pull poller", prose, re.I),
          sheet + " names no 2-minute pick-up poll")
    check(not re.search(r"RR-02 coach / RR-03|RR-02-coach|RR-03-direct", prose, re.I),
          sheet + " names no n8n coaching queue")

print("== RR-E15f: Skills 60 and 61 instruction text ==")
s60_path = os.path.join(REPO, "60-zhc-early-warning-system", "HOW-TO-USE.md")
s61_path = os.path.join(REPO, "61-loop-protection-system", "HOW-TO-USE.md")
s60 = open(s60_path, encoding="utf-8").read() if os.path.isfile(s60_path) else ""
s61 = open(s61_path, encoding="utf-8").read() if os.path.isfile(s61_path) else ""
check(bool(s60), "Skill 60 HOW-TO-USE.md is readable")
check(bool(s61), "Skill 61 HOW-TO-USE.md is readable")
check("support@blackceo.com" in s60, "Skill 60 text says a P1 reaches the support desk")
check("support@blackceo.com" in s61, "Skill 61 text says an unresolved finding reaches the support desk")
check(not re.search(r"Rescue Rangers group message", s60, re.I),
      "Skill 60 does not call the group message the escalation")

print("pass=%d fail=%d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
