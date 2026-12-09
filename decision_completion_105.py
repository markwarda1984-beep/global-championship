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

def global_model_candidates(root,now,excluded=(),limit=3,previous=None):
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
    ordered=sorted(candidates.values(),key=lambda r:(previous.get(r["ticker"],""),
                      -r["distance_to_ceiling_pct"],r["ticker"]))
    health["selected_for_live_review"]=min(limit,len(ordered))
    return ordered[:limit],dict(health)

def assess_global_candidate(lead,quote,now,packet=None):
    """Allow actual reviewed economics to produce a conditional entry, not a
    historical model alone. Current quote above research ceiling is scoped rejection."""
    from catalyst_quality_102 import reviewed_decision
    from research_intelligence_105 import decision_plan
    out=dict(lead,disposition="EVIDENCE_BLOCKED",entry_limit=None,buy_signal=False,
             orders_enabled=False,execution_verified=False,checked_at_utc=now.isoformat())
    if not usable_quote(quote,lead["currency"],now):
        out["blockers"]=["TIMESTAMPED_SAME_CURRENCY_QUOTE"];return out
    px=quote["price"];out.update(price=px,quote_at_utc=quote["as_of_utc"],quote_source=quote["source_url"])
    d=reviewed_decision(packet,lead["ticker"],quote,now)
    p=decision_plan({"quote":quote,"decision":d},now)
    if p["disposition"] in ("CONDITIONAL_ENTRY","NO_BUY_ABOVE_REVIEWED_LIMIT"):
        out.update(disposition=p["disposition"],entry_limit=p["entry_limit"],decision_plan=p,blockers=p["blockers"])
    elif px>lead["scenario_only_research_ceiling"]:
        out.update(disposition="NO_BUY_ABOVE_HISTORICAL_RESEARCH_CEILING",blockers=[])
    else:
        out["blockers"]=list(dict.fromkeys((d.get("blockers") or [])+
          ["CURRENT_CAPITAL_STRUCTURE_AND_FORWARD_THESIS_REVIEW"]))
    return out
