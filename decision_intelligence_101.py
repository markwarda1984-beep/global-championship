"""10.1: bounded issuer financial/quote enrichment, catalyst ranking and observations.
Mechanical earnings sensitivities are not fair values or trade instructions.
No broker access, no automatic orders, no invented spreads, event odds or fills.
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from urllib.parse import quote as urlquote, urljoin, urlparse
from zoneinfo import ZoneInfo
import hashlib
import json
import math
import os
import re

from championship_90 import read, number
from catalyst_pipeline_100 import stamp, load_rows
from collect_dynamic_92 import extract
from discovery_engine import valid_sec_contact
from session_quotes_95 import parse as session_parse
from catalyst_quality_102 import excluded_instrument, inspect_sec_filing, reviewed_decision

ASX_URL = "https://www.asx.com.au/asx/v2/statistics/todayAnns.do"
POLICY = {"bear":{"earnings_factor":.65,"multiple":8,"issuance_stress":.20},
          "base":{"earnings_factor":1.0,"multiple":12,"issuance_stress":.10},
          "bull":{"earnings_factor":1.20,"multiple":16,"issuance_stress":.05}}
MATERIAL = re.compile(r"\b(contract|award|phase [123]|phase i{1,3}|topline|readout|pdufa|approval|guidance|production|commercial|partnership|strategic investment|acquisition|merger|financing|earnings)\b",re.I)
HISTORICAL = re.compile(r"\b(transcript|earnings history|historical|recap|stock prediction)\b",re.I)

def utcnow():
    return datetime.now(timezone.utc)

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False).encode()).hexdigest()

def latest_observation(metrics, key, now, *, kind=None, currency=None, max_days=550, period=None):
    valid=[]
    for fact in metrics.get(key,[]):
        try:
            filed=date.fromisoformat(fact["filed"])
            end=date.fromisoformat(fact["period_end"])
        except (KeyError,TypeError,ValueError):
            continue
        if not end<=filed<=now.date() or (now.date()-end).days>max_days:continue
        if kind and fact.get("period_type")!=kind:continue
        if currency and fact.get("currency")!=currency:continue
        if period and (fact.get("period_start"),fact.get("period_end"))!=period:continue
        if number(fact.get("value")) is None or not fact.get("accession"):continue
        valid.append(fact)
    return max(valid,key=lambda x:(x["period_end"],x["filed"],x["accession"])) if valid else None

def financial_snapshot(raw,ticker,cik,now,source_url,observed):
    if str(raw.get("cik","")).lstrip("0")!=str(cik).lstrip("0"):
        raise ValueError("CIK mismatch")
    data=extract(raw,ticker,now,source_url,observed)
    metrics=data["metrics"]
    from research_intelligence_105 import ttm_bridge,financial_risk
    ttm=ttm_bridge(metrics,now)
    earnings=latest_observation(metrics,"net_income",now,kind="ANNUAL")
    annual={}
    if earnings:
        period=(earnings.get("period_start"),earnings["period_end"])
        currency=earnings.get("currency")
        for k in ("revenue","net_income","eps_diluted","diluted_weighted_shares","operating_cash_flow","capex","stock_based_compensation"):
            annual[k]=latest_observation(metrics,k,now,kind="ANNUAL",
                       currency=None if k=="diluted_weighted_shares" else currency,period=period)
    balance={k:latest_observation(metrics,k,now,kind="INSTANT",max_days=270)
             for k in ("cash","debt_current","debt_noncurrent","debt_total","short_term_investments","liabilities","issued_shares","equity")}
    latest_quarter={k:latest_observation(metrics,k,now,kind="QUARTER",max_days=270)
                    for k in ("revenue","net_income","eps_diluted","operating_cash_flow")}
    prior_year_quarter={}
    for k,current in latest_quarter.items():
        if not current:continue
        end=date.fromisoformat(current["period_end"])
        eligible=[]
        for fact in metrics.get(k,[]):
            try:
                delta=(end-date.fromisoformat(fact["period_end"])).days
                if 350<=delta<=380 and fact.get("currency")==current.get("currency"):
                    eligible.append(fact)
            except (KeyError,ValueError,TypeError):continue
        prior_year_quarter[k]=latest_observation({k:eligible},k,now,kind="QUARTER",max_days=650)
    from research_intelligence_105 import financial_acceleration
    acceleration=financial_acceleration({"latest_quarter":latest_quarter,"prior_year_quarter":prior_year_quarter})
    def val(row,k):
        return (row.get(k) or {}).get("value")
    ocf=val(annual,"operating_cash_flow"); capex=val(annual,"capex")
    cash=val(balance,"cash")
    cash_fact=balance.get("cash") or {}
    ocf_fact=annual.get("operating_cash_flow") or {}
    runway=(cash/(-ocf)*12 if cash is not None and cash>=0 and ocf is not None and ocf<0
            and cash_fact.get("currency")==ocf_fact.get("currency") else None)
    debt_current=balance.get("debt_current") or {}; debt_long=balance.get("debt_noncurrent") or {}
    debt=(debt_current["value"]+debt_long["value"] if debt_current and debt_long
          and debt_current.get("period_end")==debt_long.get("period_end")
          and debt_current.get("currency")==debt_long.get("currency")
          and debt_current["value"]>=0 and debt_long["value"]>=0 else None)
    risk=financial_risk({"ttm":ttm,"balance":balance,"annual":annual})
    debt=risk.get("reported_debt_total")
    return {"ticker":ticker,"cik":int(cik),"issuer":data["issuer"],"observed_at_utc":observed,
            "source_url":source_url,"source_document_sha256":data["source_document_sha256"],
            "status":"PRIMARY_XBRL_OBSERVATIONS_NOT_FULLY_RECONCILED","snapshot_schema":2,
            "annual":annual,"balance":balance,"latest_quarter":latest_quarter,
            "prior_year_quarter":prior_year_quarter,"financial_acceleration":acceleration,"ttm":ttm,"financial_risk":risk,
            "annual_cfo_less_reported_capex":ocf-capex if ocf is not None and capex is not None and capex>=0 else None,
            "reported_debt_components_sum":debt,
            "historical_operating_burn_months_sensitivity":runway,
            "limitations":["Cash runway sensitivity uses historical annual operating burn only; excludes future spending, capex and financing.",
                           "Missing debt is not zero; debt sum may exclude leases and other obligations.",
                           "Issued and weighted diluted shares are not a fully diluted cap table; options, warrants and financing need review."]}

def valuation_preview(fin,quote,metadata):
    out={"status":"BLOCKED","scenarios":None,"provisional_research_limit":None,"missing":[]}
    if not fin or not fin.get("annual"):
        out["missing"]=["PRIMARY_ANNUAL_FINANCIALS"];return out
    a=fin["annual"];b=fin["balance"];q=fin["latest_quarter"]
    def get(d,k):return (d.get(k) or {}).get("value")
    # Historical earnings-capitalisation is unsuitable for speculative pre-revenue
    # biotechnology, banks, REITs and commodity projects. Do not impute program NPV.
    industry=(str(metadata.get("industry",""))+" "+str(metadata.get("sector",""))).lower()
    if metadata.get("biotechnology_industry_pointer") or re.search(r"biotech|pharmaceutical|bank|insurance|financial|reit|real estate|mining|oil|gas|exploration",industry):
        out["missing"]=["SECTOR_SPECIFIC_CASH_FLOW_OR_EVENT_SCENARIOS"];return out
    if not industry.strip() or industry.strip()=="unknown unknown":
        out["missing"]=["SECTOR_AND_SHARE_CLASS_REVIEW"];return out
    net=get(a,"net_income"); eps=get(a,"eps_diluted"); weighted=get(a,"diluted_weighted_shares"); issued=get(b,"issued_shares")
    cashflow=get(a,"operating_cash_flow"); capex=get(a,"capex")
    if any(v is None for v in (net,eps,weighted,issued,cashflow,capex)):
        out["missing"]=["NET_EARNINGS_EPS_SHARE_COUNTS_CFO_CAPEX_RECONCILIATION"];return out
    if min(net,eps,weighted,issued,cashflow)<=0 or capex<0 or cashflow-capex<=0:
        out["missing"]=["POSITIVE_EARNINGS_AND_CASH_CONVERSION_OR_SECTOR_SPECIFIC_MODEL"];return out
    annual=a["net_income"]; earnings_eps=a["eps_diluted"]
    if annual.get("form") not in ("10-K","10-K/A") or annual.get("currency")!="USD" or earnings_eps.get("currency")!="USD":
        out["missing"]=["DOMESTIC_COMMON_SHARE_AND_CURRENCY_RECONCILIATION"];return out
    if abs(net/weighted-eps)/eps>.10 or max(issued,weighted)/min(issued,weighted)>1.5:
        out["missing"]=["EARNINGS_PER_SHARE_OR_SHARE_COUNT_MISMATCH"];return out
    # New loss-making quarter is a reason to stop a historical profit model.
    if (q.get("net_income") or {}).get("period_end","")>annual["period_end"] and (get(q,"net_income") or 0)<=0:
        out["missing"]=["LATEST_QUARTER_WEAKNESS_REQUIRES_NORMALISATION"];return out
    denominator=max(weighted,issued)
    earnings=min(net,cashflow-capex)
    scenarios={k:round(earnings*p["earnings_factor"]*p["multiple"]/(denominator*(1+p["issuance_stress"])),4)
               for k,p in POLICY.items()}
    if not all(math.isfinite(v) for v in scenarios.values()) or scenarios["base"]<=0:
        out["missing"]=["INVALID_SCENARIOS"];return out
    # Research sensitivity only: 25% base upside and at most 60% modeled bear loss.
    # Not a probability model; severe downside can exceed this including total loss.
    limit=min(scenarios["base"]/1.25,scenarios["bear"]/.4)
    out.update(status="HISTORICAL_EARNINGS_SENSITIVITY_NOT_FAIR_VALUE",
        scenarios=scenarios,currency="USD",provisional_research_limit=math.floor(limit*10000)/10000,
        assumptions=POLICY,model_denominator_shares=denominator,earnings_proxy=earnings,
        missing=["CURRENT_CAP_TABLE_AND_FINANCING_REVIEW","SECTOR_MULTIPLE_CALIBRATION","CATALYST_SPECIFIC_FORWARD_ECONOMICS","BROKER_EXECUTION_AND_AUD_COSTS"],
        limitations="Illustrative historical sensitivities, not a buy limit. No fully diluted cap table or forward event economics assumed.")
    px=number((quote or {}).get("price"))
    if px and px>0 and (quote or {}).get("currency")=="USD":
        out["scenario_return_pct"]={k:round((v/px-1)*100,2) for k,v in scenarios.items()}
    return out

def chart_quote(payload,ticker,now,url):
    result=(payload.get("chart",{}).get("result") or [None])[0]
    if not result:return None
    meta=result.get("meta") or {}
    if meta.get("symbol","").upper()!=ticker.upper():raise ValueError("quote symbol mismatch")
    px=number(meta.get("regularMarketPrice")); ts=number(meta.get("regularMarketTime"))
    if px is None or px<=0 or ts is None or ts<=0:return None
    when=datetime.fromtimestamp(ts,timezone.utc)
    if when>now:return None
    return {"price":px,"as_of_utc":when.isoformat(),"currency":meta.get("currency"),
            "source_url":url,"session":"REGULAR_MARKET_PROVIDER_SAMPLE_NOT_EXECUTABLE",
            "age_seconds":round((now-when).total_seconds()),"spread_pct":None,
            "market_cap":None,"bid":None,"ask":None}

def daily_context(payload,ticker,now,url):
    result=(payload.get("chart",{}).get("result") or [None])[0]
    if not result:return {}
    meta=result.get("meta") or {}
    if meta.get("symbol","").upper()!=ticker.upper():raise ValueError("quote symbol mismatch")
    q=(result.get("indicators",{}).get("quote") or [{}])[0]
    # Exclude the latest daily bar conservatively: it may be incomplete.
    valid=[]
    for ts,c,l,h,v in list(zip(result.get("timestamp",[]),q.get("close",[]),q.get("low",[]),q.get("high",[]),q.get("volume",[])))[:-1]:
        nums=[number(x) for x in (ts,c,l,h,v)]
        if any(x is None for x in nums) or not 0<l<=c<=h or v<0 or ts>now.timestamp():continue
        valid.append((ts,c,l,h,v))
    valid.sort()
    if len(valid)<5:return {}
    return {"prior_5_session_low":min(r[2] for r in valid[-5:]),"prior_5_session_high":max(r[3] for r in valid[-5:]),
            "prior_5_session_close_low":min(r[1] for r in valid[-5:]),
            "median_daily_dollar_volume":median(r[1]*r[4] for r in valid[-20:]) if len(valid)>=15 else None,
            "daily_bar_source_url":url,"daily_sample_count":len(valid),
            "daily_policy":"Last returned bar excluded; date-only history, not an executable quote."}

class Sources:
    def __init__(self,offline=False):
        import requests
        self.session=requests.Session();self.offline=offline
        self.health=Counter();self.blocked=set()
    def get(self,url,sec=False):
        host=urlparse(url).hostname
        if self.offline or host in self.blocked:raise RuntimeError("OFFLINE_OR_HOST_COOLDOWN")
        agent=os.getenv("SEC_USER_AGENT","") if sec else "Mozilla/5.0 ChampionshipResearch"
        if sec and not valid_sec_contact(agent):raise RuntimeError("SEC_CONTACT_REQUIRED")
        self.health[host+":requests"]+=1
        try:
            r=self.session.get(url,headers={"User-Agent":agent,"Accept":"*/*"},timeout=(4,8))
            if r.status_code in (403,429):self.blocked.add(host)
            r.raise_for_status()
            self.health[host+":success"]+=1
            return r
        except Exception as exc:
            self.health[host+":error:"+type(exc).__name__]+=1
            raise

def latest_session_observation(regular, sessions, now):
    """Use a newer timestamped chart sample, never a broker quote or an inferred fill."""
    result=dict(regular or {})
    stamp0=stamp(result.get("as_of_utc"))
    currency=result.get("currency")
    if not currency:return result
    candidates=[]
    for item in (sessions or {}).values():
        if not isinstance(item,dict):continue
        ts=stamp(item.get("as_of_utc"));px=number(item.get("price"))
        if (ts and timedelta(0)<=now-ts<=timedelta(hours=24) and px and px>0
                and item.get("currency")==currency and item.get("source_url")
                and item.get("timestamp_basis")=="PROVIDER_ONE_MINUTE_CHART_SAMPLE_NOT_EXECUTABLE_TICK"
                and (not stamp0 or ts>stamp0)):
            candidates.append((ts,item))
    if candidates:
        ts,sample=max(candidates,key=lambda x:x[0])
        result["regular_market_reference"]={k:result.get(k) for k in ("price","currency","as_of_utc","source_url","session")}
        result.update(price=sample["price"],as_of_utc=sample["as_of_utc"],source_url=sample["source_url"],
                      session=sample["session"]+"_CHART_SAMPLE_NOT_EXECUTABLE",
                      age_seconds=round((now-ts).total_seconds()),spread_pct=None,bid=None,ask=None)
    return result

def market_quote(sources,ticker,now,fallback=None):
    attempts=[];out=None
    for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com"):
        url=f"https://{host}/v8/finance/chart/{urlquote(ticker,safe='')}?range=1mo&interval=1d"
        try:
            p=sources.get(url).json()
            out=chart_quote(p,ticker,utcnow(),url)
            if out:
                out.update(daily_context(p,ticker,utcnow(),url));break
            attempts.append({"url":url,"status":"NO_VALID_TIMESTAMPED_QUOTE"})
        except Exception as exc:attempts.append({"url":url,"error":type(exc).__name__})
    if out is None and fallback:
        t=stamp(fallback.get("as_of_utc"))
        if t and t<=now and number(fallback.get("price")) and fallback["price"]>0:
            out=dict(fallback,session="PRIOR_GLOBAL_SCREEN_SAMPLE_NOT_EXECUTABLE",spread_pct=None)
    if out is None:out={"price":None,"spread_pct":None}
    # Use a separate one-minute chart to look for regular/pre/post samples.
    # Never treat a last trade as bid/ask or substitute fabricated spreads.
    if out.get("price") and not sources.offline:
        url=f"https://query1.finance.yahoo.com/v8/finance/chart/{urlquote(ticker,safe='')}?range=1d&interval=1m&includePrePost=true"
        try:
            p=sources.get(url).json()
            parsed=session_parse(p,ticker,utcnow(),url,out.get("currency"))
            out=latest_session_observation(out,parsed["sessions"],utcnow())
            out["session_samples"]=parsed["sessions"]
        except Exception as exc:attempts.append({"url":url,"error":type(exc).__name__})
    out["attempts"]=attempts;out["execution_status"]="BROKER_BID_ASK_NOT_VERIFIED"
    return out

def global_metadata(root):
    result={}
    for path in sorted((root/"reports/global").glob("screen.*.json")):
        for row in read(path,{}).get("rows",[]):
            if row.get("ticker"):result[row["ticker"]]=row
    return result

def asx_rows(html,now,source_url=ASX_URL):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,"html.parser")
    rows=[]
    for tr in soup.select("tr"):
        cells=tr.find_all("td")
        if len(cells)<4:continue
        vals=[" ".join(c.stripped_strings) for c in cells]
        # ASX v2 table: code, combined release datetime, price-sensitive image, headline.
        if re.fullmatch(r"[A-Z0-9]{3}",vals[0]):
            code=vals[0];company=None;textdate=" ".join(vals[1].split())
            sensitive=bool(cells[2].find("img",alt=re.compile("price sensitive",re.I)))
            sensitive=sensitive or bool(cells[2].find("img",title=re.compile("price sensitive",re.I)))
            sensitive=sensitive or "price sensitive" in str(cells[2]).lower()
            link=cells[3].find("a",href=True)
        elif len(cells)>=6 and re.fullmatch(r"[A-Z0-9]{3}",vals[2]):
            code=vals[2];company=vals[3];textdate=" ".join((vals[0]+" "+vals[1]).split())
            sensitive=vals[4].lower()=="yes";link=cells[-1].find("a",href=True)
        else:continue
        if not link:continue
        url=urljoin(source_url,link.get("href",""))
        if urlparse(url).scheme!="https" or urlparse(url).hostname not in ("asx.com.au","www.asx.com.au","announcements.asx.com.au"):continue
        if "/asxpdf/" not in url and ".pdf" not in url.lower() and "displayAnnouncement" not in url:continue
        headline=" ".join(link.stripped_strings)
        if not headline:continue
        published=None
        for fmt in ("%d/%m/%Y %I:%M %p","%d/%m/%Y %H:%M","%d %b %Y %I:%M %p","%d/%m/%Y %I:%M%p"):
            try:published=datetime.strptime(textdate,fmt).replace(tzinfo=ZoneInfo("Australia/Sydney")).astimezone(timezone.utc);break
            except ValueError:continue
        if published is None or published>now:continue
        rows.append({"lead_id":hashlib.sha256((code+":"+url).encode()).hexdigest()[:20],"ticker":code+".AX",
            "issuer":company,"exchange":"ASX","source_url":url,"headline":headline,
            "published_at_utc":published.isoformat(),"identity_status":"ASX_ANNOUNCEMENT_TABLE_POINTER",
            "status":"PRIMARY_FILING_CONTENT_REVIEW_REQUIRED",
            "research_priority":"URGENT_RESEARCH" if sensitive and MATERIAL.search(headline) else "STANDARD_RESEARCH",
            "price_sensitive_pointer":sensitive,"missing_inputs":["READ_EXCHANGE_DISCLOSURE_AND_RECONCILE_ECONOMICS"],
            "entry_limit":None,"buy_signal":False,"orders_enabled":False})
    return rows

def asx_discovery(sources,now):
    # Today's table may legitimately be empty before opening or on a weekend.
    # Fetch the previous trading day independently; preserve exact dated records.
    endpoints=[ASX_URL,"https://www.asx.com.au/asx/v2/statistics/prevBusDayAnns.do",
               "https://www.asx.com.au/markets/trade-our-cash-market/announcements"]
    attempts=[];found={}
    for url in endpoints:
        if url==endpoints[-1] and found:break
        try:
            response=sources.get(url)
            parsed=asx_rows(response.text,now,url)
            attempts.append({"source_url":url,"count":len(parsed),"status":"PARSED_POINTERS" if parsed else "NO_PARSEABLE_ROWS_COVERAGE_UNVERIFIED"})
            for row in parsed:
                found[(row["ticker"],row["source_url"])]=row
        except Exception as exc:
            attempts.append({"source_url":url,"status":"UNAVAILABLE","error":type(exc).__name__,
                             "http_status":getattr(getattr(exc,"response",None),"status_code",None)})
    rows=sorted(found.values(),key=lambda r:r["published_at_utc"],reverse=True)
    return rows,{"status":"PARSED_POINTERS" if rows else "NO_PARSEABLE_ROWS_COVERAGE_UNVERIFIED",
                 "count":len(rows),"source_url":ASX_URL,"source_attempts":attempts,
                 "latest_release_at_utc":rows[0]["published_at_utc"] if rows else None,
                 "coverage":"Current and previous trading day pointers; documents and economics still require review."}

def rank(row,now):
    event=row.get("catalyst") or {}; when=None
    try:when=date.fromisoformat(event.get("event_date",""))
    except (TypeError,ValueError):pass
    days=(when-now.date()).days if when else None
    if event.get("validation_status")=="REVIEWED_PRIMARY_EVENT" and days is not None and 0<=days<=30:
        return (0,days)
    headline=str(row.get("headline") or "")
    if HISTORICAL.search(headline):return (5,999)
    pub=stamp(row.get("published_at_utc"))
    if pub and timedelta(0)<=now-pub<=timedelta(days=7) and MATERIAL.search(headline) and not row.get("form"):
        return (1,round((now-pub).total_seconds()/3600))
    if (row.get("primary_content_screen") or {}).get("material_flags") and pub and timedelta(0)<=now-pub<=timedelta(days=7):
        return (1,round((now-pub).total_seconds()/3600))
    if row.get("form") and pub and timedelta(0)<=now-pub<=timedelta(days=2):
        return (2,round((now-pub).total_seconds()/3600))
    return (4,999)

def select_cohort(rows,original,now,limit=12,metadata=None):
    metadata=metadata or {}
    by_ticker={}
    for row in rows:
        ticker=row.get("ticker")
        if not ticker or excluded_instrument(row,metadata.get(ticker,{})) or row.get("lifecycle")=="EVENT_DATE_PASSED_REASSESS_RESULT":continue
        if ticker not in by_ticker or rank(row,now)<rank(by_ticker[ticker],now):by_ticker[ticker]=row
    ranked=sorted(by_ticker.values(),key=lambda r:(rank(r,now),r.get("last_researched_at_utc") or "",r["ticker"]))
    # Reserve roughly 75% of discretionary places for outside-original names.
    small=[r for r in ranked if r["ticker"] not in original]
    existing=[r for r in ranked if r["ticker"] in original]
    n=round(limit*.75);chosen=small[:n]+existing[:limit-n]
    used={r["ticker"] for r in chosen}
    chosen+=( [r for r in ranked if r["ticker"] not in used] )[:max(0,limit-len(chosen))]
    return sorted(chosen,key=lambda r:(rank(r,now),r["ticker"]))

def compare_observations(previous,current):
    before={r["ticker"]:r for r in previous if r.get("ticker")}
    out=[]
    for row in current:
        t=row.get("ticker");q=row.get("quote") or {};old=(before.get(t) or {}).get("quote") or {}
        a=number(old.get("price"));b=number(q.get("price"));s=stamp(old.get("as_of_utc"));e=stamp(q.get("as_of_utc"))
        if not(a and b and a>0 and b>0 and s and e and s<e and q.get("currency") and q.get("currency")==old.get("currency")):continue
        move=round((b/a-1)*100,3)
        out.append({"ticker":t,"prior_quote_at_utc":s.isoformat(),"later_quote_at_utc":e.isoformat(),
                    "prior_price":a,"later_price":b,"currency":q["currency"],"observed_price_change_pct":move,
                    "direction":"UP" if move>0 else "DOWN" if move<0 else "UNCHANGED",
                    "prior_recorded_decision":(before[t].get("decision") or {}).get("classification"),
                    "split_dividend_and_execution_adjustment":"NOT_VERIFIED",
                    "realised_return":None,"missed_executable_trade_verified":False})
    return out

def priority_filing_evidence(sources,ticker,cik,now,metadata=None):
    """Fetch the latest issuer filing, preserve targeted passages with primary-source
    hashes. Text leads are not validated financing, clinical or valuation inputs."""
    from bs4 import BeautifulSoup
    result={"status":"EVIDENCE_UNAVAILABLE","documents":[],"missing_inputs":[]}
    patterns={
        "funding":r"liquidity and capital resources|cash runway|going concern|additional financing|outstanding debt|no outstanding debt|credit facility|marketable securities",
        "dilution":r"stock options outstanding|options outstanding|warrants outstanding|shares issuable|at.the.market offering|convertible notes|equity financing",
        "commercial":r"net product revenue|commercial launch|commercialization|royalty payments|milestone payments|addressable market|sales guidance",
        "clinical":r"PDUFA|primary endpoint|complete response letter|phase 3|phase III|FDA approval|regulatory submission"}
    try:
        ident=metadata or sources.get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json",sec=True).json()
        if int(ident.get("cik",0))!=int(cik) or ticker not in (ident.get("tickers") or []):
            result["missing_inputs"]=["SEC_SUBMISSION_LISTED_TICKER_IDENTITY"];return result
        recent=ident.get("filings",{}).get("recent",{})
        candidates=[]
        for i,form in enumerate(recent.get("form",[])):
            if form not in ("10-Q","10-K","20-F","40-F"):continue
            filed=date.fromisoformat(recent["filingDate"][i])
            if not 0<=(now.date()-filed).days<=300:continue
            acc=recent["accessionNumber"][i];name=recent["primaryDocument"][i]
            if not re.fullmatch(r"\d{10}-\d{2}-\d{6}",acc) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?",name,re.I) or ".." in name:continue
            candidates.append((filed,form,acc,name))
        if not candidates:
            result["missing_inputs"]=["CURRENT_PRIMARY_PERIODIC_FILING"];return result
        filed,form,acc,name=max(candidates)
        url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-','')}/{urlquote(name,safe='')}"
        response=sources.get(url,sec=True)
        if len(response.content)>12000000:
            result["missing_inputs"]=["BOUNDED_PERIODIC_FILING_EXTRACTION"];return result
        soup=BeautifulSoup(response.text,"html.parser")
        for item in soup(["script","style"]):item.decompose()
        body=" ".join(" ".join(soup.stripped_strings).split())
        snippets={}
        for key,pattern in patterns.items():
            matches=list(re.finditer(pattern,body,re.I))
            # Preserve a small set of distinct verbatim source passages, never an inferred value.
            selected=[]
            for m in matches:
                if any(abs(m.start()-p)<350 for p,_ in selected):continue
                selected.append((m.start(),body[max(0,m.start()-100):m.end()+260]))
                if len(selected)>=3:break
            snippets[key]=[s for _,s in selected]
        result["documents"]=[{"url":url,"filed":filed.isoformat(),"form":form,"accession":acc,
            "sha256":hashlib.sha256(response.content).hexdigest(),"passages":snippets}]
        result["status"]="PRIMARY_FILING_RETRIEVED_PASSAGES_NOT_RECONCILED"
        result["missing_inputs"]=[k.upper()+"_PASSAGE_NOT_FOUND" for k,v in snippets.items() if not v]
        return result
    except Exception as exc:
        result["missing_inputs"]=["PRIMARY_FILING_FETCH_OR_PARSE_FAILED"]
        result["error"]=type(exc).__name__
        return result

def enrich(root,rows,directory,now,offline=False,limit=12,focused=False):
    sources=Sources(offline);meta=global_metadata(root)
    previous=load_rows(root/"reports/opportunities/decision_intelligence_101.json")
    prior={r["ticker"]:r for r in previous if r.get("ticker")}
    original={l.split(",")[0].strip() for l in (root/"watchlist.csv").read_text().splitlines()}
    asx,asx_health=asx_discovery(sources,now) if not offline and not focused else ([],{"status":"FOCUSED" if focused else "OFFLINE"})
    by_cik={v["ticker"]:(k,v) for k,v in directory.items()}
    packets=read(root/"settings/fast_entry_packets_96.json",{}).get("companies",{})
    sector_packets=read(root/"settings/sector_packets_96.json",{}).get("companies",{})
    program_terms=read(root/"settings/reviewed_program_terms_105.json",{}).get("companies",{})
    registry_health={name:{"status":"AVAILABLE" if (root/"settings"/name).is_file() else "MISSING_OPTIONAL_REVIEWED_REGISTRY",
        "company_count":len(registry)} for name,registry in (("fast_entry_packets_96.json",packets),("sector_packets_96.json",sector_packets))}
    from sector_models_96 import assess as assess_sector
    eligible=[dict(r,last_researched_at_utc=(prior.get(r.get("ticker")) or {}).get("last_researched_at_utc")) for r in rows+asx if not excluded_instrument(r,meta.get(r.get("ticker"),{}))]
    # Bounded primary-document sampling; preserve uninspected leads, never assert no news.
    filing_rows=sorted([r for r in eligible if r.get("form") and not r.get("carried_forward")],key=lambda r:(r.get("last_researched_at_utc") or "",r.get("ticker") in original,r.get("ticker") or ""))[:8]
    screens=[]
    if not offline and not focused:
        for r in filing_rows:
            screen=inspect_sec_filing(r,sources,now);r["primary_content_screen"]=screen;screens.append(screen)
    cohort=eligible[:limit] if focused else select_cohort(eligible,original,now,limit,metadata=meta)
    enriched=[]
    for row in cohort:
        ticker=row["ticker"];m=meta.get(ticker,{})
        priorrow=prior.get(ticker,{}) or (row if focused else {})
        q=market_quote(sources,ticker,now,m.get("quote")) if not offline else dict(m.get("quote") or {},execution_status="OFFLINE")
        fin=None;attempt=None
        cik=by_cik.get(ticker,(None,{}))[0] or m.get("cik")
        cached=priorrow.get("financials") or {};cached_at=stamp(cached.get("observed_at_utc"))
        if cik and cached.get("snapshot_schema")==2 and "financial_risk" in cached and cached_at and timedelta(0)<=now-cached_at<timedelta(hours=1 if focused else 18) and str(cached.get("cik"))==str(cik):
            fin=cached;attempt={"status":"REUSED_DATED_PRIMARY_OBSERVATIONS"}
        elif cik and not offline:
            url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
            try:fin=financial_snapshot(sources.get(url,sec=True).json(),ticker,cik,utcnow(),url,utcnow().isoformat());attempt={"status":"EXTRACTED","url":url}
            except Exception as exc:
                attempt={"status":"FAILED","url":url,"error":type(exc).__name__,"detail":str(exc)[:160]}
                # Preserve the last independently sourced observation on transient provider failure.
                # This is not a successful refresh; the original observed timestamp stays unchanged.
                if cached_at and timedelta(0)<=now-cached_at<timedelta(days=7) and str(cached.get("cik"))==str(cik) and cached.get("source_document_sha256"):
                    fin=cached;attempt["status"]="CURRENT_FETCH_FAILED_PRIOR_EVIDENCE_RETAINED"
        else:attempt={"status":"NO_SEC_IDENTITY_OR_OFFLINE","next_action":"Retrieve issuer annual and interim report"}
        # Direct SEC issuer metadata avoids classifying an unknown sector as ordinary earnings.
        from research_intelligence_105 import reconcile_reviewed_balance
        reviewed_balance=read(root/"settings/reviewed_priority_balance_105.json",{}).get("companies",{}).get(ticker)
        fin=reconcile_reviewed_balance(fin,reviewed_balance,utcnow())
        ident=None
        if cik and not offline and (focused or not m.get("industry") or m.get("industry")=="UNKNOWN") and row in cohort[:3]:
            identity_url=f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
            try:
                ident=sources.get(identity_url,sec=True).json()
                if str(ident.get("cik","")).lstrip("0")==str(cik).lstrip("0") and ticker in (ident.get("tickers") or []):
                    m=dict(m,industry=ident.get("sicDescription") or m.get("industry"),issuer_identity_source=identity_url)
            except Exception as exc:
                sources.health["issuer_metadata_error:"+type(exc).__name__]+=1
        filing_evidence=priority_filing_evidence(sources,ticker,cik,utcnow(),ident) if focused and cik and not offline else None
        v=valuation_preview(fin,q,m)
        sector_packet=sector_packets.get(ticker) or {}
        sector_review=assess_sector(sector_packet.get("method"),sector_packet.get("evidence"),now) if sector_packet else None
        blockers=list(v["missing"])
        if attempt and attempt.get("status")=="CURRENT_FETCH_FAILED_PRIOR_EVIDENCE_RETAINED":blockers.append("CURRENT_PRIMARY_SOURCE_REFRESH_FAILED")
        if sector_review and sector_review.get("missing_inputs"):
            blockers.extend("SECTOR_INPUT:"+str(k) for k in sector_review["missing_inputs"])
        if not q.get("price"):blockers.append("NO_TIMESTAMPED_MARKET_PRICE")
        if not q.get("spread_pct"):blockers.append("BROKER_BID_ASK_AND_EXECUTION")
        if not q.get("median_daily_dollar_volume"):blockers.append("MEDIAN_DAILY_DOLLAR_VOLUME")
        event=row.get("catalyst") or {}
        if event.get("validation_status")!="REVIEWED_PRIMARY_EVENT":blockers.append("VERIFY_SUBSTANTIVE_CATALYST_FROM_PRIMARY_DOCUMENT")
        risk=(fin or {}).get("financial_risk") or {}
        if not fin or fin.get("reported_debt_components_sum") is None:
            blockers.append("OTHER_BORROWINGS_AND_FUNDING_COMMITMENTS_REVIEW" if risk.get("filed_lease_obligations") else "DEBT_AND_FUNDING_RECONCILIATION")
        if focused:
            blockers.append("POST_PERIOD_DILUTION_AND_FUNDING_COMMITMENTS_REVIEW" if risk.get("filed_share_stress") else "FULLY_DILUTED_CAP_TABLE_AND_FINANCING_COMMITMENTS")
            if filing_evidence and filing_evidence.get("status")!="PRIMARY_FILING_RETRIEVED_PASSAGES_NOT_RECONCILED":
                blockers.extend(filing_evidence.get("missing_inputs") or [])
        decision={"classification":"URGENT_RESEARCH_BLOCKED" if rank(row,now)[0]<=1 else "RESEARCH_REQUIRED",
                  "blockers":list(dict.fromkeys(blockers)),"max_aud_allocation":None,
                  "validated_entry_limit":None,"next_action":"Review specific missing evidence before conditional or immediate recommendation.",
                  "orders_enabled":False}
        reviewed=reviewed_decision(packets.get(ticker),ticker,q,utcnow())
        if reviewed.get("conditional_research_limit") is not None:decision=reviewed
        from research_intelligence_105 import decision_plan,catalyst_economics_hurdle,commercial_guidance_sensitivity
        plan=decision_plan({"quote":q,"decision":decision,"financials":fin},utcnow())
        hurdle=catalyst_economics_hurdle({"quote":q,"financials":fin},utcnow())
        commercial=commercial_guidance_sensitivity(fin,q,utcnow())
        from research_intelligence_105 import automatic_economics
        economics=automatic_economics({"ticker":ticker,"financials":fin,"quote":q,"catalyst":event},utcnow(),program_terms.get(ticker))
        enriched.append({"ticker":ticker,"source_url":row.get("source_url") or event.get("source_url"),
            "headline":row.get("headline"),"catalyst":event or None,"primary_content_screen":row.get("primary_content_screen"),
            "first_detected_at_utc":row.get("first_detected_at_utc") or now.isoformat(),"research_rank":rank(row,now)[0],
            "last_researched_at_utc":now.isoformat(),"outside_original_200":ticker not in original,
            "financials":fin,"financial_source_attempt":attempt,"quote":q,"valuation_preview":v,"sector_research_scenarios":sector_review,
            "decision":decision,"decision_plan":plan,"catalyst_economics_hurdle":hurdle,"commercial_guidance_sensitivity":commercial,"automatic_economics":economics,"priority_filing_evidence":filing_evidence,"issuer_metadata_source":m.get("issuer_identity_source"),"entry_limit":None,"buy_signal":False,"orders_enabled":False})
    comparisons=compare_observations(previous,enriched)
    return enriched,comparisons,asx,{"provider_attempts":dict(sources.health),"asx":asx_health,
        "excluded_security_records":len(rows+asx)-len(eligible),"primary_documents_screened":sum(x["status"]=="PRIMARY_TEXT_SCREENED_NOT_ECONOMICS_REVIEWED" for x in screens),
        "conditional_review_limits":sum(r["decision"].get("conditional_research_limit") is not None for r in enriched),
        "selected":len(enriched),"outside_original_200":sum(r["outside_original_200"] for r in enriched),
        "with_primary_financials":sum(r["financials"] is not None for r in enriched),
        "with_prices":sum(bool(r["quote"].get("price")) for r in enriched),
        "with_spreads":sum(r["quote"].get("spread_pct") is not None for r in enriched),
        "with_preliminary_sensitivities":sum(r["valuation_preview"]["scenarios"] is not None for r in enriched),
        "with_validated_buy_limits":sum(r["decision"].get("validated_entry_limit") is not None for r in enriched),
        "with_reviewed_financial_limits":sum(r["decision"].get("financial_entry_limit") is not None for r in enriched),"reviewed_registry_health":registry_health,
        "with_automatic_reverse_economics":sum(bool(r["automatic_economics"].get("reverse_scenarios")) for r in enriched),
        "with_commercial_guidance_scenarios":sum(bool(r["commercial_guidance_sensitivity"].get("scenarios")) for r in enriched),"with_ttm_observations":sum(bool((r.get("financials") or {}).get("ttm")) for r in enriched),
        "with_ttm_fcf":sum((r.get("financials") or {}).get("financial_risk",{}).get("ttm_free_cash_flow") is not None for r in enriched),
        "decision_plan_counts":dict(Counter(r["decision_plan"]["disposition"] for r in enriched)),"distinct_timestamp_comparisons":len(comparisons)},screens
