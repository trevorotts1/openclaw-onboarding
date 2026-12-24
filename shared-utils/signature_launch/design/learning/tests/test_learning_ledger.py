"""The learning ledger (D15 rows A6 to A9) and its F01 contract test.

Every client id, idea and number here is fictional and TEST-ONLY. No test reads a credential,
calls a provider or opens a browser."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
ENGINE = REPO / "86-ultimate-funnel-ai"
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ENGINE))

from ufa.core.contracts import contract_tests, interfaces  # noqa: E402

import learning_ledger as ll  # noqa: E402
from learning_ledger import IDEA_NAMES, IDEAS, REQUIREMENTS, LearningLedger, requirements  # noqa: E402


def decision(idea="B0", page_kind="opt_in", temperature="cold", winner="A", *, client_id="client-a",
             verdict=None, decision_id=None, reason="TEST-ONLY reason beside the numbers."):
    base = contract_tests.example("decision")
    numbers = {**base["number_verdict"], "winner": winner}
    if verdict is None:
        verdict = {"A": "keep_a", "B": "recommend_b", None: "inconclusive"}[winner]
    return {
        **base, "client_id": client_id, "idea": idea, "page_kind": page_kind,
        "visitor_temperature": temperature, "verdict": verdict, "number_verdict": numbers,
        "decision_id": decision_id or f"decision-{client_id}-{idea}-{page_kind}-{temperature}-{winner}",
        "reason": reason,
    }


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "ledgers"
        self.ledger = LearningLedger(self.root)


# F01 contract_tests expects make() on the TestCase itself.
class TestLearningLedgerContract(contract_tests.CONTRACT_TESTS["learning_ledger"], unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "ledgers"

    def make(self):
        return LearningLedger(self.root)


class A6OnlyDecisionsWithNumbersTeach(LedgerCase):
    def test_a6_a_record_with_only_words_is_refused(self):
        words_only = decision(winner="A", verdict="wait", decision_id="decision-words")
        words_only["number_verdict"] = None
        with self.assertRaises(interfaces.Refusal):
            self.ledger.add(words_only)
        # words beside a real schema gap are refused as well
        with self.assertRaises(interfaces.Refusal):
            self.ledger.add({"decision_id": "decision-bare", "reason": "The page feels better."})
        self.assertEqual([], self.ledger.lines("client-a"))
        self.assertFalse(self.ledger.ledger_path("client-a").exists())

    def test_a6_a_decision_with_a_number_verdict_is_stored_as_one_line(self):
        line = decision("B2", "opt_in", "warm", "B", decision_id="decision-1")
        self.assertIsNone(self.ledger.add(line))
        found = self.ledger.lines("client-a")
        self.assertEqual([line], found)
        path = self.ledger.ledger_path("client-a")
        self.assertEqual(1, len(path.read_text(encoding="utf-8").strip().splitlines()))
        # the same line again is kept once; changed content for the same id is a conflict
        self.assertIsNone(self.ledger.add(dict(line)))
        self.assertEqual(1, len(self.ledger.lines("client-a")))
        with self.assertRaises(interfaces.Conflict):
            self.ledger.add({**line, "reason": "A different sentence about the same test."})

    def test_a6_a_refused_add_writes_nothing_and_a_bad_line_stops_a_read(self):
        path = self.ledger.ledger_path("client-a")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"decision_id": "not-a-decision"}\n', encoding="utf-8")
        with self.assertRaises(interfaces.Refusal):
            self.ledger.next_idea("client-a", "opt_in", "cold")


class A7ChoosingTheNextIdea(LedgerCase):
    def test_a7_an_idea_that_lost_is_not_tried_again_on_the_same_kind_and_temperature(self):
        self.ledger.add(decision("B0", "opt_in", "cold", "A"))
        self.assertEqual("B1", self.ledger.next_idea("client-a", "opt_in", "cold"))
        # same idea on another page kind or temperature is still untested there
        self.assertEqual("B0", self.ledger.next_idea("client-a", "sales", "cold"))
        self.assertEqual("B0", self.ledger.next_idea("client-a", "opt_in", "warm"))

    def test_a7_only_the_number_verdict_is_read(self):
        # words say keep A, the number verdict says B won: the number is what counts
        self.ledger.add(decision("B3", "sales", "warm", "B", verdict="keep_a"))
        self.assertEqual("B3", self.ledger.next_idea("client-a", "opt_in", "cold"))
        # words say recommend B, the number verdict says A won: it lost where it ran
        other = LearningLedger(self.root / "second")
        other.add(decision("B0", "opt_in", "cold", "A", verdict="recommend_b"))
        self.assertEqual("B1", other.next_idea("client-a", "opt_in", "cold"))

    def test_a7_the_untested_idea_with_the_most_wins_for_this_client_comes_first(self):
        self.ledger.add(decision("B4", "sales", "cold", "B"))
        self.ledger.add(decision("B6", "sales", "warm", "B"))
        self.ledger.add(decision("B6", "sales", "hot", "B"))
        # none of B4 or B6 ran on opt_in/cold; B6 has two wins, B4 one, the rest none
        self.assertEqual("B6", self.ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertEqual("B6", self.ledger.next_idea("client-a", "opt_in", "warm"))

    def test_a7_an_idea_whose_requirement_is_unmet_is_never_proposed(self):
        for idea in ("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7"):
            self.ledger.add(decision(idea, "opt_in", "cold", "A"))
        self.assertEqual("B8", self.ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertIsNone(self.ledger.next_idea("client-a", "opt_in", "cold", not_possible=("proof",)))
        self.assertIsNone(self.ledger.next_idea("client-a", "opt_in", "cold", not_possible=("B8",)))
        self.assertEqual("B8", self.ledger.next_idea("client-a", "opt_in", "cold", not_possible=("paid_picture_approval",)))

    def test_a7_the_picture_idea_needs_its_recorded_approval(self):
        self.ledger.add(decision("B0", "opt_in", "cold", "A"))
        self.ledger.add(decision("B1", "opt_in", "cold", "A"))
        self.assertEqual("B2", self.ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertEqual("B3", self.ledger.next_idea("client-a", "opt_in", "cold", not_possible=("paid_picture_approval",)))
        self.assertEqual("B3", self.ledger.next_idea("client-a", "opt_in", "cold", not_possible=("B2",)))
        self.assertEqual(("paid_picture_approval",), requirements("B2"))
        self.assertEqual(("proof",), requirements("B8"))
        self.assertEqual(("paid_picture_approval",), REQUIREMENTS["B2"])

    def test_a7_nothing_is_left_when_every_idea_was_tried(self):
        for idea in IDEAS:
            self.ledger.add(decision(idea, "opt_in", "cold", "A"))
        self.assertIsNone(self.ledger.next_idea("client-a", "opt_in", "cold"))
        # another temperature still has its own untested order
        self.assertEqual("B0", self.ledger.next_idea("client-a", "opt_in", "hot"))

    def test_a7_bad_arguments_are_refused(self):
        with self.assertRaises(interfaces.Refusal):
            self.ledger.next_idea("client-a", "poster", "cold")
        with self.assertRaises(interfaces.Refusal):
            self.ledger.next_idea("client-a", "opt_in", "lukewarm")
        with self.assertRaises(interfaces.Refusal):
            self.ledger.next_idea("client-a", "opt_in", "cold", not_possible="proof")
        with self.assertRaises(interfaces.NoClient):
            self.ledger.next_idea("", "opt_in", "cold")


class A8OneClientsLedgerNeverCrosses(LedgerCase):
    def test_a8_the_path_holds_the_client_and_two_clients_never_meet(self):
        self.ledger.add(decision("B0", "opt_in", "cold", "A", client_id="client-a"))
        path_a = self.ledger.ledger_path("client-a")
        self.assertEqual("ledger.jsonl", path_a.name)
        self.assertIn("client-a", path_a.parts)
        self.assertTrue(path_a.is_file())
        self.assertFalse((self.root / "client-b").exists(), "reading client-a never makes or reads client-b")
        self.assertEqual("B0", self.ledger.next_idea("client-b", "opt_in", "cold"))
        self.assertEqual([], self.ledger.lines("client-b"))
        self.ledger.add(decision("B0", "opt_in", "cold", "B", client_id="client-b"))
        path_b = self.ledger.ledger_path("client-b")
        self.assertNotEqual(path_a, path_b)
        self.assertIn("client-b", path_b.parts)
        self.assertEqual("B1", self.ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertEqual("B0", self.ledger.next_idea("client-b", "opt_in", "warm"))
        # a line for another client in one client's file is refused, never read as its own
        path_a.write_text(json.dumps(decision("B2", client_id="client-b")) + "\n", encoding="utf-8")
        with self.assertRaises(interfaces.Refusal):
            self.ledger.lines("client-a")

    def test_a8_a_client_id_cannot_leave_its_own_folder(self):
        self.assertIn("client-a", self.ledger.ledger_path("client-a").parts)
        for bad in ("../client-b", "client-b/..", "a/b", "client b", ".", ".."):
            with self.assertRaises(interfaces.Refusal, msg=bad):
                self.ledger.ledger_path(bad)
        for blank in ("", "   ", None):
            with self.assertRaises(interfaces.NoClient):
                self.ledger.ledger_path(blank)
        with self.assertRaises(interfaces.NoClient):
            self.ledger.add(decision(client_id=""))
        with self.assertRaises(interfaces.Refusal):
            self.ledger.add(decision(client_id="../client-b"))


class A9EmptyLedgerStartsAtTheWrittenOrder(LedgerCase):
    def test_a9_an_empty_ledger_starts_with_b0_the_second_angle(self):
        self.assertEqual("B0", self.ledger.next_idea("client-a", "opt_in", "cold"))
        self.assertEqual("B0", self.ledger.next_idea("client-a", "opt_in", "hot"))
        self.assertEqual("B0", self.ledger.next_idea("client-a", "sales", "cold"))
        self.assertEqual("Second angle", IDEA_NAMES["B0"])
        self.assertEqual(("B0", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8"), IDEAS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
