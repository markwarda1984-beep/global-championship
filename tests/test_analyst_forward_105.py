import unittest
from datetime import datetime, timezone
from dynamic_earnings_92 import analyst_forward_model, forward_review_rows

NOW=datetime(2026,12,8,tzinfo=timezone.utc)
POLICY={'sector_policies':{'NORMALIZED_EARNINGS_AND_DCF':{'earnings_multiples':{'bear':10,'base':14,'bull':18}}},
        'future_issuance_stress':{'bear':.15,'base':.05,'bull':0}}
def fact(start,end,value):
    return {'period_start':start,'period_end':end,'filed':end,'value':value,
        'period_type':'ANNUAL','unit':'USD/shares','currency':'USD','accounting_basis':'US_GAAP',
        'accession':'fixture','source_url':'https://example.com/fixture','is_management_forecast':False}
def fixture():
    record={'ticker':'TEST','metrics':{'eps_diluted':[fact('2024-01-01','2024-12-31',2),fact('2025-01-01','2025-12-31',3)]}}
    row={'ticker':'TEST','currency':'USD','sector_method':'NORMALIZED_EARNINGS_AND_DCF',
         'reconciliation':{'status':'RECONCILED','financial_currency':'USD','ordinary_shares_per_receipt':1,
                           'share_count_basis':'ORDINARY_SHARES','primary_source_url':'https://example.com/fixture',
                           'primary_evidence_hash':'a'*64}}
    return record,row
class AnalystForwardTests(unittest.TestCase):
    def test_actuals_not_guidance(self):
        record,row=fixture()
        v,reason=analyst_forward_model(record,row,POLICY,NOW)
        self.assertIsNone(reason)
        self.assertEqual(v['anchor_eps'],3)
        self.assertAlmostEqual(v['growth_assumptions']['base'],.25)
        self.assertAlmostEqual(v['scenarios']['base'],50)
        self.assertFalse(v['counts_toward_supported_coverage'])
        self.assertFalse(v['buy_signal'])
    def test_currency_and_identity_block(self):
        record,row=fixture();row['currency']='AUD'
        self.assertIsNone(analyst_forward_model(record,row,POLICY,NOW)[0])
        record,row=fixture();record['ticker']='OTHER'
        self.assertIsNone(analyst_forward_model(record,row,POLICY,NOW)[0])
    def test_missing_growth_and_nonpositive_earnings(self):
        record,row=fixture();record['metrics']['eps_diluted'].pop(0)
        self.assertIsNone(analyst_forward_model(record,row,POLICY,NOW)[0])
        record,row=fixture();record['metrics']['eps_diluted'][-1]['value']=-3
        self.assertIsNone(analyst_forward_model(record,row,POLICY,NOW)[0])
    def test_rank_is_not_entry(self):
        record,row=fixture();v,_=analyst_forward_model(record,row,POLICY,NOW)
        row.update(analyst_forward=v,price=20,quote_date='2026-12-07')
        result=forward_review_rows([row],NOW)[0]
        self.assertIsNone(result['entry_limit'])
        self.assertFalse(result['buy_signal'])
        self.assertIn('ANALYST_FORECAST_REQUIRES_INDEPENDENT_REVIEW',result['risk_flags'])
        self.assertLess(result['research_ceiling'],result['scenarios']['base'])
