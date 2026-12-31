import unittest
from datetime import datetime,timezone
from decisions_120 import annual_check,route,observe
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import timedelta

class Check(unittest.TestCase):
    def test_large_live_batch_keeps_evidence(self):
        from execution_intelligence_104 import compact_execution_report, restore_execution_state
        import json
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            rows=[dict(ticker=str(i), disposition='EVIDENCE_BLOCKED',blockers=['x'*1200]) for i in range(100)]
            raw=compact_execution_report(out,dict(published_at_utc='2027-01-01T00:00:00+00:00',
                                                  global_model_priority_decisions=rows))
            self.assertLess(len(raw),100000)
            self.assertEqual(restore_execution_state(out,json.loads(raw))['global_model_priority_decisions'],rows)

    def test_prospective_moves(self):
        with TemporaryDirectory() as tmp:
            now=datetime(2027,1,1,tzinfo=timezone.utc)
            row=dict(ticker='T',currency='USD',price=100,signals=dict(cik=1,exchange='NYSE'),
                     as_of=now.isoformat(),current=True,decision='CONDITIONAL BUY',reviewed=True)
            def check(day,price):
                ts=now+timedelta(days=day)
                return observe(Path(tmp),dict(inputs_current=True),[dict(row,as_of=ts.isoformat(),price=price)],ts)['new_sample_flags']
            self.assertEqual([check(0,100),check(1,89),check(2,88),check(3,111)],[0,1,0,1])

    def test_matched_facts(self):
        now=datetime(2027,1,1,tzinfo=timezone.utc)
        row=dict(cik=12,ticker='T')
        f=dict(accession='x',unit='USD',form='10-K',start='2025-01-01',end='2025-12-31',filed='2026-02-01')
        facts={k:[dict(f,value=v)] for k,v in [('operating_cash_flow',10),('capex',2),('net_income',5)]}
        series=dict(row,observed_utc=now.isoformat(),annual_facts=facts,
                    source_url='https://data.sec.gov/a',evidence_hash_sha256='a'*64)
        self.assertEqual(annual_check(series,row,now)['fcf_usd'],8)
        self.assertIn('gap',annual_check(series,dict(row,cik=13),now))
        facts['capex'][0]['accession']='y'
        self.assertIn('gap',annual_check(series,row,now))
        facts['capex'][0].update(accession='x',filed='2027-01-02')
        self.assertIn('gap',annual_check(series,row,now))

    def test_sector_routes(self):
        for industry,method in [('Major Banks','BANK_RESIDUAL_INCOME'),('Oil & Gas Production','RESOURCE_PROJECT_NAV'),
                                ('Metal Mining','RESOURCE_PROJECT_NAV'),('REIT','REIT_AFFO'),('Biotechnology','BIOTECH_RNPV')]:
            self.assertEqual(route(dict(industry=industry)),method)
        self.assertIsNone(route(dict(industry='Software')))
