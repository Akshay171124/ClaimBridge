import unittest
from datetime import date

from _support import sample
from claimbridge.hl7 import HL7Error, parse_message, parse_messages, patient_from_pid
from claimbridge.hl7.parser import unescape


class HL7Tests(unittest.TestCase):
    def test_splits_multiple_messages(self):
        messages = parse_messages(sample("adt_registrations.hl7"))
        self.assertEqual([m.control_id for m in messages], ["MSG0001", "MSG0002"])
        self.assertEqual(messages[0].message_type, "ADT^A04")

    def test_msh_field_numbering(self):
        msg = parse_messages(sample("adt_registrations.hl7"))[0]
        msh = msg.segment("MSH")
        self.assertEqual(msh.field(1), "|")
        self.assertEqual(msh.field(2), "^~\\&")
        self.assertEqual(msh.field(3), "SUNRISE_EHR")
        self.assertEqual(msh.field(12), "2.5.1")

    def test_patient_from_pid(self):
        patient = patient_from_pid(parse_messages(sample("adt_registrations.hl7"))[0])
        self.assertEqual(patient.mrn, "MRN12345")
        self.assertEqual(patient.member_id, "MBR100200")
        self.assertEqual((patient.last_name, patient.first_name, patient.middle_name), ("DOE", "JANE", "A"))
        self.assertEqual(patient.birth_date, date(1980, 1, 1))
        self.assertEqual(patient.address.city, "PORTLAND")
        self.assertEqual(patient.address.postal_code, "04102")

    def test_escape_sequences(self):
        msg = parse_message(
            "MSH|^~\\&|A|B|C|D|20261101||ADT^A08|X1|P|2.5.1\r"
            "PID|1||MRN1^^^H^MR||O\\S\\BRIEN^ANNE||19900202|F|||APT 4\\T\\5 ELM ST^^BANGOR^ME^04401"
        )
        patient = patient_from_pid(msg)
        self.assertEqual(patient.last_name, "O^BRIEN")
        self.assertEqual(patient.address.street, "APT 4&5 ELM ST")

    def test_hex_escape(self):
        enc = parse_message("MSH|^~\\&|A|B|C|D|1||ADT^A08|X|P|2.5").encoding
        self.assertEqual(unescape("CAF\\XC9\\", enc), "CAF\u00c9")

    def test_requires_msh(self):
        with self.assertRaises(HL7Error):
            parse_message("PID|1||MRN1")

    def test_requires_patient_identifier(self):
        msg = parse_message("MSH|^~\\&|A|B|C|D|1||ADT^A04|X|P|2.5\rPID|1||||DOE^JOHN")
        with self.assertRaises(HL7Error):
            patient_from_pid(msg)


if __name__ == "__main__":
    unittest.main()
