import unittest
from datetime import date
from decimal import Decimal

from _support import sample
from claimbridge.x12 import parse_835, parse_interchange
from claimbridge.x12.tokenizer import tokenize


def remittance_from(text):
    return parse_835(parse_interchange(text).transactions("835")[0])


class Remit835Tests(unittest.TestCase):
    def setUp(self):
        self.remit = remittance_from(sample("835_sample.x12"))
        self.claims = {c.patient_control_number: c for c in self.remit.claims}

    def test_payment_header(self):
        self.assertEqual(self.remit.payment_amount, Decimal("255"))
        self.assertEqual(self.remit.payment_date, date(2026, 11, 20))
        self.assertEqual(self.remit.trace_number, "EFT20261120A")
        self.assertEqual(self.remit.payer.name, "ACME HEALTH PLAN")
        self.assertEqual(self.remit.payee.identifier, "1234567893")
        self.assertEqual(self.remit.issues, [])

    def test_claim_payment_fields(self):
        c = self.claims["PCN1001"]
        self.assertEqual((c.status_code, c.total_charge, c.paid, c.patient_responsibility),
                         ("1", Decimal("250"), Decimal("175"), Decimal("50")))
        self.assertEqual(c.payer_claim_control_number, "ACMECLM0001")
        self.assertEqual(c.patient.member_id, "MBR100200")

    def test_adjustments_attach_to_service_lines(self):
        c = self.claims["PCN1001"]
        self.assertEqual(c.adjustments, [])
        self.assertEqual([a.code for a in c.lines[0].adjustments], ["CO-45", "PR-1"])
        self.assertEqual(c.lines[0].service_date, date(2026, 11, 1))

    def test_remark_codes(self):
        self.assertEqual(self.claims["PCN1002"].remark_codes(), ["M62"])
        self.assertEqual(self.claims["PCN1003"].lines[1].remark_codes, ["M15"])

    def test_every_sample_claim_balances(self):
        for claim in self.remit.claims:
            self.assertEqual(claim.issues, [], claim.patient_control_number)

    def test_cas_with_multiple_triplets(self):
        from claimbridge.x12.remit835 import parse_cas

        _, segments = tokenize(sample("835_sample.x12"))
        seg = segments[0].__class__(
            tag="CAS", elements=["CAS", "PR", "1", "30", "", "2", "20", "1"], delimiters=segments[0].delimiters
        )
        adjustments = parse_cas(seg)
        self.assertEqual([(a.reason, a.amount) for a in adjustments], [("1", Decimal("30")), ("2", Decimal("20"))])
        self.assertIsNone(adjustments[0].quantity)
        self.assertEqual(adjustments[1].quantity, Decimal("1"))

    def test_unbalanced_claim_is_flagged(self):
        tampered = sample("835_sample.x12").replace("CAS*CO*45*15~", "CAS*CO*45*10~")
        remit = remittance_from(tampered)
        claim = next(c for c in remit.claims if c.patient_control_number == "PCN1001")
        self.assertTrue(any("Line 99213" in i for i in claim.issues))
        self.assertTrue(any("does not balance" in i for i in claim.issues))

    def test_bpr_must_equal_claim_payments_minus_plb(self):
        text = sample("835_sample.x12")
        bad = remittance_from(text.replace("BPR*I*255*", "BPR*I*250*"))
        self.assertTrue(bad.issues)

        se = next(line for line in text.splitlines() if line.startswith("SE*"))
        count = int(se.split("*")[1]) + 1
        with_plb = text.replace("BPR*I*255*", "BPR*I*250*").replace(
            se, f"PLB*1234567893*20261231*WO:OVERPAY1*5~\nSE*{count}*0001~"
        )
        remit = remittance_from(with_plb)
        self.assertEqual(remit.provider_adjustments[0].reason, "WO")
        self.assertEqual(remit.issues, [])


if __name__ == "__main__":
    unittest.main()
