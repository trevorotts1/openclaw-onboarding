"""F39-A1 to F39-A4: versioned changes, undo points, the words-only change and the D12 gate."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_fixtures as fx  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402
from ufa.releases.history import markup  # noqa: E402


class RowCase(unittest.TestCase):
    def revision(self, world, record_id="run-a:solo:A", revision=None):
        return world.store.get("client-a", "page_revision", record_id, revision=revision)

    def count(self, world, kind="page_revision"):
        return len(world.store.find("client-a", kind))


class TestA1VersionsAreSeparate(RowCase):
    """F39-A1: A cannot be changed by editing B."""

    def test_editing_b_changes_neither_a_record_nor_a_file_and_the_other_way_round(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, version="A", html_inner="solo/a-r1.html")
        fx.add_revision(world, fx.SAVED_PAGE.replace("Start today", "Watch the replay"), version="B", html_inner="solo/b-r1.html")
        a_before = self.revision(world, "run-a:solo:A")
        b_before = self.revision(world, "run-a:solo:B")
        a_file = world.host.fetch_file("client-a", "run-a", a_before["body"]["html_file"])
        b_file = world.host.fetch_file("client-a", "run-a", b_before["body"]["html_file"])

        edited_b = world.handle(fx.change_command(version="B", old_text="Watch the replay", new_text="Join the live class"))
        self.assertEqual("done", edited_b["state"], edited_b["message"])
        self.assertEqual(2, edited_b["details"]["revision"])
        self.assertIn("/B/", edited_b["details"]["html_file"])
        self.assertEqual(a_before, self.revision(world, "run-a:solo:A"))
        self.assertIsNone(self.revision(world, "run-a:solo:A", revision=2))
        self.assertEqual(a_file, world.host.fetch_file("client-a", "run-a", a_before["body"]["html_file"]))
        self.assertEqual(b_file, world.host.fetch_file("client-a", "run-a", b_before["body"]["html_file"]))
        self.assertEqual(1, len(world.store.find("client-a", "release")))

        edited_a = world.handle(fx.change_command(version="A", old_text="Start today", new_text="Save your seat", command_id="command-2",
                                                  request_key="request-2"))
        self.assertEqual("done", edited_a["state"], edited_a["message"])
        self.assertEqual(edited_b["details"]["html_file"], self.revision(world, "run-a:solo:B", revision=2)["body"]["html_file"])
        self.assertEqual(edited_b["details"]["undo_point"], self.revision(world, "run-a:solo:B", revision=2)["body"]["undo_point"])
        self.assertEqual(a_before["body"]["html_file"], self.revision(world, "run-a:solo:A", revision=1)["body"]["html_file"])
        self.assertIn("Save your seat", world.host.fetch_file("client-a", "run-a", edited_a["details"]["html_file"]).decode())
        self.assertIn("Join the live class", world.host.fetch_file("client-a", "run-a", edited_b["details"]["html_file"]).decode())
        cards = fx.cards(world)
        self.assertEqual([edited_a["details"]["html_file"], edited_b["details"]["html_file"]], sorted(c["html_file"] for c in cards))
        self.assertEqual({"run-a:solo:A", "run-a:solo:B"}, {c["record"]["id"] for c in cards})


class TestA2HistoryStaleAndReversible(RowCase):
    """F39-A2: stale expected versions held, stale approvals held, reversible references, history kept."""

    def test_a_stale_revision_is_refused_and_nothing_is_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        first = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual("done", first["state"])
        events_before = copy.deepcopy(world.store.events("client-a", "run-a"))
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))

        for expected, wanted, command_id in ((1, 1, "command-2"), (1, 2, "command-3")):
            asked = fx.change_command(revision=wanted, expected_revision=expected, old_text="Join Thursday night",
                                      new_text="Another line", command_id=command_id, request_key=f"request-{command_id}")
            answer = world.handle(asked)
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                             (answer["state"], answer["failure_code"], answer["retry"]), command_id)
            self.assertEqual((expected, 2), (answer["prior_version"], answer["observed_version"]), command_id)
            self.assertTrue(answer["recovery_action"])
        self.assertEqual(2, self.revision(world)["revision"])
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))

    def test_a_stale_approval_for_the_replaced_revision_no_longer_authorises_publish(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        approvals = stand_ins.ApprovalsStandIn(now=world.clock)
        request = {"kind": "publish", "action": "page.publish",
                   "object": {"kind": "page", "id": "run-a:solo:A", "revision": 1},
                   "plan": "Publish the page.", "audience": "Solo owners", "amount": None,
                   "expires_at": "2027-01-01T00:00:00Z", "undo": "The page goes back to a draft."}
        approvals.plant({"approval_id": "approval-1", "client_id": "client-a", "location_id": "location-a", "run_id": "run-a",
                         "request": request, "status": "pending", "decided_by": None, "decided_at": None, "decided_in": None})
        approvals.owner_decides("client-a", "approval-1", "approved")
        authority = stand_ins.AuthorityStandIn(approvals, store=world.store, now=world.clock)
        publish = records.new("command", client_id="client-a", workspace_id="workspace-a", location_id="location-a", run_id="run-a",
                              command_id="command-pub", request_key="request-pub", source_channel="command_center",
                              principal={"kind": "owner", "id": "owner-1"}, binding_id="binding-a", action="page.publish",
                              target={"kind": "page", "id": "run-a:solo:A"}, expected_revision=1,
                              inputs={"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1"},
                              approval_refs=["approval-1"])
        self.assertEqual("approval-1", authority.check(publish, "publish", request["object"])["approval_id"])

        changed = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual(2, changed["details"]["revision"])
        later_object = {"kind": "page", "id": "run-a:solo:A", "revision": 2}
        later = records.new("command", **{**publish, "command_id": "command-pub-2", "request_key": "request-pub-2",
                                          "expected_revision": 2, "inputs": {**publish["inputs"], "revision": 2}})
        with self.assertRaises(NotAuthorized):
            authority.check(later, "publish", later_object)
        release = world.store.find("client-a", "release")[0]
        self.assertEqual((1, 2), (release["expected_version"], release["observed_version"]))

    def test_undo_puts_the_exact_earlier_bytes_back_and_is_itself_reversible(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        first = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        second_file = first["details"]["html_file"]
        second_bytes = world.host.fetch_file("client-a", "run-a", second_file)
        undone = world.handle(fx.undo_command(revision=2, undo_point=1, command_id="command-2", request_key="request-2"))
        self.assertEqual("done", undone["state"], undone["message"])
        details = undone["details"]
        self.assertEqual((3, 2), (details["revision"], details["undo_point"]))
        self.assertNotEqual(second_file, details["html_file"])
        self.assertEqual(fx.SAVED_PAGE.encode("utf-8"), world.host.fetch_file("client-a", "run-a", details["html_file"]))
        stored = self.revision(world, revision=3)["body"]
        self.assertEqual((3, 2), (self.revision(world)["revision"], stored["undo_point"]))
        self.assertEqual(details["html_file"], stored["html_file"])
        restored = world.store.find("client-a", "release")[-1]
        self.assertEqual(("restored", 2, 3), (restored["state"], restored["expected_version"], restored["observed_version"]))
        self.assertEqual(second_file, restored["restore_ref"])

        again = world.handle(fx.undo_command(revision=3, undo_point=2, command_id="command-3", request_key="request-3"))
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(4, again["details"]["revision"])
        self.assertEqual(3, again["details"]["undo_point"])
        self.assertEqual(second_bytes, world.host.fetch_file("client-a", "run-a", again["details"]["html_file"]))

    def test_an_undo_names_an_earlier_revision_and_a_stale_or_bad_undo_writes_nothing(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        fx.add_revision(world, fx.SAVED_PAGE.replace("Start today", "Join Thursday night"), revision=2, undo_point=1)
        events_before = fx.cards(world)
        for command_id, revision, undo_point, expected, code in (
                ("c1", 2, 2, 2, "invalid_input"), ("c2", 2, 3, 2, "invalid_input"),
                ("c3", 2, 1, 1, "stale_revision"), ("c4", 1, 1, 1, "stale_revision")):
            answer = world.handle(fx.undo_command(revision=revision, undo_point=undo_point, expected_revision=expected,
                                                  command_id=command_id, request_key=f"request-{command_id}"))
            self.assertEqual(("refused", code), (answer["state"], answer["failure_code"]), command_id)
        self.assertEqual(2, self.revision(world)["revision"])
        self.assertEqual(events_before, fx.cards(world))

    def test_the_questions_name_the_run_and_never_another(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        self.assertIsNotNone(world.history.page_revision("client-a", "run-a", "run-a:solo:A"))
        self.assertIsNone(world.history.page_revision("client-a", "run-b", "run-a:solo:A"))
        self.assertIsNone(world.history.undo_points("client-a", "run-b", "run-a:solo:A"))
        self.assertEqual([], world.history.undo_points("client-a", "run-a", "run-a:solo:A"))

    def test_an_undo_point_whose_file_is_missing_is_refused_and_nothing_is_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1, html_inner="solo/A/r1.html")
        fx.add_revision(world, fx.SAVED_PAGE.replace("Start today", "Join Thursday night"), revision=2, undo_point=1,
                        html_inner="solo/A/r2.html")
        (Path(world.folder) / "runs" / "client-a" / "run-a" / "solo" / "A" / "r1.html").unlink()
        events_before, releases_before = fx.cards(world), world.store.find("client-a", "release")
        answer = world.handle(fx.undo_command(revision=2, undo_point=1))
        self.assertEqual(("refused", "missing_prerequisite"), (answer["state"], answer["failure_code"]))
        self.assertEqual(2, self.revision(world)["revision"])
        self.assertEqual(events_before, fx.cards(world))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))

    def test_earlier_revisions_releases_events_and_undo_points_stay_after_replacements(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        one = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        two = world.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                             command_id="command-2", request_key="request-2"))
        self.assertEqual(3, two["details"]["revision"])
        self.assertEqual(1, self.revision(world, revision=1)["revision"])
        self.assertEqual(2, self.revision(world, revision=2)["revision"])
        files = [self.revision(world, revision=n)["body"]["html_file"] for n in (1, 2, 3)]
        self.assertEqual(one["details"]["html_file"], files[1])
        self.assertEqual(two["details"]["html_file"], files[2])
        self.assertEqual(fx.SAVED_PAGE.encode("utf-8"), world.host.fetch_file("client-a", "run-a", files[0]))
        self.assertIn("Join Thursday night", world.host.fetch_file("client-a", "run-a", files[1]).decode())
        self.assertIn("Save your seat", world.host.fetch_file("client-a", "run-a", files[2]).decode())
        events = fx.cards(world)
        self.assertEqual([2, 3], [e["record"]["revision"] for e in events])
        self.assertEqual([files[1], files[2]], [e["html_file"] for e in events])
        releases = world.store.find("client-a", "release")
        self.assertEqual(2, len(releases))
        self.assertEqual([files[1], files[2]], [r["after"]["page"] for r in releases])
        self.assertEqual([files[0], files[1]], [r["before"]["page"] for r in releases])
        self.assertEqual([1, 2], [r["expected_version"] for r in releases])
        self.assertEqual([2, 3], [r["observed_version"] for r in releases])
        self.assertEqual([2, 1], [r["revision"] for r in world.history.undo_points("client-a", "run-a", "run-a:solo:A")])
        self.assertEqual([1, 2, 3], [self.revision(world, revision=n)["revision"] for n in (1, 2, 3)])


class TestA3TextChange(RowCase):
    """F39-A3: the words-only change, its refusals, the saved-page proof and the run list."""

    def test_old_words_that_no_longer_match_are_refused_with_the_current_text_and_nothing_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        start = fx.visible_offset(fx.SAVED_PAGE, "Start today")
        applied = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual("done", applied["state"])
        events_before, releases_before = copy.deepcopy(fx.cards(world)), copy.deepcopy(world.store.find("client-a", "release"))

        with_offset = world.handle(fx.change_command(revision=2, offset=start, old_text="Start today", new_text="Another line",
                                                     command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "check_failed"), (with_offset["state"], with_offset["failure_code"]))
        self.assertEqual("Join Thursday night with your outline", with_offset["details"]["current_text"])
        self.assertEqual(("refused", "check_failed"), (with_offset["state"], with_offset["failure_code"]))
        no_offset = world.handle(fx.change_command(revision=2, offset=None, old_text="Start today", new_text="Another line",
                                                   command_id="command-3", request_key="request-3"))
        self.assertEqual(("refused", "check_failed"), (no_offset["state"], no_offset["failure_code"]))
        self.assertIn("Join Thursday night", no_offset["details"]["current_text"])
        self.assertNotIn("Start today", no_offset["details"]["current_text"])
        self.assertEqual(2, self.revision(world)["revision"])
        self.assertEqual(events_before, fx.cards(world))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))

    def test_an_applied_change_is_one_revision_one_undo_point_one_card_and_changes_text_only(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1, html_inner="solo/A/r1.html", form_id="form-1",
                        scripts=["https://www.example.com/track.js"], destination_id="destination-1")
        start = fx.visible_offset(fx.SAVED_PAGE, "Start today")
        new_words = "Join Thursday night"
        result = world.handle(fx.change_command(offset=None, old_text="Start today", new_text=new_words, origin={"door": "chat"}))
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual(("solo", "A", 2, 1, False), (details["page_key"], details["version"], details["revision"],
                                                       details["undo_point"], details["needs_look"]))
        self.assertEqual([{"offset": start, "old_text": "Start today", "new_text": new_words}], details["changes"])
        self.assertTrue(details["html_file"].endswith("/solo/A/r2.html"), details["html_file"])
        self.assertEqual(details["html_file"], result["evidence"])
        new_html = world.host.fetch_file("client-a", "run-a", details["html_file"]).decode("utf-8")
        self.assertEqual(fx.SAVED_PAGE[:start] + new_words + fx.SAVED_PAGE[start + len("Start today"):], new_html)
        for kept in ("<script>window.dataLayer = window.dataLayer || []; dataLayer.push({\"label\": \"Start today\"});</script>",
                     '<style>.hero{padding:24px;color:#112233}.hero .hl{color:#9a3412}</style>',
                     '<!-- Start today -->', 'placeholder="Start today" value="Start today"',
                     '<textarea id="notes" name="notes" rows="3">Start today</textarea>',
                     '<option value="solo">Start today</option>',
                     'href="https://www.example.com/class?q=Start+today"', '<p hidden>Start today</p>',
                     'aria-hidden="true">Start today</p>', 'name="email"', 'action="https://www.example.com/signup"',
                     '<img src="runs/run-a/solo/hero.png" alt="A writer outlining a book" width="800" height="600">'):
            self.assertIn(kept, new_html)
        self.assertEqual(markup.Page(fx.SAVED_PAGE).visible_text().replace("Start today", new_words, 1),
                         markup.Page(new_html).visible_text())

        stored = self.revision(world, revision=2)
        self.assertEqual(1, stored["body"]["undo_point"])
        self.assertEqual(details["html_file"], stored["body"]["html_file"])
        self.assertEqual(1, len(fx.cards(world)))
        card = fx.cards(world)[0]
        self.assertEqual(("page", "run-a:solo:A", 2, details["html_file"], "draft",
                          {"door": "chat"}),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"], card["html_file"],
                          card["state"], card["origin"]))
        releases = world.store.find("client-a", "release")
        self.assertEqual(1, len(releases))
        release = releases[0]
        self.assertEqual((1, 2, "applied"), (release["expected_version"], release["observed_version"], release["state"]))
        self.assertEqual({"page": self.revision(world, revision=1)["body"]["html_file"], "component": "hero",
                          "form": "form-1", "script": "https://www.example.com/track.js", "destination": "destination-1"},
                         release["before"])
        self.assertEqual({**release["before"], "page": details["html_file"]}, release["after"])
        self.assertEqual(release["before"]["page"], release["restore_ref"])
        self.assertEqual(1, len(world.skill.checked))
        checked = world.skill.checked[0]
        self.assertEqual(("page.check", 2, False, False),
                         (checked["action"], checked["inputs"]["revision"], checked["inputs"]["with_look"], checked["inputs"]["look_only"]))
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")

    def test_new_words_that_carry_markup_are_refused_and_nothing_is_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        for words in ("<b>Join now</b>", "a > b"):
            answer = world.handle(fx.change_command(old_text="Start today", new_text=words, command_id=f"c-{len(words)}",
                                                    request_key=f"r-{len(words)}"))
            self.assertEqual(("refused", "invalid_input"), (answer["state"], answer["failure_code"]))
        self.assertEqual(1, self.revision(world)["revision"])
        self.assertEqual([], fx.cards(world))

    def test_words_in_an_attribute_a_script_or_a_comment_are_not_visible_text(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        places = {"attribute": fx.offset_of(fx.SAVED_PAGE, 'placeholder="Start today"') + len('placeholder="'),
                  "script": fx.offset_of(fx.SAVED_PAGE, '"label": "Start today"') + len('"label": "'),
                  "comment": fx.offset_of(fx.SAVED_PAGE, "<!-- Start today -->") + len("<!-- "),
                  "hidden": fx.offset_of(fx.SAVED_PAGE, "<p hidden>Start today</p>") + len("<p hidden>"),
                  "textarea": fx.offset_of(fx.SAVED_PAGE, 'rows="3">Start today</textarea>') + len('rows="3">'),
                  "option": fx.offset_of(fx.SAVED_PAGE, '<option value="solo">Start today</option>') + len('<option value="solo">')}
        for name, offset in places.items():
            answer = world.handle(fx.change_command(offset=offset, old_text="Start today", new_text="Join now",
                                                    command_id=f"c-{name}", request_key=f"r-{name}"))
            self.assertEqual(("refused", "check_failed"), (answer["state"], answer["failure_code"]), name)
            self.assertTrue(answer["details"]["current_text"], name)
        self.assertEqual(1, self.revision(world)["revision"], "nothing was written")
        self.assertEqual([], fx.cards(world))

    def test_words_that_stand_twice_need_the_position_and_an_offset_that_does_not_match_is_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.MULTI_PAGE, revision=1)
        twice = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual(("refused", "check_failed"), (twice["state"], twice["failure_code"]))
        self.assertEqual(2, len(twice["details"]["offsets"]))
        self.assertEqual([fx.offset_of(fx.MULTI_PAGE, "Start today", 1), fx.offset_of(fx.MULTI_PAGE, "Start today", 2)],
                         twice["details"]["offsets"])
        wrong = world.handle(fx.change_command(offset=fx.offset_of(fx.MULTI_PAGE, "Start today", 1) + 1,
                                               old_text="Start today", new_text="Join Thursday night",
                                               command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "check_failed"), (wrong["state"], wrong["failure_code"]))
        self.assertEqual("Start today", wrong["details"]["current_text"])
        right = world.handle(fx.change_command(offset=fx.offset_of(fx.MULTI_PAGE, "Start today", 2), old_text="Start today",
                                               new_text="Join Thursday night", command_id="command-3", request_key="request-3"))
        self.assertEqual("done", right["state"], right["message"])
        self.assertEqual([fx.offset_of(fx.MULTI_PAGE, "Start today", 2)], [c["offset"] for c in right["details"]["changes"]])
        new_html = world.host.fetch_file("client-a", "run-a", right["details"]["html_file"]).decode("utf-8")
        self.assertEqual("<h1>Start today</h1><p>Join Thursday night again</p>", new_html.split("<section data-section=\"intro\">")[1].split("</section>")[0])

    def test_old_words_across_runs_become_one_change_per_run_in_one_revision(self):
        world = fx.World(self)
        fx.add_revision(world, fx.RUNS_PAGE, revision=1, html_inner="solo/A/r1.html")
        result = world.handle(fx.change_command(old_text="Build your book", new_text="Write my outline"))
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual(2, details["revision"])
        self.assertEqual(["Build ", "your", " book"], [c["old_text"] for c in details["changes"]])
        self.assertEqual(["Write", " my", " outline"], [c["new_text"] for c in details["changes"]])
        self.assertEqual(sorted(c["offset"] for c in details["changes"]), [c["offset"] for c in details["changes"]])
        new_html = world.host.fetch_file("client-a", "run-a", details["html_file"]).decode("utf-8")
        self.assertIn('<h1>Write<span class="hl"> my</span> outline tonight</h1>', new_html)
        self.assertIn('<span class="hl">', new_html)
        self.assertEqual("Write my outline tonight Bring your notes.", markup.Page(new_html).visible_text())
        self.assertEqual(1, len(fx.cards(world)))
        self.assertEqual(1, len(world.store.find("client-a", "release")))
        self.assertEqual(details["html_file"], self.revision(world, revision=2)["body"]["html_file"])
        self.assertEqual(1, self.revision(world, revision=2)["body"]["undo_point"])

    def test_runs_that_cannot_be_matched_are_refused_with_the_runs_listed(self):
        world = fx.World(self)
        fx.add_revision(world, fx.BLOCK_PAGE, revision=1)
        blocked = world.handle(fx.change_command(old_text="Start today", new_text="Begin now"))
        self.assertEqual(("refused", "check_failed"), (blocked["state"], blocked["failure_code"]))
        self.assertEqual(["Start", "today"], [r["text"] for r in blocked["details"]["runs"]])
        self.assertEqual([fx.offset_of(fx.BLOCK_PAGE, "Start"), fx.offset_of(fx.BLOCK_PAGE, "today")],
                         [r["offset"] for r in blocked["details"]["runs"]])
        world2 = fx.World(self)
        fx.add_revision(world2, fx.RUNS_PAGE, revision=1)
        too_few = world2.handle(fx.change_command(old_text="Build your book", new_text="Go"))
        self.assertEqual(("refused", "check_failed"), (too_few["state"], too_few["failure_code"]))
        self.assertEqual(["Build ", "your", " book"], [r["text"] for r in too_few["details"]["runs"]])
        self.assertEqual(1, self.revision(world)["revision"])
        self.assertEqual(1, self.revision(world2)["revision"])
        self.assertEqual(([], []), (fx.cards(world), fx.cards(world2)))


class TestA4NeedsTheLook(RowCase):
    """F39-A4: D12 measured checks run again on the new revision; a failing revision is stored needs_look."""

    def test_a_failing_design_check_stores_the_revision_marked_needs_the_look_and_blocks_its_card(self):
        lines = ["first phone screen: it does not hold the headline",
                 "contrast: h1.hero in section hero: 2.4 to 1, needs 4.5 to 1 (phone)"]
        world = fx.World(self, passed=False, failing_lines=lines)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        result = world.handle(fx.change_command(old_text="Start today", new_text="A much longer headline that wraps well past the first phone screen"))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual((2, 1, True), (result["details"]["revision"], result["details"]["undo_point"], result["details"]["needs_look"]))
        stored = self.revision(world, revision=2)["body"]
        self.assertEqual((True, None), (stored["needs_look"], stored["look_receipt"]))
        self.assertEqual(1, stored["undo_point"])
        card = fx.cards(world)[0]
        self.assertEqual(("blocked", result["details"]["html_file"]), (card["state"], card["html_file"]))
        self.assertTrue(any(line in " ".join(card["content"]["lines"]) for line in lines))
        self.assertIn("needs the look", result["message"])
        self.assertEqual((2, False), (world.skill.checked[0]["inputs"]["revision"], world.skill.checked[0]["inputs"]["with_look"]))
        self.assertEqual(1, len(world.store.find("client-a", "release")))
        self.assertTrue(self.revision(world, revision=1)["body"]["look_receipt"], "the earlier passing revision stays as it was")

    def test_a_passing_check_keeps_the_revision_clean_and_carries_its_passing_look_receipt(self):
        world = fx.World(self, passed=True)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        result = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(False, result["details"]["needs_look"])
        stored = self.revision(world, revision=2)["body"]
        self.assertEqual((False, "passed"), (stored["needs_look"], stored["look_receipt"]["status"]))
        self.assertEqual("draft", fx.cards(world)[0]["state"])
        self.assertEqual((2, "page.check"), (world.skill.checked[0]["inputs"]["revision"], world.skill.checked[0]["action"]))
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")

    def test_a_revision_already_needing_the_look_cannot_be_cleared_by_a_text_change(self):
        world = fx.World(self, passed=True)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1, needs_look=True, look_receipt=None)
        result = world.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["needs_look"])
        self.assertTrue(self.revision(world, revision=2)["body"]["needs_look"])
        self.assertEqual("blocked", fx.cards(world)[0]["state"])


if __name__ == "__main__":
    unittest.main()
