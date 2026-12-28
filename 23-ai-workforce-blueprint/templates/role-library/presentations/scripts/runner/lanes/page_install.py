"""The page install lane (U19): the finished pages go into Convert and Flow as drafts, by themselves.

  install/<role>  -> pages/<role>-install.json   one for each asked page: sales, checkout, vsl
  publish/pages   -> pages/publish.json          asks once, after every install: "Publish now?"

An install is done only when a read-back shows every page is not live. When Convert and Flow is not
connected, or the install cannot run without a person, the run asks connect_pages and the page files
come as a zip. Nothing here publishes without the person's own "Publish now" (owner decision D7): the
15 minute timer can only pick "Not yet. Look first." and publish_pages_with_person_yes refuses any
answer that is not a person's.

The three unknowns of 02 R32, read from the Skill 06 and Skill 44 script trees:

1. Can it run with no person there? Yes by design: ghl_form_builder._seed_and_land signs in with the
   saved token in a hidden browser, with no login form, and ghl_rest_canvas's calls run inside it. It
   needs Skill 03's agent-browser at the version Skill 06 pins. NOT PROVEN on a real Mac, VPS or
   Docker box: that is the live part on the operator test location. If it cannot, the zip.
2. Where is the token? ghl_auth.resolve_refresh_token: the file GHL_REFRESH_TOKEN_FILE names, then
   the environment, then the box's secrets files. This lane calls that and keeps no copy.
3. What is a draft? ghl_rest_canvas.page_autosave saves with pageType "draft" and the live
   pageVersion does not move. Live is pageType "published" or "live". NOT PROVEN: that the page record
   of a page that was never published names its pageType. If it does not, the install is not called
   done.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import html
import json
import os
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import ghl_external_installer as installer  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.ladder import RUNG_ORDER  # noqa: E402
from runner.lanes.pages import run_facts  # noqa: E402
from runner.unit_api import Failed, Unit, UnitFailed  # noqa: E402

ROLES = ("sales", "checkout", "vsl")
PAGE_LABEL = {"sales": "Sales page", "checkout": "Checkout page", "vsl": "Video page"}
LANE_FOR_ROLE = {role: "%s_page" % role for role in ROLES}
PHASE_FOR_ROLE = {"sales": installer.PHASE_GHL_SALES, "checkout": installer.PHASE_GHL_SALES,
                  "vsl": installer.PHASE_GHL_VSL}
LAST_RUNG = RUNG_ORDER["other"][-1]
POLL_SECONDS = 1.0
ASKED_BY = "run"  # both questions are about the whole run, so each is asked once

# The words of the screen inventory, Part 4.
CONNECT = ("Connect Convert and Flow so I can install your pages, or get the page files as a zip?",
           ({"key": "A", "label": "Connect"}, {"key": "B", "label": "Get the page files as a zip"}), "B")
PUBLISH = ("Your pages are ready as drafts. Publish now?",
           ({"key": "A", "label": "Not yet. Look first."}, {"key": "B", "label": "Publish now"}), "A")

NOT_IN = "I could not put this page into Convert and Flow as a draft."
NEEDS_APPROVAL = "Skill 44 writes a workflow only with the owner's approval record"


class NotConnected(Exception):
    """This box cannot sign in to Convert and Flow by itself, and trying again will not change that."""


# ---- the lane ----------------------------------------------------------------------------------------

def units(run_dir, asked):
    """One install for each asked page, and the one publish question after them all."""
    roles = [role for role in ROLES if LANE_FOR_ROLE[role] in asked]
    if not roles:
        return []
    names = tuple("install/%s" % role for role in roles)
    out = []
    for role in roles:
        # The sales and checkout pages go into one funnel together, so each waits for both files.
        with_it = [r for r in roles if PHASE_FOR_ROLE[r] == PHASE_FOR_ROLE[role]]
        out.append(Unit("install/%s" % role, LANE_FOR_ROLE[role], "page_install",
                        "pages/%s-install.json" % role, _install_work(role, roles, names),
                        needs=tuple("page/%s" % r for r in with_it)))
    out.append(Unit("publish/pages", LANE_FOR_ROLE[roles[0]], "page_install", "pages/publish.json",
                    ask_to_publish, needs=names))
    return out


def _install_work(role, roles, names):
    def work(given):
        return install(given, role, roles, names)
    return work


def install(given, role, roles, names):
    """Put one page in as a draft. If this box cannot, ask: connect, or get the files as a zip."""
    acted_on = None
    while True:
        why = ""
        location = _connected_location()
        if location:
            try:
                return given.save(_json(_put_in_as_draft(given, role, roles, location)))
            except NotConnected as stop:
                why = "%s %s" % (NOT_IN, stop)
            except UnitFailed as stop:
                if given.rung != LAST_RUNG:
                    raise
                why = stop.failed.reason
        record = _ask(given, "connect_pages", CONNECT, blocks=names, again=acted_on)
        words = installer.choice_label(record)
        if "connect" not in words or "zip" in words:  # any other answer gets the files, never nothing
            return _save_zip(given, role, why)
        acted_on = record  # look again; still not connected means asking again


def ask_to_publish(given):
    """The one publish question. Only the person's own yes publishes; anything else keeps drafts."""
    installed = [role for role in ROLES
                 if _read(given.run_dir, "%s-install.json" % role).get("status") == "draft_installed"]
    if not installed:
        return given.save(_json({"status": "no_pages_installed", "live_pages": {}, "notes": []}))
    record = _ask(given, "publish_pages", PUBLISH)
    out = {"status": "drafts", "live_pages": {}, "notes": [],
           "answer": {key: record.get(key) for key in ("state", "answer", "answered_by", "answered_from")}}
    if installer.publish_is_person_approved(record):
        location = _connected_location()
        root = _installer_root(given.run_dir)
        try:
            pages, _gate = build_adapters(given, location)
            for phase in sorted({PHASE_FOR_ROLE[role] for role in installed}):
                out["live_pages"].update(installer.publish_pages_with_person_yes(
                    root, phase, pages, record, env={"GOHIGHLEVEL_LOCATION_ID": location}))
            out["status"] = "published"
        except Exception as exc:  # noqa: BLE001 -- a publish that did not work leaves the drafts as they are
            given.alive()
            out["status"] = "could_not_publish"
            out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
            if out["live_pages"]:
                # Some pages went live before the failure: say which are live
                # and which are still drafts, never that all are drafts.
                named = {}
                for done_role in ROLES:
                    for pid in (_read(given.run_dir, "%s-install.json" % done_role)
                                .get("page_ids") or {}).values():
                        named[pid] = PAGE_LABEL[done_role]
                live = list(dict.fromkeys(named.get(pid, "A page")
                                          for pid in out["live_pages"]))
                drafts = [PAGE_LABEL[r] for r in installed
                          if not (set((_read(given.run_dir, "%s-install.json" % r)
                                       .get("page_ids") or {}).values())
                                  & set(out["live_pages"]))]
                words = ["I could not publish all of your pages from here.",
                         "Live now: %s." % ", ".join(live)]
                if drafts:
                    words.append("Still drafts: %s." % ", ".join(drafts))
                words.append("Open them in Convert and Flow, look them over and press Publish.")
                out["notes"].append(" ".join(words))
            else:
                out["notes"].append("I could not publish your pages from here. They are saved as drafts. "
                                    "Open them in Convert and Flow, look them over and press Publish.")
    return given.save(_json(out))


# ---- the two questions -------------------------------------------------------------------------------

def _decisions(run_dir):
    return Decisions(run_dir)


def _ask(given, decision_id, asked, blocks=(), again=None):
    """Ask once for the whole run and wait for the answer. `again` is an answer already acted on.

    shortcut: this waits inside `work` and runs the 15 minute timer itself, because Failed(ask=...)
    cannot carry these words and choices. The runner's own tick leaves these questions alone
    (decisions.lane_waited); return Failed(ask=...) here when the runner can carry a lane's question.
    """
    question, choices, recommended = asked
    book = _decisions(given.run_dir)
    record = book.get(decision_id, ASKED_BY)
    if record is None or record == again:
        try:
            book.open(decision_id, ASKED_BY, question, choices, recommended, blocks=blocks)
        except ValueError:
            if book.get(decision_id, ASKED_BY) is None:
                raise  # not "already open": another install opens the same question for both
    while True:
        given.alive()
        book.tick(only=(decision_id,))
        record = book.get(decision_id, ASKED_BY)
        if record["state"] != "open":
            return record
        time.sleep(POLL_SECONDS)


# ---- the install -------------------------------------------------------------------------------------

def _put_in_as_draft(given, role, roles, location):
    """Run the installer with the real adapters and give back this page's receipt."""
    root, phase = _installer_root(given.run_dir), PHASE_FOR_ROLE[role]
    env = {"GOHIGHLEVEL_LOCATION_ID": location}
    with _one_browser(given):
        _lay_out(given.run_dir, root, roles)
        pages, gate = build_adapters(given, location)
        ok, detail, data = installer.validate_receipt(root, phase, env=env)
        if not ok:  # the checkout page is already in when the sales page's turn put both in
            with pages:
                _rc, result = installer.execute_phase(root, phase, page_adapter=pages,
                                                      gate_adapter=gate, env=env,
                                                      require_draft_readback=True)
            ok, detail, data = installer.validate_receipt(root, phase, env=env)
            if not ok:
                raise UnitFailed(Failed(NOT_IN + " I will try again.",
                                        detail="%s; %s" % (detail, result.get("error") or "")))
        form = _put_in_form(given, root, pages, gate, env) if role == "vsl" else None
    remote = data["remote"]
    receipt = {
        "status": "draft_installed", "page": role, "funnel_id": remote["funnel_id"],
        "page_id": remote["%s_page_id" % role],
        "page_ids": {r: remote["%s_page_id" % r] for r in ROLES if remote.get("%s_page_id" % r)},
        "readback": data["readback"]["pages"], "every_page_not_live": True, "notes": [],
    }
    if form is not None:
        receipt["sign_up_form"] = form
        if form["status"] != "draft_installed":
            receipt["notes"].append("I did not add the extra sign-up form in Convert and Flow. "
                                    "The video page itself is saved as a draft.")
    return receipt


def _put_in_form(given, root, pages, gate, env):
    """The video page's sign-up form and its tag workflow. The page is in either way."""
    phase = installer.PHASE_FORM_GATE
    ok, detail, data = installer.validate_receipt(root, phase, env=env)
    if not ok:
        _rc, result = installer.execute_phase(root, phase, page_adapter=pages, gate_adapter=gate, env=env,
                                              require_draft_readback=True)
        ok, detail, data = installer.validate_receipt(root, phase, env=env)
        detail = str(result.get("error") or detail)
    if ok:
        return {"status": "draft_installed", "form_id": data["remote"]["form_id"],
                "workflow_id": data["remote"]["workflow_id"], "readback": data["readback"]}
    if given.rung != LAST_RUNG and NEEDS_APPROVAL not in detail:
        raise UnitFailed(Failed("The sign-up form for your video page did not go in. I will try again.",
                                detail=detail))
    return {"status": "not_installed", "why": detail[:300]}


def _installer_root(run_dir):
    """The installer reads and writes its own folder layout; this keeps that apart from the run's files.

    It ends in the run folder's own name because the installer checks that its receipts name this run.
    """
    return Path(run_dir) / "pages" / "convert-and-flow" / Path(run_dir).name


def _lay_out(run_dir, root, roles):
    """The run's plan and pages, in the layout execute_phase reads. The same for every install unit."""
    intake = dict(run_facts(run_dir)["view"])  # the page buttons were built from this same slug
    wanted = dict(intake.get("pre_presentation_capture") or {})
    if set(roles) & {"sales", "checkout"}:
        wanted["WANT_SALES_CHECKOUT"] = "yes"
    if "vsl" in roles:
        wanted["WANT_VSL_PAGE"] = "yes"
    intake["pre_presentation_capture"] = wanted
    intake["install_pages"] = [role for role in roles if role != "vsl"]
    installer._write_json_atomic(root / installer.INTAKE_REL, intake)
    for phase in {PHASE_FOR_ROLE[role] for role in roles}:
        for target in installer._input_files(root, phase):
            source = Path(run_dir) / "pages" / target.name
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())


@contextlib.contextmanager
def _one_browser(given):
    """Skill 06 has one browser session for each box, so this run's installs take turns."""
    with open(Path(given.run_dir) / "pages" / ".install.lock", "w") as lock:
        while True:
            given.alive()
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(POLL_SECONDS)
        yield


# ---- the zip -----------------------------------------------------------------------------------------

def _save_zip(given, role, why):
    """The page and its picture as one zip, laid out so the page still finds the picture."""
    run_dir = Path(given.run_dir)
    zip_name = "pages/%s-page-files.zip" % role
    files = ("pages/%s.html" % role, "renders/page-%s.png" % role)
    if not all((run_dir / name).is_file() for name in files):
        raise UnitFailed(Failed("The page files are not all here yet. I will try again."))
    part = given.new_part()
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name in files:
            info = zipfile.ZipInfo(name)  # a fixed date: the same page always makes the same zip
            info.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(info, (run_dir / name).read_bytes())
    given.alive()
    os.replace(part, run_dir / zip_name)
    notes = [why] if why else []
    ledger = installer.load_ops(_installer_root(run_dir)).get(PHASE_FOR_ROLE[role]) or {}
    if ledger.get("remote"):
        notes.append("Part of an unfinished draft may be in Convert and Flow. Nothing there is live.")
    return given.save(_json({"status": "zip_files", "page": role, "zip": zip_name, "funnel_id": None,
                             "page_ids": {}, "every_page_not_live": True, "notes": notes}))


# ---- Skill 06 and Skill 44 ---------------------------------------------------------------------------

def _skill(folder):
    """A skill's folder: beside this one in the repo, or where the box installs skills."""
    roots = [*Path(__file__).resolve().parents, Path.home() / ".openclaw" / "skills",
             Path("/data/.openclaw/skills")]
    if os.environ.get("OPENCLAW_SKILLS_DIR"):
        roots.insert(0, Path(os.environ["OPENCLAW_SKILLS_DIR"]))
    for root in roots:
        if (root / folder / "SKILL.md").is_file():
            return root / folder
    raise NotConnected("The page install skill is not on this computer.")


def _skill06():
    """Skill 06's own modules, imported only when an install really starts."""
    tools = str(_skill("06-ghl-install-pages") / "tools")
    if tools not in sys.path:
        sys.path.append(tools)
    import ghl_auth
    import ghl_builder
    import ghl_form_builder
    import ghl_rest_canvas
    return SimpleNamespace(auth=ghl_auth, builder=ghl_builder, browser=ghl_form_builder, canvas=ghl_rest_canvas)


def _connected_location():
    """The location id when this box holds everything an install needs, else "". Never a secret."""
    try:
        auth = _skill06().auth
        token, _where = auth.resolve_refresh_token(None)
        key, _where = auth.resolve_location_pit(None)  # the page picture is uploaded with this one
        location, _where = auth.resolve_location_id(None)
    except Exception:  # noqa: BLE001 -- a missing skill or a broken secrets file is "not connected"
        return ""
    return location if token and key else ""


def build_adapters(given, location):
    """The real page adapter and the real form adapter. Tests put fakes here."""
    return (Skill06PageAdapter(location, _installer_root(given.run_dir), given.run_dir, given.alive),
            Skill44FormAdapter(location, _installer_root(given.run_dir), given.run_program))


class Skill06PageAdapter(installer.PageInstallAdapter):
    """Skill 06's page calls, run in its one hidden browser. Use it in a `with`: that is the sign-in."""

    def __init__(self, location, root, run_dir, alive):
        self.location, self.run_dir, self.alive = location, Path(run_dir), alive
        self.root = Path(root)
        self.made_file = self.root / "working" / "checkpoints" / "skill06_pages.json"

    def __enter__(self):
        self.alive()
        try:
            self.skill = _skill06()
            manager = self.skill.browser.browser_manager
            manager.headless_guard()
            manager.assert_agent_browser_version()
        except NotConnected:
            raise
        except Exception as exc:
            raise NotConnected("This computer cannot open the hidden browser the install needs.") from exc
        self.bracket = manager.browser_session(self.location)
        self.session = self.bracket.__enter__()
        try:
            # Skill 06 writes the signed-in session to a file. It must not stay in the run folder.
            with tempfile.TemporaryDirectory() as private:
                self.skill.browser._seed_and_land(self.session, self.location, private)
                seed = json.loads((Path(private) / "auth" / "ghl-auth-seed.json").read_text(encoding="utf-8"))
            token = seed["indexeddb"]["entry"]["value"]["stsTokenManager"]["accessToken"]
            self.skill.browser._eval(self.session, self.skill.canvas.stage_token_js(token))
        except BaseException as exc:
            self.__exit__()
            if getattr(exc, "step", "") == "auth.mint":
                raise NotConnected("The saved sign-in no longer works.") from exc
            if isinstance(exc, Exception):
                raise UnitFailed(Failed(NOT_IN + " I will try again.", detail=repr(exc)[:400])) from exc
            raise
        return self

    def __exit__(self, *_):
        try:
            self.bracket.__exit__(None, None, None)
        finally:
            self.skill.browser._close_session(self.location)

    def _call(self, step, expected):
        """One of ghl_rest_canvas's steps. Skill 06's own eval sends the page through standard input."""
        self.alive()
        answer = self.skill.browser._eval(self.session, step["eval"], timeout=60)
        try:
            answer = json.loads(answer)
        except (TypeError, ValueError):
            answer = None
        if not isinstance(answer, dict) or answer.get("status") != expected:
            status = answer.get("status") if isinstance(answer, dict) else "no answer"
            raise RuntimeError("%s %s gave %s, not %s" % (step["method"], step["path"], status, expected))
        return answer.get("body") if isinstance(answer.get("body"), dict) else {}

    def _made(self, key, **facts):
        """What this run already made for one page, so a second try never makes it twice."""
        made = installer._read_json(self.made_file)
        if facts:
            made[key] = dict(made.get(key) or {}, **facts)
            installer._write_json_atomic(self.made_file, made)
        return made.get(key) or {}

    def create_funnel(self, plan):
        if plan["scope"]["location_id"] != self.location:
            raise ValueError("WRONG_LOCATION: the plan names a different location")
        name = self.skill.builder.ensure_zhc_prefix(plan["funnel_name"])
        return str(self._call(self.skill.canvas.funnel_create(self.location, name), 201)["id"])

    def install_page(self, funnel_id, page):
        canvas, key = self.skill.canvas, page["key"]
        blob = canvas.new_page_blob(self._with_hosted_picture(page))
        page_id = self._made(key).get("page_id")
        if not page_id:
            name = self.skill.builder.ensure_zhc_prefix(page["name"])
            page_id = canvas.created_page_id(self._call(canvas.step_create(funnel_id, name, page["slug"]), 201))
            self._made(key, page_id=page_id)
        self._call(canvas.page_autosave(page_id, blob, funnel_id=funnel_id, page_version=1,
                                        location_id=self.location), 201)
        self._made(key, words_sha256=_words_sha256(blob))
        return page_id

    def _with_hosted_picture(self, page):
        """The page's words, with its picture in the client's own media library."""
        words = (self.root / page["source"]).read_text(encoding="utf-8")
        local = "../renders/page-%s.png" % page["key"]
        if local not in words:
            return words
        url = self._made(page["key"]).get("picture")
        if not url:
            import ghl_media
            self.alive()
            key, _where = self.skill.auth.resolve_location_pit(None)
            url = ghl_media.upload_media(self.run_dir / "renders" / ("page-%s.png" % page["key"]),
                                         self.location, "%s.png" % page["slug"], key)["url"]
            self._made(page["key"], picture=url)
        return words.replace(local, html.escape(url, quote=True))

    def readback_page(self, page_id):
        """What Convert and Flow says about the page now. A field it leaves out stays blank here."""
        record = self._call(self.skill.canvas.page_read(page_id, self.location), 200)
        self.alive()
        saved = _download_json(record.get("pageDataDownloadUrl"))
        sent = [made.get("words_sha256") for made in installer._read_json(self.made_file).values()
                if made.get("page_id") == page_id]
        if _words_sha256(saved) not in sent:
            raise RuntimeError("the saved page %s does not read back with the words that were sent" % page_id)
        return {"source": "GET /funnels/page/%s" % page_id, "page_id": page_id,
                "funnel_id": str(record.get("funnelId") or ""),
                # The record must name its own location; a record that names
                # another, or none, is refused downstream. Never default it.
                "location_id": str(record.get("locationId") or ""),
                "page_type": str(record.get("pageType") or ""), "page_version": record.get("pageVersion"),
                "url": str(record.get("url") or ""), "words_match": True}

    def publish_page(self, page_id):
        raise PermissionError("Skill 06 publishes only with its own approval record, made in its launch step")


class Skill44FormAdapter(installer.GateFormAdapter):
    """The video page's form (Skill 06's form builder) and its tag workflow (Skill 44's caf), as drafts."""

    def __init__(self, location, root, run_program):
        self.location, self.root, self.run_program = location, Path(root), run_program

    def create_form(self, contract):
        if contract["scope"]["location_id"] != self.location:
            raise ValueError("WRONG_LOCATION: the form plan names a different location")
        if not os.environ.get("CAF_APPROVAL_ID", "").strip():
            # Asked for before the form is made, so no half of the pair is left behind.
            raise PermissionError(NEEDS_APPROVAL)
        form = contract["form"]
        task = {"id": "presentation-vsl-form", "form_name": form["name"], "location_id": self.location,
                "form_fields": form["fields"], "keep_default_fields": []}
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import ghl_form_builder as b; "
                "print(json.dumps(b.build_form(json.loads(sys.argv[2]), sys.argv[3], dry_run=False), default=str))")
        with tempfile.TemporaryDirectory() as private:  # the builder keeps its sign-in file in here
            answer = self._json_from([sys.executable, "-c", code, str(_skill("06-ghl-install-pages") / "tools"),
                                      json.dumps(task), private])
        if answer.get("error") or not answer.get("form_id"):
            raise RuntimeError("the form builder stopped: %s" % str(answer.get("error"))[:300])
        return str(answer["form_id"])

    def create_workflow(self, contract, form_id):
        workflow = contract["workflow"]
        steps = [dict(step, name="Add the tag") for step in workflow["steps"]]
        with tempfile.TemporaryDirectory() as folder:
            plan, trigger = Path(folder) / "plan.json", Path(folder) / "trigger.json"
            plan.write_text(json.dumps({"vsl_form": {"name": workflow["name"], "templates": steps}}),
                            encoding="utf-8")
            built = self._caf("--experimental", "workflows", "build", "--from-plan", str(plan),
                              "--folder", workflow["name"])
            ids = list((built.get("workflow_ids") or {}).values())
            if len(ids) != 1:
                raise RuntimeError("the workflow was not built: %s" % str(built.get("errors"))[:300])
            # NOT PROVEN: Skill 44 names no form trigger, so this is the plan's own. The read-back decides.
            trigger.write_text(json.dumps(dict(workflow["trigger"], filter={"form": form_id})), encoding="utf-8")
            self._caf("--experimental", "workflows", "patch-trigger", "--workflow-id", str(ids[0]),
                      "--trigger-json", str(trigger))
        return str(ids[0])

    def readback_form(self, form_id):
        # shortcut: one page of the list; ask for the next pages if a location has more forms than that
        forms = self._caf("forms", "list").get("forms") or []
        found = next((form for form in forms if str(form.get("id")) == form_id), None)
        if found is None:
            raise RuntimeError("the form %s is not in the location's list" % form_id)
        return {"form_id": form_id, "location_id": str(found.get("locationId") or "")}

    def readback_workflow(self, workflow_id):
        record = self._caf("--experimental", "workflows", "get", "--workflow-id", workflow_id)
        made = installer.load_ops(self.root).get(installer.PHASE_FORM_GATE) or {}
        form_id = str((made.get("remote") or {}).get("form_id") or "")
        return {"workflow_id": workflow_id, "location_id": str(record.get("locationId") or ""),
                "status": str(record.get("status") or ""), "draft": record.get("status") == "draft",
                # Only a record that names the form proves the workflow is tied to it.
                "form_id": form_id if form_id and form_id in json.dumps(record) else ""}

    def _caf(self, *args):
        caf = _skill("44-convert-and-flow-operator") / "tools" / "engine" / "caf"
        return self._json_from(["bash", str(caf), "--json", *args])

    def _json_from(self, argv):
        """The JSON object a program printed, whatever it printed before it."""
        done = self.run_program(argv)
        at = done.stdout.find("{")
        if done.returncode != 0 or at < 0:
            raise RuntimeError("a Convert and Flow program stopped with code %s" % done.returncode)
        return json.JSONDecoder().raw_decode(done.stdout[at:])[0]


# ---- small parts -------------------------------------------------------------------------------------

def _words_sha256(blob):
    """The page's own code inside a Convert and Flow page, as one hash; "" when it holds none."""
    for section in (blob or {}).get("sections") or []:
        for element in section.get("elements") or []:
            if element.get("meta") == "custom-code":
                words = element["extra"]["customCode"]["value"]["rawCustomCode"]
                return hashlib.sha256(words.encode("utf-8")).hexdigest()
    return ""


def _download_json(url):
    if not str(url or "").startswith("https://"):
        raise RuntimeError("the page record names no saved page")
    with urllib.request.urlopen(url, timeout=60) as reply:
        return json.loads(reply.read().decode("utf-8"))


def _read(run_dir, name):
    return installer._read_json(Path(run_dir) / "pages" / name)


def _json(obj):
    return json.dumps(obj, indent=2, sort_keys=True) + "\n"
