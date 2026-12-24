"""U46: the chat driver asks the one question file one at a time with the
recommended answer, and the chat driver and the mini app write the same intake
file for the same answers (AT60)."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
PRES = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations"
REAL_PRES = (ROOT / "23-ai-workforce-blueprint" / "department-groups" / "creative-media"
             / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations")
APP = PRES / "intake" / "interview-app"
DRIVER = PRES / "scripts" / "deck-intake-driver.py"
QUESTIONS = APP / "pages" / "questions.json"
HELPER = HERE / "mini_app_drive.mjs"

sys.path.insert(0, str(APP / "bridge"))
import intake_writer as iw  # noqa: E402
import intake_bridge as bridge  # noqa: E402

TIMESTAMP_KEYS = {"created_at", "asked_at", "at", "answered_at",
                  "completed_at", "updated_at"}
IDENTITY_KEYS = {"intake_session_id", "company_id", "installation_id",
                 "presentation_id", "run_id"}
REQUESTER_ENV = ("PRESENTATION_REQUESTER_CHAT_ID", "ROUTE_PRES_REQUESTER_CHAT_ID",
                 "MC_ROUTE_REQUESTER_CHAT_ID", "PRESENTATION_REQUESTER_CHANNEL",
                 "PRESENTER_CHAT_ID", "PRESENTER_CHANNEL")


def _load_driver():
    spec = importlib.util.spec_from_file_location("deck_intake_driver_u46", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_driver(run_dir, args, env_extra=None):
    env = os.environ.copy()
    for key in REQUESTER_ENV:
        env.pop(key, None)
    # Scripted chat answers carry no client messages, so the PD-004b proof
    # at --complete cannot prove them; warn is its documented opt-in for a
    # walk with no real messages to resolve. The enforce refusal itself is
    # proven by test_u46_operator_contract_compat.py (tampered stamp).
    env.setdefault("PRESENTATION_INTAKE_PROVENANCE", "warn")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(DRIVER), "--run-dir", str(run_dir), *args],
        capture_output=True, text=True, env=env, timeout=90)


def _drive_chat(run_dir, plan, env_extra=None):
    """Walk the chat driver with the same scripted answers the page walked."""
    run_dir.mkdir(parents=True, exist_ok=True)
    proc = _run_driver(run_dir, ["--next"], env_extra)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    q = json.loads(proc.stdout)
    seen = []
    while q.get("question_id"):
        qid = q["question_id"]
        seen.append(q)
        act = plan.get(qid, {})
        if "type" in act:
            answer = act["type"]
        elif "pick" in act:
            answer = act["pick"] if isinstance(act["pick"], str) else act["pick"][0]
        elif q.get("recommended") is not None:
            answer = str(q["recommended"])
        else:
            answer = ""
        proc = _run_driver(run_dir, ["--answer", qid, answer], env_extra)
        assert proc.returncode == 0, (qid, proc.stderr + proc.stdout)
        q = json.loads(proc.stdout)
    return seen, q


def _run_mini_app(tmp_path, plan):
    plan_path = tmp_path / "plan.json"
    out_path = tmp_path / "mini-record.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    proc = subprocess.run(["node", str(HELPER), str(plan_path), str(out_path)],
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return json.loads(out_path.read_text(encoding="utf-8"))


def _write_mini_run(run_dir, record):
    run_dir.mkdir(parents=True, exist_ok=True)
    copy = json.loads(json.dumps(record["intake"]))
    assert bridge._record_run_dir_files(run_dir, copy, False) is True


def _strip(obj, keys):
    if isinstance(obj, dict):
        return {k: _strip(v, keys) for k, v in obj.items() if k not in keys}
    if isinstance(obj, list):
        return [_strip(v, keys) for v in obj]
    return obj


def _intake(run_dir):
    return json.loads((run_dir / "working" / "copy" / "intake.json")
                      .read_text(encoding="utf-8"))


def _counted_ids(kind, goal):
    rows = json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    said = {
        "presentation_type": kind, "goal": goal,
        "needs_offer": "yes" if goal == "buy_offer" or kind == "signature" else "no",
    }
    out = []
    for q in sorted(rows, key=lambda q: q["order"]):
        if q.get("with") or q.get("screen") or q.get("hidden"):
            continue
        if q["id"] == "time_to_result":
            # The AT60 plans state a time in the offer list (or carry no
            # offer), so M8 never asks this one here.
            continue
        cond = q.get("conditional_on")
        if cond:
            if "equals" in cond and said.get(cond["id"]) != cond["equals"]:
                continue
            if "in" in cond and said.get(cond["id"]) not in cond["in"]:
                continue
        out.append(q["id"])
    return out


def _identity_for(record):
    return {
        "PRESENTATION_INTAKE_SESSION_ID": record["session"]["intake_session_id"],
        "INTAKE_COMPANY_ID": record["session"]["company_id"],
        "INTAKE_INSTALLATION_ID": record["session"]["installation_id"],
        "PRESENTATION_PRESENTATION_ID": record["session"]["presentation_id"],
        "PRESENTATION_RUN_ID": record["session"]["run_id"],
    }


def _chat_for_plan(tmp_path, plan, name):
    record = _run_mini_app(tmp_path, plan)
    identity = _identity_for(record)
    mini_dir = tmp_path / f"{name}-mini"
    _write_mini_run(mini_dir, record)
    chat_dir = tmp_path / f"{name}-chat"
    seen, done = _drive_chat(chat_dir, plan, identity)
    assert done.get("status") == "complete", done
    proc = _run_driver(chat_dir, ["--complete"], identity)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert json.loads(proc.stdout)["status"] == "complete"
    return record, seen, _intake(mini_dir), _intake(chat_dir)


SIMPLE_PLAN = {
    "topic": {"type": "Why bees matter"},
    "audience": {"type": "garden club"},
    "goal": {"pick": "Just learn"},
}

SELLING_PLAN = {
    "topic": {"type": "Why small shops lose good workers"},
    "audience": {"type": "gym owners"},
    "goal": {"pick": "Buy my offer"},
    "offer_name": {"type": "The Momentum Method"},
    "final_price": {"type": "497"},
    "offer_stack": {"type": "The Momentum Method course, weekly calls, and the template pack. See results in 8 weeks"},
    "named_methodology": {"type": "The Momentum Method"},
}


def test_at60_a_simple_deck_writes_the_same_intake_file(tmp_path):
    record = _run_mini_app(tmp_path, SIMPLE_PLAN)
    mini_dir = tmp_path / "mini"
    _write_mini_run(mini_dir, record)
    identity = {
        "PRESENTATION_INTAKE_SESSION_ID": record["session"]["intake_session_id"],
        "INTAKE_COMPANY_ID": record["session"]["company_id"],
        "INTAKE_INSTALLATION_ID": record["session"]["installation_id"],
        "PRESENTATION_PRESENTATION_ID": record["session"]["presentation_id"],
        "PRESENTATION_RUN_ID": record["session"]["run_id"],
    }
    chat_dir = tmp_path / "chat"
    seen, done = _drive_chat(chat_dir, SIMPLE_PLAN, identity)
    assert done.get("status") == "complete"
    proc = _run_driver(chat_dir, ["--complete"], identity)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert json.loads(proc.stdout)["status"] == "complete"

    mini = _intake(mini_dir)
    chat = _intake(chat_dir)
    assert "created_at" in mini and "created_at" in chat
    assert mini["answer_taps"]["client_notes"]["at"]
    assert chat["answer_taps"]["client_notes"]["at"]
    mini_stripped = _strip(mini, TIMESTAMP_KEYS)
    chat_stripped = _strip(chat, TIMESTAMP_KEYS)
    assert mini_stripped == chat_stripped
    assert json.dumps(mini_stripped, ensure_ascii=False) == json.dumps(chat_stripped, ensure_ascii=False)
    # the chat asked the same questions the page showed, one at a time
    page_visible = [q["id"] for q in json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]
                    if q["id"] in record["intake"]["answers"]
                    and not q.get("hidden") and not q.get("with")]
    chat_visible = [q["question_id"] for q in seen if not q.get("with")]
    assert chat_visible == page_visible
    chat_counted = [q["question_id"] for q in seen
                    if not q.get("with") and q.get("screen") != "plan"]
    assert chat_counted == _counted_ids("from_scratch", "just_learn")
    assert len(chat_counted) == 12
    assert chat_stripped["intake"]["goal"] == "just_learn"
    assert chat_stripped["pre_presentation_capture"]["WANT_SALES_CHECKOUT"] == "no"


def test_at60_a_selling_deck_writes_the_same_intake_file(tmp_path):
    record, seen, mini, chat = _chat_for_plan(tmp_path, SELLING_PLAN, "selling")
    assert _strip(mini, TIMESTAMP_KEYS) == _strip(chat, TIMESTAMP_KEYS)
    assert json.dumps(_strip(mini, TIMESTAMP_KEYS), ensure_ascii=False) == \
        json.dumps(_strip(chat, TIMESTAMP_KEYS), ensure_ascii=False)
    assert chat["deck_brief"]["OFFER_NAME"] == "The Momentum Method"
    assert chat["deck_brief"]["TIME_TO_RESULT"] == "8 weeks"
    assert chat["intake"]["goal"] == "buy_offer"
    assert chat["pre_presentation_capture"]["WANT_SALES_CHECKOUT"] == "yes"
    assert chat["pre_presentation_capture"]["WANT_VSL_PAGE"] == "yes"
    chat_counted = [q["question_id"] for q in seen
                    if not q.get("with") and q.get("screen") != "plan"]
    assert chat_counted == _counted_ids("from_scratch", "buy_offer")
    assert len(chat_counted) == 16


def test_at60_without_door_ids_the_answer_record_is_the_same(tmp_path):
    record = _run_mini_app(tmp_path, SIMPLE_PLAN)
    mini_dir = tmp_path / "mini"
    _write_mini_run(mini_dir, record)
    chat_dir = tmp_path / "chat"
    _drive_chat(chat_dir, SIMPLE_PLAN)
    proc = _run_driver(chat_dir, ["--complete"])
    assert proc.returncode == 0, proc.stderr + proc.stdout
    mini = _strip(_intake(mini_dir), TIMESTAMP_KEYS | IDENTITY_KEYS)
    chat = _strip(_intake(chat_dir), TIMESTAMP_KEYS | IDENTITY_KEYS)
    assert mini == chat
    assert chat["answers"] == mini["answers"]
    assert chat["answer_taps"] == mini["answer_taps"]
    assert chat["deck_brief"] == mini["deck_brief"]
    assert chat["pre_presentation_capture"] == mini["pre_presentation_capture"]
    assert chat["intake"] == mini["intake"]


def test_at60_one_question_file_remains():
    rows = json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    found = []
    for root, dirs, files in os.walk(REAL_PRES):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            if name.endswith("questions.json"):
                found.append(os.path.relpath(os.path.join(root, name), REAL_PRES))
    assert found == ["intake/interview-app/pages/questions.json"], found
    for old in ("deck-intake-questions.json", "upsell-questions.json",
                "question_sequence.py"):
        assert not os.path.lexists(PRES / "intake" / old), old
        assert not os.path.exists(REAL_PRES / "intake" / old), old
    mod = _load_driver()
    assert pathlib.Path(mod.QUESTIONS_PATH).resolve() == QUESTIONS.resolve()
    assert [q["id"] for q in mod.get_questions(mod.load_question_schema())] == \
        [q["id"] for q in sorted(rows, key=lambda q: q["order"])]
    proc = _run_driver(HERE, ["--question-set"])
    assert proc.returncode == 0, proc.stderr
    exported = json.loads(proc.stdout)
    assert exported["total_questions"] == len(rows)
    assert exported["questions"][0]["id"] == "presentation_type"


def test_chat_driver_asks_one_at_a_time_with_the_recommended_answer(tmp_path):
    run_dir = tmp_path / "walk"
    proc = _run_driver(run_dir, ["--next"])
    assert proc.returncode == 0, proc.stderr
    first = json.loads(proc.stdout)
    assert isinstance(first, dict) and first["question_id"] == "presentation_type"
    assert first["recommended"] == "from_scratch"
    assert first["recommended_label"] == "A brand-new talk"
    # an out-of-order answer is refused: one question at a time
    bad = _run_driver(run_dir, ["--answer", "goal", "just_learn"])
    assert bad.returncode == 1
    assert "presentation_type" in bad.stdout
    # the recommended answer follows the path and the why-not rows say so
    proc = _run_driver(run_dir, ["--answer", "presentation_type", "signature"])
    assert proc.returncode == 0, proc.stderr
    topic = json.loads(proc.stdout)
    assert topic["question_id"] == "topic"
    assert "recommended" not in topic and topic.get("no_recommendation")
    seen = {}
    q = topic
    while q.get("question_id") and len(seen) < 30:
        qid = q["question_id"]
        seen[qid] = q
        if qid == "story":
            ans = "I was broke and scared. Then I learned. Now I am calm."
        elif qid == "teaching_steps":
            ans = "1. plan\n2. cook\n3. rest"
        elif qid == "pain_points":
            ans = "1. one\n2. two\n3. three"
        elif qid == "audience":
            ans = "busy parents"
        elif qid == "time_to_result":
            ans = "about 2 weeks"
        elif q.get("recommended") is not None:
            ans = str(q["recommended"])
        else:
            ans = "a link" if qid == "image_links" else "x"
        proc = _run_driver(run_dir, ["--answer", qid, ans])
        assert proc.returncode == 0, (qid, proc.stderr + proc.stdout)
        q = json.loads(proc.stdout)
    assert seen["duration_min"]["recommended"] == "90"
    assert seen["pain_points"]["prompt"]
    assert seen["signature_frame"]["recommended"] == "original"
    # one question object per turn, never a batch
    assert all(isinstance(v, dict) and "question_id" in v for v in seen.values())
    assert len(seen) >= 19


def test_rec_state_ready_and_id_rule_needs_both_conditions():
    mod = _load_driver()
    rows = {q["id"]: q
            for q in json.loads(QUESTIONS.read_text(encoding="utf-8"))["questions"]}
    # pages_kind combines ready+id. Chat has no helper source, so ready counts
    # as unmet: a selling goal alone must not recommend Signature pages.
    assert mod._rec_state(rows["pages_kind"], {"goal": "buy_offer"}) == {"value": "simple"}
    assert mod._rec_state(rows["pages_kind"], {"goal": "just_learn"}) == {"value": "simple"}
    # id-only, on_file-only and ready-only rules keep their answers.
    assert mod._rec_state(rows["duration_min"],
                          {"presentation_type": "signature"}) == {"value": "90"}
    assert mod._rec_state(rows["duration_min"],
                          {"presentation_type": "from_scratch"}) == {"value": "45"}
    assert mod._rec_state(rows["deliverables"], {"goal": "buy_offer"})["value"].startswith("script, voice")
    assert mod._rec_state(rows["deliverables"], {"goal": "just_learn"}) == {"value": "script, workbook"}
    assert mod._rec_state(rows["presentation_type"], {}) == {"value": "from_scratch"}
    assert mod._rec_state(rows["run_mode"], {}) == {"value": "ultra"}
