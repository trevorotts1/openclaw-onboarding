# Learning ledger (D15)

One small JSON-lines ledger for each client, on that client's own machine only:

```
<root>/<client_id>/ledger.jsonl
```

Each line is one finished test's Decision record exactly as F01 freezes it. Nothing is read from
another client's folder; the client id is validated before any path is built.

```python
from learning_ledger import LearningLedger, IDEAS, REQUIREMENTS
ledger = LearningLedger(root)
ledger.add(decision)                       # Refusal when the record has no number verdict
ledger.next_idea("client-a", "opt_in", "cold", not_possible=("proof",))
```

- `next_idea` reads only the number verdict: a line with `number_verdict.winner == "B"` is a win
  for that idea, counted across the client's tests; `"A"` is a loss on that page kind and
  temperature.
- The written order is `B0` to `B8`. With an empty ledger the first idea is `B0` (the second
  angle, the first test of every audience page). An idea already tested on the same page kind and
  temperature is not proposed again there. Candidates with wins for this client come first,
  most wins first; then the written order.
- `not_possible` names ideas (`"B1"`) or unmet requirements (`"proof"` for B8,
  `"paid_picture_approval"` for B2). Those ideas are never proposed. `REQUIREMENTS` lists what
  each idea needs.
- The ledger passes `ufa.core.contracts.contract_tests.LearningLedgerContract`.

Tests: `python3 -m unittest discover -s shared-utils/signature_launch/design/learning/tests -p 'test_*.py' -v`
