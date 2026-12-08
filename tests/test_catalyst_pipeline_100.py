import unittest
import hashlib
import json
from datetime import datetime, timezone, timedelta
from catalyst_pipeline_100 import carry_queue, issuer_match, scenario_preview

NOW=datetime(2026,12,3,tzinfo=timezone.utc)

class Pipeline100Tests(unittest.TestCase):
    def test_persistence_and_no_stale_entry(self):
        rows=carry_queue([], [{"lead_id":"a","ticker":"XYZ","entry_limit":10,"valuation_preview":{"provisional_entry_limit":10}}],NOW)
        later=carry_queue(rows,[],NOW+timedelta(hours=3))
        self.assertEqual(later[0]["first_detected_at_utc"],NOW.isoformat())
        self.assertTrue(later[0]["carried_forward"])
        self.assertIsNone(later[0]["entry_limit"])
        self.assertIsNone(later[0]["valuation_preview"])
        self.assertFalse(later[0]["buy_signal"])
    def test_name_matching_not_ticker_only(self):
        d={"1":{"company":"Summit Therapeutics Inc","ticker":"SMMT","exchange":"NASDAQ"}}
        self.assertIsNone(issuer_match("FDA update (SMMT)",d,["SMMT"]))
        self.assertEqual(issuer_match("Summit Therapeutics announces results",d)["ticker"],"SMMT")
        self.assertIsNone(issuer_match("Summit Therapeutics announces results",d,["OTHER"]))
    def test_calculation_reviewed_inputs_only(self):
        f={"fully_diluted_shares":100,"scenario_equity_values":{"bear":500,"base":1500,"bull":2500},
           "scenario_assumptions":{"bear":"fixture","base":"fixture","bull":"fixture"},
           "currency":"USD","share_basis":"LISTED_COMMON_EQUIVALENT",
           "required_base_return_pct":25,"max_bear_loss_pct":60}
        p={"issuer":"Fixture","source_url":"https://example.com/filing","accession_or_document_id":"1",
           "as_of":"2026-12-02","published_at":"2026-12-02","review_status":"PRIMARY_DOCUMENT_FIELDS_RECONCILED",
           "facts":f,"facts_sha256":hashlib.sha256(json.dumps(f,sort_keys=True).encode()).hexdigest()}
        out=scenario_preview(p,{"price":10,"currency":"USD"},NOW)
        self.assertEqual(out["provisional_entry_limit"],12)
        self.assertEqual(out["break_even_binary_success_pct"],25)
        f["fully_diluted_shares"]=99
        self.assertIsNone(scenario_preview(p,{},NOW)["provisional_entry_limit"])
    def test_missing_packet_no_limit(self):
        self.assertIsNone(scenario_preview(None,{},NOW)["provisional_entry_limit"])
