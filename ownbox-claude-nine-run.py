#!/usr/bin/env python3
"""The same made-up client as ownbox-openclaw-run.py, through claude-nine by itself: offer, audiences, page plan, and one page
in two versions, each as a DRAFT in the Convert & Flow account named Made-up Sandbox.

  python3 ownbox-claude-nine-run.py            start, or go on where it stopped
  python3 ownbox-claude-nine-run.py --check    this script's own small test; it starts no engine and calls nobody

Run it in your own Terminal window: each question is asked there and only a typed yes counts. It never publishes and starts no
split test. Exit 0 done, 1 stopped with a reason.
"""
import fcntl, importlib.util, json, os, shlex, socket, subprocess, sys, urllib.error
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ownbox_openclaw_run", HERE / "ownbox-openclaw-run.py")
oc = importlib.util.module_from_spec(spec)  # its drafts, its resume and its read-back; it brings ownbox-run.py along as oc.base
spec.loader.exec_module(oc)
base = oc.base

SKILLS = Path(os.environ.get("OWNBOX_SKILLS") or HERE / "nine-now/skills").resolve()
FROM = SKILLS.parent / "from-main.txt"  # new-engine.sh: each engine has records of its own
base.RUN = "ownbox-" + (FROM.read_text()[:8] if FROM.is_file() else "1")
DATA = Path(os.environ.get("OWNBOX_DATA") or HERE / "run-data-nine" / base.RUN).resolve()
PACK = SKILLS / "ultimate-funnel-ai"
CLIENT, RUN, OFFER = base.CLIENT, base.RUN, base.OFFER
LOOK_MODEL = "deepseek-chain[1m]"  # the owner, December 24, 1:00 PM: "use DeepSeek-Chain"
base.SKILLS, base.DATA, base.CLI = SKILLS, DATA, PACK / "standalone/cli.py"
oc.RUN, oc.DATA, oc.SKILLS = RUN, DATA, DATA / "names"  # the two skills oc.py calls by their OpenClaw folder names
oc.FUNNEL = "OWNBOX nine test - do not publish"  # not the OpenClaw run's funnel, which is looked up by name after a stop


def environment(key):
    clean = base.environment(key)
    return {**clean, "PATH": f"{HERE / 'nine-direct'}:{clean['PATH']}", "UFA_MODEL_ROLES": json.dumps({"reviewer": LOOK_MODEL})}


def router_listens():
    try:
        socket.create_connection(("127.0.0.1", 20128), 3).close()
    except OSError:
        return False
    return True


def hidden_sessions_allowed():
    """the owner's guard refuses every command of a hidden Claude session until the owner allows it; its own check answers, this only asks."""
    guard = Path.home() / "execution-contract-guard/src"
    if not guard.is_dir():
        return True
    ask = "import sys; sys.path.insert(0, sys.argv[1]); from ecg import policy; sys.exit(not policy.headless_grant_valid()[0])"
    return subprocess.run([sys.executable, "-B", "-c", ask, str(guard)], timeout=60).returncode == 0


class Run(oc.Run):
    cli, step, details = base.Run.cli, base.Run.step, staticmethod(base.Run.details)

    def __init__(self, env):
        self.env, self.file = env, DATA / "steps.json"
        self.book = json.loads(self.file.read_text()) if self.file.is_file() else {}
        self.done, self.failed, self.jobs = (self.book.setdefault(name, {}) for name in ("done", "failed", "jobs"))
        sys.path[:0] = [str(PACK), str(PACK / "standalone/engine/86-ultimate-funnel-ai")]
        from standalone.nine_host import ClaudeNineHost
        self.host = ClaudeNineHost(DATA, settings=env)
        self.folder = Path(self.host.run_folder(CLIENT, RUN))

    def kept(self, kind):
        from standalone.wiring import compose
        return compose(DATA, host=self.host).store.find(CLIENT, kind)

    def send(self, title, action, inputs):
        """A draft, for oc.py's install(). It is written down first, so a closed window never makes a second funnel."""
        self.failed.setdefault(title, {})
        self.save()
        inputs = json.loads(json.dumps(inputs).replace("ownbox-", "ownbox-nine-").replace("OWNBOX ", "OWNBOX nine ").replace("nine nine", "nine"))
        code, said = self.cli("do", "--client-id", CLIENT, "--run-id", RUN, "--action", action, "--inputs", json.dumps(inputs))
        state = "refused" if code else "waiting_on_owner" if " yes --approval-id " in said else "done"
        return {"state": state, "message": "\n".join(row for row in said.splitlines() if not row.startswith("Details:")),
                "details": self.details(said)}


def main(argv):
    if argv == ["--check"]:
        return check()
    if argv:
        sys.exit(__doc__)
    if not base.CLI.is_file():
        sys.exit(f"STOP: Ultimate Funnel AI's claude-nine side is not at {PACK}.")
    base.looks_with_claude_nine()
    told = subprocess.run([sys.executable, "-B", "-m", "playwright", "install", "--dry-run", "chromium"],
                          env={name: os.environ[name] for name in ("HOME", "PATH")}, capture_output=True, text=True, timeout=120)
    if not oc.browser_here(told.stdout):
        sys.exit("STOP: the page checks have no browser for this Python, so every page would be refused. Nothing was started. Put it in once:\n\n"
                 f"  PLAYWRIGHT_SKIP_BROWSER_GC=1 {shlex.quote(sys.executable)} -m playwright install chromium\n")
    if not router_listens():
        sys.exit("STOP: 9Router is not running, so nobody could look at the pages. Nothing was started, and 9Router was not touched.")
    if not hidden_sessions_allowed():
        sys.exit("STOP: the owner's guard does not allow hidden Claude sessions now, so no look could pass. Nothing was started. "
                 "The run card has the one line with which the owner allows them for six hours.")
    if any(oc.still_running(lock) for lock in (HERE / "run-data-openclaw").glob("*/one-at-a-time.lock")):
        sys.exit("STOP: the OpenClaw run is open. One account, one run at a time.")
    key = base.one_setting(base.KEY)
    if not key:
        sys.exit(f"STOP: no key of {base.NAME} was found under the name {base.KEY}.")
    try:
        base.account_check(key)
    except urllib.error.URLError as why:
        sys.exit(f"STOP: the key named {base.KEY} did not open {base.NAME}: {why}. Nothing was started.")
    oc.SKILLS.mkdir(parents=True, exist_ok=True)
    only = open(DATA / "one-at-a-time.lock", "w")
    try:
        fcntl.flock(only, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("STOP: this run is already open in another window.")
    if not (names := oc.SKILLS / "06-ghl-install-pages").is_symlink():
        names.symlink_to(SKILLS / "ghl-install-pages")
    run = Run(environment(key))

    code, said = run.cli("start", "--client-id", CLIENT, "--run-id", RUN, "--location-id", base.LOCATION, "--location-name", base.NAME,
                         "--offer", OFFER, "--timezone", "America/New_York", "--currency", "USD", "--domain", base.HOST)
    print(said)
    if code:
        sys.exit("STOP: the campaign was not started.")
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
        print("\n--- The company's own pictures go to the sandbox's media library", flush=True)
        base.pictures(run)
        run.done["Pictures are in"] = True
        run.save()
    print("\nNo more questions. The page plan and the looks take a while and say nothing in between; leave this window open.", flush=True)
    run.step("Page plan, with every page in two versions", "pages.plan", {"promise_id": "promise-1"})
    for page in run.kept("page_revision"):
        if page["body"]["needs_look"]:
            page_key, version = page["record_id"].split(":")[1:]
            run.step(f"Look at page {page_key} version {version} revision {page['revision']}", "page.check",
                     {"page_key": page_key, "version": version, "revision": page["revision"], "with_look": True, "look_only": False})
    run.step("The page set is checked", "pages.check_set", {})
    test = run.kept("experiment")[0]
    page_key = test["route"]["page_key"]
    a = run.install(page_key, "A", test["baseline"]["revision"])
    b = run.install(page_key, "B", test["challenger"]["revision"], a["funnel_id"])

    account = run.funnels(a["funnel_id"])
    seen = {page["id"]: page["name"] for funnel in account for page in funnel["pages"]}
    if b["funnel_id"] != a["funnel_id"] or not {a["page_id"], b["page_id"]} <= set(seen):
        sys.exit("STOP: the engine says both drafts are in, but the account's own page list does not show them both. Do not say ready.")
    print(f"\nDONE. Two drafts are in {base.NAME}, funnel '{account[0]['name']}' ({a['funnel_id']}), read back from the account's own list:")
    for version, one in (("A", a), ("B", b)):
        print(f"  version {version}: {seen[one['page_id']]} (page {one['page_id']})")
    for one in run.book.get("unfinished_pages", []):
        if one["page_id"] not in (a["page_id"], b["page_id"]):
            print(f"  unfinished page left behind, for the owner to look at: {one}")
    print("Nothing was published and no split test was started.")
    return 0


def check():
    base.company_check(PACK / "standalone/engine/86-ultimate-funnel-ai")
    os.environ["KIE_API_KEY"] = os.environ["ANTHROPIC_BASE_URL"] = os.environ["CLAUDE_CODE_SESSION_ID"] = "x"
    clean = environment("k")
    assert not {"KIE_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_SESSION_ID"} & set(clean) and clean["GOHIGHLEVEL_API_KEY"] == "k"
    assert clean["GOHIGHLEVEL_LOCATION_ID"] == clean["GOHIGHLEVEL_ALLOWED_LOCATION_IDS"] == base.LOCATION
    base.looks_with_claude_nine()
    sys.path.insert(0, str(PACK))
    from standalone.nine_host import ClaudeNineHost
    route = ClaudeNineHost(DATA, settings=clean).model_connection("reviewer")
    assert (route["model"], route["address"]) == (LOOK_MODEL, "http://127.0.0.1:20128/v1")
    import shutil
    assert shutil.which("claude-nine", path=clean["PATH"]) == str(HERE / "nine-direct/claude-nine")
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
