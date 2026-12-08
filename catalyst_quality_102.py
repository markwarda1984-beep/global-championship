"""Evidence-quality, security identity and forward-window extraction.
Everything emitted by automatic text extraction remains a research lead.
"""
import hashlib
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin,urlparse

from bs4 import BeautifulSoup
from catalyst_pipeline_100 import stamp, scenario_preview
from championship_90 import evidence_record,number

EXCLUDED=re.compile(r"\b(warrants?|rights|units?|preferred|preference shares|notes due|debentures|exchange traded fund|blank check|special purpose acquisition|acquisition (?:corp(?:oration)?|company|holdings|group|co)\b)\b",re.I)
WINDOW=re.compile(r"\b(?:Q[1-4]\s+20\d{2}|(?:first|second|third|fourth)\s+quarter\s+(?:of\s+)?20\d{2}|(?:first|second)\s+half\s+(?:of\s+)?20\d{2}|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+20\d{2}|(?:year[- ]end|end of)\s+20\d{2}|(?:early|mid|late)\s+20\d{2})\b",re.I)
FORWARD=re.compile(r"\b(expect(?:s|ed)?|anticipat(?:e|es|ed)|target(?:s|ed)?|plan(?:s|ned)?|scheduled|project(?:s|ed)?)\b",re.I)
EVENT=re.compile(r"\b(topline|readout|clinical (?:data|results|trial)|FDA|PDUFA|primary endpoint|production|commercial launch|commissioning|contract|milestone|regulatory decision|earnings release|investor day)\b",re.I)
RISK=re.compile(r"\b(going concern|warrants?|equity offering|private placement|convertible|dilution|trading halt|bankruptcy)\b",re.I)
MATERIAL=re.compile(r"\b(material definitive agreement|clinical results|topline|contract award|customer agreement|strategic investment|guidance|financial results|production milestone|FDA|PDUFA|acquisition agreement|commercial launch)\b",re.I)

def excluded_instrument(row,metadata):
    # Do not infer a warrant from a ticker suffix alone; use issuer or instrument name.
    names=" ".join(str(v or "") for v in (row.get("issuer"),metadata.get("name"),metadata.get("security_title"),row.get("security_title")))
    if EXCLUDED.search(names) or str(metadata.get("security_type","")).upper() in {"ETF","WARRANT","RIGHT","UNIT","PREFERRED","FUND","DEBT","RIGHT_OR_COMPOSITE_UNIT","DEBT_SECURITY","NON_OPERATING_AGENCY"}:
        return True
    return False

def parse_windows(text):
    """Keep original issuer wording; do not convert quarters to exact dates."""
    result=[]
    for m in WINDOW.finditer(text):
        excerpt=text[max(0,m.start()-210):min(len(text),m.end()+160)]
        if FORWARD.search(excerpt) and EVENT.search(excerpt):
            result.append({"issuer_window_text":m.group(0),"excerpt":excerpt[:380],
                           "date_status":"UNREVIEWED_ISSUER_WINDOW_EXACT_DATE_UNKNOWN",
                           "event_date":None})
        if len(result)>=4:break
    return result

def safe_sec(url):
    p=urlparse(url)
    return p.scheme=="https" and p.hostname in ("www.sec.gov","sec.gov") and p.path.lower().startswith("/archives/edgar/data/")

def inspect_sec_filing(row,sources,now):
    url=row.get("source_url") or ""
    result={"ticker":row.get("ticker"),"source_url":url,"status":"NOT_CHECKED","issuer_windows":[],
            "material_flags":[],"risk_flags":[],"primary_event_validated":False}
    if not safe_sec(url):return result
    try:
        response=sources.get(url,sec=True)
        if len(response.content)>3000000:raise ValueError("document size limit")
        soup=BeautifulSoup(response.text,"html.parser")
        documents=[]
        # On a filing-index page read the main 8-K/6-K and the first press-release exhibit.
        for tr in soup.select("tr"):
            cells=tr.find_all("td")
            if len(cells)<4:continue
            form=" ".join(cells[-2].stripped_strings).upper()
            if form not in ("8-K","6-K","EX-99.1","EX-99"):continue
            link=tr.select_one("a[href]")
            if link:
                dest=urljoin(url,link["href"])
                if safe_sec(dest) and "/ixviewer/" not in dest and not dest.endswith(".xml"):
                    documents.append(dest)
        if documents:
            raw=[]
            for doc in list(dict.fromkeys(documents))[:2]:
                r=sources.get(doc,sec=True)
                if len(r.content)<=3000000:raw.append((doc,r.content,r.text))
        else:raw=[(url,response.content,response.text)]
        flags=set();risks=set();windows=[];provenance=[]
        for doc,body,html in raw:
            text=" ".join(BeautifulSoup(html,"html.parser").stripped_strings)[:160000]
            flags.update(x.group(0).lower() for x in MATERIAL.finditer(text))
            risks.update(x.group(0).lower() for x in RISK.finditer(text))
            for w in parse_windows(text):
                w.update(source_url=doc,source_document_sha256=hashlib.sha256(body).hexdigest())
                windows.append(w)
            provenance.append({"url":doc,"sha256":hashlib.sha256(body).hexdigest()})
        result.update(status="PRIMARY_TEXT_SCREENED_NOT_ECONOMICS_REVIEWED" if raw else "NO_BOUNDED_DOCUMENT",
                      material_flags=sorted(flags)[:12],risk_flags=sorted(risks)[:12],
                      issuer_windows=windows[:4],documents=provenance,observed_at_utc=datetime.now(timezone.utc).isoformat())
    except Exception as exc:result.update(status="SOURCE_UNAVAILABLE",error=type(exc).__name__)
    return result

def reviewed_decision(packet,ticker,quote,now):
    """Only reviewed primary scenarios can produce a conditional research entry.
    Missing execution remains explicit, never an automatic order or fill.
    """
    out={"classification":"RESEARCH_REQUIRED","validated_entry_limit":None,
         "conditional_research_limit":None,"max_aud_allocation":None,"blockers":[],"orders_enabled":False}
    if not evidence_record(packet,now,30):
        out["blockers"]=["DATED_RECONCILED_CATALYST_ECONOMICS"];return out
    f=packet["facts"]
    required=["dilution_reviewed","catalyst_confirmed","downside_reviewed"]
    if f.get("ticker")!=ticker or any(f.get(k) is not True for k in required):
        out["blockers"]=["ISSUER_CATALYST_DILUTION_AND_DOWNSIDE_REVIEW"];return out
    runway=number(f.get("cash_runway_months"))
    if (runway is None or runway<=0) and f.get("funding_plan_reviewed") is not True:
        out["blockers"]=["FINANCIAL_RUNWAY_OR_FUNDING_PLAN"];return out
    if not f.get("invalidation") or not f.get("exit_plan"):
        out["blockers"]=["THESIS_INVALIDATION_AND_EXIT"];return out
    preview=scenario_preview(packet,quote,now);limit=number(preview.get("provisional_entry_limit"))
    if not limit or limit<=0:
        out["blockers"]=preview.get("missing") or ["UNATTRACTIVE_SCENARIO_ECONOMICS"];return out
    allocation=number(f.get("max_aud_allocation"))
    if allocation is None or not 0<allocation<=300:
        out["blockers"]=["REVIEWED_STARTER_ALLOCATION_WITHIN_TRIAL"];return out
    if allocation>200 and f.get("exceptional_conviction_reviewed") is not True:
        out["blockers"]=["EXCEPTIONAL_CONVICTION_REVIEW"];return out
    out.update(classification="CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED",
               conditional_research_limit=limit,financial_entry_limit=limit,
               financial_validation_status="REVIEWED_FINANCIAL_SCENARIO_NOT_EXECUTION",
               scenario_source=preview.get("source_url"),scenario_facts_sha256=preview.get("facts_sha256"),
               max_aud_allocation=allocation,
               currency=preview.get("currency"),scenarios=preview.get("scenarios"),
               invalidation=f["invalidation"],exit_plan=f["exit_plan"],
               blockers=["CONFIRM_EXECUTABLE_BID_ASK_BROKER_MINIMUMS_FEES_FX_TAX_REMAINING_CAPITAL"])
    px=number(quote.get("price"));ts=stamp(quote.get("as_of_utc"))
    if px and px>0 and ts and ts<=now and quote.get("currency")==preview.get("currency"):
        out["indicative_price_relation"]="AT_OR_BELOW_LIMIT" if px<=limit else "ABOVE_LIMIT_DO_NOT_CHASE"
        out["price_age_seconds"]=round((now-ts).total_seconds())
    return out
