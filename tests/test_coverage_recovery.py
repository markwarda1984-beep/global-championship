import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from decisions_120 import evaluate, publish_review
from global_expansion_97 import quotes

NOW = datetime(2026, 12, 31, 21, 5, tzinfo=timezone.utc)


class RecoveryTests(unittest.TestCase):
    def test_only_fresh_matched_regular_trades_recover(self):
        class Client:
            def get(self, url, ttl):
                if '/spark?' not in url:
                    raise RuntimeError('offline')
                if 'interval=1d' in url:
                    return '{}'
                def item(t, symbol=None, currency='USD', age=300):
                    meta = dict(symbol=symbol or t, currency=currency, regularMarketPrice=9,
                                regularMarketTime=NOW.timestamp()-age, chartPreviousClose=2)
                    return dict(symbol=t, response=[dict(meta=meta)])
                return json.dumps(dict(spark=dict(result=[
                    dict(symbol='BAD',response=[]), item('GOOD'), item('BAD','OTHER'),
                    item('FOREIGN',currency='EUR'), item('OLD',age=90000),
                    item('FUTURE',age=-1), item('NOT_REQUESTED'), item('FUND')])))

        rows = [dict(ticker=t, exchange='NASDAQ', security_type='EQUITY')
                for t in ('GOOD','BAD','FOREIGN','OLD','FUTURE')]
        rows.append(dict(ticker='FUND', exchange='NASDAQ', security_type='ETF'))
        windows = {'NASDAQ':dict(open=False,required_since=NOW.replace(hour=14))}
        with (patch('global_expansion_97.NOW',return_value=NOW),
              patch('global_expansion_97.market_session_windows',return_value=windows)):
            data, stats = quotes(Client(), rows, NOW)
        self.assertEqual(stats['intraday_equity_candidates'], 5)
        self.assertEqual(stats['intraday_equities_recovered'], 1)
        self.assertEqual([t for t,q in data.items() if q.get('price')], ['GOOD'])
        self.assertNotIn('change_from_range_start_pct', data['GOOD'])
        self.assertEqual(data['GOOD']['execution_status'], 'NOT_EXECUTABLE')

    def test_matched_extension_preserves_rotation_and_vetoes(self):
        rows = [dict(ticker=str(i), current=True, currency='USD', price=10,
                     as_of=NOW.isoformat(), decision='UNSCREENED FOR DECISION',
                     reviewed=False, signals={}, historical=None, catalyst=None)
                for i in range(505)]
        checks = {r['ticker']:dict(fcf_usd=2,profit_usd=1) for r in rows}
        rows[-1].update(current=False,decision='DATA UNAVAILABLE')
        rows[-2].update(reviewed=True,decision='REJECT',reasons=['VETO'],
                        signals=dict(cik=1,exchange='NYSE'))
        checks['502'] = dict(gap='NO_FILING')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root/'execution_104'
            out.mkdir()
            stamp = NOW.isoformat()
            evaluate(root, rows, checks, {}, {}, NOW, stamp)
            from collections import Counter
            report = dict(screen_utc=stamp,published_at_utc=stamp,inputs_current=True,
                          decisions=Counter(r['decision'] for r in rows),top10=[],historical_scenarios=0)
            publish_review(out, report, rows, {}, NOW)
            summary = json.loads((out/'decisions_120.json').read_text())
            self.assertEqual(len(summary['rotation']),100)
            self.assertEqual(summary['local_checks'],502)
            self.assertEqual(summary['distinct_reviewed'],503)
            self.assertEqual(summary['counts']['REJECT'],1)
            self.assertEqual(summary['counts']['FURTHER RESEARCH'],502)
            self.assertFalse(summary['orders_enabled'])
            index = json.loads((out/'issuer_checks_120.json').read_text())
            evidence = index['rows']
            for part in index['additional_parts']:
                chunk = json.loads((out/part).read_text())
                self.assertEqual(chunk['screen_utc'],stamp)
                evidence.extend(chunk['rows'])
            self.assertEqual(len(evidence),index['total_rows'])
            self.assertEqual({x['ticker'] for x in evidence},{str(i) for i in range(502)})
