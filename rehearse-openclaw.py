"""REHEARSAL of ownbox-openclaw-run.py, on a computer of GitHub (rehearse.sh). No real key, account, model, chat or OpenClaw.

  bash rehearse.sh     starts this there, on the engine openclaw-now stands on; the scratch home is made beside it

Real: the script, the engine and its store, every page builder and page check (with a real windowless browser, unless
PLAYED_PAGE_CHECKS is set), Skill 6's own check
of each job, and the approval relay owner_approval.py. Played: see PLAYED. The played owner answers by a message in a played chat;
the script is only given that message's reference, and one it was not given must get it nowhere.
That Python's start-up (rehearsal-browser.py) hands the company's own pictures to the browser; it changes no page check.
"""
import hashlib, importlib.util, json, os, re, shutil, subprocess, sys, threading, time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PLAYED = ("the account check", "the picture upload to the media library", "the web address of each picture (the company's own files, handed to the browser)", "the browser that works in Convert & Flow (creates pages, fills code, reads back)",
          "the account's funnel and page list", "Skill 6's look at what this Mac can do", "the look (the second model)",
          "Command Center's question box", "the owner, and the owner's chat")
HERE = Path(__file__).resolve().parent
SIDE = HERE / "openclaw-now"
REPO = SIDE / "skills"
WORK = Path(os.environ.get("REHEARSAL_WORK") or HERE / "reh-openclaw").resolve()
HOME, ROOT = WORK / "home", WORK / "openclaw"
sys.path[:0] = [str(REPO / "86-ultimate-funnel-ai/tests/F60"), str(REPO / "86-ultimate-funnel-ai")]
import test_real_entry as entry  # noqa: E402  the engine's own F60 played account and look
import test_whole_path as whole  # noqa: E402

shutil.rmtree(WORK, ignore_errors=True)
(ROOT / "secrets").mkdir(parents=True)
HOME.mkdir()
(ROOT / "skills").mkdir()
for name in ("86-ultimate-funnel-ai", "71-blackceo-signature-page", "06-ghl-install-pages", "shared-utils"):
    subprocess.run(["/bin/cp", "-Rc", REPO / name, ROOT / "skills" / name], check=True)
shutil.copy(SIDE / "from-main.txt", ROOT)
(HOME / "company-pictures").symlink_to(HERE / "company/pictures")
if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):  # the engine's children get only HOME and PATH, so the browser stands where they look
    (HOME / "Library/Caches").mkdir(parents=True)
    (HOME / "Library/Caches/ms-playwright").symlink_to(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
    (HOME / "tmp").symlink_to(os.environ["TMPDIR"])  # nothing may be written in /tmp in here: this test Python's own start-up takes ~/tmp instead
tools = ROOT / "skills/06-ghl-install-pages/tools"
with (ROOT / "skills/86-ultimate-funnel-ai" / "ufa/experiments/finish/finish.py").open("a", encoding="utf-8") as book:  # the one form the played account holds; every other address is really read
    book.write("""

_really_get = _http_get
def _http_get(url, timeout=HTTP_TIMEOUT_SECONDS):
    if url == "https://api.leadconnectorhq.com/widget/form/MadeUpForm0123456789":
        return {"ok": True, "status": 200, "body": '{"formPayload":{"locationId":"MadeUpPlace012345678"}}'}
    return _really_get(url, timeout)
""")
# F60's played read-back shows the code of every page at once, which is right for one page; here each page shows its own
own_page = entry.BROWSER.replace('for one in asked())', 'for one in asked() if one["code"] and one["inputs"]["start_url"].split("page-builder/")[1].split("/")[0].split("?")[0] in url)')
assert own_page != entry.BROWSER
FAIL = '''
_answer = answer
def answer(operation, inputs, input_dir):
    fail = Path(__file__).parent / "fail-once"
    if operation == "pages.install_code" and fail.exists():
        fail.unlink()
        answer_to_nobody = {"status": "NEEDS_BROWSER_RECOVERY", "reason": "rehearsal: the editor stopped"}
        return answer_to_nobody
    return _answer(operation, inputs, input_dir)
'''
for name, text in {"account.py": whole.OWN_IDS + FAIL, "capability_probe.py": entry.PROBE, "ghl_verify.py": whole.VERIFIER, "ghl_builder.py": own_page,
                   "ghl_funnels_read.py": whole.LISTS, "playwright_recipes/host.py": whole.CHECKED}.items():
    (tools / name).write_text(text, encoding="utf-8")
(ROOT / "skills/71-blackceo-signature-page/scripts/visual_repair.py").write_text(entry.LOOK, encoding="utf-8")
if os.environ.get("PLAYED_PAGE_CHECKS"):  # no browser to be had: the engine's own F60 stand-ins leave out what only a browser can measure
    (ROOT / "skills/71-blackceo-signature-page/scripts/render_page.py").write_text(entry.PICTURED, encoding="utf-8")
    PLAYED += ("what only a browser can measure on a page", "the look whether this Python has its browser")
    for name, text in {"71-blackceo-signature-page/scripts/validate_page.py": entry.PAGE_CHECK, "71-blackceo-signature-page/scripts/validate_design.py": entry.DESIGN_CHECK,
                       f"{entry.CONVERSION}/conversion_check.py": entry.PLAN_CHECK}.items():
        real = (REPO / name).read_text(encoding="utf-8")  # only the check itself is played; what other parts import stays Skill 71's own
        (ROOT / "skills" / name).write_text(f"exec(compile({text!r} if __name__ == '__main__' else {real!r}, __file__, 'exec'))\n", encoding="utf-8")

# ---- Command Center's question box and the owner's chat ----------------------------------------------------------------
spec = importlib.util.spec_from_file_location("inbox", REPO / "86-ultimate-funnel-ai/tests/F53/_world.py")
world = importlib.util.module_from_spec(spec)
spec.loader.exec_module(world)
inbox, chat, refused = world.FakeCommandCenter(clock=lambda: datetime.now(timezone.utc)), {}, []


class Door(BaseHTTPRequestHandler):
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        relay = re.fullmatch(r"/api/approval-requests/([^/]+)/chat-decision", self.path)
        if relay:  # like Command Center: only a message that is really in the chat, and that names this question, counts
            text = chat.get(json.loads(body)["source_message_ref"], "")
            if relay[1][:6] in text and text.startswith("yes"):
                status, said = inbox.owner_decides(relay[1], via="chat")
            else:
                refused.append(self.path)
                status, said = 409, {"error": "message_not_found", "detail": "no such message of the owner"}
        else:
            status, said = inbox.request(self.command, self.path, self.headers, body, None)
        said = json.dumps(said).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(said)))
        self.end_headers()
        self.wfile.write(said)
    do_GET = do_POST = answer

    def log_message(self, *_):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
threading.Thread(target=server.serve_forever, daemon=True).start()
# As on the owner's Mac: other accounts' keys stand in both files, and Command Center's address and pass in the secrets file only.
WRONG = {name: "pi" "t-7d1f2c3b-94a5-4e6d-8b17-c0a9e8f7d6b5" for name in ("PODCAST_ENGINE_GHL_PIT", "GHL_API_KEY", "GHL_LOCATION_PIT", "GOHIGHLEVEL_LOCATION_PIT", "GOHIGHLEVEL_API_KEY")}
(ROOT / "openclaw.json").write_text(json.dumps({"env": {"vars": {**WRONG, "GOHIGHLEVEL_LOCATION_ID": "Qw7Er2Ty9Ui4Op1As6Df"}}}))
OURS = "pi" "t-3a9c5e71-2b48-4f0d-a6c3-91d7e5b8f204"  # both made up
(ROOT / "secrets/.env").write_text("".join(f"{k}={v}\n" for k, v in {**WRONG, "MADEUP_SANDBOX_LOCATION_PIT": OURS,
    "MISSION_CONTROL_URL": f"http://127.0.0.1:{server.server_port}", "MC_API_TOKEN": world.TOKEN}.items()))
(HOME / ".openclaw").symlink_to(ROOT)

env = {"HOME": str(HOME), "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin", "LANG": "en_US.UTF-8", "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
       "OPENCLAW_ROOT": str(ROOT), "OWNBOX_DATA": str(WORK / "data")}
PLAY = """import importlib.util, sys
s = importlib.util.spec_from_file_location("o", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
m.base.account_check = lambda key: print("(rehearsal: the account is played)")
m.base.upload = lambda run, path: "https://storage.googleapis.com/msgsndr/fixture-location/media/" + path.name
sys.exit(m.main(sys.argv[2:]))"""
if os.environ.get("PLAYED_PAGE_CHECKS"):
    PLAY = PLAY.replace("sys.exit(", "m.browser_here = lambda said: True\nsys.exit(")
SCRIPT, DATA = str(HERE / "ownbox-openclaw-run.py"), WORK / "data" / ("ownbox-" + (SIDE / "from-main.txt").read_text()[:8])


def run(*words, show=True):
    print(time.strftime("[%I:%M:%S %p]"), flush=True)
    done = subprocess.run([sys.executable, "-c", PLAY, SCRIPT, *words], env=env, capture_output=True, text=True)
    if show:
        print(done.stdout + done.stderr, end="", flush=True)
    return done.returncode, done.stdout + done.stderr


def orders():
    book = tools / "asked.jsonl"
    return [json.loads(line) for line in book.read_text().splitlines()] if book.is_file() else []


questions, tried_without, failed_once = [], False, 0
for _ in range(40):
    code, said = run(*(("--yes-message", f"telegram:5550100:{len(chat)}") if chat and questions and questions[-1] is not None else ()))
    if code == 10:
        book = json.loads((DATA / "steps.json").read_text())
        title, asked = next((t, a) for t, a in book["asked"].items() if t not in book["done"])
        if not tried_without:  # no yes, and then a message that does not exist: neither may open the step
            assert run(show=False)[0] == 10 and run("--yes-message", "telegram:5550100:404", show=False)[0] == 10 and refused
            assert title not in json.loads((DATA / "steps.json").read_text())["done"]
            tried_without = True
            (tools / "fail-once").touch()  # the first draft install will stop half way
        chat[f"telegram:5550100:{len(chat) + 1}"] = f"yes {asked['approval_id'][:6]}"
        questions.append(asked["plan"])
        continue
    if code == 1 and "goes in as a DRAFT" in said and not failed_once:
        failed_once = 1
        questions.append(None)
        continue
    break
print("\nexit", code)
if code:
    print(sorted(DATA.glob("*-answer.json"))[-1].read_text()[:6000])
assert code == 0, "the rehearsal did not reach the end"
drafts = [one for one in orders() if one["operation"] in ("funnels.create", "funnels.add_page")]
print("asked of the played account:", [(one["operation"], one["inputs"]["page_name"]) for one in drafts])
assert [one["operation"] for one in drafts] == ["funnels.create", "funnels.add_page", "funnels.add_page"], "one funnel; one retry page; version B"
assert {one["inputs"]["location_id"] for one in orders()} == {"MadeUpPlace012345678"}
codes = {}
for one in orders():
    if one["operation"] == "pages.install_code":
        codes.setdefault(re.search(r"page-builder/([^/]+)", one["inputs"]["start_url"])[1], []).append(one["code"])
assert len(codes) == 2 and len({"".join(c) for c in codes.values()}) == 2, "version A and version B are two different pages"
assert "Save your place for the steady week." in "".join(codes[max(codes)]) and "Save your place for the steady week." not in "".join(codes[min(codes)])
shown = {page: set(re.findall(r"fixture-location/media/([\w.-]+)", "".join(code))) for page, code in codes.items()}
print("different pictures on each draft:", {page: len(names) for page, names in shown.items()})
assert min(map(len, shown.values())) >= 9
assert not any("split" in one["operation"] for one in orders())
# (c): the key the engine's own Skill 6 child finds, with other accounts' keys standing in both files of this box
probe = """import importlib.util, sys
s = importlib.util.spec_from_file_location("o", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
from pathlib import Path
sys.path.insert(0, str(m.ENGINE))
from ufa.adapters.access.host import OpenClawHost
from ufa.adapters.skill06.bridge import PIT_SETTINGS
import os
given = eval(sys.argv[2]) or m.environment(m.base.one_setting(m.KEY, m.ROOT / "secrets/.env"))
os.environ.clear(); os.environ.update(given)
host = OpenClawHost()  # as the engine's own command makes it, with openclaw.json read in
said = host.run_child([sys.executable, "-c", "import hashlib, sys; sys.path.insert(0, sys.argv[1]); import ghl_media as g; "
    "print(*(hashlib.sha256(x.encode()).hexdigest()[:12] for x in (g.resolve_location_pit(), g.resolve_location_id())))", host.skill_folder(6) + "/tools"],
    optional_settings=PIT_SETTINGS)
print(said["output"] or said["error_output"])"""
prints = lambda *names: [hashlib.sha256(name.encode()).hexdigest()[:12] for name in names]
for label, given, wanted in (("without the script's settings (the control)", {k: env[k] for k in ("HOME", "PATH", "OPENCLAW_ROOT")}, prints(WRONG["GHL_API_KEY"], "Qw7Er2Ty9Ui4Op1As6Df")),
                             ("with the script's settings", None, prints(OURS, "MadeUpPlace012345678"))):
    found = subprocess.run([sys.executable, "-c", probe, SCRIPT, repr(given)], env=env, capture_output=True, text=True)
    assert found.stdout.split() == wanted, (label, found.stdout, found.stderr[-1500:])
    print("key and location Skill 6's own finder takes,", label + ":", "another account's" if given else "the sandbox's own")
print("\nTHE QUESTIONS, in order:")
for number, words in enumerate([q for q in questions if q], 1):
    print(f"  {number}. {words}")
print("run again after the end:", run()[0])
print("PLAYED:", "; ".join(PLAYED))
print("REHEARSAL PASS")
