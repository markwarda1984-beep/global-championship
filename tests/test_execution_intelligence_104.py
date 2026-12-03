import unittest
from datetime import datetime,timezone,timedelta
from execution_intelligence_104 import observed_crossing, completion, replay, priority_key

class Execution104Tests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,3,5,tzinfo=timezone.utc)
        self.rule=(40,"<","USD")
    def quote(self,price,minutes=0,currency="USD"):
        return {"price":price,"currency":currency,"as_of_utc":(self.now-timedelta(minutes=minutes)).isoformat(),"source_url":"https://example.test"}
    def test_crossing_is_persistent_and_strict(self):
        a,status=observed_crossing({},self.quote(40,2),self.rule,self.now)
        self.assertEqual(status,"ABOVE_LIMIT")
        b,status=observed_crossing(a,self.quote(39,1),self.rule,self.now)
        self.assertEqual(status,"CROSSED_INTO_REVIEW")
        c,status=observed_crossing(b,self.quote(38,1),self.rule,self.now)
        self.assertEqual(status,"DUPLICATE_OR_OUT_OF_ORDER")
        self.assertEqual(c,b)
        c,status=observed_crossing(b,self.quote(41),self.rule,self.now)
        self.assertEqual(status,"CROSSED_ABOVE_LIMIT")
        self.assertEqual(c["last_crossing"],b["last_crossing"])
    def test_stale_wrong_currency_and_missing_do_not_reset(self):
        a,_=observed_crossing({},self.quote(41,2),self.rule,self.now)
        for q in (self.quote(30,1500),self.quote(30,1,"AUD"),{},self.quote(float("nan"),1)):
            b,status=observed_crossing(a,q,self.rule,self.now)
            self.assertEqual(a,b)
            self.assertEqual(status,"MISSING_STALE_OR_UNVERIFIED_SAMPLE")
    def test_research_preview_is_not_validated(self):
        row={"ticker":"TEST","quote":self.quote(4),"decision":{"conditional_research_limit":5},"financials":{}}
        d=completion(row,self.now)
        self.assertEqual(d["decision"],"NO_ENTRY_EVIDENCE_BLOCKED")
        self.assertIsNone(d["validated_entry_limit"])
        self.assertFalse(d["buy_signal"])
    def test_earliest_verified_event_priority(self):
        early={"ticker":"Z","outside_original_200":True,"catalyst":{"validation_status":"REVIEWED_PRIMARY_EVENT","event_date":"2026-12-12"}}
        late={"ticker":"A","outside_original_200":True,"catalyst":{"validation_status":"REVIEWED_PRIMARY_EVENT","event_date":"2026-12-22"}}
        self.assertLess(priority_key(early,self.now),priority_key(late,self.now))
    def test_replay_includes_loss_not_fake_profit(self):
        def r(px,minutes):
            q=self.quote(px,minutes)
            return dict(ticker="TEST",observed_at_utc=q["as_of_utc"],quote_at_utc=q["as_of_utc"],price=px,currency="USD",decision="RESEARCH_REQUIRED")
        out=replay([r(10,2),r(8,1)])
        self.assertEqual(out[0]["observed_change_pct"],-20)
        self.assertIsNone(out[0]["actual_return"])

    def test_historical_breach_survives_recovered_quote_and_missing_next_report(self):
        import tempfile,json
        from pathlib import Path
        from execution_intelligence_104 import run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            bridge=root/"reports/bridge"
            bridge.mkdir(parents=True)
            path=bridge/"priority_quotes_001.json"
            path.write_text(json.dumps({"rows":[{"ticker":"HPE","currency":"USD","price":46,
                "daily_bar_source":{"low_30d":37.04,"quote_date":"2026-12-02",
                "low_basis":"UNADJUSTED_DAILY_INTRADAY_LOW"}}]}))
            a=run(root,self.now,offline=True)
            self.assertEqual(len(a["historical_breaches"]),1)
            breach=next(iter(a["historical_breaches"].values()))
            self.assertEqual(breach["lowest_observed"],37.04)
            self.assertIsNone(breach["exact_crossing_time"])
            self.assertFalse(breach["execution_verified"])
            self.assertEqual(a["new_threshold_events"],[])
            path.unlink()
            b=run(root,self.now+timedelta(hours=1),offline=True)
            self.assertEqual(a["historical_breaches"],b["historical_breaches"])

    def test_105_interval_recovery_and_duplicate_suppression(self):
        from research_intelligence_105 import interval_events
        t=(self.now-timedelta(minutes=10)).timestamp()
        p={"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"},"timestamp":[t],
            "indicators":{"quote":[{"low":[37],"high":[43],"close":[42]}]}}]}}
        state,events=interval_events(p,"HPE","USD",self.now)
        self.assertEqual(len(events),1)
        self.assertTrue(events[0]["recovered_by_close"])
        self.assertFalse(events[0]["execution_verified"])
        _,again=interval_events(p,"HPE","USD",self.now,state)
        self.assertEqual(again,[])
    def test_105_calendars_and_break_even(self):
        from research_intelligence_105 import calendars,binary_break_even
        c={"ticker":"TEST","event_date":"2026-12-17","validation_status":"REVIEWED_PRIMARY_EVENT","source_url":"https://example.test"}
        out=calendars([c,c],self.now)
        self.assertEqual(len(out["7"]),0)
        self.assertEqual(len(out["14"]),1)
        self.assertAlmostEqual(binary_break_even(10,5,20,1),.4)
        self.assertIsNone(binary_break_even(10,12,20))

    def test_105_empty_bars_force_provider_failover(self):
        from research_intelligence_105 import interval_events
        with self.assertRaisesRegex(ValueError,"NO_VALID_COMPLETED"):
            interval_events({"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"}}]}},"HPE","USD",self.now)

    def test_105_prior_breach_recovery_is_reported(self):
        from research_intelligence_105 import interval_events
        t=(self.now-timedelta(minutes=10)).timestamp()
        payload={"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"},"timestamp":[t],
            "indicators":{"quote":[{"low":[41],"high":[43],"close":[42]}]}}]}}
        prior={"cursor":(self.now-timedelta(minutes=15)).isoformat(),"states":{"40":True}}
        state,events=interval_events(payload,"HPE","USD",self.now,prior)
        self.assertEqual(events[0]["status"],"INTERVAL_RECOVERY_REVIEW")
        self.assertFalse(state["states"]["40"])

    def test_105_missing_validated_limit_is_explicit(self):
        q=dict(self.quote(4),bid=3.99,ask=4.01)
        decision=completion({"ticker":"TEST","quote":q,"decision":{},"financials":{"source_document_sha256":"test"}},self.now)
        self.assertIn("VALIDATED_ENTRY_LIMIT_NOT_AVAILABLE",decision["blockers"])
        self.assertFalse(decision["buy_signal"])

    def test_105_interval_history_persists_offline(self):
        import tempfile,json
        from pathlib import Path
        from execution_intelligence_104 import run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"reports/execution_104/execution_intelligence_104.json"
            path.parent.mkdir(parents=True)
            event={"ticker":"HPE","status":"INTERVAL_REVIEW_BREACH","execution_verified":False}
            path.write_text(json.dumps({"interval_event_history":[event]}))
            report=run(root,self.now,offline=True)
            self.assertEqual(report["interval_event_history"],[event])
            self.assertIn("DUG.AX",[a["ticker"] for a in report["audit_summary"]])
            self.assertFalse(report["valuation_completion_required"])
