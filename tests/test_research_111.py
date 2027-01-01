import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone, timedelta
from championship_110 import classify, read, publish
from research_111 import queues, benchmark, refresh_targets

NOW = datetime(2026,12,31,6,tzinfo=timezone.utc)


def stock(i):
    return dict(ticker=str(i),price=10,currency='USD',current=True,as_of=NOW.isoformat(),
                signals=dict(micro=True,emerging=True,move=None,cik=i+1,exchange='NYSE'),
                historical=dict(method='FULL_CYCLE_NORMALIZED_EARNINGS',bull=22),
                catalyst=None, plan={}, decision='EVIDENCE REQUIRED',research_headroom_pct=20)


class Research(unittest.TestCase):
    def test_tiers(self):
        rows=[stock(i) for i in range(650)]
        rows[0]['decision']='REJECT'
        rows[-1]['signals']['move']=11
        rows[-2]['catalyst']={'days':3}
        top,active,detailed,pools,urgent=queues(rows)
        self.assertEqual([len(g) for g in (top,active,detailed)],[30,100,500])
        self.assertEqual(len(set(r['ticker'] for r in active)),100)
        self.assertNotIn(rows[0],detailed)
        self.assertEqual({r[0] for r in urgent},{'649','648'})
        self.assertTrue(all(pools.values()))

    def test_no_invented_double(self):
        r=stock(0)
        r['historical']['bull']=19
        self.assertFalse(queues([r])[3]['micro'])

    def test_newer_price_wins(self):
        d=dict(disposition='CONDITIONAL_ENTRY',entry_limit=11,max_aud_allocation=20,
               price=10,latest_price=12,currency='USD',orders_enabled=False,
               quote_source='source',quote_at_utc=NOW.isoformat())
        self.assertEqual(classify([d],'USD',NOW,True)[0],'FURTHER RESEARCH')

    def test_benchmark(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            rows=[stock(1),stock(2)]
            def run(day,price,records):
                now=NOW+timedelta(days=day)
                spy=dict(currency='USD',price=price,source_url='source',as_of_utc=now.isoformat())
                current=[dict(r,as_of=now.isoformat()) for r in records]
                return benchmark(out,now.isoformat(),True,current,current,spy,now)
            run(0,100,rows)
            self.assertFalse(run(30,110,rows[:1])['closed'])
            result=run(31,110,[dict(rows[0],price=14),rows[1]])
            self.assertEqual(result['closed'][0]['excess_pp'],10)
            self.assertEqual(run(70,115,[])['closed'][-1]['status'],'INCOMPLETE')

    def test_feedback(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/'reports/execution_104'
            out.mkdir(parents=True)
            (out/'research_111.json').write_text(json.dumps(dict(screen_utc=NOW.isoformat(),refresh=['A','B','C'])))
            eligible={k:dict(ticker=k,cik=1) for k in 'ABC'}
            prior={'A':dict(last_attempt_at_utc=NOW.isoformat())}
            self.assertEqual(refresh_targets(tmp,eligible,prior,NOW,1),[eligible['B']])
            self.assertFalse(refresh_targets(tmp,eligible,prior,NOW+timedelta(days=3),1))

    def test_full_publish(self):
        reports=Path(__file__).resolve().parents[1]/'reports'
        coverage=read(reports/'global/coverage.json')
        if not coverage:
            self.skipTest('Snapshot absent')
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ['global','opportunities']:
                (root/name).symlink_to(reports/name,target_is_directory=True)
            execution=read(reports/'execution_104/execution_intelligence_104.json',{})
            # Use the publication that actually consumed this screen. Never score
            # later decisions as if available at the earlier collection time.
            now=datetime.fromisoformat(coverage['published_at_utc'])
            vintage=execution.get('input_vintages',{}).get('global',{}).get('published_at_utc')
            if vintage==coverage['published_at_utc']:
                now=max(now,datetime.fromisoformat(execution['published_at_utc']))
            else:
                execution={}
            report=publish(root,execution,now)
            data=read(root/'execution_104/research_111.json')
            v12=read(root/'execution_104/decisions_120.json')
            self.assertFalse(set(v12['holds']).intersection(data['top100']))
            if coverage['published_at_utc']=='2026-12-31T18:45:51.340777+00:00' and execution.get('published_at_utc')=='2026-12-31T22:18:22.012402+00:00':
                self.assertTrue({'WU','BLDR','ADBE','CRM','PYPL'} <= set(v12['holds']))
                self.assertEqual(v12['counts']['WAIT FOR PRICE'],2)
                self.assertEqual(v12['counts']['REJECT'],5)
                self.assertFalse(report['alerts'])
            self.assertEqual(sum(v12['counts'].values()),report['equity_count'])
            print('12.0 replay',v12['counts'],v12['local_checks'],v12['matched_annual_records'],data['top10'])
            self.assertEqual(data['top10'],[r['ticker'] for r in report['top10']])
            self.assertLessEqual(data['review_count'],500)
            print('Closed replay:',data['quote_gaps'],len(data['closed_session_research']))
            print('11.1 replay', report['equity_count'],data['review_count'],len(data['top100']),
                  {k:len(v) for k,v in data['strategies'].items()},data['urgent_count'],data['issues'])
