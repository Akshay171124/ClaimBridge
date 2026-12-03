import unittest

from _support import sample
from claimbridge.x12 import X12Error, parse_interchange
from claimbridge.x12.tokenizer import detect_delimiters, tokenize


class DelimiterTests(unittest.TestCase):
    def test_detects_delimiters_from_isa(self):
        d = detect_delimiters(sample("837p_sample.x12"))
        self.assertEqual((d.element, d.component, d.segment, d.repetition), ("*", ":", "~", "^"))

    def test_handles_nonstandard_delimiters(self):
        text = sample("837p_sample.x12").replace("*", "|").replace("~", "\n")
        # ISA16 ':' and ISA11 '^' are unchanged; element and segment separators differ.
        d, segments = tokenize(text)
        self.assertEqual((d.element, d.segment), ("|", "\n"))
        self.assertEqual(segments[1].tag, "GS")
        interchange = parse_interchange(text)
        self.assertEqual(len(interchange.transactions("837")), 1)

    def test_rejects_non_x12_input(self):
        with self.assertRaises(X12Error):
            detect_delimiters("MSH|^~\\&|EHR")

    def test_rejects_isa_that_is_not_fixed_width(self):
        broken = sample("837p_sample.x12").replace("SFM001         ", "SFM001", 1)
        with self.assertRaises(X12Error):
            detect_delimiters(broken)


class EnvelopeTests(unittest.TestCase):
    def test_valid_interchange_parses(self):
        ic = parse_interchange(sample("835_sample.x12"))
        self.assertEqual(ic.sender, "ACME01")
        self.assertEqual(ic.usage, "T")
        self.assertEqual(ic.groups[0].functional_id, "HP")
        self.assertEqual(ic.transactions()[0].set_id, "835")

    def test_se_count_mismatch_is_reported(self):
        text = sample("837p_sample.x12")
        se = next(line for line in text.splitlines() if line.startswith("SE*"))
        tampered = text.replace(se, "SE*3*0001~")
        with self.assertRaisesRegex(X12Error, "SE01"):
            parse_interchange(tampered)
        ic = parse_interchange(tampered, strict=False)
        self.assertTrue(any("SE01" in e for e in ic.errors))

    def test_control_number_mismatch_is_reported(self):
        tampered = sample("837p_sample.x12").replace("IEA*1*000000101", "IEA*1*000000999")
        with self.assertRaisesRegex(X12Error, "IEA02"):
            parse_interchange(tampered)

    def test_missing_trailer_is_reported(self):
        text = sample("835_sample.x12")
        truncated = text[: text.index("GE*")]
        ic = parse_interchange(truncated, strict=False)
        self.assertIn("Group 2001 has no GE", ic.errors)
        self.assertIn("Interchange has no IEA", ic.errors)


if __name__ == "__main__":
    unittest.main()
