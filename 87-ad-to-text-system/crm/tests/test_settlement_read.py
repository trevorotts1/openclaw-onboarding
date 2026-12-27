"""Synthetic transaction snapshots. Never opens a provider connection."""
import unittest
from unittest.mock import Mock

from crm.journal import InstallationBlocked
from crm.settlement_read import read_settlement


class SettlementReadTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"locationId": "local", "goal": "close", "provider": "ghl",
                     "pilot": True, "entryAtMs": 1704067200000,
                     "answers": {"paymentSource": "approved checkout", "successEvent": "sale.confirmed"}}
        self.request = {"contactId": "contact", "orderId": "order1", "transactionId": "txn1"}
        self.mapping = {**self.plan["answers"], "sourceType": "funnel", "sourceId": "site1",
                        "amountScale": 100, "currency": "USD"}
        self.row = {"_id": "txn1", "entityId": "order1", "entityType": "order",
                    "altId": "local", "altType": "location", "contactId": "contact",
                    "entitySource": {"type": "funnel", "id": "site1"},
                    "status": "succeeded", "liveMode": False, "markAsTest": True,
                    "currency": "usd", "amount": 19.99, "amountRefunded": 0,
                    "createdAt": "2024-01-01T00:00:00.002Z",
                    "updatedAt": "2023-12-31T19:00:01-05:00"}
        self.api = Mock(location="local")
        self.api.request.return_value = self.row

    def read(self):
        return read_settlement(self.plan, self.request, self.mapping, api=self.api, now_ms=1704067201000)

    def test_exact_approved_order_get_and_minimal_result(self):
        self.assertEqual(self.read(), {"transactionId": "txn1", "orderId": "order1",
                         "paidMinor": 1999, "refundedMinor": 0, "currency": "USD",
                         "createdMs": 1704067200002, "updatedMs": 1704067201000, "refundOnly": False})
        self.api.request.assert_called_once_with("GET", "/payments/transactions/txn1",
            version="v3", query={"locationId": "local", "altId": "local", "altType": "location"})

    def test_amount_units_partial_and_full_refund(self):
        self.mapping["amountScale"] = 1
        self.row.update(amount=1999, amountRefunded=999)
        result = self.read()
        self.assertEqual((result["paidMinor"], result["refundedMinor"], result["refundOnly"]),
                         (1999, 999, False))
        self.row["status"] = "refunded"
        with self.assertRaises(InstallationBlocked):
            self.read()
        self.row["amountRefunded"] = 1999
        for status in ("refunded", "succeeded"):
            self.row["status"] = status
            self.assertIs(self.read()["refundOnly"], True)

    def test_invalid_mapping_and_lookup_reject_before_get(self):
        for obj, changes in (
                (self.plan, {"goal": "guide", "pilot": 1, "provider": "other", "entryAtMs": True}),
                (self.request, {"transactionId": "bad/id", "orderId": "", "contactId": None}),
                (self.mapping, {"successEvent": "different", "paymentSource": "", "currency": "EUR",
                               "sourceType": None, "sourceId": " ", "amountScale": 10})):
            for k, bad in changes.items():
                with self.subTest(k=k), self.assertRaises(InstallationBlocked):
                    old = obj[k]
                    try:
                        obj[k] = bad
                        self.read()
                    finally:
                        obj[k] = old
        for bad in (None, 0, True, 100.0):
            self.mapping["amountScale"] = bad
            with self.assertRaises(InstallationBlocked):
                self.read()
        self.api.request.assert_not_called()

    def test_reject_unverified_or_conflicting_provider_record(self):
        changes = {"_id": "other", "altId": "wrong", "altType": "agency", "locationId": "wrong",
                   "contactId": "second", "entityType": "subscription", "entityId": "order2",
                   "entitySource": {"type": "funnel", "id": "site2"}, "status": "pending",
                   "amount": 0, "amountRefunded": 20, "currency": None, "liveMode": True,
                   "createdAt": "2023-12-31T23:59:59Z", "updatedAt": "2024-01-01T00:00:02Z"}
        for k, bad in changes.items():
            for value in (bad, None):
                with self.subTest(k=k, value=value), self.assertRaises(InstallationBlocked):
                    self.api.request.return_value = {**self.row, k: value}
                    self.read()
        for k, values in (
            ("status", ["failed", "revoked", "refunded", "unknown"]),
            ("amount", [-1, 0.001, 10**17, True, float("nan"), float("inf"), "19.99"]),
            ("amountRefunded", [-1, False, 0.005, "0"]),
            ("entitySource", [{"type": "other", "id": "site1"}]),
            ("updatedAt", ["2024-01-01T00:00:00Z", "2024-01-01T00:00:01", "2024-02-31T00:00:00Z"]),
        ):
            for bad in values:
                with self.subTest(k=k, value=bad), self.assertRaises(InstallationBlocked):
                    self.api.request.return_value = {**self.row, k: bad}
                    self.read()

    def test_live_order_never_accepts_test_marker(self):
        self.plan["pilot"] = True
        self.row.update(liveMode=True, markAsTest=False)
        with self.assertRaises(InstallationBlocked):
            self.read()
        self.plan["pilot"] = False
        self.assertEqual(self.read()["paidMinor"], 1999)
        for flag in (True, 0, "false", None):
            self.row["markAsTest"] = flag
            with self.assertRaises(InstallationBlocked):
                self.read()
        self.row.update(liveMode=False, markAsTest=False)
        with self.assertRaises(InstallationBlocked):
            self.read()

    def test_uncertain_or_wrong_connection(self):
        self.api.location = "other"
        with self.assertRaises(InstallationBlocked):
            self.read()
        self.api.request.assert_not_called()
        self.api.location = "local"
        self.api.request.side_effect = TimeoutError("private provider detail")
        with self.assertRaises(InstallationBlocked) as exc:
            self.read()
        self.assertNotIn("private", str(exc.exception))
