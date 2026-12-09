#!/usr/bin/env python3
"""WS25-b proof: list every ORDER-*.md that has no matching DECISIONS.md entry.

Usage:
  python3 -I order-entry-proof.py <orders-dir> <DECISIONS.md>

An order file counts as "written down" when DECISIONS.md names its exact
filename in an "Order file:" / "Order files:" / "Record:" line.  Matching on
the filename, not a substring of the topic, is the point: the audit's defect was
orders that exist as files while the decisions file never mentions them.
Read-only. Exits 0 always; the count is the verdict.
"""
import os
import re
import sys

orders_dir = sys.argv[1] if len(sys.argv) > 1 else "."
decisions = sys.argv[2] if len(sys.argv) > 2 else "DECISIONS.md"

text = open(decisions, encoding="utf-8", errors="replace").read()
# Only the recorded-file lines count, never a bare mention.
recorded = set(re.findall(r"^\s*(?:Order files?|Record):\s*(.+)$", text, re.M))
cited = set()
for line in recorded:
    for tok in re.findall(r"[A-Za-z0-9._-]+\.md", line):
        cited.add(tok)

files = sorted(f for f in os.listdir(orders_dir)
               if f.startswith("ORDER-") and f.endswith(".md"))
missing = [f for f in files if f not in cited]

acks = [f for f in files if f.endswith("-ACK-20261207.md")]
orders = [f for f in files if f not in acks]

print(f"orders_dir={orders_dir}")
print(f"decisions={decisions} entries={len(re.findall(r'^## D', text, re.M))}")
print(f"order_files={len(files)} (orders={len(orders)} acknowledgments={len(acks)})")
print(f"with_entry={len(files) - len(missing)} no_entry={len(missing)}"
      f"  (orders no_entry={len([f for f in missing if f in orders])}"
      f" acknowledgments no_entry={len([f for f in missing if f in acks])})")
for f in missing:
    kind = "ACK" if f in acks else "ORDER"
    print(f"  NO ENTRY  {kind}  {f}")
