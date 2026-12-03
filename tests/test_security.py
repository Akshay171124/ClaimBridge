import json
import tempfile
import unittest
from pathlib import Path

from claimbridge.security import (
    AccessDenied,
    AuditIntegrityError,
    AuditLog,
    DecryptionError,
    FieldCipher,
    Permission,
    Pseudonymizer,
    User,
    authorize,
)


class CipherTests(unittest.TestCase):
    def setUp(self):
        self.cipher = FieldCipher.generate("k1")

    def test_round_trip(self):
        token = self.cipher.encrypt("DOE, JANE", context="pat_1:name")
        self.assertTrue(token.startswith("v1.k1."))
        self.assertNotIn("DOE", token)
        self.assertEqual(self.cipher.decrypt(token, context="pat_1:name"), "DOE, JANE")

    def test_same_value_encrypts_differently(self):
        self.assertNotEqual(self.cipher.encrypt("X", "c"), self.cipher.encrypt("X", "c"))

    def test_wrong_context_fails(self):
        token = self.cipher.encrypt("1980-01-01", context="pat_1:birth_date")
        with self.assertRaises(DecryptionError):
            self.cipher.decrypt(token, context="pat_2:birth_date")

    def test_tampered_ciphertext_fails(self):
        token = self.cipher.encrypt("MBR100200", context="pat_1:member_id")
        tampered = token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]
        with self.assertRaises(DecryptionError):
            self.cipher.decrypt(tampered, context="pat_1:member_id")

    def test_key_rotation_keeps_old_tokens_readable(self):
        old = FieldCipher.generate("k1")
        token = old.encrypt("secret", "ctx")
        rotated = FieldCipher({"k2": b"\x01" * 32, "k1": old._keys["k1"]}, "k2")
        self.assertEqual(rotated.decrypt(token, "ctx"), "secret")
        self.assertTrue(rotated.encrypt("secret", "ctx").startswith("v1.k2."))

    def test_rejects_short_keys(self):
        with self.assertRaises(ValueError):
            FieldCipher({"k": b"short"}, "k")


class PseudonymizerTests(unittest.TestCase):
    def test_stable_and_keyed(self):
        a, b = Pseudonymizer(b"a" * 32), Pseudonymizer(b"b" * 32)
        self.assertEqual(a.key_for("clm", "PCN1001"), a.key_for("clm", "PCN1001"))
        self.assertNotEqual(a.key_for("clm", "PCN1001"), b.key_for("clm", "PCN1001"))
        self.assertTrue(a.key_for("clm", "PCN1001").startswith("clm_"))
        self.assertNotIn("PCN1001", a.key_for("clm", "PCN1001"))


class RbacTests(unittest.TestCase):
    def test_biller_can_read_phi_viewer_cannot(self):
        audit = AuditLog()
        authorize(User("b1", "biller"), Permission.READ_PHI, audit, "export:fhir")
        with self.assertRaises(AccessDenied):
            authorize(User("v1", "viewer"), Permission.READ_PHI, audit, "export:fhir")
        self.assertEqual([e.outcome for e in audit.entries], ["allowed", "denied"])

    def test_unknown_role_has_no_permissions(self):
        with self.assertRaises(AccessDenied):
            authorize(User("x", "intern"), Permission.READ_WORKLIST, AuditLog(), "worklist")

    def test_routine_worklist_reads_are_not_audit_noise(self):
        audit = AuditLog()
        authorize(User("v1", "viewer"), Permission.READ_WORKLIST, audit, "worklist")
        self.assertEqual(audit.entries, [])


class AuditTests(unittest.TestCase):
    def test_chain_verifies(self):
        audit = AuditLog()
        for i in range(5):
            audit.record("u1", "biller", "read_phi", f"clm_{i}")
        audit.verify()

    def test_modified_entry_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            audit = AuditLog(path)
            for i in range(3):
                audit.record("u1", "biller", "read_phi", f"clm_{i}")
            lines = path.read_text().splitlines()
            entry = json.loads(lines[1])
            entry["actor"] = "someone_else"
            lines[1] = json.dumps(entry, sort_keys=True)
            path.write_text("\n".join(lines) + "\n")
            with self.assertRaisesRegex(AuditIntegrityError, "Entry 2 was modified"):
                AuditLog.verify_file(path)

    def test_deleted_entry_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            audit = AuditLog(path)
            for i in range(3):
                audit.record("u1", "biller", "read_phi", f"clm_{i}")
            lines = path.read_text().splitlines()
            path.write_text("\n".join([lines[0], lines[2]]) + "\n")
            with self.assertRaises(AuditIntegrityError):
                AuditLog.verify_file(path)

    def test_phi_fields_rejected_from_detail(self):
        with self.assertRaises(ValueError):
            AuditLog().record("u1", "biller", "read_phi", "clm_1", detail={"member_id": "MBR100200"})


if __name__ == "__main__":
    unittest.main()
