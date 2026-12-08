import unittest
from datetime import datetime, timezone, timedelta
from decision_intelligence_101 import latest_observation, chart_quote, daily_context, rank, select_cohort, compare_observations, valuation_preview, asx_rows

NOW=datetime(2026,12,3,0,0,tzinfo=timezone.utc)

class DecisionIntelligence(unittest.TestCase):
    def test_no_future_filing(self):
        good={"filed":"2026-11-10","period_end":"2026-09-30","value":12,"accession":"x","period_type":"ANNUAL"}
        future=dict(good,filed="2026-12-04",value=999)
        self.assertEqual(latest_observation({"net":[good,future]},"net",NOW)["value"],12)
    def test_quote_symbol_and_future(self):
        payload={"chart":{"result":[{"meta":{"symbol":"TEST","regularMarketPrice":5,"regularMarketTime":NOW.timestamp(),"currency":"USD"}}]}}
        self.assertEqual(chart_quote(payload,"TEST",NOW,"url")["price"],5)
        with self.assertRaises(ValueError):chart_quote(payload,"OTHER",NOW,"url")
        payload["chart"]["result"][0]["meta"]["regularMarketTime"]+=10
        self.assertIsNone(chart_quote(payload,"TEST",NOW,"url"))
    def test_no_invented_spread(self):
        p={"chart":{"result":[{"meta":{"symbol":"TEST","regularMarketPrice":5,"regularMarketTime":NOW.timestamp(),"currency":"USD"}}]}}
        self.assertIsNone(chart_quote(p,"TEST",NOW,"url")["spread_pct"])
    def test_pre_catalyst_beats_republished_transcript(self):
        r={"ticker":"A","headline":"Q1 earnings call transcript","published_at_utc":NOW.isoformat()}
        e={"ticker":"B","catalyst":{"event_date":"2026-12-12","validation_status":"REVIEWED_PRIMARY_EVENT"}}
        self.assertLess(rank(e,NOW),rank(r,NOW))
        self.assertEqual(select_cohort([r,e,e],set(),NOW,1)[0]["ticker"],"B")
    def test_comparisons_include_losers_no_same_timestamp(self):
        old=[{"ticker":"A","quote":{"price":5,"currency":"USD","as_of_utc":(NOW-timedelta(days=1)).isoformat()}}]
        new=[{"ticker":"A","quote":{"price":4,"currency":"USD","as_of_utc":NOW.isoformat()}}]
        self.assertEqual(compare_observations(old,new)[0]["observed_price_change_pct"],-20)
        self.assertEqual(compare_observations(new,new),[])
        self.assertIsNone(compare_observations(old,new)[0]["realised_return"])
    def test_missing_finance_not_a_buy(self):
        self.assertIsNone(valuation_preview(None,{},{}).get("provisional_research_limit"))
    def test_asx_pointer_not_verified_catalyst(self):
        html='<table><tr><td>03/12/2026</td><td>10:00 AM</td><td>ABC</td><td>Example</td><td>yes</td><td><a href="https://announcements.asx.com.au/example.pdf">Contract award</a></td></tr></table>'
        rows=asx_rows(html,NOW)
        self.assertEqual(rows[0]["ticker"],"ABC.AX")
        self.assertFalse(rows[0]["buy_signal"])
        self.assertEqual(rows[0]["status"],"PRIMARY_FILING_CONTENT_REVIEW_REQUIRED")
    def test_earnings_sensitivity_uses_issued_share_floor_and_no_biotech(self):
        def f(v):return {"value":v,"form":"10-K","currency":"USD","period_end":"2025-12-31"}
        fin={"annual":{k:f(v) for k,v in {"net_income":100,"eps_diluted":1,"diluted_weighted_shares":100,"operating_cash_flow":120,"capex":20}.items()},
             "balance":{"issued_shares":f(110)},"latest_quarter":{}}
        result=valuation_preview(fin,{"price":5,"currency":"USD"},{"sector":"Industrials"})
        self.assertEqual(result["model_denominator_shares"],110)
        self.assertGreater(result["provisional_research_limit"],0)
        self.assertIsNone(valuation_preview(fin,{},{"industry":"biotechnology"})["scenarios"])

    def test_priority_filing_evidence_identity_date_and_unreviewed_passages(self):
        from decision_intelligence_101 import priority_filing_evidence
        class Response:
            text="<p>Liquidity and capital resources. No outstanding debt.</p><p>FDA approval and commercial launch require funding.</p>"
            content=text.encode()
        class Source:
            def __init__(self):self.calls=[]
            def get(self,url,sec=False):
                self.calls.append(url);return Response()
        meta={"cik":12,"tickers":["TEST"],"filings":{"recent":{"form":["10-Q","10-Q"],
              "filingDate":["2026-12-04","2026-11-15"],"accessionNumber":["0000000012-26-000002","0000000012-26-000001"],
              "primaryDocument":["future.htm","quarter.htm"]}}}
        src=Source()
        result=priority_filing_evidence(src,"TEST",12,NOW,meta)
        self.assertEqual(result["status"],"PRIMARY_FILING_RETRIEVED_PASSAGES_NOT_RECONCILED")
        self.assertTrue(result["documents"][0]["passages"]["funding"])
        self.assertEqual(len(result["documents"][0]["sha256"]),64)
        self.assertTrue(src.calls[0].endswith("quarter.htm"))
        self.assertEqual(priority_filing_evidence(src,"OTHER",12,NOW,meta)["status"],"EVIDENCE_UNAVAILABLE")

    def test_latest_session_observation_preserves_regular_and_rejects_wrong_currency(self):
        from decision_intelligence_101 import latest_session_observation
        regular={"price":5,"currency":"USD","as_of_utc":(NOW-timedelta(hours=3)).isoformat(),"source_url":"https://example.test/daily"}
        q={"price":6,"currency":"USD","as_of_utc":(NOW-timedelta(minutes=2)).isoformat(),"source_url":"https://example.test/chart",
           "session":"PRE_MARKET","timestamp_basis":"PROVIDER_ONE_MINUTE_CHART_SAMPLE_NOT_EXECUTABLE_TICK"}
        out=latest_session_observation(regular,{"pre_market":q},NOW)
        self.assertEqual(out["price"],6)
        self.assertEqual(out["regular_market_reference"]["price"],5)
        self.assertIsNone(out["bid"])
        self.assertEqual(latest_session_observation(regular,{"pre_market":dict(q,currency="AUD")},NOW)["price"],5)
        self.assertEqual(latest_session_observation(regular,{"pre_market":dict(q,as_of_utc=(NOW+timedelta(minutes=1)).isoformat())},NOW)["price"],5)
