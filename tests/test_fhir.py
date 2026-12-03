import unittest
from datetime import datetime, timezone

from _support import sample
from claimbridge import fhir
from claimbridge.fhir.mapper import icd10_with_dot
from claimbridge.hl7 import parse_messages, patient_from_pid
from claimbridge.x12 import parse_835, parse_837p, parse_interchange


class FhirTests(unittest.TestCase):
    def setUp(self):
        self.claims = parse_837p(parse_interchange(sample("837p_sample.x12")).transactions("837")[0])
        self.remit = parse_835(parse_interchange(sample("835_sample.x12")).transactions("835")[0])
        self.registration = patient_from_pid(parse_messages(sample("adt_registrations.hl7"))[0])

    def test_icd10_dot_insertion(self):
        self.assertEqual(icd10_with_dot("J069"), "J06.9")
        self.assertEqual(icd10_with_dot("M5450"), "M54.50")
        self.assertEqual(icd10_with_dot("I10"), "I10")

    def test_patient_resource(self):
        patient = fhir.patient_from_registration(self.registration)
        self.assertEqual(patient["gender"], "female")
        self.assertEqual(patient["birthDate"], "1980-01-01")
        self.assertEqual(patient["name"][0], {"family": "DOE", "given": ["JANE", "A"]})
        codes = {i["type"]["coding"][0]["code"]: i["value"] for i in patient["identifier"]}
        self.assertEqual(codes, {"MR": "MRN12345", "MB": "MBR100200"})
        self.assertEqual(fhir.check_required(patient), [])

    def test_claim_resource(self):
        created = datetime(2026, 12, 3, tzinfo=timezone.utc)
        resource = fhir.claim_resource(self.claims[0], "urn:uuid:p1", created)
        self.assertEqual(fhir.check_required(resource), [])
        self.assertEqual(resource["total"], {"value": 250.0, "currency": "USD"})
        self.assertEqual(resource["diagnosis"][0]["diagnosisCodeableConcept"]["coding"][0]["code"], "J06.9")
        self.assertEqual(resource["item"][0]["productOrService"]["coding"][0]["code"], "99213")
        self.assertEqual(resource["item"][0]["servicedDate"], "2026-11-01")
        self.assertEqual(resource["provider"]["identifier"]["value"], "1234567893")

    def test_claim_response_for_denial(self):
        denied = next(c for c in self.remit.claims if c.status_code == "4")
        resource = fhir.claim_response_resource(denied, self.remit, "urn:uuid:p1", "urn:uuid:c2")
        self.assertEqual(fhir.check_required(resource), [])
        self.assertEqual(resource["outcome"], "error")
        reasons = [
            a["reason"]["coding"][0]["code"]
            for a in resource["item"][0]["adjudication"]
            if "reason" in a
        ]
        self.assertEqual(reasons, ["197"])
        self.assertEqual(resource["processNote"], [{"number": 1, "text": "RARC M62"}])
        self.assertEqual(resource["item"][0]["noteNumber"], [1])

    def test_resource_ids_are_deterministic(self):
        a = fhir.claim_resource(self.claims[0], "urn:uuid:p1")
        b = fhir.claim_resource(self.claims[0], "urn:uuid:p1")
        self.assertEqual(a["id"], b["id"])

    def test_required_check_catches_missing_fields(self):
        resource = fhir.claim_resource(self.claims[0], "urn:uuid:p1")
        del resource["insurance"]
        self.assertEqual(fhir.check_required(resource), ["Claim.insurance is missing"])


if __name__ == "__main__":
    unittest.main()
