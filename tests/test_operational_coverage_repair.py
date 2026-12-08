import unittest
from datetime import datetime, timedelta, timezone
from global_expansion_97 import preferred_provider_alias, needs_session_recovery, security_class
NOW=datetime(2026,12,9,1,tzinfo=timezone.utc)
class CoverageRepair(unittest.TestCase):
    def test_preferred_alias_is_not_common_share_alias(self):
        self.assertEqual(preferred_provider_alias({"ticker":"AXS-E","security_type":"PREFERRED","exchange":"NYSE"}),"AXS-PE")
        self.assertIsNone(preferred_provider_alias({"ticker":"BRK-B","security_type":"EQUITY","exchange":"NYSE"}))
        self.assertIsNone(preferred_provider_alias({"ticker":"ABC-W","security_type":"WARRANT","exchange":"NYSE"}))
    def test_fresh_24h_can_still_be_stale_in_open_session(self):
        windows={"NYSE":{"open":True,"required_since":NOW-timedelta(minutes=20)}}
        q={"price":10,"as_of_utc":(NOW-timedelta(hours=1)).isoformat(),"fresh_24h":True}
        self.assertTrue(needs_session_recovery(q,"NYSE",NOW,windows))
        q["as_of_utc"]=NOW.isoformat()
        self.assertFalse(needs_session_recovery(q,"NYSE",NOW,windows))
    def test_closed_session_not_retried_solely_for_24h_age(self):
        windows={"NYSE":{"open":False,"required_since":NOW-timedelta(days=3)}}
        q={"price":10,"as_of_utc":(NOW-timedelta(days=2)).isoformat(),"fresh_24h":False}
        self.assertFalse(needs_session_recovery(q,"NYSE",NOW,windows))
    def test_missing_or_unknown(self):
        self.assertTrue(needs_session_recovery({},"NYSE",NOW,{}))
        self.assertFalse(needs_session_recovery({"price":10,"fresh_24h":True},"OTC",NOW,{}))
    def test_explicit_security_descriptions(self):
        self.assertEqual(security_class("NATIONAL RMBS TRUST 2022-1",asx=True),"DEBT_SECURITY")
        self.assertEqual(security_class("PEPPER RESIDENTIAL SECURITIES TRUST NO. 41",asx=True),"DEBT_SECURITY")
        self.assertEqual(security_class("Series E Cumulative Conv Pfd Shs Ser E"),"PREFERRED")
