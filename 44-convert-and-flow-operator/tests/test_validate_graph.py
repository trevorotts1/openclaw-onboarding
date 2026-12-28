import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
VALIDATOR = ROOT.parent / "tools" / "validate_graph.py"
FIXTURES = ROOT / "fixtures" / "graph"


def run_graph(name):
    return subprocess.run(
        [sys.executable, str(VALIDATOR), "graph", "--export",
         str(FIXTURES / name)], capture_output=True, text=True
    )


GRAPH_CASES = [
    ("linear_ok.json", 0, "PASS", None),
    ("orphan_node.json", 1, "FAIL", "ORPHAN"),
    ("unwired_branch.json", 1, "FAIL", "UNWIRED_BRANCH"),
    ("dangling_next.json", 1, "FAIL", "DANGLING"),
    ("unparseable.badjson", 2, "UNVERIFIED", None),
    ("cross_branch.json", 1, "FAIL", "CROSS_BRANCH"),
    ("unterminated.json", 1, "FAIL", "UNTERMINATED"),
    ("cycle_illegal.json", 1, "FAIL", "CYCLE"),
    ("loop_legal.json", 0, "PASS", None),
    ("cycle_unreached_loop.json", 1, "FAIL", "CYCLE"),
]


@pytest.mark.parametrize("fixture,code,verdict,kind", GRAPH_CASES)
def test_graph(fixture, code, verdict, kind):
    result = run_graph(fixture)
    report = json.loads(result.stdout)
    assert result.returncode == code
    assert report["verdict"] == verdict
    if fixture in ("linear_ok.json", "unparseable.badjson", "loop_legal.json"):
        assert report["failures"] == []
    if kind:
        failures = [f for f in report["failures"] if f["kind"] == kind]
        assert failures
        if kind == "ORPHAN":
            assert failures[0]["node_id"] == "n3"
        if kind == "UNWIRED_BRANCH":
            assert failures[0]["targets"] == 1
        if kind == "CROSS_BRANCH":
            assert failures[0]["node_id"] == "then1"
            assert failures[0]["target"] == "else1"
        if fixture == "unterminated.json":
            assert failures[0]["node_id"] == "u3"
        if fixture == "cycle_illegal.json":
            assert failures[0]["cycle"]
        if fixture == "cycle_unreached_loop.json":
            kinds = {failure["kind"] for failure in report["failures"]}
            assert "CYCLE" in kinds
            assert "ORPHAN" in kinds


def test_unverified_is_never_pass():
    report = json.loads(run_graph("unparseable.badjson").stdout)
    assert report["verdict"] != "PASS"


def test_deps(tmp_path):
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"templates": [
        {"id": "n1", "tag": "ZHC-demo", "pipelineId": "PIPE-1"}
    ]}))
    manifest = tmp_path / "deps.json"

    def run(path):
        return subprocess.run(
            [sys.executable, str(VALIDATOR), "deps", "--export",
             str(export), "--deps", str(path)],
            capture_output=True, text=True
        )

    manifest.write_text(json.dumps({"tags": ["ZHC-demo"], "pipelines": ["PIPE-1"]}))
    result = run(manifest)
    assert result.returncode == 0
    assert json.loads(result.stdout)["verdict"] == "PASS"

    manifest.write_text(json.dumps({"tags": [], "pipelines": ["PIPE-1"]}))
    result = run(manifest)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert {"kind": "tags", "name": "ZHC-demo"} in report["missing"]

    result = run(tmp_path / "missing.json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["verdict"] == "FAIL"


def test_failure_wins_over_unverified(tmp_path):
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"templates": [
        {"id": "r1", "type": "tag", "parentKey": None, "next": "b1"},
        {"id": "b1", "type": "if_else", "parentKey": "r1"},
        {"id": "n3", "type": "wait", "parentKey": "r1", "next": None},
    ]}))
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "graph", "--export", str(export)],
        capture_output=True, text=True,
    )
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    assert report["orphans"] == 1
    assert report["unverified"]


def test_invalid_contract_with_missing_manifest_fails(tmp_path):
    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({
        "playbook_structure_hash": "",
        "tags": {"applies": []},
        "fields": [],
        "calendars": [],
    }))
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "deps", "--build-contract",
         str(contract)],
        capture_output=True, text=True,
    )
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    assert report["schema_errors"]


def load_identity_failures():
    spec = importlib.util.spec_from_file_location("validate_graph", VALIDATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.identity_failures


def test_identity_failures_duplicate_id():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "parentKey": None},
        {"id": "a", "parentKey": "a"},
    ])
    assert any(f["kind"] == "DUPLICATE_ID" for f in failures)


def test_identity_failures_dangling_next():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "parentKey": None, "next": "missing"},
    ])
    assert any(
        f["kind"] == "DANGLING" and f["field"] == "next"
        for f in failures
    )


def test_identity_failures_malformed_if_else():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "type": "if_else", "parentKey": None,
         "branches": {"yes": "b"}},
        {"id": "b", "parentKey": "a"},
    ])
    assert sum(f["kind"] == "MALFORMED_BRANCH" for f in failures) == 1


def test_identity_failures_two_roots():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "parentKey": None},
        {"id": "b", "parentKey": ""},
    ])
    assert any(f["kind"] == "ROOT" for f in failures)


def test_identity_failures_invalid_parent():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "parentKey": "missing"},
    ])
    assert any(f["kind"] == "PARENT_INVALID" for f in failures)


def test_identity_failures_parent_cycle():
    identity_failures = load_identity_failures()
    failures = identity_failures([
        {"id": "a", "parentKey": "b"},
        {"id": "b", "parentKey": "a"},
    ])
    assert any(f["kind"] == "PARENT_CYCLE" for f in failures)


def test_identity_failures_clean_linear_graph():
    identity_failures = load_identity_failures()
    assert identity_failures([
        {"id": "a", "parentKey": None, "next": "b"},
        {"id": "b", "parentKey": "a", "next": "c"},
        {"id": "c", "parentKey": "b"},
    ]) == []


def test_graph_command_actually_runs_the_identity_checks(tmp_path):
    """The identity checks must be reachable from the gate that runs them.

    `identity_failures()` was implemented and covered by seven passing tests,
    but `graph()` — the function behind the `graph` subcommand and therefore
    behind QC item WF-23 — never called it. A graph with duplicate node ids was
    reported PASS with exit 0 while WF-23's evidence claimed "integrity".
    Testing identity_failures() in isolation could not catch that, so this test
    goes through the command.
    """
    export = tmp_path / "dup.json"
    export.write_text(json.dumps({
        "workflowData": {"templates": [
            {"id": "n1", "type": "sms", "name": "A", "parentKey": None, "next": "n1"},
            {"id": "n1", "type": "end", "name": "A again", "parentKey": "n1"},
        ]}
    }))
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "graph", "--export", str(export)],
        capture_output=True, text=True,
    )
    report = json.loads(result.stdout)
    kinds = {f["kind"] for f in report["failures"]}
    assert result.returncode == 1, (
        "duplicate node ids must fail the graph command; got exit %d %r"
        % (result.returncode, report.get("verdict"))
    )
    assert report["verdict"] == "FAIL"
    assert "DUPLICATE_ID" in kinds, kinds


def _write_export(tmp_path, name, templates):
    export = tmp_path / name
    export.write_text(json.dumps({"workflowData": {"templates": templates}}))
    return export


def _run_export(export):
    return subprocess.run(
        [sys.executable, str(VALIDATOR), "graph", "--export", str(export)],
        capture_output=True, text=True,
    )


def test_declared_join_convergence_is_not_cross_branch(tmp_path):
    """A declared join is the confluence, not a member of either arm.

    04-reminder-1d shape: the join is the false-arm target AND the true
    arm's body feeds it. Classifying the join by parentKey arm read that
    legitimate edge as true-arm-into-false-arm and failed every real
    shipped join. A node with attributes.join true belongs to NO branch.
    """
    export = _write_export(tmp_path, "join.json", [
        {"id": "root", "type": "sms", "name": "Root",
         "parentKey": None, "next": "if1"},
        {"id": "if1", "type": "if_else", "name": "Cond", "parentKey": "root",
         "branches": {"true": "then1", "false": "join1"}},
        {"id": "then1", "type": "sms", "name": "Then",
         "parentKey": "if1", "next": "join1"},
        {"id": "join1", "type": "workflow_goal", "name": "Join",
         "parentKey": "if1", "attributes": {"join": True}},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 0, report["failures"]
    assert report["verdict"] == "PASS"
    assert report["failures"] == []


def test_join_seals_branches_above_it(tmp_path):
    """A confluence seals every branch above it: the join's own
    continuation is post-confluence for all higher arms, so it belongs
    to no branch. Without the seal, join -> next reads as
    None-into-arm and every shipped join with a successor fails.
    """
    export = _write_export(tmp_path, "join_next.json", [
        {"id": "root", "type": "sms", "name": "Root",
         "parentKey": None, "next": "if1"},
        {"id": "if1", "type": "if_else", "name": "Cond", "parentKey": "root",
         "branches": {"true": "then1", "false": "join1"}},
        {"id": "then1", "type": "sms", "name": "Then",
         "parentKey": "if1", "next": "join1"},
        {"id": "join1", "type": "workflow_goal", "name": "Join",
         "parentKey": "if1", "next": "after1",
         "attributes": {"join": True}},
        {"id": "after1", "type": "end", "name": "After",
         "parentKey": "join1"},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 0, report["failures"]
    assert report["verdict"] == "PASS"
    assert report["failures"] == []


def test_graph_emits_each_identity_problem_once(tmp_path):
    """graph() must not report the same problem twice.

    graph() seeds its failures from identity_failures(), which emits DANGLING
    (next and branches) and ROOT. Its own body used to append both again, so
    one missing target read as two DANGLINGs and two roots as two ROOTs —
    inflating any count derived from the failures list (e.g. WF-15 orphans).
    """
    from collections import Counter
    export = _write_export(tmp_path, "dup_emit.json", [
        {"id": "a", "type": "sms", "name": "A",
         "parentKey": None, "next": "ghost"},
        {"id": "b", "type": "end", "name": "B", "parentKey": ""},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    counts = Counter(
        (failure["kind"], failure.get("field"), failure.get("target"))
        for failure in report["failures"]
    )
    assert counts[("DANGLING", "next", "ghost")] == 1, report["failures"]
    assert sum(1 for f in report["failures"] if f["kind"] == "ROOT") == 1, (
        report["failures"]
    )
    assert sum(1 for f in report["failures"] if f["kind"] == "DANGLING") == 1, (
        report["failures"]
    )


def test_graph_flags_dangling_branches_dict_value(tmp_path):
    """A ghost reachable only via branches-as-dict must still fail.

    identity_failures() must cover the branches field, not just next: if
    branches handling were removed, nothing else in graph() reports this
    and the gate would PASS a graph pointing at a missing node. Uses a
    non-branch node type so no MALFORMED_BRANCH/UNWIRED_BRANCH noise.
    """
    export = _write_export(tmp_path, "branches_dict.json", [
        {"id": "a", "type": "sms", "name": "A",
         "parentKey": None, "branches": {"true": "ghost"}},
        {"id": "z", "type": "end", "name": "Z", "parentKey": "a"},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    dangling = [f for f in report["failures"] if f["kind"] == "DANGLING"]
    assert len(dangling) == 1, report["failures"]
    assert dangling[0]["node_id"] == "a"
    assert dangling[0]["field"] == "branches"
    assert dangling[0]["target"] == "ghost"


def test_graph_flags_dangling_branches_list_value(tmp_path):
    """A ghost reachable only via a branches list value must still fail.

    authored_targets() recurses into dict values AND list items: a
    {"true": ["ghost"]} shape must emit exactly one branches DANGLING. If
    branches coverage regressed to str-only dict values, this goes red
    while the dict-str case above stays green.
    """
    export = _write_export(tmp_path, "branches_list.json", [
        {"id": "a", "type": "sms", "name": "A",
         "parentKey": None, "branches": {"true": ["ghost"]}},
        {"id": "z", "type": "end", "name": "Z", "parentKey": "a"},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    dangling = [f for f in report["failures"] if f["kind"] == "DANGLING"]
    assert len(dangling) == 1, report["failures"]
    assert dangling[0]["node_id"] == "a"
    assert dangling[0]["field"] == "branches"
    assert dangling[0]["target"] == "ghost"


def test_graph_reports_shared_next_and_branches_target_once(tmp_path):
    """One missing id via both next and branches is one report, not two.

    identity_failures() dedupes on (node_id, target): the same ghost
    authored in two fields must not read as two DANGLINGs. This is the
    double-emit defect Step B removes — it must not return through the
    new branches coverage.
    """
    export = _write_export(tmp_path, "branches_both.json", [
        {"id": "a", "type": "sms", "name": "A",
         "parentKey": None, "next": "ghost",
         "branches": {"true": "ghost"}},
        {"id": "z", "type": "end", "name": "Z", "parentKey": "a"},
    ])
    result = _run_export(export)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["verdict"] == "FAIL"
    dangling = [f for f in report["failures"] if f["kind"] == "DANGLING"]
    assert len(dangling) == 1, report["failures"]
    assert dangling[0]["node_id"] == "a"
    assert dangling[0]["target"] == "ghost"


def test_every_named_fixture_exists():
    """A missing fixture and a malformed one are not the same thing.

    The validator maps both an absent export and an unparseable one to rc 2 with
    verdict UNVERIFIED, so pointing a case at a path that does not exist would look
    like a passing malformed-input test while proving nothing. This asserts every
    fixture the cases name is actually present.
    """
    missing = [name for name, _code, _verdict, _kind in GRAPH_CASES
               if not (FIXTURES / name).exists()]
    assert not missing, "graph fixture(s) named by the cases are missing: %s" % missing


ADVANCED = ROOT / "fixtures" / "advanced-canvas-guard-first.json"


def _validator():
    spec = importlib.util.spec_from_file_location("validate_graph_ac", VALIDATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _advanced():
    return json.loads(ADVANCED.read_text(encoding="utf-8"))


def _step(export, step_id):
    return next(s for s in export["workflowData"]["templates"] if s["id"] == step_id)


def _graph_cli(tmp_path, export):
    path = tmp_path / "export.json"
    path.write_text(json.dumps(export), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "graph", "--export", str(path)],
        capture_output=True, text=True,
    )
    return result.returncode, json.loads(result.stdout)


def test_advanced_canvas_passes(tmp_path):
    code, report = _graph_cli(tmp_path, _advanced())
    assert (code, report["verdict"], report["format"]) == (0, "PASS", "advanced-canvas")
    assert (report["nodes"], report["edges"], report["branches"]) == (6, 5, 1)


def test_stock_export_is_labelled_stock_and_returned_unchanged():
    export = json.loads((FIXTURES / "linear_ok.json").read_text(encoding="utf-8"))
    module = _validator()
    assert module.normalize_advanced_canvas(export) is module.templates(export)
    result = run_graph("linear_ok.json")
    assert json.loads(result.stdout)["format"] == "stock"


def test_normalize_leaves_input_alone_and_terminals_flag_keeps_leaf_types():
    export = _advanced()
    module = _validator()
    steps = module.normalize_advanced_canvas(export, terminals=False)
    assert export == _advanced()
    assert [s["id"] for s in steps] == ["redacted-%d" % i for i in (2, 3, 5, 6, 7, 9)]
    by_id = {s["id"]: s for s in steps}
    assert by_id["redacted-3"]["branches"] == {"yes": "redacted-5", "no": "redacted-9"}
    assert by_id["redacted-3"]["next"] == ["redacted-5", "redacted-9"]
    assert by_id["redacted-5"]["parentKey"] == by_id["redacted-9"]["parentKey"] == "redacted-3"
    assert by_id["redacted-7"]["type"] == by_id["redacted-9"]["type"] == "remove_from_workflow"


@pytest.mark.parametrize("order", [1, -1])
def test_nested_condition_is_independent_of_step_order(tmp_path, order):
    export = _advanced()
    steps = export["workflowData"]["templates"]
    stop = {"type": "remove_from_workflow", "attributes": {"workflow_id": [export["id"]]}}
    # Turn the ELSE arm's only step into a second condition.
    _step(export, "redacted-9").update(
        type="if_else", nodeType="condition-node", next=["y2", "n2"], attributes={})
    for arm, other, role in (("y2", "n2", "branch-yes"), ("n2", "y2", "branch-no")):
        steps.append({"id": arm, "type": "if_else", "nodeType": role, "parentKey": "redacted-9",
                      "sibling": [other], "next": arm + "-stop"})
        steps.append(dict(stop, id=arm + "-stop", parentKey=arm))
    steps[:] = steps[::order]
    code, report = _graph_cli(tmp_path, export)
    assert (code, report["verdict"], report["branches"]) == (0, "PASS", 2), report["failures"]


def _no_sibling(e):
    del _step(e, "redacted-4")["sibling"]


def _third_carrier(e):
    e["workflowData"]["templates"].append(
        dict(_step(e, "redacted-8"), id="redacted-99"))


def _three_arms(e):
    _third_carrier(e)
    _step(e, "redacted-3")["next"].append("redacted-99")


def _duplicate_id(e):
    e["workflowData"]["templates"].append(dict(_step(e, "redacted-4")))


def _action_posing_as_carrier(e):
    _step(e, "redacted-4")["type"] = "add_contact_tag"


def _empty_arm(e):
    del _step(e, "redacted-8")["next"]


def _carrier_wrong_parent(e):
    _step(e, "redacted-4")["parentKey"] = "redacted-2"


def _carrier_two_successors(e):
    _step(e, "redacted-4")["next"] = ["redacted-5", "redacted-9"]


def _successor_wrong_parent(e):
    _step(e, "redacted-5")["parentKey"] = "redacted-3"


def _condition_wrong_type(e):
    _step(e, "redacted-3")["type"] = "wait"


def _condition_prefilled_branches(e):
    _step(e, "redacted-3")["branches"] = {"a": "ghost", "b": "ghost2"}


@pytest.mark.parametrize("break_it", [
    _carrier_wrong_parent, _carrier_two_successors, _successor_wrong_parent,
    _condition_wrong_type, _condition_prefilled_branches,
    _no_sibling, _third_carrier, _duplicate_id,
    _action_posing_as_carrier,
])
def test_malformed_advanced_canvas_fails(tmp_path, break_it):
    export = _advanced()
    break_it(export)
    code, report = _graph_cli(tmp_path, export)
    assert (code, report["verdict"]) == (1, "FAIL")
    assert [f["kind"] for f in report["failures"]] == ["ADVANCED_CANVAS_MALFORMED"]


def test_removal_from_another_workflow_stays_unterminated(tmp_path):
    export = _advanced()
    _step(export, "redacted-9")["attributes"]["workflow_id"] = ["some-other-workflow"]
    code, report = _graph_cli(tmp_path, export)
    assert code == 1
    assert [(f["kind"], f["node_id"]) for f in report["failures"]] == [
        ("UNTERMINATED", "redacted-9")]


@pytest.mark.parametrize("break_it", [_three_arms, _empty_arm])
def test_unsupported_if_else_shape_says_not_supported_yet(tmp_path, break_it):
    export = _advanced()
    break_it(export)
    code, report = _graph_cli(tmp_path, export)
    assert (code, report["verdict"]) == (1, "FAIL")
    (failure,) = report["failures"]
    assert failure["kind"] == "ADVANCED_CANVAS_UNSUPPORTED"
    assert "not supported yet" in failure["reason"]
