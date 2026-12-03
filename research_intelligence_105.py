"""Additive 10.5 evidence diagnostics and interval monitoring; never places orders."""
from datetime import datetime, timezone, timedelta
import math
from execution_intelligence_104 import stamp, positive, RULES

def interval_events(payload,ticker,currency,now,prior=None):
    """Completed five-minute bars only; low is not an executable price."""
    prior=prior or {}
    result=(payload.get("chart",{}).get("result") or [{}])[0]
    meta=result.get("meta") or {}
    if meta.get("symbol","").upper()!=ticker.upper() or meta.get("currency")!=currency:
        raise ValueError("instrument mismatch")
    q=(result.get("indicators",{}).get("quote") or [{}])[0]
    rules=[RULES[ticker]] if ticker in RULES else [(55000,"<","USD"),(53000,"<","USD"),(50000,"<","USD")] if ticker=="BTC-USD" else []
    cursor=stamp(prior.get("cursor")); events=[]; bars=[]
    for t,l,h,c in zip(result.get("timestamp",[]),q.get("low",[]),q.get("high",[]),q.get("close",[])):
        if not all(positive(x) for x in (t,l,h,c)) or not l<=c<=h:continue
        dt=datetime.fromtimestamp(t,timezone.utc)
        if dt+timedelta(minutes=5)>now or dt<now-timedelta(days=5):continue
        bars.append((dt,l,h,c))
    bars.sort()
    states=dict(prior.get("states",{}))
    for dt,l,h,c in bars:
        if cursor and dt<=cursor:continue
        for limit,op,_ in rules:
            key=str(limit)
            hit=l<limit if op=="<" else l<=limit
            close_hit=c<limit if op=="<" else c<=limit
            if hit and not states.get(key,False):
                events.append({"ticker":ticker,"limit":limit,"bar_start_utc":dt.isoformat(),"low":l,"close":c,
                    "recovered_by_close":not close_hit,"status":"INTERVAL_REVIEW_BREACH","execution_verified":False})
            states[key]=close_hit
        cursor=dt
    return {"cursor":cursor.isoformat() if cursor else None,"states":states,"completed_bars":len(bars),
            "last_close":bars[-1][3] if bars else None},events

def calendars(rows,now):
    out={str(n):[] for n in (7,14,30,90)}
    seen=set()
    for row in rows:
        c=row.get("catalyst") or row
        if c.get("validation_status")!="REVIEWED_PRIMARY_EVENT" or not c.get("source_url"):continue
        try: date=datetime.strptime(c["event_date"],"%Y-%m-%d").date()
        except (KeyError,ValueError,TypeError):continue
        key=(row.get("ticker") or c.get("ticker"),c.get("event_id") or c["event_date"])
        if key in seen:continue
        seen.add(key)
        days=(date-now.date()).days
        for n in (7,14,30,90):
            if 0<=days<=n:out[str(n)].append({"ticker":key[0],"days":days,"event":c})
    for values in out.values():values.sort(key=lambda x:x["days"])
    return out

def binary_break_even(entry,bear,bull,cost=0):
    if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (entry,bear,bull,cost)) or not 0<=bear<entry<bull or cost<0:
        return None
    p=(entry+cost-bear)/(bull-bear)
    return p if 0<=p<=1 else None
