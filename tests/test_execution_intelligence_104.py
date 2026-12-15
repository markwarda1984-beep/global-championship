import unittest
from datetime import datetime,timezone,timedelta
from execution_intelligence_104 import observed_crossing, completion, replay, priority_key

class Execution104Tests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,3,5,tzinfo=timezone.utc)
        self.rule=(40,"<","USD")
    def quote(self,price,minutes=0,currency="USD"):
        return {"price":price,"currency":currency,"as_of_utc":(self.now-timedelta(minutes=minutes)).isoformat(),"source_url":"https://example.test"}
    def test_crossing_is_persistent_and_strict(self):
        a,status=observed_crossing({},self.quote(40,2),self.rule,self.now)
        self.assertEqual(status,"ABOVE_LIMIT")
        b,status=observed_crossing(a,self.quote(39,1),self.rule,self.now)
        self.assertEqual(status,"CROSSED_INTO_REVIEW")
        c,status=observed_crossing(b,self.quote(38,1),self.rule,self.now)
        self.assertEqual(status,"DUPLICATE_OR_OUT_OF_ORDER")
        self.assertEqual(c,b)
        c,status=observed_crossing(b,self.quote(41),self.rule,self.now)
        self.assertEqual(status,"CROSSED_ABOVE_LIMIT")
        self.assertEqual(c["last_crossing"],b["last_crossing"])
    def test_stale_wrong_currency_and_missing_do_not_reset(self):
        a,_=observed_crossing({},self.quote(41,2),self.rule,self.now)
        for q in (self.quote(30,1500),self.quote(30,1,"AUD"),{},self.quote(float("nan"),1)):
            b,status=observed_crossing(a,q,self.rule,self.now)
            self.assertEqual(a,b)
            self.assertEqual(status,"MISSING_STALE_OR_UNVERIFIED_SAMPLE")
    def test_research_preview_is_not_validated(self):
        row={"ticker":"TEST","quote":self.quote(4),"decision":{"conditional_research_limit":5},"financials":{}}
        d=completion(row,self.now)
        self.assertEqual(d["decision"],"NO_ENTRY_EVIDENCE_BLOCKED")
        self.assertIsNone(d["validated_entry_limit"])
        self.assertFalse(d["buy_signal"])
    def test_earliest_verified_event_priority(self):
        early={"ticker":"Z","outside_original_200":True,"catalyst":{"validation_status":"REVIEWED_PRIMARY_EVENT","event_date":"2026-12-12"}}
        late={"ticker":"A","outside_original_200":True,"catalyst":{"validation_status":"REVIEWED_PRIMARY_EVENT","event_date":"2026-12-22"}}
        self.assertLess(priority_key(early,self.now),priority_key(late,self.now))
    def test_replay_includes_loss_not_fake_profit(self):
        def r(px,minutes):
            q=self.quote(px,minutes)
            return dict(ticker="TEST",observed_at_utc=q["as_of_utc"],quote_at_utc=q["as_of_utc"],price=px,currency="USD",decision="RESEARCH_REQUIRED")
        out=replay([r(10,2),r(8,1)])
        self.assertEqual(out[0]["observed_change_pct"],-20)
        self.assertIsNone(out[0]["actual_return"])

    def test_historical_breach_survives_recovered_quote_and_missing_next_report(self):
        import tempfile,json
        from pathlib import Path
        from execution_intelligence_104 import run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            bridge=root/"reports/bridge"
            bridge.mkdir(parents=True)
            path=bridge/"priority_quotes_001.json"
            path.write_text(json.dumps({"rows":[{"ticker":"HPE","currency":"USD","price":46,
                "daily_bar_source":{"low_30d":37.04,"quote_date":"2026-12-02",
                "low_basis":"UNADJUSTED_DAILY_INTRADAY_LOW"}}]}))
            a=run(root,self.now,offline=True)
            self.assertEqual(len(a["historical_breaches"]),1)
            breach=next(iter(a["historical_breaches"].values()))
            self.assertEqual(breach["lowest_observed"],37.04)
            self.assertIsNone(breach["exact_crossing_time"])
            self.assertFalse(breach["execution_verified"])
            self.assertEqual(a["new_threshold_events"],[])
            path.unlink()
            b=run(root,self.now+timedelta(hours=1),offline=True)
            self.assertEqual(a["historical_breaches"],b["historical_breaches"])

    def test_105_interval_recovery_and_duplicate_suppression(self):
        from research_intelligence_105 import interval_events
        t=(self.now-timedelta(minutes=10)).timestamp()
        p={"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"},"timestamp":[t],
            "indicators":{"quote":[{"low":[37],"high":[43],"close":[42]}]}}]}}
        state,events=interval_events(p,"HPE","USD",self.now)
        self.assertEqual(len(events),1)
        self.assertTrue(events[0]["recovered_by_close"])
        self.assertFalse(events[0]["execution_verified"])
        _,again=interval_events(p,"HPE","USD",self.now,state)
        self.assertEqual(again,[])
    def test_105_calendars_and_break_even(self):
        from research_intelligence_105 import calendars,binary_break_even
        c={"ticker":"TEST","event_date":"2026-12-17","validation_status":"REVIEWED_PRIMARY_EVENT","source_url":"https://example.test"}
        out=calendars([c,c],self.now)
        self.assertEqual(len(out["7"]),0)
        self.assertEqual(len(out["14"]),1)
        self.assertAlmostEqual(binary_break_even(10,5,20,1),.4)
        self.assertIsNone(binary_break_even(10,12,20))

    def test_105_empty_bars_force_provider_failover(self):
        from research_intelligence_105 import interval_events
        with self.assertRaisesRegex(ValueError,"NO_VALID_COMPLETED"):
            interval_events({"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"}}]}},"HPE","USD",self.now)

    def test_105_prior_breach_recovery_is_reported(self):
        from research_intelligence_105 import interval_events
        t=(self.now-timedelta(minutes=10)).timestamp()
        payload={"chart":{"result":[{"meta":{"symbol":"HPE","currency":"USD"},"timestamp":[t],
            "indicators":{"quote":[{"low":[41],"high":[43],"close":[42]}]}}]}}
        prior={"cursor":(self.now-timedelta(minutes=15)).isoformat(),"states":{"40":True}}
        state,events=interval_events(payload,"HPE","USD",self.now,prior)
        self.assertEqual(events[0]["status"],"INTERVAL_RECOVERY_REVIEW")
        self.assertFalse(state["states"]["40"])

    def test_105_missing_validated_limit_is_explicit(self):
        q=dict(self.quote(4),bid=3.99,ask=4.01)
        decision=completion({"ticker":"TEST","quote":q,"decision":{},"financials":{"source_document_sha256":"test"}},self.now)
        self.assertIn("VALIDATED_ENTRY_LIMIT_NOT_AVAILABLE",decision["blockers"])
        self.assertFalse(decision["buy_signal"])

    def test_105_interval_history_persists_offline(self):
        import tempfile,json
        from pathlib import Path
        from execution_intelligence_104 import run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"reports/execution_104/execution_intelligence_104.json"
            path.parent.mkdir(parents=True)
            event={"ticker":"HPE","status":"INTERVAL_REVIEW_BREACH","execution_verified":False}
            path.write_text(json.dumps({"interval_event_history":[event]}))
            report=run(root,self.now,offline=True)
            self.assertEqual(len(report["interval_event_history"]),1)
            self.assertEqual({k:v for k,v in report["interval_event_history"][0].items() if k!="event_id"},event)
            self.assertTrue(report["interval_event_history"][0]["event_id"])
            self.assertIn("DUG.AX",[a["ticker"] for a in report["audit_summary"]])
            self.assertFalse(report["valuation_completion_required"])

    def test_105_ttm_bridge_requires_comparable_ytd(self):
        from research_intelligence_105 import ttm_bridge
        def fact(start,end,value,kind):
            return dict(period_start=start,period_end=end,filed=end,accession="fixture",value=value,period_type=kind,currency="USD",concept="cashflow")
        a=fact("2025-01-01","2025-12-31",100,"ANNUAL")
        b=fact("2026-01-01","2026-09-30",90,"NINE_MONTH_YTD")
        c=fact("2025-01-01","2025-09-30",60,"NINE_MONTH_YTD")
        self.assertEqual(ttm_bridge({"operating_cash_flow":[a,b,c]},self.now)["operating_cash_flow"]["value"],130)
        self.assertEqual(ttm_bridge({"operating_cash_flow":[a,b,dict(c,currency="AUD")]},self.now),{})
    def test_105_no_buy_above_reviewed_limit_without_broker_fill(self):
        from research_intelligence_105 import decision_plan
        d={"classification":"CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED","conditional_research_limit":5,
           "currency":"USD","scenarios":{"bear":2,"base":8,"bull":12},"exit_plan":"review event","invalidation":"failed event",
           "max_aud_allocation":150}
        p=decision_plan({"quote":self.quote(6),"decision":d},self.now)
        self.assertEqual(p["disposition"],"NO_BUY_ABOVE_REVIEWED_LIMIT")
        self.assertFalse(p["buy_signal"])
        self.assertFalse(p["remaining_trial_capital_verified"])
        self.assertEqual(decision_plan({"quote":self.quote(4),"decision":d},self.now)["disposition"],"CONDITIONAL_ENTRY")
        self.assertEqual(decision_plan({"quote":self.quote(4,30),"decision":d},self.now)["disposition"],"EVIDENCE_BLOCKED")
    def test_asx_parcel_blocks_execution_without_discarding_economics(self):
        from research_intelligence_105 import decision_plan
        d={"classification":"CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED","conditional_research_limit":5,
           "currency":"AUD","scenarios":{"bear":2,"base":8,"bull":12},"exit_plan":"review event",
           "invalidation":"failed event","max_aud_allocation":300}
        q=dict(self.quote(4),currency="AUD")
        result=decision_plan({"ticker":"TEST.AX","quote":q,"decision":d},self.now)
        self.assertEqual(result["disposition"],"BLOCKED_ASX_INITIAL_PARCEL")
        self.assertEqual(result["economic_disposition"],"CONDITIONAL_ENTRY")
        self.assertEqual(result["entry_limit"],5)
        self.assertFalse(result["orders_enabled"])
        self.assertFalse(result["buy_signal"])
        self.assertIn("ASX_INITIAL_PARCEL_EXCEEDS_POSITION_CAP",result["blockers"])
        self.assertEqual(decision_plan({"ticker":"TEST.AX","quote":dict(q,price=6),"decision":d},self.now)["disposition"],"NO_BUY_ABOVE_REVIEWED_LIMIT")

    def test_non_imminent_asx_does_not_displace_feasible_market(self):
        from execution_intelligence_104 import focus_order
        rows=[{"ticker":"ASX.AX","outside_original_200":True},
              {"ticker":"US1"},{"ticker":"US2"},{"ticker":"US3"}]
        self.assertEqual([r["ticker"] for r in focus_order(rows,{},self.now)[:3]],["US1","US2","US3"])
        self.assertEqual(len(focus_order(rows,{},self.now)),4)
        rows[0]["catalyst"]={"validation_status":"REVIEWED_PRIMARY_EVENT",
            "event_date":self.now.date().isoformat()}
        self.assertIn("ASX.AX",[r["ticker"] for r in focus_order(rows,{},self.now)[:3]])

    def test_rotate_one_overdue_without_displacing_imminent(self):
        from execution_intelligence_104 import focus_order
        def row(ticker,day):
            return {"ticker":ticker,"outside_original_200":True,
                    "catalyst":{"validation_status":"REVIEWED_PRIMARY_EVENT","event_date":day},
                    "financials":{"source_document_sha256":"a"*64},"quote":{"price":4}}
        rows=[row("A","2026-12-06"),row("B","2026-12-20"),row("C","2026-12-27"),row("D","2026-12-29")]
        past=(self.now-timedelta(hours=2)).isoformat()
        prior={"priority_decisions":[{"ticker":t,"decision":"NO_ENTRY_EVIDENCE_BLOCKED","review_due_utc":past} for t in ("A","B")]}
        self.assertEqual([r["ticker"] for r in focus_order(rows,prior,self.now)[:3]],["A","D","C"])
        self.assertEqual(len({r["ticker"] for r in focus_order(rows,prior,self.now)}),4)
    def test_conditional_manual_limit_with_dated_provider_reference(self):
        from research_intelligence_105 import decision_plan
        d={"classification":"CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED","conditional_research_limit":5,
           "currency":"USD","scenarios":{"bear":2,"base":8,"bull":12},"exit_plan":"review event",
           "invalidation":"failed event","max_aud_allocation":100}
        q=dict(self.quote(4,180),session="REGULAR_MARKET_PROVIDER_SAMPLE_NOT_EXECUTABLE")
        p=decision_plan({"quote":q,"decision":d},self.now)
        self.assertEqual(p["disposition"],"CONDITIONAL_ENTRY")
        self.assertEqual(p["quote_basis"],"RECENT_REFERENCE_MANUAL_REFRESH_REQUIRED")
        self.assertFalse(p["buy_signal"])
        self.assertFalse(p["orders_enabled"])
        self.assertEqual(decision_plan({"quote":dict(q,as_of_utc=(self.now-timedelta(hours=25)).isoformat()),"decision":d},self.now)["disposition"],"EVIDENCE_BLOCKED")
    def test_105_cashflow_unknown_debt_not_zero(self):
        from research_intelligence_105 import financial_risk
        def f(v):return {"value":v,"currency":"USD","period_end":"2026-09-30"}
        risk=financial_risk({"ttm":{"operating_cash_flow":f(-20),"capex":f(10)},"balance":{"cash":f(60)}})
        self.assertEqual(risk["cash_only_burn_months"],24)
        self.assertIsNone(risk["reported_net_debt"])
    def test_105_kraken_committed_bars_and_pair_validation(self):
        from research_intelligence_105 import kraken_chart
        p={"error":[],"result":{"XXBTZUSD":[[1,"4","6","3","5"],[2,"5","7","4","6"]],"last":2}}
        self.assertEqual(kraken_chart(p)["chart"]["result"][0]["timestamp"],[1])
        with self.assertRaises(ValueError):kraken_chart({"result":{"XBTJPY":[]}})

    def test_105_intrinsic_gate_reuses_validated_not_provisional_model(self):
        from research_intelligence_105 import intrinsic_decision
        r={"ticker":"TEST","currency":"USD","entry_limit":5,"entry_status":"PRIMARY_INPUTS_VALIDATED_FORECASTS_HYPOTHETICAL",
           "historical":{"status":"PRIMARY_INPUTS_RECONCILED_FORECASTS_HYPOTHETICAL","scenarios":{"bear":2,"base":8,"bull":12}},
           "sources":{"historical_url":"https://example.test","historical_hash":"a"*64}}
        p=intrinsic_decision(r,self.quote(6),self.now)
        self.assertEqual(p["disposition"],"NO_BUY_ABOVE_REVIEWED_LIMIT")
        self.assertEqual(intrinsic_decision(r,self.quote(4),self.now)["disposition"],"CONDITIONAL_ENTRY")
        self.assertEqual(intrinsic_decision(r,self.quote(4,1500),self.now)["disposition"],"EVIDENCE_BLOCKED")
        self.assertFalse(p["buy_signal"])
        self.assertEqual(intrinsic_decision(dict(r,entry_status="PREVIEW"),self.quote(4),self.now)["disposition"],"EVIDENCE_BLOCKED")


    def test_105_learning_uses_recorded_detection_before_journal_write(self):
        from decision_learning_103 import learning_metrics
        first=self.now-timedelta(days=1)
        journal=[]
        for m,px in [(30,10),(10,9)]:
            observed=self.now-timedelta(minutes=m)
            journal.append(dict(ticker="TEST",observed_at_utc=observed.isoformat(),first_detected_at_utc=first.isoformat(),
                quote_at_utc=(observed-timedelta(minutes=1)).isoformat(),price=px,currency="USD",decision="RESEARCH_REQUIRED"))
        metrics,changes=learning_metrics(journal,self.now)
        self.assertEqual(metrics["negative_price_changes"],1)
        self.assertEqual(changes[0]["price_change_pct"],-10)
        self.assertIsNone(metrics["actual_investment_returns"])

    def test_priority_refresh_is_bounded_and_reports_missing(self):
        from execution_intelligence_104 import refresh_priority_candidates
        rows=[{"ticker":t,"financials":{"cik":i+1}} for i,t in enumerate(("A","A","B","C","D"))]
        def fake(root,selected,directory,now,**kw):
            self.assertEqual([r["ticker"] for r in selected],["A","B","C"])
            self.assertTrue(kw["focused"])
            self.assertEqual(directory["1"]["ticker"],"A")
            return [dict(selected[0],new=True)],[],[],{},[]
        got,health=refresh_priority_candidates(None,rows,self.now,fake)
        self.assertTrue(got["A"]["new"])
        self.assertEqual(health["status"],"PARTIAL")
        self.assertEqual(health["missing_tickers"],["B","C"])
        def fail(*args,**kw):raise RuntimeError("offline")
        got,health=refresh_priority_candidates(None,rows,self.now,fail)
        self.assertEqual(got,{})
        self.assertEqual(health["status"],"FAILED_PRIOR_RESEARCH_RETAINED")

    def test_funding_observations_do_not_infer_zero_or_double_count(self):
        from research_intelligence_105 import financial_risk
        def f(v,c=None):
            return {"value":v,"currency":"USD","period_end":"2026-09-30","concept":c}
        data={"ttm":{"operating_cash_flow":f(-20),"capex":f(10)},
              "balance":{"cash":f(60),"short_term_investments":f(90,"ShortTermInvestments"),
                         "debt_total":f(50,"LongTermDebt"),"debt_current":f(20),"debt_noncurrent":f(30)}}
        risk=financial_risk(data)
        self.assertEqual(risk["reported_debt_total"],50)
        self.assertEqual(risk["reported_net_debt"],-10)
        self.assertEqual(risk["reported_cash_plus_short_term_investments"],150)
        self.assertEqual(risk["liquid_assets_fcf_burn_months"],60)
        data["balance"]["short_term_investments"]=f(90,"CurrentFinancialAssets")
        self.assertNotIn("reported_cash_plus_short_term_investments",financial_risk(data))

    def test_price_implied_cashflow_requires_dated_shares_and_quote(self):
        from research_intelligence_105 import catalyst_economics_hurdle
        f={"balance":{"issued_shares":{"value":100,"period_end":"2026-09-30","accession":"fixture"}},
           "financial_risk":{"ttm_free_cash_flow":-50},"source_document_sha256":"a"*64}
        row={"quote":self.quote(10),"financials":f}
        h=catalyst_economics_hurdle(row,self.now)
        self.assertEqual(h["market_cap"],1000)
        self.assertEqual(h["assumption_sensitivities"]["10"]["gap_vs_observed_ttm_fcf"],150)
        self.assertIsNone(h["entry_limit"])
        self.assertFalse(h["buy_signal"])
        self.assertIsNone(catalyst_economics_hurdle(dict(row,quote=self.quote(10,1500)),self.now)["market_cap"])

    def test_reviewed_balance_corrections_require_matching_anchors(self):
        from research_intelligence_105 import reconcile_reviewed_balance
        p="2026-09-30";a="0000000012-26-000001"
        def f(v):return dict(value=v,currency="USD",period_end=p,accession=a)
        fin={"cik":12,"balance":{"cash":f(100),"liabilities":f(200),"debt_total":f(1)},"ttm":{}}
        rec=dict(cik=12,period_end=p,filed="2026-11-01",accession=a,currency="USD",cash=100,total_liabilities=200,short_term_investments=500,long_term_investments=50,debt_current=25,debt_noncurrent=73,debt_principal=100,source_url="https://www.sec.gov/Archives/edgar/data/12/000000001226000001/q.htm")
        corrected=reconcile_reviewed_balance(fin,rec,self.now)
        self.assertEqual(corrected["financial_risk"]["reported_debt_total"],98)
        self.assertEqual(corrected["financial_risk"]["reported_cash_and_investments_including_long_term"],650)
        self.assertEqual(corrected["financial_risk"]["reported_term_loan_principal"],100)
        self.assertEqual(fin["balance"]["debt_total"]["value"],1)
        self.assertIs(reconcile_reviewed_balance(fin,dict(rec,cash=101),self.now),fin)

    def test_filed_share_stress_and_one_time_investing_outflow(self):
        from research_intelligence_105 import reconcile_reviewed_balance
        p="2026-09-30";a="0000000012-26-000001"
        def f(v):return dict(value=v,currency="USD",period_end=p,accession=a)
        fin={"cik":12,"balance":{"cash":f(100),"liabilities":f(200)},"ttm":{"operating_cash_flow":f(-50)}}
        rec=dict(cik=12,period_end=p,filed="2026-11-01",accession=a,currency="USD",cash=100,total_liabilities=200,short_term_investments=500,long_term_investments=0,period_end_issued_shares=100,options_outstanding=10,restricted_stock_units_outstanding=5,prefunded_warrants_outstanding=1,license_upfront_payment_ytd=30,source_url="https://www.sec.gov/Archives/edgar/data/12/000000001226000001/q.htm")
        risk=reconcile_reviewed_balance(fin,rec,self.now)["financial_risk"]
        self.assertEqual(risk["filed_share_stress"]["gross_share_count_if_all_outstanding_awards_convert"],116)
        self.assertEqual(risk["ttm_operating_cash_used_plus_identified_license_investing_payment"],80)
        self.assertIsNone(risk["reported_net_debt"])

    def test_commercial_guidance_sensitivity_never_validates_entry(self):
        from research_intelligence_105 import commercial_guidance_sensitivity
        f={"financial_risk":{"ttm_free_cash_flow":200,"currency":"USD","quarter_weighted_diluted_shares":120,
            "dated_management_revenue_guidance":{"validation_status":"REVIEWED_ISSUER_REVENUE_ONLY_NOT_EARNINGS_FORECAST",
            "filed":"2026-11-01","fiscal_end":"2026-12-31","currency":"USD","lower":1000,"upper":1200,"source_url":"https://example.test/g"}},
            "ttm":{"revenue":{"value":1000,"currency":"USD","period_end":"2026-09-30"},
            "stock_based_compensation":{"value":100,"currency":"USD","period_end":"2026-09-30"}},
            "balance":{"issued_shares":{"value":100}},"source_document_sha256":"a"*64}
        result=commercial_guidance_sensitivity(f,self.quote(10),self.now)
        self.assertEqual(result["observed_owner_fcf"],100)
        self.assertEqual(result["share_denominator_floor"],120)
        self.assertLess(result["scenarios"]["bear"],result["scenarios"]["bull"])
        self.assertIsNone(result["entry_limit"])
        self.assertFalse(result["counts_toward_supported_forward_coverage"])
        f["financial_risk"]["dated_management_revenue_guidance"]["fiscal_end"]="2026-11-30"
        self.assertIsNone(commercial_guidance_sensitivity(f,self.quote(10),self.now)["scenarios"])


class IntervalHealthRegressionTests(unittest.TestCase):
    def test_summit_is_monitored_and_close_has_currency_and_source(self):
        from execution_intelligence_104 import INTERVAL_MONITORS, interval_source_health
        self.assertEqual(INTERVAL_MONITORS['SMMT'], 'USD')
        now=datetime(2026,12,16,12,tzinfo=timezone.utc)
        state={'SMMT':{'cursor':(now-timedelta(minutes=5)).isoformat(),'last_close':17.25}}
        health=interval_source_health('SMMT',state,{'SMMT':'https://source.example'}, {},now)
        self.assertEqual(health['last_close'],17.25)
        self.assertEqual(health['currency'],'USD')
        self.assertEqual(health['source_url'],'https://source.example')
        self.assertFalse(health['configured_threshold'])

    def test_event_id_persists_across_provider_retry(self):
        from execution_intelligence_104 import merge_interval_history
        event={"ticker":"HPE","status":"INTERVAL_REVIEW_BREACH","limit":40,"bar_start_utc":"2026-12-03T04:00:00+00:00","source_url":"https://first.test"}
        history,events=merge_interval_history([], [event])
        self.assertEqual(len(events),1)
        new_history,new_events=merge_interval_history(history,[dict(event,source_url="https://second.test")])
        self.assertEqual(new_events,[])
        self.assertEqual(history,new_history)
    def test_successful_fallback_without_crossing_is_not_source_error(self):
        from execution_intelligence_104 import interval_source_health
        now=datetime(2026,12,3,5,tzinfo=timezone.utc)
        state={"HPE":{"cursor":(now-timedelta(minutes=5)).isoformat()}}
        self.assertEqual(interval_source_health("HPE",state,{"HPE":"fallback"},{"HPE":["first failed"]},now)["status"],"SOURCE_RETRIEVED_BAR_TIMESTAMP_RECORDED")
        self.assertEqual(interval_source_health("HPE",state,{},{"HPE":["all failed"]},now)["status"],"SOURCE_ERROR")
        state={"BTC-USD":{"cursor":(now-timedelta(minutes=30)).isoformat()}}
        self.assertEqual(interval_source_health("BTC-USD",state,{"BTC-USD":"kraken"},{},now)["status"],"STALE_CONTINUOUS_MARKET_BAR")


class AutomaticEconomicsTests(unittest.TestCase):
    def test_historical_loss_and_dilution_raise_cashflow_hurdle(self):
        from research_intelligence_105 import automatic_economics
        now=datetime(2026,12,4,4,tzinfo=timezone.utc)
        fin={"source_url":"https://data.sec.gov/fixture","source_document_sha256":"a"*64,
             "balance":{"issued_shares":{"value":100}},"financial_risk":{"currency":"USD","ttm_free_cash_flow":-20,
             "quarter_antidilutive_securities_excluded_from_eps":10}}
        q={"price":10,"currency":"USD","source_url":"https://example.test","as_of_utc":now.isoformat()}
        result=automatic_economics({"ticker":"TEST","financials":fin,"quote":q},now)
        self.assertEqual(result["stress_share_basis"],110)
        self.assertEqual(result["reverse_scenarios"][0]["required_total_annual_equity_cashflow"],66)
        self.assertEqual(result["reverse_scenarios"][0]["incremental_annual_cashflow_vs_historical_proxy"],86)
        self.assertIsNone(result["entry_limit"])
        self.assertFalse(result["buy_signal"])
        self.assertIsNone(result["scenarios"])
    def test_missing_or_stale_inputs_are_not_invented(self):
        from research_intelligence_105 import automatic_economics
        now=datetime(2026,12,4,4,tzinfo=timezone.utc)
        self.assertEqual(automatic_economics({"ticker":"TEST"},now)["status"],"EVIDENCE_BLOCKED")
        fin={"source_url":"https://data.sec.gov/fixture","source_document_sha256":"a"*64,
             "balance":{"issued_shares":{"value":100}},"financial_risk":{"currency":"USD"}}
        q={"price":10,"currency":"USD","source_url":"https://example.test","as_of_utc":now.isoformat()}
        result=automatic_economics({"ticker":"TEST","financials":fin,"quote":q},now)
        self.assertIsNone(result["reverse_scenarios"][0]["incremental_annual_cashflow_vs_historical_proxy"])
        q["as_of_utc"]=(now-timedelta(days=2)).isoformat()
        self.assertEqual(automatic_economics({"financials":fin,"quote":q},now)["status"],"EVIDENCE_BLOCKED")

    def test_pre_revenue_balance_currency_does_not_impute_missing_fcf(self):
        from research_intelligence_105 import automatic_economics
        now=datetime(2026,12,4,4,tzinfo=timezone.utc)
        fin={"source_url":"https://data.sec.gov/fixture","source_document_sha256":"a"*64,
             "balance":{"issued_shares":{"value":100}},"financial_risk":{
             "liquid_asset_basis":{"currency":"USD","period_end":"2026-09-30"},
             "reviewed_balance_source":"https://www.sec.gov/fixture"}}
        q={"price":10,"currency":"USD","source_url":"https://example.test","as_of_utc":now.isoformat()}
        result=automatic_economics({"ticker":"TEST","financials":fin,"quote":q},now)
        self.assertEqual(result["status"],"AUTOMATIC_REVERSE_ECONOMICS_NOT_FAIR_VALUE")
        self.assertEqual(result["reverse_scenarios"][0]["required_total_annual_equity_cashflow"],60)
        self.assertIsNone(result["reverse_scenarios"][0]["incremental_annual_cashflow_vs_historical_proxy"])
        self.assertIsNone(result["entry_limit"])


class BitcoinRecoveryTests(unittest.TestCase):
    def payload(self,now,currency,scale=1,stale=False,rebound=1.03):
        # Synthetic regression fixture; not historical market data.
        end=now-timedelta(minutes=90 if stale else 15)
        rows=[]
        for i in range(100):
            t=end-timedelta(minutes=15*(99-i))
            p=(50000 if i<93 else 35000 if i==93 else 35000*rebound)*scale
            rows.append([int(t.timestamp()),p,p*1.001,p*.999,p,p,10,1])
        rows.append([int(now.timestamp()),1,1,1,1,1,100,1])
        return {"error":[],"result":{"XBT"+currency:rows,"last":0}}
    def test_early_recovery_research_not_trade(self):
        from research_intelligence_105 import btc_recovery_decision
        now=datetime(2026,12,6,14,0,tzinfo=timezone.utc)
        def run(rebound,prior=None):
            p=35000*rebound*1.5
            return btc_recovery_decision(self.payload(now,"USD",rebound=rebound),
                self.payload(now,"AUD",1.5,rebound=rebound),
                {"error":[],"result":{"XBTAUD":{"b":[str(p*.999)],"a":[str(p)]}}},now,prior)
        a=run(1.03)
        self.assertEqual(a["phase"],"EARLY_RECOVERY")
        self.assertEqual(a["disposition"],"URGENT_RECOVERY_RESEARCH")
        self.assertFalse(a["buy_signal"])
        self.assertTrue(a["new_material_event"])
        self.assertFalse(run(1.03,a)["new_material_event"])
        b=run(1.15,a)
        self.assertEqual(b["phase"],"RECOVERY_EXTENDED")
        self.assertEqual(b["disposition"],"NO_BUY_THIS_RECOVERY_SCENARIO")
    def test_stale_and_wrong_pair_block(self):
        from research_intelligence_105 import btc_recovery_decision
        now=datetime(2026,12,6,14,0,tzinfo=timezone.utc)
        a=btc_recovery_decision(self.payload(now,"USD",stale=True),self.payload(now,"AUD",1.5),{},now)
        self.assertEqual(a["disposition"],"EVIDENCE_BLOCKED")
        self.assertIn("STALE_COMPLETED_BARS",a["blockers"])
        b=btc_recovery_decision(self.payload(now,"USD"),self.payload(now,"USD"),{},now)
        self.assertIn("KRAKEN_PAIR_MISMATCH_AUD",b["blockers"])


    def test_recovery_persists_beyond_24h(self):
        from research_intelligence_105 import btc_recovery_decision
        now=datetime(2026,12,6,14,0,tzinfo=timezone.utc)
        def p(currency,scale):
            rows=[]
            for i in range(200):
                ts=now-timedelta(minutes=15*(200-i))
                price=(50000 if i<65 else 35000 if i==65 else 39000)*scale
                rows.append([int(ts.timestamp()),price,price*1.001,price*.999,price,price,10,1])
            rows.append([int(now.timestamp()),1,1,1,1,1,100,1])
            return {"error":[],"result":{"XBT"+currency:rows}}
        a=btc_recovery_decision(p("USD",1),p("AUD",1.5),
            {"error":[],"result":{"XBTAUD":{"b":["58490"],"a":["58500"]}}},now)
        self.assertTrue(a["research_trigger"])
        self.assertEqual(a["phase"],"RECOVERY_EXTENDED")
        self.assertGreater(a["usd"]["recovery_rebound_pct"],10)
        self.assertFalse(a["buy_signal"])


class CompactDecisionPublicationTests(unittest.TestCase):
    def test_full_evidence_preserved_in_hashed_sidecar(self):
        import tempfile,json,hashlib
        from pathlib import Path
        from execution_intelligence_104 import compact_execution_report
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            row={"ticker":"TEST","decision_plan":{"disposition":"EVIDENCE_BLOCKED"},
                 "priority_filing_evidence":{"documents":[{"url":"https://example.test","passages":{"text":"x"*40000}}]},
                 "automatic_economics":{"reverse_scenarios":[{"value":1}]}}
            result={"published_at_utc":"2026-12-08T00:00:00+00:00","priority_decisions":[row],
                    "interval_event_history":[{"event_id":"keep"}]}
            core=json.loads(compact_execution_report(out,result))
            ref=core["priority_detail_files"][0]
            blob=(out/Path(ref["path"]).name).read_bytes()
            self.assertEqual(hashlib.sha256(blob).hexdigest(),ref["sha256"])
            self.assertEqual(json.loads(blob)["decision"],row)
            self.assertEqual(core["interval_event_history"],result["interval_event_history"])
            self.assertNotIn("passages",core["priority_decisions"][0]["priority_filing_evidence"]["documents"][0])
            self.assertEqual(core["priority_decisions"][0]["automatic_economics"]["reverse_scenario_count"],1)

    def test_large_execution_report_preserves_history_and_case_ledger(self):
        import tempfile,json
        from pathlib import Path
        from execution_intelligence_104 import compact_execution_report,restore_execution_state
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            history=[{"event_id":str(i),"context":"x"*2000} for i in range(100)]
            ledger={str(i):{"case":"y"*2000} for i in range(100)}
            result={"published_at_utc":"2026-12-09T00:00:00+00:00","orders_enabled":False,
                    "global_reviewed_case_ledger":ledger,"interval_event_history":history,
                    "new_interval_events":[{"event_id":"new"}],"priority_decisions":[]}
            raw=compact_execution_report(out,result)
            self.assertLess(len(raw),100000)
            core=json.loads(raw)
            self.assertEqual(core["new_interval_events"],result["new_interval_events"])
            self.assertTrue(all(p.stat().st_size<100000 for p in out.glob("*.json")))
            restored=restore_execution_state(out,core)
            self.assertEqual(restored["global_reviewed_case_ledger"],ledger)
            self.assertEqual(restored["interval_event_history"],history)
            self.assertFalse(restored.get("prior_state_recovery_errors"))
            # Corruption must be visible; it must not appear as successfully restored state.
            part=next(out.glob("diagnostic_global_reviewed_case_ledger_*.json"))
            part.write_text("{}")
            bad=restore_execution_state(out,json.loads(raw))
            self.assertTrue(bad["prior_state_recovery_errors"])

    def test_rotation_attempt_ledger_prefers_unreviewed_alternative(self):
        from execution_intelligence_104 import focus_order
        now=datetime(2026,12,8,tzinfo=timezone.utc)
        def row(t):
            return {"ticker":t,"outside_original_200":True,"quote":{"price":4}}
        rows=[row(t) for t in "ABCDE"]
        old=(now-timedelta(hours=2)).isoformat()
        blocked={"decision":"NO_ENTRY_EVIDENCE_BLOCKED","review_due_utc":old,"last_attempt_at_utc":old}
        prior={"priority_decisions":[dict(blocked,ticker=t) for t in "ABC"],
               "priority_rotation_ledger":{"D":blocked}}
        self.assertIn("E",[r["ticker"] for r in focus_order(rows,prior,now)[:3]])


class FinancialDispositionRegressionTests(unittest.TestCase):
    def test_reviewed_financial_limit_does_not_require_execution_to_classify(self):
        from execution_intelligence_104 import completion
        now=datetime(2026,12,9,tzinfo=timezone.utc)
        d={"classification":"CONDITIONAL_ENTRY_REVIEW_BROKER_CHECK_REQUIRED",
           "conditional_research_limit":5,"financial_entry_limit":5,
           "financial_validation_status":"REVIEWED_FINANCIAL_SCENARIO_NOT_EXECUTION",
           "scenarios":{"bear":2,"base":8,"bull":12},"currency":"USD",
           "max_aud_allocation":100,"exit_plan":"review event","invalidation":"failed event",
           "blockers":["CONFIRM_EXECUTABLE_BID_ASK_BROKER_MINIMUMS_FEES_FX_TAX_REMAINING_CAPITAL"]}
        row={"ticker":"TEST","quote":{"price":4,"currency":"USD","as_of_utc":now.isoformat(),
              "source_url":"https://example.test"},"decision":d,"financials":{"source_document_sha256":"a"*64}}
        result=completion(row,now)
        self.assertEqual(result["decision"],"CONDITIONAL_ENTRY_MANUAL_CONFIRMATION")
        self.assertEqual(result["financial_entry_limit"],5)
        self.assertIsNone(result["validated_entry_limit"])
        self.assertFalse(result["execution_verified"])
        self.assertFalse(result["orders_enabled"])
        row["quote"]["price"]=6
        self.assertEqual(completion(row,now)["decision"],"NO_BUY_ABOVE_REVIEWED_LIMIT")

    def test_modeled_commercial_rejection_retains_unresolved_catalyst(self):
        from execution_intelligence_104 import completion
        now=datetime(2026,12,9,tzinfo=timezone.utc)
        row={"ticker":"TEST","quote":{"price":20,"currency":"USD","as_of_utc":now.isoformat(),
              "source_url":"https://example.test"},"decision":{"blockers":["CURRENT_CATALYST_ECONOMICS"]},
              "commercial_guidance_sensitivity":{"scenarios":{"bear":2,"base":5,"bull":10},"currency":"USD"}}
        result=completion(row,now)
        self.assertEqual(result["decision_plan"]["disposition"],"NO_BUY_ON_EXISTING_COMMERCIAL_SCENARIO")
        self.assertIn("CURRENT_CATALYST_ECONOMICS",result["decision_plan"]["remaining_catalyst_blockers"])
        self.assertFalse(result["buy_signal"])
        self.assertIsNone(result["validated_entry_limit"])
