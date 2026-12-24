"""RUNQUIZ: the quiz, the chooser and the snapshot, typed by an agent, with Skill 71's own checkers in a real hidden browser."""
from __future__ import annotations
import json, os, re, shutil, sys, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_real_entry as entry
import test_only_in_tests as only

REVIEWER = '''import json, os, re, subprocess, sys
from pathlib import Path
argv = sys.argv[1:]
book = Path(__file__).parent / "openclaw.jsonl"
with book.open("a") as f:
    f.write(json.dumps({"argv": argv}) + "\\n")
if argv[0] != "agent":
    sys.exit(0)
brief = Path(argv[argv.index("--message-file") + 1]).read_text(encoding="utf-8")
told = re.search(r"look_dir=(\\S+)", brief)
run = Path(told.group(1)) if told else Path.cwd()
rel = re.search(r"--artifact (\\S+packet.json)", brief)
if not rel:
    print("brief without a packet", brief[:500]); sys.exit(1)
packet = json.loads((run / rel.group(1)).read_text())
flag = [x for x in ("--look-only", "--live") if x in brief]
skill = Path(os.environ.get("REV_SKILL71") or (Path(__file__).parents[1] / "box/skills/71-blackceo-signature-page"))
from PIL import Image
cell, im = 18, Image.open(run / packet["sight_test"]["path"]).convert("L")
letters = {k: v for k, v in json.loads((skill / "assets/visual-standards/sight-test/letters.json").read_text()).items()}
word = ""
for i in range((im.width // cell - 3) // 6):
    grid = ["".join("1" if im.getpixel(((2 + 6 * i + x) * cell + 9, (2 + y) * cell + 9)) < 128 else "0" for x in range(5)) for y in range(7)]
    word += next(k for k, v in letters.items() if v == grid)
def go(*a):
    d = subprocess.run([sys.executable, *map(str, a)], capture_output=True, text=True, cwd=run)
    with (Path(__file__).parent / "reviewer.log").open("a") as f:
        f.write(f"{a[0]} {a[1:4]} -> {d.returncode}: {d.stdout[-900:]} {d.stderr[-900:]}\\n")
    return d.returncode
stage = packet["stage"]
go(skill / "scripts/visual_check.py", "sight-test", run, *flag, "--word", word)
scores = {line: {"score": 9, "note": f"Seen in section 1 and part 1: {line} holds up well at both widths."} for line in packet["lines_to_score"]}
for n in (1, 2):
    go(skill / "scripts/write_review.py", run, stage, f"visual-check-{n}", "--artifact", rel.group(1), "--author-session", packet["builder_session"],
       "--scores", json.dumps(scores), "--verdict", "pass", "--performed-check", "Opened every picture and scored each line.",
       "--next-current-artifact", "the page's install")
go(skill / "scripts/visual_check.py", "verify", run, *flag)
'''
# the client's account behind the real caf: what the location holds, and a pipeline made
CAF = '''import json, sys
from pathlib import Path
kept = Path(__file__).with_suffix(".json")
world = json.loads(kept.read_text()) if kept.is_file() else {"pipelines": [], "tags": [], "customFields": [], "customValues": [], "forms": [], "workflows": []}
argv = [w for w in sys.argv[3:] if w != "--json"]
with Path(__file__).with_name("asked.jsonl").open("a") as f: f.write(json.dumps(sys.argv) + "\\n")
if argv[0] == "--location-id": argv = argv[2:]
lists = {"opportunities pipelines": "pipelines", "locations tags": "tags", "locations custom-fields": "customFields", "locations custom-values": "customValues", "forms list": "forms", "workflows list": "workflows"}
two = " ".join(argv[:2])
if two in lists: answer = {lists[two]: world[lists[two]]}
elif two == "pipelines create":
    stages = [argv[i + 1] for i, w in enumerate(argv) if w == "--stage"]
    row = {"id": f"pipe-{len(world['pipelines']) + 1}", "name": argv[argv.index("--name") + 1], "stages": [{"name": s, "position": n} for n, s in enumerate(stages)]}
    world["pipelines"].append(row); answer = {"id": row["id"], "verified": True}
else: sys.exit("not played: " + two)
kept.write_text(json.dumps(world)); print(json.dumps(answer))
'''
BROWSER = r'''"""The browser, played: it opens the page file, says its words back, finds nothing to measure wrong, and pictures it as a plain sheet."""
import contextlib, io, re, sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit


class Error(Exception):
    pass


TimeoutError = Error
BOX = {"left": 24, "top": 40, "right": 360, "bottom": 100}
SECTION = {"tag": "section", "rect": {**BOX, "left": 0, "top": 0, "right": 390, "bottom": 844, "width": 390, "height": 844}}
SEEN = {"texts": [], "gaps": [], "blocks": [], "pictures": [], "headline": BOX, "height": 844, "width": 390, "page_height": 1200, "hidden_controls": 0, "embeds": 0,
        "targets": [{"name": "a button", "prose": False, "button": True, "stays": False, "box": {**BOX, "top": 200, "bottom": 260}, "focus": ["outline: 2px solid"]}]}


class Page:
    width, html = 390, ""

    def set_viewport_size(self, size):
        self.width = size["width"]

    def goto(self, url, **_):
        self.html = Path(unquote(urlsplit(url).path)).read_text(encoding="utf-8")

    def reload(self, *_, **__):
        pass

    wait_for_function = emulate_media = set_default_timeout = reload

    def evaluate(self, script, *_):
        name = next((key for module in list(sys.modules.values()) for key, value in list(getattr(module, "__dict__", {}).items())
                     if key.endswith("_JS") and value == script), None)
        clear = {"scrollWidth": self.width, "innerWidth": self.width, "clipped": []}
        words = re.sub(r"(?is)<(style|script|title)\b.*?</\1>|<!--.*?-->|<[^>]+>", " ", self.html)
        shown = [{"tag": tag, "action": tag in ("a", "button"), "block": None, "text": re.sub(r"<[^>]+>", "", text), "left": 24, "right": 360, "stays": False, "look": "one",
                  "top": 40 if tag == "h1" else 200, "bottom": 100 if tag == "h1" else 260} for tag, text in re.findall(r"(?is)<(h1|a|button)\b[^>]*>(.*?)</\1>", self.html)]
        return {"PHONE_JS": shown, "FONTS_JS": {"bad": [], "unavailable": []}, "IMAGES_JS": {"imgs": [], "slots": []}, "FOUNDER_JS": {"present": False}, "OVERFLOW_JS": clear,
                "WRAP_JS": clear, "INNERTEXT_JS": __import__("html").unescape(words), "HEIGHT_JS": 1200, "LAYOUT_JS": {"sections": []}, "MEASURE_JS": dict(SEEN),
                "LAB_JS": {"load_seconds": 1.0, "page_jump": 0.0}, "LOGO_JS": {"found": True, "visible": True}}.get(name, [])

    def add_style_tag(self, **_):
        return SimpleNamespace(evaluate=lambda *_: None)

    def screenshot(self, path=None, full_page=False, clip=None):
        from PIL import Image
        size = (int(clip["width"]), int(clip["height"])) if clip else (self.width, 1200 if full_page else 1000)
        raw = io.BytesIO()
        Image.new("RGB", size, "white").save(raw, "PNG")
        if path:
            Path(path).write_bytes(raw.getvalue())
        return raw.getvalue()


@contextlib.contextmanager
def sync_playwright():
    context = SimpleNamespace(pages=[Page()], close=lambda: None, new_cdp_session=lambda page: SimpleNamespace(send=lambda *_: None))
    yield SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=lambda *_, **__: context))
'''
PLAYED = not os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
OUT = Path(os.environ.get("RQF_OUT", "/dev/null"))

class Box(only.TestWhatOnlyATestWroteBefore):
    def lay(self, folder, played):
        """Skill 71 and the shared design folder are the repository's own, whole: nothing in them is played."""
        if folder.startswith((entry.SKILL71, "shared-utils")):
            top = folder.split("/")[0]
            here = self.box / "skills" / top
            here.parent.mkdir(parents=True, exist_ok=True)
            if here.exists():
                return
            if PLAYED:
                shutil.copytree(entry.REPO / top, here, copy_function=os.link, ignore=shutil.ignore_patterns("tests", "__pycache__"))
                beside = "scripts" if top == entry.SKILL71 else "signature_launch/design/conversion"
                self.program(f"box/skills/{top}/{beside}/playwright/__init__.py", "")
                self.program(f"box/skills/{top}/{beside}/playwright/sync_api.py", BROWSER)
            else:
                here.symlink_to(entry.REPO / top)
            return
        super().lay(folder, played)

    def setUp(self):
        super().setUp()
        self.program("bin/openclaw.py", REVIEWER)
        (self.folder / "bin/openclaw").unlink(); (self.folder / "bin/openclaw").symlink_to("/bin/sh")  # this Mac holds a freshly written program at launch
        venv = self.folder / "box/tools/convert-and-flow-cli/.venv/bin"
        (venv / "python").unlink(); (venv / "python").symlink_to("/bin/sh")
        (self.folder / "bin/cli_anything.gohighlevel").write_text(f'exec "{sys.executable}" "{venv}/played.py" -m cli_anything.gohighlevel "$@"\n')
        for word in ("agent", "message"):
            (self.folder / "bin" / word).write_text(f'exec "{sys.executable}" "{self.folder}/bin/openclaw.py" {word} "$@"\n')
        if not (self.box / "skills/86-ultimate-funnel-ai").exists():
            (self.box / "skills/86-ultimate-funnel-ai").symlink_to(entry.REPO / "86-ultimate-funnel-ai")
        self.env.update(SP_CONTENT_MODEL="client-strongest-model", SP_CONTENT_PROVIDER="client-provider")
        (self.box / "skills" / entry.SKILL6 / "SKILL.md").symlink_to(entry.REPO / entry.SKILL6 / "SKILL.md")
        self.program("box/tools/convert-and-flow-cli/.venv/bin/played.py", CAF)
        for name in ("TMPDIR", "PLAYWRIGHT_BROWSERS_PATH"):
            if os.environ.get(name): self.env[name] = os.environ[name]
        (self.folder / "home/walk-env.json").write_text(json.dumps({k: os.environ[k] for k in ("TMPDIR", "PLAYWRIGHT_BROWSERS_PATH") if k in os.environ}))
        self.env["PATH"] = str(Path(sys.executable).parent) + ":" + self.env["PATH"]

    def tell(self, *words):
        print("WALK", *(str(w)[:1500] for w in words), flush=True)

    def tryit(self, action, inputs, *more):
        done = subprocess.run([sys.executable, "-m", "ufa.campaign.commands.run", "--client", entry.CLIENT, "--run", entry.RUN, "--action", action,
                               "--inputs-file", self.file(f"{action}.json", inputs), *more], cwd=entry.ENGINE, env=self.env, capture_output=True, text=True, timeout=240)
        self.tell(f"\n### {action} {more} exit={done.returncode}\n", done.stdout[:3500], done.stderr[-2500:])
        log = self.folder / "bin/reviewer.log"
        if log.is_file(): self.tell("reviewer:", log.read_text()[-1500:]); log.unlink()
        try: return json.loads(done.stdout)
        except ValueError: return {"state": "broken", "details": {}, "message": done.stderr[-400:]}

for name in dir(only.TestWhatOnlyATestWroteBefore):
    if name.startswith("test_"): setattr(Box, name, None)

SEO = lambda p: {"title": "The steady week", "description": "Own your week.", "keywords": ["steady week"], "author": "Example Company", "canonical": f"https://www.example.com{p}"}
QUESTIONS = [{"question": "Who do you work with?", "required": True, "options": [
    {"label": "Just me", "tag": "solo"}, {"label": "A small team", "tag": "teams"}]}]


class TestRunQuiz(Box):
    def test_quiz(self):
        fixture, inbox = self.answered_intake(), self.owners_inbox()
        self.connect(); self.ask("campaign.start", {"goal": "Fill the steady week."}); self.ask("offer.read_profile", {})
        answers = {"offer_name": "The steady week", "primary_action": "Register", "quality_outcome": "Attended", "terms": "No card needed today.", "start_date": "2027-02-04"}
        after = self.decided(inbox, "offer.answer", {"name": "audience_profile", "value": "Solo; Teams"}, 'The offer\'s audience_profile is "Solo; Teams"', "offer")
        while after["next_question"]:
            n = after["next_question"]["name"]; v = answers.pop(n)
            after = self.decided(inbox, "offer.answer", {"name": n, "value": v}, f'The offer\'s {n} is "{v}"', "offer")
        got = self.tryit("audiences.propose", {"request": "One page for solo owners and one for small teams."})
        tags = [a["tag"] for a in got["details"]["audiences"]]
        asked = self.tryit("audiences.decide", {"decisions": [{"tag": t, "decision": "keep"} for t in tags]})
        inbox.owner_decides(asked["details"]["approval_id"], via="chat")
        self.tryit("audiences.decide", {"decisions": [{"tag": t, "decision": "keep"} for t in tags]}, "--approval", asked["details"]["approval_id"])
        words = self.run_dir / "page/solo"; words.mkdir(parents=True)
        (words / "version-b-changes.json").write_text(json.dumps(entry.B_WORDS)); (words / "version-b-approved-copy.md").write_text(entry.B_WORDS["form_headline"] + "\n")
        shutil.copytree(words, self.run_dir / "page/teams")
        brief = self.ask("ads.match_page", {"supplied_ad": {"promise": fixture.copy_map["1"]["headline"], "offer": "The steady week"}, "intent": "one product"})["ad_match_brief"]
        planned = self.tryit("pages.plan", {"promise_id": "promise-1", "page_kind": "sales", "ad_match_brief": brief})
        self.assertEqual("done", planned["state"], planned)
        plan = self.kept("page_plan")
        self.tell("PLAN", json.dumps(plan)[:3000])
        q = json.loads(json.dumps(QUESTIONS))
        if len(tags) > 1:
            q[0]["options"][0]["tag"], q[0]["options"][1]["tag"] = tags[0], tags[1]
        else:
            q[0]["options"] = [{"label": "Just me", "tag": tags[0]}, {"label": "Someone else", "tag": "default"}]
        said = self.tryit("quiz.build", {"questions": q, "brand_file": "private/brand.json", "title": "Which week is yours?", "intro": "One short question."})
        self.assertEqual("done", said["state"], said)
        for f in self.run_dir.rglob("validate-*.json"):
            d = json.loads(f.read_text()); self.tell("CHECKED", f.name, d.get("mode"), len(d.get("errors") or []), json.dumps([str(e)[:170] for e in d.get("errors") or []][:70]))
        self.tell("KEPT", (self.run_dir / "copy/public-copy.md").read_text()[:200])
        installed = self.tryit("quiz.install", {"funnel_name": "Steady week", "path": "/quiz"})
        self.assertEqual("done", installed["state"], installed)
        pid = installed["details"].get("page_id") or "page-1"
        self.tryit("quiz.publish", {"page_id": pid})
        self.tryit("quiz.publish", {"page_id": pid}, *self.yes(inbox, "publish", "page.publish", {"kind": "page", "id": "run-a:quiz-page:A", "revision": 2}))
        dest = self.tryit("destination.save", {
            "destination_id": None, "promise_id": "promise-1", "target": {"kind": "page", "ref": "page-1"}, "approved_tags": tags, "default_page_key": tags[0], "default_approval_id": None,
            "pages": [{"page_key": t, "address": f"https://www.example.com/{t}", "rules": {}, "state": "draft", "versions": [{"version": "A", "revision": 1, "page_id": f"page-{i+1}"}]} for i, t in enumerate(tags)]})
        self.tryit("chooser.build", {"destination_id": dest["details"].get("destination_id") or "none"})

    def test_landing_pages_real(self):
        """page.build + page.install of the landing page, with the real checkers."""
        self.answered_intake(); self.connect(); self.ask("campaign.start", {"goal": "Fill the steady week."})
        self.tryit("page.build", {"page_key": "solo", "page_kind": "sales", "promise_id": "promise-1", "offer_revision": 1, "design_system": 2,
            "visitor_temperature": "cold", "ad_match_brief": None, "form_id": None, "picture_limit": 0, "picture_approval_id": None})
        self.tryit("page.install", {"page_key": "solo", "version": "A", "revision": 1, "funnel_id": None, "funnel_name": "Steady week", "page_id": None,
            "page_name": "Solo owners", "path": "/solo", "chooser_file": None, "seo": SEO("/solo")})

    def test_snapshot(self):
        inbox = self.owners_inbox(); self.connect(); self.ask("campaign.start", {"goal": "Fill the steady week."})
        [b] = self.kept("binding")
        self.tryit("snapshot.plan", {})
        t = ("--target-file", self.file("binding.json", {"kind": "binding", "id": b["binding_id"]}))
        plan = self.tryit("snapshot.plan", {}, *t)
        if plan["state"] != "done": return
        pid = plan["details"]["plan_id"]
        pt = ("--target-file", self.file("plan.json", {"kind": "binding", "id": pid}))
        self.tryit("snapshot.install", {}, *pt)
        asked = self.tryit("approval.ask", {"request": plan["details"]["approval_request"]}, *pt)
        if asked["details"].get("approval_id"):
            inbox.owner_decides(asked["details"]["approval_id"])
            self.tryit("snapshot.install", {}, *pt, "--approval", asked["details"]["approval_id"])
        again = self.tryit("snapshot.plan", {}, *t)
        world = json.loads((self.folder / "box/tools/convert-and-flow-cli/.venv/bin/played.json").read_text())
        ids = [p["id"] for p in world["pipelines"]]
        self.tell("MADE", world)
        if not ids: return
        ret = self.tryit("snapshot.retire", {"target_ids": ids}, *t)
        req = ret["details"].get("approval_request")
        if req:
            a = self.tryit("approval.ask", {"request": req}, "--target-file", self.file("ret.json", req["object"]))
            if a["details"].get("approval_id"):
                inbox.owner_decides(a["details"]["approval_id"])
                self.tryit("snapshot.retire", {"target_ids": ids}, *t, "--approval", a["details"]["approval_id"])
        self.tell("CAF", (self.folder / "box/tools/convert-and-flow-cli/.venv/bin/asked.jsonl").read_text()[-3000:])

    def test_whole_funnel(self):
        import shutil
        inbox = self.owners_inbox()
        self.program("box/tools/convert-and-flow-cli/.venv/bin/played.py", only.CAF)
        self.connect(); self.ask("campaign.start", {"goal": "Fill the steady week."})  # no Skill 71 landing run: Skill 56 builds these pages
        self.ask("full_funnel.start", {"offer_revision": 1}, "--agent", "ceo")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        for stage, status, file in (("P0", "done", "offer-spec.json"), ("P1", "done", "funnel-spec.json"), ("P2", "approved", "copy.json"),
                                    ("P2e", "approved", "email-sequence.json"), ("P3", "done", "assets-manifest.json")):
            (self.run_dir / file).write_text(json.dumps({"stage": stage}), encoding="utf-8")
            self.ask("full_funnel.mark", {"stage": stage, "status": status, "result_ref": file})
        work = self.run_dir / "page-set/momentum/work"
        shutil.copytree(entry.REPO / "56-sales-page-assets/examples/golden-momentum", work, ignore=shutil.ignore_patterns("broken-variants", "PROCESS-CERTIFICATE*", "*.py", "README*"))
        (work / "routing").mkdir(exist_ok=True)
        (work / "routing/model-content-receipt.json").write_text(json.dumps({"role": "content", "model": "the-clients-model", "provider": "openrouter", "tier": "content"}))
        for number, folder in ((56, "56-sales-page-assets"), (49, "49-signature-funnel")):
            if not (self.box / "skills" / folder).exists(): (self.box / "skills" / folder).symlink_to(entry.REPO / folder)
        built = self.tryit("page_set.build", {"set_key": "momentum", "style": "direct_response", "offer_revision": 1, "steps": ["main", "upsell", "downsell", "thank_you"]})
        for sub in (self.run_dir / "page-set/momentum/looks").rglob("result.json"): self.tell(sub, sub.read_text()[:300])
        self.assertEqual("done", built["state"], built)
        (self.run_dir / "pages-manifest.json").write_text(json.dumps(built["details"]), encoding="utf-8")
        self.tryit("full_funnel.mark", {"stage": "P4", "status": "done", "result_ref": "pages-manifest.json"})
        self.tryit("full_funnel.mark", {"stage": "P4", "status": "verified", "result_ref": "pages-manifest.json"})
        steps = built["details"].get("steps") or []
        funnel = None
        for one in steps:
            key = one["page_key"]
            got = self.tryit("page.install", {"page_key": key, "version": "A", "revision": one["revision"], "funnel_id": funnel, "funnel_name": None if funnel else "Momentum",
                "page_id": None, "page_name": key, "path": f"/{key}", "chooser_file": None, "seo": SEO(f"/{key}")})
            funnel = funnel or got["details"].get("funnel_id")
        key = steps[0]["page_key"] if steps else "momentum-main"
        thing = {"kind": "form", "id": f"run-a:{key}"}
        plan = self.tryit("form.prerequisites", {"page_key": key, "tags": ["ufa-solo-a"], "fields": [
            {"key": "visit_ref", "label": "Visit", "type": "hidden"}, {"key": "aud", "label": "Audience", "type": "hidden"}]}, *self.yes(inbox, "automation_write", "form.prerequisites", thing))
        form = self.tryit("form.build", {"page_key": key, "version": "A", "plan_file": plan["details"].get("plan_file") or "none"})["details"].get("form_id") or "form-1"
        self.tryit("destination.save", {"destination_id": None, "promise_id": "promise-1", "target": {"kind": "page", "ref": "page-1"}, "approved_tags": ["solo"], "default_page_key": key,
            "default_approval_id": None, "pages": [{"page_key": key, "address": f"https://www.example.com/{key}", "rules": {}, "state": "published", "versions": [{"version": "A", "revision": 1, "page_id": "page-1"}]}]})
        (self.run_dir / "emails").mkdir(exist_ok=True)
        (self.run_dir / "emails/1.html").write_text("<p>Thanks for signing up. See you Thursday at 7.</p>", encoding="utf-8")
        flow = {"kind": "workflow", "id": f"run-a:{key}"}
        got = self.tryit("follow_up.draft", {"page_key": key, "form_id": form, "start_tag": "ufa-solo-a", "re_entry": "once", "emails": [{"subject": "Your seat is saved", "body_file": "emails/1.html"}]},
            *self.yes(inbox, "automation_write", "follow_up.draft", flow), *self.yes(inbox, "plan_build", "follow_up.draft", flow, plan_answers={"publish": "DRAFT", "reentry": "ONCE"}))
        self.assertEqual("done", got["state"], got)
        (self.run_dir / "workflow-receipts.json").write_text(json.dumps(got["details"]), encoding="utf-8")
        self.tryit("full_funnel.mark", {"stage": "P5", "status": "done", "result_ref": "workflow-receipts.json"})
        self.tryit("campaign.go", {})
        store = only.Store(host=only.OpenClawHost(home=self.box, settings={}), now=lambda: only.datetime.now(only.timezone.utc))
        self.tell("JOBS", [(j["inputs"].get("stage"), j["state"]) for j in store.jobs(entry.CLIENT, entry.RUN)])
