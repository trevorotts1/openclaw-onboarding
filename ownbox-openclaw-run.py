#!/usr/bin/env python3
"""The same made-up client as ownbox-run.py, through the OpenClaw side of Ultimate Funnel AI: offer, audiences, page plan,
and one page in two versions, each as a DRAFT in the Convert & Flow account named Made-up Sandbox.

  python3 ownbox-openclaw-run.py                       start, or go on where it stopped
  python3 ownbox-openclaw-run.py --yes-message <ref>   go on with the owner's own message: telegram:<chat>:<message> or webchat:<session>:<message>
  python3 ownbox-openclaw-run.py --check               this script's own small test; it starts no engine and calls nobody

It stops at each question for the owner and exits 10. It never writes a yes: it hands over the reference of the owner's real
message, and Command Center reads that message itself. A yes given in Command Center needs no reference; just run it again.
It never publishes and starts no split test. Exit 0 done, 1 stopped with a reason, 10 waiting for the owner.
"""
import argparse, fcntl, importlib.util, json, os, re, shlex, subprocess, sys, tempfile, time, urllib.error
from pathlib import Path

sys.dont_write_bytecode = True  # nothing is left behind in the installed skills
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ownbox_run", HERE / "ownbox-run.py")
base = importlib.util.module_from_spec(spec)  # the claude-nine run: its made-up client, its pictures and its account check
spec.loader.exec_module(base)

LOCATION, NAME, KEY, CLIENT, OFFER, HOST = base.LOCATION, base.NAME, base.KEY, base.CLIENT, base.OFFER, base.HOST
ROOT = Path(os.environ.get("OPENCLAW_ROOT") or Path.home() / ".openclaw")
base.SKILLS = SKILLS = ROOT / "skills"
FROM = ROOT / "from-main.txt"  # new-engine.sh: each engine has records of its own, so a run never goes on with another engine's answers
# a page plan that was cut off half way needs a new run id
base.RUN = RUN = os.environ.get("OWNBOX_RUN") or "ownbox-" + (FROM.read_text()[:8] if FROM.is_file() else "1")
ENGINE = SKILLS / "86-ultimate-funnel-ai"
APPROVAL = SKILLS / "shared-utils/owner_approval/owner_approval.py"
DATA = Path(os.environ.get("OWNBOX_DATA") or HERE / "run-data-openclaw") / RUN
FUNNEL = "OWNBOX test - do not publish"
# The engine fills a name it is not given from openclaw.json, where these hold other accounts. Given empty, it does not.
NOT_OURS = ("PODCAST_ENGINE_GHL_PIT", "GHL_API_KEY", "GHL_LOCATION_PIT", "GOHIGHLEVEL_LOCATION_PIT", "GHL_LOCATION_ID")
WAITING = 10


def box_setting(name):
    return next((found for file in ("secrets/.env", ".env") if (found := base.one_setting(name, ROOT / file))), "")


def environment(key):
    """ownbox-run.py's clean settings, and Command Center's own address and pass: without them no yes can be asked for."""
    clean = {name: value for name, value in base.environment(key).items() if name != "UFA_OWNER_DATA_DIR"}
    clean["PATH"] = f"{HERE / 'openclaw-direct'}:{clean['PATH']}"  # OpenClaw's page workers: DeepSeek straight, for this run only
    if os.environ.get("OPENCLAW_ROOT"):
        clean["OPENCLAW_ROOT"] = os.environ["OPENCLAW_ROOT"]
    return {**clean, **dict.fromkeys(NOT_OURS, ""), **{name: box_setting(name) for name in ("MISSION_CONTROL_URL", "MC_API_TOKEN")}}


def browser_here(said):
    """True when the windowless browser that Playwright's own answer names is on this Mac, whole."""
    places = re.findall(r"Install location:\s*(\S.*chromium_headless_shell-\d+)", said)
    return bool(places) and all(Path(place, "INSTALLATION_COMPLETE").is_file() for place in places)


def still_running(path):
    """The started command holds a lock on its own answer file until it ends, also when this script was closed meanwhile."""
    with open(path, "rb") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def start(argv, answer, *, env=None, folder=None):
    with open(answer, "wb") as out, open(f"{answer}.err", "wb") as err:
        fcntl.flock(out, fcntl.LOCK_EX)
        subprocess.Popen(argv, env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)


def answer_in(path):
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict) and "state" in found:
            return found
    return None


class Run:
    def __init__(self, env, yes_message=None):
        self.env, self.yes_message, self.file = env, yes_message, DATA / "steps.json"
        book = json.loads(self.file.read_text()) if self.file.is_file() else {}
        self.done, self.asked, self.jobs, self.failed = (book.setdefault(name, {}) for name in ("done", "asked", "jobs", "failed"))
        self.book = book
        sys.path.insert(0, str(ENGINE))
        from ufa.adapters.access.host import OpenClawHost
        self.host = OpenClawHost(settings=env)
        self.folder = Path(self.host.run_folder(CLIENT, RUN))

    def save(self):
        fresh = self.file.with_suffix(".new")
        fresh.write_text(json.dumps(self.book, indent=1))
        fresh.replace(self.file)

    def skill6(self):
        from ufa.adapters.skill06.bridge import Skill6Bridge
        return Skill6Bridge(self.host)

    def kept(self, kind):
        from ufa.core.store import Store
        return Store(host=self.host, now=None).find(CLIENT, kind, run_id=RUN)  # a cut-off run's leftovers are not this run's

    # ---- the engine's one door ------------------------------------------------------------------------------------
    def engine(self, title, *words):
        """One engine command, detached, with its answer in a file. A command still running from before is waited for, not sent again."""
        if title not in self.jobs:
            self.book["count"] = self.book.get("count", 0) + 1
            answer = str(DATA / f"{self.book['count']:03}-answer.json")
            start([sys.executable, "-B", "-m", "ufa.campaign.commands.run", *words], answer, env=self.env, folder=str(ENGINE))
            self.jobs[title] = answer
            self.save()
            with (DATA / "log.txt").open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%I:%M:%S %p')} {title}\n  {shlex.join(words)}\n  answer in {answer}\n")
        answer, began, told = self.jobs[title], time.monotonic(), 0
        while still_running(answer):
            time.sleep(1)
            if (minutes := int((time.monotonic() - began) / 60)) > told:
                told = minutes
                print(f"    still working, {minutes} min", flush=True)
        said = answer_in(answer) or {"state": "unknown", "message": Path(f"{answer}.err").read_text(encoding="utf-8").strip()
                                     or "The command ended without an answer."}
        del self.jobs[title]
        self.save()
        return said

    def send(self, title, action, inputs, *more):
        file = DATA / f"{re.sub('[^A-Za-z0-9]+', '-', title)[:80]}.json"
        if title not in self.jobs:
            file.write_text(json.dumps(inputs), encoding="utf-8")
        return self.engine(title, "--client", CLIENT, "--run", RUN, "--action", action, "--inputs-file", str(file), *more)

    def finished(self, title, said):
        """Keep a done answer; anything else stops the run with the engine's own reason."""
        print("    " + " ".join(str(said.get("message", "")).split()), flush=True)
        if said["state"] != "done":
            ids = {name: value for name, value in (said.get("details") or {}).items() if name in ("funnel_id", "page_id") and value}
            self.failed[title] = {**self.failed.get(title, {}), **ids}
            if ids.get("page_id") and ids not in self.book.setdefault("unfinished_pages", []):
                self.book["unfinished_pages"].append(ids)
            self.save()
            sys.exit(f"STOP at: {title} ({said['state']}). {said.get('recovery_action') or ''}\nThe answers are in {DATA}. Nothing was published.")
        self.done[title] = said.get("details") or {"state": "done"}
        self.failed.pop(title, None)
        self.save()
        return self.done[title]

    def step(self, title, action, inputs):
        """One engine step, once. A step that needs the owner's yes shows its words, stops, and is sent again with that yes."""
        if title in self.done:
            return self.done[title]
        print(f"--- {title}", flush=True)
        more = ()
        if title in self.asked:
            self.owner_said_yes(title)
            more = ("--approval", self.asked[title]["approval_id"])
        said = self.send(title, action, inputs, *more)
        if said["state"] == "waiting_on_owner":
            self.asked[title] = {name: said["details"][name] for name in ("approval_id", "plan")}
            self.save()
            self.stop_for_the_owner(title)
        if said["state"] == "refused":
            self.asked.pop(title, None)  # that yes no longer fits: the next run asks again
        return self.finished(title, said)

    # ---- the owner's yes: asked for and read, never written ---------------------------------------------------------
    def stop_for_the_owner(self, title, why=""):
        asked = self.asked[title]
        print(f"{why}\nWAITING FOR TREVOR'S YES. Show the owner these words, all of them:\n\n    {asked['plan']}\n\n"
              f"the owner answers in Telegram or the OpenClaw chat: yes {asked['approval_id'][:6]}\nor presses Approve in Command Center.\n"
              "Then run this again: with --yes-message <the owner's real message> for a yes in chat, with nothing for Command Center.")
        sys.exit(WAITING)

    def owner_said_yes(self, title):
        request = self.asked[title]["approval_id"]
        words = ["status", "--request-id", request]
        if self.yes_message:
            words = ["chat-decision", "--request-id", request, "--decision", "approve", "--channel", self.yes_message.split(":")[0],
                     "--source-message-ref", self.yes_message]
            self.yes_message = None  # one message answers one question
        told = subprocess.run([sys.executable, "-B", str(APPROVAL), *words], env=self.env, capture_output=True, text=True, timeout=120)
        if told.returncode in (4, 5):  # the owner asked for a change, or the question ran out
            del self.asked[title]
            self.save()
            sys.exit(f"STOP: this question was not approved or has run out. The next run asks again.\n{told.stdout}{told.stderr}")
        if told.returncode:
            self.stop_for_the_owner(title, "There is no yes yet. " + (told.stdout + told.stderr).strip()[-600:])

    # ---- the drafts ---------------------------------------------------------------------------------------------------
    def funnels(self, funnel_id=""):
        """This funnel, or every funnel with the test's name, with its pages, by Skill 6's own two public reads. It changes nothing."""
        read = ("import json,sys; sys.path.insert(0, sys.argv[1]); import ghl_funnels_read as r; w = sys.argv[2]\n"
                "print(json.dumps([{'id': f['id'], 'name': f.get('name'), 'pages': [{'id': p['id'], 'name': p.get('name')} for p in r.list_pages(f['id'], w)]}\n"
                "                  for f in r.list_funnels(w) if (f['id'] == sys.argv[4] if sys.argv[4] else f.get('name') == sys.argv[3])\n"
                "                  and f.get('deleted') is not True]))")
        told = subprocess.run([sys.executable, "-B", "-c", read, str(SKILLS / "06-ghl-install-pages/tools"), LOCATION, FUNNEL, funnel_id],
                              env=self.env, capture_output=True, text=True, timeout=180)
        if told.returncode:
            sys.exit("STOP: the account's funnel list could not be read, so nothing more is sent.\n" + told.stderr.strip()[-400:])
        return json.loads(told.stdout)

    def install(self, page_key, version, revision, funnel_id=None):
        title = f"Page {page_key} version {version} goes in as a DRAFT"
        if title in self.done:
            return self.done[title]
        print(f"--- {title}", flush=True)
        earlier = self.failed.get(title)
        if earlier is not None and title not in self.jobs and not earlier.get("funnel_id") and not funnel_id:
            found = self.funnels()  # a try that ended with no ids may still have made the funnel
            if len(found) > 1:
                sys.exit(f"STOP: {len(found)} funnels are named {FUNNEL}. the owner says which one goes on.")
            earlier.update({"funnel_id": found[0]["id"]} if found else {})
        ids = {"funnel_id": funnel_id, "page_id": None, **(earlier or {})}
        from ufa.adapters.skill06.blocks import visible_text
        [page] = [one for one in self.kept("page_revision") if one["record_id"] == f"{RUN}:{page_key}:{version}" and one["revision"] == revision]
        text = visible_text(self.host.fetch_file(CLIENT, RUN, page["body"]["paste_ready_file"]).decode("utf-8"))
        words = sorted(set(re.findall(r"[A-Za-z]{6,}", text)))[:3]

        def draft(again=""):
            path = f"ownbox-{page_key.replace('_', '-')}-{version.lower()}{again}"
            return self.send(title, "page.install", {
                "page_key": page_key, "version": version, "revision": revision, "funnel_id": ids["funnel_id"],
                "funnel_name": None if version == "B" else FUNNEL, "page_id": ids["page_id"], "page_name": f"OWNBOX {page_key} {version}{again}",
                "path": "/" + path, "chooser_file": None,
                "seo": {"title": OFFER, "description": "Own your week.", "keywords": words, "author": base.ANSWERS["business_name"],
                        "canonical": f"https://{HOST}/{path}"}})
        said = draft()
        if said["state"] == "refused" and ids["page_id"] and "block plan is not stored" in said["message"]:
            # The engine takes no first install on a half-filled page: the same funnel gets a fresh page, and the old one is listed.
            print("    the unfinished page cannot be filled again; a fresh page goes into the same funnel", flush=True)
            ids["page_id"] = None
            said = draft(f"-{len(self.book.get('unfinished_pages', [])) + 1}")
        kept = self.finished(title, said)
        if kept.get("published") is not False:
            sys.exit("STOP: the answer does not say the page is a draft. Look in Convert & Flow now.")
        return kept


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yes-message", metavar="REF")
    parser.add_argument("--check", action="store_true")
    asked = parser.parse_args(argv)
    if asked.check:
        return check()
    if asked.yes_message and not re.fullmatch(r"(telegram|webchat):[^:\s]{1,128}:[^:\s]{1,128}", asked.yes_message):
        parser.error("--yes-message is telegram:<chat>:<message> or webchat:<session>:<message>, the owner's real message")
    if not (ENGINE / "ufa/campaign/commands/run.py").is_file():
        sys.exit(f"STOP: Ultimate Funnel AI is not installed at {ENGINE}.")
    # The page checks start this same Python with only HOME and PATH, and need the one browser build that belongs to it.
    # This only asks which build that is: it downloads nothing and opens nothing.
    told = subprocess.run([sys.executable, "-B", "-m", "playwright", "install", "--dry-run", "chromium"],
                          env={name: os.environ[name] for name in ("HOME", "PATH")}, capture_output=True, text=True, timeout=120)
    if not browser_here(told.stdout):
        sys.exit("STOP: the page checks have no browser for this Python, so every page would be refused. Nothing was started. Put it in once:\n\n"
                 f"  PLAYWRIGHT_SKIP_BROWSER_GC=1 {shlex.quote(sys.executable)} -m playwright install chromium\n\n{told.stderr.strip()[-400:]}")
    key = base.one_setting(KEY, ROOT / "secrets/.env")
    if not key:
        sys.exit(f"STOP: no key of {NAME} was found under the name {KEY}.")
    env = environment(key)
    if not (env["MISSION_CONTROL_URL"] and env["MC_API_TOKEN"]):
        sys.exit("STOP: Command Center's address or pass is not on this Mac, so the owner cannot be asked. Nothing was started.")
    try:
        base.account_check(key)
    except urllib.error.URLError as why:
        sys.exit(f"STOP: the key named {KEY} did not open {NAME}: {why}. Nothing was started.")
    DATA.mkdir(parents=True, exist_ok=True)
    only = open(DATA / "one-at-a-time.lock", "w")
    try:
        fcntl.flock(only, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("STOP: this run is already open in another window.")
    run = Run(env, asked.yes_message)
    if asked.yes_message and not set(run.asked) - set(run.done):
        sys.exit("STOP: no question is waiting for a yes, so the message was not used.")

    for title, words in (("The account is connected", ("connect", "--client", CLIENT, "--location", LOCATION, "--domain", HOST, "--location-name", NAME,
                                                       "--timezone", "America/New_York", "--currency", "USD")),
                         ("What this Mac can do is read", ("prove", "--client", CLIENT))):
        if title not in run.done:
            print(f"--- {title}", flush=True)
            run.finished(title, run.engine(title, *words))
    run.step("The campaign starts", "campaign.start", {"goal": "Fill the class Own Your Week.", "offer_name": OFFER})
    if "The made-up client is laid down" not in run.done:
        base.made_up_client(run.folder)
        run.done["The made-up client is laid down"] = True
        run.save()
    run.step("The client's profile is read", "offer.read_profile", {})
    after = run.step("Offer: every fact", "offer.answer", base.ALL_ANSWERS)
    while after["next_question"]:
        name = after["next_question"]["name"]
        after = run.step(f"Offer: {name}, as proposed", "offer.answer", {"name": name})
    run.step("Audiences proposed", "audiences.propose", {})
    tags = [one["tag"] for one in run.kept("audience_set")[0]["body"]["audiences"]]
    run.step("Audiences decided", "audiences.decide", {"decisions": [{"tag": tag, "decision": "keep"} for tag in tags]})
    for tag in tags:
        place = run.folder / "page" / tag.replace("-", "_")
        place.mkdir(parents=True, exist_ok=True)
        (place / "version-b-changes.json").write_text(json.dumps({"form_headline": base.B_WORDS}))
        (place / "version-b-approved-copy.md").write_text(base.B_WORDS + "\n")
    if "Pictures are in" not in run.done:
        print("--- The company's own pictures go to the sandbox's media library", flush=True)
        base.pictures(run)
        run.done["Pictures are in"] = True
        run.save()
    run.step("Page plan, with every page in two versions", "pages.plan", {"promise_id": "promise-1"})
    for page in run.kept("page_revision"):
        if page["body"]["needs_look"]:
            page_key, version = page["record_id"].split(":")[1:]
            run.step(f"Look at page {page_key} version {version} revision {page['revision']}", "page.check",
                     {"page_key": page_key, "version": version, "revision": page["revision"], "with_look": True, "look_only": False})
    run.step("The page set is checked", "pages.check_set", {})
    test = next(one for one in run.kept("experiment") if one["run_id"] == RUN)
    page_key = test["route"]["page_key"]
    a = run.install(page_key, "A", test["baseline"]["revision"])
    # Version B gets a draft page of its own in the same funnel, the way the engine's F60 walk adds its second page. That walk puts B
    # in through split.start, which also starts visitor traffic and needs a published page A on a connected domain: never here.
    b = run.install(page_key, "B", test["challenger"]["revision"], a["funnel_id"])

    account = run.funnels(a["funnel_id"])
    seen = {page["id"]: page["name"] for funnel in account for page in funnel["pages"]}
    if b["funnel_id"] != a["funnel_id"] or not {a["page_id"], b["page_id"]} <= set(seen):
        sys.exit("STOP: the engine says both drafts are in, but the account's own page list does not show them both. Do not say ready.")
    print(f"\nDONE. Two drafts are in {NAME}, funnel '{account[0]['name']}' ({a['funnel_id']}), read back from the account's own list:")
    for version, one in (("A", a), ("B", b)):
        print(f"  version {version}: {seen[one['page_id']]} (page {one['page_id']})")
    for one in run.book.get("unfinished_pages", []):
        if one["page_id"] not in (a["page_id"], b["page_id"]):
            print(f"  unfinished page left behind, for the owner to look at: {one}")
    print("Nothing was published and no split test was started.")
    return 0


def check():
    base.company_check(ENGINE)
    assert base.right_account({"location": {"id": LOCATION, "name": NAME}}) and not base.right_account({"location": {"id": LOCATION, "name": "Other"}})
    os.environ["KIE_API_KEY"] = "x"
    os.environ["PODCAST_ENGINE_GHL_PIT"] = "another account"
    clean = environment("k")
    assert "KIE_API_KEY" not in clean and clean["GOHIGHLEVEL_API_KEY"] == "k"
    assert clean["GOHIGHLEVEL_LOCATION_ID"] == clean["GOHIGHLEVEL_ALLOWED_LOCATION_IDS"] == LOCATION
    assert all(clean[name] == "" for name in NOT_OURS)
    with tempfile.TemporaryDirectory() as folder:
        stand_in = Path(folder, "openclaw")
        stand_in.write_text('#!/bin/sh\necho "$*"\n')
        stand_in.chmod(0o755)
        path = clean["PATH"].split(":")[0] + f":{folder}:/usr/bin:/bin"
        for words, sent in (("agent exec --cwd x", "agent exec --model deepseek/deepseek-flash --cwd x"), ("agent exec --help",) * 2, ("message send",) * 2):
            assert subprocess.run(["/usr/bin/env", "openclaw", *words.split()], env={"PATH": path}, capture_output=True, text=True).stdout.strip() == sent
        said = f"Shell 1.0\n  Install location:    {folder}/chromium_headless_shell-7\n  Download url: x\n"
        os.mkdir(f"{folder}/chromium_headless_shell-7")
        assert not browser_here(said) and not browser_here("")
        Path(folder, "chromium_headless_shell-7/INSTALLATION_COMPLETE").touch()
        assert browser_here(said)
        slow = f"{folder}/slow.json"
        start(["/bin/sh", "-c", """sleep 1; echo '{"state":"done"}'"""], slow)
        assert still_running(slow) and answer_in(slow) is None
        time.sleep(2)
        assert not still_running(slow) and answer_in(slow) == {"state": "done"}
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
