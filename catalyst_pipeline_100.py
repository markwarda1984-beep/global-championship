"""Championship 10.0 additive research queue. No orders or validated buy signals."""
import hashlib
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from championship_90 import evidence_record, number, read
from discovery_engine import (SEC_TICKERS, SEC_FEED, sec_cik_map, parse_sec_atom,
                              normalize_company, valid_sec_contact)

def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, TypeError):
        return None

def scenario_preview(packet, quote, now):
    """Only reviewed assumptions, not a claimed probability or automatic trade."""
    out = {"scenarios": None, "provisional_entry_limit": None,
           "break_even_binary_success_pct": None, "missing": []}
    if not evidence_record(packet, now, 30):
        out["missing"] = ["DATED_REVIEWED_SCENARIO_PACKET"]
        return out
    f = packet["facts"]
    shares = number(f.get("fully_diluted_shares"))
    values = f.get("scenario_equity_values")
    required = number(f.get("required_base_return_pct"))
    loss = number(f.get("max_bear_loss_pct"))
    if not shares or shares <= 0 or not isinstance(values, dict) or not f.get("scenario_assumptions") or not f.get("currency") or f.get("share_basis") != "LISTED_COMMON_EQUIVALENT":
        out["missing"] = ["RECONCILED_DILUTED_SCENARIO_EQUITY_VALUES_AND_ASSUMPTIONS"]
        return out
    nums = [number(values.get(k)) for k in ("bear", "base", "bull")]
    if any(x is None or x < 0 for x in nums) or nums != sorted(nums):
        out["missing"] = ["ORDERED_NONNEGATIVE_SCENARIO_VALUES"]
        return out
    bear, base, bull = (x / shares for x in nums)
    out.update(scenarios=dict(zip(("bear","base","bull"), (bear,base,bull))),
               currency=f["currency"], assumptions=f["scenario_assumptions"],
               source_url=packet["source_url"], facts_sha256=packet["facts_sha256"])
    if required is None or required < 0 or loss is None or not 0 <= loss <= 100:
        out["missing"] = ["REVIEWED_RETURN_AND_DOWNSIDE_ASSUMPTIONS"]
        return out
    limit = base / (1 + required/100)
    if loss < 100:
        limit = min(limit, bear / (1-loss/100))
    if limit > 0:
        out["provisional_entry_limit"] = math.floor(limit*10000)/10000
    px = number((quote or {}).get("price"))
    if px and px > 0 and (quote or {}).get("currency") == f["currency"] and bull > bear and bear <= px <= bull:
        out["break_even_binary_success_pct"] = 100*(px-bear)/(bull-bear)
    out["status"] = "ASSUMPTION_BASED_RESEARCH_ONLY_NOT_EXECUTABLE"
    return out

def issuer_match(title, directory, pointers=()):
    """Require unique company-name match; a ticker mention alone is not identity."""
    name = " " + normalize_company(title) + " "
    matches = {}
    for corp in directory.values():
        norm = normalize_company(corp["company"])
        if len(norm) >= 7 and " " + norm + " " in name:
            matches[corp["ticker"]] = corp
    if len(matches) == 1:
        corp = next(iter(matches.values()))
        if not pointers or corp["ticker"] in pointers:
            return corp
    return None

def primary_pointers(now, offline=False, session=None):
    health = {}
    if offline:
        return {}, [], {"status":"OFFLINE"}
    contact = os.getenv("SEC_USER_AGENT", "")
    if not valid_sec_contact(contact):
        return {}, [], {"status":"CONFIGURATION_REQUIRED","source":"SEC_USER_AGENT"}
    import requests
    session = session or requests.Session()
    headers = {"User-Agent":contact, "Accept":"application/json, application/atom+xml"}
    directory = {}
    filings = []
    try:
        r = session.get(SEC_TICKERS, headers=headers, timeout=15)
        r.raise_for_status()
        directory = sec_cik_map(r.json())
        health["directory"] = {"status":"OK","count":len(directory)}
    except Exception as exc:
        health["directory"] = {"status":"UNAVAILABLE","error":type(exc).__name__,
                               "http_status":getattr(getattr(exc,"response",None),"status_code",None)}
        return {}, [], health
    for form in ("8-K","6-K"):
        try:
            r = session.get(SEC_FEED, headers=headers, timeout=15,
                params={"action":"getcurrent","type":form,"owner":"include","count":"100","output":"atom"})
            r.raise_for_status()
            found = parse_sec_atom(r.text,directory,now)
            filings.extend(dict(row, form=form) for row in found.values())
            health[form] = {"status":"OK","count":len(found),"coverage":"Latest 100 filing references; not exhaustive or validated catalysts"}
        except Exception as exc:
            health[form] = {"status":"UNAVAILABLE","error":type(exc).__name__,
                            "http_status":getattr(getattr(exc,"response",None),"status_code",None)}
            if health[form]["http_status"] in (401,403,429):
                break
    return directory, filings, health

def load_rows(path):
    obj = read(path,{})
    rows = list(obj.get("candidates",[]))
    for part in obj.get("parts",[]):
        if Path(part).name == part:
            rows.extend(read(path.parent/part,{}).get("candidates",[]))
    return rows

def key_for(row):
    catalyst = row.get("catalyst") or {}
    if catalyst.get("event_id"):
        return "event:" + str(catalyst["event_id"])
    if row.get("lead_id"):
        return "lead:" + str(row["lead_id"])
    if row.get("ticker"):
        return "issuer:" + row["ticker"]
    return None

def carry_queue(previous, incoming, now):
    """Preserve first actual observation, retry deadlines and source outage history."""
    known = {key_for(row):dict(row) for row in previous if key_for(row)}
    seen = set()
    for current in incoming:
        key = key_for(current)
        if not key:
            continue
        old = known.get(key,{})
        row = dict(old, **current)
        row["first_detected_at_utc"] = old.get("first_detected_at_utc") or now.isoformat()
        row["last_observed_at_utc"] = now.isoformat()
        row["observation_count"] = int(old.get("observation_count",0))+1
        row["carried_forward"] = False
        known[key] = row
        seen.add(key)
    for key,row in known.items():
        if key not in seen:
            row["carried_forward"] = True
            row["quote_recheck_required"] = True
            # Old execution/entry indications never become fresh by persistence.
            row["status"] = "RESEARCH_REQUIRED_CARRIED_FORWARD"
            row["entry_limit"] = None
            row["valuation_preview"] = None
            row["valuation"] = None
        catalyst = row.get("catalyst") or {}
        try:
            end = date.fromisoformat(catalyst.get("event_date",""))
        except (TypeError,ValueError):
            end = None
        row["lifecycle"] = "EVENT_DATE_PASSED_REASSESS_RESULT" if end and end < now.date() else "OPEN_RESEARCH"
        first = stamp(row.get("first_detected_at_utc"))
        row["age_hours"] = round((now-first).total_seconds()/3600,2) if first else None
        row["next_action"] = ("Resolve event outcome from issuer" if row["lifecycle"].startswith("EVENT_DATE_PASSED")
                              else "Retrieve primary disclosure, reconcile economics and refresh quote")
        row["review_due_at_next_existing_check"] = True
        row["buy_signal"] = False
        row["orders_enabled"] = False
    return sorted(known.values(),key=lambda r:(
        r.get("research_priority")!="URGENT_RESEARCH",r.get("lifecycle")!="OPEN_RESEARCH",
        r.get("first_detected_at_utc",""),key_for(r)))

def enrich_queue(queue, previous, directory, filings, packets, now):
    rows = []
    for source in queue:
        row = dict(source)
        if not row.get("ticker"):
            corp = issuer_match(row.get("headline") or "",directory,row.get("ticker_pointers") or ())
            if corp:
                row.update(ticker=corp["ticker"],issuer=corp["company"],exchange=corp["exchange"],
                           identity_status="SEC_DIRECTORY_NAME_MATCH_REVIEW_SOURCE_CLAIM",
                           status="PRIMARY_CATALYST_RESEARCH_REQUIRED")
        if row.get("ticker"):
            row["valuation_preview"] = scenario_preview(packets.get(row["ticker"]),row.get("quote"),now)
        rows.append(row)
    # Independent primary filing references, even outside fixed 200.
    for filing in filings:
        url = filing["evidence_url"]
        rows.append({"lead_id":hashlib.sha256(url.encode()).hexdigest()[:20],
                     "ticker":filing["ticker"],"issuer":filing["company"],
                     "exchange":filing["exchange"],"source_url":url,
                     "published_at_utc":filing["evidence_date"],
                     "headline":filing.get("filing_title"),"form":filing["form"],
                     "status":"PRIMARY_FILING_CONTENT_REVIEW_REQUIRED",
                     "research_priority":"STANDARD_RESEARCH",
                     "missing_inputs":["MATERIAL_EVENT_AND_FINANCIAL_EVIDENCE_REVIEW"],
                     "entry_limit":None,"buy_signal":False,"orders_enabled":False,
                     "comprehensive_valuation_dependency":False})
    return carry_queue(previous,rows,now)
