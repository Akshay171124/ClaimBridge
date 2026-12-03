import unittest
from datetime import date

from _support import sample
from claimbridge.assistant import DenialAssistant, PhiGuard, PhiLeak, build_prompt
from claimbridge.recon import reconcile
from claimbridge.security import AuditLog, Pseudonymizer, User
from claimbridge.worklist import WorkQueue
from claimbridge.x12 import parse_835, parse_837p, parse_interchange


class RecordingClient:
    def __init__(self):
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return "ok"


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.claims = parse_837p(parse_interchange(sample("837p_sample.x12")).transactions("837")[0])
        remit = parse_835(parse_interchange(sample("835_sample.x12")).transactions("835")[0])
        queue = WorkQueue(AuditLog(), Pseudonymizer(b"k" * 32))
        items = queue.build(User("a1", "admin"), reconcile(self.claims, [remit], date(2026, 12, 3)))
        self.denial = next(i for i in items if i.kind == "DENIED")
        self.claim = next(c for c in self.claims if c.patient_control_number == "PCN1002")

    def test_prompt_uses_codes_not_identity(self):
        prompt = build_prompt(self.denial)
        self.assertIn("CO-197", prompt)
        self.assertIn("M62", prompt)
        self.assertIn("72148", prompt)
        PhiGuard().check(prompt, self.claim)  # must not raise

    def test_guard_blocks_prompt_with_phi(self):
        client = RecordingClient()
        assistant = DenialAssistant(client=client)
        self.denial.payer = "ACME HEALTH PLAN re: DOE JANE"
        with self.assertRaises(PhiLeak):
            assistant.explain(self.denial, self.claim)
        self.assertEqual(client.prompts, [])

    def test_guard_matches_whole_tokens_only(self):
        self.claim.patient.last_name = "LEE"
        PhiGuard().check("Fleet billing review", self.claim)
        with self.assertRaises(PhiLeak):
            PhiGuard().check("Patient Lee was seen", self.claim)

    def test_offline_client_needs_no_network(self):
        text = DenialAssistant().explain(self.denial, self.claim)
        self.assertIn("CO-197", text)


if __name__ == "__main__":
    unittest.main()
