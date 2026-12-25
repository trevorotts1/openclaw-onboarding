"""REHEARSAL of ownbox-claude-nine-run.py, on a computer of GitHub (rehearse.sh). No real key, account, model, 9Router, OpenClaw or
Claude program; no hidden Claude session; no window opens.

  bash rehearse.sh     starts this there, on the engine nine-now stands on

Real: the script, the claude-nine pack and its store, every page builder and page check with a real windowless browser, the
question at the terminal, and the look's own program with all its checks. Played: see PLAYED.
"""
import hashlib, json, os, pty, re, select, shlex, shutil, subprocess, sys, time
from pathlib import Path

PLAYED = ("the account check", "the picture upload to the media library", "the web address of each picture (the company's own files, handed to the browser)",
          "the browser that works in Convert & Flow (creates pages, fills code, reads back)", "the account's funnel and page list",
          "Skill 6's look at what this Mac can do", "the claude-nine program (a stand-in does the reviewer's written steps and gives every line a 9; nobody judged the pages)",
          "the word on the sight-test picture (handed to the stand-in)", "the owner's typed yes", "the owner's guard and its leave for hidden sessions (a stand-in in this throwaway home)")
HERE = Path(__file__).resolve().parent
SIDE, REPO = HERE / "nine-now", HERE / "openclaw-now/skills"  # the played account is the engine's own, from its tests
WORK = Path(os.environ.get("REHEARSAL_WORK") or HERE / "reh-nine").resolve()
HOME, SKILLS, DATA = WORK / "home", WORK / "skills", WORK / "data"
sys.path[:0] = [str(REPO / "86-ultimate-funnel-ai/tests/F60"), str(REPO / "86-ultimate-funnel-ai")]
import test_real_entry as entry  # noqa: E402  the engine's own played account
import test_whole_path as whole  # noqa: E402

shutil.rmtree(WORK, ignore_errors=True)
(HOME / "Library/Caches").mkdir(parents=True)
(HOME / "tmp").symlink_to(os.environ["TMPDIR"])
(HOME / "company-pictures").symlink_to(HERE / "company/pictures")
subprocess.run(["/bin/cp", "-Rc", SIDE / "skills", SKILLS], check=True)
shutil.copy(SIDE / "from-main.txt", WORK)
(HOME / "Library/Caches/ms-playwright").symlink_to(os.environ["PLAYWRIGHT_BROWSERS_PATH"])
SIX = SKILLS / "ghl-install-pages"
with (SKILLS / "ultimate-funnel-ai/standalone/engine/86-ultimate-funnel-ai" / "ufa/experiments/finish/finish.py").open("a", encoding="utf-8") as book:  # the one form the played account holds; every other address is really read
    book.write("""

_really_get = _http_get
def _http_get(url, timeout=HTTP_TIMEOUT_SECONDS):
    if url == "https://api.leadconnectorhq.com/widget/form/MadeUpForm0123456789":
        return {"ok": True, "status": 200, "body": '{"formPayload":{"locationId":"MadeUpPlace012345678"}}'}
    return _really_get(url, timeout)
""")
nine = lambda text: text.replace(str(REPO / "06-ghl-install-pages"), str(SIDE / "skills/ghl-install-pages"))
own_page = entry.BROWSER.replace('for one in asked())', 'for one in asked() if one["code"] and one["inputs"]["start_url"].split("page-builder/")[1].split("/")[0].split("?")[0] in url)')
assert own_page != entry.BROWSER
FAIL = '''
_answer = answer
def answer(operation, inputs, input_dir):
    fail = Path(__file__).parent / "fail-once"
    if operation == "pages.install_code" and fail.exists():
        fail.unlink()
        return {"status": "NEEDS_BROWSER_RECOVERY", "reason": "rehearsal: the editor stopped"}
    return _answer(operation, inputs, input_dir)
'''
for name, text in {"account.py": whole.OWN_IDS + FAIL, "capability_probe.py": entry.PROBE, "ghl_verify.py": whole.VERIFIER,
                   "ghl_builder.py": own_page, "ghl_funnels_read.py": whole.LISTS, "playwright_recipes/host.py": whole.CHECKED}.items():
    (SIX / "tools" / name).write_text(nine(text), encoding="utf-8")
(SIX / "tools/fail-once").touch()  # the first draft stops half way
checker = SKILLS / "blackceo-signature-page/scripts/visual_check.py"
text = checker.read_text(encoding="utf-8")
told = text.replace('    word = new_word()\n', f'    word = new_word()\n    Path({str(WORK / "word")!r}).write_text(word)\n', 1)
assert told != text
checker.write_text(told, encoding="utf-8")


# ---- the stand-in for the claude-nine program: the script finds it where the real wrapper lies ---------------------------
REVIEWER = '''import json, re, subprocess, sys
from pathlib import Path
WORK = Path(%r)
text = sys.argv[sys.argv.index("-p") + 1]
packet = Path(re.search(r"The packet is (.+?/packet\\.json), and every", text)[1])
run_dir = Path(re.search(r"<run_dir> is (.+?)\\. The packet is", text)[1])
scripts = re.search(r"by its full path, in (.+?)\\.\\n", text)[1]
stage = re.search(r"look, round \\d of \\d \\((.+?)\\)", text)[1]
held = json.loads(packet.read_text())
flag = ["--look-only"] if stage == "look-only" else []
for one in held["pictures"]:
    assert (run_dir / one["path"]).stat().st_size > 1000, one
scores = json.dumps({line: {"score": 9, "note": "Section 4 shows clear headings, even spacing and a button that is easy to find."} for line in held["lines_to_score"]})
review = lambda n: ["write_review.py", run_dir, stage, f"visual-check-{n}", "--artifact", packet.relative_to(run_dir), "--author-session", held["builder_session"],
                    "--scores", scores, "--verdict", "pass", "--performed-check", "Opened every picture of the packet and scored each line.",
                    "--next-current-artifact", "the draft install"]
wrong = 0
for step in (["visual_check.py", "sight-test", run_dir, *flag, "--word", (WORK / "word").read_text()], review(1), review(2), ["visual_check.py", "verify", run_dir, *flag]):
    done = subprocess.run([sys.executable, "-B", f"{scripts}/{step[0]}", *map(str, step[1:])], capture_output=True, text=True)
    print(done.stdout, done.stderr)
    wrong += done.returncode != 0
with (WORK / "looks.jsonl").open("a") as book:
    book.write(json.dumps({"stage": stage, "pictures": len(held["pictures"]), "wrong": wrong, "model": sys.argv[sys.argv.index("--model") + 1]}) + "\\n")
sys.exit(wrong != 0)
''' % str(WORK)
(WORK / "reviewer.py").write_text(REVIEWER)
real = HERE / "nine-direct/claude-nine"  # only in the throwaway copy: rehearse.sh never takes the real wrapper along
real.parent.mkdir(exist_ok=True)
real.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -B {shlex.quote(str(WORK / 'reviewer.py'))} \"$@\"\n")
real.chmod(0o755)
guard = HOME / "execution-contract-guard/src/ecg"
guard.mkdir(parents=True)
(guard / "__init__.py").write_text("")
(guard / "policy.py").write_text("from pathlib import Path\ndef headless_grant_valid():\n    return (Path.home() / 'leave').is_file(), ''\n")
# other accounts' keys stand in this home's OpenClaw file, as on the owner's Mac
WRONG = {name: "pi" "t-7d1f2c3b-94a5-4e6d-8b17-c0a9e8f7d6b5" for name in ("PODCAST_ENGINE_GHL_PIT", "GHL_API_KEY", "GHL_LOCATION_PIT", "GOHIGHLEVEL_LOCATION_PIT", "GOHIGHLEVEL_API_KEY")}
OURS = "pi" "t-3a9c5e71-2b48-4f0d-a6c3-91d7e5b8f204"  # both made up
(HOME / ".openclaw/secrets").mkdir(parents=True)
for place in (".openclaw/secrets/.env", ".openclaw/.env"):
    (HOME / place).write_text("".join(f"{k}={v}\n" for k, v in {**WRONG, "GOHIGHLEVEL_LOCATION_ID": "Qw7Er2Ty9Ui4Op1As6Df", "MADEUP_SANDBOX_LOCATION_PIT": OURS}.items()))

env = {"HOME": str(HOME), "PATH": str(Path(sys.executable).parent) + ":/opt/homebrew/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8", "TERM": "dumb",
       "TMPDIR": os.environ["TMPDIR"], "OWNBOX_SKILLS": str(SKILLS), "OWNBOX_DATA": str(DATA)}
PLAY = """import importlib.util, sys
s = importlib.util.spec_from_file_location("o", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
m.base.account_check = lambda key: print("(rehearsal: the account is played)")
m.router_listens = lambda: True
m.base.upload = lambda run, path: "https://storage.googleapis.com/msgsndr/fixture-location/media/" + path.name
sys.exit(m.main(sys.argv[2:]))"""
SCRIPT = str(HERE / "ownbox-claude-nine-run.py")


def run(answer):
    """One start in a terminal of its own; `answer(question)` is what the person types."""
    print(time.strftime("\n[%I:%M:%S %p] started"), flush=True)
    ours, theirs = pty.openpty()
    child = subprocess.Popen([sys.executable, "-B", "-c", PLAY, SCRIPT], stdin=theirs, stdout=theirs, stderr=theirs, env=env, start_new_session=True,
                             preexec_fn=lambda: __import__("fcntl").ioctl(0, __import__("termios").TIOCSCTTY, 0))
    os.close(theirs)
    said, new = "", ""
    while True:
        if select.select([ours], [], [], .3)[0]:
            try:
                piece = os.read(ours, 65536).decode("utf-8", "replace")
            except OSError:
                break
            if not piece:
                break
            print(piece, end="", flush=True)
            said, new = said + piece, new + piece
            if "Type yes to approve" in new and new.rstrip().endswith(":"):
                os.write(ours, (answer(new) + "\n").encode())
                new = ""
        elif child.poll() is not None:
            break
    return child.wait(60), said


def orders():
    book = SIX / "tools/asked.jsonl"
    return [json.loads(line) for line in book.read_text().splitlines()] if book.is_file() else []


questions = []


def yes(question):
    questions.append(re.search(r"Say yes only to this exact action:\s*(.+?)\s*Type yes", question, re.S)[1].replace("\r", ""))
    return "yes"


code, said = run(yes)
assert code == 1 and "does not allow hidden Claude sessions" in said and not (DATA / "steps.json").exists(), "without the owner's leave nothing starts"
(HOME / "leave").touch()
code, said = run(lambda question: "no")
assert code == 1 and "no yes was given" in said and not json.loads((DATA / "steps.json").read_text())["done"].get("Offer: every fact"), "a no saves nothing"
code, said = run(yes)
assert code == 1 and "goes in as a DRAFT" in said, "the first draft was made to stop half way"
code, said = run(yes)
assert code == 0, "the rehearsal did not reach the end"
drafts = [one for one in orders() if one["operation"] in ("funnels.create", "funnels.add_page")]
print("\nasked of the played account:", [(one["operation"], one["inputs"]["page_name"], one["inputs"].get("path")) for one in drafts])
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
assert not any("split" in one["operation"] or "publish" in one["operation"] for one in orders())
looks = [json.loads(line) for line in (WORK / "looks.jsonl").read_text().splitlines()]
print("\nTHE LOOK: starts of the stand-in:", looks)
assert looks and not any(one["wrong"] for one in looks) and {one["model"] for one in looks} == {"deepseek-chain[1m]"}
probe = """import importlib.util, os, sys
s = importlib.util.spec_from_file_location("o", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
given = eval(sys.argv[2]) or m.environment(m.base.one_setting(m.base.KEY)); os.environ.clear(); os.environ.update(given)
sys.path[:0] = [str(m.PACK), str(m.PACK / "standalone/engine/86-ultimate-funnel-ai")]
from standalone.nine_host import ClaudeNineHost
from ufa.adapters.skill06.bridge import PIT_SETTINGS
host = ClaudeNineHost()
said = host.run_child([sys.executable, "-c", "import hashlib, sys; sys.path.insert(0, sys.argv[1]); import ghl_media as g; "
    "print(*(hashlib.sha256(x.encode()).hexdigest()[:12] for x in (g.resolve_location_pit(), g.resolve_location_id())))", host.skill_folder(6) + "/tools"], optional_settings=PIT_SETTINGS)
print(said["output"] or said["error_output"])"""
prints = lambda *names: [hashlib.sha256(name.encode()).hexdigest()[:12] for name in names]
found = subprocess.run([sys.executable, "-B", "-c", probe, SCRIPT, "None"], env=env, capture_output=True, text=True)
control = subprocess.run([sys.executable, "-B", "-c", probe, SCRIPT, repr({k: env[k] for k in ("HOME", "PATH")})], env=env, capture_output=True, text=True)
print("key and location Skill 6's own finder takes: with the script's settings", "the sandbox's own" if found.stdout.split() == prints(OURS, "MadeUpPlace012345678") else ("WRONG", found.stdout, found.stderr[-800:]),
      "| without them (the control)", "another account's" if control.stdout.split() == prints(WRONG["GHL_API_KEY"], "Qw7Er2Ty9Ui4Op1As6Df") else (control.stdout, control.stderr[-800:]))
assert found.stdout.split() == prints(OURS, "MadeUpPlace012345678")
print("\nTHE QUESTIONS, in order:")
for number, words in enumerate(questions, 1):
    print(f"  {number}. " + " / ".join(words.split("\n")))
before = len(orders())
again, said = run(yes)
assert again == 0 and len(orders()) == before and "DONE. Two drafts" in said
print("PLAYED:", "; ".join(PLAYED))
print("REHEARSAL PASS")
