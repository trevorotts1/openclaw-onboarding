"""Offline check: the v3 agent read may omit personality/goal/instructions beside an equal fullPrompt.

Built from the live key set read back Dec 30, 2026 (created campaign assistant):
actions, autoPilotMaxMessages, channels, emailSettings, fullPrompt, id,
knowledgeBaseTriggers, mode, name, sleepEnabled, sleepOnManualMessage,
sleepOnWorkflowMessage, sleepTime, sleepTimeUnit, summary, traceId, workingHours.
isPrimary is added by checked_responder after its dashboard proof, before the compare.
"""
import unittest

from crm.provider import agent_matches

EXPECTED = {
    "name": "ZHC Ad to Text the Skill 87 text walkthrough c7177ce6e3 R18",
    "mode": "off", "channels": ["SMS"], "isPrimary": False,
    "personality": "Warm and friendly",
    "goal": "Answer questions and offer only the approved next step.",
    "instructions": "Offer: the Skill 87 text walkthrough\nObjective: Answer questions",
    "fullPrompt": "Offer: the Skill 87 text walkthrough\nObjective: Answer questions",
    "autoPilotMaxMessages": 6, "sleepOnManualMessage": True,
    "sleepOnWorkflowMessage": True, "knowledgeBaseIds": [],
}

# Exactly the live v3 read-back keys, minus the three omitted fields.
LIVE = {
    "actions": [], "autoPilotMaxMessages": 6, "channels": ["SMS"],
    "emailSettings": {}, "fullPrompt": EXPECTED["fullPrompt"], "id": "agent-one",
    "knowledgeBaseTriggers": [], "mode": "off", "name": EXPECTED["name"],
    "sleepEnabled": False, "sleepOnManualMessage": True, "sleepOnWorkflowMessage": True,
    "sleepTime": 0, "sleepTimeUnit": "minute", "summary": "", "traceId": "trace-one",
    "workingHours": {}, "knowledgeBaseIds": [], "isPrimary": False,
}


class AgentAbsentFields(unittest.TestCase):
    def test_absent_three_with_equal_fullprompt_matches(self):
        self.assertTrue(agent_matches(dict(LIVE), EXPECTED))

    def test_absent_three_with_different_fullprompt_refuses(self):
        live = dict(LIVE, fullPrompt=EXPECTED["fullPrompt"] + " extra")
        self.assertFalse(agent_matches(live, EXPECTED))

    def test_present_three_all_equal_matches(self):
        live = dict(LIVE, personality=EXPECTED["personality"], goal=EXPECTED["goal"],
                    instructions=EXPECTED["instructions"])
        self.assertTrue(agent_matches(live, EXPECTED))

    def test_present_one_differs_refuses(self):
        live = dict(LIVE, personality=EXPECTED["personality"], goal="Sell something else",
                    instructions=EXPECTED["instructions"])
        self.assertFalse(agent_matches(live, EXPECTED))

    def test_present_subset_absent_rest_with_equal_fullprompt_matches(self):
        live = dict(LIVE, personality=EXPECTED["personality"])
        self.assertTrue(agent_matches(live, EXPECTED))

    def test_is_primary_absent_refuses(self):
        live = {k: v for k, v in LIVE.items() if k != "isPrimary"}
        self.assertFalse(agent_matches(live, EXPECTED))

    def test_is_primary_true_refuses(self):
        self.assertFalse(agent_matches(dict(LIVE, isPrimary=True), EXPECTED))

    def test_mode_differs_refuses(self):
        self.assertFalse(agent_matches(dict(LIVE, mode="auto-pilot"), EXPECTED))


if __name__ == "__main__":
    unittest.main()
