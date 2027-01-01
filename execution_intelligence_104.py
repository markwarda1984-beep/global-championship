"""10.4 additive decision completion and persistent observed threshold monitoring.
No order generation, simulated fills, invented entry limits or broker connection.
"""
import argparse
import hashlib
import copy
import json
import math
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RULES = {"HPE": (40, "<", "USD"), "SKS.AX": (5, "<=", "AUD"),
         "DUG.AX": (1.5, "<=", "AUD")}
TARGET = 99
INTERVAL_MONITORS = {**{t: r[2] for t, r in RULES.items()}, "NVDA": "USD", "SMMT": "USD", "BTC-USD": "USD"}

def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (TypeError, ValueError):
        return None

def positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0

def read(path):
    return json.loads(path.read_text()) if path.exists() else {}

def rows(path, key):
    obj=read(path)
    if obj.get("parts"):
        return [r for part in obj["parts"] for r in read(path.parent/part).get(key,[])]
    return obj.get(key, [])

def observed_crossing(previous, quote, rule, now):
    limit, op, currency = rule
    ts=stamp(quote.get("as_of_utc"))
    px=quote.get("price")
    old=stamp(previous.get("quote_at_utc"))
    if not (ts and ts<=now and now-ts<=timedelta(hours=24) and positive(px)
            and quote.get("currency")==currency and quote.get("source_url")):
        return dict(previous), "MISSING_STALE_OR_UNVERIFIED_SAMPLE"
    if old and ts<=old:
        return dict(previous), "DUPLICATE_OR_OUT_OF_ORDER"
    hit=px<limit if op=="<" else px<=limit
    same=previous.get("rule")==[limit,op,currency]
    prior=previous.get("below") if same else None
    status="CROSSED_INTO_REVIEW" if prior is False and hit else (
        "FIRST_OBSERVATION_AT_LIMIT" if prior is None and hit else
        "CROSSED_ABOVE_LIMIT" if prior is True and not hit else
        "STILL_AT_LIMIT" if hit else "ABOVE_LIMIT")
    current={"quote_at_utc":ts.isoformat(),"price":px,"below":hit,
             "source_url":quote["source_url"],"rule":[limit,op,currency],
             "last_crossing":previous.get("last_crossing") if same else None}
    if status in ("CROSSED_INTO_REVIEW","FIRST_OBSERVATION_AT_LIMIT"):
        current["last_crossing"]={"status":status,"quote_at_utc":ts.isoformat(),"price":px}
    return current,status

def completion(row, now):
    q=row.get("quote") or {}; d=row.get("decision") or {}; c=row.get("catalyst") or {}
    f=row.get("financials") or {}; ts=stamp(q.get("as_of_utc"))
    blockers=list(dict.fromkeys(d.get("blockers") or []))
    fresh=bool(ts and ts<=now and now-ts<=timedelta(hours=24) and positive(q.get("price")))
    if not fresh: blockers.append("REFRESH_TIMESTAMPED_QUOTE")
    if not q.get("bid") or not q.get("ask"): blockers.append("BROKER_BID_ASK_AND_EXECUTION")
    if not f.get("source_document_sha256"): blockers.append("PRIMARY_FINANCIAL_PROVENANCE")
    if not positive(d.get("validated_entry_limit")) and not blockers:
        blockers.append("VALIDATED_ENTRY_LIMIT_NOT_AVAILABLE")
    blockers=list(dict.fromkeys(blockers))
    # The upstream validated entry gate is authoritative; never turn a preview into a buy.
    validated=d.get("validated_entry_limit")
    disposition="NO_ENTRY_EVIDENCE_BLOCKED" if blockers or not positive(validated) else "MANUAL_VALIDATED_ENTRY_REVIEW"
    from research_intelligence_105 import decision_plan
    plan=decision_plan(row,now)
    # Decision-complete financial scenarios do not certify execution.
    if plan["disposition"]=="CONDITIONAL_ENTRY":
        disposition="CONDITIONAL_ENTRY_MANUAL_CONFIRMATION"
    elif plan["disposition"]=="NO_BUY_ABOVE_REVIEWED_LIMIT":
        disposition="NO_BUY_ABOVE_REVIEWED_LIMIT"
    elif plan["disposition"]=="BLOCKED_ASX_INITIAL_PARCEL":
        disposition="BLOCKED_ASX_INITIAL_PARCEL"
        blockers=list(dict.fromkeys(blockers+plan["blockers"]))
    commercial=row.get("commercial_guidance_sensitivity") or {}
    values=commercial.get("scenarios") or {}
    # A stale but sourced observed price may reject the modeled economics at
    # that observation, never establish a current executable decision.
    dated_observation=bool(ts and timedelta(0)<=now-ts<=timedelta(days=7) and positive(q.get("price")) and q.get("source_url"))
    commercial_above=dated_observation and positive(values.get("bull")) and q.get("currency")==commercial.get("currency") and q["price"]>values["bull"]
    commercial_disposition=("NO_BUY_ON_EXISTING_COMMERCIAL_CASHFLOW_SCENARIO" if fresh else "NO_BUY_AT_LAST_OBSERVED_PRICE_ON_COMMERCIAL_SCENARIO") if commercial_above else "UNRESOLVED_OR_NOT_APPLICABLE"
    if plan["disposition"]=="EVIDENCE_BLOCKED" and commercial_above and fresh:
        disposition="NO_BUY_ON_EXISTING_COMMERCIAL_SCENARIO"
        plan["disposition"]="NO_BUY_ON_EXISTING_COMMERCIAL_SCENARIO"
        plan["remaining_catalyst_blockers"]=list(plan["blockers"])
        plan["blockers"]=[]
    return {"ticker":row["ticker"],"commercial_path_disposition":commercial_disposition,"decision_plan":plan,"financial_risk":f.get("financial_risk"),"catalyst_economics_hurdle":row.get("catalyst_economics_hurdle"),"commercial_guidance_sensitivity":row.get("commercial_guidance_sensitivity"),"automatic_economics":row.get("automatic_economics"),"financial_source_attempt":row.get("financial_source_attempt"),"priority_filing_evidence":row.get("priority_filing_evidence"),"outside_original_200":bool(row.get("outside_original_200")),
        "decision":disposition,"upstream_decision":d.get("classification"),"blockers":blockers,
        "next_evidence_task":blockers[0] if blockers else "VERIFY_MANUAL_EXECUTION_AND_RISK",
        "review_due_utc":(now+timedelta(hours=1)).isoformat(),"event_date":c.get("event_date"),
        "event_status":c.get("validation_status"),"event_source":c.get("source_url") or row.get("source_url"),
        "first_detected_at_utc":row.get("first_detected_at_utc"),"price":q.get("price") if positive(q.get("price")) else None,
        "quote_at_utc":q.get("as_of_utc"),"quote_source":q.get("source_url"),"currency":q.get("currency"),
        "financial_source":f.get("source_url"),"financial_hash":f.get("source_document_sha256"),
        "conditional_research_limit":d.get("conditional_research_limit"),"financial_entry_limit":d.get("financial_entry_limit"),
        "financial_validation_status":d.get("financial_validation_status"),"validated_entry_limit":validated,
        "orders_enabled":False,"buy_signal":False,"execution_verified":False}

def replay(journal, now=None):
    """Only prior observed decisions; no retrospective entry or simulated return."""
    groups={}
    now=now or datetime.now(timezone.utc)
    for r in journal:
        ts=stamp(r.get("observed_at_utc")); qt=stamp(r.get("quote_at_utc"))
        if ts and qt and qt<=ts<=now and qt>=(stamp(r.get("first_detected_at_utc")) or ts) and positive(r.get("price")) and r.get("currency") and r.get("ticker"):
            groups.setdefault(r["ticker"],[]).append((ts,qt,r))
    changes=[]
    for ticker, seq in groups.items():
        seq.sort(key=lambda x:x[0]); first=seq[0]
        later=[x for x in seq[1:] if x[1]>first[1] and x[2]["currency"]==first[2]["currency"]]
        if not later:continue
        last=later[-1]
        changes.append({"ticker":ticker,"first_observed_at":first[0].isoformat(),
            "first_decision":first[2].get("decision"),"first_quote_at":first[1].isoformat(),
            "last_quote_at":last[1].isoformat(),"observed_change_pct":round(100*(last[2]["price"]/first[2]["price"]-1),3),
            "actual_return":None,"corporate_actions_verified":False})
    return sorted(changes,key=lambda x:x["observed_change_pct"])

def merge_interval_history(prior, current):
    import hashlib
    def identity(event):
        fields=[event.get(k) for k in ("ticker","status","limit","bar_start_utc")]
        return hashlib.sha256(json.dumps(fields,separators=(",",":")).encode()).hexdigest()[:24]
    by_id={}; new=[]
    for event in prior:
        key=identity(event)
        by_id.setdefault(key,dict(event,event_id=key))
    for event in current:
        key=identity(event)
        if key not in by_id:
            record=dict(event,event_id=key)
            by_id[key]=record;new.append(record)
    return list(by_id.values())[-100:],new

def interval_source_health(ticker,state,sources,errors,now,offline=False):
    current=state.get(ticker) or {}
    cursor=stamp(current.get("cursor"))
    age=(now-cursor).total_seconds() if cursor else None
    if offline:status="OFFLINE"
    elif ticker not in sources:status="SOURCE_ERROR" if ticker in errors else "SOURCE_UNAVAILABLE"
    elif age is None or age<0:status="INVALID_BAR_TIMESTAMP"
    elif ticker=="BTC-USD" and age>900:status="STALE_CONTINUOUS_MARKET_BAR"
    else:status="SOURCE_RETRIEVED_BAR_TIMESTAMP_RECORDED"
    return {"status":status,"last_completed_bar_utc":current.get("cursor"),
            "bar_age_seconds":round(age) if age is not None else None,
            "last_close":current.get("last_close") if positive(current.get("last_close")) else None,
            "currency":INTERVAL_MONITORS.get(ticker),
            "source_url":sources.get(ticker),
            "configured_threshold":ticker in RULES or ticker=="BTC-USD"}

def priority_key(row, now):
    c=row.get("catalyst") or {}
    try: days=(datetime.strptime(c.get("event_date",""),"%Y-%m-%d").date()-now.date()).days
    except (ValueError,TypeError): days=999
    verified=c.get("validation_status")=="REVIEWED_PRIMARY_EVENT" and 0<=days<=30
    return (not verified,not bool(row.get("outside_original_200")),days if verified else 999,
            row.get("research_rank",999),row["ticker"])

def priority_history(root):
    """Recover actual archived priority quotes; a daily low is not a broker fill."""
    path="reports/priority_quotes_90.json"
    result={ticker:[] for ticker in RULES}
    try:
        commits=subprocess.run(["git","log","-40","--format=%H","--",path],cwd=root,
                               capture_output=True,text=True,timeout=15).stdout.splitlines()
        for commit in commits:
            raw=subprocess.run(["git","show",commit+":"+path],cwd=root,capture_output=True,
                               text=True,timeout=10).stdout
            try: obj=json.loads(raw)
            except ValueError:continue
            ts=stamp(obj.get("published_at_utc"))
            if not ts:continue
            for ticker,(limit,op,currency) in RULES.items():
                q=(obj.get("quotes") or {}).get(ticker) or {}; px=q.get("price")
                if positive(px) and q.get("currency")==currency and q.get("quote_date"):
                    result[ticker].append({"commit":commit,"published_at_utc":ts.isoformat(),
                        "quote_date":q["quote_date"],"price":px,"currency":currency,
                        "threshold_met_by_reported_price":px<limit if op=="<" else px<=limit,
                        "source_path":path,"execution_verified":False})
    except (OSError,subprocess.TimeoutExpired):pass
    return result

def focus_order(ranked, prior, now):
    """Protect imminent verified catalysts and reviewed limits; rotate one
    overdue or economically rejected non-imminent lead per review."""
    candidates=[]; seen=set()
    for row in ranked:
        t=row.get("ticker")
        if t and t not in seen:
            candidates.append(row);seen.add(t)
    def reviewed(r):
        d=r.get("decision") or {}
        return positive(d.get("conditional_research_limit")) or positive(d.get("validated_entry_limit"))
    def imminent(r):
        event=r.get("catalyst") or {}
        try:
            return event.get("validation_status")=="REVIEWED_PRIMARY_EVENT" and 0<=(datetime.fromisoformat(event["event_date"]).date()-now.date()).days<=7
        except (ValueError,TypeError,KeyError):return False
    # ASX research remains in scope, but an unconfirmed new A$500 parcel cannot
    # consume a scarce actionable slot ahead of a comparable executable-market lead.
    # Verified imminent events still bypass this preference.
    def parcel_blocked(r):return str(r["ticker"]).upper().endswith(".AX")
    ordered=sorted(candidates,key=lambda r:(not imminent(r) and parcel_blocked(r),not reviewed(r)))
    previous=dict(prior.get("priority_rotation_ledger") or {})
    for r in prior.get("priority_decisions",[]):
        previous[r.get("ticker")]=dict(previous.get(r.get("ticker"),{}),**r)
    def stalled(r):
        p=previous.get(r["ticker"],{})
        due=stamp(p.get("review_due_utc"))
        return (p.get("decision")=="NO_ENTRY_EVIDENCE_BLOCKED" and due and due<=now) or p.get("commercial_path_disposition")=="NO_BUY_ON_EXISTING_COMMERCIAL_CASHFLOW_SCENARIO"
    replaceable=[i for i,r in enumerate(ordered[:3]) if stalled(r) and not reviewed(r) and not imminent(r)]
    if not replaceable:return ordered
    # Missing financials prompt enrichment rather than excluding an identified alternative.
    alternatives=[r for r in ordered[3:] if r.get("outside_original_200") and positive((r.get("quote") or {}).get("price"))]
    if alternatives:
        alternatives.sort(key=lambda r:(not imminent(r),not imminent(r) and parcel_blocked(r),
            previous.get(r["ticker"],{}).get("last_attempt_at_utc") or "",
            stalled(r),not bool((r.get("financials") or {}).get("source_document_sha256")),
            not bool((r.get("commercial_guidance_sensitivity") or {}).get("scenarios")),
            not bool((r.get("automatic_economics") or {}).get("reverse_scenarios")),
            r.get("last_researched_at_utc") or "",r.get("research_rank",999),r["ticker"]))
        alternative=alternatives[0]
        i=replaceable[-1]
        displaced=ordered[i]
        ordered=ordered[:i]+[alternative]+ordered[i+1:3]+[displaced]+[r for r in ordered[3:] if r["ticker"]!=alternative["ticker"]]
    return ordered

def refresh_priority_candidates(root, ranked, now, enrich_fn=None):
    """Re-run evidence extraction for the same three leading issuers, not merely their labels."""
    if enrich_fn is None:
        from decision_intelligence_101 import enrich as enrich_fn
    selected=[]; seen=set()
    for row in ranked:
        ticker=row.get("ticker")
        if ticker and ticker not in seen:
            selected.append(row);seen.add(ticker)
        if len(selected)==3:break
    if not selected:return {},{"status":"NO_CANDIDATES","attempted":0,"refreshed":0}
    directory={}
    for row in selected:
        cik=(row.get("financials") or {}).get("cik")
        if cik:directory[str(cik)]={"ticker":row["ticker"]}
    try:
        refreshed,_,_,health,_=enrich_fn(root,selected,directory,now,limit=len(selected),focused=True)
        by={r["ticker"]:r for r in refreshed if r.get("ticker") in seen}
        return by,{"status":"COMPLETED" if len(by)==len(selected) else "PARTIAL",
                   "attempted":len(selected),"refreshed":len(by),"health":health,
                   "missing_tickers":[r["ticker"] for r in selected if r["ticker"] not in by]}
    except Exception as exc:
        return {},{"status":"FAILED_PRIOR_RESEARCH_RETAINED","attempted":len(selected),"refreshed":0,
                   "error":type(exc).__name__,"missing_tickers":[r["ticker"] for r in selected]}

def restore_execution_state(out, core):
    """Rehydrate spilled prior state; never silently reset rotation or event history."""
    for ref in core.get("diagnostic_files",[]):
        field=ref.get("field")
        if not field:continue
        try:
            refs=ref.get("parts") or [ref]
            pieces=[]
            for part in refs:
                name=Path(part["path"]).name
                if not name.startswith("diagnostic_"):raise ValueError("INVALID_DIAGNOSTIC_PATH")
                raw=(out/name).read_bytes()
                if len(raw)!=part["bytes"] or hashlib.sha256(raw).hexdigest()!=part["sha256"]:
                    raise ValueError("DIAGNOSTIC_INTEGRITY_FAILURE")
                obj=json.loads(raw)
                if obj.get("published_at_utc")!=core.get("published_at_utc"):
                    raise ValueError("DIAGNOSTIC_VINTAGE_MISMATCH")
                pieces.append(obj)
            if ref.get("encoding")=="json_fragments":
                core[field]=json.loads("".join(p["fragment"] for p in pieces))
            else:core[field]=pieces[0][field]
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
            core.setdefault("prior_state_recovery_errors",[]).append({"field":field,"error":type(exc).__name__})
    return core

def compact_execution_report(out, result):
    """Keep the primary report small without discarding detailed issuer evidence."""
    core=copy.deepcopy(result)
    index=[]
    for i,row in enumerate(core.get("priority_decisions",[])):
        name=f"priority_detail_{i:03}.json"
        payload={"published_at_utc":core["published_at_utc"],"orders_enabled":False,
                 "orders_generated":0,"decision":row}
        raw=json.dumps(payload,allow_nan=False,separators=(",",":")).encode()
        if len(raw)>=100000:raise ValueError("priority evidence record exceeds compact chunk limit")
        tmp=out/(name+".tmp");tmp.write_bytes(raw);tmp.replace(out/name)
        entry={"path":"reports/execution_104/"+name,"bytes":len(raw),
               "sha256":hashlib.sha256(raw).hexdigest(),"ticker":row["ticker"]}
        index.append(entry)
        filing=row.get("priority_filing_evidence")
        if isinstance(filing,dict):
            for doc in filing.get("documents",[]):
                doc.pop("passages",None)
        auto=row.get("automatic_economics")
        if isinstance(auto,dict):
            reverse=auto.pop("reverse_scenarios",None)
            if reverse is not None:auto["reverse_scenario_count"]=len(reverse)
            program=auto.get("program_sales_hurdles")
            if isinstance(program,dict):
                sales=program.pop("rows",None)
                if sales is not None:
                    program["row_count"]=len(sales)
                    program["illustrative_3x_cases"]=[v for v in sales if v.get("share_price_multiple")==3 and v.get("pre_royalty_after_other_cost_margin")==.30]

        row["detail_file"]=entry["path"]
    core["priority_detail_files"]=index
    for p in out.glob("priority_detail_*.json"):
        if p.name not in {Path(x["path"]).name for x in index}:p.unlink()
    def encode():
        return json.dumps(core,allow_nan=False,separators=(",",":")).encode()
    raw=encode()
    diagnostic=[]
    # Keep current price decisions and new events in the core. Historical and
    # supplemental detail is recoverable, not discarded to fit a fixed size.
    def spill(field, summary=None):
        value=core.get(field)
        if not value:return
        payload={"published_at_utc":core["published_at_utc"],"orders_enabled":False,
                 "orders_generated":0,field:value}
        blob=json.dumps(payload,allow_nan=False,separators=(",",":")).encode()
        def write(name,data):
            tmp=out/(name+".tmp");tmp.write_bytes(data);tmp.replace(out/name)
            return {"path":"reports/execution_104/"+name,"bytes":len(data),
                    "sha256":hashlib.sha256(data).hexdigest()}
        if len(blob)<90000:
            ref=write(f"diagnostic_{field}.json",blob)
            ref["field"]=field
        else:
            serialized=json.dumps(value,allow_nan=False,separators=(",",":"),ensure_ascii=True)
            parts=[]
            # Escaping can double size; a 20k character fragment stays bounded.
            for i in range(0,len(serialized),20000):
                data=json.dumps({"published_at_utc":core["published_at_utc"],"orders_enabled":False,
                      "orders_generated":0,"fragment":serialized[i:i+20000]},separators=(",",":")).encode()
                parts.append(write(f"diagnostic_{field}_{i//20000:03}.json",data))
            ref={"field":field,"encoding":"json_fragments","parts":parts}
        diagnostic.append(ref)
        core[field]=summary if summary is not None else ([] if isinstance(value,list) else {})
        core["diagnostic_files"]=diagnostic
    for field in ("loser_research_queue","observed_replay","catalyst_calendars","audit_summary",
                  "global_decision_rotation","global_reviewed_case_ledger","priority_rotation_ledger",
                  "parcel_incompatible_research","interval_event_history","threshold_event_history",
                  "historical_breaches","btc_recovery_history","btc_recovery_seen_ids"):
        if len(raw)<90000:break
        spill(field);raw=encode()
    # Keep essential dispositions, prices and blockers inline; large supplemental
    # case evidence remains available at the same pinned commit.
    keys=("ticker","price","latest_price","currency","quote_at_utc","quote_source","status",
          "disposition","decision","entry_limit","blockers","next_action","scenario_only_research_ceiling",
          "scenario_return_pct","scenarios","checked_at_utc","orders_enabled","buy_signal")
    for field in ("global_model_priority_decisions","primary_forward_case_reviews","forward_priority_decisions",
                  "specialist_priority_decisions","intrinsic_priority_decisions"):
        if len(raw)<90000:break
        value=core.get(field) or []
        if value:
            summary=[{k:row[k] for k in keys if k in row} for row in value]
            spill(field,summary);raw=encode()
    for field in ("global_decision_review_health","priority_evidence_refresh","interval_sources","interval_errors"):
        if len(raw)<90000:break
        value=core.get(field) or {}
        if value:
            summary={k:v for k,v in value.items() if not isinstance(v,(dict,list))}
            spill(field,summary);raw=encode()
    if len(raw)>=90000 and core.get("global_model_priority_decisions"):
        # A previously spilled summary can itself exceed the core budget.
        field="global_model_priority_decisions"
        if any(ref.get("field")==field for ref in diagnostic):
            core[field]=[{k:r.get(k) for k in ('ticker','disposition','entry_limit')}
                         for r in core[field]]
            raw=encode()
    names={Path(p["path"]).name for ref in diagnostic for p in (ref.get("parts") or [ref])}
    for p in out.glob("diagnostic_*.json"):
        if p.name not in names:p.unlink()
    if len(raw)>=100000:raise ValueError("essential execution core exceeds compact report size limit")
    return raw

def run(root=ROOT, now=None, offline=False):
    now=now or datetime.now(timezone.utc)
    out=root/"reports/execution_104"; out.mkdir(parents=True,exist_ok=True)
    research=root/"reports/opportunities"
    prior=restore_execution_state(out,read(out/"execution_intelligence_104.json") or read(research/"execution_intelligence_104.json"))
    # BTC is assessed independently, before equity research.
    btc_prior=prior.get("btc_recovery_decision",{})
    btc={"ticker":"BTC-AUD","disposition":"EVIDENCE_BLOCKED","blockers":["OFFLINE"],"orders_enabled":False,"buy_signal":False}
    if not offline:
        from decision_intelligence_101 import Sources
        from research_intelligence_105 import btc_recovery_decision
        btc_src=Sources()
        # A failed ticker request must never discard successfully retrieved candles.
        # Keep provider-specific evidence distinct; never pass an alternate book off as Kraken.
        attempts={}
        def btc_json(label,url):
            for attempt in range(3):
                try:
                    response=btc_src.get(url)
                    payload=response.json()
                    if isinstance(payload,dict) and payload.get("error"):
                        raise ValueError("PROVIDER_RESPONSE_ERROR")
                    attempts[label]={"url":url,"attempts":attempt+1,"status":"RETRIEVED",
                        "retrieved_at_utc":datetime.now(timezone.utc).isoformat()}
                    return payload
                except Exception as exc:
                    code=getattr(getattr(exc,"response",None),"status_code",None)
                    attempts[label]={"url":url,"attempts":attempt+1,"status":"FAILED",
                        "error":type(exc).__name__,"http_status":code}
                    if code in (400,401,403,404,429) or isinstance(exc,ValueError):break
            return {}
        usd=btc_json("kraken_usd","https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=15")
        aud=btc_json("kraken_aud","https://api.kraken.com/0/public/OHLC?pair=XBTAUD&interval=15")
        book=btc_json("kraken_book","https://api.kraken.com/0/public/Ticker?pair=XBTAUD")
        btc=btc_recovery_decision(usd,aud,book,datetime.now(timezone.utc),btc_prior)
        alternate={}
        for currency in ("USD","AUD"):
            if btc.get(currency.lower()) and (currency!="AUD" or btc.get("ask_aud")):continue
            url="https://api.exchange.coinbase.com/products/BTC-"+currency+"/ticker"
            data=btc_json("coinbase_"+currency.lower(),url)
            if isinstance(data,dict) and positive(data.get("price")) and stamp(data.get("time")):
                alternate[currency]={"price":float(data["price"]),"quote_at_utc":data["time"],
                    "source_url":url,"status":"INDEPENDENT_SPOT_REFERENCE_NOT_KRAKEN_EXECUTION"}
            elif isinstance(data,dict):
                try:
                    price=float(data.get("price") or 0)
                    if positive(price) and stamp(data.get("time")):
                        alternate[currency]={"price":price,"quote_at_utc":data["time"],"source_url":url,
                            "status":"INDEPENDENT_SPOT_REFERENCE_NOT_KRAKEN_EXECUTION"}
                except (TypeError,ValueError):pass
        btc["source_attempts"]=attempts
        btc["alternate_spot_references"]=alternate
    # Preserve replay identity across rolling-window expiry and provider outages.
    seen_recovery_ids=list(prior.get("btc_recovery_seen_ids",[]))
    if not seen_recovery_ids:
        seen_recovery_ids=list(btc_prior.get("recovery_replay",{}).get("event_ids",[]))
    replay_events=btc.get("recovery_replay",{}).get("events",[])
    seen_set=set(seen_recovery_ids)
    new_replay=[e for e in replay_events if e["event_id"] not in seen_set]
    btc["new_recovery_replay_events"]=new_replay
    if replay_events:
        btc["new_material_event"]=bool(new_replay or (btc.get("research_trigger") and
            (btc.get("event_id")!=btc_prior.get("event_id") or btc.get("phase")!=btc_prior.get("phase"))))
    seen_recovery_ids=list(dict.fromkeys(seen_recovery_ids+[e["event_id"] for e in replay_events]))[-256:]
    btc_history=list(prior.get("btc_recovery_history",[]))
    if btc.get("new_material_event"):
        btc_history.append({k:btc.get(k) for k in ("event_id","phase","observed_at_utc","disposition","usd","aud")})
    btc_history=btc_history[-5:]
    candidates=rows(research/"decision_intelligence_101.json","candidates")
    ranked=sorted((r for r in candidates if r.get("ticker")),key=lambda r:priority_key(r,now))
    ranked=focus_order(ranked,prior,now)
    refreshed,refresh_health=({},{"status":"OFFLINE","attempted":0,"refreshed":0}) if offline else refresh_priority_candidates(root,ranked,now)
    ranked=[refreshed.get(r["ticker"],r) for r in ranked]
    decision_now=now if offline else datetime.now(timezone.utc)
    chosen=[]; seen=set()
    for r in ranked:
        if r["ticker"] not in seen:
            decision=completion(r,decision_now)
            previous=next((p for p in prior.get("priority_decisions",[]) if p["ticker"]==r["ticker"]),{})
            if previous.get("blockers")==decision["blockers"] and previous.get("review_due_utc"):
                decision["review_due_utc"]=previous["review_due_utc"]
            decision["overdue"]=bool(stamp(decision["review_due_utc"]) and stamp(decision["review_due_utc"])<now)
            chosen.append(decision);seen.add(r["ticker"])
        if len(chosen)==3:break
    # Separately expose all parcel-incompatible candidates, including those
    # not selected for limited same-run financial work.
    parcel_research=[{"ticker":r["ticker"],"execution_status":"CAPITAL_PARCEL_INCOMPATIBLE",
        "initial_parcel_min_aud":500,"position_cap_aud":300,"orders_enabled":False,
        "event_date":(r.get("catalyst") or {}).get("event_date")}
        for r in ranked if str(r["ticker"]).upper().endswith(".AX")]
    ledger=dict(prior.get("priority_rotation_ledger") or {})
    for d in chosen:
        ledger[d["ticker"]]={k:d.get(k) for k in ("decision","commercial_path_disposition","review_due_utc")}
        ledger[d["ticker"]]["last_attempt_at_utc"]=decision_now.isoformat()
    ledger=dict(sorted(ledger.items(),key=lambda item:item[1].get("last_attempt_at_utc") or "",reverse=True)[:48])
    old=prior.get("threshold_state",{}); state={}; alerts=[]; priority_market_references={}
    if not offline:
        from decision_intelligence_101 import Sources, market_quote
        src=Sources()
    # The existing compact bridge is authoritative for validated historical entry models.
    # Research this pathway independently rather than letting three binary catalysts block it.
    from research_intelligence_105 import intrinsic_decision,pathway
    intrinsic=[]
    bridge_path=root/"reports/bridge/closest_top30.json"
    bridge_index=read(bridge_path)
    bridge_at=stamp(bridge_index.get("published_at_utc"))
    bridge_rows=[]
    if bridge_at and timedelta(0)<=now-bridge_at<=timedelta(hours=48):
        import hashlib
        for chunk in bridge_index.get("chunks",[]):
            p=root/chunk["path"]
            if p.exists() and p.parent==bridge_path.parent:
                raw=p.read_bytes()
                if len(raw)==chunk.get("bytes") and hashlib.sha256(raw).hexdigest()==chunk.get("sha256"):
                    bridge_rows.extend(json.loads(raw).get("rows",[]))
    for r in bridge_rows[:3]:
        if not r.get("ticker"):continue
        q={} if offline else market_quote(src,r["ticker"],now)
        intrinsic.append(intrinsic_decision(r,q,datetime.now(timezone.utc) if not offline else now))
    # Specialist source packets are independently assessed even when not in
    # the headline queue. Bound work and rotate oldest checked issuers.
    from sector_models_96 import assess as assess_sector, specialist_decision
    sector_registry=read(root/'settings/sector_packets_96.json').get('companies',{})
    fast_registry=read(root/'settings/fast_entry_packets_96.json').get('companies',{})
    prior_specialists={r['ticker']:r for r in prior.get('specialist_priority_decisions',[]) if r.get('ticker')}
    specialist=[]
    for ticker,packet in sorted(sector_registry.items(),key=lambda kv:(prior_specialists.get(kv[0],{}).get('checked_at_utc') or '',kv[0]))[:2]:
        evaluated_at=now if offline else datetime.now(timezone.utc)
        model=assess_sector(packet.get('method'),packet.get('evidence'),evaluated_at)
        # Registry identity is explicit, not inferred from a ticker mention.
        if (packet.get('evidence') or {}).get('facts',{}).get('ticker')!=ticker:
            model=dict(model,scenarios=None,missing_inputs=['SPECIALIST_PACKET_TICKER_MISMATCH'])
        q={} if offline else market_quote(src,ticker,evaluated_at)
        result=specialist_decision(ticker,model,q,now if offline else datetime.now(timezone.utc),fast_registry.get(ticker))
        result['checked_at_utc']=evaluated_at.isoformat()
        specialist.append(result)
    # Separately surface new forward scenarios; no legacy historical-entry veto.
    forward_priority=[]
    f_index=read(root/'reports/bridge/forward_review_rankings.json')
    f_at=stamp(f_index.get('published_at_utc'))
    if f_at and timedelta(0)<=now-f_at<=timedelta(hours=48):
        import hashlib
        f_rows=[]
        for chunk in f_index.get('chunks',[]):
            p=root/chunk['path']
            if p.parent!=bridge_path.parent or not p.exists():continue
            raw=p.read_bytes()
            if len(raw)==chunk.get('bytes') and hashlib.sha256(raw).hexdigest()==chunk.get('sha256'):
                f_rows.extend(json.loads(raw).get('rows',[]))
        from catalyst_quality_102 import reviewed_decision
        from research_intelligence_105 import decision_plan
        forward_candidates=[x for x in f_rows if x.get('ticker') and x.get('quote_fresh_for_research') and (x.get('scenario_return_pct') or {}).get('base',0)>0]
        # A reviewed decision packet is not trapped behind an arbitrary legacy ranking.
        forward_candidates.sort(key=lambda x: x['ticker'] not in fast_registry)
        for row in forward_candidates[:3]:
            q={} if offline else market_quote(src,row['ticker'],now)
            px=q.get('price');ts=stamp(q.get('as_of_utc'));s=row['scenarios']
            fresh=bool(positive(px) and ts and timedelta(0)<= (now if offline else datetime.now(timezone.utc))-ts <=timedelta(hours=24) and q.get('currency')==row['currency'] and q.get('source_url'))
            evaluated_at=now if offline else datetime.now(timezone.utc)
            reviewed=reviewed_decision(fast_registry.get(row['ticker']),row['ticker'],q,evaluated_at)
            plan=decision_plan({'ticker':row['ticker'],'quote':q,'decision':reviewed},evaluated_at)
            disposition=('NO_BUY_ABOVE_RESEARCH_CEILING' if px>row['research_ceiling'] else 'URGENT_INDEPENDENT_FORWARD_REVIEW') if fresh else 'EVIDENCE_BLOCKED_TIMESTAMPED_QUOTE'
            limit=None
            if fresh and reviewed.get('currency')==row['currency'] and plan['disposition'] in ('CONDITIONAL_ENTRY','NO_BUY_ABOVE_REVIEWED_LIMIT','BLOCKED_ASX_INITIAL_PARCEL'):
                disposition=plan['disposition']
                limit=plan['entry_limit']
            forward_priority.append({**row,'quote_at_utc':q.get('as_of_utc'),'quote_source':q.get('source_url'),
                'latest_price':px if fresh else None,'latest_scenario_return_pct':{k:round(100*(v/px-1),2) for k,v in s.items()} if fresh else None,
                'disposition':disposition,'reviewed_decision_plan':plan,
                'manual_entry_requirements':plan['blockers'] if limit else list(dict.fromkeys((reviewed.get('blockers') or [])+['INDEPENDENT_SCENARIO_AND_FINANCIAL_RISK_REVIEW','BROKER_SPREAD_FEES_FX_AND_REMAINING_CAPITAL'])),
                'entry_limit':limit,'buy_signal':False,'orders_enabled':False})
    # Review the leading forward cases against the actual issuer disclosures,
    # not merely the legacy analyst scenario. Keep the old model as context.
    from decision_completion_105 import reviewed_forward_case, global_model_candidates, assess_global_candidate
    primary_case_reviews=[]
    for ticker in ("SMCI","MU"):
        q={} if offline else market_quote(src,ticker,datetime.now(timezone.utc))
        case=reviewed_forward_case(ticker,q,now if offline else datetime.now(timezone.utc))
        if case:primary_case_reviews.append(case)
    # Independent route from expanded global models: use bounded fresh quotes
    # and preserve rotation so the same legacy names cannot occupy every slot.
    previous_global=prior.get("global_decision_rotation") or {}
    excluded={r.get("ticker") for r in chosen+intrinsic+forward_priority+specialist+primary_case_reviews}
    reviewed_case_ledger=dict(prior.get("global_reviewed_case_ledger") or {})
    global_leads,global_review_health=global_model_candidates(root,now,excluded,limit=100,previous=previous_global,reviewed_cases=reviewed_case_ledger,reviewed_entry_tickers=fast_registry)
    # Size provider work against elapsed time. Leave time for publication.
    # Compare up to three actionable entries; a first candidate is not a quota.
    global_decisions=[];refresh_batches=[]
    global_batch_started=datetime.now(timezone.utc)
    for i in range(0,len(global_leads),3):
        if sum(d.get("disposition")=="CONDITIONAL_ENTRY" for d in global_decisions)>=3:break
        batch=global_leads[i:i+3]
        if i and not offline:
            elapsed=(datetime.now(timezone.utc)-global_batch_started).total_seconds()
            if elapsed + elapsed*3/i > 300 or (datetime.now(timezone.utc)-now).total_seconds()>480:
                break
        global_focus=[dict(lead,financials={"cik":lead["source_url"].split("CIK")[-1].split(".")[0]}) for lead in batch]
        global_refresh,global_refresh_health=({},{"status":"OFFLINE","attempted":0,"refreshed":0}) if offline else refresh_priority_candidates(root,global_focus,datetime.now(timezone.utc))
        refresh_batches.append(global_refresh_health)
        for lead in batch:
            t=lead["ticker"];review=global_refresh.get(t) or {}
            q=review.get("quote") or ({} if offline else market_quote(src,t,datetime.now(timezone.utc)))
            at=now if offline else datetime.now(timezone.utc)
            d=assess_global_candidate(lead,q,at,fast_registry.get(t),refreshed=review)
            f=review.get("financials") or {};risk=f.get("financial_risk") or {}
            filing=review.get("priority_filing_evidence") or {}
            d["same_run_primary_evidence"]={"source_url":f.get("source_url"),"source_hash":f.get("source_document_sha256"),
                 "observed_at_utc":f.get("observed_at_utc"),"financial_source_attempt":review.get("financial_source_attempt"),
                 "reported_debt":risk.get("reported_debt_total"),"reported_net_debt":risk.get("reported_net_debt"),
                 "ttm_free_cash_flow":risk.get("ttm_free_cash_flow"),"financial_risk_missing":risk.get("missing",[]),
                 "filing_status":filing.get("status"),"filing_missing_inputs":filing.get("missing_inputs",[]),
                 "median_daily_dollar_volume":q.get("median_daily_dollar_volume")}
            if d["disposition"]=="EVIDENCE_BLOCKED":
                d["blockers"]=list(dict.fromkeys(d["blockers"]+
                    (["PRIMARY_FINANCIAL_REFRESH_NOT_COMPLETED"] if not f.get("source_document_sha256") else [])))
                d["next_action"]=d.get("next_action") or (d["blockers"][0] if d["blockers"] else "COMPLETE_PRIMARY_RISK_REVIEW")
            global_decisions.append(d)
            if d.get("reviewed_primary_case"):
                reviewed_case_ledger[t]=d["reviewed_primary_case"]
    global_review_health["same_run_primary_refresh"]={"status":"COMPLETED" if refresh_batches and all(b.get("status")=="COMPLETED" for b in refresh_batches) else "PARTIAL_OR_OFFLINE",
         "attempted":sum(b.get("attempted",0) for b in refresh_batches),"refreshed":sum(b.get("refreshed",0) for b in refresh_batches),
         "batches":refresh_batches}
    global_review_health.update(selected_for_live_review=len(global_decisions),candidate_pool=len(global_leads),
        batch_count=len(refresh_batches),same_run_alternatives_attempted=max(0,len(global_decisions)-3),
        actionable=sum(d.get("disposition")=="CONDITIONAL_ENTRY" for d in global_decisions),
        economically_resolved=sum(str(d.get("disposition","")).startswith("NO_BUY") for d in global_decisions),
        blocked=sum(d.get("disposition")=="EVIDENCE_BLOCKED" for d in global_decisions))
    rotation=dict(previous_global)
    for d in global_decisions:rotation[d["ticker"]]=d["checked_at_utc"]
    rotation=dict(sorted(rotation.items(),key=lambda x:x[1],reverse=True)[:250])
    for d,r in zip(chosen,[next((x for x in ranked if x["ticker"]==p["ticker"]),{}) for p in chosen]):
        d["strategy"]=pathway(r)
    for ticker,rule in RULES.items():
        q={} if offline else market_quote(src,ticker,now)
        from operational_health_105 import quote_reference
        priority_market_references[ticker]=quote_reference(ticker,q,rule,now if offline else datetime.now(timezone.utc))
        # Include newer individually timestamped session samples, never inferred lows.
        samples=[q]+[v for v in (q.get("session_samples") or {}).values() if isinstance(v,dict)]
        samples.sort(key=lambda x:stamp(x.get("as_of_utc")) or datetime.min.replace(tzinfo=timezone.utc))
        current=old.get(ticker,{})
        for sample in samples:
            current,status=observed_crossing(current,sample,rule,datetime.now(timezone.utc) if not offline else now)
            if status in ("CROSSED_INTO_REVIEW","FIRST_OBSERVATION_AT_LIMIT","CROSSED_ABOVE_LIMIT"):
                alerts.append({"ticker":ticker,"status":status,"quote_at_utc":current["quote_at_utc"],
                               "price":current["price"],"rule":list(rule),"orders_enabled":False})
        state[ticker]=current
    # Recover interval breaches even when sampled quotes have already recovered.
    # Aggregate daily lows establish a review breach, not its exact time or a fill.
    historical_breaches=dict(prior.get("historical_breaches",{}))
    for row in read(root/"reports/bridge/priority_quotes_001.json").get("rows",[]):
        ticker=row.get("ticker")
        if ticker not in RULES:continue
        limit,op,currency=RULES[ticker]
        bar=row.get("daily_bar_source") or {}
        low=bar.get("low_30d")
        if row.get("currency")!=currency or bar.get("low_basis")!="UNADJUSTED_DAILY_INTRADAY_LOW" or not positive(low):continue
        if not (low<limit if op=="<" else low<=limit):continue
        key=ticker+":"+str(limit)+":"+str(op)+":"+str(currency)
        previous=historical_breaches.get(key,{})
        if not previous or low<previous.get("lowest_observed",float("inf")):
            historical_breaches[key]={"ticker":ticker,"rule":list(RULES[ticker]),
                "lowest_observed":low,"window_end_date":bar.get("quote_date"),
                "first_recorded_at_utc":previous.get("first_recorded_at_utc",now.isoformat()),
                "last_updated_at_utc":now.isoformat(),"source_path":"reports/bridge/priority_quotes_001.json",
                "status":"HISTORICAL_INTERVAL_BREACH_REVIEW_REQUIRED",
                "exact_crossing_time":None,"execution_verified":False}
    from research_intelligence_105 import interval_events, calendars, kraken_chart
    interval_state=dict(prior.get("interval_state",{}))
    interval_alerts=[]; interval_errors={}; interval_sources={}
    if not offline:
        for ticker,currency in INTERVAL_MONITORS.items():
            urls=[f"https://{host}/v8/finance/chart/{ticker}?range=5d&interval=5m&includePrePost=true" for host in ("query1.finance.yahoo.com","query2.finance.yahoo.com")]
            if ticker=="BTC-USD":urls.insert(0,"https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=5")
            for url in urls:
                try:
                    payload=src.get(url).json()
                    if "api.kraken.com" in url:payload=kraken_chart(payload)
                    st,events=interval_events(payload,ticker,currency,datetime.now(timezone.utc),interval_state.get(ticker))
                    interval_state[ticker]=st
                    interval_sources[ticker]=url
                    interval_alerts.extend(dict(e,source_url=url) for e in events)
                    break
                except Exception as exc:
                    interval_errors.setdefault(ticker,[]).append({"source":url,"error":type(exc).__name__})
    # Deduplicate on observed instrument, event type, threshold and bar time, not
    # provider URL or polling time. Preserve the original evidence and timestamp.
    prior_intervals=prior.get("interval_event_history",prior.get("new_interval_events",[]))
    interval_history,interval_alerts=merge_interval_history(prior_intervals,interval_alerts)
    # Candidate cohort is a subset; the separately published calendars preserve all events.
    all_reviewed=rows(research/"catalysts_90d.json","events")
    catalyst_calendars=calendars(candidates+all_reviewed,now)
    journal=rows(research/"decision_journal_103.json","candidates")
    observed=replay(journal,now)
    screen=[]
    for p in sorted((root/"reports/global").glob("screen.[0-9][0-9][0-9].json")):
        for r in read(p).get("rows",[]):
            from research_integrity import checked_move
            q=r.get("quote") or {}; m=checked_move(q.get("change_from_range_start_pct"))
            if (r.get("security_type")=="EQUITY" and isinstance(m,(int,float)) and math.isfinite(m)
                and m<=-10 and stamp(q.get("as_of_utc")) and timedelta(0)<=now-stamp(q["as_of_utc"])<=timedelta(hours=24)):
                screen.append({"ticker":r.get("ticker"),"provider_range_change_pct":m,"quote_at_utc":q["as_of_utc"],
                               "source_url":q.get("source_url"),"status":"LOSER_REPLAY_EVIDENCE_REQUIRED","actual_return":None})
    screen.sort(key=lambda x:x["provider_range_change_pct"])
    audits=read(research/"missed_opportunity_audits.json").get("audits",[])
    covered={r.get("ticker") for r in audits}
    audit_summary=[{"ticker":r.get("ticker"),"status":r.get("status"),
                    "missed_executable_buy_verified":r.get("missed_executable_buy_verified",False)} for r in audits]
    for ticker in ("SMMT","SKS.AX","HPE","NVDA","DUG.AX"):
        if ticker not in covered:
            audit_summary.append({"ticker":ticker,"status":"POINT_IN_TIME_EVENT_AND_EXECUTION_EVIDENCE_REQUIRED",
                                  "missed_executable_buy_verified":False})
    historical=priority_history(root) if not offline else {}
    for a in audit_summary:
        if a["ticker"] in historical:
            records=historical[a["ticker"]]
            a["archived_quote_count"]=len(records)
            a["archived_threshold_hits"]=[x for x in records if x["threshold_met_by_reported_price"]][:10]
            a["latest_archived_quote"]=records[0] if records else None
    coverage=read(root/"reports/global/coverage.json")
    bridge=read(root/"reports/bridge/coverage.json")
    n=coverage.get("screened_count"); retrieved=coverage.get("price_retrieved"); fresh=coverage.get("fresh_24h_count")
    # Separate current headline decisions from supplemental case reviews.
    prior_decisions={p.get("ticker"):p for p in prior.get("priority_decisions",[])}
    changed=[]; repeated=[]
    for item in chosen:
        old_item=prior_decisions.get(item["ticker"],{})
        state_now=(item.get("decision"),sorted(item.get("blockers") or []))
        state_old=(old_item.get("decision"),sorted(old_item.get("blockers") or []))
        (repeated if state_now==state_old else changed).append(item["ticker"])
    decision_health={"headline_attempted":len(chosen),
        "headline_blocked":sum(x["decision"] in ("NO_ENTRY_EVIDENCE_BLOCKED","BLOCKED_ASX_INITIAL_PARCEL") for x in chosen),
        "headline_economic_rejections":sum(str(x["decision"]).startswith("NO_BUY") for x in chosen),
        "headline_conditional_entries":sum(x["decision"]=="CONDITIONAL_ENTRY_MANUAL_CONFIRMATION" for x in chosen),
        "changed_headline_dispositions_or_blockers":changed,"unchanged_headline_dispositions_or_blockers":repeated,
        "source_coverage_publication_advanced":coverage.get("published_at_utc")!= (prior.get("coverage") or {}).get("as_of_utc"),
        "note":"Supplemental case assessments are separate; unchanged blockers are not new failures or new opportunities."}
    result={"schema_version":"10.4.1","published_at_utc":now.isoformat(),"orders_enabled":False,"orders_generated":0,
        "decision_health_delta":decision_health,"prior_state_recovery_errors":prior.get("prior_state_recovery_errors",[]),
        "valuation_completion_required":False,"priority_evidence_refresh":refresh_health,"decision_completion_summary":{"primary_case_attempted":len(primary_case_reviews),"global_attempted":len(global_decisions),"scoped_economic_rejections":sum(str(x.get("status","")).startswith("NO_BUY") for x in primary_case_reviews)+sum(str(x.get("disposition","")).startswith("NO_BUY") for x in global_decisions),"conditional_entries":sum(x.get("disposition")=="CONDITIONAL_ENTRY" for x in global_decisions),"blocked":sum(x.get("status")=="EVIDENCE_BLOCKED" for x in primary_case_reviews)+sum(x.get("disposition")=="EVIDENCE_BLOCKED" for x in global_decisions)},
        "budget_aud":1000,"brokers":["Webull","Kraken"],"priority_decisions":chosen,"parcel_incompatible_research":parcel_research,"priority_rotation_ledger":ledger,"intrinsic_priority_decisions":intrinsic,"forward_priority_decisions":forward_priority,"specialist_priority_decisions":specialist,"primary_forward_case_reviews":primary_case_reviews,"global_model_priority_decisions":global_decisions,"global_decision_rotation":rotation,"global_reviewed_case_ledger":reviewed_case_ledger,"global_decision_review_health":global_review_health,
        "btc_recovery_decision":btc,"btc_recovery_history":btc_history,"btc_recovery_seen_ids":seen_recovery_ids,
        "threshold_state":state,"new_threshold_events":alerts,
        "historical_breaches":historical_breaches,
        "interval_state":interval_state,"new_interval_events":interval_alerts[-100:],
        "interval_errors":interval_errors,"interval_sources":interval_sources,"catalyst_calendars":catalyst_calendars,
        "interval_event_history":interval_history,
        "interval_health":{t:interval_source_health(t,interval_state,interval_sources,interval_errors,decision_now if offline else datetime.now(timezone.utc),offline) for t in INTERVAL_MONITORS},
        "threshold_event_history":(prior.get("threshold_event_history",[])+alerts)[-200:],
        "accountability":{"candidates_reviewed":len(candidates),"priority_decisions":len(chosen),
            "blocked":sum(x["decision_plan"]["disposition"]=="EVIDENCE_BLOCKED" for x in chosen),
            "legacy_execution_blocked":sum(x["decision"]=="NO_ENTRY_EVIDENCE_BLOCKED" for x in chosen),
            "overdue":sum(x["overdue"] for x in chosen),
            "manual_validated_review":sum(x["decision"]=="MANUAL_VALIDATED_ENTRY_REVIEW" for x in chosen),
            "financial_dispositions":{k:sum(x["decision_plan"]["disposition"]==k for x in chosen) for k in ("EVIDENCE_BLOCKED","CONDITIONAL_ENTRY","NO_BUY_ABOVE_REVIEWED_LIMIT","NO_BUY_ON_EXISTING_COMMERCIAL_SCENARIO","BLOCKED_ASX_INITIAL_PARCEL")},
            "reviewed_financial_limits":sum(positive(x.get("financial_entry_limit")) for x in chosen),
            "conditional_manual_entries":sum(x["decision_plan"]["disposition"]=="CONDITIONAL_ENTRY" for x in chosen),
            "intrinsic_reviewed":len(intrinsic),"intrinsic_financial_dispositions":{k:sum(x["disposition"]==k for x in intrinsic) for k in ("EVIDENCE_BLOCKED","CONDITIONAL_ENTRY","NO_BUY_ABOVE_REVIEWED_LIMIT","BLOCKED_ASX_INITIAL_PARCEL")},
            "journal_observations":len(journal),"observed_comparisons":len(observed),
            "negative_comparisons":sum(x["observed_change_pct"]<0 for x in observed),
            "actual_returns":None,"execution_verified_count":0},
        "coverage":{"as_of_utc":coverage.get("published_at_utc"),"screened":n,
            "retrieved":retrieved,"fresh_24h":fresh,"target_pct":TARGET,
            "retrieval_pct":coverage.get("price_retrieval_pct"),"freshness_pct":coverage.get("fresh_24h_pct"),"session_freshness":coverage.get("session_freshness"),
            "historical_supported":bridge.get("historical_supported"),"forward_supported":bridge.get("forward_supported"),
            "valuation_coverage_as_of_utc":bridge.get("published_at_utc"),
            "analyst_forward_scenarios":bridge.get("analyst_forward_scenarios"),"forward_research_total":bridge.get("forward_research_total"),"credible_forward_count":bridge.get("credible_forward_count"),
            "retrieval_gap_to_target":max(0,math.ceil(n*.99)-retrieved) if n and retrieved is not None else None,
            "freshness_gap_to_target":max(0,math.ceil(n*.99)-fresh) if n and fresh is not None else None},
        "audit_summary":audit_summary,"observed_replay":observed[:10]+[r for r in observed[-10:] if r not in observed[:10]],
        "loser_research_queue":screen[:10],
        "limitations":["Threshold crossings are between observed timestamped samples, not verified executable fills.",
                       "Coverage uses the published dynamic full-universe report, not a fresh retrieval at execution report time.",
                       "Primary financial evidence and broker execution blockers remain explicit; no automatic trade."]}
    from operational_health_105 import input_vintage,recovery_accountability
    finished=now if offline else datetime.now(timezone.utc)
    result["run_started_at_utc"]=now.isoformat()
    result["published_at_utc"]=finished.isoformat()
    result["input_vintages"]={
        "global":input_vintage(coverage,finished,5400),
        "bridge":input_vintage(read(root/"reports/bridge/manifest.json"),finished,14400),
        "opportunities":input_vintage(read(research/"manifest.json"),finished,14400)}
    # Keep compact diagnostics separately indexed with actual bytes and provenance.
    old_account=read(out/"operational_diagnostics_105.json").get("recovery_accountability",[])
    recovery=recovery_accountability(old_account,btc,finished)
    diagnostics={"published_at_utc":finished.isoformat(),"orders_enabled":False,"orders_generated":0,
        "priority_market_references":priority_market_references,
        "input_vintages":result["input_vintages"],"recovery_accountability":recovery,
        "recovery_delivery_status":"UNVERIFIED_NO_NOTIFICATION_RECEIPTS",
        "alert_receipt_protocol":{"status":"TASK_RESULT_RECONCILIATION_REQUIRED","provider_seen_ids_are_not_delivery":True,"result_marker":"ALERT_EVENT_ID:","actual_user_read_receipt_available":False},
        "btc_book":{"bid_aud":btc.get("bid_aud"),"ask_aud":btc.get("ask_aud"),"spread_pct":btc.get("spread_pct"),
                    "retrieved_at_utc":btc.get("book_retrieved_at_utc"),"execution_verified":False},
        "broker_execution_access":{"webull":"AUTHENTICATED_MARKET_DATA_NOT_CONFIGURED_MANUAL_BROKER_CHECK",
            "kraken":"PUBLIC_BID_ASK_NOT_ACCOUNT_ORDER_PREVIEW","orders_enabled":False,
            "webull_documentation":"https://developer.webull.com.au/apis/docs/market-data-api/getting-started/",
            "manual_confirmation_required":["ACTUAL_BID_ASK_OR_LIMIT_ORDER_PREVIEW","FEES_FX_MINIMUM_AND_CAPITAL","NO_ASSUMED_FILL"]},
        "source_health":read(research/"primary_catalyst_screens_103.json").get("source_health",{}),
        "asx_coverage":read(research/"asx_discovery_101.json").get("coverage",{}),
        "audit_summary":audit_summary}
    import hashlib
    diag=json.dumps(diagnostics,allow_nan=False,separators=(",",":")).encode()
    if len(diag)>=100000:raise ValueError("Operational diagnostics exceed bounded size")
    dp=out/"operational_diagnostics_105.json";dt=dp.with_suffix(".tmp");dt.write_bytes(diag);dt.replace(dp)
    result["operational_diagnostics"]={"path":"reports/execution_104/operational_diagnostics_105.json",
        "bytes":len(diag),"sha256":hashlib.sha256(diag).hexdigest(),
        "pending_delivery_verification_count":sum(r["alert_delivery_status"]=="UNVERIFIED" for r in recovery)}
    raw=compact_execution_report(out,result)
    path=out/"execution_intelligence_104.json";tmp=path.with_suffix(".tmp")
    tmp.write_bytes(raw);tmp.replace(path)
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--offline",action="store_true");args=p.parse_args()
    result=run(offline=args.offline)
    if not args.offline:
        from championship_110 import publish
        publish(ROOT/"reports",result,datetime.now(timezone.utc))
    print(json.dumps(result["accountability"]))
