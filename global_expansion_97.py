"""Measured, additive discovery/screening. No changes to the original entry gates."""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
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
        self.health={}; self.cooldowns={}; self.network_failures=Counter(); self.endpoint_404=Counter(); self.lock=Lock()
    def cache_observed_at(self,url):
        path=self.root/'data/global_cache_97'/hashlib.sha256(url.encode()).hexdigest()
        return datetime.fromtimestamp(path.stat().st_mtime,timezone.utc) if path.exists() else None
    def get(self, url, ttl=3600):
        from urllib.parse import urlparse
        host=urlparse(url).netloc
        endpoint_family="asx_company" if host=="www.asx.com.au" and urlparse(url).path.startswith("/asx/1/company/") else None
        path=self.root/'data/global_cache_97'/hashlib.sha256(url.encode()).hexdigest()
        # Cache explicit symbol-level 404s only; never cache a price from an error.
        # Full-universe batch retrieval still runs every hour; retry individual endpoints after six hours.
        negative_eligible=host in ('query1.finance.yahoo.com','query2.finance.yahoo.com') and urlparse(url).path.startswith('/v8/finance/chart/')
        negative_path=path.with_suffix('.404')
        with self.lock:
            h=self.health.setdefault(host, Counter())
            if path.exists() and time.time()-path.stat().st_mtime<ttl:
                h['cache_hits']+=1; return path.read_text()
            if negative_eligible and negative_path.exists() and time.time()-negative_path.stat().st_mtime<21600:
                h['symbol_404_backoff_skips']+=1
                raise RuntimeError('SYMBOL_ENDPOINT_404_RETRY_DEFERRED')
            if endpoint_family and self.endpoint_404[endpoint_family]>=8:
                h["obsolete_endpoint_skips"]+=1
                raise RuntimeError("REPEATED_ENDPOINT_404")
            if time.monotonic()>self.deadline or self.cooldowns.get(host,0)>time.monotonic():
                h['budget_or_cooldown_skips']+=1
                h['budget_skips' if time.monotonic()>self.deadline else 'cooldown_skips']+=1
                raise RuntimeError('BUDGET_OR_RATE_LIMIT_COOLDOWN')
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
            if negative_eligible:negative_path.unlink(missing_ok=True)
            with self.lock:
                h['successes']+=1; h['response_bytes']+=len(r.content)
                self.network_failures[host]=0
            return r.text
        except Exception as exc:
            with self.lock:
                h['failures']+=1;h['error_'+type(exc).__name__]+=1
                if isinstance(exc,(requests.exceptions.Timeout,requests.exceptions.ConnectionError)):
                    self.network_failures[host]+=1
                    if self.network_failures[host]>=3:
                        self.cooldowns[host]=max(self.cooldowns.get(host,0),time.monotonic()+120)
                        h['network_circuit_breaker_trips']+=1
                if isinstance(exc,requests.exceptions.HTTPError) and exc.response is not None:
                    h['http_status_'+str(exc.response.status_code)]+=1
                    if negative_eligible and exc.response.status_code==404:
                        path.parent.mkdir(parents=True,exist_ok=True)
                        negative_path.touch()
                        h['symbol_404_backoff_recorded']+=1
                    if endpoint_family and exc.response.status_code==404:
                        self.endpoint_404[endpoint_family]+=1
            if ttl>=86400 and path.exists():
                with self.lock: h['stale_directory_cache_fallbacks']+=1
                return path.read_text()
            raise

def security_class(title, explicit_etf=False, asx=False):
    """Only explicit instrument descriptions override equity; never infer from missing prices."""
    title=str(title or '')
    if explicit_etf or re.search(r'\bETF\b|exchange traded fund',title,re.I):return 'ETF'
    if asx:
        if re.search(r'\b(?:ABS|RMBS|CMBS) TRUST\b|\bRESIDENTIAL SECURITIES TRUST\b|\bASSET BACKED SECURITIES\b|\bDEBENTURES\b|\bCAPITAL NOTES\b',title,re.I):return 'DEBT_SECURITY'
        if re.search(r'\b(?:AUSTRALIAN SECURITIES & INVESTMENT COMMISSION|AUSTRALIAN COMPETITION & CONSUMER COMMISSION)\b',title,re.I):return 'NON_OPERATING_AGENCY'
        return 'EQUITY'
    if re.search(r'\b(?:preferred|preference) (?:stock|share[s]?)\b|\bPfd\s+Shs\b',title,re.I):return 'PREFERRED'
    if re.search(r'\b(?:rights|units),? each (?:consisting|entitling|representing)\b',title,re.I):return 'RIGHT_OR_COMPOSITE_UNIT'
    if re.search(r'\bwarrants?\b',title,re.I):return 'WARRANT'
    if re.search(r'\b(?:ETNs?|exchange[- ]traded notes?)\b',title,re.I):return 'DEBT_SECURITY'
    if re.search(r'\b(?:debentures|notes due|bonds due|senior notes|subordinated notes)\b',title,re.I):return 'DEBT_SECURITY'
    return 'EQUITY'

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
                records=[dict(ticker=r['ticker'].replace('.','-'),cik=r.get('cik'),name=r['name'],exchange={'Nasdaq':'NASDAQ','NYSE':'NYSE','NYSE American':'NYSE_AMERICAN'}.get(r.get('exchange'),r.get('exchange') or 'UNKNOWN'),country='UNKNOWN',sector='UNKNOWN',security_type=security_class(r['name']),source=url) for r in records]
            elif name=='asx':
                lines=body.splitlines(); start=next(i for i,l in enumerate(lines) if 'ASX code' in l)
                records=[dict(ticker=r['ASX code']+'.AX',name=r['Company name'],sector=r.get('GICS industry group','UNKNOWN'),country='UNKNOWN',exchange='ASX',security_type=security_class(r['Company name'],asx=True),source=url) for r in csv.DictReader(lines[start:])]
            else:
                records=[]
                for r in csv.DictReader(io.StringIO(body),delimiter='|'):
                    ticker=r.get('Symbol') or r.get('ACT Symbol')
                    if not ticker or r.get('Test Issue')!='N': continue
                    records.append(dict(ticker=ticker.replace('$','-').replace('.','-'),name=r.get('Security Name'),security_title=r.get('Security Name'),country='UNKNOWN',exchange='NASDAQ' if name=='nasdaq' else {'N':'NYSE','A':'NYSE_AMERICAN','P':'NYSE_ARCA','Z':'CBOE','V':'IEX'}.get(r.get('Exchange'),'UNKNOWN'),sector='UNKNOWN',security_type=security_class(r.get('Security Name'),explicit_etf=r.get('ETF')=='Y'),source=url))
            for row in records:
                t=row['ticker']
                if not t or len(t)>20: continue
                # Preserve original metadata and thresholds; registry adds identity only.
                if t in rows:
                    for k in ('exchange','source','country'):
                        if row[k] not in (None,'UNKNOWN','None') or not rows[t].get(k):
                            rows[t][k]=row[k]
                    if rows[t].get('security_type')=='EQUITY': rows[t]['security_type']=row['security_type']
                    if row.get('cik'): rows[t]['cik']=row['cik']
                    if row.get('security_title'): rows[t]['security_title']=row['security_title']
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
    # SEC issuer-only rows can lack an exchange security title. Do not
    # assign a warrant identity from the symbol alone or borrow a common
    # share's financials. Keep these listings visible in the full screen.
    for row in rows.values():
        if (row.get('security_type')=='EQUITY' and not row.get('security_title')
                and row.get('exchange') in ('NYSE','NYSE_AMERICAN','NYSE_ARCA')
                and re.fullmatch(r'[A-Z]{1,6}-WT[A-Z]?',row['ticker'])):
            row['security_type']='UNVERIFIED_WARRANT_SUFFIX'
    return list(rows.values()),health

def valid_quote(price, stamp, now):
    try:
        p=float(price); d=datetime.fromtimestamp(float(stamp),timezone.utc)
        if not math.isfinite(p) or p<=0 or d>now+timedelta(minutes=5): return None
        age=(now-d).total_seconds()
        return {'price':p,'as_of_utc':d.isoformat(),'age_seconds':round(age),'fresh_24h':0<=age<=86400,'recent_96h':0<=age<=345600,'session':'LAST_TRADE_PROVIDER_TIMESTAMP_NOT_EXECUTABLE'}
    except (ValueError,TypeError,OverflowError,OSError): return None

def nasdaq_info_quote(payload,ticker,now):
    from zoneinfo import ZoneInfo
    data=payload.get('data') or {}
    if str(data.get('symbol','')).upper().replace('.','-')!=ticker.upper().replace('.','-'):return None
    item=data.get('primaryData') or {}
    raw=str(item.get('lastSalePrice','')).replace('$','').replace(',','').strip()
    try:px=float(raw)
    except (ValueError,TypeError):return None
    if not math.isfinite(px) or px<=0:return None
    stamp=str(item.get('lastTradeTimestamp','')).strip()
    moment=None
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

def asx_public_quote(payload,ticker,now):
    """Public exchange company snapshot; date-only last trade is not a timestamp."""
    if not ticker.endswith('.AX'):return None
    share=payload.get('primary_share') or {}
    if not isinstance(share,dict) or share.get('code')!=ticker[:-3] or share.get('suspended') is True:return None
    p=share.get('last_price');raw=share.get('last_trade_date')
    try:
        if isinstance(p,bool) or not isinstance(p,(int,float)) or not math.isfinite(p) or p<=0:return None
        date=datetime.fromisoformat(str(raw)).date()
        if date>now.date() or (now.date()-date).days>7:return None
    except (TypeError,ValueError):return None
    # Midnight convention is a trading date, not last-trade time. No freshness inflation.
    return {'price':p,'quote_date':date.isoformat(),'as_of_utc':None,'fresh_24h':False,'recent_96h':False,
        'currency':'AUD','source':'asx_public_company_snapshot','session':'DATED_EXCHANGE_SNAPSHOT_NOT_EXECUTABLE',
        'missing_inputs':['EXACT_MARKET_TRADE_TIMESTAMP','EXECUTABLE_BROKER_QUOTE']}

def preferred_provider_alias(row):
    # Only explicitly classified preferred exchange series, never common shares.
    m=re.fullmatch(r"([A-Z]{1,6})-([A-Z])",row.get("ticker",""))
    if not m or row.get("security_type")!="PREFERRED" or row.get("exchange") not in ("NYSE","NASDAQ","NYSE_AMERICAN"):
        return None
    return m.group(1)+"-P"+m.group(2)

def needs_session_recovery(quote,venue,now,windows):
    state=session_freshness(quote,venue,now,windows)
    if state in ("CURRENT_OPEN_SESSION","LATEST_COMPLETED_SESSION"):
        return False
    if state=="EXCHANGE_CALENDAR_UNVERIFIED":
        return not quote.get("fresh_24h")
    return True

def quotes(client, selected, now):
    result={}; attempts=Counter()
    # Spark is batched separately from chart fallback; failures do not mean zero prices.
    def batch_job(batch, host='query1.finance.yahoo.com', intraday=False):
        found={}
        requested={r['ticker']:r for r in batch}
        params='range=1d&interval=5m' if intraday else 'range=5d&interval=1d'
        url='https://'+host+'/v7/finance/spark?'+params+'&symbols='+','.join(requested)
        try:
            obj=json.loads(client.get(url,300))
            for item in obj.get('spark',{}).get('result',[]):
                if not isinstance(item,dict) or item.get('symbol') not in requested:continue
                responses=item.get('response')
                if not isinstance(responses,list) or not responses or not isinstance(responses[0],dict):continue
                meta=responses[0].get('meta')
                if not isinstance(meta,dict):continue
                if meta.get('symbol') and meta['symbol'].upper()!=str(item.get('symbol','')).upper():continue
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if intraday:
                    ticker=item['symbol']
                    row=requested[ticker]
                    currency='AUD' if row['exchange']=='ASX' else 'USD'
                    if (q and q['fresh_24h'] and meta.get('symbol')==ticker and meta.get('currency')==currency
                            and not needs_session_recovery(q,row['exchange'],NOW(),windows)):
                        found[ticker]=dict(q,source='yahoo_spark_intraday',source_url=url,
                                           currency=currency,execution_status='NOT_EXECUTABLE')
                    continue
                if q:
                    previous=meta.get('chartPreviousClose')
                    move=(q['price']/previous-1)*100 if isinstance(previous,(int,float)) and previous>0 else None
                    found[item['symbol']]=dict(q,source='yahoo_spark' if host=='query1.finance.yahoo.com' else 'yahoo_spark_secondary',source_url=url,currency=meta.get('currency'),change_from_range_start_pct=move,volume=meta.get('regularMarketVolume'))
            return found,False
        except Exception: return found,True
    batches=[selected[offset:offset+20] for offset in range(0,len(selected),20)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found,failed in pool.map(batch_job,batches):
            result.update(found);attempts['spark_batch_failures']+=failed
    # Retry missing or stale market samples in batches before individual provider calls.
    windows=market_session_windows(NOW())
    def needs_recovery(row):
        q=result.get(row['ticker'],{})
        # A verified last completed regular session does not need repeated
        # weekend/holiday requests solely to satisfy a literal 24-hour clock.
        return needs_session_recovery(q,row.get('exchange'),NOW(),windows)
    unresolved=[r for r in selected if needs_recovery(r)]
    attempts['closed_session_retries_avoided']=sum(not result.get(r['ticker'],{}).get('fresh_24h') and not needs_recovery(r) for r in selected)
    recovery_batches=[unresolved[i:i+20] for i in range(0,len(unresolved),20)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found,failed in pool.map(lambda batch:batch_job(batch,'query2.finance.yahoo.com'),recovery_batches):
            attempts['secondary_spark_batch_failures']+=failed
            for ticker,q in found.items():
                old=result.get(ticker,{})
                if not old.get('as_of_utc') or q['as_of_utc']>old['as_of_utc']:
                    result[ticker]=q
                    attempts['secondary_spark_improvements']+=1
    canonical={r["ticker"] for r in selected}
    aliases={}
    alias_collisions=set()
    for row in selected:
        if result.get(row["ticker"],{}).get("price"):continue
        alias=preferred_provider_alias(row)
        if alias and alias not in canonical:
            if alias in aliases and aliases[alias]!=row["ticker"]:
                alias_collisions.add(alias)
            else: aliases[alias]=row["ticker"]
    for alias in alias_collisions: aliases.pop(alias,None)
    attempts['ambiguous_preferred_aliases_excluded']=len(alias_collisions)
    alias_rows=[{"ticker":a} for a in sorted(aliases)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found,failed in pool.map(batch_job,[alias_rows[i:i+20] for i in range(0,len(alias_rows),20)]):
            attempts["preferred_alias_batch_failures"]+=failed
            for alias,q in found.items():
                if alias in aliases and q.get("currency")=="USD":
                    result[aliases[alias]]=dict(q,provider_symbol=alias,source="yahoo_preferred_series_alias",
                       identity_basis="EXPLICIT_PREFERRED_EXCHANGE_SERIES_PROVIDER_SYMBOL",execution_status="NOT_EXECUTABLE")
                    attempts["preferred_alias_recovered"]+=1
    def fallback(row):
        ticker=row['ticker']
        # Never replace a valid earlier provider quote with an older or undated sample.
        best=dict(result.get(ticker,{ }))
        def consider(q):
            nonlocal best
            if not q.get('price'):return
            old_stamp=best.get('as_of_utc');new_stamp=q.get('as_of_utc')
            if (not best.get('price') or (new_stamp and (not old_stamp or new_stamp>old_stamp))):best=q
        for host in ('query1.finance.yahoo.com','query2.finance.yahoo.com'):
            intraday=bool(best.get('price') and windows.get(row.get('exchange'),{}).get('open'))
            query='range=1d&interval=5m&includePrePost=true' if intraday else 'range=5d&interval=1d'
            url=f'https://{host}/v8/finance/chart/{ticker}?{query}'
            try:
                meta=json.loads(client.get(url,300))['chart']['result'][0]['meta']
                q=valid_quote(meta.get('regularMarketPrice'),meta.get('regularMarketTime'),NOW())
                if q and (not meta.get('symbol') or meta['symbol'].upper()==ticker.upper()):
                    consider(dict(q,source=host,source_url=url,currency=meta.get('currency')))
                    if not needs_session_recovery(best,row.get('exchange'),NOW(),windows):return ticker,best
            except Exception: pass
        nasdaq_snapshot=None
        if row.get('exchange') in ('NASDAQ','NYSE','NYSE_AMERICAN','NYSE_ARCA','CBOE','IEX','OTC') and row.get('security_type')=='EQUITY':
            from urllib.parse import quote
            url='https://api.nasdaq.com/api/quote/'+quote(ticker,safe='')+'/info?assetclass=stocks'
            try:
                q=nasdaq_info_quote(json.loads(client.get(url,300)),ticker,NOW())
                if q:
                    q['source_url']=url
                    consider(q)
                    if not needs_session_recovery(best,row.get('exchange'),NOW(),windows):return ticker,best
                    nasdaq_snapshot=q
            except Exception:pass
        # Query ASX even when Yahoo has a stale trade. Retain both observations
        # when the exchange supplies only a newer trading date, never invent time.
        if ticker.endswith('.AX') and row.get('exchange')=='ASX':
            from urllib.parse import quote
            url='https://www.asx.com.au/asx/1/company/'+quote(ticker[:-3],safe='')+'?fields=primary_share'
            try:
                aq=asx_public_quote(json.loads(client.get(url,300)),ticker,NOW())
                if aq:
                    aq=dict(aq,source_url=url)
                    if not best.get('price'):return ticker,aq
                    best['exchange_date_only_observation']=aq
            except Exception:pass
        # Preserve timestamped observation even if the exchange snapshot is newer.
        if best.get('as_of_utc'):return ticker,best
        # Stooq fallback has a day, not an intraday timestamp. Never label it fresh.
        # Do not silently map an unidentified or foreign listing to a US security.
        stooq_venue_verified=row.get('exchange') in ('ASX','NASDAQ','NYSE','NYSE_AMERICAN','NYSE_ARCA','CBOE','IEX','OTC')
        symbol=ticker[:-3]+'.au' if ticker.endswith('.AX') else ticker.lower()+'.us'
        url=f'https://stooq.com/q/l/?s={symbol}&f=sd2t2ohlcv&h&e=csv'
        try:
            if not stooq_venue_verified:raise ValueError('NO_VERIFIED_STOOQ_VENUE_MAPPING')
            r=next(csv.DictReader(io.StringIO(client.get(url,900))))
            p=float(r['Close']); day=datetime.strptime(r['Date'],'%Y-%m-%d').date()
            if math.isfinite(p) and p>0 and day<=now.date():
                return ticker,dict(price=p,quote_date=str(day),as_of_utc=None,fresh_24h=False,recent_96h=False,source='stooq',source_url=url,session='DAILY_DATE_ONLY_FRESHNESS_UNVERIFIED',currency=None)
        except Exception: pass
        if best.get('price'):return ticker,best
        if nasdaq_snapshot:return ticker,nasdaq_snapshot
        snapshot=row.get('untimestamped_last_sale_snapshot')
        if snapshot:
            return ticker,dict(price=snapshot,as_of_utc=None,fresh_24h=False,recent_96h=False,
                source='nasdaq_screener_untimestamped_snapshot',source_url=row['metadata_source'],
                session='PROVIDER_LAST_SALE_SNAPSHOT_MARKET_TIMESTAMP_UNAVAILABLE',currency=None,
                missing_inputs=['MARKET_TIMESTAMP','EXECUTABLE_QUOTE_CONFIRMATION'])
        return ticker,{'price':None,'as_of_utc':None,'fresh_24h':False,'recent_96h':False,'source':None,'missing_reason':'ALL_FREE_PROVIDERS_UNAVAILABLE_OR_BUDGET_EXHAUSTED'}
    # Prioritise completely missing prices, then stale prices; each has a bounded provider budget.
    # Recover in bulk before spending the remaining time on single symbols, under the existing Client deadline, cache and cooldowns.
    # Use a distinct intraday request. Only regular-market metadata is a trade.
    gaps=[r for r in selected if r.get('security_type')=='EQUITY'
          and r.get('exchange') in ('NASDAQ','NYSE','NYSE_AMERICAN','NYSE_ARCA','CBOE','IEX','OTC','ASX')
          and (needs_recovery(r) or not result.get(r['ticker'],{}).get('currency'))]
    attempts['intraday_equity_candidates']=len(gaps)
    with ThreadPoolExecutor(max_workers=4) as pool:
        groups=[gaps[i:i+20] for i in range(0,len(gaps),20)]
        for found,failed in pool.map(lambda group:batch_job(group,intraday=True),groups):
            attempts['intraday_batch_failures']+=failed
            for ticker,q in found.items():
                old=result.get(ticker,{})
                if old.get('currency') and old['currency']!=q['currency']:continue
                if old.get('as_of_utc') and old['as_of_utc']>=q['as_of_utc']:continue
                result[ticker]=q
                attempts['intraday_equities_recovered']+=1
    pending=[r for r in selected if needs_recovery(r)]
    missing=[r for r in pending if not result.get(r['ticker'],{}).get('price')]
    stale=[r for r in pending if result.get(r['ticker'],{}).get('price')]
    # Unknown-calendar stale rows rotate rather than monopolising provider budget.
    stale.sort(key=lambda r:(r.get('exchange') not in windows,r['ticker']))
    unknown=[r for r in stale if r.get('exchange') not in windows]
    known=[r for r in stale if r.get('exchange') in windows]
    known.sort(key=lambda r:(r.get("security_type")!="EQUITY",r["ticker"]))
    if len(known)>600:
        eq=[r for r in known if r.get("security_type")=="EQUITY"]
        other=[r for r in known if r.get("security_type")!="EQUITY"]
        def rotate(group,n):
            if not group:return []
            off=(int(now.timestamp()//3600)*n)%len(group)
            return (group[off:]+group[:off])[:n]
        picked=rotate(eq,480)+rotate(other,120)
        seen={r["ticker"] for r in picked}
        picked += [r for r in known if r["ticker"] not in seen][:max(0,600-len(picked))]
        attempts["individual_known_calendar_deferred"]=len(known)-len(picked)
        known=picked
    unknown_total=len(unknown)
    if unknown:
        offset=(int(now.timestamp()//3600)*200)%len(unknown)
        unknown=(unknown[offset:]+unknown[:offset])[:200]
    attempts['individual_unknown_calendar_deferred']=unknown_total-len(unknown)
    # Rotate within priority groups so a deadline/cooldown cannot repeatedly starve the same symbols.
    missing.sort(key=lambda r:r['ticker'])
    missing_groups={}
    for row in missing:
        key=(row.get('security_type')!='EQUITY',row.get('exchange') in ('UNKNOWN','OTC'))
        missing_groups.setdefault(key,[]).append(row)
    missing=[]
    for key,group in sorted(missing_groups.items()):
        offset=(int(now.timestamp()//3600)*137)%len(group)
        missing.extend(group[offset:]+group[:offset])
    pending=missing+known+unknown
    attempts['individual_missing_price_candidates']=len(missing)
    attempts['individual_stale_recovery_candidates']=sum(bool(result.get(r['ticker'],{}).get('price')) for r in pending)
    # Do not mutate the dictionary read by concurrent fallback tasks.
    with ThreadPoolExecutor(max_workers=4) as pool:
        recovered=list(pool.map(fallback,pending))
    for t,q in recovered:
        old=result.get(t,{})
        if q.get('fresh_24h') and not old.get('fresh_24h'):attempts['individual_freshness_improvements']+=1
        result[t]=q
    return result,dict(attempts)

def select(rows, original, priority, count):
    by={r['ticker']:r for r in rows}; chosen=[]
    category_priority=[]
    for field,limit in (('biotechnology_industry_pointer',250),('microcap_provider_classification',350),('emerging_industry_pointer',200)):
        category_priority.extend([r['ticker'] for r in sorted(rows,key=lambda r:r['ticker']) if r.get(field) and r.get('security_type')=='EQUITY'][:limit])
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

def write_manifest(out,base):
    """Keep every hash-addressed file discoverable even beyond 100 KB."""
    for p in out.glob("manifest.part*.json"):p.unlink()
    files=[{"path":"reports/global/"+p.name,"bytes":p.stat().st_size,
            "sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
           for p in sorted(out.glob("*.json")) if p.name!="manifest.json"]
    manifest=dict(base,files=files)
    raw=json.dumps(manifest,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    if len(raw)<95000:
        dump(out/"manifest.json",manifest)
        return
    parts=[]
    for i in range(0,len(files),400):
        name=f"manifest.part{i//400:03}.json"
        blob=dump(out/name,dict(base,files=files[i:i+400]))
        parts.append({"path":"reports/global/"+name,"bytes":len(blob),
                      "sha256":hashlib.sha256(blob).hexdigest()})
    dump(out/"manifest.json",dict(base,files=[],manifest_parts=parts,file_count=len(files)))

def indexed(out,name,rows,base):
    parts=[]; batch=[]
    for row in rows:
        if len(json.dumps(dict(base,rows=batch+[row])).encode())>80000 and batch:
            part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part);batch=[]
        batch.append(row)
    if batch:
        part=f'{name}.{len(parts):03}.json';dump(out/part,dict(base,rows=batch));parts.append(part)
    dump(out/(name+'.json'),dict(base,record_count=len(rows),parts=parts))

def detailed_evidence(root, rows, existing, now, budget=240, previous=None):
    """Fetch primary statements separately; no vendor fields become supported values."""
    from championship_60 import primary_series
    client=Client(root,budget)
    prior=dict(previous or {})
    index=root/'reports/global/valuation_500.json'
    if previous is None and index.exists():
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
            observed=client.cache_observed_at(url)
            if not observed or observed>NOW()+timedelta(seconds=5):raise ValueError('CACHE_OBSERVATION_TIMESTAMP_UNVERIFIED')
            series=primary_series(row['ticker'],json.loads(body),min(observed,NOW()),int(row['cik']))
            return dict(ticker=row['ticker'],status='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED',
                series=series,source_url=url,response_sha256=hashlib.sha256(body.encode()).hexdigest(),
                scenarios=None,entry_limit=None,counts_toward_supported_coverage=False)
        except Exception as exc:
            if (prior.get(row['ticker']) or {}).get('series'):
                return dict(prior[row['ticker']],status='PRIOR_PRIMARY_SERIES_RETAINED_CURRENT_FETCH_FAILED',
                    current_fetch_error=str(exc)[:180],prior_observed_utc=prior[row['ticker']]['series'].get('observed_utc'))
            return dict(ticker=row['ticker'],status='PRIMARY_PROVIDER_UNAVAILABLE_OR_BUDGET_LIMIT',
                source_url=url,error=str(exc)[:180],scenarios=None,entry_limit=None)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(research,rows))
    return results,client.health

from championship_110 import sector_method

def historical_eligibility(row):
    title=str(row.get('security_title') or '')
    industry=str(row.get('industry') or '')
    sector=str(row.get('sector') or '')
    if (row.get('country')!='United States' or row.get('exchange') not in ('NASDAQ','NYSE','NYSE_AMERICAN')
        or row.get('security_type')!='EQUITY' or row.get('issuer_listed_tickers')!=1
        or not re.search(r'\bcommon (stock|shares)\b',title,re.I)
        or re.search(r'\b(class|preferred|warrant|unit|rights|depositary|adr)\b',title,re.I)):
        return 'VERIFIED_DOMESTIC_SINGLE_COMMON_SHARE_BASIS_REQUIRED'
    if sector_method(row):return None
    if (sector not in ('Technology','Industrials','Consumer Discretionary','Consumer Staples','Telecommunications')
        or industry in ('','UNKNOWN') or re.search(r'biotech|pharma|bank|insurance|financial|reit|real estate|mining|oil|gas|exploration|asset management|holding compan',industry,re.I)):
        return 'SPECIALIST_OR_UNVERIFIED_SECTOR_MODEL_REQUIRED'
    return None

def global_historical_model(row, record, quote, now, cfg):
    """Apply the existing validated historical DCF/earnings model only to identifiable
    domestic single-class common stock. Other sectors/share bases remain blocked."""
    from championship_60 import combine_periods, scenario_values
    from championship_90 import reconcile, recent
    series=record.get('series') or {}
    out=dict(status='EVIDENCE_BLOCKED',scenarios=None,entry_limit=None,
             counts_toward_supported_coverage=False,missing_inputs=[])
    def blocked(*flags):
        out['missing_inputs']=list(flags);return out
    eligibility=historical_eligibility(row)
    if eligibility:return blocked(eligibility)
    if (not series or str(series.get('cik'))!=str(row.get('cik')) or series.get('ticker')!=row.get('ticker')
        or not recent(series.get('observed_utc'),now,cfg['sec_refresh_days']+4)
        or series.get('status')!='OFFICIAL_SEC_COMPANYFACTS_RETRIEVED'
        or not re.fullmatch(r'[a-f0-9]{64}',series.get('evidence_hash_sha256') or '')):
        return blocked('CURRENT_IDENTITY_MATCHED_PRIMARY_SERIES_REQUIRED')
    if any(f.get('form') not in ('10-K','10-K/A') for k,facts in series.get('annual_facts',{}).items()
           if k not in ('shares','equity','assets','liabilities') for f in facts):
        return blocked('DOMESTIC_ANNUAL_FILING_BASIS_REQUIRED')
    if quote.get('currency')!='USD' or not quote.get('price') or not recent((quote.get('as_of_utc') or '')[:10],now,7):
        return blocked('CURRENT_DATED_USD_PRICE_REQUIRED')
    normalized,audit=reconcile(series,'USD',None,None,now)
    if not normalized:return blocked(*audit['flags'])
    method=sector_method(row) or 'NORMALIZED_EARNINGS_AND_DCF'
    vals,assumptions,flags=scenario_values(method,combine_periods(normalized),normalized,cfg,now)
    if not vals or flags:return blocked(*(flags or ['HISTORICAL_MODEL_UNAVAILABLE']))
    return dict(status='PRIMARY_INPUTS_RECONCILED_FORECASTS_HYPOTHETICAL',scenarios=vals,
        method=method,assumptions=assumptions,reconciliation=audit,source_url=series['source_url'],
        evidence_hash_sha256=series['evidence_hash_sha256'],financial_observed_utc=series['observed_utc'],
        price=quote['price'],currency='USD',entry_limit=None,buy_signal=False,orders_enabled=False,
        counts_toward_supported_coverage=True,missing_inputs=[],
        limitations='Historical scenario only; forward guidance, current capital structure and execution review remain required.')

def recovery_batch(candidates,prior,limit=40):
    """Unattempted equities first, then oldest attempts; the limit is per run only."""
    return sorted(candidates,key=lambda r:((prior.get(r["ticker"]) or {}).get("last_attempt_at_utc") or "",r["ticker"]))[:limit]

def renewal_batch(eligible, prior, now, count):
    """Prefer expiring supported models, then matched statements, without retrying outages hourly."""
    from championship_110 import recent
    due=[]
    for row in eligible:
        t=row['ticker']
        old=prior.get(t) or {}
        series=(old.get('primary_research') or {}).get('series') or {}
        if not row.get('cik') or not series or str(series.get('cik'))!=str(row['cik']):
            continue
        observed=series.get('observed_utc')
        if recent(observed,now,6*86400) or recent(old.get('last_attempt_at_utc'),now,86400):
            continue
        model=old.get('historical_model') or {}
        due.append((not model.get('counts_toward_supported_coverage'),
                    bool(historical_eligibility(row)),observed or '',t,row))
    return [item[-1] for item in sorted(due)[:count]]


def supplemental_historical_recovery(root, screened, excluded, issuer_counts, now, cfg, limit=80, renewal_limit=0):
    """Persist independent supplemental research, revalidate retained evidence with current prices."""
    prior={}
    index=root/'reports/global/valuation_recovery.json'
    if index.exists():
        for part in json.loads(index.read_text())['parts']:
            for item in json.loads((index.parent/part).read_text())['rows']:
                prior[item['ticker']]=item
    eligible={}
    historical=[]
    expanded=[]
    for r in screened:
        if r['ticker'] in excluded or r.get('security_type')!='EQUITY':continue
        item=dict(r,issuer_listed_tickers=issuer_counts.get(str(r['cik']),0) if r.get('cik') else 0)
        q=item.get('quote') or {}
        eligible[r['ticker']]=item
        if r.get('cik') and not historical_eligibility(item) and q.get('price') and q.get('currency')=='USD' and q.get('as_of_utc'):
            historical.append(item)
        else:
            expanded.append(item)
    # Preserve capacity for the proven historical-model route while guaranteeing
    # research access to other sectors, share classes, venues and missing quotes.
    # Each pool rotates by oldest attempt; no lifetime research ceiling.
    # Reserve capacity for both routes, then spend the remaining budget on never-reviewed / oldest candidates globally.
    # Small batches preserve the original round-robin contract.
    reserve=max(1,limit//4) if limit>=2 else 0
    batch=recovery_batch(historical,prior,reserve)+recovery_batch(expanded,prior,reserve)
    selected={r['ticker'] for r in batch}
    from research_111 import refresh_targets
    # Prioritise recoverable gaps over repeated downloads of intact filings.
    review=read_review_feedback(root,now)
    targeted = refresh_targets(root, {t:r for t,r in eligible.items() if t not in selected},
                               prior, now, min(limit//4, max(0,limit-len(batch))))
    if review:
        from championship_110 import recent
        pool=[r for r in eligible.values() if r['ticker'] not in selected
              and r['ticker'] in review and r.get('cik')
              and not recent(prior.get(r['ticker'],{}).get('last_attempt_at_utc'),now,86400)]
        promoted=recovery_batch(pool,prior,min(limit//8,max(0,limit-len(batch))))
        targeted=(promoted+[r for r in targeted if r not in promoted])[:limit//4]
    batch += targeted
    selected.update(r['ticker'] for r in targeted)
    batch+=recovery_batch([r for r in eligible.values() if r['ticker'] not in selected],prior,max(0,limit-len(batch)))
    # Separate renewal capacity keeps the existing broad rotation intact.
    seen={r['ticker'] for r in batch}
    renewals=renewal_batch((r for t,r in eligible.items() if t not in seen),prior,now,renewal_limit)
    batch.extend(renewals)
    previous={ticker:item.get('primary_research') or {} for ticker,item in prior.items()}
    evidence,health=detailed_evidence(root,batch,{},now,budget=120,previous=previous)
    updated={r['ticker']:r for r in evidence}
    output=[]
    for ticker in sorted(set(prior)|set(updated)):
        old=prior.get(ticker) or {}
        current=eligible.get(ticker)
        record=updated.get(ticker) or old.get('primary_research') or {}
        last_attempt=now.isoformat() if ticker in updated else old.get('last_attempt_at_utc')
        if current:
            model=global_historical_model(current,record,current['quote'],NOW(),cfg)
            # Preserve the underlying retrieved observations for later revalidation,
            # even if the current model is blocked by a sector or share-basis check.
            retained=record
        else:
            model={'status':'NOT_IN_CURRENT_ELIGIBLE_SCREEN','counts_toward_supported_coverage':False,'scenarios':None,
                'entry_limit':None,'missing_inputs':['CURRENT_ELIGIBLE_SCREEN_AND_QUOTE_REQUIRED'],'orders_enabled':False}
            retained=record
        output.append(dict(ticker=ticker,primary_research=retained,historical_model=model,
            last_attempt_at_utc=last_attempt,orders_enabled=False,buy_signal=False,
            prior_supported_model=old.get('historical_model') if (old.get('historical_model') or {}).get('counts_toward_supported_coverage') and not model.get('counts_toward_supported_coverage') else old.get('prior_supported_model')))
    current_reviewed=set(eligible)&(set(prior)|set(updated))
    summary={'renewal_attempts':len(renewals),'targeted_refresh_count':len(targeted),'eligible_additional_companies':len(eligible),'attempted_this_run':len(batch),'reviewed_total':len(output),
        'current_equities_reviewed':len(current_reviewed),'current_equities_not_yet_reviewed':len(eligible)-len(current_reviewed),
        'historical_model_route_eligible':len(historical),'expanded_research_route_eligible':len(expanded),
        'new_unique_attempts_this_run':sum(r['ticker'] not in prior for r in batch),
        'primary_series_current_equities':sum(bool(r['primary_research'].get('series')) for r in output if r['ticker'] in eligible),
        'scope_note':'All classified equities outside the baseline; attempts and retained evidence are not completed valuations.',
        'current_supported':sum(bool(r['historical_model'].get('counts_toward_supported_coverage')) for r in output),
        'provider_capacity':health,'blockers':dict(Counter(k for r in output for k in r['historical_model'].get('missing_inputs',[])))}
    return output,summary

def read_review_feedback(root,now):
    from championship_110 import recent,read
    try:
        d=read(root/'reports/execution_104/issuer_checks_120.json',{})
        if recent(d.get('screen_utc'),now,48*3600):
            return {r['ticker'] for r in d.get('rows',[]) if r.get('next_check') in (
                'REFRESH_SEC_SERIES','CURRENT_ANNUAL_USD_FILING_REQUIRED',
                'RECONCILE_LATEST_PERIOD_AND_ACCESSION','VERIFY_ISSUER_AND_FILING')}
    except (ValueError,TypeError,KeyError,AttributeError,OSError):
        pass
    return set()

def market_session_windows(now):
    """Use actual exchange holidays and session close times; unknown venues stay unknown."""
    import exchange_calendars as xc
    import pandas as pd
    result={}
    for venue,name in (("NYSE","XNYS"),("ASX","XASX"),("NASDAQ","XNYS"),("NYSE_AMERICAN","XNYS"),("NYSE_ARCA","XNYS"),("CBOE","XNYS"),("IEX","XNYS")):
        try:
            cal=xc.get_calendar(name)
            days=cal.sessions_in_range(pd.Timestamp((now-timedelta(days=14)).date()),pd.Timestamp((now+timedelta(days=1)).date()))
            intervals=[(cal.session_open(d).to_pydatetime(),cal.session_close(d).to_pydatetime()) for d in days]
            active=next(((a,b) for a,b in intervals if a<=now<b),None)
            completed=[(a,b) for a,b in intervals if b<=now]
            if active:result[venue]={"open":True,"required_since":max(active[0],now-timedelta(minutes=20))}
            elif completed:result[venue]={"open":False,"required_since":completed[-1][1]-timedelta(minutes=20)}
        except Exception:continue
    return result

def session_freshness(quote,venue,now,windows):
    if not quote.get("price"):return "PRICE_MISSING"
    window=windows.get(venue)
    if not window:return "EXCHANGE_CALENDAR_UNVERIFIED"
    try:ts=datetime.fromisoformat(str(quote.get("as_of_utc")).replace("Z","+00:00"))
    except (ValueError,TypeError):return "TIMESTAMP_MISSING"
    if ts.tzinfo is None or ts>now:return "TIMESTAMP_INVALID"
    if ts>=window["required_since"]:return "CURRENT_OPEN_SESSION" if window["open"] else "LATEST_COMPLETED_SESSION"
    return "STALE_FOR_SESSION"

def run(root=ROOT, screen_count=0,budget=900):
    now=NOW();client=Client(root,budget)
    original=list(csv.DictReader((root/'watchlist.csv').open(encoding='utf-8-sig')))
    rows,health=universe(client,original)
    registry=root/'reports/discovery_watchlist.json'
    discovered=json.loads(registry.read_text()).get('candidates',{}) if registry.exists() else {}
    for t,r in discovered.items():
        if not any(x['ticker']==t for x in rows): rows.append(dict(ticker=t,name=r.get('name'),country='UNKNOWN',exchange='UNKNOWN',sector=r.get('sector','UNKNOWN'),security_type='EQUITY',source='existing_discovery_registry'))
    priority=['SMMT','NVDA','VKTX','RKLB','ASTS','ACHR','LUNR','RXRX','CRSP','NTLA','BEAM','DUG.AX','SKS.AX']+list(discovered)
    prior_screen={}
    previous_index=root/'reports/global/screen.json'
    if previous_index.exists():
        try:
            for part in json.loads(previous_index.read_text()).get('parts',[]):
                for item in json.loads((previous_index.parent/part).read_text()).get('rows',[]):prior_screen[item['ticker']]=item
        except (OSError,ValueError,KeyError):prior_screen={}
    # Zero means the entire current discovery universe, including instruments
    # that can be monitored but must never enter discretionary equity selection.
    full_universe_mode=screen_count==0
    if screen_count<0: raise ValueError('SCREEN_COUNT_MUST_BE_NONNEGATIVE')
    if full_universe_mode:
        preferred=select(rows,[r['ticker'] for r in original],priority,2000)
        seen={r['ticker'] for r in preferred}
        selected=preferred+[r for r in sorted(rows,key=lambda x:x['ticker']) if r['ticker'] not in seen]
        if len(selected)!=len(rows) or len({r['ticker'] for r in selected})!=len(rows):
            raise ValueError('FULL_UNIVERSE_SCREEN_NOT_COMPLETE')
    else:
        selected=select(rows,[r['ticker'] for r in original],priority,screen_count)
    prices,attempts=quotes(client,selected,now)
    screened=[dict(r,quote=prices[r['ticker']],screen_status='PRICE_RETRIEVED_RESEARCH_REQUIRED' if prices[r['ticker']].get('price') else 'DATA_UNAVAILABLE',entry_limit=None,buy_signal=False) for r in selected]
    # Retain last sourced observations separately from current-run retrieval.
    # Never substitute a previous price into current coverage or buy inputs.
    for r in screened:
        old=prior_screen.get(r['ticker'],{}); q=old.get('quote') or {}
        if r['quote'].get('price') or not q.get('source_url') or old.get('exchange')!=r.get('exchange') or old.get('security_type')!=r.get('security_type') or old.get('cik')!=r.get('cik'):continue
        try:
            ts=datetime.fromisoformat(q['as_of_utc']); age=(NOW()-ts).total_seconds()
            p=float(q['price'])
            if math.isfinite(p) and p>0 and 0<=age<=7*86400:
                r['prior_quote_observation']={'price':p,'as_of_utc':q['as_of_utc'],'currency':q.get('currency'),'source_url':q['source_url'],'age_seconds':round(age),'status':'CARRIED_FORWARD_NOT_CURRENT_RETRIEVAL_NOT_EXECUTABLE'}
        except (KeyError,ValueError,TypeError):pass
    detailed=select(rows,[r['ticker'] for r in original],priority,500)
    existing=json.loads((root/'reports/dynamic_earnings_92_latest.json').read_text()).get('companies',[])
    models={r['ticker']:r for r in existing}
    from valuation_engine import evaluate
    detailed=[dict(r,existing_research=models.get(r['ticker']),
        financial_triage=evaluate(r,dict(price=prices.get(r['ticker'],{}).get('price'),currency=prices.get(r['ticker'],{}).get('currency'),quote_date=(prices.get(r['ticker'],{}).get('as_of_utc') or '')[:10]),None,now),
        valuation_status='EXISTING_RESEARCH_RETAINED' if r['ticker'] in models else 'PRIMARY_EVIDENCE_REQUIRED',entry_limit=None) for r in detailed]
    evidence,evidence_health=detailed_evidence(root,detailed,models,now)
    evidence_by={r['ticker']:r for r in evidence}
    from championship_60 import validate_cfg, DEFAULT_ASSUMPTIONS
    config_path=root/'settings/championship_60.json'
    cfg=validate_cfg(json.loads(config_path.read_text()) if config_path.exists() else DEFAULT_ASSUMPTIONS)
    issuer_counts=Counter(str(r['cik']) for r in rows if r.get('cik'))
    for r in detailed:
        r['primary_research']=evidence_by[r['ticker']]
        if r['ticker'] not in models:
            r['issuer_listed_tickers']=issuer_counts.get(str(r.get('cik')),0)
            r['historical_model']=global_historical_model(r,r['primary_research'],prices.get(r['ticker'],{}),NOW(),cfg)
            if r['historical_model']['counts_toward_supported_coverage']:
                r['valuation_status']='NEW_PRIMARY_HISTORICAL_SCENARIO_SUPPORTED'
    newly_supported=sum(bool((r.get('historical_model') or {}).get('counts_toward_supported_coverage')) for r in detailed)
    # Keep explicit blocker counts so collected filings are not mistaken for models.
    model_gaps=Counter()
    for row in detailed:
        if row['ticker'] in models:
            historic=(models[row['ticker']].get('historical') or {})
            if not historic.get('scenarios'):
                model_gaps.update(historic.get('missing_inputs') or ['EXISTING_HISTORICAL_MODEL_UNSUPPORTED'])
        elif not row['historical_model'].get('counts_toward_supported_coverage'):
            model_gaps.update(row['historical_model'].get('missing_inputs') or ['NEW_HISTORICAL_MODEL_UNSUPPORTED'])
    supplemental,supplemental_metrics=supplemental_historical_recovery(root,screened,set(models)|{r['ticker'] for r in detailed},issuer_counts,now,cfg,renewal_limit=80)
    out=root/'reports/global';out.mkdir(parents=True,exist_ok=True)
    for name in ('universe','screen','valuation_500','valuation_recovery'):
        for old in out.glob(name+'.[0-9]*.json'): old.unlink()
    base=dict(schema_version='9.7',run_started_at_utc=now.isoformat(),published_at_utc=NOW().isoformat(),orders_enabled=False,orders_generated=0)
    for name,data in [('universe',rows),('screen',screened),('valuation_500',detailed),('valuation_recovery',supplemental)]: indexed(out,name,data,base)
    measured_at=NOW(); windows=market_session_windows(measured_at); session_counts=Counter()
    for r in screened:
        q=r['quote']; state=session_freshness(q,r.get('exchange'),measured_at,windows)
        if q.get('as_of_utc'):
            try:
                age=(measured_at-datetime.fromisoformat(q['as_of_utc'])).total_seconds()
                q.update(age_seconds=round(age),fresh_24h=0<=age<=86400,recent_96h=0<=age<=345600)
            except (ValueError,TypeError):q.update(fresh_24h=False,recent_96h=False)
        else:q.update(fresh_24h=False,recent_96h=False)
        q['session_freshness_status']=state;session_counts[state]+=1
    # Re-publish once after final timestamps are measured; drop obsolete chunks.
    for old in out.glob('screen.[0-9][0-9][0-9].json'):old.unlink()
    indexed(out,'screen',screened,base)
    coverage={}
    for dimension in ('country','exchange','sector'):
        coverage[dimension]={}
        for r in screened:
            key=r.get(dimension) or 'UNKNOWN';c=coverage[dimension].setdefault(key,Counter())
            c['screened']+=1;c['retrieved']+=bool(r['quote'].get('price'));c['fresh_24h']+=bool(r['quote'].get('fresh_24h'))
    prices={r['ticker']:r['quote'] for r in screened}
    if len(prices)!=len(screened):raise ValueError('DUPLICATE_SCREEN_TICKERS')
    retrieved=sum(bool(q.get('price')) for q in prices.values());fresh=sum(bool(q.get('fresh_24h')) for q in prices.values())
    if session_counts['PRICE_MISSING']!=len(screened)-retrieved:raise ValueError('PRICE_MISSING_COUNT_MISMATCH')
    metrics=dict(base,targets={'universe':10000,'active_screen':len(rows) if full_universe_mode else screen_count,'detailed_research':sum(r.get('security_type')=='EQUITY' for r in rows),'price_retrieval_pct':99,'fresh_24h_pct':99},universe_count=len(rows),screened_count=len(selected),price_retrieved=retrieved,price_retrieval_pct=round(100*retrieved/len(selected),3),price_target_met=retrieved/len(selected)>=.99,timestamped_price_count=sum(bool(q.get('as_of_utc')) for q in prices.values()),untimestamped_price_count=sum(bool(q.get('price')) and not q.get('as_of_utc') for q in prices.values()),fresh_24h_count=fresh,fresh_24h_pct=round(100*fresh/len(selected),3),freshness_target_met=fresh/len(selected)>=.99,detailed_research_count=len(detailed),existing_research_rows=sum(r['ticker'] in models for r in detailed),supported_historical_valuations=newly_supported+sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in detailed),supported_historical_original_200=sum(bool((models.get(r['ticker'],{}).get('historical') or {}).get('scenarios')) for r in original),new_supported_valuations=newly_supported,screen_categories={field:sum(bool(r.get(field)) for r in selected) for field in ('biotechnology_industry_pointer','microcap_provider_classification','emerging_industry_pointer')},coverage_by=coverage,universe_by={dimension:dict(Counter(r.get(dimension) or 'UNKNOWN' for r in rows)) for dimension in ('country','exchange','sector','source')},universe_sources=health,provider_capacity=client.health,primary_evidence_provider_capacity=evidence_health,additional_primary_series_available=sum('series' in r for r in evidence),new_primary_series_retrieved=sum(r.get('status')=='PRIMARY_SERIES_RETRIEVED_SECTOR_AND_SHARE_REVIEW_REQUIRED' for r in evidence),batch_attempts=attempts,prices_by_source=dict(Counter(q.get('source') or 'MISSING' for q in prices.values())),country_definition='Issuer domicile; UNKNOWN unless verified. Exchange location is not domicile.',limitations=['500 is a retained baseline batch, not the cumulative research target; supplemental attempts are not supported valuations; historical scenarios are not forward guidance or buy limits','24h is literal age, not exchange-calendar adjusted','Microcap status requires verified market capitalisation; names are not classified from price','Free provider availability and sampled retrieval do not establish sustainable capacity'])
    retained=sum('prior_quote_observation' in r for r in screened)
    metrics['prior_quote_observations_separate']={'retained_missing_current_price':retained,'current_or_prior_observation_count':retrieved+retained,'note':'Prior observations are not counted as current retrieval or freshness and cannot establish entry.'}
    metrics['screen_scope']='FULL_DISCOVERY_UNIVERSE' if full_universe_mode else 'BOUNDED_EQUITY_SELECTION'
    metrics['full_universe_screened']=len(selected)==len(rows)
    metrics['supplemental_historical_recovery']=supplemental_metrics
    equity_tickers={r['ticker'] for r in rows if r.get('security_type')=='EQUITY'}
    baseline_tickers=equity_tickers&({r['ticker'] for r in detailed}|set(models))
    rotation_tickers=equity_tickers&{r['ticker'] for r in supplemental}
    covered=baseline_tickers|rotation_tickers
    primary_tickers=equity_tickers&({r['ticker'] for r in detailed if (r.get('primary_research') or {}).get('series')}|{r['ticker'] for r in supplemental if (r.get('primary_research') or {}).get('series')})
    metrics['dynamic_equity_research']={'target':len(equity_tickers),'baseline_rows':len(baseline_tickers),
        'rotation_rows':len(rotation_tickers),'unique_baseline_or_attempted':len(covered),
        'not_yet_in_baseline_or_attempted':len(equity_tickers-covered),
        'explicit_primary_series_records':len(primary_tickers),
        'new_rotation_attempts':supplemental_metrics['new_unique_attempts_this_run'],
        'primary_series_gap':len(equity_tickers-primary_tickers),
        'existing_model_equity_records':len(equity_tickers&set(models)),
        'rotation_attempts_this_run':supplemental_metrics['attempted_this_run'],
        'rotation_supported_historical':supplemental_metrics['current_supported'],
        'rotation_missing_primary_adapter':sum(r['ticker'] in equity_tickers and (r.get('primary_research') or {}).get('status')=='ISSUER_PRIMARY_ADAPTER_REQUIRED' for r in supplemental),
        'note':'Classified equities are research candidates, not verified trade eligibility. Baseline/attempt counts are not validated research completion. Existing models are counted separately.'}
    metrics['supported_historical_valuations_all_reviewed']=metrics['supported_historical_valuations']+supplemental_metrics['current_supported']
    metrics['historical_valuation_blockers']=dict(model_gaps)
    same=[r for r in screened if r['ticker'] in prior_screen]
    removed=set(prior_screen)-{r['ticker'] for r in screened}
    metrics['instrument_classification']={'universe_by_security_type':dict(Counter(r.get('security_type') for r in rows)),
        'screen_by_security_type':dict(Counter(r.get('security_type') for r in screened)),
        'prior_screen_removed':len(removed),'prior_screen_removed_by_current_classification':dict(Counter(next((r.get('security_type') for r in rows if r['ticker']==t),'UNAVAILABLE') for t in removed)),
        'matched_prior_screen_count':len(same),'matched_prior_retrieved':sum(bool(prior_screen[r['ticker']]['quote'].get('price')) for r in same),
        'matched_current_retrieved':sum(bool(r['quote'].get('price')) for r in same),
        'matched_prior_fresh':sum(bool(prior_screen[r['ticker']]['quote'].get('fresh_24h')) for r in same),
        'matched_current_fresh':sum(bool(r['quote'].get('fresh_24h')) for r in same),
        'note':'Original and priority instruments preserved; only explicitly identified non-equities excluded from discretionary stock selection. Prior/current freshness measured at respective run times.'}
    metrics['session_freshness']={'as_of_utc':measured_at.isoformat(),'counts':dict(session_counts),
        'current_count':session_counts['CURRENT_OPEN_SESSION']+session_counts['LATEST_COMPLETED_SESSION'],
        'denominator':len(screened),'unknown_calendar_total':sum(r.get('exchange') not in windows for r in screened),'missing_price_unknown_calendar_overlap':sum(not r['quote'].get('price') and r.get('exchange') not in windows for r in screened),'note':'Missing prices take precedence; calendar unknown totals and overlap are separate. Separate from literal 24-hour metric; unknown venues not counted as fresh. US regular-session calendar proxy for NASDAQ, NYSE American, NYSE Arca, Cboe and IEX; OTC and unknown venues remain unverified.'}
    by_type={}
    for row in screened:
        q=row["quote"];kind=row.get("security_type") or "UNKNOWN"
        c=by_type.setdefault(kind,Counter())
        c["screened"]+=1;c["retrieved"]+=bool(q.get("price"))
        c["fresh_24h"]+=bool(q.get("fresh_24h"))
        c["session_fresh"]+=q.get("session_freshness_status") in ("CURRENT_OPEN_SESSION","LATEST_COMPLETED_SESSION")
        c["missing"]+=not bool(q.get("price"))
    metrics["coverage_by_instrument_type"]={k:dict(v) for k,v in by_type.items()}
    metrics["missing_price_by_exchange_and_type"]=dict(Counter(
        str(r.get("exchange") or "UNKNOWN")+":"+str(r.get("security_type") or "UNKNOWN")
        for r in screened if not r["quote"].get("price")))
    metrics["freshness_target_note"]="Literal 24h target remains unchanged; closed/illiquid markets cannot produce newer actual trades on demand. Session freshness is separately measured."
    dump(out/'coverage.json',metrics)
    write_manifest(out,base)
    oversized=[(p.name,p.stat().st_size) for p in out.glob('*.json') if p.stat().st_size>=100000]
    if oversized:raise ValueError('Oversized global report files: '+str(oversized))
    return metrics

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--screen-count',type=int,default=0,help='0 screens the entire current discovery universe; positive values retain bounded equity selection');p.add_argument('--budget-seconds',type=int,default=900);a=p.parse_args()
    print(json.dumps(run(screen_count=a.screen_count,budget=a.budget_seconds),indent=2))
