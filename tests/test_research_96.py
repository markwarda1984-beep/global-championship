import copy
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from dynamic_earnings_92 import forward, guidance_state
from verify_outputs_95 import validate_forward
from opportunity_research_96 import calendar, trial_events, fda_events, collect, point_in_time, fast_entry
from sector_models_96 import assess

NOW=datetime(2026,11,30,tzinfo=timezone.utc)


def evidence(facts):
    return {'issuer':'Test issuer','source_url':'https://issuer.example/results',
        'accession_or_document_id':'document-1','as_of':'2026-11-24','published_at':'2026-11-24',
        'review_status':'PRIMARY_DOCUMENT_FIELDS_RECONCILED','facts':facts,
        'facts_sha256':hashlib.sha256(json.dumps(facts,sort_keys=True).encode()).hexdigest(),
        'source_document_sha256':'1'*64}


class GuidanceValidation(unittest.TestCase):
    def run_case(self,now,mutate=None):
        g=evidence({'ticker':'ADBE','currency':'USD','metric':'GAAP_DILUTED_EPS',
            'per_share_basis':'LISTED_DILUTED_COMMON_SHARE','target_period_end':'2026-11-27','low':18.12,'high':18.17})
        row={'ticker':'ADBE','currency':'USD','sector_method':'NORMALIZED_EARNINGS_AND_DCF'}
        policy={'future_issuance_stress':{},'sector_policies':{'NORMALIZED_EARNINGS_AND_DCF':{'earnings_multiples':{'bear':10,'base':14,'bull':18}}}}
        row['forward']=forward(g,row,{},policy,{},now)[0]
        row['guidance_status']=guidance_state(g,now)
        if mutate:mutate(row)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'settings').mkdir();(root/'reports').mkdir()
            (root/'settings/dynamic_earnings_92.json').write_text(json.dumps(policy))
            (root/'reports/reviewed_guidance_95.json').write_text(json.dumps({'companies':{'ADBE':g}}))
            return validate_forward(root,{'companies':[row]},now)
    def test_active_guidance_checked_without_fixed_model_count(self):
        checks,states=self.run_case(NOW-timedelta(days=3));self.assertIn('ADBE',checks);self.assertEqual(states['ADBE']['status'],'ACTIVE')
    def test_expiry_next_day_does_not_require_fabricated_replacement(self):
        checks,states=self.run_case(NOW);self.assertEqual(checks,{});self.assertEqual(states['ADBE']['status'],'EXPIRED')
    def test_year_rollover_zero_forward_models_allowed(self):
        self.assertEqual(self.run_case(datetime(2027,1,1,tzinfo=timezone.utc))[0],{})
    def test_active_guidance_missing_model_fails(self):
        with self.assertRaises(AssertionError):self.run_case(NOW-timedelta(days=3),lambda r:r.update(forward=None))
    def test_active_eps_and_scenario_tampering_fails(self):
        def tamper(r):r['forward']['scenarios']['base']+=1
        with self.assertRaises(AssertionError):self.run_case(NOW-timedelta(days=3),tamper)
    def test_shared_builder_arithmetic_bug_is_rejected(self):
        from dynamic_earnings_92 import forward as original
        def wrong(*args,**kwargs):
            value,missing=original(*args,**kwargs)
            if value:value['scenarios']['base']+=1
            return value,missing
        # Both build and verification see the same faulty builder. The separate
        # arithmetic check must still catch it.
        import sys
        with patch('dynamic_earnings_92.forward',side_effect=wrong), patch.object(sys.modules[__name__],'forward',side_effect=wrong):
            with self.assertRaises(AssertionError):self.run_case(NOW-timedelta(days=3))
    def test_expired_guidance_cannot_keep_forward(self):
        with self.assertRaises(AssertionError):self.run_case(NOW,lambda r:r.update(forward={'scenarios':{'base':100}}))
    def test_expired_flag_required(self):
        with self.assertRaises(AssertionError):self.run_case(NOW,lambda r:r.update(guidance_status={'status':'ACTIVE'}))


class IndependentResearch(unittest.TestCase):
    def test_calendar_boundaries_overlap_but_remain_independent(self):
        events=[{'event_id':str(d),'event_date':(NOW.date()+timedelta(days=d)).isoformat()} for d in (-1,0,14,15,30,31)]
        self.assertEqual([x['event_id'] for x in calendar(events,14,NOW)],['0','14'])
        self.assertEqual([x['event_id'] for x in calendar(events,30,NOW)],['0','14','15','30'])
    def test_trial_estimate_never_called_readout_or_fda(self):
        study={'protocolSection':{'identificationModule':{'nctId':'NCT12345678'},'statusModule':{'primaryCompletionDateStruct':{'date':'2026-12-10','type':'ESTIMATED'}}}}
        out=trial_events({'studies':[study]},NOW);self.assertFalse(out[0]['date_is_readout_or_fda_decision'])
        study['protocolSection']['statusModule']['primaryCompletionDateStruct']['date']='2026-12'
        self.assertEqual(trial_events({'studies':[study]},NOW),[])
    def test_fda_meeting_not_approval(self):
        out=fda_events('<table><tr><td>December 10, 2026</td><td>Oncology committee</td></tr></table>',NOW)
        self.assertEqual(len(out),1);self.assertEqual(out[0]['validation_status'],'MEETING_DATE_NOT_APPROVAL_OR_PDUFA')
    def test_fda_page_updated_date_is_not_a_meeting(self):
        self.assertEqual(fda_events('<article>Advisory Committee Calendar Content current as of: 11/30/2026</article>',NOW),[])
    def test_all_primary_news_failures_try_alternative_provider(self):
        calls=[]
        def fetch(url,params):
            calls.append(url)
            if 'google' in url:raise OSError('unavailable')
            if 'bing' in url:return '<rss><channel><item><title>NASDAQ: TEST FDA</title><link>https://example.com/item</link><pubDate>Sun, 29 Nov 2026 12:00:00 GMT</pubDate></item></channel></rss>'
            if 'clinicaltrials' in url:return '{"studies":[]}'
            return '<html></html>'
        events,leads,health=collect(NOW,fetch)
        self.assertEqual(len(leads),3);self.assertTrue(any('bing' in x for x in calls));self.assertEqual(health['Europe']['google']['status'],'UNAVAILABLE')
    def test_no_future_snapshot_can_enter_missed_opportunity_audit(self):
        snapshots=[{'ticker':'SMMT','observed_at_utc':(NOW+timedelta(seconds=1)).isoformat(),'price':100},
            {'ticker':'SMMT','observed_at_utc':(NOW-timedelta(days=1)).isoformat(),'price':1}]
        result=point_in_time('SMMT',snapshots,NOW);self.assertEqual(result['snapshot_count_before_cutoff'],1)
        self.assertEqual(result['latest_pre_cutoff_snapshot']['price'],1);self.assertFalse(result['missed_executable_buy_verified'])
    def test_fast_path_not_blocked_by_comprehensive_valuation(self):
        facts={'ticker':'TEST','cash_runway_months':18,'dilution_reviewed':True,'catalyst_confirmed':True,'downside_reviewed':True}
        packet=evidence(facts);candidate={'ticker':'TEST','quote':{'as_of_utc':NOW.isoformat(),'price':10,'median_daily_dollar_volume':1000000,'spread_pct':.2}}
        self.assertEqual(fast_entry(candidate,packet,NOW)['status'],'READY_FOR_HUMAN_RESEARCH_REVIEW')
        candidate['quote']['as_of_utc']=(NOW+timedelta(seconds=1)).isoformat()
        self.assertIn('FRESH_TIMESTAMPED_QUOTE',fast_entry(candidate,packet,NOW)['missing_inputs'])


class SectorEconomics(unittest.TestCase):
    def test_biotech_probability_and_funding_change_equity_value(self):
        p=evidence({'unrisked_program_npv':1000,'cash':100,'debt':20,'development_cost':80,'shares':10,'currency':'USD','share_basis':'LISTED_COMMON_EQUIVALENT'})
        r=assess('BIOTECH_RNPV',p,NOW);self.assertEqual(r['scenarios'],{'bear':10.,'base':25.,'bull':50.});self.assertIsNone(r['entry_limit'])
    def test_missing_zero_debt_cannot_be_invented(self):
        p=evidence({'project_npv':1000,'cash':100,'remaining_funding':80,'shares':10,'currency':'USD','share_basis':'LISTED_COMMON_EQUIVALENT'})
        r=assess('RESOURCE_PROJECT_NAV',p,NOW);self.assertIsNone(r['scenarios']);self.assertIn('debt',r['missing_inputs'])
    def test_changed_primary_inputs_rejected(self):
        p=evidence({'affo_common':100,'shares':10,'currency':'USD','share_basis':'LISTED_COMMON_EQUIVALENT'});p['facts']['affo_common']=200
        self.assertIsNone(assess('REIT_AFFO',p,NOW)['scenarios'])
