"""Bounded source redundancy and alert accountability; research only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
import hashlib
import json
import xml.etree.ElementTree as ET

RSS = {
    "prn_financial": ("GLOBAL_ISSUER_DISTRIBUTION", "https://www.prnewswire.com/rss/financial-services-latest-news.rss"),
    "prn_technology": ("GLOBAL_ISSUER_DISTRIBUTION", "https://www.prnewswire.com/rss/business-technology-latest-news/business-technology-latest-news-list.rss"),
    "prn_biotech": ("BIOTECH_READOUTS", "https://www.prnewswire.com/rss/health-latest-news/health-latest-news-list.rss"),
    "fda_drugs": ("BIOTECH_FDA", "https://www.fda.gov/AboutFDA/ContactFDA/StayInformed/RSSFeeds/Drugs/rss.xml"),
    "prn_all": ("GLOBAL_ISSUER_DISTRIBUTION","https://www.prnewswire.com/rss/news-releases-list.rss"),
    "fda_press": ("BIOTECH_FDA", "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml"),
}
REGIONAL = {
    "Americas": ('("contract award" OR "clinical results" OR "raises guidance") (US OR Canada OR Brazil)', "US"),
    "Europe": ('("contract award" OR "clinical results" OR "raises guidance") (Europe OR UK OR Germany OR France)', "GB"),
    "Asia_Pacific": ('("contract award" OR "clinical results" OR "raises guidance") (Australia OR Japan OR India OR Singapore)', "AU"),
}
SOCIAL = {"reddit_stocks":"reddit.com/r/stocks", "reddit_asx":"reddit.com/r/ASX_Bets",
          "hotcopper":"hotcopper.com.au", "stocktwits":"stocktwits.com", "public_x":"x.com"}

def as_stamp(v):
    try:
        d=datetime.fromisoformat(str(v).replace("Z","+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (TypeError,ValueError):return None

def outcome(exc,url):
    return {"status":"UNAVAILABLE","count":0,"source_url":url,"error":type(exc).__name__,
            "http_status":getattr(getattr(exc,"response",None),"status_code",None)}

def gdelt_rows(body,region,now,ticker_pointers):
    """GDELT seendate is index observation, not original release time."""
    found=[]
    for a in json.loads(body).get("articles",[])[:30]:
        url=a.get("url") or ""; title=a.get("title") or ""
        try:t=datetime.strptime(a.get("seendate",""),"%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except (TypeError,ValueError):continue
        if urlparse(url).scheme!="https" or not title or not now-timedelta(days=7)<=t<=now:continue
        found.append({"lead_id":hashlib.sha256(url.encode()).hexdigest()[:20],"title":title[:500],
            "source_url":url,"published_at_utc":None,"provider_index_seen_at_utc":t.isoformat(),
            "first_observed_at_utc":now.isoformat(),"region":region,"provider":"gdelt",
            "ticker_pointers":ticker_pointers(title),"validation_status":"INDEXED_LEAD_ORIGINAL_PUBLICATION_TIME_REQUIRED",
            "valuation_required_for_discovery":False,"buy_signal":False,"orders_enabled":False})
    return found

def supplemental_sources(now,fetch,rss_leads,ticker_pointers,prior_health):
    """Independent sector feeds always; regional retries only when original feeds empty.
    Social search is kept separate and never enters financial ranking.
    """
    jobs=[]
    for name,(region,url) in RSS.items():jobs.append((name,region,url,None,"rss"))
    for region,(query,country) in REGIONAL.items():
        if any(p.get("count",0)>0 for p in prior_health.get(region,{}).values() if isinstance(p,dict)):continue
        jobs.append(("regional_"+region,region,"https://news.google.com/rss/search",
            {"q":query+" when:3d","hl":"en-"+country,"gl":country,"ceid":country+":en"},"rss"))
        jobs.append(("gdelt_"+region,region,"https://api.gdeltproject.org/api/v2/doc/doc",
            {"query":query,"mode":"artlist","format":"json","maxrecords":30,"timespan":"3d","sort":"DateDesc"},"gdelt"))
    for name,site in SOCIAL.items():
        jobs.append((name,"SOCIAL_ONLY","https://news.google.com/rss/search",
            {"q":'site:'+site+' (stock OR shares OR contract OR biotech OR bitcoin) when:3d',
             "hl":"en-AU","gl":"AU","ceid":"AU:en"},"social"))
    def run(job):
        name,region,url,params,kind=job
        try:
            body=fetch(url,params)
            if kind=="gdelt":rows=gdelt_rows(body,region,now,ticker_pointers)
            else:
                tree=ET.fromstring(body)
                if tree.tag.rsplit("}",1)[-1].lower() not in ("rss","rdf","feed"):raise ValueError("NOT_A_FEED")
                rows=rss_leads(body,region,name,now)
            for row in rows:
                row["orders_enabled"]=False
                if kind=="social":
                    row["validation_status"]="PUBLIC_SEARCH_INDEX_SOCIAL_LEAD_ONLY_NOT_DIRECT_FORUM_ACCESS"
                    row["ticker_pointers"]=[]
            status={"status":"LEADS_RETRIEVED" if rows else "EMPTY_OR_NO_RECENT_ROWS_COVERAGE_UNVERIFIED",
                "count":len(rows),"source_url":url,"query":(params or {}).get("q") or (params or {}).get("query"),
                "observed_at_utc":now.isoformat(),"coverage":"PUBLIC_SEARCH_INDEX_ONLY" if kind=="social" else "BOUNDED_LEADS_NOT_EXHAUSTIVE"}
        except Exception as exc:rows=[];status=outcome(exc,url)
        return name,kind,rows,status
    news=[];social=[];health={};social_health={}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for name,kind,rows,status in pool.map(run,jobs):
            if kind=="social":social.extend(rows);social_health[name]=status
            else:news.extend(rows);health[name]=status
    # Official dated HTML fallback independent of failed RSS endpoints.
    url="https://www.fda.gov/drugs/news-events-human-drugs/whats-new-related-drugs"
    try:
        from bs4 import BeautifulSoup
        from urllib.parse import urljoin
        import re
        soup=BeautifulSoup(fetch(url,None),"html.parser")
        section=soup.select_one("main") or soup
        day=None;found=[]
        for tag in section.find_all(["h2","h3","h4","p","a"]):
            label=" ".join(tag.stripped_strings)
            try:
                d=datetime.strptime(label,"%B %d, %Y").date()
                day=d if now.date()-timedelta(days=14)<=d<=now.date() else None
            except ValueError:pass
            if tag.name!="a" or not day or not re.search(r"\b(approv\w+|safety|clinical|guidance|labeling|withdraw\w+)\b",label,re.I):continue
            target=urljoin(url,tag.get("href",""))
            if urlparse(target).scheme!="https" or urlparse(target).hostname not in ("www.fda.gov","fda.gov") or target==url:continue
            found.append({"lead_id":hashlib.sha256(target.encode()).hexdigest()[:20],"title":label[:500],"source_url":target,
                "publication_date":day.isoformat(),"published_at_utc":None,"first_observed_at_utc":now.isoformat(),
                "region":"BIOTECH_FDA","provider":"fda_official_html","ticker_pointers":[],
                "validation_status":"OFFICIAL_DATED_LISTING_NOT_REVIEWED_PDUFA","buy_signal":False,"orders_enabled":False,
                "valuation_required_for_discovery":False})
        unique={r["lead_id"]:r for r in found}
        news.extend(unique.values());health["fda_official_html"]={"status":"LEADS_RETRIEVED" if unique else "NO_PARSED_ROWS_COVERAGE_UNVERIFIED","count":len(unique),"source_url":url,"coverage":"Official dated links; verify linked announcement"}
    except Exception as exc:health["fda_official_html"]=outcome(exc,url)
    # Independent government database: completed regulatory actions, not upcoming PDUFA dates.
    url="https://api.fda.gov/drug/drugsfda.json"
    try:
        start=(now.date()-timedelta(days=30)).strftime("%Y%m%d")
        end=now.date().strftime("%Y%m%d")
        data=json.loads(fetch(url,{"search":"submissions.submission_status_date:["+start+" TO "+end+"]","limit":100}))
        rows=approved_action_leads(data,now,url)
        news.extend(rows)
        m=data.get("meta") or {}
        health["openfda_drugsfda"]={"status":"LEADS_RETRIEVED" if rows else "NO_PARSED_ACTIONS_COVERAGE_UNVERIFIED",
            "count":len(rows),"source_url":url,"dataset_last_updated":m.get("last_updated"),
            "matching_applications":(m.get("results") or {}).get("total"),
            "coverage":"Bounded 100 applications, post-action only; dataset latency; no PDUFA inference"}
    except Exception as exc:health["openfda_drugsfda"]=outcome(exc,url)
    return news,health,social[:40],social_health

def input_vintage(obj,now,limit_seconds):
    t=as_stamp(obj.get("published_at_utc"))
    age=(now-t).total_seconds() if t else None
    return {"published_at_utc":obj.get("published_at_utc"),"age_seconds":round(age) if age is not None else None,
            "status":"MISSING_TIMESTAMP" if age is None else "FUTURE_TIMESTAMP" if age<0 else
            "STALE_INPUT" if age>limit_seconds else "WITHIN_AGE_BUDGET",
            "age_budget_seconds":limit_seconds}

def quote_reference(ticker,quote,rule,now):
    t=as_stamp(quote.get("as_of_utc")); px=quote.get("price")
    valid=bool(t and t<=now and isinstance(px,(int,float)) and px>0 and quote.get("source_url") and quote.get("currency")==rule[2])
    low=quote.get("prior_5_session_low")
    def hit(p):return p<rule[0] if rule[1]=="<" else p<=rule[0]
    return {"ticker":ticker,"price":px if valid else None,"currency":rule[2],"quote_at_utc":t.isoformat() if valid else None,
            "source_url":quote.get("source_url"),"session":quote.get("session"),
            "age_seconds":round((now-t).total_seconds()) if valid else None,
            "status":"REFERENCE_NOT_EXECUTABLE" if valid else "MISSING_VALID_REFERENCE",
            "rule":list(rule),"threshold_met":hit(px) if valid else None,
            "prior_5_session_low":low,"prior_5_session_breach":hit(low) if isinstance(low,(int,float)) and low>0 else None,
            "daily_bar_source_url":quote.get("daily_bar_source_url"),"daily_policy":quote.get("daily_policy"),
            "attempts":quote.get("attempts",[])[:4],"broker_spread_status":"NOT_VERIFIED","orders_enabled":False}

def recovery_accountability(prior,btc,now):
    """Provider seen IDs are not alert delivery. Preserve first detection independently."""
    rows={r["event_id"]:dict(r) for r in prior if r.get("event_id")}
    for event in btc.get("recovery_replay",{}).get("events",[]):
        eid=event.get("event_id"); t=as_stamp(event.get("bar_completed_at_utc"))
        if not eid or not t or t>now:continue
        if eid not in rows:
            rows[eid]={"event_id":eid,"phase":event.get("phase"),"bar_completed_at_utc":t.isoformat(),
                       "first_accountability_observed_at_utc":now.isoformat(),
                       "aud_close":event.get("aud_close"),"usd_close":event.get("usd_close"),
                       "historical_execution_verified":False,"alert_delivery_status":"UNVERIFIED",
                       "first_detection_latency_seconds":None}
        rows[eid]["last_observed_at_utc"]=now.isoformat()
    return sorted(rows.values(),key=lambda r:r.get("bar_completed_at_utc",""))[-100:]


def approved_action_leads(payload,now,url="https://api.fda.gov/drug/drugsfda.json"):
    """Filter each submission independently; the API matches whole applications."""
    import re
    from urllib.parse import urlencode
    rows={}
    for app in payload.get("results",[]):
        ident=str(app.get("application_number") or "")
        sponsor=str(app.get("sponsor_name") or "")
        if not re.fullmatch(r"(?:NDA|BLA|ANDA)\d{6}",ident) or not sponsor:continue
        for sub in app.get("submissions",[]):
            if sub.get("submission_status")!="AP":continue
            try:day=datetime.strptime(str(sub.get("submission_status_date")),"%Y%m%d").date()
            except ValueError:continue
            if not now.date()-timedelta(days=30)<=day<=now.date():continue
            key=ident+":"+str(sub.get("submission_type"))+":"+str(sub.get("submission_number"))+":"+day.isoformat()
            rows[key]={"lead_id":hashlib.sha256(key.encode()).hexdigest()[:20],
                "title":sponsor+" — FDA recorded approved submission "+ident+" "+str(sub.get("submission_type") or ""),
                "source_url":url+"?"+urlencode({"search":'application_number:"'+ident+'"',"limit":1}),
                "action_date":day.isoformat(),"published_at_utc":None,
                "first_observed_at_utc":now.isoformat(),"region":"BIOTECH_FDA","provider":"openfda_drugsfda",
                "ticker_pointers":[],"validation_status":"RECORDED_APPROVED_SUBMISSION_NOT_PDUFA_OR_NEW_DRUG_INFERENCE",
                "valuation_required_for_discovery":False,"orders_enabled":False,"buy_signal":False}
    return list(rows.values())[:100]
