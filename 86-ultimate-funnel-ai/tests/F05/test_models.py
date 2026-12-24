"""F05-A1, F05-A2, F05-A3: model routes, role isolation, the local-only switch and no implicit fallback."""
import ast
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.adapters.models import ModelRoutes  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAvailable  # noqa: E402

S = stand_ins
MODULE = Path(__file__).resolve().parents[2] / "ufa" / "adapters" / "models"
ROLES = ("writer", "reviewer", "checker")


class SpyHost:
    """An F01 host for the model question: records every role asked for and answers from `routes`."""

    def __init__(self, routes):
        self.routes, self.name = dict(routes), "spy"
        self.asked, self.children, self.sent, self.messages = [], [], [], []

    def model_connection(self, role):
        self.asked.append(role)
        route = self.routes.get(role)
        return dict(route) if route else None


def routes_of(host):
    return {role: host.model_connection(role) for role in ROLES}


class TestModelsOnOpenClaw(contract_tests.ModelsContract, unittest.TestCase):
    """F05-A3: the `Models` contract tests, with the F01 OpenClaw host stand-in."""

    def make(self, *, host, local_only):
        return ModelRoutes(host, local_only=local_only)


class TestModelsOnClaudeNine(contract_tests.ModelsContract, unittest.TestCase):
    """F05-A3: the same contract tests, with the F01 claude-nine host stand-in (one router for every role)."""

    def make(self, *, host, local_only):
        return ModelRoutes(host, local_only=local_only)

    def models(self, local_only=False):
        self.host = S.ClaudeNineHostStandIn(".")
        return self.make(host=self.host, local_only=local_only)


class TestTheSameCallOnBothHosts(unittest.TestCase):
    """F05-A3: one call answers through either host, which alone supplies the address and the model."""

    def test_each_host_supplies_the_whole_route(self):
        for host in (S.OpenClawHostStandIn("."), S.ClaudeNineHostStandIn(".")):
            models = ModelRoutes(host)
            for role in ROLES:
                found = models.connection(role)
                self.assertEqual(host.model_connection(role), found, (host.name, role))
                self.assertEqual(role, found["role"])
                records.check_shape("model_connection", found)

    def test_local_only_is_the_same_rule_on_both_hosts(self):
        for host in (S.OpenClawHostStandIn("."), S.ClaudeNineHostStandIn(".")):
            models = ModelRoutes(host, local_only=True)
            self.assertTrue(models.connection("checker")["local"])
            for role in ("writer", "reviewer"):
                with self.assertRaises(NotAvailable, msg=f"{host.name}: {role}"):
                    models.connection(role)
            self.assertEqual(([], []), (host.children, host.sent))

    def test_a_made_up_route_from_the_host_is_returned_as_it_is(self):
        given = {"role": "writer", "address": "http://cfg.invalid:7/v1", "wire_format": "made_up_wire",
                 "key_name": "SOME_KEY_NAME", "model": "made-up-model", "local": False}
        host = SpyHost({"writer": given})
        self.assertEqual(given, ModelRoutes(host).connection("writer"))
        self.assertEqual(["writer"], host.asked)


class TestRoleIsolation(unittest.TestCase):
    """F05-A1: each role gets its own route and nothing else; no route is ever borrowed."""

    def setUp(self):
        self.host = S.OpenClawHostStandIn(".")

    def test_each_role_gets_its_own_route_from_the_host(self):
        models = ModelRoutes(self.host)
        for role in ROLES:
            self.assertEqual(self.host.model_connection(role), models.connection(role), role)
        self.assertNotEqual(models.connection("writer")["model"], models.connection("reviewer")["model"])

    def test_an_unknown_role_is_refused_and_no_other_role_is_tried(self):
        spy = SpyHost(routes_of(self.host))
        with self.assertRaises(NotAvailable) as caught:
            ModelRoutes(spy).connection("no-such-role")
        self.assertEqual(["no-such-role"], spy.asked)
        self.assertIn("no-such-role", str(caught.exception))

    def test_a_host_route_labelled_with_another_role_is_refused(self):
        spy = SpyHost({"writer": {**self.host.model_connection("writer"), "role": "reviewer"}})
        with self.assertRaises(records.ContractError) as caught:
            ModelRoutes(spy).connection("writer")
        self.assertIn("role", str(caught.exception))

    def test_the_model_to_avoid_is_refused_and_never_replaced_by_another_role(self):
        spy = SpyHost(routes_of(self.host))
        models = ModelRoutes(spy)
        reviewer_model = self.host.model_connection("reviewer")["model"]
        writer_model = self.host.model_connection("writer")["model"]
        with self.assertRaises(NotAvailable) as caught:
            models.connection("reviewer", avoid_model=reviewer_model)
        self.assertEqual(["reviewer"], spy.asked, "no other role is asked for a substitute")
        self.assertIn("avoid", str(caught.exception))
        self.assertEqual(reviewer_model, models.connection("reviewer", avoid_model=writer_model)["model"])
        self.assertEqual(writer_model, models.connection("writer", avoid_model=reviewer_model)["model"])


class TestKeyReferences(unittest.TestCase):
    """F05-A1: a connection carries the NAME of the key, never its value."""

    def setUp(self):
        self.host = S.OpenClawHostStandIn(".")

    def test_the_connection_names_the_key_and_has_no_value_field(self):
        models = ModelRoutes(self.host)
        for role in ROLES:
            found = models.connection(role)
            self.assertEqual([], records.shape_problems("model_connection", found), role)
            self.assertEqual({"role", "address", "wire_format", "key_name", "model", "local"}, set(found))
            if found["key_name"] is not None:
                self.assertRegex(found["key_name"], r"^[A-Z][A-Z0-9_]{1,79}$", "key_name is a name")
            self.assertEqual([], [field for field in found if "key" in field.lower() and field != "key_name"])
        self.assertIsNone(models.connection("checker")["key_name"], "a local route may need no key")

    def test_a_host_handing_over_a_key_value_is_refused(self):
        good = self.host.model_connection("writer")
        made_up_key = "sk" + "-" + "a1b2" * 8
        cases = (("a value field", {**good, "api_key": "hidden-name"}),
                 ("a lowercase key_name", {**good, "key_name": "not-a-name"}),
                 ("a key as key_name", {**good, "key_name": "Bearer some-key"}),
                 ("userinfo in the address", {**good, "address": "http://user:secret@model.invalid/v1"}),
                 ("a secret-looking model", {**good, "model": made_up_key}))
        for label, bad in cases:
            with self.assertRaises(records.ContractError, msg=label) as caught:
                ModelRoutes(SpyHost({"writer": bad})).connection("writer")
            self.assertNotIn(made_up_key, str(caught.exception), label)


class TestOutboundCallsAreBlocked(unittest.TestCase):
    """F05-A1: the module sends nothing itself, and local-only refuses every remote route."""

    def spy(self):
        return SpyHost(routes_of(S.OpenClawHostStandIn(".")))

    def test_no_call_reaches_a_child_a_message_the_view_or_a_network(self):
        spy = self.spy()
        models = ModelRoutes(spy)
        models.connection("writer")
        with self.assertRaises(NotAvailable):
            models.connection("no-such-role")
        local = ModelRoutes(spy, local_only=True)
        local.connection("checker")
        with self.assertRaises(NotAvailable):
            local.connection("writer")
        self.assertEqual(([], [], []), (spy.children, spy.sent, spy.messages))

    def test_local_only_blocks_every_remote_route_and_keeps_the_local_one(self):
        spy = self.spy()
        local = ModelRoutes(spy, local_only=True)
        self.assertTrue(local.local_only)
        for role in ("writer", "reviewer"):
            with self.assertRaises(NotAvailable) as caught:
                local.connection(role)
            self.assertIn(role, str(caught.exception))
            self.assertIn("local-only", str(caught.exception))
        self.assertTrue(local.connection("checker")["local"])
        local.local_only = False
        self.assertEqual("writer", local.connection("writer")["role"], "the switch works live")
        local.local_only = True
        with self.assertRaises(NotAvailable):
            local.connection("writer")

    def test_the_engine_file_imports_nothing_that_sends_or_spawns(self):
        allowed = {"__future__", "typing", "ufa"}
        for path in sorted(MODULE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        continue
                    names = [node.module or ""]
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"open", "__import__", "eval", "exec"}, path.name)
                    continue
                else:
                    continue
                for name in names:
                    self.assertIn(name.split(".")[0], allowed, f"{path.name} imports {name}")


class TestNoImplicitFallback(unittest.TestCase):
    """F05-A2: a rate limit or a provider failure never moves a request to another model."""

    def setUp(self):
        self.routes = routes_of(S.OpenClawHostStandIn("."))

    def test_a_missing_route_refuses_and_never_borrows_a_neighbour(self):
        spy = SpyHost(self.routes)
        models = ModelRoutes(spy)
        for role in ("missing-role", "", None):
            spy.asked.clear()
            with self.assertRaises(NotAvailable, msg=repr(role)):
                models.connection(role)
            self.assertEqual([role], spy.asked, repr(role))

    def test_the_one_route_is_asked_for_once_per_call(self):
        spy = SpyHost(self.routes)
        models = ModelRoutes(spy)
        models.connection("writer")
        models.connection("writer")
        self.assertEqual(["writer", "writer"], spy.asked)

    def test_local_only_refuses_a_remote_role_and_never_offers_the_local_model(self):
        spy = SpyHost(self.routes)
        models = ModelRoutes(spy, local_only=True)
        with self.assertRaises(NotAvailable):
            models.connection("writer")
        self.assertEqual(["writer"], spy.asked)
        self.assertEqual(["checker"], [role for role, route in self.routes.items() if route["local"]])

    def test_there_is_no_retry_or_fallback_entry_point(self):
        public = {name for name in vars(ModelRoutes) if not name.startswith("_")}
        self.assertEqual({"connection"}, public, "no other method can send, retry or switch model")


class TestNoRouteIsWrittenInCode(unittest.TestCase):
    """F05-A3: no address, model name, key name or role name is written into the engine module."""

    FORBIDDEN = ("http", "://", "localhost", "127.0.0.1", "0.0.0.0", "openclaw", "9router", "openai",
                 "openai_chat", "MODEL_API_KEY", "ROUTER_API_KEY", "writer-model", "reviewer-model",
                 "small-local-model", "gpt", "claude", "deepseek", "gemini", "llama", "mistral", "qwen",
                 "anthropic", "writer", "reviewer", "checker")

    def test_the_module_names_no_address_no_model_and_no_role(self):
        found = []
        for path in sorted(MODULE.glob("*.py")):
            text = path.read_text(encoding="utf-8").lower()
            found += [f"{path.name}: {word}" for word in self.FORBIDDEN if word in text]
            found += [f"{path.name}: address-like {m.group(0)}"
                      for m in re.finditer(r"[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?/", text)]
        self.assertEqual([], found)


if __name__ == "__main__":
    unittest.main()
