"""A hand publish is checked against Skill 6's record again after the CRM and the public address are read."""
import os
import unittest
from pathlib import Path

from crm.tests import test_hand_page_publish as hand


class HandPublishRecheckTests(unittest.TestCase):
    def test_a_yes_withdrawn_while_the_editor_is_read_is_not_a_publish(self):
        case = hand.HandPagePublishTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.yes()
        [stored] = Path(os.environ["LAUNCH_APPROVAL_STORE"]).glob("*.json")
        opened = case.page.goto.side_effect

        def goto(url, **options):
            opened(url, **options)
            stored.unlink()  # after the first approval check, before the page is called published

        case.page.goto.side_effect = goto
        from ghl_publish_approval import PublishApprovalError
        with self.assertRaises(PublishApprovalError):
            case.step()
        self.assertNotEqual(case.kept, "observed")


if __name__ == "__main__":
    unittest.main()
