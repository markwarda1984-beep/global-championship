import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from global_expansion_97 import valid_quote, select, indexed, quotes, nasdaq_info_quote
from opportunity_research_96 import calendar, trial_events

class ExpansionTests(unittest.TestCase):
    def test_symbol_404_backoff_persists_and_never_returns_price(self):
        import os,time,requests
        from unittest.mock import patch
        from global_expansion_97 import Client
        url='https://query1.finance.yahoo.com/v8/finance/chart/TEST?range=5d'
        response=requests.Response()
        response.status_code=404
        response.url=url
        with tempfile.TemporaryDirectory() as tmp,patch('global_expansion_97.requests.get',return_value=response) as request:
            root=Path(tmp)
            with self.assertRaises(requests.exceptions.HTTPError):Client(root).get(url,300)
            c=Client(root)
            with self.assertRaisesRegex(RuntimeError,'SYMBOL_ENDPOINT_404_RETRY_DEFERRED'):c.get(url,300)
            self.assertEqual(request.call_count,1)
            self.assertEqual(c.health['query1.finance.yahoo.com']['symbol_404_backoff_skips'],1)
            marker=next((root/'data/global_cache_97').glob('*.404'))
            os.utime(marker,(time.time()-21601,time.time()-21601))
            with self.assertRaises(requests.exceptions.HTTPError):Client(root).get(url,300)
            self.assertEqual(request.call_count,2)

    def test_quote_age_future_and_invalid(self):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        self.assertIsNone(valid_quote(float('nan'),now.timestamp(),now))
        self.assertIsNone(valid_quote(1,now.timestamp()+600,now))
        self.assertFalse(valid_quote(1,now.timestamp()-86401,now)['fresh_24h'])
        self.assertTrue(valid_quote(1,now.timestamp()-60,now)['fresh_24h'])
    def test_originals_and_priority_preserved(self):
        rows=[dict(ticker=str(i),exchange='ASX' if i%2 else 'NASDAQ',security_type='EQUITY') for i in range(2500)]
        chosen=select(rows,[str(i) for i in range(200)],['2499'],2000)
        self.assertEqual(len(chosen),2000)
        self.assertEqual(len({r['ticker'] for r in chosen}),2000)
        self.assertTrue(set(str(i) for i in range(200))|{'2499'} <= {r['ticker'] for r in chosen})
    def test_bounded_lossless_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);rows=[dict(ticker=str(i),note='x'*500) for i in range(2000)]
            indexed(out,'test',rows,{'orders_enabled':False})
            index=json.loads((out/'test.json').read_text())
            recovered=[]
            for part in index['parts']:
                self.assertLess((out/part).stat().st_size,100000)
                recovered.extend(json.loads((out/part).read_text())['rows'])
            self.assertEqual(rows,recovered)
    def test_batch_failure_uses_chart_fallback_and_retains_missing(self):
        now=datetime.now(timezone.utc)
        calls=[]
        class FakeClient:
            def get(self,url,ttl):
                calls.append(url)
                if 'query2' in url and '/GOOD?' in url:
                    return json.dumps({'chart':{'result':[{'meta':{'regularMarketPrice':10,'regularMarketTime':now.timestamp(),'currency':'USD'}}]}})
                raise RuntimeError('provider unavailable')
        result,attempts=quotes(FakeClient(),[{'ticker':'GOOD','exchange':'NASDAQ'},{'ticker':'MISSING','exchange':'NASDAQ'}],now)
        self.assertEqual(result['GOOD']['price'],10)
        self.assertEqual(result['GOOD']['source'],'query2.finance.yahoo.com')
        self.assertIsNone(result['MISSING']['price'])
        self.assertEqual(attempts['spark_batch_failures'],1)
        self.assertTrue(any('stooq.com' in call for call in calls))

    def test_unknown_exchange_cannot_inherit_us_stooq_quote(self):
        calls=[]
        class FakeClient:
            def get(self,url,ttl):
                calls.append(url)
                if 'stooq.com' in url:
                    return 'Date,Close\n2026-12-08,10\n'
                raise RuntimeError('provider unavailable')
        result,_=quotes(FakeClient(),[{'ticker':'UNKNOWN','exchange':'UNKNOWN'}],datetime.now(timezone.utc))
        self.assertIsNone(result['UNKNOWN']['price'])
        self.assertFalse(any('stooq.com' in url for url in calls))

    def test_secondary_batch_recovery(self):
        now=datetime.now(timezone.utc)
        class Fake:
            def get(self,url,ttl):
                if 'query2' in url and '/spark?' in url:
                    return json.dumps({'spark':{'result':[{'symbol':'TEST','response':[{'meta':{'regularMarketPrice':8,'regularMarketTime':now.timestamp(),'currency':'USD'}}]}]}})
                raise RuntimeError('unavailable')
        result,attempts=quotes(Fake(),[{'ticker':'TEST'}],now)
        self.assertEqual(result['TEST']['source'],'yahoo_spark_secondary')
        self.assertTrue(result['TEST']['fresh_24h'])
        self.assertEqual(attempts['secondary_spark_improvements'],1)

    def test_untimestamped_snapshot_cannot_become_fresh_quote(self):
        class FailedClient:
            def get(self,url,ttl): raise RuntimeError('unavailable')
        rows=[dict(ticker='TEST',untimestamped_last_sale_snapshot=7.5,metadata_source='https://api.nasdaq.com/api/screener/stocks')]
        result,_=quotes(FailedClient(),rows,datetime.now(timezone.utc))
        self.assertEqual(result['TEST']['price'],7.5)
        self.assertFalse(result['TEST']['fresh_24h'])
        self.assertIsNone(result['TEST']['as_of_utc'])
        self.assertIn('MARKET_TIMESTAMP',result['TEST']['missing_inputs'])

    def test_independent_horizons(self):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        events=[dict(event_id='a',event_date='2026-12-10'),dict(event_id='b',event_date='2027-01-20')]
        self.assertEqual(len(calendar(events,14,now)),1)
        self.assertEqual(len(calendar(events,30,now)),1)
        self.assertEqual(len(calendar(events,90,now)),2)

class NasdaqFallbackTests(unittest.TestCase):
    def test_exchange_timestamp_and_symbol(self):
        now=datetime(2026,12,3,tzinfo=timezone.utc)
        data={"data":{"symbol":"TEST","primaryData":{"lastSalePrice":"$12.34","lastTradeTimestamp":"Dec 2, 2026 4:00 PM ET"}}}
        q=nasdaq_info_quote(data,"TEST",now)
        self.assertEqual(q["as_of_utc"],"2026-12-02T21:00:00+00:00")
        self.assertTrue(q["fresh_24h"])
        self.assertIsNone(nasdaq_info_quote(data,"OTHER",now))
        data["data"]["primaryData"]["lastTradeTimestamp"]="Closed"
        self.assertFalse(nasdaq_info_quote(data,"TEST",now)["fresh_24h"])

class StaleRecoveryTests(unittest.TestCase):
    def test_stale_batch_retries_individual_and_keeps_freshest(self):
        from datetime import timedelta
        now=datetime.now(timezone.utc)
        class Fake:
            def get(self,url,ttl):
                if '/spark?' in url:
                    return json.dumps({'spark':{'result':[{'symbol':'TEST','response':[{'meta':{'regularMarketPrice':8,'regularMarketTime':(now-timedelta(days=2)).timestamp(),'currency':'USD'}}]}]}})
                if 'query1' in url and '/TEST?' in url:
                    return json.dumps({'chart':{'result':[{'meta':{'symbol':'TEST','regularMarketPrice':7,'regularMarketTime':(now-timedelta(days=3)).timestamp(),'currency':'USD'}}]}})
                if 'query2' in url and '/TEST?' in url:
                    return json.dumps({'chart':{'result':[{'meta':{'symbol':'TEST','regularMarketPrice':9,'regularMarketTime':(now-timedelta(minutes=1)).timestamp(),'currency':'USD'}}]}})
                raise RuntimeError('unavailable')
        out,attempts=quotes(Fake(),[{'ticker':'TEST'}],now)
        self.assertEqual(out['TEST']['price'],9)
        self.assertTrue(out['TEST']['fresh_24h'])
        self.assertEqual(attempts['individual_stale_recovery_candidates'],1)
        self.assertEqual(attempts['individual_freshness_improvements'],1)

    def test_stale_batch_never_overwritten_by_older_price(self):
        from datetime import timedelta
        now=datetime.now(timezone.utc)
        class Fake:
            def get(self,url,ttl):
                if '/spark?' in url:
                    return json.dumps({'spark':{'result':[{'symbol':'TEST','response':[{'meta':{'regularMarketPrice':8,'regularMarketTime':(now-timedelta(days=2)).timestamp(),'currency':'USD'}}]}]}})
                if '/TEST?' in url:
                    return json.dumps({'chart':{'result':[{'meta':{'symbol':'TEST','regularMarketPrice':7,'regularMarketTime':(now-timedelta(days=3)).timestamp(),'currency':'USD'}}]}})
                raise RuntimeError('unavailable')
        out,_=quotes(Fake(),[{'ticker':'TEST'}],now)
        self.assertEqual(out['TEST']['price'],8)
        self.assertFalse(out['TEST']['fresh_24h'])

    def test_exchange_session_freshness_separate_from_24h(self):
        from global_expansion_97 import session_freshness
        from datetime import timedelta
        now=datetime(2026,12,6,12,tzinfo=timezone.utc)
        prior=now-timedelta(days=2)
        windows={"NYSE":{"open":False,"required_since":prior}}
        quote={"price":10,"as_of_utc":prior.isoformat(),"fresh_24h":False}
        self.assertEqual(session_freshness(quote,"NYSE",now,windows),"LATEST_COMPLETED_SESSION")
        self.assertFalse(quote["fresh_24h"])
        self.assertEqual(session_freshness(quote,"OTC",now,windows),"EXCHANGE_CALENDAR_UNVERIFIED")
        self.assertEqual(session_freshness({"price":10},"NYSE",now,windows),"TIMESTAMP_MISSING")


class ASXFallbackTests(unittest.TestCase):
    def test_asx_date_only_is_not_fresh_or_executable(self):
        from global_expansion_97 import asx_public_quote
        now=datetime(2026,12,3,8,tzinfo=timezone.utc)
        p={'primary_share':{'code':'TEST','last_price':2.5,'last_trade_date':'2026-12-03T00:00:00+1100','suspended':False}}
        q=asx_public_quote(p,'TEST.AX',now)
        self.assertEqual(q['price'],2.5)
        self.assertIsNone(q['as_of_utc'])
        self.assertFalse(q['fresh_24h'])
        self.assertIsNone(asx_public_quote(p,'OTHER.AX',now))
        p['primary_share']['suspended']=True
        self.assertIsNone(asx_public_quote(p,'TEST.AX',now))

class NewHistoricalModelTests(unittest.TestCase):
    def test_new_model_rejects_unknown_share_basis_and_specialist(self):
        from global_expansion_97 import global_historical_model
        now=datetime(2026,12,3,tzinfo=timezone.utc)
        row=dict(country='United States',exchange='NASDAQ',security_type='EQUITY',issuer_listed_tickers=1,
                 security_title='Example - Common Stock',industry='Software',sector='Technology',ticker='TEST',cik=1)
        for edit,expected in [({'issuer_listed_tickers':2},'VERIFIED_DOMESTIC_SINGLE_COMMON_SHARE_BASIS_REQUIRED'),
                              ({'security_title':'Example Class A Common Stock'},'VERIFIED_DOMESTIC_SINGLE_COMMON_SHARE_BASIS_REQUIRED'),
                              ({'industry':'Biotechnology'},'SPECIALIST_OR_UNVERIFIED_SECTOR_MODEL_REQUIRED'),
                              ({},'CURRENT_IDENTITY_MATCHED_PRIMARY_SERIES_REQUIRED')]:
            model=global_historical_model(dict(row,**edit),{}, {}, now,{})
            self.assertFalse(model['counts_toward_supported_coverage'])
            self.assertIn(expected,model['missing_inputs'])
    def test_new_model_counts_only_reconciled_scenarios(self):
        from unittest.mock import patch
        from global_expansion_97 import global_historical_model
        now=datetime(2026,12,3,tzinfo=timezone.utc)
        row=dict(country='United States',exchange='NASDAQ',security_type='EQUITY',issuer_listed_tickers=1,
                 security_title='Example - Common Stock',industry='Software',sector='Technology',ticker='TEST',cik=1)
        series=dict(cik=1,ticker='TEST',status='OFFICIAL_SEC_COMPANYFACTS_RETRIEVED',observed_utc=now.isoformat(),
                    evidence_hash_sha256='a'*64,source_url='https://data.sec.gov/fixture',annual_facts={})
        quote=dict(currency='USD',price=10,as_of_utc=now.isoformat())
        with patch('championship_90.reconcile',return_value=(series,{'status':'RECONCILED'})),patch('championship_60.combine_periods',return_value=[]),patch('championship_60.scenario_values',return_value=({'bear':5,'base':10,'bull':20},{},[])):
            model=global_historical_model(row,{'series':series},quote,now,{'sec_refresh_days':7})
        self.assertTrue(model['counts_toward_supported_coverage'])
        self.assertFalse(model['buy_signal'])
        self.assertIsNone(model['entry_limit'])

class SecurityClassificationTests(unittest.TestCase):
    def test_official_instrument_descriptions(self):
        from global_expansion_97 import security_class
        for title,kind in [('Example 5% Preferred Stock','PREFERRED'),('Example Warrants, each whole warrant exercisable','WARRANT'),
                           ('Example Units, each consisting of one common share','RIGHT_OR_COMPOSITE_UNIT'),('Example Subordinated Debentures due 2053','DEBT_SECURITY'),
                           ('Example Class A Common Stock','EQUITY'),('Example REIT Common Units','EQUITY')]:
            self.assertEqual(security_class(title),kind)
        self.assertEqual(security_class('ALLIED CREDIT ABS TRUST 2025-1P',asx=True),'DEBT_SECURITY')
        self.assertEqual(security_class('BETASHARES QUALITY ETF',asx=True),'ETF')
        self.assertEqual(security_class('EXAMPLE MINING LIMITED',asx=True),'EQUITY')
    def test_selection_preserves_original_and_filters_discretionary_non_equities(self):
        from global_expansion_97 import select
        rows=[dict(ticker='ORIGINAL',exchange='NYSE',security_type='ETF'),
              dict(ticker='PREFERRED',exchange='NYSE',security_type='PREFERRED',microcap_provider_classification=True),
              dict(ticker='COMMON',exchange='NYSE',security_type='EQUITY')]
        self.assertEqual([r['ticker'] for r in select(rows,['ORIGINAL'],[],2)],['ORIGINAL','COMMON'])

class CacheProvenanceTests(unittest.TestCase):
    def test_cache_observation_preserves_file_timestamp(self):
        import tempfile,hashlib,os
        from pathlib import Path
        from global_expansion_97 import Client
        from datetime import datetime,timezone
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);url="https://example.test/primary"
            p=root/"data/global_cache_97"/hashlib.sha256(url.encode()).hexdigest()
            p.parent.mkdir(parents=True);p.write_text("{}")
            original=datetime(2026,12,1,tzinfo=timezone.utc);os.utime(p,(original.timestamp(),original.timestamp()))
            self.assertEqual(Client(root).cache_observed_at(url),original)

class SupplementalRecoveryTests(unittest.TestCase):
    def test_recovery_prioritizes_unattempted_and_preserves_order(self):
        from global_expansion_97 import recovery_batch
        candidates=[{"ticker":t} for t in ("A","B","C","D")]
        prior={"A":{"last_attempt_at_utc":"2026-12-02"},"B":{"last_attempt_at_utc":"2026-12-01"}}
        self.assertEqual([r["ticker"] for r in recovery_batch(candidates,prior,3)],["C","D","B"])
    def test_historical_recovery_excludes_original_models_and_never_invents_value(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from global_expansion_97 import supplemental_historical_recovery
        now=datetime.now(timezone.utc)
        def row(ticker,cik):
            return dict(ticker=ticker,cik=cik,country="United States",exchange="NASDAQ",
                        security_type="EQUITY",security_title="Example Common Stock",industry="Software",sector="Technology",
                        quote=dict(price=10,currency="USD",as_of_utc=now.isoformat()))
        data=[row("OLD",1),row("NEW",2)]
        with TemporaryDirectory() as tmp,patch("global_expansion_97.detailed_evidence",return_value=([{"ticker":"NEW","status":"SOURCE_UNAVAILABLE"}],{})) as collect:
            result,stats=supplemental_historical_recovery(Path(tmp),data,{"OLD"},{"1":1,"2":1},now,{})
            self.assertEqual([r["ticker"] for r in collect.call_args.args[1]],["NEW"])
            self.assertEqual(stats["current_supported"],0)
            self.assertEqual(result[0]["ticker"],"NEW")
            self.assertIsNone(result[0]["historical_model"]["scenarios"])

    def test_dynamic_recovery_includes_non_us_specialists_and_excludes_funds(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from global_expansion_97 import supplemental_historical_recovery
        now=datetime.now(timezone.utc)
        data=[
            dict(ticker="US",cik=1,country="United States",exchange="NASDAQ",security_type="EQUITY",
                 security_title="Example Common Stock",industry="Software",sector="Technology",
                 quote=dict(price=10,currency="USD",as_of_utc=now.isoformat())),
            dict(ticker="AUS.AX",country="Australia",exchange="ASX",security_type="EQUITY",quote={}),
            dict(ticker="BIO",cik=2,country="United States",exchange="NASDAQ",security_type="EQUITY",
                 security_title="Example Common Stock",industry="Biotech",sector="Health Care",quote={}),
            dict(ticker="FUND",security_type="ETF",quote={}),
        ]
        def collect(root, rows, existing, now, **kwargs):
            return ([dict(ticker=r["ticker"],status="SOURCE_UNAVAILABLE") for r in rows],{})
        with TemporaryDirectory() as tmp,patch("global_expansion_97.detailed_evidence",side_effect=collect):
            result,stats=supplemental_historical_recovery(Path(tmp),data,set(),{"1":1,"2":1},now,{},limit=2)
            self.assertEqual({r["ticker"] for r in result},{"US","AUS.AX"})
            self.assertEqual(stats["eligible_additional_companies"],3)
            self.assertEqual(stats["current_equities_not_yet_reviewed"],1)
            self.assertEqual(stats["new_unique_attempts_this_run"],2)
            self.assertEqual(stats["current_supported"],0)
            self.assertTrue(all(r["historical_model"]["entry_limit"] is None for r in result))


class CoverageReconciliationTests(unittest.TestCase):
    def test_missing_price_precedes_unknown_calendar(self):
        from global_expansion_97 import session_freshness
        now=datetime.now(timezone.utc)
        self.assertEqual(session_freshness({}, "OTC", now, {}), "PRICE_MISSING")
        self.assertEqual(session_freshness({"price": 10}, "OTC", now, {}), "EXCHANGE_CALENDAR_UNVERIFIED")


class IndependentASXRecoveryTests(unittest.TestCase):
    def test_stale_timestamp_does_not_skip_independent_asx_snapshot(self):
        from unittest.mock import patch
        from global_expansion_97 import quotes
        import json
        from datetime import timedelta
        now=datetime(2026,12,4,4,tzinfo=timezone.utc)
        class FakeClient:
            def get(self,url,ttl):
                if "spark" in url:return "{}"
                if "finance/chart" in url:
                    return json.dumps({"chart":{"result":[{"meta":{"symbol":"TEST.AX","currency":"AUD","regularMarketPrice":10,"regularMarketTime":(now-timedelta(days=2)).timestamp()}}]}})
                if "asx.com.au" in url:
                    return json.dumps({"primary_share":{"code":"TEST","last_price":11,"last_trade_date":"2026-12-04","suspended":False}})
                raise AssertionError(url)
        with patch("global_expansion_97.NOW",return_value=now):
            prices,_=quotes(FakeClient(),[{"ticker":"TEST.AX","exchange":"ASX","security_type":"EQUITY"}],now)
        row=prices["TEST.AX"]
        self.assertEqual(row["price"],10)
        self.assertFalse(row["fresh_24h"])
        self.assertEqual(row["exchange_date_only_observation"]["price"],11)
        self.assertIsNone(row["exchange_date_only_observation"]["as_of_utc"])


class ManifestPartitionTests(unittest.TestCase):
    def test_large_manifest_preserves_every_file_and_hash(self):
        import tempfile,json,hashlib
        from pathlib import Path
        from global_expansion_97 import write_manifest
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            for i in range(800):
                (out/f"test.{i:03}.json").write_text('{"orders_enabled":false}')
            base={"orders_enabled":False,"orders_generated":0}
            write_manifest(out,base)
            manifest=json.loads((out/"manifest.json").read_text())
            self.assertEqual(manifest["file_count"],800)
            entries=[]
            for p in manifest["manifest_parts"]:
                raw=(out/Path(p["path"]).name).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(),p["sha256"])
                entries.extend(json.loads(raw)["files"])
            self.assertEqual(len(entries),800)
            self.assertEqual(len({x["path"] for x in entries}),800)
            self.assertTrue(all(p.stat().st_size<100000 for p in out.glob("*.json")))
            write_manifest(out,base)
            self.assertEqual(json.loads((out/"manifest.json").read_text())["file_count"],800)
