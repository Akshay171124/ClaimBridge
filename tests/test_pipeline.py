import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from _support import SAMPLES, sample
from claimbridge import pipeline
from claimbridge.cli import main
from claimbridge.security import AccessDenied, AuditLog, FieldCipher, Pseudonymizer, User


def run(user):
    audit = AuditLog()
    cipher, pseudo = FieldCipher.generate(), Pseudonymizer(b"k" * 32)
    output = pipeline.run(
        [sample("837p_sample.x12")], [sample("835_sample.x12")], [sample("adt_registrations.hl7")],
        user, cipher=cipher, pseudo=pseudo, audit=audit, as_of=date(2026, 12, 3),
    )
    return output, audit, cipher


class PipelineTests(unittest.TestCase):
    def test_end_to_end(self):
        output, audit, _ = run(User("a1", "admin"))
        self.assertEqual(len(output.claims), 4)
        self.assertEqual(len(output.patients), 2)
        self.assertEqual(len(output.work_items), 3)
        bundle = pipeline.export_fhir(output, User("a1", "admin"), audit)
        types = sorted(e["resource"]["resourceType"] for e in bundle["entry"])
        self.assertEqual(types.count("Patient"), 2)
        self.assertEqual(types.count("Claim"), 4)
        self.assertEqual(types.count("ClaimResponse"), 3)
        audit.verify()

    def test_claim_links_to_registered_patient(self):
        output, audit, _ = run(User("a1", "admin"))
        bundle = pipeline.export_fhir(output, User("a1", "admin"), audit)
        patients = {e["resource"]["id"]: e["resource"] for e in bundle["entry"]
                    if e["resource"]["resourceType"] == "Patient"}
        claim = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Claim")
        patient = patients[claim["patient"]["reference"].removeprefix("urn:uuid:")]
        self.assertEqual(patient["name"][0]["given"], ["JANE", "A"])  # middle name only exists in ADT

    def test_phi_encrypted_at_rest(self):
        output, _, cipher = run(User("a1", "admin"))
        blob = json.dumps(output.encrypted_patients)
        for phi in ("DOE", "MRN12345", "MBR100200", "1980-01-01"):
            self.assertNotIn(phi, blob)
        record = output.encrypted_patients[0]
        name = cipher.decrypt(record["fields"]["name"], f"{record['patient_key']}:name")
        self.assertEqual(name, "DOE, JANE")

    def test_integration_role_can_ingest_but_not_export(self):
        output, audit, _ = run(User("svc", "integration"))
        with self.assertRaises(AccessDenied):
            pipeline.export_fhir(output, User("svc", "integration"), audit)
        self.assertEqual(audit.entries[-1].outcome, "denied")

    def test_viewer_cannot_ingest(self):
        with self.assertRaises(AccessDenied):
            run(User("v1", "viewer"))


class CliTests(unittest.TestCase):
    def test_cli_run_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = main([
                "run", "--claims", str(SAMPLES / "837p_sample.x12"),
                "--remit", str(SAMPLES / "835_sample.x12"),
                "--adt", str(SAMPLES / "adt_registrations.hl7"),
                "--out", tmp, "--as-of", "2026-12-03",
            ])
            self.assertEqual(code, 0)
            for name in ("worklist.json", "encrypted_patients.json", "fhir_bundle.json",
                         "reconciliation.json", "audit.jsonl"):
                self.assertTrue((Path(tmp) / name).exists(), name)
            self.assertEqual(main(["verify-audit", str(Path(tmp) / "audit.jsonl")]), 0)


if __name__ == "__main__":
    unittest.main()
