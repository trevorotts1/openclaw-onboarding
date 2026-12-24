"""U22: the question set (AT25) and the map of the old 28 questions (AT62 a)."""
import json
import pathlib
import re
import subprocess

APP = pathlib.Path(__file__).resolve().parents[4] / "intake" / "interview-app"
TEXT = (APP / "pages" / "questions.json").read_text(encoding="utf-8")
QUESTIONS = json.loads(TEXT)["questions"]
FIELDS = json.loads((APP / "schema" / "intake_fields.json").read_text(encoding="utf-8"))
BY_ID = {q["id"]: q for q in QUESTIONS}
REASONS = ("sales_checkout_declined_reason", "vsl_page_declined_reason",
           "email_sequences_declined_reason", "motion_graphics_declined_reason")


def counted(kind, goal, stated=True):
    """The counted questions one person is asked, in order. `stated` says
    whether the offer list already states a time (M8): with no stated time
    and today's engine, an offer deck is asked the one extra question."""
    said = {"presentation_type": kind, "goal": goal,
            "needs_offer": "yes" if goal == "buy_offer" or kind == "signature" else "no"}
    out = []
    for q in sorted(QUESTIONS, key=lambda q: q["order"]):
        if q.get("with") or q.get("screen") or q.get("hidden"):
            continue
        if q["id"] == "time_to_result" and stated:
            continue
        cond = q.get("conditional_on")
        if cond and said[cond["id"]] != cond["equals"]:
            continue
        out.append(q["id"])
    return out


def test_at25_four_paths_have_12_16_19_and_20_questions():
    assert len(counted("from_scratch", "book_call")) == 12
    assert len(counted("from_scratch", "buy_offer")) == 16
    assert len(counted("signature", "just_learn")) == 19
    assert len(counted("signature", "buy_offer")) == 20
    # M8: no time stated in the offer list adds the one question to the
    # three paths that carry an offer; the simple deck is unchanged.
    assert len(counted("from_scratch", "book_call", stated=False)) == 12
    assert len(counted("from_scratch", "buy_offer", stated=False)) == 17
    assert len(counted("signature", "just_learn", stated=False)) == 20
    assert len(counted("signature", "buy_offer", stated=False)) == 21
    assert counted("from_scratch", "buy_offer", stated=False).index(
        "time_to_result") == counted("from_scratch", "buy_offer").index("offer_stack") + 1


def test_at25_the_look_is_always_the_last_question():
    for kind in ("from_scratch", "signature"):
        for goal in BY_ID["goal"]["allowed_values"]:
            assert counted(kind, goal)[-1] == "look"


def test_at25_every_question_is_recommended_or_says_why_not():
    unmarked = [q["id"] for q in QUESTIONS
                if not q.get("hidden") and not q.get("with")
                and not q.get("recommended") and not q.get("no_recommendation")]
    assert unmarked == []
    no_rec = [q for q in QUESTIONS if q.get("no_recommendation")]
    assert [q["id"] for q in no_rec] == ["topic", "time_to_result", "story"]
    assert all(len(q["examples"]) == 2 for q in no_rec)
    assert all(q.get("why") for q in QUESTIONS if q.get("recommended"))


def test_at25_every_recommended_choice_is_a_real_choice():
    for q in QUESTIONS:
        if not q.get("allowed_values") or not q.get("recommended"):
            continue
        picks = [q["recommended"]] + [r["value"] for r in q.get("recommended_when", [])]
        for pick in picks:
            parts = pick.split(q["joiner"]) if q.get("joiner") else [pick]
            assert set(parts) <= set(q["allowed_values"]), (q["id"], pick)


def test_at25_the_why_not_questions_are_gone():
    for reason in REASONS:
        assert reason not in TEXT
    assert "declined_reason" not in TEXT


def test_no_model_plumbing_and_no_model_ids():
    for gone in ("ollama_plan", "deepseek_variant", "openrouter_model"):
        assert gone not in BY_ID
    # A model id reads like maker/model-1: lower case, a slash, a dash.
    assert not re.search(r"\b[a-z0-9-]+/[a-z0-9]+-[a-z0-9.-]+", json.dumps(QUESTIONS))


def test_the_plan_screen_defaults():
    assert BY_ID["pick_for_me"]["recommended"] == "yes"
    assert BY_ID["pick_for_me"]["after_seconds"] == 900
    assert BY_ID["pick_for_me"]["note"] == "picked for you."
    assert BY_ID["pick_for_me"]["person_only"] == [
        "build_it", "credits_out", "key_refused", "key_cap", "over_budget", "stop", "test_decks_go"]
    assert list(BY_ID["run_mode"]["value_labels"].values()) == ["Ultra", "Standard", "Saver"]
    assert BY_ID["voice"]["screen"] == "plan"


def test_every_row_is_one_the_live_worker_takes():
    lib = APP / "deployed-r2" / "src" / "lib.js"
    code = (f"import({json.dumps(lib.as_uri())}).then(m => console.log(JSON.stringify("
            f"m.validateQuestionsPayload(JSON.parse(require('fs').readFileSync("
            f"{json.dumps(str(APP / 'pages' / 'questions.json'))}, 'utf8'))))))")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == {"ok": True}


def test_at62a_each_old_id_is_in_the_map_exactly_once():
    old = subprocess.run(
        ["node", "-e", f"import({json.dumps((APP / 'schema' / 'intake_fields.js').as_uri())})"
         ".then(m => console.log(JSON.stringify(m.INTAKE_CONTRACT.fields.map(f => [f.id, f.canonical_path]))))"],
        capture_output=True, text=True, check=True).stdout
    old = dict(json.loads(old))
    assert len(old) == 28
    mapped = [row["id"] for row in FIELDS["field_map"]]
    assert sorted(mapped) == sorted(old), "each id once, none missing, none extra"
    paths = {f["id"]: f["canonical_path"] for f in FIELDS["fields"]}
    for row in FIELDS["field_map"]:
        assert row["now"]
        asked = row["id"] in BY_ID
        assert asked == (row["status"] in ("kept", "merged")
                         or row["id"] in ("named_methodology", "transformation_promise")), row
        if asked:
            q = BY_ID[row["id"]]
            path = "intake.json." + q["key"] if q["storeOn"] == "intake.json" else q["storeOn"]
            assert path == old[row["id"]] == paths[row["id"]], "a kept id keeps its place"


def test_nothing_derived_or_dropped_is_still_required():
    rules = FIELDS["new_set_required"]
    required = {p for group in rules.values() for p in group}
    # NAMED_METHODOLOGY is required again for a deck with an offer; the time
    # to result stays out of the static sets (its requirement is conditional
    # on the engine switch and a stated time, enforced box-side).
    for path in ("deck_brief.TRANSFORMATION_PROMISE",
                 "deck_brief.TIME_TO_RESULT", "pre_presentation_capture.EXTRACTED_SUBSTANCE"):
        assert path not in required
    assert not [p for p in required if "DECLINED" in p]
    known = {f["canonical_path"] for f in FIELDS["fields"]}
    assert required <= known, "a required field nobody asks for would block every person"


def test_the_generated_files_match_the_contract():
    subprocess.run(["node", str(APP / "tools" / "gen_ui_questions.mjs"), "--check"], check=True, capture_output=True)
