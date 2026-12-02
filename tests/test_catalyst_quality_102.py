import unittest
from datetime import datetime, timezone
from catalyst_quality_102 import excluded_instrument,parse_windows,safe_sec,reviewed_decision

NOW=datetime(2026,12,3,tzinfo=timezone.utc)
class QualityTests(unittest.TestCase):
    def test_no_warrants_units_spacs(self):
        self.assertTrue(excluded_instrument({"issuer":"Meshflow Acquisition Corp."},{}))
        self.assertTrue(excluded_instrument({},{"name":"Test Corporation Warrants"}))
        self.assertFalse(excluded_instrument({"issuer":"Real Manufacturing Inc."},{"name":"Real Manufacturing Common Stock"}))
    def test_issuer_window_not_exact_date(self):
        rows=parse_windows("We expect topline clinical results in Q4 2026, subject to enrolment.")
        self.assertEqual(rows[0]["issuer_window_text"],"Q4 2026")
        self.assertIsNone(rows[0]["event_date"])
        self.assertEqual(parse_windows("Q4 2026"),[])
    def test_sec_source_boundary(self):
        self.assertTrue(safe_sec("https://www.sec.gov/Archives/edgar/data/1/file.htm"))
        self.assertFalse(safe_sec("https://www.sec.gov.example/Archives/edgar/data/1/file.htm"))
    def test_missing_review_packet_cannot_create_limit(self):
        out=reviewed_decision(None,"TEST",{"price":1},NOW)
        self.assertIsNone(out["conditional_research_limit"])
        self.assertFalse(out["orders_enabled"])
