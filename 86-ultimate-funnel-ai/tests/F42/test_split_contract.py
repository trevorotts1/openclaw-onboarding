"""F42: the real split module passes the frozen Module contract its stand-in passes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_fixtures as fx  # noqa: E402
from ufa.core.contracts import contract_tests  # noqa: E402
from ufa.experiments.native_split.split import Split  # noqa: E402

SPLIT_RUN = {"experiment_id": fx.EXPERIMENT, "page_key": "solo",
             "page_ids": {"A": "page-1", "B": "page-2"}, "allocation": "even",
             "control_traffic": 50, "variant_traffic": 50,
             "route": {"destination_id": "destination-1", "page_key": "solo"},
             "started_at": fx.AT, "source": "convert_and_flow"}


class TestSplitContract(contract_tests.CONTRACT_TESTS["split"], unittest.TestCase):
    """ModuleContract for split.start, split.read_numbers and split.finish."""

    def make(self, world):
        with_b = fx.destination()
        for page in with_b["pages"]:
            for version in page["versions"]:
                if version["version"] == "B":
                    version["page_id"] = "page-2"
        parts = fx.build(state="collecting", world=world, capture=fx.CAPTURE,
                         split_run=fx.copy.deepcopy(SPLIT_RUN) if world == "works" else None,
                         destination_overrides=with_b if world != "works" else None)
        return Split(parts.store, parts.host, parts.now, authority=parts.authority, access=parts.access,
                     skill06=parts.skill06, chooser=parts.chooser)


if __name__ == "__main__":
    unittest.main()
