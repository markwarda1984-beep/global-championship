import json
from collections import Counter
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from championship_60 import scenario_values, DEFAULT_ASSUMPTIONS
from championship_90 import evidence_record
from championship_110 import calendar_rows, indexed, read
from research_111 import signals, closed_reviews
from research_integrity import range_fields, improves, earnings_lead
from global_expansion_97 import security_class, global_historical_model

NOW = datetime(2027,1,1,22,tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


class Integrity(unittest.TestCase):
    def test_moves(self):
        for value in [23799999999900,7249999999900,-99,True,float('inf')]:
            signal = signals({},dict(change_from_range_start_pct=value))
            self.assertIsNone(signal['move'])
            self.assertTrue(signal['move_review'])
        self.assertAlmostEqual(range_fields(110,100)['change_from_range_start_pct'],10)
        for reference in [1e-250,1e-320,False,0]:
            json.dumps(range_fields(50,reference),allow_nan=False)
            self.assertIn('move_review',range_fields(50,reference))

    def test_quote_identity(self):
        old=dict(price=20,as_of_utc='2026-12-31')
        new=dict(old,currency='USD')
        self.assertTrue(improves(old,new))
        self.assertFalse(improves(old,dict(new,price=21)))
        self.assertFalse(improves(old,dict(new,as_of_utc='2026-12-30')))
        self.assertFalse(improves(new,dict(new,currency='AUD',as_of_utc='2027-01-01')))
        self.assertEqual(security_class('MEDALLION TRUST SERIES 2024',asx=True),'DEBT_SECURITY')
        self.assertEqual(security_class('PROPERTY TRUST',asx=True),'EQUITY')

    def test_issuer(self):
        event=next(r for r in read(ROOT/'settings/catalyst_events_96.json')['events']
                   if r['facts']['event_id']=='PCYO-Q1FY27-20270107')
        self.assertTrue(evidence_record(event,NOW,180))
        text='(NASDAQ Capital Market: PCYO) will release results on Thursday, January 7, 2027'
        lead=earnings_lead(text,NOW)
        self.assertEqual(lead['event_date'],event['facts']['event_date'])
        self.assertFalse(lead['buy_signal'])
        self.assertIsNone(earnings_lead(text+' (NYSE: ABC)',NOW))
        self.assertIsNone(earnings_lead(text.replace('2027','2026'),NOW))

    def test_calendar(self):
        with TemporaryDirectory() as tmp:
            part='catalysts_90d.part000.json'
            meta=dict(published_at_utc=NOW.isoformat(),parts=[part],record_count=1)
            path=Path(tmp)/part
            self.assertFalse(calendar_rows(path.parent,meta,NOW))
            path.write_text(json.dumps(dict(published_at_utc=NOW.isoformat(),events=[1])))
            self.assertEqual(calendar_rows(path.parent,meta,NOW),[1])
            self.assertFalse(calendar_rows(path.parent,dict(meta,record_count=2),NOW))

    def test_only_matching_year_ends(self):
        income=[dict(year_end=str(y)+'-12-31',net_income=10) for y in range(2022,2026)]
        eq=[dict(end=i['year_end'],value=100) for i in income]
        eq.append(dict(end='2026-09-30',value=400))
        row=dict(latest_share_count=dict(value=10,end='2026-09-30'),
                 annual_facts=dict(equity=eq,shares=[dict(end='2025-12-31',value=10)]))
        def model():
            return scenario_values('BANK_INSURER_JUSTIFIED_BOOK',income,row,DEFAULT_ASSUMPTIONS,NOW)
        self.assertEqual(model()[1]['book_value_per_share_primary'],10)
        eq.pop(3)
        self.assertFalse(model()[0])

    def test_closed_research_never_becomes_a_plan(self):
        row=dict(ticker='ABC',price=10,currency='USD',as_of='2026-12-30',signals={},
                 quote_gap='latest_close_over_24h',decision='DATA UNAVAILABLE',current=False,
                 historical=dict(source='https://data.sec.gov/',base=15,bear=8))
        reviews=closed_reviews([row,dict(row,hold=True),dict(row,decision='REJECT'),
                                dict(row,current=True),dict(row,signals=dict(move_review='check'))])
        self.assertEqual(len(reviews),1)
        self.assertFalse(reviews[0]['buy_signal'])
        self.assertIsNone(reviews[0]['entry_limit'])

    def test_replay(self):
        folder=ROOT/'reports/global'
        coverage=read(folder/'coverage.json')
        if not coverage:
            self.skipTest('No published snapshot')
        stamp=coverage['published_at_utc']
        stocks={r['ticker']:r for r in indexed(folder,'screen',stamp)}
        issuers=Counter(str(r['cik']) for r in stocks.values() if r.get('cik'))
        quotes={}
        for r in stocks.values():
            if r['security_type']=='EQUITY':
                quotes[r['ticker']]=r.get('quote') or {}
        blocked=recovered=0
        for name in ['valuation_500','valuation_recovery']:
            for r in indexed(folder,name,stamp):
                gaps=(r.get('historical_model') or {}).get('missing_inputs') or []
                if 'EQUITY_YEAR_COMPARABILITY_UNVERIFIED' not in gaps:
                    continue
                blocked+=1
                stock=stocks[r['ticker']]
                identity=dict(stock,issuer_listed_tickers=issuers[str(stock.get('cik'))])
                result=global_historical_model(identity,r.get('primary_research') or {},
                    quotes.get(r['ticker'],{}),datetime.fromisoformat(stamp),DEFAULT_ASSUMPTIONS)
                self.assertIsNone(result['entry_limit'])
                recovered+=int(result['counts_toward_supported_coverage'])
        print('Integrity replay: equities, previously blocked banks, recovered scenarios, quarantined moves',
              len(quotes),blocked,recovered,sum(bool(signals({},q)['move_review']) for q in quotes.values()))
