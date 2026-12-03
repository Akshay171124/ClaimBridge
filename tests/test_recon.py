import unittest
from datetime import date
from decimal import Decimal

from _support import sample
from claimbridge.recon import ReconStatus, reconcile
from claimbridge.x12 import parse_835, parse_837p, parse_interchange

AS_OF = date(2026, 12, 3)


def load(claims_text=None, remit_text=None):
    claims = parse_837p(parse_interchange(claims_text or sample("837p_sample.x12")).transactions("837")[0])
    remit = parse_835(parse_interchange(remit_text or sample("835_sample.x12")).transactions("835")[0])
    return {r.patient_control_number: r for r in reconcile(claims, [remit], AS_OF)}


class ReconTests(unittest.TestCase):
    def setUp(self):
        self.results = load()

    def test_paid_claim(self):
        r = self.results["PCN1001"]
        self.assertEqual(r.status, ReconStatus.PAID)
        self.assertEqual((r.paid, r.contractual, r.patient_responsibility, r.denied),
                         (Decimal("175"), Decimal("25"), Decimal("50"), Decimal("0")))
        self.assertFalse(r.needs_work)

    def test_denied_claim(self):
        r = self.results["PCN1002"]
        self.assertEqual(r.status, ReconStatus.DENIED)
        self.assertEqual(r.denied, Decimal("320"))
        self.assertEqual(r.denial_codes, ["CO-197"])
        self.assertEqual(r.remark_codes, ["M62"])

    def test_partial_denial(self):
        r = self.results["PCN1003"]
        self.assertEqual(r.status, ReconStatus.PARTIAL_DENIAL)
        self.assertEqual(r.denied, Decimal("50"))
        self.assertEqual(r.denied_procedures, ["93000"])

    def test_awaiting_remittance(self):
        r = self.results["PCN1004"]
        self.assertEqual(r.status, ReconStatus.AWAITING_REMITTANCE)
        self.assertEqual(r.days_outstanding, 36)

    def test_unmatched_remittance(self):
        results = load(remit_text=sample("835_sample.x12").replace("CLP*PCN1003*", "CLP*PCN9999*"))
        self.assertEqual(results["PCN9999"].status, ReconStatus.UNMATCHED_REMITTANCE)
        self.assertEqual(results["PCN1003"].status, ReconStatus.AWAITING_REMITTANCE)

    def test_charge_mismatch_is_a_discrepancy(self):
        text = sample("835_sample.x12").replace("CLP*PCN1001*1*250*", "CLP*PCN1001*1*240*")
        r = load(remit_text=text)["PCN1001"]
        self.assertTrue(any("differs from billed" in d for d in r.discrepancies))
        self.assertTrue(r.needs_work)

    def test_patient_responsibility_only(self):
        text = (
            sample("835_sample.x12")
            .replace("CLP*PCN1001*1*250*175*50*", "CLP*PCN1001*1*250*0*225*")
            .replace("SVC*HC:99213*150*105**1", "SVC*HC:99213*150*0**1")
            .replace("CAS*PR*1*30~", "CAS*PR*1*135~")
            .replace("SVC*HC:87880*100*70**1", "SVC*HC:87880*100*0**1")
            .replace("CAS*PR*2*20~", "CAS*PR*1*90~")
            .replace("BPR*I*255*", "BPR*I*80*")
        )
        r = load(remit_text=text)["PCN1001"]
        self.assertEqual(r.status, ReconStatus.PATIENT_RESPONSIBILITY)
        self.assertEqual(r.discrepancies, [])


if __name__ == "__main__":
    unittest.main()
