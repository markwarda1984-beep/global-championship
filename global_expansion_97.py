"""Measured, additive discovery/screening. No changes to the original entry gates."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import Lock, get_ident

import requests

ROOT = Path(__file__).resolve().parent
NOW = lambda: datetime.now(timezone.utc)

def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    path.write_bytes(raw)
    return raw

class Client:
    """Bounded requests, persisted TTL cache, host cooldown and explicit telemetry."""
    def __init__(self, root, budget=900):
        self.root=root; self.deadline=time.monotonic()+budget
        self.health={}; self.cooldowns={}; self.lock=Lock()
    def get(self, url, ttl=3600):
        from urllib.parse import urlparse
        host=urlparse(url).netloc
        path=self.root/'data/global_cache_97'/hashlib.sha256(url.encode()).hexdigest()
        with self.lock:
            h=self.health.setdefault(host, Counter())
            if path.exists() and time.time()-path.stat().st_mtime<ttl:
                h['cache_hits']+=1; return path.read_text()
            if time.monotonic()>self.deadline or self.cooldowns.get(host,0)>time.monotonic():
                h['budget_or_cooldown_skips']+=1; raise RuntimeError('BUDGET_OR_RATE_LIMIT_COOLDOWN')
            h['requests']+=1
        try:
            agent=os.environ.get('SEC_USER_AGENT') if host.endswith('sec.gov') else None
            r=requests.get(url, timeout=12, headers={'User-Agent':agent or 'Mozilla/5.0 GlobalChampionshipResearch/9.7','Accept':'application/json,text/plain,*/*'})
            if r.status_code in (429,403):
                try: delay=max(60,min(3600,int(r.headers.get('Retry-After',60))))
                except ValueError: delay=60
                with self.lock: self.cooldowns[host]=time.monotonic()+delay
            r.raise_for_status()
            path.parent.mkdir(parents=True,exist_ok=True)
            temporary=path.with_name(path.name+f'.{get_ident()}.tmp')
            temporary.write_text(r.text);temporary.replace(path)
            with self.lock: h['successes']+=1; h['response_bytes']+=len(r.content)
            return r.text
        except Exception as exc:
            with self.lock:
                h['failures']+=1;h['error_'+type(exc).__name__]+=1
                if isinstance(exc,requests.exceptions.ProxyError): self.cooldowns[host]=time.monotonic()+60
            if ttl>=86400 and path.exists():
                with self.lock: h['stale_directory_cache_fallbacks']+=1
                return path.read_text()
            raise

def universe(client, original):
    rows={x['ticker']:dict(x, country='UNKNOWN',exchange='UNKNOWN',source='original_watchlist',security_type='EQUITY') for x in original}
    health={}
    sources=[('nasdaq','https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt'),
             ('other_us','https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt'),
             ('asx','https://www.asx.com.au/asx/research/ASXListedCompanies.csv'),
             ('sec','https://www.sec.gov/files/company_tickers_exchange.json')]
    for name,url in sources:
        count=0
        try:
            body=client.get(url,86400)
            if name=='sec':
                obj=json.loads(body)
                records=[dict(zip(obj['fields'],r)) for r in obj['data']]
                records=[dict(ticker=r['ticker'].replace('.','-'),cik=r.get('cik'),name=r['name'],exchange={'Nasdaq':'NASDAQ','NYSE':'NYSE','NYSE American':'NYSE_AMERICAN'}.get(r.get('exchange'),r.get('exchange') or 'UNKNOWN'),country='UNKNOWN',sector='UNKNOWN',security_type='EQUITY',source=url) for r in records]
            elif name=='asx':
                lines=body.splitlines(); start=next(i for i,l in enumerate(lines) if 'ASX code' in l)
                records=[dict(ticker=r['ASX code']+'.AX',name=r['Company name'],sector=r.get('GICS industry group','UNKNOWN'),country='UNKNOWN',exchange='ASX',security_type='EQUITY',source=url) for r in csv.DictReader(lines[start:])]
            else:
                records=[]
                for r in csv.DictReader(io.StringIO(body),delimiter='|'):
                    ticker=r.get('Symbol') or r.get('ACT Symbol')
                    if not ticker or r.get('Test Issue')!='N': continue
                    records.append(dict(ticker=ticker.replace('$','-').replace('.','-'),name=r.get('Security Name'),country='UNKNOWN',exchange='NASDAQ' if name=='nasdaq' else {'N':'NYSE','A':'NYSE_AMERICAN','P':'NYSE_ARCA','Z':'CBOE','V':'IEX'}.get(r.get('Exchange'),'UNKNOWN'),sector='UNKNOWN',security_type='ETF' if r.get('ETF')=='Y' else 'EQUITY',source=url))
            for row in records:
                t=row['ticker']
                if not t or len(t)>20: continue
                # Preserve original metadata and thresholds; registry adds identity only.
                if t in rows:
                    for k in ('exchange','source','country'): rows[t][k]=row[k]
                    if rows[t].get('security_type')!='ETF': rows[t]['security_type']=row['security_type']
                    if row.get('cik'): rows[t]['cik']=row['cik']
                else: rows[t]=row
                count+=1
            health[name]={'status':'PARSED_SEE_PROVIDER_CACHE_AGE','parsed_records':count,'source_url':url}
        except Exception as exc: health[name]={'status':'UNAVAILABLE','error':str(exc)[:160],'source_url':url}
    # The simpler official CIK directory is independent of the exchange endpoint.
    # Reuse registered primary identities when one SEC directory is unavailable.
    url='https://www.sec.gov/files/company_tickers.json'
    try:
        identity=json.loads(client.get(url,86400));mapped=0
        for item in identity.values():
            t=item.get('ticker','').replace('.','-')
            if t in rows and item.get('cik_str'):
                rows[t]['cik']=int(item['cik_str']);mapped+=1
        health['sec_cik_fallback']={'status':'OK','mapped':mapped,'source_url':url}
    except Exception as exc:
        health['sec_cik_fallback']={'status':'UNAVAILABLE','source_url':url,'error':str(exc)[:160]}
    registered=client.root/'reports/primary_series_cache_60.json'
    if registered.exists():
        known=json.loads(registered.read_text()).get('companies',{})
        for ticker,record in known.items():
            if ticker in rows and record.get('cik'): rows[ticker]['cik']=record['cik']
        health['registered_primary_identities']={'status':'PRESERVED','records':len(known),'source_path':'reports/primary_series_cache_60.json'}
    # Independently sourced classification. Untimestamped last-sale snapshots
    # are a last-resort price fallback; they NEVER count as timestamped freshness.
    url='https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&download=true'
    try:
        payload=json.loads(client.get(url,86400));data=payload.get('data') or {}
        metadata=data.get('rows') or (data.get('table') or {}).get('rows',[])
        enriched=0
        for m in metadata:
            t=m.get('symbol','').replace('.','-')
            if t not in rows: continue
            r=rows[t];r.update(country=m.get('country') or 'UNKNOWN',sector=m.get('sector') or r.get('sector') or 'UNKNOWN',industry=m.get('industry') or 'UNKNOWN',metadata_source=url)
            try: cap=float(m.get('marketCap') or 0)
            except (ValueError,TypeError): cap=0
            r['market_cap_provider_snapshot']=cap if cap>0 else None
            try: last_sale=float((m.get('lastsale') or '').replace('$','').replace(',',''))
            except (ValueError,TypeError): last_sale=0
            r['untimestamped_last_sale_snapshot']=last_sale if math.isfinite(last_sale) and last_sale>0 else None
            r['microcap_provider_classification']=0<cap<300000000
            r['biotechnology_industry_pointer']='biotech' in (m.get('industry') or '').lower()
            r['emerging_industry_pointer']=any(word in (m.get('industry') or '').lower() for word in ('semiconductor','electric vehicle','renewable','aerospace','quantum'))
            enriched+=1
        health['nasdaq_metadata']={'status':'OK','records':len(metadata),'enriched':enriched,'source_url':url,'classification_only_not_timestamped_price':True}
    except Exception as exc: health['nasdaq_metadata']={'status':'UNAVAILABLE','error':str(exc)[:160],'source_url':url}
    return list(rows.values()),health

def valid_quote(price, stamp, now):
    try:
        p=float(price); d=datetime.fromtimestamp(float(stamp),timezone.utc)
        if not math.isfinite(p) or p<=0 or d>now+timedelta(minutes=5): return None
        age=(now-d).total_seconds()
        return {'price':p,'as_of_utc':d.isoformat(),'age_seconds':round(age),'fresh_24h':0<=age<=86400,'recent_96h':0<=age<=345600,'session':'LAST_TRADE_PROVIDER_TIMESTAMP_NOT_EXECUTABLE'}
    except (ValueError,TypeError,OverflowError,OSError): return None

def nasdaq_info_quote(payload,ticker,now):
    """Independent Nasdaq info endpoint; timestamp required for freshness.
    Last-sale prices are not executable quotes. Do not infer an unknown timezone.
    """
    from zoneinfo import ZoneInfo
    data=payload.get('data') or {}
    if str(data.get('symbol','')).upper().replace('.','-')!=ticker.upper().replace('.','-'):return None
    item=data.get('primaryData') or {}
    raw=str(item.get('lastSalePrice','')).replace('
    result={}; attempts=Counter()
    # Spark is batched separately from chart fallback; failures do not mean zero prices.
    def batch_job(batch):
        found={}
        url='https://query1.finance.yahoo.com/v7/finance/spark?range=5d&interval=1d&symbols='+','.join(x['ticker'] for x in batch)
        try:
            obj=json.loads(client.get(url,300))
            for item in obj.get('spark',{}).get('result',[]):
                response=item['response'][0];meta=response['meta']
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if q:
                    previous=meta.get('chartPreviousClose')
                    move=(q['price']/previous-1)*100 if isinstance(previous,(int,float)) and previous>0 else None
                    found[item['symbol']]=dict(q,source='yahoo_spark',source_url=url,currency=meta.get('currency'),change_from_range_start_pct=move,volume=meta.get('regularMarketVolume'))
            return found,False
        except Exception: return found,True
    batches=[selected[offset:offset+20] for offset in range(0,len(selected),20)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found,failed in pool.map(batch_job,batches):
            result.update(found);attempts['spark_batch_failures']+=failed
    def fallback(row):
        ticker=row['ticker']
        for host in ('query1.finance.yahoo.com','query2.finance.yahoo.com'):
            url=f'https://{host}/v8/finance/chart/{ticker}?range=5d&interval=1d'
            try:
                meta=json.loads(client.get(url,300))['chart']['result'][0]['meta']
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if q: return ticker,dict(q,source=host,source_url=url,currency=meta.get('currency'))
            except Exception: pass
        # An independent US exchange data source, respecting existing per-host cooldown.
        nasdaq_snapshot=None
        if row.get('exchange') in ('NASDAQ','NYSE','NYSE_AMERICAN','NYSE_ARCA','CBOE','IEX') and row.get('security_type')=='EQUITY':
            from urllib.parse import quote
            url='https://api.nasdaq.com/api/quote/'+quote(ticker,safe='')+'/info?assetclass=stocks'
            try:
                q=nasdaq_info_quote(json.loads(client.get(url,300)),ticker,NOW())
                if q:
                    q['source_url']=url
                    if q.get('as_of_utc'):return ticker,q
                    nasdaq_snapshot=q
            except Exception:pass
        # Stooq fallback has a day, not an intraday timestamp. Never label it fresh.
        symbol=ticker[:-3]+'.au' if ticker.endswith('.AX') else ticker.lower()+'.us'
        url=f'https://stooq.com/q/l/?s={symbol}&f=sd2t2ohlcv&h&e=csv'
        try:
            r=next(csv.DictReader(io.StringIO(client.get(url,900))))
            p=float(r['Close']); day=datetime.strptime(r['Date'],'%Y-%m-%d').date()
            if math.isfinite(p) and p>0 and day<=now.date():
                return ticker,dict(price=p,quote_date=str(day),as_of_utc=None,fresh_24h=False,recent_96h=False,source='stooq',source_url=url,session='DAILY_DATE_ONLY_FRESHNESS_UNVERIFIED',currency=None)
        except Exception: pass
        if nasdaq_snapshot:return ticker,nasdaq_snapshot
        snapshot=row.get('untimestamped_last_sale_snapshot')
        if snapshot:
            return ticker,dict(price=snapshot,as_of_utc=None,fresh_24h=False,recent_96h=False,
                source='nasdaq_screener_untimestamped_snapshot',source_url=row['metadata_source'],
                session='PROVIDER_LAST_SALE_SNAPSHOT_MARKET_TIMESTAMP_UNAVAILABLE',currency=None,
                missing_inputs=['MARKET_TIMESTAMP','EXECUTABLE_QUOTE_CONFIRMATION'])
        return ticker,{'price':None,'as_of_utc':None,'fresh_24h':False,'recent_96h':False,'source':None,'missing_reason':'ALL_FREE_PROVIDERS_UNAVAILABLE_OR_BUDGET_EXHAUSTED'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for t,q in pool.map(fallback,[r for r in selected if r['ticker'] not in result]): result[t]=q
    return result,dict(attempts)

def select(rows, original, priority, count):
    by={r['ticker']:r for r in rows}; chosen=[]
    category_priority=[]
    for field,limit in (('biotechnology_industry_pointer',250),('microcap_provider_classification',350),('emerging_industry_pointer',200)):
        category_priority.extend([r['ticker'] for r in sorted(rows,key=lambda r:r['ticker']) if r.get(field)][:limit])
    for t in original+priority+category_priority[:800]:
        if t in by and t not in chosen: chosen.append(t)
    # Round robin across exchanges keeps international listings in the active screen.
    groups={}
    for r in sorted(rows,key=lambda r:r['ticker']):
        if r.get('security_type')=='EQUITY' and r.get('exchange')!='UNKNOWN' and r['ticker'] not in chosen:
            groups.setdefault(r['exchange'],[]).append(r['ticker'])
    while len(chosen)<count and any(groups.values()):
        for group in groups.values():
            if group and len(chosen)<count: chosen.append(group.pop(0))
    return [by[t] for t in chosen[:count]]

def indexed(out,name,rows,base):
    parts=[]; batch=[]
    for row in rows:
        if len(json.dumps(dict(base,rows=batch+[row])).encode())>80000 and batch:
            part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part);batch=[]
        batch.append(row)
    if batch:
        part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part)
    dump(out/(name+'.json'),dict(base,record_count=len(rows),parts=parts))

def detailed_evidence(root, rows, existing, now, budget=240):
    """Fetch primary statements separately; no vendor fields become supported values."""
    from championship_60 import primary_series
    client=Client(root,budget)
    prior={}
    index=root/'reports/global/valuation_500.json'
    if index.exists():
        try:
            for part in json.loads(index.read_text()).get('parts',[]):
                for item in json.loads((index.parent/part).read_text()).get('rows',[]):
                    record=item.get('primary_research') or {}
                    if record.get('series'): prior[item['ticker']]=record
        except (ValueError,OSError,KeyError):
            # Existing files are untouched until a complete replacement is built.
            prior={}
    def research(row):
        if row['ticker'] in existing:
            return dict(ticker=row['ticker'],status='EXISTING_RESEARCH_PRESERVED')
        if not row.get('cik'):
            return dict(ticker=row['ticker'],status='ISSUER_PRIMARY_ADAPTER_REQUIRED',missing_inputs=['VERIFIED_ISSUER_STATEMENTS_AND_LISTED_SHARE_BASIS'])
        url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(row['cik']):010d}.json"
        try:
            body=client.get(url,86400)
            series=primary_series(row['ticker'],json.loads(body),now,int(row['cik']))
            return dict(ticker=row['ticker'],status='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED',
                series=series,source_url=url,response_sha256=hashlib.sha256(body.encode()).hexdigest(),
                scenarios=None,entry_limit=None,counts_toward_supported_coverage=False)
        except Exception as exc:
            if row['ticker'] in prior:
                return dict(prior[row['ticker']],status='PRIOR_PRIMARY_SERIES_RETAINED_CURRENT_FETCH_FAILED',
                    current_fetch_error=str(exc)[:180],prior_observed_utc=prior[row['ticker']]['series'].get('observed_utc'))
            return dict(ticker=row['ticker'],status='PRIMARY_PROVIDER_UNAVAILABLE_OR_BUDGET_LIMIT',
                source_url=url,error=str(exc)[:180],scenarios=None,entry_limit=None)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(research,rows))
    return results,client.health

def run(root=ROOT, screen_count=2000,budget=900):
    now=NOW();client=Client(root,budget)
    original=list(csv.DictReader((root/'watchlist.csv').open(encoding='utf-8-sig')))
    rows,health=universe(client,original)
    registry=root/'reports/discovery_watchlist.json'
    discovered=json.loads(registry.read_text()).get('candidates',{}) if registry.exists() else {}
    for t,r in discovered.items():
        if not any(x['ticker']==t for x in rows): rows.append(dict(ticker=t,name=r.get('name'),country='UNKNOWN',exchange='UNKNOWN',sector=r.get('sector','UNKNOWN'),security_type='EQUITY',source='existing_discovery_registry'))
    priority=['SMMT','NVDA','VKTX','RKLB','ASTS','ACHR','LUNR','RXRX','CRSP','NTLA','BEAM','DUG.AX','SKS.AX']+list(discovered)
    selected=select(rows,[r['ticker'] for r in original],priority,screen_count)
    prices,attempts=quotes(client,selected,now)
    screened=[dict(r,quote=prices[r['ticker']],screen_status='PRICE_RETRIEVED_RESEARCH_REQUIRED' if prices[r['ticker']].get('price') else 'DATA_UNAVAILABLE',entry_limit=None,buy_signal=False) for r in selected]
    detailed=select(rows,[r['ticker'] for r in original],priority,500)
    existing=json.loads((root/'reports/dynamic_earnings_92_latest.json').read_text()).get('companies',[])
    models={r['ticker']:r for r in existing}
    from valuation_engine import evaluate
    detailed=[dict(r,existing_research=models.get(r['ticker']),
        financial_triage=evaluate(r,dict(price=prices.get(r['ticker'],{}).get('price'),currency=prices.get(r['ticker'],{}).get('currency'),quote_date=(prices.get(r['ticker'],{}).get('as_of_utc') or '')[:10]),None,now),
        valuation_status='EXISTING_RESEARCH_RETAINED' if r['ticker'] in models else 'PRIMARY_EVIDENCE_REQUIRED',entry_limit=None) for r in detailed]
    evidence,evidence_health=detailed_evidence(root,detailed,models,now)
    evidence_by={r['ticker']:r for r in evidence}
    for r in detailed: r['primary_research']=evidence_by[r['ticker']]
    out=root/'reports/global';out.mkdir(parents=True,exist_ok=True)
    for name in ('universe','screen','valuation_500'):
        for old in out.glob(name+'.[0-9][0-9][0-9].json'): old.unlink()
    base=dict(schema_version='9.7',run_started_at_utc=now.isoformat(),published_at_utc=NOW().isoformat(),orders_enabled=False,orders_generated=0)
    for name,data in [('universe',rows),('screen',screened),('valuation_500',detailed)]: indexed(out,name,data,base)
    coverage={}
    for dimension in ('country','exchange','sector'):
        coverage[dimension]={}
        for r in screened:
            key=r.get(dimension) or 'UNKNOWN';c=coverage[dimension].setdefault(key,Counter())
            c['screened']+=1;c['retrieved']+=bool(r['quote'].get('price'));c['fresh_24h']+=bool(r['quote'].get('fresh_24h'))
    retrieved=sum(bool(q.get('price')) for q in prices.values());fresh=sum(bool(q.get('fresh_24h')) for q in prices.values())
    metrics=dict(base,targets={'universe':10000,'active_screen':2000,'detailed_research':500,'price_retrieval_pct':99},universe_count=len(rows),screened_count=len(selected),price_retrieved=retrieved,price_retrieval_pct=round(100*retrieved/len(selected),3),price_target_met=retrieved/len(selected)>=.99,timestamped_price_count=sum(bool(q.get('as_of_utc')) for q in prices.values()),untimestamped_price_count=sum(bool(q.get('price')) and not q.get('as_of_utc') for q in prices.values()),fresh_24h_count=fresh,fresh_24h_pct=round(100*fresh/len(selected),3),detailed_research_count=len(detailed),existing_research_rows=sum(r['ticker'] in models for r in detailed),supported_historical_valuations=sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in detailed),supported_historical_original_200=sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in original),new_supported_valuations=0,screen_categories={field:sum(bool(r.get(field)) for r in selected) for field in ('biotechnology_industry_pointer','microcap_provider_classification','emerging_industry_pointer')},coverage_by=coverage,universe_by={dimension:dict(Counter(r.get(dimension) or 'UNKNOWN' for r in rows)) for dimension in ('country','exchange','sector','source')},universe_sources=health,provider_capacity=client.health,primary_evidence_provider_capacity=evidence_health,additional_primary_series_available=sum('series' in r for r in evidence),new_primary_series_retrieved=sum(r.get('status')=='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED' for r in evidence),batch_attempts=attempts,prices_by_source=dict(Counter(q.get('source') or 'MISSING' for q in prices.values())),country_definition='Issuer domicile; UNKNOWN unless verified. Exchange location is not domicile.',limitations=['500 is research scope, not 500 supported valuations','24h is literal age, not exchange-calendar adjusted','Microcap status requires verified market capitalisation; names are not classified from price','Free provider availability and sampled retrieval do not establish sustainable capacity'])
    dump(out/'coverage.json',metrics)
    files=[{'path':'reports/global/'+p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(out.glob('*.json')) if p.name!='manifest.json']
    dump(out/'manifest.json',dict(base,files=files))
    assert all(p.stat().st_size<100000 for p in out.glob('*.json'))
    return metrics

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--screen-count',type=int,default=2000);p.add_argument('--budget-seconds',type=int,default=900);a=p.parse_args()
    print(json.dumps(run(screen_count=a.screen_count,budget=a.budget_seconds),indent=2))
,'').replace(',','').strip()
    try:px=float(raw)
    except (ValueError,TypeError):return None
    if not math.isfinite(px) or px<=0:return None
    stamp=str(item.get('lastTradeTimestamp','')).strip()
    moment=None
    # Examples contain an explicit ET/EST/EDT suffix. Reject date-only and
    # "Closed" text instead of inventing a market timestamp.
    if stamp.endswith((' ET',' EST',' EDT')):
        body=stamp.rsplit(' ',1)[0].replace(',','')
        for fmt in ('%b %d %Y %I:%M %p','%B %d %Y %I:%M %p'):
            try:moment=datetime.strptime(body,fmt).replace(tzinfo=ZoneInfo('America/New_York'));break
            except ValueError:continue
    if moment:
        q=valid_quote(px,moment.timestamp(),now)
        if q:return dict(q,currency='USD',source='nasdaq_info',execution_status='NOT_EXECUTABLE')
        return None
    return {'price':px,'as_of_utc':None,'fresh_24h':False,'recent_96h':False,'currency':'USD',
            'source':'nasdaq_info_untimestamped','session':'MARKET_TIMESTAMP_UNAVAILABLE_NOT_EXECUTABLE',
            'missing_inputs':['MARKET_TIMESTAMP','EXECUTABLE_QUOTE_CONFIRMATION']}

def quotes(client, selected, now):
    result={}; attempts=Counter()
    # Spark is batched separately from chart fallback; failures do not mean zero prices.
    def batch_job(batch):
        found={}
        url='https://query1.finance.yahoo.com/v7/finance/spark?range=5d&interval=1d&symbols='+','.join(x['ticker'] for x in batch)
        try:
            obj=json.loads(client.get(url,300))
            for item in obj.get('spark',{}).get('result',[]):
                response=item['response'][0];meta=response['meta']
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if q:
                    previous=meta.get('chartPreviousClose')
                    move=(q['price']/previous-1)*100 if isinstance(previous,(int,float)) and previous>0 else None
                    found[item['symbol']]=dict(q,source='yahoo_spark',source_url=url,currency=meta.get('currency'),change_from_range_start_pct=move,volume=meta.get('regularMarketVolume'))
            return found,False
        except Exception: return found,True
    batches=[selected[offset:offset+20] for offset in range(0,len(selected),20)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found,failed in pool.map(batch_job,batches):
            result.update(found);attempts['spark_batch_failures']+=failed
    def fallback(row):
        ticker=row['ticker']
        for host in ('query1.finance.yahoo.com','query2.finance.yahoo.com'):
            url=f'https://{host}/v8/finance/chart/{ticker}?range=5d&interval=1d'
            try:
                meta=json.loads(client.get(url,300))['chart']['result'][0]['meta']
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if q: return ticker,dict(q,source=host,source_url=url,currency=meta.get('currency'))
            except Exception: pass
        # Stooq fallback has a day, not an intraday timestamp. Never label it fresh.
        symbol=ticker[:-3]+'.au' if ticker.endswith('.AX') else ticker.lower()+'.us'
        url=f'https://stooq.com/q/l/?s={symbol}&f=sd2t2ohlcv&h&e=csv'
        try:
            r=next(csv.DictReader(io.StringIO(client.get(url,900))))
            p=float(r['Close']); day=datetime.strptime(r['Date'],'%Y-%m-%d').date()
            if math.isfinite(p) and p>0 and day<=now.date():
                return ticker,dict(price=p,quote_date=str(day),as_of_utc=None,fresh_24h=False,recent_96h=False,source='stooq',source_url=url,session='DAILY_DATE_ONLY_FRESHNESS_UNVERIFIED',currency=None)
        except Exception: pass
        snapshot=row.get('untimestamped_last_sale_snapshot')
        if snapshot:
            return ticker,dict(price=snapshot,as_of_utc=None,fresh_24h=False,recent_96h=False,
                source='nasdaq_screener_untimestamped_snapshot',source_url=row['metadata_source'],
                session='PROVIDER_LAST_SALE_SNAPSHOT_MARKET_TIMESTAMP_UNAVAILABLE',currency=None,
                missing_inputs=['MARKET_TIMESTAMP','EXECUTABLE_QUOTE_CONFIRMATION'])
        return ticker,{'price':None,'as_of_utc':None,'fresh_24h':False,'recent_96h':False,'source':None,'missing_reason':'ALL_FREE_PROVIDERS_UNAVAILABLE_OR_BUDGET_EXHAUSTED'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for t,q in pool.map(fallback,[r for r in selected if r['ticker'] not in result]): result[t]=q
    return result,dict(attempts)

def select(rows, original, priority, count):
    by={r['ticker']:r for r in rows}; chosen=[]
    category_priority=[]
    for field,limit in (('biotechnology_industry_pointer',250),('microcap_provider_classification',350),('emerging_industry_pointer',200)):
        category_priority.extend([r['ticker'] for r in sorted(rows,key=lambda r:r['ticker']) if r.get(field)][:limit])
    for t in original+priority+category_priority[:800]:
        if t in by and t not in chosen: chosen.append(t)
    # Round robin across exchanges keeps international listings in the active screen.
    groups={}
    for r in sorted(rows,key=lambda r:r['ticker']):
        if r.get('security_type')=='EQUITY' and r.get('exchange')!='UNKNOWN' and r['ticker'] not in chosen:
            groups.setdefault(r['exchange'],[]).append(r['ticker'])
    while len(chosen)<count and any(groups.values()):
        for group in groups.values():
            if group and len(chosen)<count: chosen.append(group.pop(0))
    return [by[t] for t in chosen[:count]]

def indexed(out,name,rows,base):
    parts=[]; batch=[]
    for row in rows:
        if len(json.dumps(dict(base,rows=batch+[row])).encode())>80000 and batch:
            part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part);batch=[]
        batch.append(row)
    if batch:
        part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part)
    dump(out/(name+'.json'),dict(base,record_count=len(rows),parts=parts))

def detailed_evidence(root, rows, existing, now, budget=240):
    """Fetch primary statements separately; no vendor fields become supported values."""
    from championship_60 import primary_series
    client=Client(root,budget)
    prior={}
    index=root/'reports/global/valuation_500.json'
    if index.exists():
        try:
            for part in json.loads(index.read_text()).get('parts',[]):
                for item in json.loads((index.parent/part).read_text()).get('rows',[]):
                    record=item.get('primary_research') or {}
                    if record.get('series'): prior[item['ticker']]=record
        except (ValueError,OSError,KeyError):
            # Existing files are untouched until a complete replacement is built.
            prior={}
    def research(row):
        if row['ticker'] in existing:
            return dict(ticker=row['ticker'],status='EXISTING_RESEARCH_PRESERVED')
        if not row.get('cik'):
            return dict(ticker=row['ticker'],status='ISSUER_PRIMARY_ADAPTER_REQUIRED',missing_inputs=['VERIFIED_ISSUER_STATEMENTS_AND_LISTED_SHARE_BASIS'])
        url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(row['cik']):010d}.json"
        try:
            body=client.get(url,86400)
            series=primary_series(row['ticker'],json.loads(body),now,int(row['cik']))
            return dict(ticker=row['ticker'],status='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED',
                series=series,source_url=url,response_sha256=hashlib.sha256(body.encode()).hexdigest(),
                scenarios=None,entry_limit=None,counts_toward_supported_coverage=False)
        except Exception as exc:
            if row['ticker'] in prior:
                return dict(prior[row['ticker']],status='PRIOR_PRIMARY_SERIES_RETAINED_CURRENT_FETCH_FAILED',
                    current_fetch_error=str(exc)[:180],prior_observed_utc=prior[row['ticker']]['series'].get('observed_utc'))
            return dict(ticker=row['ticker'],status='PRIMARY_PROVIDER_UNAVAILABLE_OR_BUDGET_LIMIT',
                source_url=url,error=str(exc)[:180],scenarios=None,entry_limit=None)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(research,rows))
    return results,client.health

def run(root=ROOT, screen_count=2000,budget=900):
    now=NOW();client=Client(root,budget)
    original=list(csv.DictReader((root/'watchlist.csv').open(encoding='utf-8-sig')))
    rows,health=universe(client,original)
    registry=root/'reports/discovery_watchlist.json'
    discovered=json.loads(registry.read_text()).get('candidates',{}) if registry.exists() else {}
    for t,r in discovered.items():
        if not any(x['ticker']==t for x in rows): rows.append(dict(ticker=t,name=r.get('name'),country='UNKNOWN',exchange='UNKNOWN',sector=r.get('sector','UNKNOWN'),security_type='EQUITY',source='existing_discovery_registry'))
    priority=['SMMT','NVDA','VKTX','RKLB','ASTS','ACHR','LUNR','RXRX','CRSP','NTLA','BEAM','DUG.AX','SKS.AX']+list(discovered)
    selected=select(rows,[r['ticker'] for r in original],priority,screen_count)
    prices,attempts=quotes(client,selected,now)
    screened=[dict(r,quote=prices[r['ticker']],screen_status='PRICE_RETRIEVED_RESEARCH_REQUIRED' if prices[r['ticker']].get('price') else 'DATA_UNAVAILABLE',entry_limit=None,buy_signal=False) for r in selected]
    detailed=select(rows,[r['ticker'] for r in original],priority,500)
    existing=json.loads((root/'reports/dynamic_earnings_92_latest.json').read_text()).get('companies',[])
    models={r['ticker']:r for r in existing}
    from valuation_engine import evaluate
    detailed=[dict(r,existing_research=models.get(r['ticker']),
        financial_triage=evaluate(r,dict(price=prices.get(r['ticker'],{}).get('price'),currency=prices.get(r['ticker'],{}).get('currency'),quote_date=(prices.get(r['ticker'],{}).get('as_of_utc') or '')[:10]),None,now),
        valuation_status='EXISTING_RESEARCH_RETAINED' if r['ticker'] in models else 'PRIMARY_EVIDENCE_REQUIRED',entry_limit=None) for r in detailed]
    evidence,evidence_health=detailed_evidence(root,detailed,models,now)
    evidence_by={r['ticker']:r for r in evidence}
    for r in detailed: r['primary_research']=evidence_by[r['ticker']]
    out=root/'reports/global';out.mkdir(parents=True,exist_ok=True)
    for name in ('universe','screen','valuation_500'):
        for old in out.glob(name+'.[0-9][0-9][0-9].json'): old.unlink()
    base=dict(schema_version='9.7',run_started_at_utc=now.isoformat(),published_at_utc=NOW().isoformat(),orders_enabled=False,orders_generated=0)
    for name,data in [('universe',rows),('screen',screened),('valuation_500',detailed)]: indexed(out,name,data,base)
    coverage={}
    for dimension in ('country','exchange','sector'):
        coverage[dimension]={}
        for r in screened:
            key=r.get(dimension) or 'UNKNOWN';c=coverage[dimension].setdefault(key,Counter())
            c['screened']+=1;c['retrieved']+=bool(r['quote'].get('price'));c['fresh_24h']+=bool(r['quote'].get('fresh_24h'))
    retrieved=sum(bool(q.get('price')) for q in prices.values());fresh=sum(bool(q.get('fresh_24h')) for q in prices.values())
    metrics=dict(base,targets={'universe':10000,'active_screen':2000,'detailed_research':500,'price_retrieval_pct':99},universe_count=len(rows),screened_count=len(selected),price_retrieved=retrieved,price_retrieval_pct=round(100*retrieved/len(selected),3),price_target_met=retrieved/len(selected)>=.99,timestamped_price_count=sum(bool(q.get('as_of_utc')) for q in prices.values()),untimestamped_price_count=sum(bool(q.get('price')) and not q.get('as_of_utc') for q in prices.values()),fresh_24h_count=fresh,fresh_24h_pct=round(100*fresh/len(selected),3),detailed_research_count=len(detailed),existing_research_rows=sum(r['ticker'] in models for r in detailed),supported_historical_valuations=sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in detailed),supported_historical_original_200=sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in original),new_supported_valuations=0,screen_categories={field:sum(bool(r.get(field)) for r in selected) for field in ('biotechnology_industry_pointer','microcap_provider_classification','emerging_industry_pointer')},coverage_by=coverage,universe_by={dimension:dict(Counter(r.get(dimension) or 'UNKNOWN' for r in rows)) for dimension in ('country','exchange','sector','source')},universe_sources=health,provider_capacity=client.health,primary_evidence_provider_capacity=evidence_health,additional_primary_series_available=sum('series' in r for r in evidence),new_primary_series_retrieved=sum(r.get('status')=='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED' for r in evidence),batch_attempts=attempts,prices_by_source=dict(Counter(q.get('source') or 'MISSING' for q in prices.values())),country_definition='Issuer domicile; UNKNOWN unless verified. Exchange location is not domicile.',limitations=['500 is research scope, not 500 supported valuations','24h is literal age, not exchange-calendar adjusted','Microcap status requires verified market capitalisation; names are not classified from price','Free provider availability and sampled retrieval do not establish sustainable capacity'])
    dump(out/'coverage.json',metrics)
    files=[{'path':'reports/global/'+p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(out.glob('*.json')) if p.name!='manifest.json']
    dump(out/'manifest.json',dict(base,files=files))
    assert all(p.stat().st_size<100000 for p in out.glob('*.json'))
    return metrics

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--screen-count',type=int,default=2000);p.add_argument('--budget-seconds',type=int,default=900);a=p.parse_args()
    print(json.dumps(run(screen_count=a.screen_count,budget=a.budget_seconds),indent=2))
