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


def finite_number(v):
    return isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v)

def ttm_bridge(metrics,now):
    """Annual + current YTD - comparable prior YTD; matching currency and periods.
    Derived observations, not guidance or supported forward fair values."""
    from datetime import date
    def records(key):
        out=[]
        for x in metrics.get(key,[]):
            try:
                start=date.fromisoformat(x["period_start"]);end=date.fromisoformat(x["period_end"]);filed=date.fromisoformat(x["filed"])
                if start<end<=filed<=now.date() and x.get("accession") and finite_number(x.get("value")):
                    out.append((start,end,filed,x))
            except (KeyError,ValueError,TypeError):continue
        return out
    result={}
    for key in ("revenue","net_income","operating_cash_flow","capex","stock_based_compensation"):
        obs=records(key)
        annual=sorted([x for x in obs if x[3].get("period_type")=="ANNUAL"],key=lambda x:(x[1],x[2]),reverse=True)
        if not annual:continue
        a=annual[0]; currency=a[3].get("currency")
        if not currency or (now.date()-a[1]).days>550:continue
        current=sorted([x for x in obs if x[0]==a[1]+timedelta(days=1) and x[1]>a[1] and
                        x[3].get("period_type") in ("QUARTER","HALF_YEAR_OR_YTD","NINE_MONTH_YTD") and
                        x[3].get("currency")==currency and x[3].get("concept")==a[3].get("concept")],key=lambda x:(x[1],x[2]),reverse=True)
        for b in current:
            prior=[x for x in obs if x[0]==a[0] and 350<=(b[1]-x[1]).days<=380 and
                   abs((b[1]-b[0]).days-(x[1]-x[0]).days)<=7 and x[3].get("currency")==currency and
                   x[3].get("concept")==a[3].get("concept") and x[3].get("period_type")==b[3].get("period_type")]
            if not prior:continue
            c=max(prior,key=lambda x:x[2])
            val=a[3]["value"]+b[3]["value"]-c[3]["value"]
            if not finite_number(val):continue
            result[key]={"value":val,"currency":currency,"period_end":str(b[1]),
                         "inputs":[{k:x[3].get(k) for k in ("value","period_start","period_end","filed","accession","concept","source_url")} for x in (a,b,c)]}
            break
    return result

def financial_risk(fin):
    """Comparable TTM cash conversion and cash-only runway sensitivities.
    Unreported debt, funding commitments and options remain unknown."""
    t=fin.get("ttm") or {};b=fin.get("balance") or {};a=fin.get("annual") or {}
    def compatible(x,y):
        return bool(x and y and x.get("period_end")==y.get("period_end") and x.get("currency") and x.get("currency")==y.get("currency") and finite_number(x.get("value")) and finite_number(y.get("value")))
    out={"ttm_free_cash_flow":None,"cash_only_burn_months":None,"reported_net_debt":None,
         "issued_vs_annual_weighted_share_change_pct":None,"missing":[]}
    ocf=t.get("operating_cash_flow"); capex=t.get("capex")
    if compatible(ocf,capex) and capex["value"]>=0:
        fcf=ocf["value"]-capex["value"];out["ttm_free_cash_flow"]=fcf;out["currency"]=ocf["currency"]
        cash=b.get("cash")
        if fcf<0 and compatible(ocf,cash) and cash["value"]>=0:
            out["cash_only_burn_months"]=round(12*cash["value"]/-fcf,2)
    else:out["missing"].append("MATCHED_TTM_CFO_AND_CAPEX")
    cash=b.get("cash"); debt=b.get("debt_total")
    if not debt:
        dc=b.get("debt_current");dl=b.get("debt_noncurrent")
        if compatible(dc,dl) and min(dc["value"],dl["value"])>=0:
            debt=dict(dc,value=dc["value"]+dl["value"],concept="MATCHED_CURRENT_AND_NONCURRENT_DEBT_COMPONENTS")
    # LongTermDebt is total long-term debt including current maturities, not
    # proof of total borrowing; separate short-term debt may still exist.
    if compatible(cash,debt) and min(cash["value"],debt["value"])>=0:
        out["reported_debt_total"]=debt["value"]
        out["reported_debt_basis"]=debt.get("concept") or "MATCHED_CURRENT_AND_NONCURRENT_DEBT_COMPONENTS"
        out["reported_net_debt"]=debt["value"]-cash["value"]
        out["net_debt_basis"]="REPORTED_DEBT_LESS_CASH_ONLY_NOT_ALL_OBLIGATIONS"
    else:out["missing"].append("SAME_PERIOD_EXPLICIT_DEBT_AND_CASH")
    investments=b.get("short_term_investments")
    # Only explicitly named investments distinct from cash; broad IFRS financial assets
    # may include receivables and must not be treated as readily available funds.
    if compatible(cash,investments) and min(cash["value"],investments["value"])>=0 and investments.get("concept") in ("ShortTermInvestments","AvailableForSaleSecuritiesCurrent","MarketableSecuritiesCurrent"):
        out["reported_cash_plus_short_term_investments"]=cash["value"]+investments["value"]
        out["liquid_asset_basis"]={"period_end":cash["period_end"],"currency":cash["currency"],"cash_concept":cash.get("concept"),"investments_concept":investments.get("concept")}
    if compatible(ocf,cash) and ocf["value"]<0 and cash["value"]>=0:
        out["cash_only_operating_burn_months"]=round(12*cash["value"]/-ocf["value"],2)
        if "reported_cash_plus_short_term_investments" in out:
            out["liquid_assets_operating_burn_months"]=round(12*out["reported_cash_plus_short_term_investments"]/-ocf["value"],2)
    if out.get("ttm_free_cash_flow") is not None and out["ttm_free_cash_flow"]<0 and "reported_cash_plus_short_term_investments" in out and compatible(ocf,cash):
        out["liquid_assets_fcf_burn_months"]=round(12*out["reported_cash_plus_short_term_investments"]/-out["ttm_free_cash_flow"],2)
    liabilities=b.get("liabilities")
    if compatible(cash,liabilities) and min(cash["value"],liabilities["value"])>=0:
        out["reported_total_liabilities"]=liabilities["value"]
    issued=b.get("issued_shares") or {};weighted=a.get("diluted_weighted_shares") or {}
    if positive(issued.get("value")) and positive(weighted.get("value")):
        out["issued_vs_annual_weighted_share_change_pct"]=round(100*(issued["value"]/weighted["value"]-1),2)
    out["missing"].extend(["FULLY_DILUTED_CAP_TABLE_AND_FINANCING_COMMITMENTS","CURRENT_CATALYST_ECONOMICS"])
    return out

def reconcile_reviewed_balance(fin,record,now):
    """Dated human-reviewed filing rows, never an inferred zero or a forecast.
    Match independent XBRL cash and liability anchors before replacing known bad tags."""
    if not fin or not record:return fin
    from urllib.parse import urlparse
    import copy
    b=fin.get("balance") or {};cash=b.get("cash") or {};liab=b.get("liabilities") or {}
    try:
        end=datetime.fromisoformat(record["period_end"]).date()
        filed=datetime.fromisoformat(record["filed"]).date()
        if not end<=filed<=now.date() or (now.date()-end).days>180:return fin
        p=urlparse(record["source_url"])
        if p.scheme!="https" or p.hostname!="www.sec.gov" or not p.path.startswith(f"/Archives/edgar/data/{int(fin['cik'])}/{record['accession'].replace('-','')}/"):return fin
        if int(fin["cik"])!=int(record["cik"]) or record["currency"]!="USD":return fin
        for anchor,key in ((cash,"cash"),(liab,"total_liabilities")):
            if anchor.get("period_end")!=record["period_end"] or anchor.get("currency")!="USD" or anchor.get("value")!=record[key] or anchor.get("accession")!=record["accession"]:return fin
        if not all(finite_number(record.get(k)) and record[k]>=0 for k in ("cash","short_term_investments","long_term_investments","total_liabilities")):return fin
    except (KeyError,ValueError,TypeError):return fin
    result=copy.deepcopy(fin);b=result["balance"]
    def fact(key,concept):
        return {"value":record[key],"concept":concept,"currency":"USD","period_end":record["period_end"],
                "filed":record["filed"],"accession":record["accession"],"source_url":record["source_url"],
                "source_type":"REVIEWED_FILED_BALANCE_SHEET"}
    b["short_term_investments"]=fact("short_term_investments","MarketableSecuritiesCurrent")
    b["long_term_investments"]=fact("long_term_investments","MarketableSecuritiesNoncurrent")
    if all(finite_number(record.get(k)) and record[k]>=0 for k in ("debt_current","debt_noncurrent","debt_principal")):
        carrying=record["debt_current"]+record["debt_noncurrent"]
        if carrying<=record["total_liabilities"] and carrying<=record["debt_principal"]:
            b["debt_current"]=fact("debt_current","ReviewedTermLoanCurrent")
            b["debt_noncurrent"]=fact("debt_noncurrent","ReviewedTermLoanNoncurrent")
            b["debt_total"]=dict(b["debt_current"],value=carrying,concept="REVIEWED_TERM_LOAN_CARRYING_VALUE")
            b["debt_principal"]=fact("debt_principal","ReviewedTermLoanPrincipal")
    risk=financial_risk(result)
    risk["reported_cash_and_investments_including_long_term"]=record["cash"]+record["short_term_investments"]+record["long_term_investments"]
    risk["reviewed_balance_source"]=record["source_url"]
    if b.get("debt_principal"):
        risk["reported_term_loan_principal"]=b["debt_principal"]["value"]
        risk["conditional_future_debt_tranches"]=record.get("conditional_future_debt_tranches")
        risk["principal_less_cash_and_current_investments"]=b["debt_principal"]["value"]-record["cash"]-record["short_term_investments"]
    # Filing-dated potential-share stress, not a fully diluted current cap table.
    keys=("period_end_issued_shares","options_outstanding","restricted_stock_units_outstanding","prefunded_warrants_outstanding")
    if all(finite_number(record.get(k)) and record[k]>=0 for k in keys) and record["period_end_issued_shares"]>0:
        gross=sum(record[k] for k in keys)
        risk["filed_share_stress"]={"period_end":record["period_end"],"issued":record[keys[0]],
            "options":record[keys[1]],"restricted_stock_units":record[keys[2]],"prefunded_warrants":record[keys[3]],
            "gross_share_count_if_all_outstanding_awards_convert":gross,
            "potential_share_increase_pct":round(100*(gross/record[keys[0]]-1),2),
            "ungranted_reserved_shares":record.get("ungranted_reserved_shares"),
            "remaining_atm_capacity_usd":record.get("remaining_atm_capacity"),
            "limitations":"Gross share stress, no option proceeds, forfeitures or post-period changes assumed; not current fully diluted shares."}
        if b.get("debt_principal"):
            risk["cash_and_current_investments_less_principal_per_gross_stress_share"]=round((record["cash"]+record["short_term_investments"]-record["debt_principal"])/gross,4)
    elif positive(record.get("quarter_antidilutive_securities")):
        risk["quarter_antidilutive_securities_excluded_from_eps"]=record["quarter_antidilutive_securities"]
    elif positive(record.get("quarter_weighted_diluted_shares")):
        risk["quarter_weighted_diluted_shares"]=record["quarter_weighted_diluted_shares"]
        risk["quarter_weighted_basic_shares"]=record.get("quarter_weighted_basic_shares")
    # Aggregate filed awards are preferable to the smaller anti-dilutive EPS
    # exclusion. This is filing-date share stress, not current fully diluted shares.
    issued=record.get("period_end_issued_shares")
    awards=record.get("aggregate_outstanding_equity_awards")
    if positive(issued) and finite_number(awards) and awards>=0:
        risk["filed_share_stress"]={"period_end":record["period_end"],"issued":issued,
            "aggregate_outstanding_equity_awards":awards,
            "gross_share_count_if_all_outstanding_awards_convert":issued+awards,
            "potential_share_increase_pct":round(100*awards/issued,2),
            "limitations":"Reported aggregate awards only; post-period issuance, other securities and funding remain subject to review."}
    lease_keys=("finance_lease_current","finance_lease_noncurrent","operating_lease_current","operating_lease_noncurrent")
    if all(finite_number(record.get(k)) and record[k]>=0 for k in lease_keys):
        total=sum(record[k] for k in lease_keys)
        if total<=record["total_liabilities"]:
            risk["filed_lease_obligations"]={k:record[k] for k in lease_keys}
            risk["filed_lease_obligations"]["total"]=total
            risk["filed_lease_obligations"]["period_end"]=record["period_end"]
            risk["filed_lease_obligations"]["source_url"]=record["source_url"]
    # Separately display known one-time investing outflows. Do not silently treat
    # historical operating burn as total cash expenditure or forecast future burn.
    payment=record.get("license_upfront_payment_ytd")
    if positive(payment):
        risk["reported_license_upfront_investing_payment"]=payment
        risk["license_upfront_payment_date"]=record.get("license_upfront_payment_date")
        risk["license_royalty_status"]=record.get("license_royalty_status")
        ocf=(result.get("ttm") or {}).get("operating_cash_flow") or {}
        if ocf.get("period_end")==record["period_end"] and ocf.get("currency")=="USD" and finite_number(ocf.get("value")) and ocf["value"]<0:
            risk["ttm_operating_cash_used_plus_identified_license_investing_payment"]=-ocf["value"]+payment
    if record.get("funding_management_statement"):risk["funding_management_statement"]=record["funding_management_statement"]
    g=record.get("management_revenue_guidance") or {}
    if g:
        try:
            if datetime.fromisoformat(g["filed"]).date()<=now.date()<=datetime.fromisoformat(g["fiscal_end"]).date():
                risk["dated_management_revenue_guidance"]=dict(g,validation_status="REVIEWED_ISSUER_REVENUE_ONLY_NOT_EARNINGS_FORECAST")
        except (ValueError,KeyError,TypeError):pass
    result["financial_risk"]=risk
    result["reported_debt_components_sum"]=risk.get("reported_debt_total")
    result["reviewed_balance_reconciliation"]={"status":"MATCHED_FILED_CASH_AND_LIABILITY_ANCHORS","source_url":record["source_url"],"accession":record["accession"],"period_end":record["period_end"],"notes":record.get("notes")}
    return result

def catalyst_economics_hurdle(row,now):
    """Reverse valuation: quantify what the price requires, without inventing clinical
    probabilities, program NPV, revenue or an executable entry."""
    f=row.get("financials") or {};q=row.get("quote") or {};b=f.get("balance") or {}
    shares=b.get("issued_shares") or {};px=q.get("price");ts=stamp(q.get("as_of_utc"))
    result={"status":"EVIDENCE_BLOCKED","market_cap":None,"assumption_sensitivities":None,
            "missing_inputs":["PROGRAM_CASHFLOW_AND_LAUNCH_COSTS","CLINICAL_AND_REGULATORY_PROBABILITY_EVIDENCE","FULLY_DILUTED_SHARES_AND_FUNDING"],
            "entry_limit":None,"buy_signal":False,"orders_enabled":False}
    if not (positive(px) and positive(shares.get("value")) and ts and timedelta(0)<=now-ts<=timedelta(hours=24)
            and q.get("currency")=="USD" and shares.get("accession") and f.get("source_document_sha256")):
        result["missing_inputs"].append("DATED_MATCHED_USD_PRICE_AND_ISSUED_SHARES");return result
    try:
        if not 0<=(now.date()-datetime.fromisoformat(shares["period_end"]).date()).days<=180:return result
    except (KeyError,ValueError,TypeError):return result
    cap=px*shares["value"]
    risk=f.get("financial_risk") or {}
    historical=risk.get("ttm_free_cash_flow")
    # Required annual equity cash flow at hypothetical yields; no forecast or enterprise-value claim.
    result.update(status="PRICE_IMPLIED_EQUITY_CASHFLOW_HURDLE_NOT_FAIR_VALUE",
                  market_cap=round(cap,2),currency="USD",issued_shares=shares["value"],share_as_of=shares["period_end"],
                  financial_source=f.get("source_url"),financial_hash=f.get("source_document_sha256"),
                  price_at_utc=q.get("as_of_utc"),quote_source=q.get("source_url"),
                  assumption_sensitivities={str(int(y*100)):{"assumed_equity_cashflow_yield_pct":int(y*100),
                      "required_annual_equity_cashflow":round(cap*y,2),
                      "gap_vs_observed_ttm_fcf":round(cap*y-historical,2) if finite_number(historical) else None} for y in (.06,.10,.15)},
                  historical_ttm_fcf=historical,
                  limitation="Issued-share market cap, not fully diluted; yield assumptions are illustrative. Cash flow gap is not program NPV or forecast.")
    return result

def commercial_guidance_sensitivity(fin,quote,now):
    """Revenue-guided equity cash-flow scenarios for an already profitable issuer.
    Not issuer earnings guidance, not a risk-adjusted pipeline valuation, not a buy gate."""
    result={"status":"EVIDENCE_BLOCKED","scenarios":None,"entry_limit":None,"buy_signal":False,
            "orders_enabled":False,"counts_toward_supported_forward_coverage":False,"missing_inputs":[]}
    f=fin or {};risk=f.get("financial_risk") or {};g=risk.get("dated_management_revenue_guidance") or {}
    t=f.get("ttm") or {};rev=t.get("revenue") or {};sbc=t.get("stock_based_compensation") or {}
    fcf=risk.get("ttm_free_cash_flow");b=f.get("balance") or {};shares=(b.get("issued_shares") or {}).get("value")
    floor=risk.get("quarter_weighted_diluted_shares")
    if not (g.get("validation_status")=="REVIEWED_ISSUER_REVENUE_ONLY_NOT_EARNINGS_FORECAST" and g.get("currency")=="USD"
            and positive(g.get("lower")) and positive(g.get("upper")) and g["upper"]>=g["lower"]
            and f.get("source_document_sha256") and g.get("source_url")):
        result["missing_inputs"].append("TWO_SIDED_CURRENT_ISSUER_REVENUE_GUIDANCE")
    try:
        if not datetime.fromisoformat(g["filed"]).date()<=now.date()<=datetime.fromisoformat(g["fiscal_end"]).date():
            result["missing_inputs"].append("ACTIVE_GUIDANCE_PERIOD")
    except (KeyError,ValueError,TypeError):result["missing_inputs"].append("ACTIVE_GUIDANCE_PERIOD")
    if not (positive(rev.get("value")) and positive(fcf) and finite_number(sbc.get("value")) and 0<=sbc["value"]<fcf
            and rev.get("currency")==sbc.get("currency")==risk.get("currency")=="USD"
            and rev.get("period_end")==sbc.get("period_end")):
        result["missing_inputs"].append("POSITIVE_MATCHED_TTM_REVENUE_FCF_AND_STOCK_COMPENSATION")
    if not (positive(shares) and positive(floor)):
        result["missing_inputs"].append("ISSUED_AND_DILUTED_SHARE_FLOOR")
    if result["missing_inputs"]:return result
    owner_fcf=fcf-sbc["value"];margin=owner_fcf/rev["value"]
    if not 0<margin<=.5:
        result["missing_inputs"].append("REASONABLE_POSITIVE_OWNER_FCF_MARGIN");return result
    denom=max(shares,floor)
    policy={"bear":{"revenue":g["lower"],"margin_factor":.75,"yield":.15,"extra_share_stress":.15},
            "base":{"revenue":(g["lower"]+g["upper"])/2,"margin_factor":1.,"yield":.10,"extra_share_stress":.05},
            "bull":{"revenue":g["upper"],"margin_factor":1.25,"yield":.06,"extra_share_stress":0.}}
    values={k:round(v["revenue"]*margin*v["margin_factor"]/v["yield"]/(denom*(1+v["extra_share_stress"])),4) for k,v in policy.items()}
    result.update(status="REVENUE_GUIDED_COMMERCIAL_CASHFLOW_SENSITIVITY_NOT_CATALYST_FAIR_VALUE",
        scenarios=values,currency="USD",assumptions=policy,observed_owner_fcf=owner_fcf,
        observed_owner_fcf_margin=round(margin,6),share_denominator_floor=denom,financial_source=f.get("source_url"),
        financial_hash=f["source_document_sha256"],guidance_source=g["source_url"],guidance_fiscal_end=g["fiscal_end"],
        missing_inputs=["INCREMENTAL_CATALYST_PROGRAM_ECONOMICS","CURRENT_CAPITAL_STRUCTURE_AND_FORWARD_CASHFLOW_RECONCILIATION"],
        limitation="Historical FCF less stock compensation is an owner-cash-flow proxy. Policy yields, margins and dilution are assumptions; no issuer earnings forecast or validated entry.")
    q=quote or {};ts=stamp(q.get("as_of_utc"))
    if positive(q.get("price")) and q.get("currency")=="USD" and ts and timedelta(0)<=now-ts<=timedelta(hours=24):
        result["scenario_return_pct"]={k:round(100*(v/q["price"]-1),2) for k,v in values.items()}
    return result

def apply_trial_parcel_policy(plan,ticker):
    """Economic research remains visible; a new ASX parcel is not feasible under the trial cap."""
    if str(ticker or "").upper().endswith(".AX"):
        plan["broker_parcel_policy"]={"broker":"Webull Australia","initial_parcel_min_aud":500,
            "position_cap_aud":300,"existing_holding_verified":False,
            "source_url":"https://www.webull.com.au/help/faq/1421"}
        if plan.get("disposition")=="CONDITIONAL_ENTRY":
            plan["economic_disposition"]="CONDITIONAL_ENTRY"
            plan["disposition"]="BLOCKED_ASX_INITIAL_PARCEL"
            plan["execution_status"]="CAPITAL_PARCEL_INCOMPATIBLE"
            plan["blockers"]=list(dict.fromkeys((plan.get("blockers") or [])+["ASX_INITIAL_PARCEL_EXCEEDS_POSITION_CAP"]))
    return plan

def decision_plan(row,now):
    """Separate financial disposition from manual execution; never generate orders."""
    d=row.get("decision") or {};q=row.get("quote") or {};f=row.get("financials") or {}
    blockers=list(d.get("blockers") or [])
    price=q.get("price");ts=stamp(q.get("as_of_utc"))
    fresh=bool(positive(price) and ts and timedelta(0)<=now-ts<=timedelta(minutes=15) and q.get("source_url"))
    # A dated provider market observation can inform a conditional manual
    # limit, never certify live execution. Unidentified stale quotes stay blocked.
    reference=bool(positive(price) and ts and timedelta(0)<=now-ts<=timedelta(hours=24)
                   and q.get("source_url") and str(q.get("session","")).endswith("_NOT_EXECUTABLE"))
    usable=fresh or reference
    validated=d.get("validated_entry_limit");conditional=d.get("conditional_research_limit")
    reviewed=d.get("classification")=="CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED"
    scenarios=d.get("scenarios") if reviewed else None
    plan={"disposition":"EVIDENCE_BLOCKED","execution_status":"MANUAL_BROKER_CONFIRMATION_REQUIRED",
          "entry_limit":None,"max_aud_allocation":None,"remaining_trial_capital_verified":False,
          "upside_downside_pct":None,"break_even_binary_probability_excluding_costs":None,
          "exit_plan":None,"invalidation":None,"orders_enabled":False,"buy_signal":False,
          "blockers":blockers}
    if reviewed and positive(conditional) and isinstance(scenarios,dict) and all(finite_number(scenarios.get(k)) for k in ("bear","base","bull")) and 0<=scenarios["bear"]<=scenarios["base"]<=scenarios["bull"] and d.get("currency") and d.get("exit_plan") and d.get("invalidation"):
        plan.update(entry_limit=conditional,exit_plan=d["exit_plan"],invalidation=d["invalidation"])
        allocation=d.get("max_aud_allocation")
        if positive(allocation) and allocation<=300:plan["max_aud_allocation"]=allocation
        if usable and q.get("currency")==d["currency"]:
            plan["quote_basis"]="RECENT_REFERENCE_MANUAL_REFRESH_REQUIRED" if not fresh else "RECENT_REFERENCE_NOT_EXECUTION_VERIFIED"
            plan["upside_downside_pct"]={k:round(100*(scenarios[k]/price-1),2) for k in ("bear","base","bull")}
            plan["break_even_binary_probability_excluding_costs"]=binary_break_even(price,scenarios["bear"],scenarios["bull"])
            plan["disposition"]="NO_BUY_ABOVE_REVIEWED_LIMIT" if price>conditional else "CONDITIONAL_ENTRY"
        else:plan["blockers"]=list(dict.fromkeys(blockers+["REFRESH_SAME_CURRENCY_QUOTE"]))
    elif positive(validated) and usable and q.get("currency")==d.get("currency") and not blockers:
        plan.update(disposition="NO_BUY_ABOVE_REVIEWED_LIMIT" if price>validated else "CONDITIONAL_ENTRY",entry_limit=validated)
    if plan["disposition"]=="EVIDENCE_BLOCKED" and not plan["blockers"]:
        plan["blockers"]=["RECONCILED_CURRENT_FINANCIAL_AND_SCENARIO_EVIDENCE"]
    return apply_trial_parcel_policy(plan,row.get("ticker") or d.get("ticker"))

def kraken_chart(payload):
    """Normalize public XBT/USD committed bars for the existing threshold engine."""
    if payload.get("error"):raise ValueError("KRAKEN_RESPONSE_ERROR")
    result=payload.get("result") or {}
    keys=[k for k in result if k in ("XXBTZUSD","XBTUSD")]
    if len(keys)!=1:raise ValueError("KRAKEN_PAIR_MISMATCH")
    bars=result[keys[0]][:-1]
    rows=[]
    for x in bars:
        try:rows.append((int(x[0]),float(x[3]),float(x[2]),float(x[4])))
        except (ValueError,TypeError,IndexError):continue
    return {"chart":{"result":[{"meta":{"symbol":"BTC-USD","currency":"USD"},
        "timestamp":[x[0] for x in rows],"indicators":{"quote":[{"low":[x[1] for x in rows],
        "high":[x[2] for x in rows],"close":[x[3] for x in rows]}]}}]}}


def intrinsic_decision(row,quote,now):
    """Use existing evidence-validated historical model limits, never provisional previews.
    A price above that limit rejects only this valuation pathway, not every thesis."""
    from urllib.parse import urlparse
    import re
    source=row.get("sources") or {};h=row.get("historical") or {};s=h.get("scenarios") or {}
    limit=row.get("entry_limit");q=quote or {};ts=stamp(q.get("as_of_utc"));px=q.get("price")
    out={"ticker":row.get("ticker"),"strategy":"INTRINSIC_UNDERVALUATION","disposition":"EVIDENCE_BLOCKED",
         "entry_limit":None,"price":px if positive(px) else None,"quote_at_utc":q.get("as_of_utc"),
         "quote_source":q.get("source_url"),"currency":q.get("currency"),"financial_source":source.get("historical_url"),
         "financial_hash":source.get("historical_hash"),"buy_signal":False,"orders_enabled":False,
         "execution_verified":False,"max_aud_allocation":None,"blockers":[]}
    if not (row.get("entry_status")=="PRIMARY_INPUTS_VALIDATED_FORECASTS_HYPOTHETICAL"
            and h.get("status")=="PRIMARY_INPUTS_RECONCILED_FORECASTS_HYPOTHETICAL"
            and positive(limit) and all(finite_number(s.get(k)) for k in ("bear","base","bull"))
            and 0<=s["bear"]<=s["base"]<=s["bull"] and urlparse(source.get("historical_url") or "").scheme=="https"
            and re.fullmatch("[0-9a-f]{64}",source.get("historical_hash") or "")):
        out["blockers"]=["VALIDATED_HISTORICAL_MODEL_AND_PROVENANCE_REQUIRED"];return out
    out["entry_limit"]=limit
    out["model_scenarios"]=s
    out["forward_blockers"]=row.get("forward_validation_blockers") or []
    out["invalidation"]="Refresh model after issuer guidance, material financing, capital structure or cash-flow changes."
    out["exit_plan"]="Reassess at model base value or on thesis invalidation; no holding or sell order assumed."
    if not (positive(px) and ts and timedelta(0)<=now-ts<=timedelta(hours=24) and q.get("source_url") and q.get("currency")==row.get("currency")):
        out["blockers"]=["TIMESTAMPED_SAME_CURRENCY_PRICE_REQUIRED"];return out
    out["distance_to_limit_pct"]=round(100*(limit/px-1),2)
    out["scenario_return_pct"]={k:round(100*(s[k]/px-1),2) for k in ("bear","base","bull")}
    if px>limit:
        out["disposition"]="NO_BUY_ABOVE_REVIEWED_LIMIT"
        out["blockers"]=[]
    else:
        out["disposition"]="CONDITIONAL_ENTRY"
        out["blockers"]=["CURRENT_FORWARD_THESIS_AND_RISK_REVIEW","MANUAL_BROKER_SPREAD_FEES_FX_AND_REMAINING_CAPITAL"]
    return apply_trial_parcel_policy(out,row.get("ticker"))

def pathway(row):
    """Route discovery evidence, without inventing a catalyst or treating a loser as value."""
    c=row.get("catalyst") or {}
    if c.get("validation_status")=="REVIEWED_PRIMARY_EVENT":return "PRE_CATALYST"
    return "EMERGING_OPPORTUNITY" if row.get("outside_original_200") else "GENERAL_RESEARCH"


def automatic_economics(row,now,program=None):
    """Automatically calculate sourced financial hurdles, never certify assumptions.
    Reverse valuation is a diagnostic, not an estimated commercial forecast.
    No missing balance, dilution, cost, or probability is imputed.
    """
    f=row.get("financials") or {}; q=row.get("quote") or {}
    risk=f.get("financial_risk") or {}; t=f.get("ttm") or {}
    share_record=(f.get("balance") or {}).get("issued_shares") or {}
    issued=share_record.get("value")
    px=q.get("price"); ts=stamp(q.get("as_of_utc")); currency=q.get("currency")
    # A pre-revenue issuer can lack matched FCF while having a dated USD balance.
    # Use explicit balance provenance, never substitute zero for absent cash flow.
    liquid_basis=risk.get("liquid_asset_basis") or {}
    financial_currency=risk.get("currency") or (liquid_basis.get("currency") if liquid_basis.get("period_end") and risk.get("reviewed_balance_source") else None)
    out={"status":"EVIDENCE_BLOCKED","orders_enabled":False,"buy_signal":False,
         "entry_limit":None,"scenarios":None,"missing_inputs":[],
         "financial_source":f.get("source_url"),"financial_hash":f.get("source_document_sha256"),
         "quote_at_utc":q.get("as_of_utc"),"quote_source":q.get("source_url"),
         "ticker":row.get("ticker"),"currency":currency}
    if not (f.get("source_document_sha256") and f.get("source_url") and
            positive(issued) and positive(px) and ts and timedelta(0)<=now-ts<=timedelta(hours=24)
            and q.get("source_url") and currency==financial_currency and currency=="USD"):
        out["missing_inputs"]=["DATED_SAME_CURRENCY_PRIMARY_FINANCIALS_AND_PRICE"]
        return out
    stress=risk.get("filed_share_stress") or {}
    known_share_stress=stress.get("gross_share_count_if_all_outstanding_awards_convert")
    diluted_proxy=risk.get("quarter_weighted_diluted_shares")
    excluded=risk.get("quarter_antidilutive_securities_excluded_from_eps")
    share_basis=max([issued]+[x for x in (known_share_stress,diluted_proxy,issued+excluded if finite_number(excluded) and excluded>=0 else None) if positive(x)])
    fcf=risk.get("ttm_free_cash_flow"); sbc=(t.get("stock_based_compensation") or {})
    revenue=t.get("revenue") or {}
    owner_fcf=None
    if (finite_number(fcf) and finite_number(sbc.get("value")) and sbc["value"]>=0
            and risk.get("currency")==currency and sbc.get("currency")==currency and revenue.get("period_end")==sbc.get("period_end")
            and revenue.get("period_end")):
        owner_fcf=fcf-sbc["value"]
    out.update(status="AUTOMATIC_REVERSE_ECONOMICS_NOT_FAIR_VALUE",issued_shares=issued,
               stress_share_basis=share_basis,observed_market_cap=issued*px,
               historical_fcf=fcf,owner_fcf_proxy=owner_fcf,
               assumptions={"equity_cashflow_yields":[.06,.10,.15],"extra_share_stress":[0,.10,.25],
                            "incremental_after_cost_cashflow_margins":[.10,.20,.30]},
               severe_downside_per_share=0,
               missing_inputs=["CURRENT_FULLY_DILUTED_CAPITAL_STRUCTURE","FORWARD_COMPANY_CASHFLOW_AND_EVENT_ECONOMICS",
                               "BROKER_EXECUTION_COSTS_AND_REMAINING_CAPITAL"])
    # The hypothetical funding and revenue requirements are not predictions.
    # For loss makers, quantify the hurdle including the historical cash deficit.
    baseline=owner_fcf if owner_fcf is not None else fcf if finite_number(fcf) else None
    grid=[]
    for y in (.06,.10,.15):
        for dilution in (0,.10,.25):
            target=px*share_basis*(1+dilution)*y
            gap=max(0,target-baseline) if baseline is not None else None
            grid.append({"assumed_yield":y,"additional_dilution_stress":dilution,
                         "required_total_annual_equity_cashflow":round(target,2),
                         "incremental_annual_cashflow_vs_historical_proxy":round(gap,2) if gap is not None else None,
                         "incremental_sales_if_after_all_cost_margin":{str(m):round(gap/m,2) for m in (.10,.20,.30)} if gap is not None else None})
    out["reverse_scenarios"]=grid
    if program and program.get("ticker")==row.get("ticker") and str(program.get("cik","")).lstrip("0")==str(f.get("cik","")).lstrip("0"):
        c=row.get("catalyst") or {}
        if c.get("validation_status")=="REVIEWED_PRIMARY_EVENT" and c.get("event_date")==program.get("event_date"):
            try:
                filed=datetime.fromisoformat(program["filed"]).date()
                event=datetime.fromisoformat(program["event_date"]).date()
                valid=filed<=now.date()<=event and (now.date()-filed).days<=120 and program["source_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
            except (KeyError,ValueError,TypeError):valid=False
            if valid:
                out["reviewed_program_terms"]=program
                out["missing_inputs"].append("PROGRAM_ADOPTION_NET_PRICE_LAUNCH_COSTS_AND_FUNDING")
                # Cash impact of contingent milestones; do not subtract from a historical flow twice.
                cash=risk.get("reported_cash_plus_short_term_investments")
                milestone=program.get("us_approval_milestone")
                if finite_number(cash) and finite_number(milestone) and milestone>=0:
                    out["reported_liquid_assets_after_us_milestone_sensitivity"]=cash-milestone
                # Reverse the actual contractual royalty and approval milestone
                # into a transparent sales hurdle, not a forecast of adoption.
                royalty=program.get("royalty_pct_global_net_sales")
                if (finite_number(royalty) and 0<=royalty<100 and finite_number(baseline)
                        and finite_number(milestone) and milestone>=0):
                    requirements=[]
                    for multiple in (1,2,3,10):
                        for gross_contribution in (.30,.50,.70):
                            # Hypothetical contribution BEFORE royalty, AFTER all
                            # other incremental recurrent costs and cash taxes.
                            margin=gross_contribution-royalty/100
                            if margin<=0:continue
                            for dilution in (0,.25):
                                goal=px*multiple*share_basis*(1+dilution)*.10
                                annual_gap=max(0,goal-baseline)
                                requirements.append({"share_price_multiple":multiple,
                                    "pre_royalty_after_other_cost_margin":gross_contribution,
                                    "net_after_royalty_margin":round(margin,6),
                                    "additional_share_stress":dilution,
                                    "required_annual_incremental_net_sales":round(annual_gap/margin,2),
                                    "first_year_sales_if_approval_milestone_paid":round((annual_gap+milestone)/margin,2)})
                    out["program_sales_hurdles"]={"rows":requirements,"assumed_equity_cashflow_yield":.10,
                        "royalty_pct":royalty,"approval_milestone":milestone,
                        "sales_milestone_separate":program.get("sales_milestone"),
                        "limitations":"Sensitivity only: no observed net price, adoption, launch-cost forecast, event odds or complete financing; sales milestone excluded until timing is known.",
                        "next_required_evidence":["NET_PRICE_AND_ADDRESSABLE_TREATED_PATIENTS","INCREMENTAL_LAUNCH_AND_MANUFACTURING_COSTS","TIMING_OF_SALES_MILESTONE_AND_FINANCING"]}

    out["limitations"]="Reverse cash-flow requirements are explicit hypothetical policy sensitivities, not forecasts, fair values or success probabilities. Share stress is not fully diluted capital. A zero severe downside represents possible total loss. Historical cash flow may not persist."
    return out


def btc_recovery_decision(usd,aud,ticker,now,prior=None):
    """Research-only recovery decision, using completed Kraken 15-minute spot bars."""
    from statistics import median
    prior=prior or {}
    out={"ticker":"BTC-AUD","strategy":"EARLY_RECOVERY","disposition":"EVIDENCE_BLOCKED",
         "buy_signal":False,"orders_enabled":False,"execution_verified":False,
         "entry_limit_aud":None,"max_aud_allocation":0,"blockers":[],"observed_at_utc":now.isoformat(),
         "sources":{"usd":"https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=15",
                    "aud":"https://api.kraken.com/0/public/OHLC?pair=XBTAUD&interval=15",
                    "book":"https://api.kraken.com/0/public/Ticker?pair=XBTAUD"}}
    def pair(payload,currency):
        if payload.get("error"):raise ValueError("KRAKEN_RESPONSE_ERROR")
        r=payload.get("result") or {}
        keys=[k for k in r if k in ("XBT"+currency,"XXBT"+currency,"XXBTZ"+currency)]
        if len(keys)!=1:raise ValueError("KRAKEN_PAIR_MISMATCH_"+currency)
        return r[keys[0]]
    def metrics(payload,currency):
        rows={}
        for x in pair(payload,currency)[:-1]:
            try:
                t=datetime.fromtimestamp(int(x[0]),timezone.utc)
                h,l,c,v=map(float,(x[2],x[3],x[4],x[6]))
                if all(positive(y) for y in (h,l,c)) and l<=c<=h and math.isfinite(v) and v>=0 and t+timedelta(minutes=15)<=now:
                    rows[t]=(t,h,l,c,v)
            except (ValueError,TypeError,IndexError,OverflowError):continue
        b=sorted(rows.values())
        if not b:raise ValueError("NO_COMPLETED_BARS")
        t,h,l,c,v=b[-1]
        if now-t>timedelta(minutes=35):raise ValueError("STALE_COMPLETED_BARS")
        window=[x for x in b if t-timedelta(hours=24)<=x[0]<=t]
        if len(window)<90:raise ValueError("INCOMPLETE_24H_BARS")
        low=min(window,key=lambda x:x[2])
        high=max((x[1] for x in window if x[0]<low[0]),default=None)
        lookup={x[0]:x[3] for x in b}
        changes={}
        for n in (1,4,24,168):
            old=lookup.get(t-timedelta(hours=n))
            changes[str(n)]=round(100*(c/old-1),3) if old else None
        vol=median([x[4] for x in window[:-1]])
        # Carry a sell-off across the 24h reporting boundary; the reference high
        # must precede the trough, never a subsequent recovery high.
        recovery_window=[x for x in b if t-timedelta(hours=48)<=x[0]<=t]
        trough=min(recovery_window,key=lambda x:x[2])
        recovery_high=max((x[1] for x in b if trough[0]-timedelta(hours=72)<=x[0]<trough[0]),default=None)
        return {"recovery_low":trough[2],"recovery_low_at_utc":trough[0].isoformat(),
                "recovery_pre_low_high":recovery_high,
                "recovery_drawdown_pct":100*(trough[2]/recovery_high-1) if recovery_high else None,
                "recovery_rebound_pct":100*(c/trough[2]-1),
                "recovery_lookback_hours":48,
                "bar_start_utc":t.isoformat(),"close":c,"low_24h":low[2],"low_at_utc":low[0].isoformat(),
                "pre_low_high_24h":high,"drawdown_pct":100*(low[2]/high-1) if high else None,
                "rebound_pct":100*(c/low[2]-1),"change_pct":changes,"volume_ratio":v/vol if vol>0 else None}
    # Preserve each independently valid pair even if the other source fails.
    for payload,currency in ((usd,"USD"),(aud,"AUD")):
        try:
            out[currency.lower()]=metrics(payload,currency)
        except (ValueError,TypeError,KeyError,IndexError) as e:
            out["blockers"].append(str(e))
            out.setdefault("pair_errors",{})[currency]=str(e)
    if "usd" not in out or "aud" not in out:return out
    u,a=out["usd"],out["aud"]
    if abs((datetime.fromisoformat(u["bar_start_utc"])-datetime.fromisoformat(a["bar_start_utc"])).total_seconds())>900:
        out["blockers"].append("PAIR_TIMESTAMPS_MISMATCH");return out
    d=u["recovery_drawdown_pct"];r=u["recovery_rebound_pct"]
    active=d is not None and d<=-8
    phase=("CAPITULATION" if r<2 else "EARLY_RECOVERY" if r<8 else "RECOVERY_EXTENDED") if active else "NO_RECENT_CAPITULATION"
    out.update(phase=phase,research_trigger=active,event_id=u["recovery_low_at_utc"] if active else None)
    out["new_material_event"]=active and (prior.get("event_id")!=out["event_id"] or prior.get("phase")!=phase)
    # Replay every completed matched bar, not just the latest polling snapshot.
    # Historic closes are observations, never executable quotes or assumed fills.
    out["recovery_replay"]=btc_recovery_replay(usd,aud,now)
    previous_ids=set(prior.get("recovery_replay",{}).get("event_ids",[]))
    out["new_recovery_replay_events"]=[e for e in out["recovery_replay"]["events"] if e["event_id"] not in previous_ids]
    if out["new_recovery_replay_events"]:out["new_material_event"]=True

    if not active:
        out["disposition"]="NO_CURRENT_RECOVERY_SETUP";return out
    try:
        book=pair(ticker,"AUD")
        bid,ask=float(book["b"][0]),float(book["a"][0])
        if not positive(bid) or not positive(ask) or bid>ask:raise ValueError("INVALID_BOOK")
        if abs(ask/a["close"]-1)>.05:raise ValueError("BOOK_CANDLE_DIVERGENCE")
        spread=ask/bid-1
        out.update(bid_aud=bid,ask_aud=ask,spread_pct=100*spread,book_retrieved_at_utc=now.isoformat())
    except (ValueError,TypeError,KeyError,IndexError) as e:
        out["blockers"].append(str(e));return out
    bull=a["recovery_pre_low_high"];bear=a["recovery_low"]*.95
    if not bull or bull<=bear:
        out["blockers"].append("AUD_RECOVERY_REFERENCE_REQUIRED");return out
    # Illustrative fee and tax assumptions, not the account's confirmed tier or liability.
    # Public Kraken Pro Tier 1 spot schedule checked 2026-12-09: 0.40% maker, 0.80% taker.
    # Assume taker on both legs conservatively; actual tier and pair must be checked manually.
    fee=.008;tax=.39;offset=.0601*30/365
    cost=2*fee+spread+offset
    reward=(bull/ask-1)*(1-tax)-cost
    loss=max(0,1-bear/ask)+cost
    limit=((1-tax)*bull+2*bear)/((1-tax)+2+3*cost)
    out["scenario"]={"bear_aud":bear,"base_aud":(bear+bull)/2,"bull_aud":bull,
                     "net_upside_fraction":reward,"stress_loss_fraction":loss,
                     "break_even_probability":loss/(loss+reward) if reward>0 else None,
                     "research_limit_aud":limit,"assumed_fee_each_side":fee,"assumed_tax_rate":tax,
                     "fee_assumption_basis":"KRAKEN_PRO_PUBLIC_TIER1_TAKER_NOT_ACCOUNT_QUOTE",
                     "fee_schedule_source":"https://www.kraken.com/au/pro/fees","fee_schedule_review_date":"2026-12-09",
                     "offset_30d_fraction":offset,"basis":"PRIOR_HIGH_AND_5PCT_BELOW_LOW_STRESS_NOT_FORECAST",
                     "severe_loss_possible":True}
    # A research heuristic, not a veto on independent alternative theses.
    if ask>limit or reward<=0:
        out["disposition"]="NO_BUY_THIS_RECOVERY_SCENARIO";return out
    out["disposition"]="URGENT_RECOVERY_RESEARCH"
    out["indicative_starter_cap_aud"]=100
    out["blockers"]=["INDEPENDENT_SPOT_VOLUME_CATALYST_AND_DOWNSIDE_REVIEW","ACTUAL_KRAKEN_FEES_MINIMUM_AND_AVAILABLE_CAPITAL"]
    return out

def btc_recovery_replay(usd,aud,now):
    """Causal, matched completed-bar replay; no retrospective book or fill."""
    from datetime import datetime, timezone, timedelta
    from statistics import median
    def parse(payload,ccy):
        if payload.get("error"):return {}
        keys=[k for k in payload.get("result",{}) if k in ("XBT"+ccy,"XXBT"+ccy,"XXBTZ"+ccy)]
        if len(keys)!=1:return {}
        out={}
        for x in payload["result"][keys[0]][:-1]:
            try:
                t=datetime.fromtimestamp(int(x[0]),timezone.utc)
                h,l,c,v=map(float,(x[2],x[3],x[4],x[6]))
                if t+timedelta(minutes=15)<=now and all(finite_number(y) for y in (h,l,c,v)) and 0<l<=c<=h and v>=0:
                    out[t]=(h,l,c,v)
            except (ValueError,TypeError,IndexError,OverflowError):continue
        return out
    u,a=parse(usd,"USD"),parse(aud,"AUD")
    times=sorted(set(u)&set(a)); events=[];seen=set()
    for i,t in enumerate(times):
        if t<now-timedelta(hours=48) or i<96:continue
        history=[p for p in times[max(0,i-192):i+1] if p>=t-timedelta(hours=48)]
        recent=history[-9:]
        if len(recent)!=9 or any(y-x!=timedelta(minutes=15) for x,y in zip(recent,recent[1:])):continue
        trough=min(history,key=lambda p:u[p][1])
        before=[p for p in times[max(0,i-480):i] if trough-timedelta(hours=72)<=p<trough]
        if not before:continue
        high=max(u[p][0] for p in before)
        drawdown=u[trough][1]/high-1
        rebound=u[t][2]/u[trough][1]-1
        if drawdown>-.08:continue
        # 1% early turn plus both currencies rising over the last hour;
        # no mature breakout, ETF data or high readiness prerequisite.
        if rebound<.01 or u[t][2]<=u[recent[-5]][2] or a[t][2]<=a[recent[-5]][2]:continue
        phase="EARLY_TURN" if rebound<.03 else "RECOVERY_DEVELOPING" if rebound<.08 else "RECOVERY_EXTENDED"
        eid=trough.isoformat()+":"+phase
        if eid in seen:continue
        seen.add(eid)
        aud_low=min(a[p][1] for p in history)
        aud_high=max(a[p][0] for p in before)
        price=a[t][2]
        # Explicit sensitivity only: unknown historic spread and actual fees.
        fee=.008; tax=.39; offset=.0601*30/365
        cost=2*fee+offset
        bear=aud_low*.95
        reward=(aud_high/price-1)*(1-tax)-cost
        loss=max(0,1-bear/price)+cost
        events.append({"event_id":eid,"phase":phase,"bar_completed_at_utc":(t+timedelta(minutes=15)).isoformat(),
            "usd_close":u[t][2],"aud_close":price,"drawdown_pct":100*drawdown,"rebound_pct":100*rebound,
            "aud_volume_ratio":a[t][3]/median([a[p][3] for p in recent[:-1]]) if median([a[p][3] for p in recent[:-1]])>0 else None,
            "scenario_net_upside":reward,"scenario_stress_loss":loss,
            "scenario_break_even_probability":loss/(loss+reward) if reward>0 else None,
            "status":"OBSERVED_HISTORICAL_RESEARCH_TRIGGER_NOT_FILL","execution_verified":False,"buy_signal":False,"orders_enabled":False})
    return {"events":events[-30:],"event_ids":[e["event_id"] for e in events[-30:]],
            "matched_completed_bars":len(times),"lookback_hours":48,"source":"KRAKEN_15M_COMPLETED_SPOT_BARS",
            "limitations":"Historical spread and executable ask unavailable; replay is not a buy, fill, or proof an alert was delivered."}
