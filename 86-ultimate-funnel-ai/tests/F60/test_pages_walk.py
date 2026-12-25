"""RUN-PAGES: the offer, the audiences and the pages, each command typed by the agent and fed only by the commands before it.

The box of `test_real_entry.py` with one difference that matters: Skill 71's page check, design check and conversion check are
the real ones. Only the browser they open is played (`played_browser`), as are the client's web site, the client's account,
the look (a second model) and Command Center's inbox.
"""
from __future__ import annotations

import json
import ssl
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_real_entry import B_WORDS, CLIENT, LOCATION, REPO, RUN, SKILL6, SKILL71, TESTS, OpenClawHost, Store, Walk
from test_whole_path import DAYS, VERIFIER

CHECKS = "shared-utils/signature_launch/design/conversion"
REAL = '''import runpy, sys
sys.path[:0] = [{real!r}, {browser!r}]
sys.argv[0] = {real!r} + "/{name}"
runpy.run_path(sys.argv[0], run_name="__main__")
'''
SITE = '''<html><head><title>Example Company</title><meta name="theme-color" content="#112233"></head><body>
<header class="hero"><img class="logo" src="/logo.png" alt="Example Company"><h1>Own your week</h1></header>
<section class="offer"><h2>The steady week</h2><p>You bring one calendar. You leave with a plan. It's a class for you.</p></section>
<footer>Example Company</footer></body></html>'''
SEO = {"title": "The steady week", "description": "Own your week.", "keywords": ["eyebrow words", "headline words", "section 1"], "author": "Example Company",
       "canonical": "https://www.example.com/solo"}


class TestTheOfferTheAudiencesAndThePages(Walk):
    def setUp(self):
        super().setUp()
        for folder, names in ((f"{SKILL71}/scripts", ("validate_page.py", "validate_design.py")), (CHECKS, ("conversion_check.py",))):
            for name in names:
                (self.box / "skills" / folder / name).write_text(REAL.format(
                    real=str(REPO / folder), browser=str(TESTS / "F60/played_browser"), name=name), encoding="utf-8")
        verifier = self.box / "skills" / SKILL6 / "tools/ghl_verify.py"  # Skill 6's own, so its own publish gate answers
        verifier.unlink()
        verifier.write_text(VERIFIER, encoding="utf-8")
        (self.folder / "clock").mkdir()
        (self.folder / "clock/sitecustomize.py").write_text(DAYS, encoding="utf-8")
        live = self.folder / "live.html"  # what a visitor gets: the page is not live yet
        live.write_text("<html><body>Nothing is here yet.</body></html>", encoding="utf-8")
        self.env.update(PYTHONPATH=str(self.folder / "clock"), WALK_LIVE_PAGE=str(live), WALK_DAYS="0")
        self.typed("connect", "--client", CLIENT, "--location", LOCATION, "--domain", "www.example.com",
                   "--timezone", "America/New_York", "--currency", "USD")
        self.ask("campaign.start", {"goal": "Fill the steady week."})

    # ---- the outside ------------------------------------------------------------------------------------------
    def site(self):
        """The client's own web site, over https on this machine."""
        key, cert = self.folder / "key.pem", self.folder / "cert.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext",
                        "subjectAltName=DNS:localhost", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=60)

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                found = self.path == "/"
                self.send_response(200 if found else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(SITE.encode("utf-8") if found else b"")

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        lock = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        lock.load_cert_chain(cert, key)
        server.socket = lock.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.env["SSL_CERT_FILE"] = str(cert)
        return f"https://localhost:{server.server_port}/"

    def refused(self, action, inputs, *more, code=3):
        return self.typed("--client", CLIENT, "--run", RUN, "--action", action, "--inputs-file", self.file("refused.json", inputs), *more, code=code)

    def orders(self):
        return [json.loads(line) for line in (self.box / "skills/06-ghl-install-pages/tools/asked.jsonl").read_text(encoding="utf-8").splitlines()]

    def page(self, record_id):
        return next(one for one in self.kept("page_revision") if one["record_id"] == f"{RUN}:{record_id}")

    def words_of_b(self, page_key):
        words = self.run_dir / "page" / page_key
        words.mkdir(parents=True, exist_ok=True)
        (words / "version-b-changes.json").write_text(json.dumps(B_WORDS), encoding="utf-8")
        (words / "version-b-approved-copy.md").write_text(B_WORDS["form_headline"] + "\n", encoding="utf-8")

    def build(self):
        self.ask("page.build", {
            "page_key": "solo", "page_kind": "sales", "promise_id": "promise-1", "offer_revision": 1, "design_system": 2,
            "visitor_temperature": "cold", "ad_match_brief": None, "form_id": None, "picture_limit": 0, "picture_approval_id": None})

    # ---- the walks --------------------------------------------------------------------------------------------
    def test_from_what_is_known_to_a_checked_set_of_pages(self):
        fixture, inbox = self.answered_intake(), self.owners_inbox()
        self.assertEqual({"not_found"}, {fact["state"] for fact in self.ask("offer.read_profile", {})["facts"]})
        read = self.ask("offer.scan_page", {"address": self.site(), "own_site": True})
        self.assertEqual((None, ["hero", "offer", "footer"]), (read["refused"], read["section_order"]))
        self.assertIn(("brand_colour", "#112233"), [(fact["name"], fact["value"]) for fact in read["facts"]])

        # one question at a time: what is missing is answered, what the site said is confirmed
        answers = {"offer_name": "The steady week", "primary_action": "Register", "quality_outcome": "Attended", "terms": "none", "start_date": "none"}
        name, confirmed = "offer_name", []
        while name:
            if name in answers:
                given, words = {"name": name, "value": answers[name]}, f'The offer\'s {name} is "{answers[name]}"'
            else:
                [found] = [fact for fact in self.kept("offer")[0]["body"]["facts"] if fact["name"] == name]
                given, words = {"name": name}, f'The offer\'s {name} is "{found["value"]}" (from "{found["source"]}")'
                confirmed.append(name)
            after = self.decided(inbox, "offer.answer", given, words, "offer")
            name = (after["next_question"] or {}).get("name")
        self.assertEqual((["brand_colour", "logo", "product_or_offer", "tone_of_writing"], True), (sorted(confirmed), after["confirmed"]))

        # nobody was asked who the offer is for: the refusal says how to ask, and that is enough to go on
        told = self.refused("audiences.propose", {"request": "One page for each group."})["message"]
        self.assertIn("offer.answer with the name audience_profile", told)
        self.decided(inbox, "offer.answer", {"name": "audience_profile", "value": "Solo, Teams"}, 'The offer\'s audience_profile is "Solo, Teams"', "offer")
        self.assertEqual(["solo", "teams"], [one["tag"] for one in self.ask("audiences.propose", {"request": "One page for each group."})["audiences"]])
        self.decided(inbox, "audiences.decide", {"decisions": [{"tag": "solo", "decision": "keep"}, {"tag": "teams", "decision": "change", "name": "Small teams"}]},
                     'Audiences: keep solo; change teams (name "Small teams")', "audience_set")

        # the pages, for an ad matched after Skill 71 planned the page: the plan stops at each page whose second words are not written, and goes on from there
        ad = {"promise": fixture.copy_map["1"]["headline"], "offer": "The steady week"}
        plan = {"promise_id": "promise-1", "page_kind": "sales",
                "ad_match_brief": self.ask("ads.match_page", {"supplied_ad": ad, "intent": "one product"})["ad_match_brief"]}
        for page_key in ("solo", "teams"):
            self.assertIn(f"page/{page_key}/version-b-changes.json", self.refused("pages.plan", plan)["message"])
            self.words_of_b(page_key)
        planned = self.ask("pages.plan", plan)
        self.assertEqual(([f"{RUN}:solo:test", f"{RUN}:teams:test"], False), (planned["tests"], planned["question_added"]))
        self.assertEqual(1, self.page("solo:A")["revision"], "a plan that goes on builds nothing twice")

        # Skill 71's conversion check counts the question's own links as a second action: the block is left out and the set is whole
        self.ask("pages.check_set", {})

    def test_changed_words_reach_the_account_and_go_back(self):
        fixture, inbox = self.answered_intake(), self.owners_inbox()
        self.build()
        install = {"page_key": "solo", "version": "A", "revision": 1, "funnel_id": None, "funnel_name": "Steady week", "page_id": None,
                   "page_name": "Solo owners", "path": "/solo", "chooser_file": None, "seo": SEO}
        page_id = self.ask("page.install", install)["page_id"]
        old, new = fixture.copy_map["1"]["headline"], "Own the week you want."
        changed = self.ask("page.change_text", {"page_key": "solo", "version": "A", "revision": 1, "offset": None, "old_text": old, "new_text": new})
        self.assertEqual((2, False), (changed["revision"], changed["needs_look"]), "the owner's new words are the page's approved words now")
        self.ask("page.install", {**install, "revision": 2, "page_id": page_id})
        code = "".join(one["code"] for one in self.orders()[2:])
        self.assertEqual((True, False), (new in code, old in code), "the account is given the changed words")

        # version B is built from the words as they are now
        self.words_of_b("solo")
        built = self.ask("page.build_version_b", {"page_key": "solo", "from_revision": 2, "idea": "B0", "reason": "The second angle speaks to time, not money.",
                                                  "number_to_move": "registration", "picture_approval_id": None})
        self.assertIn(new, self.workspace(built["html_file"]).decode("utf-8"))

        # a check of the changed page still passes, and the change can be undone
        self.assertTrue(self.ask("page.check", {"page_key": "solo", "version": "A", "revision": 2, "with_look": True, "look_only": False})["passed"])
        undone = self.ask("page.undo", {"page_key": "solo", "version": "A", "revision": 2, "undo_point": 1})
        first, last = (self.workspace(one) for one in (f"runs/{CLIENT}/{RUN}/solo/A/r1.html", undone["html_file"]))
        self.assertEqual((3, first, False), (undone["revision"], last, self.page("solo:A")["body"]["needs_look"]))

        # in the account too, block by block
        before = len(self.orders())
        self.ask("page.put_back", {"page_key": "solo", "version": "A", "revision": 1, "page_id": page_id})
        code = "".join(one["code"] for one in self.orders()[before:])
        self.assertEqual((False, True), (new in code, old in code))

        # making it live stays the owner's own act: the yes is good, and the answer says what the owner does
        thing = {"kind": "page", "id": f"{RUN}:solo:A", "revision": 1}
        asked = self.ask("approval.ask", {"request": {
            "kind": "publish", "action": "page.publish", "object": thing, "plan": "Publish the page for solo owners.", "audience": "Solo owners",
            "amount": None, "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "undo": "Empty the Domain field of the funnel, and the page has no public address."}})
        inbox.owner_decides(asked["approval_id"], via="chat")
        told = self.refused("page.publish", {"page_key": "solo", "version": "A", "revision": 1, "page_id": page_id}, "--approval", asked["approval_id"])
        self.assertIn(f"/page-builder/{page_id} and click Publish at the top right", told["recovery_action"], told["message"])
        self.assertEqual(6, len(told["details"]["by_hand"]))
        last = [one for one in Store(host=OpenClawHost(home=self.box, settings={}), now=None).events(CLIENT, RUN) if one["event_type"] == "step"][-1]
        self.assertEqual(("page.publish", "waiting"), (last["step"], last["state"]), last)
        self.assertIn("waits in Convert & Flow for your domain and your press of Publish. Until then it has no public address.", last["line"])


if __name__ == "__main__":
    __import__("unittest").main()
