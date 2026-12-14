import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from decision_completion_105 import reviewed_forward_case, global_model_candidates, assess_global_candidate

NOW=datetime(2026,12,9,6,tzinfo=timezone.utc)
def quote(price,currency="USD"):
    return {"price":price,"currency":currency,"source_url":"https://example.com/quote","as_of_utc":NOW.isoformat()}

class DecisionCompletionTests(unittest.TestCase):
    def test_reviewed_cases_have_explicit_economics_no_invented_entry(self):
        mu=reviewed_forward_case("MU",quote(665.15),NOW)
        self.assertEqual(mu["status"],"NO_BUY_ON_NORMALIZED_CYCLE_MODEL")
        self.assertAlmostEqual(mu["assumptions"]["base_eps"],17.006)
        self.assertAlmostEqual(mu["scenarios"]["base"],204.072)
        smci=reviewed_forward_case("SMCI",quote(22.34),NOW)
        self.assertEqual(smci["status"],"NO_BUY_ON_CASH_CONVERSION_THESIS")
        self.assertEqual(smci["financial_context"]["quarter_simple_fcf"],-475600000)
        self.assertEqual(smci["financial_context"]["preferred_conversion_share_range"],[130686000,156819750])
        for r in (mu,smci):
            self.assertIsNone(r["entry_limit"])
            self.assertFalse(r["buy_signal"])
            self.assertFalse(r["orders_enabled"])
    def test_expired_or_wrong_currency_cannot_reject_current_quote(self):
        self.assertEqual(reviewed_forward_case("MU",quote(665,"AUD"),NOW)["status"],"EVIDENCE_BLOCKED")
        self.assertEqual(reviewed_forward_case("MU",quote(665),NOW+timedelta(days=30))["blockers"],["REFRESH_PRIMARY_FORWARD_CASE"])
    def test_global_models_rank_beyond_legacy_and_preserve_rotation(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); folder=root/"reports/global";folder.mkdir(parents=True)
            def model(t,px):
                return {"ticker":t,"historical_model":{"counts_toward_supported_coverage":True,"scenarios":{"bear":6,"base":10,"bull":15},
                        "price":px,"currency":"USD","financial_observed_utc":NOW.isoformat(),"source_url":"https://data.sec.gov/a",
                        "evidence_hash_sha256":"a"*64}}
            (folder/"valuation_recovery.json").write_text(json.dumps({"published_at_utc":NOW.isoformat(),"parts":["valuation_recovery.000.json","../bad.json"]}))
            (folder/"valuation_recovery.000.json").write_text(json.dumps({"rows":[model("NEW",4),model("OTHER",5),model("OLD",3),model("EXPENSIVE",20)]}))
            leads,health=global_model_candidates(root,NOW,excluded={"OLD"},limit=1,previous={"NEW":"2026-12-09"})
            self.assertEqual(leads[0]["ticker"],"OTHER")
            self.assertEqual(health["unique_candidates_within_research_ceiling"],2)
            self.assertEqual(health["parts_failed"],1)
            self.assertIsNone(assess_global_candidate(leads[0],quote(5),NOW)["entry_limit"])
            self.assertEqual(assess_global_candidate(leads[0],quote(9),NOW)["disposition"],"NO_BUY_ABOVE_HISTORICAL_RESEARCH_CEILING")
    def test_manual_packet_can_convert_without_automatic_orders(self):
        from unittest.mock import patch
        lead={"ticker":"NEW","currency":"USD","scenario_only_research_ceiling":8}
        d={"classification":"CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED","conditional_research_limit":7,
           "currency":"USD","scenarios":{"bear":4,"base":10,"bull":15},"max_aud_allocation":100,
           "exit_plan":"Reassess at fair value","invalidation":"Cash conversion falls","blockers":["CONFIRM_BROKER_COSTS"]}
        with patch("catalyst_quality_102.reviewed_decision",return_value=d):
            out=assess_global_candidate(lead,quote(6),NOW,{})
        self.assertEqual(out["disposition"],"CONDITIONAL_ENTRY")
        self.assertEqual(out["entry_limit"],7)
        self.assertFalse(out["orders_enabled"])
        self.assertFalse(out["execution_verified"])

    def test_new_current_issuer_cases_resolve_without_manual_packet(self):
        from decision_completion_105 import reviewed_global_case
        cases=(("CAL",8.74,"NO_BUY_ON_NORMALIZED_CASH_CONVERSION"),
               ("FLO",4.395,"NO_BUY_ABOVE_CURRENT_EARNINGS_RESEARCH_CEILING"),
               ("JBI",3.63,"NO_BUY_ABOVE_CURRENT_EARNINGS_RESEARCH_CEILING"))
        for ticker,price,status in cases:
            d=reviewed_global_case(ticker,quote(price),NOW)
            self.assertEqual(d["disposition"],status)
            self.assertIsNone(d["entry_limit"])
            self.assertEqual(set(d["scenarios"]),{"bear","base","bull"})
            self.assertFalse(d["orders_enabled"])
        cal=reviewed_global_case("CAL",quote(8.74),NOW)
        self.assertEqual(cal["financial_context"]["ytd_cashflow_excluding_tariff_refunds_and_interest"],-12539000)
        jbi=reviewed_global_case("JBI",quote(3.63),NOW)
        self.assertEqual(jbi["financial_context"]["ttm_reported_fcf"],105700000)
        self.assertIsNone(reviewed_global_case("JBI",quote(3.63),NOW+timedelta(days=30)))

    def test_current_matched_ttm_data_can_reject_but_not_invent_positive_entry(self):
        from decision_completion_105 import refreshed_cashflow_case
        def fact(value):return {"value":value,"currency":"USD","period_end":"2026-09-30"}
        row={"financials":{"source_url":"https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
             "source_document_sha256":"a"*64,"observed_at_utc":NOW.isoformat(),
             "ttm":{"operating_cash_flow":fact(50e6),"capex":fact(15e6),"stock_based_compensation":fact(5e6),"net_income":fact(25e6)},
             "balance":{"issued_shares":fact(100e6),"cash":fact(10e6)},"financial_risk":{}}}
        expensive=refreshed_cashflow_case(row,quote(10),NOW)
        self.assertEqual(expensive["status"],"NO_BUY_ABOVE_ALL_CURRENT_CASHFLOW_SENSITIVITIES")
        self.assertEqual(expensive["owner_fcf_proxy"],30e6)
        cheap=refreshed_cashflow_case(row,quote(1),NOW)
        self.assertIsNone(cheap["entry_limit"])
        self.assertIn("EXPLICIT_REPORTED_DEBT_NOT_ZERO",cheap["missing_inputs"])
        for v in row["financials"]["ttm"].values():
            v["inputs"]=[{"period_end":"2026-09-30","accession":"filing-A"}]
        issued=row["financials"]["balance"]["issued_shares"]
        issued.update(period_end="2026-11-05",filed="2026-11-06",concept="EntityCommonStockSharesOutstanding",accession="filing-A")
        covered=refreshed_cashflow_case(row,quote(10),NOW)
        self.assertEqual(covered["status"],"NO_BUY_ABOVE_ALL_CURRENT_CASHFLOW_SENSITIVITIES")
        issued["accession"]="unmatched-filing"
        self.assertNotEqual(refreshed_cashflow_case(row,quote(10),NOW)["status"],"NO_BUY_ABOVE_ALL_CURRENT_CASHFLOW_SENSITIVITIES")
        issued["period_end"]="2026-09-30"
        row["financials"]["ttm"].pop("stock_based_compensation")
        self.assertEqual(refreshed_cashflow_case(row,quote(10),NOW)["missing_inputs"],["MATCHED_TTM_CFO_CAPEX_SBC_AND_NET_INCOME"])

    def test_first_global_cases_do_not_convert_distress_to_false_buys(self):
        from decision_completion_105 import reviewed_global_case
        expected={"CABO":("NO_BUY_PENDING_DEBT_RESTRUCTURING",1.72),
                  "MED":("NO_BUY_ABOVE_ASSET_BACKED_RESEARCH_CEILING",10.56),
                  "WU":("NO_BUY_ABOVE_CASHFLOW_RESEARCH_CEILING",6.18)}
        for t,(status,p) in expected.items():
            case=reviewed_global_case(t,quote(p),NOW)
            self.assertEqual(case["disposition"],status)
            self.assertIsNone(case["entry_limit"])
            self.assertFalse(case["buy_signal"])
            self.assertFalse(case["orders_enabled"])
        self.assertIsNone(reviewed_global_case("CABO",quote(1.72),NOW+timedelta(days=7)))
        self.assertAlmostEqual(reviewed_global_case("WU",quote(6.18),NOW)["financial_context"]["ttm_simple_fcf"],276200000)
        self.assertEqual(reviewed_global_case("MED",quote(10.56),NOW)["financial_context"]["liquid_assets_less_all_reported_liabilities"],113048000)

    def test_bounded_primary_starter_converts_without_manual_packet(self):
        from unittest.mock import patch
        def fact(value):return {"value":value,"currency":"USD","period_end":"2026-09-30"}
        review={"ticker":"NEW","financials":{
            "source_url":"https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
            "source_document_sha256":"a"*64,"observed_at_utc":NOW.isoformat(),
            "ttm":{"operating_cash_flow":fact(50e6),"capex":fact(15e6),
                   "stock_based_compensation":fact(5e6),"net_income":fact(25e6)},
            "balance":{"issued_shares":fact(100e6),"cash":fact(15e6)},
            "financial_risk":{"reported_debt_total":10e6,"reported_debt_basis":"MATCHED_CURRENT_AND_NONCURRENT_DEBT_COMPONENTS",
                              "issued_vs_annual_weighted_share_change_pct":2,
                              "filed_share_stress":{"gross_share_count_if_all_outstanding_awards_convert":110e6,
                                                    "potential_share_increase_pct":10}}}}
        lead={"ticker":"NEW","currency":"USD","scenario_only_research_ceiling":.60}
        q=dict(quote(.70),median_daily_dollar_volume=2e6)
        with patch("catalyst_quality_102.reviewed_decision",return_value={}):
            out=assess_global_candidate(lead,q,NOW,refreshed=review)
            self.assertEqual(out["disposition"],"CONDITIONAL_ENTRY")
            self.assertEqual(out["strategy"],"BOUNDED_PRIMARY_CASHFLOW_VALUE_STARTER")
            self.assertEqual(out["max_aud_allocation"],100)
            self.assertGreaterEqual(out["entry_limit"],q["price"])
            self.assertFalse(out["buy_signal"])
            self.assertFalse(out["orders_enabled"])
            self.assertFalse(out["execution_verified"])
            self.assertFalse(out["remaining_trial_capital_verified"])
            for bad in (dict(q,median_daily_dollar_volume=1000),dict(q,price=3),
                        dict(q,as_of_utc=(NOW-timedelta(days=2)).isoformat())):
                self.assertNotEqual(assess_global_candidate(lead,bad,NOW,refreshed=review)["disposition"],"CONDITIONAL_ENTRY")
            # A price that fails the strict A$100 route but passes the
            # smaller A$50 modeled risk tier is not silently blocked.
            small=assess_global_candidate(lead,dict(q,price=1.05),NOW,refreshed=review)
            self.assertEqual(small["disposition"],"CONDITIONAL_ENTRY")
            self.assertEqual(small["max_aud_allocation"],50)
            self.assertEqual(small["risk_tier"],"SPECULATIVE_VALUE")
            self.assertGreater(small["net_aud_scenario_pnl_before_tax"]["base"],0)
            self.assertFalse(small["orders_enabled"])
            above=assess_global_candidate(lead,dict(q,price=1.5),NOW,refreshed=review)
            self.assertEqual(above["disposition"],"NO_BUY_ON_CURRENT_VALUE_STARTER_ECONOMICS")
            self.assertIsNone(above["entry_limit"])
            risk=review["financials"]["financial_risk"]
            for debt in (None,100e6):
                risk["reported_debt_total"]=debt
                self.assertNotEqual(assess_global_candidate(lead,q,NOW,refreshed=review)["disposition"],"CONDITIONAL_ENTRY")
            risk["reported_debt_total"]=10e6
            risk["filed_share_stress"]["potential_share_increase_pct"]=30
            self.assertNotEqual(assess_global_candidate(lead,q,NOW,refreshed=review)["disposition"],"CONDITIONAL_ENTRY")

