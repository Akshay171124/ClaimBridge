import unittest
from datetime import date
from decimal import Decimal

from _support import sample
from claimbridge.x12 import parse_837p, parse_interchange


def claims_from(text):
    return parse_837p(parse_interchange(text).transactions("837")[0])


class Claim837Tests(unittest.TestCase):
    def setUp(self):
        self.claims = {c.patient_control_number: c for c in claims_from(sample("837p_sample.x12"))}

    def test_all_claims_parsed(self):
        self.assertEqual(sorted(self.claims), ["PCN1001", "PCN1002", "PCN1003", "PCN1004"])

    def test_claim_header(self):
        c = self.claims["PCN1001"]
        self.assertEqual(c.total_charge, Decimal("250"))
        self.assertEqual(c.place_of_service, "11")
        self.assertEqual(c.frequency_code, "1")
        self.assertEqual(c.medical_record_number, "MRN12345")
        self.assertEqual(c.diagnosis_codes, ["J069", "R509"])
        self.assertEqual(c.billing_provider.identifier, "1234567893")
        self.assertEqual(c.payer.identifier, "ACME01")
        self.assertEqual(c.issues, [])

    def test_subscriber_is_patient_when_no_patient_loop(self):
        c = self.claims["PCN1003"]
        self.assertIs(c.patient, c.subscriber)
        self.assertEqual(c.subscriber.member_id, "MBR300400")
        self.assertEqual(c.subscriber.birth_date, date(1972, 3, 15))

    def test_service_lines(self):
        lines = self.claims["PCN1001"].lines
        self.assertEqual([ln.procedure_code for ln in lines], ["99213", "87880"])
        self.assertEqual(lines[0].charge, Decimal("150"))
        self.assertEqual(lines[0].service_date, date(2026, 11, 1))

    def test_subscriber_context_resets_between_hl_loops(self):
        self.assertEqual(self.claims["PCN1002"].subscriber.last_name, "DOE")
        self.assertEqual(self.claims["PCN1004"].subscriber.last_name, "ROE")

    def test_dependent_patient_loop(self):
        text = sample("837p_sample.x12").replace(
            "HL*3*1*22*0~\nSBR*P*18*",
            "HL*3*1*22*1~\nSBR*P**",
        ).replace(
            "NM1*PR*2*ACME HEALTH PLAN*****PI*ACME01~\nCLM*PCN1003",
            "NM1*PR*2*ACME HEALTH PLAN*****PI*ACME01~\nHL*4*3*23*0~\nPAT*19~\n"
            "NM1*QC*1*ROE*SAM~\nDMG*D8*20120610*M~\nCLM*PCN1003",
        )
        se = next(line for line in text.splitlines() if line.startswith("SE*"))
        count = int(se.split("*")[1]) + 4
        text = text.replace(se, f"SE*{count}*0001~")
        claims = {c.patient_control_number: c for c in claims_from(text)}
        dependent = claims["PCN1003"]
        self.assertEqual(dependent.patient.first_name, "SAM")
        self.assertEqual(dependent.patient.birth_date, date(2012, 6, 10))
        self.assertEqual(dependent.subscriber.first_name, "RICHARD")

    def test_charge_total_mismatch_flagged(self):
        text = sample("837p_sample.x12").replace("CLM*PCN1001*250*", "CLM*PCN1001*260*")
        claims = {c.patient_control_number: c for c in claims_from(text)}
        self.assertTrue(any("CLM02" in issue for issue in claims["PCN1001"].issues))


if __name__ == "__main__":
    unittest.main()
