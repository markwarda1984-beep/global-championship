import csv
import hashlib
import json
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from championship_110 import verify_ranking
from global_expansion_97 import quotes, renewal_batch


class RecoveryTests(unittest.TestCase):
    def test_renewals(self):
        now=datetime.now(timezone.utc)
        rows=[dict(ticker=t,cik=1) for t in 'ABCDE']
        prior={r['ticker']:dict(primary_research=dict(series=dict(cik=1,
            observed_utc=(now-timedelta(days=8)).isoformat()))) for r in rows}
        prior['B']['historical_model']=dict(counts_toward_supported_coverage=True)
        prior['C']['last_attempt_at_utc']=now.isoformat()
        prior['D']['primary_research']['series']['observed_utc']=now.isoformat()
        prior['E']['primary_research']['series']['cik']=2
        self.assertEqual([r['ticker'] for r in renewal_batch(rows,prior,now,80)],['B','A'])

    def test_bulk_recovery_before_individual(self):
        now=datetime.now(timezone.utc)
        calls=[]
        class Provider:
            def get(self,url,ttl):
                calls.append(url)
                if 'interval=5m' not in url:
                    raise RuntimeError('unavailable')
                meta=dict(symbol='ABC',currency='USD',regularMarketPrice=9,regularMarketTime=now.timestamp())
                return json.dumps(dict(spark=dict(result=[dict(symbol='ABC',response=[dict(meta=meta)])])))
        with patch('global_expansion_97.market_session_windows',return_value={}):
            result,stats=quotes(Provider(),[dict(ticker='ABC',exchange='NASDAQ',security_type='EQUITY')],now)
        self.assertEqual(result['ABC']['execution_status'],'NOT_EXECUTABLE')
        self.assertEqual(stats['intraday_equities_recovered'],1)
        self.assertTrue(all('/spark?' in url for url in calls))

    def test_full_csv_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            data=('rank,ticker,currency,reference,as_of,decision\r\n'+
                  ''.join(f'{i},"A,{i}",USD,7,,REJECT\r\n' for i in range(1,11597))).encode()
            path=out/'global_rank_110.csv'
            path.write_bytes(data)
            report=dict(equity_count=11596,decisions={'REJECT':11596},published_at_utc='x',
                        screen_utc='x',inputs_current=False)
            verify_ranking(out,report)
            idx=json.loads((out/'rank_index_120.json').read_bytes())
            self.assertEqual(idx['sha256'],hashlib.sha256(data).hexdigest())
            self.assertFalse(idx['inputs_current'])
            self.assertGreater(len(idx['parts']),1)
            self.assertEqual(data,b''.join((out/p['path']).read_bytes() for p in idx['parts']))
            for corrupt in [data.replace(b'"A,2"',b'"A,1"'),data[:-50]]:
                path.write_bytes(corrupt)
                with self.assertRaises((ValueError,csv.Error)):
                    verify_ranking(out,report)
