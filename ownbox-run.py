#!/usr/bin/env python3
"""One made-up client through Ultimate Funnel AI on this Mac: offer, audiences, page plan, two page versions, one page
as a DRAFT, the planned split test and the report. Run it in your own Terminal window; every yes is typed by you.

  python3 ownbox-run.py             the whole run; run it again after a stop and it goes on where it stopped
  python3 ownbox-run.py --no-write  only the offer and the audiences; Convert & Flow is not touched
  python3 ownbox-run.py --check     this script's own small test

It writes only to the Convert & Flow account named Made-up Sandbox, never publishes, sends nothing, buys no picture.
"""
import importlib.util, json, os, re, shlex, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

LOCATION, NAME = "MadeUpPlace012345678", "Made-up Sandbox"
KEY = "MADEUP_SANDBOX_LOCATION_PIT"
CLIENT, RUN, OFFER, HOST = "ownbox-client", "ownbox-1", "Own Your Week", "www.example.com"
HERE = Path(__file__).resolve().parent
SKILLS = Path(os.environ.get("OWNBOX_SKILLS") or Path.home() / ".claude-nine/skills").resolve()
DATA = Path(os.environ.get("OWNBOX_DATA") or HERE / "run-data")
CLI = SKILLS / "ultimate-funnel-ai/standalone/cli.py"
# Every fact in full, under the engine's own names (ufa/adapters/skill71/writing.py); all of them are one question for one yes.
ANSWERS = {
    "offer_name": OFFER, "primary_action": "Register", "quality_outcome": "Attended", "terms": "none", "start_date": "none",
    "brand_colour": "#101828", "business_name": "Steady Week Studio",
    "offer_description": "A two hour live online class where people who run a business alone learn to plan one steady week, with a workbook they keep.",
    "audience": "Solo founders who do every job in their business themselves and end most weeks tired and behind.",
    "offer_transformation": "They know what this week is for, they have time set aside for the work that matters, and they can stop on Friday without guilt.",
    "pains": "Every day starts with other people's requests; The important work keeps moving to next week; Evenings and weekends fill up with leftovers",
    "deliverables": "One live online class of two hours; The Own Your Week workbook; A one page weekly plan; A recording of the class; "
                    "A list of ready answers for requests that can wait; A Friday closing checklist; A short follow up call for questions one week later",
    "founder_story": "I ran my small studio alone for six years. I answered every message the minute it came, and my own work waited until night. "
                     "One Friday I closed the laptop at nine and saw that nothing I had planned was done. I started to write one page every Monday "
                     "that said what the week was for. After some weeks my evenings were mine again. Now I teach that one page.",
    "voice": "calm, plain, kind"}  # no "proof": this engine then looks for the words "none yet" on every page and refuses it
ALL_ANSWERS = {"answers": [{"name": name, "value": value} for name, value in ANSWERS.items()]}
PROFILE = ("**QID:** company_name\n**A:** Steady Week Studio\n---\n**QID:** ideal_customer\n**A:** Solo founders — Stop ending the week "
           "tired and behind; Creators — Give your own work a place in the week\n---\n")
COMPANY = HERE / "company"  # the made-up company's page as it was written and passed by the page's writer: words, fonts, brand and eleven pictures
B_WORDS = "Save your place for the steady week."


def one_setting(name, path=Path.home() / ".openclaw/secrets/.env"):
    if os.environ.get(name):
        return os.environ[name]
    try:
        found = re.findall(rf"^\s*(?:export\s+)?{name}=(.*)$", path.read_text(encoding="utf-8"), re.M)
    except OSError:
        found = []
    return found[-1].strip().strip("'\"") if found else ""


def right_account(answer):
    place = answer.get("location") or answer
    return place.get("id") == LOCATION and place.get("name") == NAME


def account_check(key):
    request = urllib.request.Request(f"https://services.leadconnectorhq.com/locations/{LOCATION}", headers={
        "Authorization": "Bearer " + key, "Version": "2021-07-28", "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        if not right_account(json.load(reply)):
            sys.exit(f"STOP: this key does not open the account named {NAME}. Nothing was started.")
    print(f"Account checked: {NAME}.")


def environment(key):
    """Only what the run needs. No other account's key and no picture key can reach the engine from here."""
    keep = {name: os.environ[name] for name in ("HOME", "PATH", "USER", "LANG", "TMPDIR", "TERM") if name in os.environ}
    return {**keep, "UFA_OWNER_DATA_DIR": str(DATA), "GOHIGHLEVEL_API_KEY": key, "GOHIGHLEVEL_LOCATION_ID": LOCATION,
            "GOHIGHLEVEL_ALLOWED_LOCATION_IDS": LOCATION}


def looks_with_claude_nine():
    """An install without this repair starts an OpenClaw agent for the look, and Skill 6 there cannot sign in."""
    host, auth = SKILLS / "ultimate-funnel-ai/standalone/nine_host.py", SKILLS / "ghl-install-pages/tools/ghl_auth.py"
    if "SKILL71_REVIEWER_CMD" not in host.read_text() or "app_origin=None" not in auth.read_text():
        sys.exit("STOP: the installed 999 is older than the repairs on branch OWNBOX-1. Update 999 first. Nothing was started.")


class Run:
    def __init__(self, env):
        self.env, self.folder = env, DATA / "workspace/runs" / CLIENT / RUN
        self.journal = DATA / "ownbox-steps.json"
        self.done = json.loads(self.journal.read_text()) if self.journal.is_file() else {}

    def cli(self, *args):
        told = subprocess.run([sys.executable, "-B", str(CLI), *args], env=self.env, cwd=str(DATA), capture_output=True, text=True)
        said = told.stdout + told.stderr
        with (DATA / "ownbox-log.txt").open("a", encoding="utf-8") as log:
            log.write(f"\n$ {shlex.join(args)}\n[exit {told.returncode}]\n{said}\n")
        return told.returncode, said

    def step(self, title, action, inputs, *more):
        """One engine step, once. A step that waits for a yes shows the question here and is sent again after it."""
        if title in self.done:
            return self.done[title]
        print(f"\n--- {title}")
        words = ("do", "--client-id", CLIENT, "--run-id", RUN, "--action", action, "--inputs", json.dumps(inputs), *more)
        code, said = self.cli(*words)
        asked = [row for row in said.splitlines() if " yes --approval-id " in row]
        if code == 0 and asked:
            print("\n".join(row for row in said.splitlines() if not row.startswith("Details:") and row not in asked))
            if subprocess.run(shlex.split(asked[0]), env=self.env).returncode:
                sys.exit("STOP: no yes was given, so nothing was done. Run this again to go on.")
            code, said = self.cli(*words, "--approval", self.details(said)["approval_id"])
        print("\n".join(row for row in said.splitlines() if not row.startswith("Details:"))[-1500:])
        if code:
            sys.exit(f"STOP at: {title}. The reason is above, and in {DATA / 'ownbox-log.txt'}. Nothing was published.")
        self.done[title] = self.details(said)
        self.save()
        return self.done[title]

    def save(self):
        self.journal.write_text(json.dumps(self.done, indent=1))

    @staticmethod
    def details(said):
        found = re.search(r"^Details: (.+)$", said, re.M)
        return json.loads(found[1]) if found else {}

    def host(self, settings):
        sys.path[:0] = [str(SKILLS / "ultimate-funnel-ai"), str(SKILLS / "ultimate-funnel-ai/standalone/engine/86-ultimate-funnel-ai")]
        from standalone.nine_host import ClaudeNineHost
        return ClaudeNineHost(DATA, settings=settings)

    def skill6(self):
        host = self.host(self.env)
        from ufa.adapters.skill06.bridge import Skill6Bridge
        return Skill6Bridge(host)

    def kept(self, kind):
        host = self.host({})
        from standalone.wiring import compose
        return compose(DATA, host=host).store.find(CLIENT, kind)


def made_up_client(folder):
    """The made-up company's written page, laid where the engine looks for it. This engine asks for the writing only in the app."""
    shutil.copytree(COMPANY, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".DS_Store"))
    intake = json.loads((folder / "intake.json").read_text())
    (folder / "intake.json").write_text(json.dumps({**intake, "answers_file": str(folder / intake["answers_file"])}, indent=2))
    (folder / "profile").mkdir(exist_ok=True)
    (folder / "profile/workforce-interview-answers.md").write_text(PROFILE)


def upload(run, path):
    """One picture into the sandbox's media library, by the engine's own Skill 6 door; its address."""
    kept = run.done.setdefault("pictures", {})
    if path.name not in kept:
        kept[path.name] = run.skill6().upload_media(CLIENT, RUN, str(path), LOCATION, "ownbox-" + path.name)["url"]
        run.save()
    return kept[path.name]


def pictures(run):
    """The company's own pictures, each a different one, go to the library once; the page's picture list gets their addresses."""
    book = run.folder / "image-map-upload/image-map.json"
    found = json.loads(book.read_text())
    for entry in found["images"]:
        entry["ghl_media_url"] = upload(run, run.folder / entry["asset_file"])
    book.write_text(json.dumps(found, indent=2))


def main(argv):
    if argv == ["--check"]:
        return check()
    if not CLI.is_file():
        sys.exit(f"STOP: Ultimate Funnel AI is not installed at {CLI.parent.parent}.")
    key = one_setting(KEY)
    if "--no-write" in argv:
        key = key or "not-used"
    else:
        if not key:
            sys.exit(f"STOP: no key of {NAME} was found under the name {KEY}.")
        looks_with_claude_nine()
        account_check(key)
    DATA.mkdir(parents=True, exist_ok=True)
    run = Run(environment(key))
    code, said = run.cli("start", "--client-id", CLIENT, "--run-id", RUN, "--location-id", LOCATION, "--location-name", NAME, "--offer", OFFER,
                         "--timezone", "America/New_York", "--currency", "USD", "--domain", HOST)
    print(said)
    if code:
        sys.exit("STOP: the campaign was not started.")
    if not (run.folder / "intake.json").is_file():
        made_up_client(run.folder)
    run.step("Read the client's profile", "offer.read_profile", {})
    after = run.step("Offer: every fact", "offer.answer", ALL_ANSWERS)
    while after["next_question"]:
        name = after["next_question"]["name"]
        after = run.step(f"Offer: {name}, as proposed", "offer.answer", {"name": name})
    run.step("Audiences proposed", "audiences.propose", {})
    tags = [one["tag"] for one in run.kept("audience_set")[0]["body"]["audiences"]]
    run.step("Audiences decided", "audiences.decide", {"decisions": [{"tag": tag, "decision": "keep"} for tag in tags]})
    for tag in tags:
        place = run.folder / "page" / tag.replace("-", "_")
        place.mkdir(parents=True, exist_ok=True)
        (place / "version-b-changes.json").write_text(json.dumps({"form_headline": B_WORDS}))
        (place / "version-b-approved-copy.md").write_text(B_WORDS + "\n")
    if "--no-write" in argv:
        print("\nStopped before Convert & Flow, as asked.")
        return 0
    if "pictures are in" not in run.done:
        print("\n--- The company's own pictures go to the sandbox's media library")
        pictures(run)
        run.done["pictures are in"] = True
        run.save()
    run.step("Page plan, with every page in two versions and its test", "pages.plan", {"promise_id": "promise-1"})
    for page in run.kept("page_revision"):
        if page["body"]["needs_look"]:
            key_, version = page["record_id"].split(":")[1:]
            run.step(f"Look at page {key_} version {version} revision {page['revision']}", "page.check",
                     {"page_key": key_, "version": version, "revision": page["revision"], "with_look": True, "look_only": False})
    run.step("The page set is checked", "pages.check_set", {})
    test = run.kept("experiment")[0]
    from ufa.adapters.skill06.blocks import visible_text
    page_key, revision = test["route"]["page_key"], test["baseline"]["revision"]
    [page] = [one for one in run.kept("page_revision") if one["record_id"] == f"{RUN}:{page_key}:A" and one["revision"] == revision]
    text = visible_text((DATA / "workspace" / page["body"]["paste_ready_file"]).read_text(encoding="utf-8"))
    words = sorted(set(re.findall(r"[A-Za-z]{6,}", text)))[:3]
    path = "ownbox-" + page_key.replace("_", "-")
    draft = run.step(f"Page {page_key} version A goes in as a DRAFT", "page.install", {
        "page_key": page_key, "version": "A", "revision": revision, "funnel_id": None, "funnel_name": "OWNBOX test - do not publish",
        "page_id": None, "page_name": "OWNBOX " + page_key, "path": "/" + path, "chooser_file": None,
        "seo": {"title": OFFER, "description": "Own your week.", "keywords": words, "author": ANSWERS["business_name"],
                "canonical": f"https://{HOST}/{path}"}})
    if draft.get("published") is not False:
        sys.exit("STOP: the answer does not say the page is a draft. Look in Convert & Flow now.")
    print(f"\nSplit test {test['experiment_id']}: {test['state']}, version A revision {test['baseline']['revision']}, "
          f"version B revision {test['challenger']['revision']}. It is set up and not started: a start needs page A published.")
    print(run.cli("show", "--client-id", CLIENT, "--run-id", RUN)[1])
    print("Left for the OpenClaw part: the form, the follow-up as a draft, the report through the agent.")
    return 0


def company_check(engine=None):
    """The facts and pictures meet what the engine asks for, by its own rules."""
    for folder in filter(None, [engine]):
        sys.path.insert(0, str(folder))
        from ufa.adapters.skill71 import writing
        shown = json.loads((COMPANY / "image-map-upload/image-map.json").read_text())["images"]
        known = {**ANSWERS, "page_pictures": "\n".join(f"https://x.test/{one['sha256']} {one['alt_text']}" for one in shown),
                 "proof": "none yet", "logo_colors": "#101828 and #FFFFFF", "design_style": "A Block", "funnel_shape": "One offer"}  # in the written page's own answers file
        left = [one["question"] for one in writing.missing(known, "opt_in", "long-form") if not one.get("optional")]
        assert not left, left
    manifest = json.loads((COMPANY / "copy/copy-manifest.json").read_text())
    used = [one for place in manifest["pictures"].values() for one in place.values() if one.startswith("IMG-")]
    assert len(used) == len(set(used)) >= 9, "no picture stands on the page twice"
    assert len(json.dumps(ALL_ANSWERS)) < 2500, "Command Center shows a question whole up to 2,500 letters"


def check():
    assert right_account({"location": {"id": LOCATION, "name": NAME}})
    assert not right_account({"location": {"id": LOCATION, "name": "BlackCEO LLC"}})
    assert not right_account({"location": {"id": "other", "name": NAME}})
    company_check()
    os.environ["KIE_API_KEY"] = os.environ["CLAUDECODE"] = "x"
    assert not {"KIE_API_KEY", "CLAUDECODE"} & set(environment("k")) and environment("k")["GOHIGHLEVEL_API_KEY"] == "k"
    with tempfile.TemporaryDirectory() as folder:
        store = Path(folder) / ".env"
        store.write_text("OWNBOX_OTHER=no\nOWNBOX_X='yes'\n")
        assert (one_setting("OWNBOX_X", store), one_setting("OWNBOX_Y", store)) == ("yes", "")
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
