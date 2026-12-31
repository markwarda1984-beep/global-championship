"""10.5: primary-source forward reviews and global model-to-decision routing.
All outputs are scoped research assessments; no orders or inferred fills.
"""
import json
import math
from datetime import datetime, timedelta
from collections import Counter
from pathlib import Path

from catalyst_pipeline_100 import stamp
from championship_90 import number

# Dated issuer disclosures, reviewed 2026-12-09. Not forecasts or verified
# fully diluted capitalization. Expire at the next guided quarter boundary
# (or earlier when a material new filing changes the thesis).
CASES = {
    "SMCI": {
        "reviewed_at": "2026-12-09", "expires": "2026-12-31",
        "sources": [
            "https://www.sec.gov/Archives/edgar/data/1375365/000137536526000027/smci-20260930.htm",
            "https://www.sec.gov/Archives/edgar/data/1375365/000137536526000026/exhibit991_20260930.htm",
            "https://ir.supermicro.com/news/news-details/2026/Supermicro-Announces-Fourth-Quarter-and-Full-Fiscal-Year-2026-Financial-Results/default.aspx",
            "https://www.supermicro.com/en/pressreleases/supermicro-issues-statement-us-department-justice-superseding-indictment"],
        "annual_gaap_eps": {"2025":1.68,"2026":3.26},
        "quarter_gaap_eps":1.75,"next_quarter_guided_eps":[1.59,1.83],
        "quarter_cfo":-434000000,"quarter_ppe_capex":41600000,
        "cash_reported_rounded":6900000000,"bank_debt_and_convertibles_rounded":8600000000,
        "quarter_weighted_diluted_shares":749351000,"preferred_depositary_shares":86250000,
        "preferred_conversion_per_depositary_share":[1.5152,1.8182],
        "preferred_dividend_pct":7,"preferred_liquidation_preference_per_depositary_share":50,
        "risk_note":"Issuer says it is not charged or a target of the investigation; supplier/export exposure, funding and mandatory conversion remain material. Negative CFO is not proof of insolvency.",
    },
    "MU": {
        "reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":[
            "https://www.sec.gov/Archives/edgar/data/723125/000072312526000023/mu-20260903.htm",
            "https://www.sec.gov/Archives/edgar/data/723125/000072312524000027/mu-20240829.htm",
            "https://www.sec.gov/Archives/edgar/data/723125/000072312526000018/a2026q4ex991-pressrelease.htm"],
        "annual_gaap_eps":{"2022":7.75,"2023":-5.34,"2024":.70,"2025":7.59,"2026":74.33},
        "next_quarter_guided_eps":[36.84,38.84],"cash":38364000000,
        "short_term_investments":5070000000,"long_term_marketable_investments":30019000000,
        "reported_debt":5179000000,"annual_adjusted_fcf":62308000000,
        "annual_diluted_shares":1143000000,"purchase_commitments":10800000000,
        "risk_note":"FY26 EPS and margins reflect a sharp cyclical change. Five-year mean includes the downturn, not a forecast of future HBM demand; a structural re-rating remains possible."
    },
}
# Independently reviewed candidates actually returned by the expanded pipeline.
# These are dated scope-limited assessments, not a permanent ticker blacklist.
GLOBAL_CASES = {
    "CABO": {"reviewed_at":"2026-12-09","expires":"2026-12-15",
        "sources":["https://www.sec.gov/Archives/edgar/data/1632127/000095015726001261/form8-k.htm",
                   "https://www.sec.gov/Archives/edgar/data/1632127/000095015726001319/form8-k.htm"],
        "missed_interest":10000000,"notes_principal_approx":503000000,
        "scheduled_special_payment":"2026-12-15","listing_warning_date":"2026-11-13"},
    "MED": {"reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":["https://www.sec.gov/Archives/edgar/data/910329/000162828026067165/med-20260930.htm",
                   "https://www.sec.gov/Archives/edgar/data/910329/000162828026067151/medq32026earningsrelease.htm"],
        "cash":58372000,"investments":114162000,"total_liabilities":59486000,
        "issued_shares":11182597,"restricted_awards":778000,
        "ytd_cfo":5252000,"ytd_capex":2492000,"ytd_sbc":5564000,
        "fy_guided_gaap_loss_per_share":[1.80,2.05],"q4_guided_eps":[0,.25]},
    "WU": {"reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":["https://www.sec.gov/Archives/edgar/data/1365135/000119312526061340/wu-20251231.htm",
                   "https://www.sec.gov/Archives/edgar/data/1365135/000119312526447662/wu-20260930.htm",
                   "https://www.sec.gov/Archives/edgar/data/1365135/000119312526447234/wu-ex99_1.htm",
                   "https://ir.westernunion.com/news/archived-press-releases/press-release-details/2026/Western-Union-Announces-Termination-of-Agreement-to-Acquire-Intermex/default.aspx"],
        "cfo_fy25":543700000,"cfo_ytd26":321200000,"cfo_ytd25":408300000,
        "capex_fy25":150800000,"capex_ytd26":130300000,"capex_ytd25":100700000,
        "debt_at_par":2900200000,"cash_reported":1098000000,"weighted_basic_shares":312600000,
        "options":13900000,"restricted_and_performance_units_at_target":10900000,
        "dividends_paid_ytd":226500000,"adjusted_eps_guidance":[1.28,1.38],
        "intermex_termination":"2026-11-10"},
}

# Fresh issuer earnings/guidance cases, reviewed 9 December. Use adjusted
# earnings as a sensitivity and distinguish cash conversion from accounting gains.
GLOBAL_CASES.update({
    "CAL":{"reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":["https://www.sec.gov/Archives/edgar/data/14707/000001470726000172/cal-ex99d1.htm",
                   "https://investor.caleres.com/news/news-details/2026/Caleres-Reports-Third-Quarter-2026-Results/default.aspx",
                   "https://www.stocktitan.net/sec-filings/CAL/10-q-caleres-inc-quarterly-earnings-report-316819d06af9.html"],
        "adjusted_eps_guidance":[1.40,1.50],"gaap_eps_guidance":[2.47,2.57],
        "q4_adjusted_eps_guidance":[-.05,.06],"ytd_cfo":75435000,"ytd_ppe_capex":28411000,
        "ytd_software_capex":2163000,"ytd_tariff_refunds_and_interest":57400000,
        "cash":36714000,"revolver_debt":266400000,"revolver_availability":329000000,
        "full_year_capex_guidance":[52000000,55000000]},
    "FLO":{"reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":["https://www.sec.gov/Archives/edgar/data/1128928/000119312526458381/flo-20261010.htm",
                   "https://investors.flowersfoods.com/news/news-releases/2026/11-12-2026-210642221",
                   "https://www.sec.gov/Archives/edgar/data/1128928/000119312526469399/d168459dex991.htm"],
        "adjusted_eps_guidance":[.63,.68],"prior_adjusted_eps_guidance":[.75,.85],
        "adjusted_ebitda_guidance":[415000000,430000000],"reported_debt":1675228000,
        "cash":72200000,"ytd_cfo":319900000,"ytd_capex":64500000,"guided_diluted_shares":213500000,
        "quarterly_dividend":.03,"covenant_holiday_end":"2027-10-09"},
    "JBI":{"reviewed_at":"2026-12-09","expires":"2026-12-31",
        "sources":["https://www.sec.gov/Archives/edgar/data/1839839/000183983926000025/jbi-20261003.htm",
                   "https://www.sec.gov/Archives/edgar/data/1839839/000183983926000023/janusearningsrelease2026q3.htm"],
        "ttm_cfo":119400000,"ttm_capex":13700000,"ttm_adjusted_net_income":52000000,
        "ttm_gaap_net_income":4700000,"prior_ttm_fcf":140100000,
        "reported_net_debt":418300000,"cash":99900000,"first_lien_principal":518200000,
        "issued_shares_less_treasury_as_of_nov6":131517297,"net_leverage":2.9,
        "quarter_gaap_loss":13300000}
})

def current_guidance_case(ticker,quote,f,out):
    """Source-anchored bounded economics, not a validated positive entry.
    A scoped rejection can be decided even when a separate thesis is unresolved."""
    p=quote["price"]
    if ticker=="CAL":
        normalized=f["ytd_cfo"]-f["ytd_ppe_capex"]-f["ytd_software_capex"]-f["ytd_tariff_refunds_and_interest"]
        eps=[f["adjusted_eps_guidance"][0]*.5,sum(f["adjusted_eps_guidance"])/2,f["adjusted_eps_guidance"][1]*1.2]
        mult=[5,8,12];stress=[.20,.10,.05]
        out["financial_context"]["ytd_cashflow_excluding_tariff_refunds_and_interest"]=normalized
        reason="Year-to-date CFO less reported capex, software investment and disclosed tariff refunds/interest is negative; Q4 outlook near break-even."
        next_action="Reconcile sustainable cash conversion excluding tariff refunds, retail inventory and lease commitments; refresh next guidance."
        rejected="NO_BUY_ON_NORMALIZED_CASH_CONVERSION" if normalized<0 else None
    elif ticker=="FLO":
        eps=[f["adjusted_eps_guidance"][0]*.65,sum(f["adjusted_eps_guidance"])/2,f["adjusted_eps_guidance"][1]*1.2]
        mult=[4,8,12];stress=[.20,.10,.05]
        out["financial_context"]["reported_net_debt_proxy"]=f["reported_debt"]-f["cash"]
        reason="Lowered guidance, falling volumes, dividend reset and leverage; covenant holiday is not proof of durable debt capacity."
        next_action="Check normalized working-capital cash generation, covenant headroom at holiday expiry, debt maturities and current dilution."
        rejected=None
    else:
        # Cap on earnings basis is explicit; high reported cash conversion is
        # separately displayed and must be reconciled before a positive entry.
        stressed=f["issued_shares_less_treasury_as_of_nov6"]
        eps=[f["ttm_adjusted_net_income"]*.5/stressed,f["ttm_adjusted_net_income"]/stressed,
             f["ttm_adjusted_net_income"]*1.25/stressed]
        mult=[4,8,12];stress=[.20,.10,.05]
        out["financial_context"]["ttm_reported_fcf"]=f["ttm_cfo"]-f["ttm_capex"]
        reason="GAAP earnings and adjusted earnings diverge materially; leverage rose while TTM FCF declined. Normalization of working capital and SBC is unresolved."
        next_action="Reconcile adjusted earnings to sustainable owner FCF, refinancing/covenants and post-period award dilution; reassess at new evidence."
        rejected=None
    values={k:round(e*m/(1+d),4) for k,e,m,d in zip(("bear","base","bull"),eps,mult,stress)}
    ceiling=round(values["base"]*.85,4)
    out.update(scenarios=values,scenario_only_research_ceiling=ceiling,
        scenario_return_pct={k:round(100*(v/p-1),2) for k,v in values.items()},
        assumptions={"normalized_eps_sensitivities":eps,"multiples":mult,"extra_share_stress":stress,"margin_of_safety":.15},
        financial_reason=reason,next_action=next_action,
        disposition=rejected or ("NO_BUY_ABOVE_CURRENT_EARNINGS_RESEARCH_CEILING" if p>ceiling else "EVIDENCE_BLOCKED"),
        limitation="Scoped earnings/cash-conversion sensitivity, not an approved entry or permanent ticker exclusion; severe loss possible.")
    if out["disposition"]=="EVIDENCE_BLOCKED":out["blockers"]=["CURRENT_OWNER_CASHFLOW_AND_CAPITAL_RECONCILIATION"]
    return out

def reviewed_global_case(ticker,quote,now):
    f=GLOBAL_CASES.get(ticker)
    if not f or not datetime.fromisoformat(f["reviewed_at"]).date()<=now.date()<=datetime.fromisoformat(f["expires"]).date():
        return None
    if not usable_quote(quote,"USD",now):return None
    p=quote["price"]
    out={"ticker":ticker,"price":p,"currency":"USD","sources":f["sources"],
         "reviewed_at":f["reviewed_at"],"expires":f["expires"],"scenarios":None,
         "entry_limit":None,"orders_enabled":False,"buy_signal":False,"execution_verified":False,
         "blockers":[],"severe_loss_possible":True,
         "financial_context":{k:v for k,v in f.items() if k not in ("sources","reviewed_at","expires")}}
    if ticker in ("CAL","FLO","JBI"):return current_guidance_case(ticker,quote,f,out)
    if ticker=="CABO":
        out.update(disposition="NO_BUY_PENDING_DEBT_RESTRUCTURING",
                   next_action="Verify actual December 15 payment, debt refinancing, listing compliance and equity recovery waterfall; scheduled payment is not confirmed cure.",
                   limitation="Historical equity DCF cannot establish equity recovery when creditor claims are at risk. No invented recovery values.")
        return out
    if ticker=="MED":
        residual=f["cash"]+f["investments"]-f["total_liabilities"]
        shares=(f["issued_shares"]+f["restricted_awards"])*1.05
        values={"bear":max(0,residual-40000000)/(shares*1.05),
                "base":residual/shares,"bull":(residual+100000000)/shares}
        ceiling=values["base"]*.85
        out.update(financial_context=dict(out["financial_context"],liquid_assets_less_all_reported_liabilities=residual,
                   nine_month_fcf_less_sbc_proxy=f["ytd_cfo"]-f["ytd_capex"]-f["ytd_sbc"]),
                   assumptions={"bear_additional_cash_consumption":40000000,"share_stress":shares,
                      "bull_incremental_operating_equity_value":100000000,"bull_basis":"Hypothetical $10m sustainable incremental after-tax operating cash flow at 10x, excluding investment income."},
                   disposition="NO_BUY_ABOVE_ASSET_BACKED_RESEARCH_CEILING" if p>ceiling else "EVIDENCE_BLOCKED",
                   next_action="Verify actual restructuring cash outlays, performance-award dilution and operating turnaround in next report.",
                   limitation="Liquid assets less all liabilities is a sensitivity, not a liquidation floor. Remaining operating obligations, asset recoverability and future losses can materially reduce value.")
    else:
        # Equity cash-flow yield; cash interest is already reflected in CFO.
        # Do not subtract debt a second time from the equity cash-flow valuation.
        fcf=f["cfo_fy25"]+f["cfo_ytd26"]-f["cfo_ytd25"]-(f["capex_fy25"]+f["capex_ytd26"]-f["capex_ytd25"])
        shares=f["weighted_basic_shares"]+f["options"]+f["restricted_and_performance_units_at_target"]
        owner=fcf-45000000
        values={k:owner*factor/yield_/shares for k,factor,yield_ in
                (("bear",.65,.18),("base",1,.12),("bull",1.20,.09))}
        ceiling=values["base"]*.85
        out.update(financial_context=dict(out["financial_context"],ttm_simple_fcf=fcf,stress_shares=shares,
                   assumed_sbc_cash_equivalent=45000000,owner_fcf_proxy=owner),
                   assumptions={"cashflow_factors":[.65,1,1.20],"equity_yields":[.18,.12,.09],
                                "margin_of_safety":.15,"sbc_stress_not_reported_ttm":45000000},
                   disposition="NO_BUY_ABOVE_CASHFLOW_RESEARCH_CEILING" if p>ceiling else "EVIDENCE_BLOCKED",
                   next_action="Reconcile post-termination funding, debt maturities, declining retail volumes and actual owner cash conversion; dividend not guaranteed.",
                   limitation="Historical cash-flow yield with hypothetical stress, not a fully reconciled fair value. Cash includes corporate operating liquidity; no settlement assets counted as excess cash.")
    out.update(scenarios={k:round(v,4) for k,v in values.items()},scenario_only_research_ceiling=round(ceiling,4),
               scenario_return_pct={k:round(100*(v/p-1),2) for k,v in values.items()})
    if out["disposition"]=="EVIDENCE_BLOCKED":out["blockers"]=["COMPLETE_CURRENT_FINANCING_AND_THESIS_REVIEW"]
    return out

def usable_quote(q,currency,now):
    px=number(q.get("price")); ts=stamp(q.get("as_of_utc"))
    return bool(px and px>0 and q.get("currency")==currency and q.get("source_url")
                and ts and timedelta(0)<=now-ts<=timedelta(hours=24))

def reviewed_forward_case(ticker,quote,now):
    """Reject a specific economic thesis on evidence, not a generic missing packet.
    Never generate a buy limit from partial cap structure or assumed forecasts."""
    case=CASES.get(ticker)
    if not case:return None
    out={"ticker":ticker,"status":"EVIDENCE_BLOCKED","entry_limit":None,
         "orders_enabled":False,"buy_signal":False,"execution_verified":False,
         "sources":case["sources"],"reviewed_at":case["reviewed_at"],"expires":case["expires"],
         "currency":"USD","blockers":[]}
    if not datetime.fromisoformat(case["reviewed_at"]).date()<=now.date()<=datetime.fromisoformat(case["expires"]).date():
        out["blockers"]=["REFRESH_PRIMARY_FORWARD_CASE"];return out
    if not usable_quote(quote,"USD",now):
        out["blockers"]=["TIMESTAMPED_SAME_CURRENCY_QUOTE"];return out
    px=quote["price"]
    if ticker=="MU":
        eps=list(case["annual_gaap_eps"].values())
        assumptions={"bear_eps":case["annual_gaap_eps"]["2025"],"base_eps":sum(eps)/len(eps),
                     "bull_eps":case["annual_gaap_eps"]["2026"],"multiples":[8,12,16],"margin_of_safety":.15}
        values={k:round(assumptions[k+"_eps"]*m,4) for k,m in zip(("bear","base","bull"),assumptions["multiples"])}
        ceiling=round(values["base"]*(1-assumptions["margin_of_safety"]),4)
        out.update(scenarios=values,assumptions=assumptions,scenario_only_research_ceiling=ceiling,
                   status="NO_BUY_ON_NORMALIZED_CYCLE_MODEL" if px>ceiling else "EVIDENCE_BLOCKED",
                   financial_context={k:v for k,v in case.items() if k not in ("sources","reviewed_at","expires","risk_note")},
                   next_action="Reassess after the next earnings release using durable margins, normalized capex, funding and current fully diluted shares.",
                   blockers=[] if px>ceiling else ["FORWARD_CYCLE_AND_FULLY_DILUTED_CAPITAL_REVIEW"])
    else:
        annual=case["annual_gaap_eps"]
        assumptions={"bear_eps":annual["2025"],"base_eps":annual["2026"],"bull_eps":annual["2026"]*1.5,
                     "multiples":[6,10,14],"additional_issuance_stress":[.15,.10,.05]}
        values={k:round(assumptions[k+"_eps"]*m/(1+d),4) for k,m,d in zip(("bear","base","bull"),assumptions["multiples"],assumptions["additional_issuance_stress"])}
        preferred=[round(case["preferred_depositary_shares"]*r) for r in case["preferred_conversion_per_depositary_share"]]
        out.update(scenarios=values,assumptions=assumptions,status="NO_BUY_ON_CASH_CONVERSION_THESIS",
                   financial_context={"reported_cash":case["cash_reported_rounded"],"reported_bank_debt_and_convertibles":case["bank_debt_and_convertibles_rounded"],
                        "quarter_simple_fcf":case["quarter_cfo"]-case["quarter_ppe_capex"],"quarter_weighted_diluted_shares":case["quarter_weighted_diluted_shares"],
                        "preferred_conversion_share_range":preferred,"annual_preferred_dividend_sensitivity":case["preferred_depositary_shares"]*case["preferred_liquidation_preference_per_depositary_share"]*case["preferred_dividend_pct"]/100,
                        "annual_gaap_eps":annual,"next_quarter_guided_eps":case["next_quarter_guided_eps"]},
                   next_action="Require sustainable working-capital cash conversion and reconcile convertible/preferred treatment, options and post-period funding before approving a starter.",
                   blockers=[],remaining_alternative_thesis_requirements=["CURRENT_FULLY_DILUTED_CAP_TABLE","FORWARD_CASH_CONVERSION","EXPORT_AND_CUSTOMER_CONCENTRATION_REVIEW"])
    out.update(price=px,quote_at_utc=quote["as_of_utc"],quote_source=quote["source_url"],
               scenario_return_pct={k:round(100*(v/px-1),2) for k,v in out["scenarios"].items()},
               severe_loss_possible=True,risk_note=case["risk_note"],
               limitation="Policy sensitivities, not a forecast or validated buy limit; no extrapolation of one quarter to a full year, no implied success odds. No buy applies only to this strategy.")
    return out

def global_model_candidates(root,now,excluded=(),limit=3,previous=None,reviewed_cases=None,reviewed_entry_tickers=()):
    """Read published indexed models locally; rank all supported supplemental
    observations, not just the legacy 200. Bounded live work is separate."""
    folder=Path(root)/"reports/global"; candidates={}; health=Counter()
    excluded=set(excluded); previous=previous or {}
    for name in ("valuation_500","valuation_recovery"):
        try:
            index=json.loads((folder/(name+".json")).read_text())
        except (OSError,ValueError):
            health["indexes_missing_or_invalid"]+=1;continue
        ts=stamp(index.get("published_at_utc"))
        if not ts or not timedelta(0)<=now-ts<=timedelta(hours=48):
            health["indexes_stale_or_future"]+=1;continue
        parts=index.get("parts",[])
        health["parts_expected"]+=len(parts)
        for part in parts:
            try:
                if not isinstance(part,str) or Path(part).name!=part or not part.startswith(name+"."):
                    raise ValueError("INVALID_INDEX_PATH")
                rows=json.loads((folder/part).read_text())["rows"]
                if not isinstance(rows,list):raise ValueError("INVALID_ROWS")
            except (OSError,ValueError,KeyError,TypeError):
                health["parts_failed"]+=1;continue
            health["parts_read"]+=1;health["rows_read"]+=len(rows)
            for row in rows:
                t=row.get("ticker");m=row.get("historical_model") or {}
                if not t or t in excluded or m.get("counts_toward_supported_coverage") is not True:continue
                # Sector-specific historical screens need a separate capital or cycle review.
                if m.get("method") in ("BANK_INSURER_JUSTIFIED_BOOK", "FULL_CYCLE_NORMALIZED_EARNINGS"):
                    health["sector_review_required"] += 1
                    continue
                s=m.get("scenarios") or {};v=[number(s.get(k)) for k in ("bear","base","bull")]
                px=number(m.get("price"));observed=stamp(m.get("financial_observed_utc"))
                import re
                if (any(x is None for x in v) or not 0<v[0]<=v[1]<=v[2] or not px or px<=0
                    or m.get("currency")!="USD" or not observed or not timedelta(0)<=now-observed<=timedelta(days=7)
                    or not str(m.get("source_url","")).startswith("https://data.sec.gov/")
                    or not re.fullmatch(r"[a-f0-9]{64}",m.get("evidence_hash_sha256") or "")):
                    health["invalid_or_stale_models"]+=1;continue
                health["supported_model_rows"]+=1
                # A model can rank a lead; it is not an independently validated buy price.
                ceiling=min(v[1]*.85,v[0]/.5)
                if px>ceiling:continue
                lead={"ticker":t,"price_reference":px,"currency":"USD","scenarios":dict(zip(("bear","base","bull"),v)),
                      "scenario_only_research_ceiling":ceiling,"source_url":m["source_url"],
                      "financial_hash":m["evidence_hash_sha256"],"financial_observed_utc":m["financial_observed_utc"],
                      "model_publish_utc":index["published_at_utc"],"distance_to_ceiling_pct":round(100*(ceiling/px-1),2)}
                if t not in candidates or lead["model_publish_utc"]>candidates[t]["model_publish_utc"]:candidates[t]=lead
    health["unique_candidates_within_research_ceiling"]=len(candidates)
    reviewed_cases=reviewed_cases or {}
    def unreported_review(t):
        case=GLOBAL_CASES.get(t)
        return bool(case and case["reviewed_at"]<=now.date().isoformat()<=case["expires"]
                    and reviewed_cases.get(t,{}).get("reviewed_at")!=case["reviewed_at"])
    entry_tickers=set(reviewed_entry_tickers or ())
    ordered=sorted(candidates.values(),key=lambda r:(r["ticker"] not in entry_tickers,not unreported_review(r["ticker"]),previous.get(r["ticker"],""),
                      -r["distance_to_ceiling_pct"],r["ticker"]))
    health["selected_for_live_review"]=min(limit,len(ordered))
    return ordered[:limit],dict(health)

def refreshed_cashflow_case(review,quote,now):
    """Use matched primary TTM observations for a current, scoped economic test.
    Do not require a binary catalyst for an ordinary cash-flow thesis. Positive
    sensitivities still need explicit current financing/share reconciliation."""
    from research_intelligence_105 import finite_number
    f=review.get("financials") or {};t=f.get("ttm") or {};b=f.get("balance") or {}
    risk=f.get("financial_risk") or {}
    out={"status":"EVIDENCE_BLOCKED","scenarios":None,"entry_limit":None,"missing_inputs":[]}
    if not f.get("source_document_sha256") or not str(f.get("source_url","")).startswith("https://data.sec.gov/"):
        out["missing_inputs"]=["DATED_PRIMARY_XBRL_SOURCE"];return out
    observed=stamp(f.get("observed_at_utc"))
    if not observed or not timedelta(0)<=now-observed<=timedelta(days=7):
        out["missing_inputs"]=["REFRESH_PRIMARY_FINANCIAL_OBSERVATIONS"];return out
    # Exclude sector-specific cases rather than applying ordinary FCF indiscriminately.
    preview=review.get("valuation_preview") or {}
    if "SECTOR_SPECIFIC_CASH_FLOW_OR_EVENT_SCENARIOS" in (preview.get("missing") or []):
        out["missing_inputs"]=["SECTOR_SPECIFIC_FORWARD_ECONOMICS"];return out
    facts={k:(t.get(k) or {}) for k in ("operating_cash_flow","capex","stock_based_compensation","net_income")}
    cash=b.get("cash") or {};issued=b.get("issued_shares") or {}
    period=facts["operating_cash_flow"].get("period_end")
    if not period or any(not finite_number(v.get("value")) or v.get("period_end")!=period or v.get("currency")!="USD" for v in facts.values()):
        out["missing_inputs"]=["MATCHED_TTM_CFO_CAPEX_SBC_AND_NET_INCOME"];return out
    try:
        if not 0<=(now.date()-datetime.fromisoformat(period).date()).days<=180:raise ValueError()
    except (ValueError,TypeError):
        out["missing_inputs"]=["CURRENT_TTM_PERIOD"];return out
    # SEC cover-page outstanding shares can be dated after fiscal period end.
    # Accept only a close, filed and identity-matched cover-page observation;
    # do not relabel its date or mistake a newer issuance count for period-end shares.
    share_date=issued.get("period_end")
    share_basis="PERIOD_END_REPORTED_SHARES"
    if share_date!=period:
        try:
            delta=(datetime.fromisoformat(share_date).date()-datetime.fromisoformat(period).date()).days
            filed=datetime.fromisoformat(issued["filed"]).date()
            if (0<=delta<=75 and datetime.fromisoformat(share_date).date()<=filed<=now.date()
                    and issued.get("concept") in ("EntityCommonStockSharesOutstanding","CommonStockSharesOutstanding")
                    and issued.get("accession") and issued["accession"] in {
                    x.get("accession") for v in facts.values() for x in (v.get("inputs") or [v])
                    if x.get("period_end")==period and x.get("accession")
                }):
                share_basis="MATCHED_FILING_COVER_PAGE_SHARES"
            else:raise ValueError()
        except (ValueError,TypeError,KeyError):
            out["missing_inputs"]=["RECONCILE_FILED_SHARE_COUNT_DATE_AND_ACCESSION"]
            out["share_date"]=share_date;out["financial_period_end"]=period;out["share_concept"]=issued.get("concept")
            return out
    if (facts["capex"]["value"]<0 or facts["stock_based_compensation"]["value"]<0 or
            not finite_number(issued.get("value")) or issued["value"]<=0):
        out["missing_inputs"]=["POSITIVE_REPORTED_COMMON_SHARES_AND_NONNEGATIVE_COSTS"];return out
    owner=facts["operating_cash_flow"]["value"]-facts["capex"]["value"]-facts["stock_based_compensation"]["value"]
    net=facts["net_income"]["value"]
    shares=max(issued["value"],(risk.get("filed_share_stress") or {}).get("gross_share_count_if_all_outstanding_awards_convert") or 0)
    out.update(financial_source=f["source_url"],financial_hash=f["source_document_sha256"],period_end=period,
        owner_fcf_proxy=owner,reported_net_income=net,share_stress_basis=shares,share_observation_date=share_date,share_observation_basis=share_basis,reported_debt=risk.get("reported_debt_total"),
        reported_cash=cash.get("value"),basis="TTM_CFO_LESS_CAPEX_AND_SBC_PROXY_NOT_FORECAST",
        limitations="Owner cash-flow proxy excludes unknown future commitments, acquisitions and working-capital normalization. No positive entry from historical data alone.")
    # The most optimistic sensitivity allows the higher positive trailing earnings
    # or owner cash flow, not a fabricated forecast. Loss makers need a new thesis.
    if min(owner,net)<=0:
        out["missing_inputs"]=["NORMALIZED_POSITIVE_OWNER_CASHFLOW_AND_EARNINGS_OR_TURNAROUND_THESIS"];return out
    anchor=min(owner,net);upper=max(owner,net)
    values={"bear":anchor*.6/(.18*shares*1.20),"base":anchor/(.12*shares*1.10),
            "bull":upper*1.25/(.08*shares*1.05)}
    out.update(scenarios={k:round(v,4) for k,v in values.items()},
        scenario_only_research_ceiling=round(values["base"]*.85,4),
        assumptions={"cashflow_factors":[.6,1,1.25],"equity_yields":[.18,.12,.08],"extra_share_stress":[.20,.10,.05]},
        status="CURRENT_CASHFLOW_SENSITIVITY_NOT_VALIDATED_ENTRY")
    if usable_quote(quote,"USD",now) and quote["price"]>values["bull"]:
        out["status"]="NO_BUY_ABOVE_ALL_CURRENT_CASHFLOW_SENSITIVITIES"
        return out
    out["missing_inputs"]=["NORMALIZE_FORWARD_OWNER_CASHFLOW_AND_WORKING_CAPITAL",
        "RECONCILE_CURRENT_DEBT_MATURITIES_FINANCING_COMMITMENTS_AND_SHARE_AWARDS"]
    if risk.get("reported_debt_total") is None:out["missing_inputs"].append("EXPLICIT_REPORTED_DEBT_NOT_ZERO")
    return out

def bounded_value_starter(review,current,quote,now):
    """Small, manual-only entry from current primary cash-flow evidence.
    Valuation assumptions remain sensitivities, not forecasts. This is a
    separate value pathway, not a substitute for binary/catalyst economics.
    """
    from research_intelligence_105 import finite_number
    if current.get("status")!="CURRENT_CASHFLOW_SENSITIVITY_NOT_VALIDATED_ENTRY":return None
    if not usable_quote(quote,"USD",now):return None
    f=review.get("financials") or {};risk=f.get("financial_risk") or {}
    cash_record=(f.get("balance") or {}).get("cash") or {}
    owner=current.get("owner_fcf_proxy");debt=current.get("reported_debt");cash=current.get("reported_cash")
    volume=quote.get("median_daily_dollar_volume")
    if not all(finite_number(x) for x in (owner,debt,cash,volume)):return None
    # Proposed conservative policy for A$100 starters: no missing debt,
    # moderate gross leverage, meaningful cash buffer and liquid trading.
    if (owner<=0 or debt<0 or cash<0 or debt>1.5*owner or cash<.5*debt
        or volume<1000000 or cash_record.get("period_end")!=current.get("period_end")
        or cash_record.get("currency")!="USD" or not risk.get("reported_debt_basis")):return None
    share_change=risk.get("issued_vs_annual_weighted_share_change_pct")
    if not finite_number(share_change) or share_change>10:return None
    stress=risk.get("filed_share_stress") or {}
    dilution=stress.get("potential_share_increase_pct")
    if not finite_number(dilution) or dilution<0 or dilution>20:return None
    s=current["scenarios"];bear,base,bull=(s[k] for k in ("bear","base","bull"))
    if not 0<bear<base<=bull:return None
    # Two position-sized risk tiers; preserve the original A$100 route.
    # A smaller A$50 starter can accept greater modeled downside, but
    # must still have positive base economics after estimated round-trip costs.
    # Costs are assumptions, not broker quotes. Actual execution remains manual.
    px=quote["price"]
    ceiling=math.floor(100*min(.75*base,(base+2*bear)/3,bear/.65))/100
    allocation=100
    tier="STANDARD_VALUE"
    if ceiling<=0 or px>ceiling:
        cost_factor=.98
        # >=1.25:1 modeled net base reward to bear loss, >=15% base
        # margin of safety, <=55% modeled bear loss. Total loss is possible.
        ceiling=math.floor(100*min(.85*base,
            cost_factor*(base+1.25*bear)/2.25,
            cost_factor*bear/.45))/100
        allocation=50
        tier="SPECULATIVE_VALUE"
        if ceiling<=0 or px>ceiling:
            return {"disposition":"NO_BUY_ON_CURRENT_VALUE_STARTER_ECONOMICS",
                    "entry_limit":None,"max_aud_allocation":0,
                    "scenario_only_research_ceiling":ceiling,
                    "scenarios":s,"orders_enabled":False,"buy_signal":False,
                    "execution_verified":False,"blockers":[],
                    "next_action":"Reassess at a lower price or material new financial evidence.",
                    "limitations":"Scoped value-strategy rejection; alternative growth or catalyst theses may differ."}
    return {"disposition":"CONDITIONAL_ENTRY","entry_limit":ceiling,
            "max_aud_allocation":allocation,"scenarios":s,
            "risk_tier":tier,"assumed_round_trip_cost_fraction":.02,
            "net_aud_scenario_pnl_before_tax":{k:round(allocation*(.98*v/px-1),2) for k,v in s.items()},
            "strategy":"BOUNDED_PRIMARY_CASHFLOW_VALUE_STARTER",
            "execution_status":"MANUAL_BROKER_AND_MATERIAL_NEWS_CONFIRMATION_REQUIRED",
            "remaining_trial_capital_verified":False,"orders_enabled":False,
            "buy_signal":False,"execution_verified":False,"severe_loss_possible":True,
            "upside_downside_pct":{k:round(100*(v/px-1),2) for k,v in s.items()},
            "exit_plan":"Review at base scenario value or the next quarterly filing, whichever comes first.",
            "invalidation":"Cancel if cash conversion, debt, dilution or material issuer news undermines the modeled thesis.",
            "blockers":["MANUAL_CURRENT_PRICE_SPREAD_FEES_FX_AND_REMAINING_CAPITAL",
                        "CHECK_POST_FILING_FINANCING_DISTRESS_AND_MATERIAL_NEWS"],
            "limitations":"Conditional small value starter only. TTM anchor and stressed scenarios are not a forecast; financing commitments and post-filing changes require manual confirmation. No automatic orders or assumed fills.",
            "next_action":"Confirm current quote and no thesis-invalidating news; enter only at or below the limit if all manual checks pass."}


def assess_global_candidate(lead,quote,now,packet=None,refreshed=None):
    """Allow actual reviewed economics to produce a conditional entry, not a
    historical model alone. Current quote above research ceiling is scoped rejection."""
    from catalyst_quality_102 import reviewed_decision
    from research_intelligence_105 import decision_plan
    out=dict(lead,disposition="EVIDENCE_BLOCKED",entry_limit=None,buy_signal=False,
             orders_enabled=False,execution_verified=False,checked_at_utc=now.isoformat())
    if not usable_quote(quote,lead["currency"],now):
        out["blockers"]=["TIMESTAMPED_SAME_CURRENCY_QUOTE"];return out
    px=quote["price"];out.update(price=px,quote_at_utc=quote["as_of_utc"],quote_source=quote["source_url"])
    primary=reviewed_global_case(lead["ticker"],quote,now)
    if primary and primary["disposition"].startswith("NO_BUY"):
        out.update(disposition=primary["disposition"],blockers=[],reviewed_primary_case=primary)
        return out
    if primary:out["reviewed_primary_case"]=primary
    d=reviewed_decision(packet,lead["ticker"],quote,now)
    refreshed=refreshed or {}
    live_decision=refreshed.get("decision") or {}
    if (refreshed.get("ticker")==lead["ticker"] and live_decision.get("financial_validation_status")=="REVIEWED_FINANCIAL_SCENARIO_NOT_EXECUTION"
            and (refreshed.get("financials") or {}).get("source_document_sha256") and not d.get("conditional_research_limit")):
        d=live_decision
    p=decision_plan({"ticker":lead["ticker"],"quote":quote,"decision":d},now)
    if p["disposition"] in ("CONDITIONAL_ENTRY","NO_BUY_ABOVE_REVIEWED_LIMIT"):
        out.update(disposition=p["disposition"],entry_limit=p["entry_limit"],decision_plan=p,blockers=p["blockers"])
    else:
        current=refreshed_cashflow_case(refreshed,quote,now) if refreshed.get("ticker")==lead["ticker"] else None
        if current:
            out["current_cashflow_review"]=current
            if str(current.get("status","")).startswith("NO_BUY"):
                out.update(disposition=current["status"],blockers=[],next_action="Reassess on material new earnings or forward cash-flow evidence.")
                return out
            starter=bounded_value_starter(refreshed,current,quote,now)
            if starter:
                out.update(starter,decision_plan=starter.copy())
                return out
        if px>lead["scenario_only_research_ceiling"]:
            out.update(disposition="NO_BUY_ABOVE_HISTORICAL_RESEARCH_CEILING",blockers=[])
        else:
            out["blockers"]=list(dict.fromkeys((current or {}).get("missing_inputs",[]) or (d.get("blockers") or [])+["CURRENT_CAPITAL_STRUCTURE_AND_FORWARD_THESIS_REVIEW"]))
            out["next_action"]=out["blockers"][0] if out["blockers"] else "COMPLETE_PRIMARY_RISK_REVIEW"
    return out
