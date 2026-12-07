#!/usr/bin/env python3
"""tests/rescue/RRX-ESC/test_escalate_wording.py   (unit RR-E15b)

The one command's words, and never a re-send storm (build document 7E.0, 7E.4).

Wording: the support team tells the owner itself, through this agent, so every
say_to_owner line is what the agent says ONLY IF THE OWNER ASKS. The enrolled and
not-enrolled cases read the same, because the mail slot is one path for
everybody. A setup problem names the one address and the one subject a person
can use.

The six answers of the live mail slot (7E.0 table) are pinned: they pass on main
and on this head, because they pin behavior that did not change. The two
no-storm lines pass on both as well. The wording lines FAIL on main and pass
here.

Offline. Loads the shipped 65-rescue-receiver/rr_escalate.py as a module, with a
temporary OpenClaw root, and never touches the network.
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SCRIPT = os.path.join(REPO, "65-rescue-receiver", "rr_escalate.py")
PASS = FAIL = 0

# The live slot's answers, copied from the 7E.0 table.
ACCEPTED = {"accepted": True, "status": "accepted", "ticketId": "RR-261206-003",
            "mode": "email", "boxEnrolled": False, "notificationCapped": False}


def load():
    env_root = tempfile.mkdtemp(prefix="rr-e15b-wording-")
    os.makedirs(os.path.join(env_root, "secrets"))
    os.environ["OC_CONFIG_ROOT"] = env_root
    spec = importlib.util.spec_from_file_location("rr_escalate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ok(name):
    global PASS
    PASS += 1
    print("  ok   " + name)


def bad(name, detail=""):
    global FAIL
    FAIL += 1
    print("  FAIL " + name + " " + str(detail)[:300])


def check(cond, name, detail=""):
    ok(name) if cond else bad(name, detail)


def main():
    mod = load()

    # ---- the six live answers (same on main and on this head) --------------
    check(mod.classify(200, ACCEPTED) == "accepted", "a1 accepted -> accepted")
    check(mod.classify(200, {"status": "duplicate_ignored"}) == "already_being_worked",
          "a2 duplicate_ignored -> already_being_worked")
    check(mod.classify_resolve(200, {"status": "resolution_recorded"}) == "resolved",
          "a3 resolution_recorded -> resolved")
    check(mod.classify(503, {"status": "mail_unavailable"}) == "queued_will_retry",
          "a4 mail_unavailable (503) -> queued_will_retry")
    check(mod.classify(403, {"status": "unauthorized"}) == "setup_problem",
          "a5 unauthorized (403) -> setup_problem")
    check(mod.classify(400, {"status": "invalid_payload"}) == "invalid_request",
          "a6 invalid_payload (400) -> invalid_request")

    # ---- no re-send storm --------------------------------------------------
    with tempfile.TemporaryDirectory() as storm:
        os.makedirs(os.path.join(storm, "secrets"))
        with open(os.path.join(storm, "secrets", ".env"), "w", encoding="utf-8") as fh:
            fh.write("RESCUE_RANGERS_WEBHOOK_SECRET=wording-test\n")
        real_post = mod.post

        def queued(rid, attempts):
            path = os.path.join(mod.state_dir(storm, "outbox"), rid + ".json")
            mod.atomic_json(path, {"body": {"request_id": rid}, "attempts": attempts,
                                   "reply_leg": "not_enrolled"})
            return path

        try:
            for answer, rid in (((403, {"status": "unauthorized"}), "req-refused"),
                                ((400, {"status": "invalid_payload"}), "req-bad")):
                mod.post = lambda _u, _s, _b, a=answer: a
                path = queued(rid, 0)
                mod.deliver(storm, path)
                check(not os.path.exists(path), "b1 a %d answer leaves the outbox at once" % answer[0])
                check(os.path.isfile(os.path.join(mod.state_dir(storm, "failed"), rid + ".json")),
                      "b2 a %d answer is in failed/, never re-sent" % answer[0])
            mod.post = lambda _u, _s, _b: (503, {"status": "mail_unavailable"})
            path = queued("req-retry", mod.MAX_ATTEMPTS - 2)
            mod.deliver(storm, path)
            check(os.path.isfile(path), "b3 a 503 answer at try 11 of 12 stays in the outbox")
            mod.deliver(storm, path)
            check(not os.path.exists(path), "b4 a 503 answer stops after 12 tries")
            check(os.path.isfile(os.path.join(mod.state_dir(storm, "failed"), "req-retry.json")),
                  "b5 the stopped entry is in failed/")
        finally:
            mod.post = real_post

    # ---- the owner's words (say ONLY when the owner asks) ------------------
    say = mod.SAY
    enrolled = say["accepted_enrolled"]
    check(enrolled.startswith("Our support team at BlackCEO has this."),
          "c1 accepted names the support team, not the agent", enrolled)
    check("{ticket}" in enrolled and "through me" in enrolled,
          "c2 accepted gives the reference and says the news arrives through the agent", enrolled)
    check(say["accepted_not_enrolled"] == enrolled,
          "c3 enrolled and not enrolled read the same: one path for everybody",
          say["accepted_not_enrolled"])
    check(say["already_being_worked"] == "Our support team at BlackCEO is already working on this. "
          "They will tell you here, through me, when it is fixed.", "c4 already_being_worked", say)
    check(say["queued_will_retry"] == "I could not reach our support team just now. The request is saved "
          "and will be sent again automatically.", "c5 queued_will_retry has no promise of a call back",
          say["queued_will_retry"])
    setup = say["setup_problem"]
    check("support@blackceo.com" in setup and "OpenClaw Repair Request" in setup,
          "c6 setup_problem names the address and the subject", setup)
    check("from the email address BlackCEO has on file for you" in setup,
          "c7 setup_problem names the address BlackCEO has on file", setup)
    check(mod.WAITING_SAY == "Our support team has this and is working on it. They will tell you here, "
          "through me, when it is fixed.", "c8 status waiting says the support team will tell them",
          mod.WAITING_SAY)
    for key in ("accepted_enrolled", "accepted_not_enrolled", "already_being_worked",
                "queued_will_retry", "setup_problem"):
        text = json.dumps(say[key])
        check("Rescue Rangers" not in text and "Telegram" not in text,
              "c9 %s names no group and no channel" % key, text)

    # ---- the address and the subject appear exactly once, byte for byte ----
    with open(SCRIPT, encoding="utf-8") as fh:
        src = fh.read()
    check(src.count("support@blackceo.com") == 1,
          "d1 support@blackceo.com appears exactly once", src.count("support@blackceo.com"))
    check(src.count("OpenClaw Repair Request") == 1,
          "d2 OpenClaw Repair Request appears exactly once", src.count("OpenClaw Repair Request"))
    check("record-outcome" not in src, "d3 no record-outcome: the desk never runs it")

    print("RESULT: %d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
