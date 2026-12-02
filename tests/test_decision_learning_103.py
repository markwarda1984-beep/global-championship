import unittest
from datetime import datetime,timezone,timedelta
from decision_learning_103 import append_journal,learning_metrics,archive_nonmaterial

NOW=datetime(2026,12,3,tzinfo=timezone.utc)
class LearningTests(unittest.TestCase):
    def test_predetection_quote_not_backtest_entry(self):
        old={"ticker":"X","quote":{"price":1,"currency":"USD","as_of_utc":(NOW-timedelta(days=1)).isoformat()},"decision":{"classification":"RESEARCH_REQUIRED"}}
        rows=append_journal([], [old],NOW)
        rows=append_journal(rows,[dict(old,quote={"price":2,"currency":"USD","as_of_utc":(NOW+timedelta(days=1)).isoformat()})],NOW+timedelta(days=1))
        m,c=learning_metrics(rows,NOW+timedelta(days=1))
        self.assertEqual(c,[])
        self.assertEqual(m["eligible_executable_backtest_records"],0)
    def test_recorded_event_lead_time_not_market_capture(self):
        rows=append_journal([], [{"ticker":"X","catalyst":{"event_id":"a","event_date":"2026-12-12","validation_status":"REVIEWED_PRIMARY_EVENT"}}],NOW)
        m,_=learning_metrics(rows,NOW)
        self.assertEqual(m["events_observed_before_event_day"],1)
        self.assertEqual(m["median_detection_lead_calendar_days"],9)
    def test_archive_only_stale_nonmaterial_pointer(self):
        row={"lead_id":"x","carried_forward":True,"research_priority":"STANDARD_RESEARCH","published_at_utc":(NOW-timedelta(days=31)).isoformat()}
        active,archive=archive_nonmaterial([], [row,dict(row,lead_id="y",catalyst={"event_date":"2026-12-12"})], NOW)
        self.assertEqual(len(archive),1);self.assertEqual(active[0]["lead_id"],"y")
