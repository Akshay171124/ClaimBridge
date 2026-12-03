import unittest
from datetime import date
from decimal import Decimal

from _support import sample
from claimbridge.recon import reconcile
from claimbridge.security import AccessDenied, AuditLog, Pseudonymizer, User
from claimbridge.worklist import InvalidTransition, ItemStatus, WorkQueue
from claimbridge.x12 import parse_835, parse_837p, parse_interchange

ADMIN = User("a1", "admin")
BILLER = User("b1", "biller")
VIEWER = User("v1", "viewer")


def results():
    claims = parse_837p(parse_interchange(sample("837p_sample.x12")).transactions("837")[0])
    remit = parse_835(parse_interchange(sample("835_sample.x12")).transactions("835")[0])
    return reconcile(claims, [remit], date(2026, 12, 3))


class WorkQueueTests(unittest.TestCase):
    def setUp(self):
        self.audit = AuditLog()
        self.queue = WorkQueue(self.audit, Pseudonymizer(b"k" * 32))
        self.items = self.queue.build(ADMIN, results())

    def test_only_claims_needing_work_become_items(self):
        kinds = sorted(i.kind for i in self.items)
        self.assertEqual(kinds, ["AWAITING_REMITTANCE", "DENIED", "PARTIAL_DENIAL"])

    def test_denial_routing(self):
        denial = next(i for i in self.items if i.kind == "DENIED")
        self.assertEqual(denial.category, "authorization")
        self.assertEqual(denial.amount_at_risk, Decimal("320"))
        self.assertEqual(denial.priority, "HIGH")
        self.assertIn("authorization", denial.recommended_action)

    def test_items_are_deidentified(self):
        text = str([i.as_dict() for i in self.items])
        for phi in ("PCN100", "MRN", "MBR", "DOE", "ROE", "JANE", "1980"):
            self.assertNotIn(phi, text)

    def test_follow_up_waits_for_payment_window(self):
        queue = WorkQueue(AuditLog(), Pseudonymizer(b"k" * 32), follow_up_after_days=45)
        kinds = [i.kind for i in queue.build(ADMIN, results())]
        self.assertNotIn("AWAITING_REMITTANCE", kinds)

    def test_list_sorted_by_priority_then_amount(self):
        listed = self.queue.list(VIEWER)
        self.assertEqual([i.priority for i in listed], ["HIGH", "MEDIUM", "LOW"])

    def test_lifecycle_and_audit(self):
        item = self.queue.list(BILLER)[0]
        self.queue.assign(BILLER, item.id, "b1")
        self.queue.transition(BILLER, item.id, ItemStatus.IN_PROGRESS)
        self.queue.transition(BILLER, item.id, ItemStatus.APPEALED, note="Retro auth requested")
        self.assertEqual(item.status, ItemStatus.APPEALED)
        self.assertEqual(item.history[-1]["note"], "Retro auth requested")
        actions = [e.action for e in self.audit.entries]
        self.assertEqual(actions.count("workitem.transition"), 2)
        self.assertNotIn("Retro auth", str([e.as_dict() for e in self.audit.entries]))
        self.audit.verify()

    def test_invalid_transition_rejected_and_audited(self):
        item = self.queue.list(BILLER)[0]
        with self.assertRaises(InvalidTransition):
            self.queue.transition(BILLER, item.id, ItemStatus.RESOLVED)
        self.assertEqual(self.audit.entries[-1].outcome, "rejected")

    def test_viewer_cannot_update(self):
        item = self.queue.list(VIEWER)[0]
        with self.assertRaises(AccessDenied):
            self.queue.transition(VIEWER, item.id, ItemStatus.IN_PROGRESS)

    def test_terminal_states_are_final(self):
        item = self.queue.list(BILLER)[0]
        self.queue.transition(BILLER, item.id, ItemStatus.WRITTEN_OFF)
        with self.assertRaises(InvalidTransition):
            self.queue.transition(BILLER, item.id, ItemStatus.IN_PROGRESS)


if __name__ == "__main__":
    unittest.main()
