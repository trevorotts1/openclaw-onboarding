#!/usr/bin/env python3
"""KIE prompt rule 12 (owner order 2026-10-05): one shared Python enforcer, no separate band anywhere.

Two halves:
  * the enforcer itself (shared-utils/kie_prompt_enforcer.py, a thin surface over the ONE
    canonical policy shared-utils/prompt_policy.py): 79 percent rejected naming the chars to
    ADD, 80 to below 95 percent PASSES with a warn-and-expand naming the chars to ADD, 101
    percent rejected naming the chars to CUT, verbatim fields exempt from the floor, an
    UNKNOWN limit REFUSES a pass, the 3-try rewrite loop and its escalation, fail closed
    without the adapter. It runs the REAL Skill 74 adapter against its registry snapshot
    (empty HOME, no key).
  * the declared gate list (shared-utils/kie_prompt_gates.json), checked structurally (ast and json walks, no text
    search): (a) no declared gate holds a numeric character band under any name (a len(...) compared with a literal,
    a band-named integer constant, a min/max/floor/ceiling key with a number); (b) a gate that imports the enforcer
    must CALL it; (c) a discovery walk over every skill's scripts fails on an undeclared module that compares a
    prompt length with a literal or defines a prompt-length constant. Each rule is proven by mutation on a temp copy.

Run:  python3 tests/unit/kie-prompt-enforcer-and-gates.test.py   (or pytest)
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "shared-utils"))
os.environ["HOME"] = tempfile.mkdtemp()  # hermetic: no key, no cache
os.environ.pop("KIE_API_KEY", None)
os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)

import kie_prompt_enforcer as K  # noqa: E402

M = "gpt-image-2-6/sunburst-text-to-image"  # maxLength 20,000 in the registry snapshot (owner ruling 2026-11-08)
MAX = 20000


class TestEnforcer(unittest.TestCase):
    def test_79_percent_rejected_with_chars_to_add(self):
        v = K.check(M, "x" * (MAX * 79 // 100))
        self.assertFalse(v["ok"])
        self.assertEqual(v["status"], "BELOW_FLOOR")
        self.assertEqual(v["add"], 3200)  # to the 95 percent target above the 80 percent floor
        self.assertIn("ADD at least 3200", v["message"])

    def test_owner_rule_12_80_to_95_percent_warns_and_expands(self):
        # Owner order 2026-10-05 (kie-common-rules.md section 12): below 80 percent rejects;
        # 80 to below 95 percent PASSES with the characters to add; 95 to 100 percent passes.
        v = K.check(M, "x" * 16000)  # 80 percent
        self.assertTrue(v["ok"])
        self.assertEqual(v["status"], "BELOW_TARGET")
        v = K.check(M, "x" * 18800)  # 94 percent
        self.assertTrue(v["ok"])
        self.assertEqual(v["status"], "BELOW_TARGET")
        self.assertEqual(K.check(M, "x" * 19200)["status"], "PASS")  # 96 percent
        self.assertEqual(K.check(M, "x" * 19000)["status"], "PASS")
        self.assertEqual(K.check(M, "x" * 20000)["status"], "PASS")

    def test_101_percent_rejected_with_chars_to_cut(self):
        v = K.check(M, "x" * (MAX * 101 // 100))
        self.assertFalse(v["ok"])
        self.assertEqual(v["status"], "ABOVE_MAX")
        expect_cut = (MAX * 101 // 100) - MAX
        self.assertEqual(v["cut"], expect_cut)
        self.assertIn("CUT exactly %d" % expect_cut, v["message"])

    def test_verbatim_is_exempt_from_the_floor_but_keeps_the_ceiling(self):
        self.assertTrue(K.check(M, "a short spoken script", "verbatim")["ok"])
        self.assertFalse(K.check(M, "x" * (MAX + 1), "verbatim")["ok"])

    def test_unknown_limit_has_no_floor_and_cannot_pass(self):
        v = K.check("no-such-kie-model-xyz", "tiny")
        self.assertFalse(v["ok"], v)  # an UNKNOWN maximum never silently PASSES
        self.assertEqual(v["status"], "UNKNOWN_MAX")

    def test_require_and_problems(self):
        with self.assertRaises(K.PromptBudgetError):
            K.require(M, "x" * 100)
        self.assertEqual(K.problems(M, "x" * MAX), [])
        self.assertEqual(len(K.problems(M, "x" * 100)), 1)

    def test_rewrite_loop_succeeds_within_three_tries(self):
        calls = []

        def rewriter(text, verdict):
            calls.append(verdict["add"])
            return text + "y" * verdict["add"]  # uses the exact add count it was given

        text, v = K.rewrite_to_band(M, "x" * 100, rewriter)
        self.assertTrue(v["ok"])
        self.assertEqual(len(calls), 1)  # the exact count lands in band at once

    def test_rewrite_loop_escalates_after_three_failed_tries(self):
        calls = []

        def useless(text, verdict):
            calls.append(1)
            return text

        with self.assertRaises(K.PromptBudgetEscalation):
            K.rewrite_to_band(M, "x" * 100, useless)
        self.assertEqual(len(calls), 3)

    def test_fails_closed_without_the_adapter_and_uses_a_policy_owner_limit_when_given(self):
        old = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        try:
            self.assertEqual(K.check(M, "x" * MAX)["status"], "ADAPTER_UNAVAILABLE")
            self.assertFalse(K.check(M, "x" * MAX)["ok"])
            self.assertTrue(K.check(M, "x" * MAX, fallback_max=MAX)["ok"])
            self.assertFalse(K.check(M, "x" * 100, fallback_max=MAX)["ok"])
        finally:
            if old is None:
                os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
            else:
                os.environ["KIE_LIVE_ADAPTER_PATH"] = old

    def test_the_adapter_is_asked_once_per_model_per_process(self):
        # a render fan-out checks every slide: one adapter call for the model, then local verdicts from its numbers
        d = tempfile.mkdtemp()
        counter, stub = os.path.join(d, "n"), os.path.join(d, "stub.py")
        with open(stub, "w") as f:
            f.write("import json, sys\nopen(%r, 'a').write('x')\nsys.stdin.read()\n"
                    "print(json.dumps({'state': 'validated', 'warnings': [], 'data': {'status': 'OK', 'max': 20000, "
                    "'floor': 16000, 'target_min': 19000, 'limit_source': 'stub'}}))\n" % counter)
        old = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = stub
        try:
            K.clear_cache()
            self.assertTrue(K.check("m", "x" * 19000)["ok"])
            low, high = K.check("m", "y" * 15000), K.check("m", "z" * 20200)
            self.assertEqual((low["status"], low["add"]), ("BELOW_FLOOR", 4000))
            self.assertEqual((high["status"], high["cut"]), ("ABOVE_MAX", 200))
            self.assertEqual(os.path.getsize(counter), 1)
        finally:
            K.clear_cache()
            if old is None:
                os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
            else:
                os.environ["KIE_LIVE_ADAPTER_PATH"] = old

    def test_local_verdicts_equal_the_adapters_own_check(self):
        K.clear_cache()
        for n in (100, 15999, 16000, 18999, 19000, 20000, 20001, 21000):
            first = K.check(M, "x" * n)      # the first call is the adapter's own --check
            K.clear_cache()
            K.check(M, "x" * MAX)            # prime the numbers
            local = K.check(M, "x" * n)       # judged locally from the adapter's numbers
            for key in ("ok", "status", "chars", "max", "floor", "target_min", "add", "cut", "message"):
                self.assertEqual(first[key], local[key], (n, key))
            K.clear_cache()

    def test_budget_math_matches_the_adapter(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "kie_live_adapter", REPO / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py")
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        for m in (500, 3000, 3072, 5000, 7000, 20000, 30000, 12345):
            self.assertEqual(K.budget(m), adapter.budget(m), m)


# ---------------------------------------------------------------------------------------------------------------
# Structural scanners (pure functions over source text, so a test can feed them a mutated copy).
# ---------------------------------------------------------------------------------------------------------------
import re  # noqa: E402

BAND_NAME = re.compile(r"(?i)(prompt|char|floor|ceil\w*|band|limit|cap|min|max|length)")
BAND_KEYS = {"min", "max", "floor", "ceiling", "min_chars", "max_chars", "maxlength", "max_length"}
PROMPT_CONST = re.compile(r"(?i)((?<!tele)prompt[_a-z0-9]*(min|max|floor|ceil|limit|cap|len|char)|house_(min|max))")
GENERIC_BAND = re.compile(r"(?i)(min|max|floor|ceil\\w*|cap|limit|chars?)")
HISTORIC_BANDS = {5000, 9000, 16000, 18000, 19000, 20000, 25000}  # the numbers earlier gates hard-coded
SKIP_DIRS = {".git", "node_modules", "__pycache__", "examples", "evidence", "tests", "test", "test-fixtures",
             "render-proof", "QUALITY-CONTROL", "backups"}


def _is_int(node, lo):
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool) \
        and node.value >= lo


def _has_int(node, lo):
    return any(_is_int(n, lo) for n in ast.walk(node))


def _assigned(node):
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)], node.value
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return [node.target.id], node.value
    return [], None


def band_findings(src, name_re=BAND_NAME):
    """Every place a module keeps a numeric character band, as (lineno, key). Any scope. A key is the constant name,
    the dict key, or 'len-vs-literal:<expression>'."""
    tree, out = ast.parse(src), []
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            ops = [n.left] + list(n.comparators)
            if any(isinstance(o, ast.Call) and isinstance(o.func, ast.Name) and o.func.id == "len" for o in ops) \
                    and any(_is_int(o, 500) for o in ops):
                out.append((n.lineno, "len-vs-literal:" + ast.unparse(n)))
        names, value = _assigned(n)
        for nm in names:
            if name_re.search(nm) and _has_int(value, 1000):
                out.append((n.lineno, nm))
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value.lower() in BAND_KEYS \
                        and _is_int(v, 1000):
                    out.append((n.lineno, k.value))
        if isinstance(n, ast.keyword) and n.arg and n.arg.lower() in BAND_KEYS and _is_int(n.value, 1000):
            out.append((n.value.lineno, "kw:" + n.arg))
    return out


# --- data-flow scan: a length compared with a number, whatever the number is called -----------------------------
PROMPTISH = re.compile(r"(?i)(?<!negative_)(?<!negative )prompt")  # a negative prompt is its own vendor-capped field


def _bigints(node,lo):
    return [n.value for n in ast.walk(node) if isinstance(n,ast.Constant) and isinstance(n.value,int) and not isinstance(n.value,bool) and n.value>=lo]
def _target_names(t):
    if isinstance(t,ast.Name): yield t.id
    elif isinstance(t,ast.Attribute): yield t.attr
    elif isinstance(t,(ast.Tuple,ast.List)):
        for e in t.elts: yield from _target_names(e)
def _assignments(tree):
    for n in ast.walk(tree):
        if isinstance(n,ast.Assign):
            names=[x for t in n.targets for x in _target_names(t)]; yield names,n.value
        elif isinstance(n,ast.AnnAssign) and n.value is not None:
            yield list(_target_names(n.target)),n.value
        elif isinstance(n,ast.NamedExpr):
            yield list(_target_names(n.target)),n.value
def _refs(node):
    """names and attribute names an expression refers to"""
    out=set()
    for n in ast.walk(node):
        if isinstance(n,ast.Name): out.add(n.id)
        elif isinstance(n,ast.Attribute): out.add(n.attr)
    return out
def _lenleaf(call, prompt_only):
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "len" and call.args):
        return False
    return (not prompt_only) or bool(PROMPTISH.search(ast.unparse(call.args[0])))


_PASS_THROUGH = {"int", "float", "abs", "round", "min", "max"}


def _len_value(node, prompt_only, lenvars):
    """True when the expression IS a length, or arithmetic over one: len(x), a variable holding one, a sum or
    difference with them, int()/min()/max() wrappers. Anything else (a function call, a lookup) is not a length."""
    if _lenleaf(node, prompt_only):
        return True
    if isinstance(node, ast.Name):
        return node.id in lenvars
    if isinstance(node, ast.Attribute):
        return node.attr in lenvars
    if isinstance(node, ast.BinOp):
        return _len_value(node.left, prompt_only, lenvars) or _len_value(node.right, prompt_only, lenvars)
    if isinstance(node, ast.UnaryOp):
        return _len_value(node.operand, prompt_only, lenvars)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _PASS_THROUGH:
        return any(_len_value(a, prompt_only, lenvars) for a in node.args)
    return False


def length_compares(src, lit_min, prompt_only):
    """Compare nodes where a (prompt) length, directly or through assigned variables, is checked against an integer
    literal >= lit_min, or against a name/attribute/subscript whose value holds such an integer (any name)."""
    tree=ast.parse(src)
    big={}   # name -> literal found in its assigned value
    lenvars=set()
    changed=True
    assigns=list(_assignments(tree))
    for names,val in assigns:
        b=_bigints(val,lit_min)
        if b:
            for nm in names: big[nm]=b[0]
    # propagate len-ness through simple intermediate variables (to a fixpoint)
    while changed:
        changed=False
        for names,val in assigns:
            if _len_value(val, prompt_only, lenvars):
                for nm in names:
                    if nm not in lenvars: lenvars.add(nm); changed=True
    out=[]
    for n in ast.walk(tree):
        if not isinstance(n,ast.Compare): continue
        ops=[n.left]+list(n.comparators)
        lenish=[o for o in ops if _len_value(o, prompt_only, lenvars)]
        if not lenish: continue
        for o in ops:
            if o in lenish: continue
            if _bigints(o,lit_min) or (_refs(o)&set(big)):
                out.append((n.lineno,ast.unparse(n)[:90])); break
    return out


def calls_attr(src, aliases, attrs):
    """True when the module calls <alias>.<attr>(...) for one of the attrs (an AST call, not a mention)."""
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in attrs \
                and ast.unparse(n.func.value) in aliases:
            return True
    return False


def imports_enforcer(src):
    return any((isinstance(n, ast.Import) and any(a.name == "kie_prompt_enforcer" for a in n.names))
               or (isinstance(n, ast.ImportFrom) and n.module == "kie_prompt_enforcer")
               or (isinstance(n, ast.Constant) and n.value == "kie_prompt_enforcer.py")
               for n in ast.walk(ast.parse(src)))


def imports_policy(src):
    return any((isinstance(n, ast.Import) and any(a.name == "prompt_policy" for a in n.names))
               or (isinstance(n, ast.ImportFrom) and n.module == "prompt_policy")
               or (isinstance(n, ast.Constant) and n.value == "prompt_policy.py")
               for n in ast.walk(ast.parse(src)))


def undeclared_prompt_length_checks(src):
    """Discovery: a prompt length compared with a literal, or a prompt-length constant (any scope)."""
    tree, out = ast.parse(src), []
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            ops = [n.left] + list(n.comparators)
            lens = [o for o in ops if isinstance(o, ast.Call) and isinstance(o.func, ast.Name) and o.func.id == "len"
                    and o.args and re.search(r"(?i)(?<!tele)prompt", ast.unparse(o.args[0]))]
            if lens and any(_is_int(o, 500) for o in ops):
                out.append((n.lineno, "len(prompt) vs literal: " + ast.unparse(n)))
        names, value = _assigned(n)
        for nm in names:
            if PROMPT_CONST.search(nm) and _has_int(value, 1000):
                out.append((n.lineno, "prompt-length constant: " + nm))
            elif GENERIC_BAND.search(nm) and any(isinstance(x, ast.Constant) and x.value in HISTORIC_BANDS
                                                 and not isinstance(x.value, bool) for x in ast.walk(value)):
                out.append((n.lineno, "band-named constant holding a previously hard-coded prompt band: " + nm))
    return out


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


DECL = json.loads((REPO / "shared-utils" / "kie_prompt_gates.json").read_text(encoding="utf-8"))
ALIASES = set(DECL["enforcer_aliases"])
ENF_CALLS = set(DECL["enforcer_calls"])


def _read(rel, root=REPO):
    return (root / rel).read_text(encoding="utf-8")


def gate_violations(root=REPO, decl=DECL):
    """Everything wrong with the declared gates under `root` (a repo checkout or a mutated temp copy)."""
    bad, allowed = [], decl.get("allowed_numeric", {})
    banned = set(decl["forbidden_module_constants"])
    direct = list(decl["gate_modules"])
    delegating = decl["delegating_gate_modules"]
    adapter = decl["adapter_direct_gate_modules"]
    policy_direct = decl.get("policy_gate_modules") or []
    policy_calls = set(decl.get("policy_calls") or [])
    for rel in direct + [d["path"] for d in delegating] + [d["path"] for d in adapter] + policy_direct:
        src = _read(rel, root)
        ok_names = set(allowed.get(rel, []))
        for line, key in band_findings(src):
            if key not in ok_names:
                bad.append(f"{rel}:{line}: a numeric character band under the name {key!r}")
        for line, expr in length_compares(src, 1000, False):
            if "len-compare:" + expr not in ok_names:
                bad.append(f"{rel}:{line}: a length is compared with an integer of 1,000 or more (any name, through "
                           f"variables): {expr}")
        tree = ast.parse(src)
        top = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        if top & banned:
            bad.append(f"{rel}: reintroduced a banned band constant {sorted(top & banned)}")
    for rel in direct:
        src = _read(rel, root)
        if not imports_enforcer(src):
            bad.append(f"{rel}: does not import shared-utils/kie_prompt_enforcer.py")
        elif not calls_attr(src, ALIASES, ENF_CALLS):
            bad.append(f"{rel}: imports the enforcer but never calls it")
    for rel in policy_direct:
        src = _read(rel, root)
        if not imports_policy(src):
            bad.append(f"{rel}: does not import shared-utils/prompt_policy.py")
        elif not calls_attr(src, {"POLICY", "prompt_policy"}, policy_calls):
            bad.append(f"{rel}: imports the canonical policy but never calls it")
    for d in delegating:
        if not calls_attr(_read(d["path"], root), {d["via"]}, set(d["calls"])):
            bad.append(f"{d['path']}: never calls {d['via']}.{'/'.join(d['calls'])}")
    for d in adapter:
        if not calls_attr(_read(d["path"], root), {"adapter", "self._adapter()"} | {"a"}, set(d["calls"])) \
                and not calls_attr(_read(d["path"], root), set(ast.unparse(n.func.value) for n in ast.walk(ast.parse(_read(d["path"], root)))
                                                               if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                                                               and n.func.attr in d["calls"]), set(d["calls"])):
            bad.append(f"{d['path']}: never calls the Skill 74 prompt-budget check")
    for d in decl["data_files"]:
        data = json.loads(_read(d["path"], root))
        if "forbidden_keys" in d and set(_keys(data)) & set(d["forbidden_keys"]):
            bad.append(f"{d['path']}: reintroduced a hard-coded length key {sorted(set(_keys(data)) & set(d['forbidden_keys']))}")
        for band, keys in d.get("forbidden_keys_in", {}).items():
            node = data.get("bands", data).get(band, {})
            if set(node) & set(keys):
                bad.append(f"{d['path']}: band {band} reintroduced {sorted(set(node) & set(keys))}")
    return bad


def discovery_violations(root=REPO, decl=DECL):
    declared = set(decl["gate_modules"]) | {d["path"] for d in decl["delegating_gate_modules"]} | \
        {d["path"] for d in decl["adapter_direct_gate_modules"]} | {e["path"] for e in decl["exemptions"]} | \
        set(decl.get("policy_gate_modules") or [])
    declared.add(decl["enforcer"])
    declared |= set(decl.get("enforcer_copies", []))
    bad = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            if not fn.endswith(".py") or fn.startswith("test_") or fn.endswith("_test.py"):
                continue
            # F-09: an SOP-moved file keeps ONE real copy at its old path; the
            # department-group home holds a relative symlink alias to it. The
            # alias has no bytes of its own and its target is walked (and
            # judged) at its own path, so skip the alias -- never follow it,
            # or the real file would be reported twice under two names.
            if os.path.islink(os.path.join(base, fn)):
                continue
            rel = os.path.relpath(os.path.join(base, fn), root)
            if rel in declared:
                continue
            try:
                text = (Path(base) / fn).read_text(encoding="utf-8")
                found = undeclared_prompt_length_checks(text) + [
                    (ln, "prompt length compared with a number (through variables): " + ex)
                    for ln, ex in length_compares(text, 500, True)]
            except (SyntaxError, UnicodeDecodeError):
                continue
            for line, what in found:
                bad.append(f"{rel}:{line}: {what} (declare the module in shared-utils/kie_prompt_gates.json "
                           "and route it through the enforcer)")
    return bad


class TestDeclaredGates(unittest.TestCase):
    def test_the_declared_list_is_not_empty_and_every_file_exists(self):
        self.assertGreaterEqual(len(DECL["gate_modules"]), 15)
        paths = DECL["gate_modules"] + [d["path"] for d in DECL["delegating_gate_modules"]] + \
            [d["path"] for d in DECL["adapter_direct_gate_modules"]] + [d["path"] for d in DECL["data_files"]] + \
            [e["path"] for e in DECL["exemptions"]]
        for rel in paths:
            self.assertTrue((REPO / rel).is_file(), f"declared file missing: {rel}")

    def test_declared_gates_are_clean(self):
        self.assertEqual(gate_violations(), [])

    def test_no_undeclared_gate_compares_a_prompt_length_with_a_literal(self):
        self.assertEqual(discovery_violations(), [])

    def test_the_enforcer_is_not_itself_listed_as_a_consumer_of_a_band(self):
        self.assertNotIn(DECL["enforcer"], DECL["gate_modules"])


class TestMutationProofs(unittest.TestCase):
    """Each guard rule is proven to fail on a mutated temp copy of a real gate (the live tree is never touched)."""

    def _mutated(self, rel, transform, extra_files=()):
        root = Path(tempfile.mkdtemp())
        for r in [rel, *extra_files]:
            dest = root / r
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(_read(r), encoding="utf-8")
        if transform:
            (root / rel).write_text(transform(_read(rel)), encoding="utf-8")
        return root

    def _only(self, rel):
        one = dict(DECL, gate_modules=[rel], delegating_gate_modules=[], adapter_direct_gate_modules=[],
                   data_files=[], policy_gate_modules=[])
        return one

    def test_a_band_reintroduced_under_a_new_name_is_caught(self):
        rel = "66-kie-image/scripts/validate_prompt.py"
        root = self._mutated(rel, lambda s: s + "\nMY_BAND_LO = 9000\nlimits = {'max': 19000}\n")
        bad = gate_violations(root, self._only(rel))
        self.assertTrue(any("MY_BAND_LO" in b for b in bad), bad)
        self.assertTrue(any("'max'" in b for b in bad), bad)

    def test_a_len_prompt_comparison_against_a_literal_is_caught(self):
        rel = "67-kie-video/scripts/validate_prompt.py"
        root = self._mutated(rel, lambda s: s + "\ndef _mine(prompt):\n    return len(prompt) < 5000\n")
        bad = gate_violations(root, self._only(rel))
        self.assertTrue(any("len-vs-literal" in b for b in bad), bad)

    def test_an_import_without_a_call_is_caught(self):
        rel = "67-kie-video/scripts/validate_prompt.py"
        root = self._mutated(rel, lambda s: re.sub(r"KPE\.(check|problems|require|budget_for|rewrite_to_band|check_count)\(",
                                                   "(lambda *a, **k: {'ok': True, 'warnings': [], 'message': ''})(", s))
        bad = gate_violations(root, self._only(rel))
        self.assertTrue(any("never calls it" in b for b in bad), bad)

    def test_a_gate_that_stops_importing_the_enforcer_is_caught(self):
        rel = "66-kie-image/scripts/validate_prompt.py"
        root = self._mutated(rel, lambda s: s.replace("kie_prompt_enforcer", "other_module"))
        bad = gate_violations(root, self._only(rel))
        self.assertTrue(any("does not import" in b for b in bad), bad)

    def test_a_policy_import_without_a_call_is_caught(self):
        rel = "71-blackceo-signature-page/scripts/validate_prompt.py"
        root = self._mutated(rel, lambda s: re.sub(r"POLICY\.(freeze|band_numbers)\(",
                                                   "(lambda *a, **k: {})( ", s))
        one = dict(self._only(rel), gate_modules=[], policy_gate_modules=[rel])
        bad = gate_violations(root, one)
        self.assertTrue(any("canonical policy but never calls it" in b for b in bad), bad)

    def test_a_band_key_in_a_data_file_is_caught(self):
        rel = "23-ai-workforce-blueprint/templates/role-library/graphics/connection-manifest.json"
        root = self._mutated(rel, lambda s: s.replace('"prompt_budget"', '"floor": 5000, "prompt_budget"', 1))
        one = dict(self._only("66-kie-image/scripts/validate_prompt.py"), gate_modules=[],
                   data_files=[d for d in DECL["data_files"] if d["path"] == rel])
        self.assertTrue(any("hard-coded length key" in b for b in gate_violations(root, one)))

    def test_keyword_free_names_and_variables_are_caught_in_a_declared_gate(self):
        rel = "66-kie-image/scripts/validate_prompt.py"
        for label, extra in (
                ("THRESH_ALPHA", "\nTHRESH_ALPHA = 9000\ndef _m1(prompt):\n    return len(prompt) < THRESH_ALPHA\n"),
                ("local lo", "\ndef _m2(prompt):\n    lo = 15000\n    n = len(prompt)\n    return n < lo\n"),
                ("WINDOW tuple", "\nWINDOW = (9000, 19000)\ndef _m3(prompt):\n    return WINDOW[0] <= len(prompt) <= WINDOW[1]\n"),
                ("IMG_LO class constant", "\nclass _G:\n    IMG_LO = 19000\n    def ok(self, prompt):\n        return len(prompt) >= self.IMG_LO\n"),
                ("dict of numbers", "\nSPAN = {'lo': 9000, 'hi': 19000}\ndef _m4(prompt):\n    return SPAN['lo'] <= len(prompt) <= SPAN['hi']\n")):
            root = self._mutated(rel, lambda s, e=extra: s + e)
            bad = gate_violations(root, self._only(rel))
            self.assertTrue(any("a length is compared with an integer of 1,000 or more" in b for b in bad), (label, bad))

    def test_the_unmutated_declared_gates_have_no_such_comparison(self):
        self.assertEqual(gate_violations(), [])

    def test_a_length_compared_through_a_variable_is_found_in_an_undeclared_module(self):
        root = Path(tempfile.mkdtemp())
        (root / "98-other" / "scripts").mkdir(parents=True)
        (root / "98-other" / "scripts" / "check.py").write_text(
            "IMG_LO = 19000\ndef a(image_prompt):\n    n = len(image_prompt)\n    return n < 4000\n"
            "def b(image_prompt):\n    size = len(image_prompt.strip())\n    return size >= IMG_LO\n", encoding="utf-8")
        bad = discovery_violations(root, DECL)
        self.assertEqual(len([b for b in bad if "through variables" in b]), 2, bad)

    def test_an_undeclared_gate_with_a_prompt_band_is_found_by_discovery(self):
        root = Path(tempfile.mkdtemp())
        (root / "99-new-skill" / "scripts").mkdir(parents=True)
        (root / "99-new-skill" / "scripts" / "check_prompt.py").write_text(
            "def ok(prompt):\n    return 5000 <= len(prompt) <= 19000\n\nPROMPT_MIN_CHARS = 5000\n", encoding="utf-8")
        bad = discovery_violations(root, DECL)
        self.assertTrue(any("len(prompt) vs literal" in b for b in bad), bad)
        self.assertTrue(any("PROMPT_MIN_CHARS" in b for b in bad), bad)


if __name__ == "__main__":
    unittest.main()
