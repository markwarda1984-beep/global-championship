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
        self.assertTrue({'Americas','Europe','Asia_Pacific'} <= {x['region'] for x in leads});self.assertTrue(all(x['provider']=='bing' for x in leads));self.assertTrue(any('bing' in x for x in calls));self.assertEqual(health['Europe']['google']['status'],'UNAVAILABLE')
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


from research_priority_96 import ticker_pointers, upcoming_candidates, prioritize_queue

PRIORITY_NOW = datetime(2026, 11, 30, 20, tzinfo=timezone.utc)

class ResearchPriorityTests(unittest.TestCase):
    def test_headline_pointer_preserved_but_not_verified(self):
        self.assertEqual(ticker_pointers('Vertex Pharmaceuticals (VRTX) FDA update (FDA)'), ['VRTX'])
        self.assertEqual(ticker_pointers('NASDAQ: VRTX and (VRTX)'), ['VRTX'])
        self.assertEqual(ticker_pointers('Binary events in biotech (FDA) (PDUFA)'), [])

    def test_existing_candidate_retains_quote_and_earliest_event(self):
        events = [{'ticker':'TEST','event_id':str(d),'event_date':d,'validation_status':'REVIEWED_PRIMARY_EVENT'} for d in ('2026-12-20','2026-12-05')]
        result = upcoming_candidates([{'ticker':'TEST','quote':{'price':10}}], events, PRIORITY_NOW)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['quote']['price'],10)
        self.assertEqual(result[0]['catalyst']['event_date'],'2026-12-05')

    def test_urgent_order_and_no_buy_promotion(self):
        rows = [{'ticker':'LATER','status':'RESEARCH_REQUIRED','buy_signal':False,'catalyst':{'event_date':'2026-12-27','validation_status':'REVIEWED_PRIMARY_EVENT'}},
                {'ticker':'SOON','status':'RESEARCH_REQUIRED','buy_signal':False,'catalyst':{'event_date':'2026-12-12','validation_status':'REVIEWED_PRIMARY_EVENT'}}]
        leads = [{'lead_id':'x','title':'Vertex (VRTX) FDA update','ticker_pointers':['VRTX'],'published_at_utc':'2026-11-28T01:12:33+00:00','source_url':'https://example.com','region':'Americas'}]
        out = prioritize_queue(rows,leads,PRIORITY_NOW)
        self.assertEqual([r['ticker'] for r in out],['SOON',None,'LATER'])
        self.assertEqual(out[0]['status'],'RESEARCH_REQUIRED')
        self.assertEqual(out[1]['ticker_pointers'],['VRTX'])
        self.assertEqual(out[1]['headline'],leads[0]['title'])
        self.assertEqual(out[1]['research_priority'],'URGENT_RESEARCH')
        self.assertTrue(all(not r['buy_signal'] for r in out))

    def test_old_or_future_news_and_generic_headlines_not_urgent(self):
        for stamp,pointers in [('2026-11-01T00:00:00+00:00',['VRTX']),('2026-12-01T00:00:00+00:00',['VRTX']),('2026-11-30T00:00:00+00:00',[])]:
            lead={'lead_id':'x','title':'FDA update','ticker_pointers':pointers,'published_at_utc':stamp,'source_url':'https://example.com'}
            self.assertEqual(prioritize_queue([], [lead], PRIORITY_NOW)[0]['research_priority'],'STANDARD_RESEARCH')

    def test_rss_parser_preserves_parenthesized_pointer(self):
        from opportunity_research_96 import rss_leads
        xml = '<rss><channel><item><title>Vertex (VRTX) FDA update</title><link>https://example.com/item</link><pubDate>Sun, 29 Nov 2026 12:00:00 GMT</pubDate></item></channel></rss>'
        leads = rss_leads(xml, 'Americas', 'test', PRIORITY_NOW)
        self.assertEqual(leads[0]['ticker_pointers'], ['VRTX'])
        self.assertFalse(leads[0]['buy_signal'])


class PrimaryRelease105Tests(unittest.TestCase):
    def test_intuit_annual_gaap_not_quarter_or_adjusted(self):
        from guidance_95 import extract_primary_release
        body=b'<p>Full Year Fiscal 2027 Guidance GAAP Non-GAAP FY27 Change FY27 Change Diluted Earnings Per Share $20.12 to $20.36 22% to 24% $22.88 to $23.12 23% to 24%</p><p>Twelve Months Ending July 31, 2027</p>'
        now=datetime(2026,12,3,tzinfo=timezone.utc)
        r=extract_primary_release('INTU',body,now)
        self.assertEqual(r['facts']['low'],20.12);self.assertEqual(r['facts']['high'],20.36)
        self.assertIsNone(extract_primary_release('INTU',body.replace(b'Full Year',b'Second Quarter'),now))
        self.assertIsNone(extract_primary_release('INTU',body,datetime(2027,8,1,tzinfo=timezone.utc)))
    def test_salesforce_annual_column_and_gaap_bridge(self):
        from guidance_95 import extract_primary_release
        body=b'<p>per share reconciliation of GAAP diluted net income per share to non-GAAP diluted net income per share guidance for the next quarter and the full year: Fiscal 2027 Q4 FY27 GAAP diluted net income per share range(1)(2) $1.42 - $1.44 $10.63 - $10.65 Non-GAAP diluted net income per share(2) $3.39 - $3.41 $17.31 - $17.33 year ended January 31, 2027</p>'
        now=datetime(2026,12,3,tzinfo=timezone.utc)
        r=extract_primary_release('CRM',body,now)
        self.assertEqual(r['facts']['low'],10.63);self.assertEqual(r['facts']['high'],10.65)
        self.assertIsNone(extract_primary_release('CRM',body.replace(b'17.33',b'17.99'),now))


class SpecialistDecisionTests(unittest.TestCase):
    def test_reviewed_hotel_reit_packet_is_not_just_a_generic_blocker(self):
        import json
        from pathlib import Path
        from sector_models_96 import assess, specialist_decision
        root=Path(__file__).resolve().parents[1]
        packet=json.loads((root/'settings/sector_packets_96.json').read_text())['companies']['CLDT']
        now=datetime(2026,12,9,6,tzinfo=timezone.utc)
        model=assess(packet['method'],packet['evidence'],now)
        self.assertIsNotNone(model['scenarios'])
        self.assertAlmostEqual(model['scenarios']['bear'],7.1486,places=4)
        self.assertAlmostEqual(model['scenarios']['bull'],13.2530,places=4)
        q={'price':16.37,'currency':'USD','as_of_utc':now.isoformat(),'source_url':'https://example.com'}
        decision=specialist_decision('CLDT',model,q,now)
        self.assertEqual(decision['disposition'],'NO_BUY_ON_MODELED_SECTOR_ECONOMICS')
        self.assertIsNone(decision['entry_limit'])
        self.assertFalse(decision['buy_signal'])
        q['price']=5
        decision=specialist_decision('CLDT',model,q,now)
        self.assertEqual(decision['disposition'],'EVIDENCE_BLOCKED')
        self.assertIsNone(decision['entry_limit'])
        q['currency']='AUD'
        self.assertIn('TIMESTAMPED_SAME_CURRENCY_QUOTE',specialist_decision('CLDT',model,q,now)['blockers'])
        self.assertIsNone(assess(packet['method'],packet['evidence'],datetime(2027,1,1,tzinfo=timezone.utc))['scenarios'])

    def test_reviewed_specialist_can_reach_manual_conditional_entry(self):
        from sector_models_96 import specialist_decision
        from unittest.mock import patch
        now=datetime(2026,12,9,6,tzinfo=timezone.utc)
        model={'method':'REIT_AFFO','currency':'USD','scenarios':{'bear':6,'base':10,'bull':14}}
        q={'price':7,'currency':'USD','as_of_utc':now.isoformat(),'source_url':'https://example.com'}
        packet={'conditional_research_limit':9,'currency':'USD','scenarios':model['scenarios'],
                'max_aud_allocation':100,'exit_plan':'Review at base','invalidation':'Cash flow falls',
                'blockers':['CONFIRM_BROKER_COSTS']}
        with patch('catalyst_quality_102.reviewed_decision',return_value=packet):
            d=specialist_decision('TEST',model,q,now,{})
        self.assertEqual(d['disposition'],'CONDITIONAL_ENTRY')
        self.assertEqual(d['entry_limit'],8.5)
        self.assertFalse(d['execution_verified'])
        self.assertFalse(d['orders_enabled'])
