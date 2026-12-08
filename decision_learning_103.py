"""Point-in-time research journal and learning metrics.
Records actual observations; does not pretend indicative prices were executable fills.
"""
from collections import Counter
from datetime import date,datetime,timedelta,timezone
from statistics import median
from catalyst_pipeline_100 import stamp
from championship_90 import number

def snapshot(row,now):
    q=row.get("quote") or {};d=row.get("decision") or {};c=row.get("catalyst") or {}
    return {"ticker":row.get("ticker"),"observed_at_utc":now.isoformat(),
            "first_detected_at_utc":row.get("first_detected_at_utc"),"quote_at_utc":q.get("as_of_utc"),
            "price":q.get("price"),"currency":q.get("currency"),"quote_source_url":q.get("source_url"),
            "event_id":c.get("event_id"),"event_date":c.get("event_date"),
            "event_status":c.get("validation_status"),"source_url":row.get("source_url"),
            "decision":d.get("classification"),"financial_disposition":(row.get("decision_plan") or {}).get("disposition"),"conditional_limit":d.get("conditional_research_limit"),
            "validated_entry_limit":d.get("validated_entry_limit"),"blockers":d.get("blockers",[]),
            "execution_verified":False,"actual_fill":None,"orders_enabled":False}

def append_journal(previous,current,now):
    cutoff=now-timedelta(days=90)
    seen={}
    for r in previous+[snapshot(x,now) for x in current]:
        observed=stamp(r.get("observed_at_utc"))
        if observed and cutoff<=observed<=now and r.get("ticker"):
            seen[(r["ticker"],r["observed_at_utc"])]=r
    return sorted(seen.values(),key=lambda x:(x["observed_at_utc"],x["ticker"]))

def learning_metrics(journal,now):
    """Pre-event capture is measured only for recorded dated reviewed events.
    Quote comparisons start after detection; no retrospective entry prices.
    """
    events={};groups={};states=Counter()
    for row in journal:
        observed=stamp(row.get("observed_at_utc"))
        if not observed or observed>now:continue
        states[row.get("decision") or "MISSING_DECISION"]+=1
        groups.setdefault(row["ticker"],[]).append(row)
        if row.get("event_id") and row.get("event_status")=="REVIEWED_PRIMARY_EVENT":
            try:day=date.fromisoformat(row["event_date"])
            except (ValueError,TypeError,KeyError):continue
            key=row["event_id"]
            if key not in events or observed<events[key][0]:events[key]=(observed,day)
    lead_days=[(day-obs.date()).days for obs,day in events.values() if obs.date()<day]
    changes=[];eligible=0;candidate_count=0
    for ticker,rows in groups.items():
        rows.sort(key=lambda r:r["observed_at_utc"])
        first_observation=stamp(rows[0]["observed_at_utc"])
        # The earlier recorded detection timestamp may legitimately precede the first journal write.
        detected=stamp(rows[0].get("first_detected_at_utc"))
        first=detected if detected and detected<=first_observation else first_observation
        valid=[];last_quote=None
        for row in rows:
            ts=stamp(row.get("quote_at_utc"));obs=stamp(row["observed_at_utc"]);px=number(row.get("price"))
            # A pre-detection last close is not an attainable post-detection entry.
            if not(ts and obs and first<=ts<=obs and px and px>0 and row.get("currency")):continue
            if last_quote and ts<=last_quote:continue
            last_quote=ts;valid.append(row)
        if len(valid)>=2 and valid[0]["currency"]==valid[-1]["currency"]:
            a,b=valid[0],valid[-1]
            pct=100*(b["price"]/a["price"]-1)
            changes.append({"ticker":ticker,"first_post_detection_price":a["price"],
                "first_quote_at_utc":a["quote_at_utc"],"later_price":b["price"],"later_quote_at_utc":b["quote_at_utc"],
                "currency":a["currency"],"price_change_pct":round(pct,3),
                "split_dividend_adjustment":"NOT_VERIFIED","not_a_trade_return":True})
        # Validated entry and executable evidence must exist in the recorded decision.
        for row in rows:
            if row.get("conditional_limit") is not None:candidate_count+=1
            if row.get("validated_entry_limit") is not None and row.get("execution_verified") is True:eligible+=1
    return {"journal_rows":len(journal),"unique_tickers":len(groups),"decision_counts":dict(states),
            "recorded_reviewed_dated_events":len(events),"events_observed_before_event_day":len(lead_days),
            "pre_event_capture_rate_for_recorded_events_pct":round(100*len(lead_days)/len(events),2) if events else None,
            "median_detection_lead_calendar_days":median(lead_days) if lead_days else None,
            "conditional_record_count":candidate_count,"eligible_executable_backtest_records":eligible,
            "post_detection_price_comparison_count":len(changes),
            "positive_price_changes":sum(x["price_change_pct"]>0 for x in changes),
            "negative_price_changes":sum(x["price_change_pct"]<0 for x in changes),
            "actual_investment_returns":None,"backtest_status":"INSUFFICIENT_EXECUTABLE_POINT_IN_TIME_RECORDS" if not eligible else "EXECUTABLE_RECORDS_REQUIRE_COST_AND_FILL_SIMULATION",
            "limitations":["Denominator is recorded dated events, not all market events.",
                "Price comparisons are unadjusted observations, not historical simulated profits.",
                "No historical quotes before detection, no invented probabilities or fills.",
                "Full walk-forward performance, false-positive rates and realised after-cost returns require verified trade rules, split/dividend data and longer contemporaneous history."]},changes

def archive_nonmaterial(previous,rows,now):
    """Keep archived records separate; never expire a material or dated catalyst silently."""
    archived={r.get("lead_id"):r for r in previous if r.get("lead_id")}
    active=[]
    for row in rows:
        first=stamp(row.get("published_at_utc")) or stamp(row.get("first_detected_at_utc"))
        c=row.get("catalyst") or {}
        if (row.get("lead_id") and not c and row.get("research_priority")=="STANDARD_RESEARCH"
                and first and now-first>timedelta(days=30)
                and row.get("carried_forward") and not row.get("primary_content_screen")):
            archived[row["lead_id"]]=dict(row,lifecycle="ARCHIVED_STALE_UNREVIEWED_POINTER",
                                         archive_reason="No dated material catalyst; not a rejection of investment merit",
                                         archived_at_utc=now.isoformat())
        else:active.append(row)
    return active,list(archived.values())
