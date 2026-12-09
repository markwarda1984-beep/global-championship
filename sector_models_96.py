"""Separate sector economics with explicit research assumptions and source gates.
No sector result is promoted to legacy validated entries or supported coverage.
"""
from championship_90 import evidence_record, number, read

REQUIRED = {
    'BANK_RESIDUAL_INCOME': ('tangible_common_equity','normalized_roe','shares'),
    'REIT_AFFO': ('affo_common','shares'),
    'REIT_FFO_AFTER_CAPEX': ('ffo_low','ffo_high','annual_capex_budget','noncash_admin_expense','shares'),
    'RESOURCE_PROJECT_NAV': ('project_npv','cash','debt','remaining_funding','shares'),
    'BIOTECH_RNPV': ('unrisked_program_npv','cash','debt','development_cost','shares'),
    'CYCLICAL_MID_CYCLE': ('midcycle_operating_profit','cash','debt','shares'),
}
# Explicit policy sensitivities. Probabilities and multiples are assumptions,
# never presented as observed financial facts or calibrated to a desired upside.
POLICY = {
    'BANK_RESIDUAL_INCOME': {'bear':(.14,.00),'base':(.12,.02),'bull':(.10,.03)},
    'REIT_AFFO': {'bear':.10,'base':.08,'bull':.065},
    'REIT_FFO_AFTER_CAPEX': {'bear':(.10,1.),'base':(.08,.5),'bull':(.065,0.)},
    'RESOURCE_PROJECT_NAV': {'bear':.50,'base':.75,'bull':1.0},
    'BIOTECH_RNPV': {'bear':.10,'base':.25,'bull':.50},
    'CYCLICAL_MID_CYCLE': {'bear':6.,'base':9.,'bull':12.},
}


def assess(method, record, now):
    required=REQUIRED.get(method)
    result={'method':method,'scenarios':None,'missing_inputs':[],
        'status':'UNSUPPORTED','orders_enabled':False,'buy_signal':False,
        'entry_limit':None,'counts_toward_supported_coverage':False}
    if not required:
        result['missing_inputs']=['SECTOR_METHOD_REVIEW_REQUIRED'];return result
    result['required_fields']=list(required)
    if not evidence_record(record,now,200):
        result['missing_inputs']=['DATED_RECONCILED_SECTOR_PRIMARY_PACKET'];return result
    f=record['facts']
    missing=[k for k in required if number(f.get(k)) is None]
    # Cross-currency or receipt inputs must be reconciled before this boundary.
    if not f.get('currency') or f.get('share_basis')!='LISTED_COMMON_EQUIVALENT':
        missing.append('CURRENCY_AND_LISTED_SHARE_RECONCILIATION')
    if missing:
        result['missing_inputs']=missing;return result
    if f['shares']<=0 or any(f[k]<0 for k in required if k!='normalized_roe'):
        result['missing_inputs']=['NONPOSITIVE_SHARES_OR_NEGATIVE_INPUT_REVIEW'];return result
    if method=='REIT_FFO_AFTER_CAPEX':
        from datetime import date
        try:
            active=date.fromisoformat(f['guidance_period_end'])>=now.date()
        except (KeyError,ValueError,TypeError):
            active=False
        if not active or f['ffo_high']<f['ffo_low'] or f.get('metric')!='ISSUER_ADJUSTED_FFO_NOT_FREE_CASH_FLOW':
            result['missing_inputs']=['ACTIVE_ORDERED_FFO_GUIDANCE_AND_METRIC_BASIS'];return result
    values={}
    for scenario, assumption in POLICY[method].items():
        if method=='BANK_RESIDUAL_INCOME':
            cost,growth=assumption
            value=f['tangible_common_equity']*(f['normalized_roe']-growth)/(cost-growth)
        elif method=='REIT_AFFO':
            value=f['affo_common']/assumption
        elif method=='REIT_FFO_AFTER_CAPEX':
            cash_yield,noncash_stress=assumption
            ffo={'bear':f['ffo_low'],'base':(f['ffo_low']+f['ffo_high'])/2,'bull':f['ffo_high']}[scenario]
            # Deduct the whole reported hotel capex budget; separate noncash
            # expense sensitivity is deliberately not asserted to be exact SBC.
            value=(ffo-f['annual_capex_budget']-noncash_stress*f['noncash_admin_expense'])/cash_yield
        elif method=='RESOURCE_PROJECT_NAV':
            value=f['project_npv']*assumption+f['cash']-f['debt']-f['remaining_funding']
        elif method=='BIOTECH_RNPV':
            value=f['unrisked_program_npv']*assumption+f['cash']-f['debt']-f['development_cost']
        else:
            value=f['midcycle_operating_profit']*assumption+f['cash']-f['debt']
        values[scenario]=round(max(0,value)/f['shares'],4)
    if list(values.values())!=sorted(values.values()):
        result['missing_inputs']=['SCENARIO_ORDER_REQUIRES_REVIEW'];return result
    result.update(scenarios=values,status='PRIMARY_INPUT_RESEARCH_SCENARIOS_ASSUMPTIONS_NOT_INTRINSIC_VALIDATION',
        currency=f['currency'],assumptions=POLICY[method],source_url=record['source_url'],
        facts_sha256=record['facts_sha256'])
    if method=='REIT_FFO_AFTER_CAPEX':
        result['limitations']='Guided FFO less capex and noncash expense sensitivity; not NAV, actual free cash flow or fully diluted equity valuation. Separate development funding, working capital and debt maturity review still required.'
    return result


def assess_registry(root,now):
    packets=read(root/'settings/sector_packets_96.json',{}).get('companies',{})
    result=[]
    for ticker,packet in packets.items():
        row=assess(packet.get('method'),packet.get('evidence'),now)
        row['ticker']=ticker;result.append(row)
    # Publish every implemented method's missing requirements even when no issuer
    # adapter exists. Do not manufacture sector coverage from model availability.
    if not result:
        result=[dict(assess(method,None,now),ticker=None) for method in REQUIRED]
    return result


def specialist_decision(ticker, model, quote, now, reviewed_packet=None):
    """Convert a sourced specialist model to a scoped economic disposition.
    A positive scenario never substitutes for the independent reviewed risk packet."""
    from datetime import timedelta
    from catalyst_pipeline_100 import stamp
    from catalyst_quality_102 import reviewed_decision
    from research_intelligence_105 import finite_number
    values=model.get('scenarios') or {}
    price=number(quote.get('price')); ts=stamp(quote.get('as_of_utc'))
    out={'ticker':ticker,'method':model.get('method'),'disposition':'EVIDENCE_BLOCKED',
         'scenarios':values or None,'currency':model.get('currency'),'price':price,
         'quote_at_utc':quote.get('as_of_utc'),'source_url':model.get('source_url'),
         'entry_limit':None,'buy_signal':False,'orders_enabled':False,
         'model_limitations':model.get('limitations'),'model_assumptions':model.get('assumptions'),
         'execution_verified':False,'blockers':list(model.get('missing_inputs') or [])}
    if not all(finite_number(values.get(k)) for k in ('bear','base','bull')) or not 0<=values['bear']<=values['base']<=values['bull']:
        out['blockers']=out['blockers'] or ['RECONCILED_SECTOR_SCENARIOS'];return out
    if not price or price<=0 or not ts or not timedelta(0)<=now-ts<=timedelta(hours=24) or quote.get('currency')!=model.get('currency') or not quote.get('source_url'):
        out['blockers'].append('TIMESTAMPED_SAME_CURRENCY_QUOTE');return out
    out['scenario_return_pct']={k:round(100*(v/price-1),2) for k,v in values.items()}
    out['scenario_only_research_ceiling']=round(values['base']*.85,4)
    # Risk-weighted NPV ranges are not binary success/failure payoffs.
    out['break_even_binary_probability_sensitivity']=None
    if price>values['bull']:
        out.update(disposition='NO_BUY_ON_MODELED_SECTOR_ECONOMICS',
                   blockers=[],remaining_alternative_thesis_requirements=['MATERIAL_NEW_ECONOMICS_OR_ASSET_VALUE'])
        return out
    d=reviewed_decision(reviewed_packet,ticker,quote,now)
    limit=d.get('conditional_research_limit')
    if limit and d.get('currency')==model.get('currency') and d.get('scenarios'):
        # Use the more conservative independently reviewed entry; never promote
        # a scenario-only ceiling or transfer a different share/currency basis.
        limit=min(limit,out['scenario_only_research_ceiling'])
        if limit>0:
            out.update(disposition='CONDITIONAL_ENTRY' if price<=limit else 'NO_BUY_ABOVE_REVIEWED_LIMIT',
                       entry_limit=limit,max_aud_allocation=d.get('max_aud_allocation'),
                       exit_plan=d.get('exit_plan'),invalidation=d.get('invalidation'),
                       blockers=d.get('blockers') or [])
            return out
    out['blockers']=list(dict.fromkeys(out['blockers']+(d.get('blockers') or [])+
        ['CURRENT_FINANCING_DILUTION_AND_SECTOR_RISK_REVIEW']))
    return out
