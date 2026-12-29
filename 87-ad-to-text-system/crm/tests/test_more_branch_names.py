"""The no arm of a saved condition keeps the name the builder wrote, even when the yes arm is right."""
import os
import unittest
from unittest.mock import patch

from crm.journal import InstallationBlocked
from crm.tests import test_skill44_native as native


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(native.SKILL44)})
class BranchNameTests(unittest.TestCase):
    def test_a_renamed_no_arm_alone_is_refused(self):
        reader = native.AdvancedCanvasReadbackTests()
        reader.observe(native.real_settings)  # control

        def rename(templates):
            native.real_settings(templates)
            templates[6]["name"] = "Other"

        with self.assertRaisesRegex(InstallationBlocked, "changed native branch carrier"):
            reader.observe(rename)


if __name__ == "__main__":
    unittest.main()
