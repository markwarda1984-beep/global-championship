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
    bars=sorted({row[0]:row for row in bars}.values())
    if not bars:
        raise ValueError("NO_VALID_COMPLETED_INTERVAL_BARS")
    states=dict(prior.get("states",{}))
    closes={dt:c for dt,l,h,c in bars}
    move_active=bool(prior.get("hour_move_active",False))
    for dt,l,h,c in bars:
        if cursor and dt<=cursor:continue
        for limit,op,_ in rules:
            key=str(limit)
            hit=l<limit if op=="<" else l<=limit
            close_hit=c<limit if op=="<" else c<=limit
            if hit and not states.get(key,False):
                events.append({"ticker":ticker,"limit":limit,"bar_start_utc":dt.isoformat(),"low":l,"close":c,
                    "recovered_by_close":not close_hit,"status":"INTERVAL_REVIEW_BREACH","execution_verified":False})
            if states.get(key,False) and not close_hit:
                events.append({"ticker":ticker,"limit":limit,"bar_start_utc":dt.isoformat(),"low":l,"close":c,
                    "status":"INTERVAL_RECOVERY_REVIEW","execution_verified":False})
            states[key]=close_hit
        if ticker=="BTC-USD":
            earlier=closes.get(dt-timedelta(hours=1))
            if earlier:
                change=100*(c/earlier-1)
                active=abs(change)>=3
                if active and not move_active:
                    events.append({"ticker":ticker,"bar_start_utc":dt.isoformat(),"change_pct":change,"status":"HOURLY_MOVE_REVIEW","execution_verified":False})
                move_active=active
        cursor=dt
    return {"cursor":cursor.isoformat() if cursor else None,"states":states,"hour_move_active":move_active,"completed_bars":len(bars),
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

def financial_acceleration(fin):
    """Compare like-duration source-dated periods only; no annual/quarter mixing."""
    q=fin.get("latest_quarter") or {}
    p=fin.get("prior_year_quarter") or {}
    out={}
    for key in ("revenue","net_income","eps_diluted","operating_cash_flow"):
        a=q.get(key) or {}; b=p.get(key) or {}
        if not a.get("filed") or not b.get("filed") or a.get("currency")!=b.get("currency"):continue
        try:
            ae=datetime.fromisoformat(a["period_end"]); be=datetime.fromisoformat(b["period_end"])
            ad=(ae-datetime.fromisoformat(a["period_start"])).days
            bd=(be-datetime.fromisoformat(b["period_start"])).days
        except (KeyError,ValueError,TypeError):continue
        if not (75<=ad<=105 and 75<=bd<=105 and 350<=(ae-be).days<=380):continue
        av=a.get("value");bv=b.get("value")
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (av,bv)):continue
        out[key]={"current":av,"prior":bv,"change":av-bv,"growth_pct":100*(av/bv-1) if bv>0 else None,
                  "current_filed":a["filed"],"prior_filed":b["filed"]}
    return {"observations":out,"status":"COMPARABLE_PERIODS" if out else "PRIOR_COMPARABLE_QUARTER_REQUIRED"}
