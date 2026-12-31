import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import championship_110 as c

NOW = datetime(2026, 12, 31, 3, tzinfo=timezone.utc)
TS = NOW.isoformat()


class GlobalTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        folder = self.root / 'global'
        folder.mkdir()
        def put(name, **data):
            (folder/(name+'.json')).write_text(json.dumps(dict(published_at_utc=TS, **data)))
        put('coverage', screened_count=3, full_universe_screened=True,
            instrument_classification={'screen_by_security_type': {'EQUITY': 2}})
        quote = dict(price=10, currency='USD', as_of_utc=TS)
        stocks = [dict(ticker=t, security_type=k, quote=quote)
                  for t,k in [('OLD','EQUITY'),('NEW','EQUITY'),('FUND','ETF')]]
        model = dict(counts_toward_supported_coverage=True, financial_observed_utc=TS,
                     currency='USD', source_url='https://data.sec.gov/a', evidence_hash_sha256='a'*64,
                     scenarios=dict(bear=8,base=20,bull=24))
        for name, rows in [('screen', stocks), ('valuation_500', []),
                           ('valuation_recovery', [dict(ticker='NEW', historical_model=model)])]:
            put(name, parts=[name+'.000.json'], record_count=len(rows))
            put(name+'.000', rows=rows)
        self.run_data = dict(published_at_utc=TS, input_vintages={
            k:dict(published_at_utc=TS) for k in ('global','bridge','opportunities')})
        self.plan = dict(ticker='NEW', disposition='CONDITIONAL_ENTRY', currency='USD', price=10,
                         entry_limit=11, max_aud_allocation=100, orders_enabled=False,
                         quote_at_utc=TS, quote_source='https://example.org')

    def test_rotation(self):
        report = c.publish(self.root, self.run_data, NOW)
        self.assertEqual(report['equity_count'], 2)
        self.assertEqual(report['top10'][0]['ticker'], 'NEW')
        self.assertEqual(report['top10'][0]['decision'], 'FURTHER RESEARCH')
        self.assertEqual(report['decisions']['UNSCREENED FOR DECISION'], 1)
        self.assertFalse(report['alerts'])

    def test_delivery(self):
        self.run_data['global_model_priority_decisions'] = [self.plan]
        report = c.publish(self.root, self.run_data, NOW)
        self.assertEqual(report['alerts'][0]['delivery'], 'UNVERIFIED')
        self.assertFalse(report['orders_enabled'])
        report = c.publish(self.root, self.run_data, NOW+timedelta(hours=2))
        self.assertFalse(report['alerts'])

    def test_conflict_and_cap(self):
        for rows in [[self.plan, dict(disposition='NO_BUY_PRICE')], [dict(self.plan, max_aud_allocation=1001)],
                     [dict(self.plan, price=12)], [dict(self.plan, currency='AUD')]]:
            result = c.classify(rows, 'USD', NOW, True)
            self.assertEqual(result[0], 'REJECT' if len(rows)==2 else 'FURTHER RESEARCH')
            self.assertFalse(result[2])

    def test_stale_veto_and_rotated_out(self):
        self.run_data['input_vintages']['opportunities']={}
        self.run_data['global_model_priority_decisions']=[dict(ticker='NEW',disposition='NO_BUY_ON_CASHFLOW')]
        for i in range(2):
            report=c.publish(self.root,self.run_data,NOW+timedelta(minutes=i))
            self.assertFalse(report['inputs_current'])
            self.assertEqual(report['decisions']['REJECT'],1)
            self.assertEqual(report['top10'],[])
            self.assertNotIn('NEW',c.read(self.root/'execution_104/research_111.json')['top100'])
            self.run_data['global_model_priority_decisions']=[]

    def test_wait_uses_reviewed_limit_only(self):
        d=dict(self.plan,disposition='NO_BUY_ABOVE_REVIEWED_LIMIT',entry_limit=9)
        self.assertEqual(c.classify([d],'USD',NOW,False)[0],'WAIT FOR PRICE')
        self.assertEqual(c.classify([dict(d,entry_limit=None)],'USD',NOW,False)[0],'REJECT')

    def test_conflicting_screen_blocks_plan(self):
        self.run_data['global_model_priority_decisions']=[dict(self.plan,price=8)]
        self.assertFalse(c.publish(self.root,self.run_data,NOW)['alerts'])

    def test_mixed(self):
        path = self.root/'global/screen.000.json'
        path.write_text(path.read_text().replace('2026-', '2025-'))
        with self.assertRaises(ValueError):
            c.publish(self.root, self.run_data, NOW)

    def test_reviewed_event(self):
        row = dict(ticker='OLD', event_date='2027-01-02', source_url='https://example.org')
        self.assertFalse(c.events([row], NOW))
        row['validation_status']='REVIEWED_PRIMARY_EVENT'
        self.assertEqual(c.events([row], NOW)['OLD']['days'], 2)

    def test_tracking(self):
        prior = c.publish(self.root, self.run_data, NOW)['tracking']
        later = dict(ticker='NEW', price=12, currency='USD', current=True,
                     as_of=(NOW+timedelta(hours=1)).isoformat())
        history = c.follow_up(prior, [], TS, NOW+timedelta(hours=1), [later])
        self.assertEqual(history[0]['peak_pct'], 20)
        self.assertIn('miss_review_at', history[0])

    def test_industries(self):
        self.assertEqual(c.sector_method(dict(industry='Major Banks', sector='Finance')), 'BANK_INSURER_JUSTIFIED_BOOK')
        self.assertEqual(c.sector_method(dict(industry='Aluminum', sector='Basic Materials')), 'FULL_CYCLE_NORMALIZED_EARNINGS')
        self.assertIsNone(c.sector_method(dict(industry='Biotechnology', sector='Health Care')))

    def test_published_snapshot_if_present(self):
        reports = Path(__file__).resolve().parents[1]/'reports'
        if not (reports/'global/coverage.json').exists():
            self.skipTest('No published snapshot')
        coverage = c.read(reports/'global/coverage.json')
        execution = c.read(reports/'execution_104/execution_intelligence_104.json', {})
        stamp, _, rows = c.rank(reports, execution, datetime.fromisoformat(coverage['published_at_utc']))
        self.assertEqual(len(rows), coverage['instrument_classification']['screen_by_security_type']['EQUITY'])
        print('11.0 replay', stamp, len(rows), 'equities', sum(bool(r['historical']) for r in rows), 'scenarios')
