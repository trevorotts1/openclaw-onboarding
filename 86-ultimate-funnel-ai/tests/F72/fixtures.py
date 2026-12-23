"""Shared fixtures for the F72 tests: a saved F63 quiz draft, a quiet host, command builders."""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.stand_ins import Clock, OpenClawHostStandIn, StoreStandIn  # noqa: E402
from ufa.journeys.quiz import rules  # noqa: E402
from ufa.studio.quizview import QuizView  # noqa: E402
from ufa.studio.quizview import quizview as qv  # noqa: E402

CLIENT, RUN = "client-a", "run-a"
QUIZ_ID = f"{RUN}:quiz"  # F63's quiz record id for this run
PAGE_RECORD = f"{RUN}:quiz-page:A"
STYLE = ":root{--sl-color-accent:#123456;--sl-color-ground-light:#ffffff}\n.sl-opening{padding:1rem}"
LOOK = copy.deepcopy(tables.examples()["shapes"]["look_receipt"])

QUESTIONS = [
    {"id": "q1", "question": "Which sounds most like you?", "required": True, "options": [
        {"id": "q1a", "label": "I work alone", "tag": "solo"},
        {"id": "q1b", "label": "I make videos", "tag": "creators"}]},
    {"id": "q2", "question": "What do you need most right now?", "required": True, "options": [
        {"id": "q2a", "label": "A simpler plan", "tag": "solo"},
        {"id": "q2b", "label": "More visibility", "tag": "creators"}]},
    {"id": "q3", "question": "How soon do you want to start?", "required": False, "options": [
        {"id": "q3a", "label": "This week", "tag": "creators"},
        {"id": "q3b", "label": "When I am ready", "tag": "solo"}]},
]
AUDIENCES = [
    {"tag": "solo", "name": "Solo founders", "page_key": "solo", "link": "https://www.example.com/solo?aud=solo&pick=1"},
    {"tag": "creators", "name": "Creators", "page_key": "creators",
     "link": "https://www.example.com/creators?aud=creators&pick=1"},
]
LINKS = {"solo": AUDIENCES[0]["link"], "creators": AUDIENCES[1]["link"], "default": "https://www.example.com/"}


def draft_body(questions=None):
    """A saved quiz draft body in F63's shape, with its answer table and every answer path."""
    questions = copy.deepcopy(QUESTIONS if questions is None else questions)
    body = {
        "schema_version": records.SCHEMA_VERSION, "page_key": "quiz-page", "version": "A",
        "title": "Which page is right for you?", "intro": "Two quick questions.",
        "questions": questions, "tie_rule": rules.TIE_RULE, "default_key": rules.DEFAULT_KEY,
        "audiences": copy.deepcopy(AUDIENCES), "default": {"page_key": "main", "link": LINKS["default"]},
        "result_links": dict(LINKS), "contact_step": rules.contact_step(),
        "look_receipt": copy.deepcopy(LOOK), "request_digest": "seeded", "built_at": "2026-12-22T14:30:00Z",
        "offered": True,
    }
    info = {"audiences": body["audiences"], "default": body["default"], "links": dict(LINKS),
            "order": [row["tag"] for row in AUDIENCES]}
    body["answer_table"] = rules.data_table(questions, info)
    try:
        body["answer_paths"] = rules.path_table(questions, body["answer_table"])
    except rules.Refusal:  # a seeded draft with an unmapped answer, for the refusal tests
        body["answer_paths"] = []
    body["path_count"] = len(body["answer_paths"])
    return body


class QuietHost(OpenClawHostStandIn):
    """A host that keeps files and never starts a child, a worker or a model connection."""

    def model_connection(self, role):
        raise AssertionError("a model connection was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, client_id, run_id, role, instructions):
        raise AssertionError("a Skill 71 worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class World:
    def __init__(self, case, *, questions=None):
        self.folder = tempfile.mkdtemp(prefix="f72-")
        case.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = Clock()
        self.host = QuietHost(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.module = QuizView(self.store, self.host, self.clock)
        self.body = draft_body(questions)
        self.seed()

    def handle(self, command):
        return self.module.handle(command)

    def seed(self, body=None):
        body = copy.deepcopy(self.body if body is None else body)
        try:
            qv._finish_body(body)
        except rules.Refusal:  # unmapped seeded draft: keep the table, refuse paths later
            body["answer_table"] = rules.data_table(body["questions"], qv._links_info(body))
            body["answer_paths"], body["path_count"], body["offered"] = [], 0, False
        page_html, paste = qv._page_and_paste(body, STYLE)
        html_file = self.host.keep_file(CLIENT, RUN, "quiz-page/A/r1.html", page_html.encode("utf-8"))
        paste_file = self.host.keep_file(CLIENT, RUN, "quiz-page/A/r1-paste.html", paste.encode("utf-8"))
        page_body = copy.deepcopy(tables.examples()["shapes"]["page_revision"])
        page_body.update(page_key="quiz-page", version="A", page_kind="quiz", html_file=html_file,
                         paste_ready_file=paste_file, pictures=[], design_system=2,
                         look_receipt=copy.deepcopy(LOOK), undo_point=None, needs_look=False,
                         scripts=[], form_id=None, destination_id=None)
        page_record = records.new("stored_record", client_id=CLIENT, workspace_id="workspace-a",
                                  location_id="location-a", run_id=RUN, kind="page_revision",
                                  record_id=PAGE_RECORD, revision=1, body=page_body)
        self.store.put("page_revision", page_record)
        body["page_revision"] = {"record_id": PAGE_RECORD, "revision": 1, "html_file": html_file,
                                 "paste_ready_file": paste_file, "look_receipt": copy.deepcopy(LOOK),
                                 "needs_look": False}
        quiz_record = records.new("stored_record", client_id=CLIENT, workspace_id="workspace-a",
                                  location_id="location-a", run_id=RUN, kind="quiz",
                                  record_id=QUIZ_ID, revision=1, body=body)
        return self.store.put("quiz", quiz_record)

    def draft(self, revision=None):
        return self.store.get(CLIENT, "quiz", QUIZ_ID, revision=revision)

    def page_revision(self, revision=None):
        return self.store.get(CLIENT, "page_revision", PAGE_RECORD, revision=revision)

    def cards(self):
        return [e for e in self.store.events(CLIENT, RUN) if e["event_type"] == "card"]


def make_command(action, inputs, *, expected_revision=None, client_id=CLIENT, run_id=RUN,
                 command_id="command-1", request_key="request-1", source_channel="chat",
                 origin=None, target=None):
    fields = dict(client_id=client_id, workspace_id="workspace-a", location_id="location-a",
                  run_id=run_id, command_id=command_id, request_key=request_key,
                  source_channel=source_channel, principal={"kind": "owner", "id": "owner-1"},
                  binding_id="binding-a", action=action,
                  target=target or {"kind": "quiz", "id": QUIZ_ID},
                  expected_revision=inputs.get("revision", 1) if expected_revision is None
                  else expected_revision,
                  inputs=inputs, approval_refs=[])
    if origin is not None:
        fields["origin"] = origin
    return records.new("command", **fields)


def step_pages_command(*, revision=1, expected_revision=None, **more):
    return make_command("quiz.step_pages", {"page": QUIZ_ID, "revision": revision},
                        expected_revision=revision if expected_revision is None else expected_revision,
                        **more)


def change_command(action, block_id, *, revision=1, expected_revision=None, **more):
    return make_command(action, {"page": QUIZ_ID, "revision": revision, "block_id": block_id},
                        expected_revision=revision if expected_revision is None else expected_revision,
                        **more)


def text_command(block_id, offset, old_words, new_words, *, revision=1, expected_revision=None, **more):
    return make_command("quiz.change_text",
                        {"page": QUIZ_ID, "revision": revision, "block_id": block_id,
                         "offset": offset, "old_words": old_words, "new_words": new_words},
                        expected_revision=revision if expected_revision is None else expected_revision,
                        **more)


def preview_html(world, payload, which):
    """The stored preview file of the frame (`which == "frame"`) or of one step (its step_id)."""
    if which == "frame":
        folder, name = "frame", "frame.html"
    else:
        folder, name = which, f"step-{which}.html"
    path = f"quizview/{qv._digest(QUIZ_ID)}/r{payload['revision']}/{name}"
    return world.host.fetch_file(CLIENT, RUN, path).decode("utf-8")


def block_holding(world, payload, which, words):
    """(block_id, offset) of the preview block holding `words`, as quiz.step_pages lists it."""
    html = preview_html(world, payload, which)
    offset = html.index(words, html.index("<body>"))
    step = next(s for s in payload["steps"] if s["step_id"] == which) if which != "frame" \
        else {"block_map": payload["frame"]["block_map"]}
    for block in step["block_map"]["blocks"]:
        if block["start"] <= offset < block["end"]:
            return block["block_id"], offset
    raise AssertionError(f"no block of {which} holds {words!r}")
