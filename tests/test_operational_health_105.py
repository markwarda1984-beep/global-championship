import unittest
from datetime import datetime, timezone, timedelta
from operational_health_105 import input_vintage, quote_reference, recovery_accountability, gdelt_rows, supplemental_sources
import json
NOW=datetime(2026,12,9,tzinfo=timezone.utc)
class OperationalHealth(unittest.TestCase):
    def test_vintage(self):
        self.assertEqual(input_vintage({},NOW,60)["status"],"MISSING_TIMESTAMP")
        self.assertEqual(input_vintage({"published_at_utc":(NOW-timedelta(hours=2)).isoformat()},NOW,3600)["status"],"STALE_INPUT")
        self.assertEqual(input_vintage({"published_at_utc":(NOW+timedelta(seconds=1)).isoformat()},NOW,60)["status"],"FUTURE_TIMESTAMP")
    def test_threshold_strict_and_history(self):
        q={"price":40,"currency":"USD","as_of_utc":NOW.isoformat(),"source_url":"https://example.com","prior_5_session_low":39}
        r=quote_reference("HPE",q,(40,"<","USD"),NOW)
        self.assertFalse(r["threshold_met"]);self.assertTrue(r["prior_5_session_breach"])
        self.assertEqual(r["broker_spread_status"],"NOT_VERIFIED")
        self.assertIsNone(quote_reference("HPE",dict(q,currency="AUD"),(40,"<","USD"),NOW)["threshold_met"])
    def test_provider_seen_does_not_mean_delivered(self):
        e={"event_id":"e","phase":"EARLY_TURN","bar_completed_at_utc":(NOW-timedelta(hours=1)).isoformat(),"aud_close":100}
        a=recovery_accountability([],{"recovery_replay":{"events":[e]}},NOW)
        b=recovery_accountability(a,{},NOW+timedelta(hours=1))
        self.assertEqual(a,b);self.assertEqual(a[0]["alert_delivery_status"],"UNVERIFIED")
        self.assertFalse(a[0]["historical_execution_verified"])
    def test_index_seen_time_not_publication(self):
        x={"articles":[{"url":"https://example.com/a","title":"News","seendate":"20261208T230000Z"}]}
        r=gdelt_rows(json.dumps(x),"Europe",NOW,lambda s:[])[0]
        self.assertIsNone(r["published_at_utc"]);self.assertFalse(r["buy_signal"])
    def test_social_never_enters_financial_news(self):
        def fetch(url,params):return "<rss/>"
        def parse(body,region,provider,now):
            return [{"title":"test","source_url":"https://example.com","provider":provider}]
        health={k:{"google":{"count":1}} for k in ("Americas","Europe","Asia_Pacific")}
        news,status,social,social_status=supplemental_sources(NOW,fetch,parse,lambda s:[],health)
        self.assertTrue(news and social);self.assertEqual(len(social_status),5)
        self.assertTrue(all(x["validation_status"].startswith("PUBLIC_SEARCH_INDEX") for x in social))
        self.assertFalse(any(x.get("validation_status","").startswith("PUBLIC_SEARCH_INDEX") for x in news))


    def test_openfda_filters_each_submission_and_never_invents_release_time(self):
        from operational_health_105 import approved_action_leads
        data={"results":[{"application_number":"NDA123456","sponsor_name":"Example",
            "submissions":[{"submission_type":"SUPPL","submission_number":"1","submission_status":"AP","submission_status_date":"20261201"},
                           {"submission_type":"ORIG","submission_number":"2","submission_status":"AP","submission_status_date":"20250101"},
                           {"submission_type":"ORIG","submission_number":"3","submission_status":"CR","submission_status_date":"20261201"}]}]}
        rows=approved_action_leads(data,NOW)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["action_date"],"2026-12-01")
        self.assertIsNone(rows[0]["published_at_utc"])
        self.assertFalse(rows[0]["buy_signal"])
