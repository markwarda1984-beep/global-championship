"""Separate sector economics with explicit research assumptions and source gates.
No sector result is promoted to legacy validated entries or supported coverage.
"""
from championship_90 import evidence_record, number, read

REQUIRED = {
    'BANK_RESIDUAL_INCOME': ('tangible_common_equity','normalized_roe','shares'),
    'REIT_AFFO': ('affo_common','shares'),
    'RESOURCE_PROJECT_NAV': ('project_npv','cash','debt','remaining_funding','shares'),
    'BIOTECH_RNPV': ('unrisked_program_npv','cash','debt','development_cost','shares'),
    'CYCLICAL_MID_CYCLE': ('midcycle_operating_profit','cash','debt','shares'),
}
# Explicit policy sensitivities. Probabilities and multiples are assumptions,
# never presented as observed financial facts or calibrated to a desired upside.
POLICY = {
    'BANK_RESIDUAL_INCOME': {'bear':(.14,.00),'base':(.12,.02),'bull':(.10,.03)},
    'REIT_AFFO': {'bear':.10,'base':.08,'bull':.065},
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
    values={}
    for scenario, assumption in POLICY[method].items():
        if method=='BANK_RESIDUAL_INCOME':
            cost,growth=assumption
            value=f['tangible_common_equity']*(f['normalized_roe']-growth)/(cost-growth)
        elif method=='REIT_AFFO':
            value=f['affo_common']/assumption
        elif method=='RESOURCE_PROJECT_NAV':
            value=f['project_npv']*assumption+f['cash']-f['debt']-f['remaining_funding']
        elif method=='BIOTECH_RNPV':
            value=f['unrisked_program_npv']*assumption+f['cash']-f['debt']-f['development_cost']
        else:
            value=f['midcycle_operating_profit']*assumption+f['cash']-f['debt']
        values[scenario]=round(max(0,value)/f['shares'],4)
    result.update(scenarios=values,status='PRIMARY_INPUT_RESEARCH_SCENARIOS_ASSUMPTIONS_NOT_INTRINSIC_VALIDATION',
        currency=f['currency'],assumptions=POLICY[method],source_url=record['source_url'],
        facts_sha256=record['facts_sha256'])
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
