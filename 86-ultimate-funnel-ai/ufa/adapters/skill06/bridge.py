"""The one door from the engine to Skill 6 (F25).

Every call goes through the host's own child runner and Skill 6's own entry points: one entry
point (`run_recipe`), Skill 6's classifier, its read-back, its created-ID handoff, its publish
approval gate and its media upload. No browser is started here and no file of Skill 6 is changed.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

from ufa.core.contracts.interfaces import NotAvailable, Refusal

PIT_SETTINGS = ("GOHIGHLEVEL_API_KEY", "GHL_API_KEY", "PODCAST_ENGINE_GHL_PIT", "GHL_LOCATION_PIT",
                "GOHIGHLEVEL_LOCATION_PIT", "GOHIGHLEVEL_LOCATION_ID", "GHL_LOCATION_ID")
BROWSER_SETTINGS = ("GHL_MANAGED_CDP_URL", "GHL_BROWSER_LOCK_DIR", "GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN",
                    "UFA_PREVIEW_ASK")

_CHILD = r'''
import json, os, sys, urllib.request
def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed

def _upload(a):
    import ghl_media
    path, location_id, name = a["path"], a["location_id"], a["name"]
    own = (os.environ.get("GOHIGHLEVEL_LOCATION_ID") or os.environ.get("GHL_LOCATION_ID") or "").strip()
    if own and own != location_id:
        raise ValueError("the media setting belongs to another location")
    pit = ghl_media.resolve_location_pit()
    if ghl_media.verify_png(path):
        res = ghl_media.upload_media(path, location_id, name, pit)
    else:
        with open(path, "rb") as fh:
            head = fh.read(12)
        if not (head[:4] == b"RIFF" and head[8:12] == b"WEBP") and not head.startswith(b"\xff\xd8\xff"):
            raise ValueError("not a PNG, WebP or JPEG picture")
        fields = {"locationId": location_id, "name": name, "hosted": "false"}
        body, content_type = ghl_media._multipart_encode(fields, "file", path)
        req = urllib.request.Request(ghl_media.GHL_SERVICES_ORIGIN.rstrip("/") + ghl_media.GHL_MEDIA_UPLOAD_PATH, data=body, method="POST")
        req.add_header("Authorization", "Bearer " + pit)
        req.add_header("Version", ghl_media.GHL_MEDIA_VERSION)
        req.add_header("Content-Type", content_type)
        req.add_header("User-Agent", "Mozilla/5.0")  # Python's own name is refused there (error code 1010)
        try:
            with _open_keyed(req, timeout=a.get("timeout", 300)) as resp:
                code, raw = resp.getcode(), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace") if hasattr(exc, "read") else ""
            raise RuntimeError("media upload HTTP %s: %s" % (exc.code, raw[:200]))
        if not (200 <= int(code) < 300):
            raise RuntimeError("media upload HTTP %s" % code)
        data = json.loads(raw)
        file_id, url = data.get("fileId") or data.get("id"), data.get("url") or data.get("fileUrl")
        if not file_id or not url:
            raise RuntimeError("media upload response has no fileId/url")
        res = {"fileId": file_id, "url": url}
    return {"url": res.get("url"), "fileId": res.get("fileId")}
def _readback(a):
    import html.parser, shlex, subprocess
    import ghl_builder, ghl_verify
    url, markers, run_dir, step = a["preview_url"], list(a["markers"]), a["run_dir"], a["step"]
    os.makedirs(os.path.join(run_dir, "render"), exist_ok=True)
    summary = os.path.join(run_dir, ghl_verify.SUMMARY_REL)
    if os.path.isfile(summary):
        os.remove(summary)  # an earlier try of this same request: Skill 6 asks for it to go before it looks again
    with ghl_verify._live_browser_session("skill6-verify"):
        # Skill 6's one canonical verify step: it writes the log its publish gate reads.
        result = ghl_verify.verify_all(run_dir, [{"step": step, "page_id": a["page_id"], "preview_url": url,
                                                  "marker": markers[0]}])["raw"][0]
        shots = {}
        for view, width, height in (("phone", 390, 844), ("desktop", 1440, 900)):
            out = os.path.join(run_dir, "render", "live-" + view + ".png")
            # One command each: Skill 6's pinned agent-browser 0.27.0 has no --viewport and takes no two commands at once.
            done = [subprocess.run(shlex.split(ghl_builder.browser_cmd(*map(shlex.quote, argv))), capture_output=True,
                                   text=True, timeout=120).returncode
                    for argv in (("set", "viewport", str(width), str(height)), ("open", url), ("screenshot", out))]
            shots[view] = out if not any(done) and os.path.isfile(out) else None
    dom = ""
    if result.get("dom_path") and os.path.isfile(result["dom_path"]):
        with open(result["dom_path"], encoding="utf-8", errors="replace") as fh:
            dom = fh.read()
    stripped = ghl_builder.strip_non_visible_html(dom)
    positions, missing, cursor = [], [], 0
    for marker in markers:
        at = stripped.find(marker, cursor)
        if at < 0:
            positions.append(None); missing.append(marker)
        else:
            positions.append(at); cursor = at + len(marker)
    class Ids(html.parser.HTMLParser):
        def __init__(self):
            super().__init__(); self.seen = set(); self.twice = []
        def handle_starttag(self, tag, attrs):
            for key, val in attrs:
                if key == "id" and val:
                    if val in self.seen and val not in self.twice:
                        self.twice.append(val)
                    self.seen.add(val)
    ids = Ids(); ids.feed(dom)
    return {"ok": result["PASS"], "http": result.get("http"),
            "render_errors": list(result.get("render_errors") or []),
            "positions": positions, "missing_markers": missing, "duplicate_ids": sorted(ids.twice),
            "screenshots": shots, "dom_path": result.get("dom_path"), "png_path": result.get("png_path")}
def _visit(a):
    import browser_manager
    shots, left, allowed, away = {}, [], tuple(a["allowed"]), "the page sends its visitors to another site"
    # Skill 6's own browser with an empty profile: a visitor, not the signed-in account.
    with browser_manager.PlaywrightSession("placed-page") as session:
        page = session.pages[0] if session.pages else session.new_page()
        if page.context.browser is None:
            raise RuntimeError("this machine's Playwright is too old to keep a page on its own address")
        main = page.context.new_cdp_session(page).send("Page.getFrameTree")["frameTree"]["frame"]["id"]
        # Asked at the browser itself: page.route is not asked about a redirect's next address, nor about a new window.
        door = page.context.browser.new_browser_cdp_session()
        def ask(event):
            url, opens = event["request"]["url"], event["resourceType"] == "Document"
            outside = opens and not url.startswith(allowed)
            if outside and event["frameId"] == main:
                left.append(url)
            # The page may load, and may send nothing: no form, no counter, no sign-up.
            goes = not outside and event["request"]["method"] in ("GET", "HEAD")
            try:
                door.send("Fetch.continueRequest" if goes else "Fetch.failRequest",
                          {"requestId": event["requestId"], **({} if goes else {"errorReason": "Aborted"})})
            except Exception:
                pass  # the request is already gone; one that is not answered is never sent
        door.on("Fetch.requestPaused", ask)
        door.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
        for view, width, height in (("phone", 390, 844), ("desktop", 1440, 900)):
            page.set_viewport_size({"width": width, "height": height})
            try:
                answer = page.goto(a["address"], wait_until="load", timeout=45000)
            except Exception:
                if not left:
                    raise
            if left or not page.url.startswith(allowed):
                raise RuntimeError(away)
            if answer is None or not answer.ok:
                raise RuntimeError("the page answered HTTP " + str(answer.status if answer else "nothing"))
            shots[view] = os.path.join(a["folder"], view + ".png")
            page.screenshot(path=shots[view])
            if left or not page.url.startswith(allowed):  # it can move on while the picture is taken
                raise RuntimeError(away)
    return shots
def _value(op, args):
    if op == "probe":
        import capability_probe
        return capability_probe.run_probe()
    if op == "run_recipe":
        import host
        return host.run_recipe(args["operation"], args["inputs"], args["probes"], args["evidence_root"],
                               input_dir=args.get("input_dir"))
    if op == "readback":
        return _readback(args)
    if op == "visit":
        return _visit(args)
    if op == "require_publish":
        import ghl_publish_approval
        rec = ghl_publish_approval.require_publish(args["approval_ref"], location_id=args["location_id"],
            page_id=args["page_id"], evidence_root=args["evidence_root"], store_dir=args["store_dir"])
        return {"approved": True, "approval_ref": rec.get("approval_ref")}
    if op == "publish_page":
        return {"owner_proof_run_required": True}  # no publish operation exists in Skill 6 yet; module.py gives the owner the clicks
    if op == "upload_media":
        return _upload(args)
    if op == "page_step":
        import ghl_funnels_read
        rows = ghl_funnels_read.list_pages(args["funnel_id"], args["location_id"])
        page = next((row for row in rows if row.get("id") == args["page_id"]), {})
        return {"step_id": page.get("stepId"), "page_name": page.get("name")}
    if op == "funnel":
        import ghl_funnels_read
        return ghl_funnels_read.funnel_domain(args["location_id"], funnel_id=args["funnel_id"], name=args["funnel_name"])
    if op == "record_ids":
        import ghl_id_handoff
        handoff = ghl_id_handoff.new_handoff(run_id=args.get("run_id"), location_ref=args.get("location_ref"))
        ghl_id_handoff.record_funnel(handoff, args["funnel_id"], evidence_refs=[])
        ghl_id_handoff.record_page(handoff, args["page_name"], args["page_id"], evidence_refs=[])
        path = ghl_id_handoff.write_handoff(args["run_dir"], handoff)
        return {"path": path, "objects": handoff.get("objects", {}), "missing": handoff.get("missing", [])}
    raise RuntimeError("unknown skill 6 request: " + str(op))
def main():
    req = json.load(sys.stdin)
    folder, op, args = req["skill_folder"], req["op"], req["args"]
    tools = os.path.join(folder, "tools")
    recipes = os.path.join(tools, "playwright_recipes")
    for entry in (tools, recipes):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    try:
        value = _value(op, args)
    except Exception as exc:
        print(json.dumps({"ok": False, "error_type": type(exc).__name__, "message": str(exc)[:500]}))
        return 0
    print(json.dumps({"ok": True, "value": value}))
    return 0
sys.exit(main())
'''


class Skill6CallError(Exception):
    """Skill 6 refused, failed, or did not answer; carries the Result fields."""

    def __init__(self, state, message, *, failure_code=None, retry="never", recovery="Read what Skill 6 recorded and try again.",
                 details=None):
        super().__init__(message)
        self.state, self.message, self.failure_code = state, message, failure_code
        self.retry, self.recovery, self.details = retry, recovery, details


def clip(text, limit=300):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _raw_probe(report):
    """Skill 6's probe report uses raw lane names; route.decide reads only the converted lanes."""
    if not isinstance(report, dict):
        return False
    lanes = report.get("lanes")
    return isinstance(report.get("operationCapabilities"), dict) or (isinstance(lanes, dict) and "playwright_direct" in lanes)


class Skill6Bridge:
    """Calls Skill 6 through the host's child runner only."""

    def __init__(self, host):
        self.host = host
        self._probes = None

    def _skill6_route(self):
        """Skill 6's own lane chooser, loaded the way guards loads its classifier."""
        folder = self.host.skill_folder(6)
        if not folder:
            raise Skill6CallError("failed", "Skill 6 is not on this machine.", failure_code="unavailable",
                                  retry="never", recovery="Install Skill 6 on this machine and try again.")
        recipes = Path(folder) / "tools" / "playwright_recipes"
        path = recipes / "route.py"
        if not path.is_file():
            raise Skill6CallError("failed", "Skill 6's lane chooser is missing on this machine.", failure_code="unavailable",
                                  retry="never", recovery="Install Skill 6 on this machine and try again.")
        name = "ufa_skill6_route_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]
        module = sys.modules.get(name)
        if module is None:
            spec = importlib.util.spec_from_file_location(name, str(path))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            added = str(recipes) not in sys.path
            if added:
                sys.path.insert(0, str(recipes))
            try:
                spec.loader.exec_module(module)
            except Exception as exc:  # noqa: BLE001 - Skill 6's lane chooser stopped
                sys.modules.pop(name, None)
                raise Skill6CallError("failed", clip("Skill 6's lane chooser stopped: " + str(exc)),
                                      failure_code="check_failed", retry="never",
                                      recovery="Repair Skill 6 on this machine and try again.") from None
            finally:
                if added:
                    try:
                        sys.path.remove(str(recipes))
                    except ValueError:
                        pass
        return module

    def probes(self):
        if self._probes is None:
            value = self._call(None, None, "probe", {}, timeout=180)
            if not isinstance(value, dict) or not isinstance(value.get("lanes"), dict):
                raise Skill6CallError("failed", "Skill 6's capability probe gave no lane list.",
                                      failure_code="check_failed", retry="never",
                                      recovery="Run Skill 6's capability probe on this machine and try again.")
            self._probes = value
        if _raw_probe(self._probes):
            self._probes = self._skill6_route().from_capability_probe(self._probes)
        return self._probes

    def _call(self, client_id, run_id, op, args, *, timeout=600, optional_settings=(), environment=None, folder=None):
        skill_folder = self.host.skill_folder(6)
        if not skill_folder:
            raise Skill6CallError("failed", "Skill 6 is not on this machine.", failure_code="unavailable",
                                  retry="never", recovery="Install Skill 6 on this machine and try again.")
        payload = json.dumps({"skill_folder": str(skill_folder), "op": op, "args": args})
        try:
            child = self.host.run_child([sys.executable, "-c", _CHILD, "ufa-skill6"], optional_settings=optional_settings,
                                        environment=environment, folder=folder, input_text=payload,
                                        timeout_seconds=timeout)
        except NotAvailable as exc:
            raise Skill6CallError("failed", clip(str(exc)), failure_code="unavailable", retry="never",
                                  recovery="Give the host the named setting Skill 6 needs and try again.") from None
        except Refusal as exc:
            raise Skill6CallError("refused", clip(str(exc)), failure_code=getattr(exc, "code", "invalid_input"),
                                  retry="never", recovery="Correct what the host refused and try again.") from None
        if not isinstance(child, dict) or child.get("timed_out") or child.get("exit_code") != 0:
            why = "Skill 6 did not answer in time." if child.get("timed_out") else "Skill 6 stopped without an answer."
            raise Skill6CallError("unknown", why, retry="after_reconcile",
                                  recovery="Read what Skill 6 recorded before anything is sent again.")
        lines = [line for line in str(child.get("output", "")).splitlines() if line.strip()]
        if not lines:
            raise Skill6CallError("unknown", "Skill 6 gave an empty answer.", retry="after_reconcile")
        try:
            answer = json.loads(lines[-1])
        except ValueError:
            raise Skill6CallError("unknown", "Skill 6's answer was not readable.", retry="after_reconcile") from None
        if not isinstance(answer, dict):
            raise Skill6CallError("unknown", "Skill 6's answer was not readable.", retry="after_reconcile")
        if not answer.get("ok"):
            reason = answer.get("message") or answer.get("error_type") or "no reason given"
            raise Skill6CallError("failed", clip("Skill 6 stopped: " + str(reason)), failure_code="provider_refused",
                                  retry="never", recovery="Read what Skill 6 recorded, fix the reason it gave and try again.")
        return answer.get("value")

    def run_recipe(self, client_id, run_id, operation, inputs, *, evidence_root, input_dir, timeout=900):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "run_recipe",
                          {"operation": operation, "inputs": inputs, "probes": self.probes(),
                           "evidence_root": str(evidence_root), "input_dir": str(input_dir)},
                          timeout=timeout, optional_settings=BROWSER_SETTINGS, folder=folder)

    def readback(self, client_id, run_id, preview_url, markers, run_dir, step, page_id):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "readback",
                          {"preview_url": preview_url, "markers": list(markers), "run_dir": str(run_dir), "step": step,
                           "page_id": page_id},
                          timeout=600, optional_settings=BROWSER_SETTINGS, folder=folder)

    def visit(self, client_id, run_id, address, allowed, folder):
        """The phone and the desktop picture of one public page, opened with no setting and no sign-in at all."""
        return self._call(client_id, run_id, "visit", {"address": address, "allowed": list(allowed), "folder": folder},
                          timeout=180, folder=folder)

    def require_publish(self, client_id, run_id, approval_ref, location_id, page_id, evidence_root, store_dir):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "require_publish",
                          {"approval_ref": approval_ref, "location_id": location_id, "page_id": page_id,
                           "evidence_root": str(evidence_root), "store_dir": store_dir},
                          timeout=120, folder=folder)

    def publish_page(self, client_id, run_id, page_id, location_id, preview_url):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "publish_page",
                          {"page_id": page_id, "location_id": location_id, "preview_url": preview_url},
                          timeout=600, optional_settings=BROWSER_SETTINGS, folder=folder)

    def upload_media(self, client_id, run_id, path, location_id, name):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "upload_media", {"path": path, "location_id": location_id, "name": name},
                          timeout=300, optional_settings=PIT_SETTINGS, folder=folder)

    def page_step(self, client_id, run_id, funnel_id, page_id, location_id):
        """The funnel step a page belongs to and the page's name, read back from the account's own page list."""
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "page_step", {"funnel_id": funnel_id, "page_id": page_id, "location_id": location_id},
                          timeout=120, optional_settings=PIT_SETTINGS, folder=folder)

    def funnel(self, client_id, run_id, location_id, *, funnel_id, funnel_name=None):
        """Whether a funnel has a domain of its own, and the ids of its pages; by name when it has no id yet, and then none need exist."""
        folder = str(self.host.run_folder(client_id, run_id))
        try:
            return self._call(client_id, run_id, "funnel", {"funnel_id": funnel_id, "funnel_name": funnel_name, "location_id": location_id},
                              timeout=120, optional_settings=PIT_SETTINGS, folder=folder)
        except Skill6CallError as exc:
            if exc.state == "unknown":
                raise
            raise Skill6CallError("failed", clip("Convert & Flow did not say whether this funnel has a domain, so nobody knows whether its pages "
                                                 "are public. Nothing was written. " + exc.message), failure_code="unavailable", retry="same_request",
                                  recovery="Check the funnel's id and name and the client's Convert & Flow access key, then send the same request again.") from None

    def record_ids(self, client_id, run_id, run_dir, *, funnel_id, page_id, page_name, run_name, location_ref):
        folder = str(self.host.run_folder(client_id, run_id))
        return self._call(client_id, run_id, "record_ids",
                          {"run_dir": str(run_dir), "funnel_id": funnel_id, "page_id": page_id, "page_name": page_name,
                           "run_id": run_name, "location_ref": location_ref}, timeout=120, folder=folder)
