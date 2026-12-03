"""Inspect actual financial/session outputs and publish a reproducible comparison."""
import argparse,json,hashlib,math
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
from evidence_recovery_91 import write

def validate_forward(root, dynamic, now):
 from dynamic_earnings_92 import forward,load_guidance,load_periods,guidance_state
 from background_evidence_93 import merge_adapters,apply_dated_fx
 from championship_90 import read
 guidance=load_guidance(root,now);periods=load_periods(root,now)
 adapters=merge_adapters(merge_adapters(read(root/'settings/primary_adapters_90.json',{}),read(root/'reports/issuer_form_recovery_95.json',{})),read(root/'reports/background_evidence_93.json',{}))
 adapters,fx_pairs=apply_dated_fx(adapters,read(root/'reports/fx_recovery_91.json',{}),now)
 policy=read(root/'settings/dynamic_earnings_92.json',{})
 checks={};states={}
 for row in dynamic['companies']:
  ticker=row['ticker'];g=guidance.get(ticker);state=guidance_state(g,now);states[ticker]=state
  currency=row.get('financial_currency') or (g or {}).get('facts',{}).get('currency')
  fx=fx_pairs.get((currency,row.get('currency')))
  if fx:
   adapter=adapters.setdefault(ticker,{});old=adapter.get('fx') or {}
   if old.get('from')!=currency or old.get('to')!=row.get('currency') or fx['as_of']>=old.get('as_of',''):adapter['fx']=fx
  expected,missing=forward(g,row,periods.get(ticker,{}),policy,adapters,now)
  actual=row['forward']
  assert bool(actual)==bool(expected), f'{ticker}: active eligible guidance/model mismatch: {missing}'
  assert row.get('guidance_status')==state, f'{ticker}: guidance expiry flag missing or incorrect'
  if actual:
   for field in ('scenarios','eps_range','currency','earnings_currency','eps_basis','guidance_source','assumptions'):
    assert actual[field]==expected[field], f'{ticker}: forward {field} reconciliation failed'
   assert all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0 for v in actual['scenarios'].values())
   # Keep an independent arithmetic check; matching the model builder alone
   # cannot detect a shared formula regression in that builder.
   facts=g['facts'];lo=actual['eps_range']['low'];hi=actual['eps_range']['high']
   if facts['metric']=='GAAP_DILUTED_EPS':
    assert (lo,hi)==(facts['low'],facts['high']), f'{ticker}: primary EPS range mismatch'
   rate=1.;ratio=1.
   if facts['currency']!=row['currency']:
    rate=adapters[ticker]['fx']['rate']
    if facts['metric']!='GAAP_DILUTED_EPS':ratio=adapters[ticker]['share_basis']['facts']['ordinary_shares_per_receipt']
   stress=policy['future_issuance_stress'] if facts['metric']=='PRETAX_PROFIT_POINT' else dict.fromkeys(('bear','base','bull'),0)
   multiples=policy['sector_policies'][row['sector_method']]['earnings_multiples']
   for scenario,eps in {'bear':lo,'base':(lo+hi)/2,'bull':hi}.items():
    independent=eps*multiples[scenario]*rate*ratio/(1+stress[scenario])
    assert abs(actual['scenarios'][scenario]-independent)<.00011, f'{ticker}: independent forward arithmetic failed'
   checks[ticker]={'forward_scenarios':actual['scenarios'],'target_period_end':state['target_period_end'],'guidance_status':state['status']}
 return checks,states


def check(root,mode='scan'):
 suffix='weekly' if mode=='weekly' else 'latest';p=root/'reports';baseline=json.loads((root/'settings/recovery_baseline_95.json').read_text());historical=json.loads((p/f'valuation_90_{suffix}.json').read_text());dynamic=json.loads((p/f'dynamic_earnings_92_{suffix}.json').read_text());sessions=json.loads((p/f'session_quotes_95_{suffix}.json').read_text())
 rows={r['ticker']:r for r in historical['companies'] if r['universe']=='ORIGINAL_200'};supported={t for t,r in rows.items() if r['scenarios'] is not None}
 assert len(rows)==200 and len(sessions['companies'])==200 and set(baseline['supported_tickers'])<=supported
 assert hashlib.sha256((root/'watchlist.csv').read_bytes()).hexdigest()==baseline['original_watchlist_sha256']
 assert {'CNI','EOG','WOW.AX','COL.AX','TLS.AX'}<=supported
 src=json.loads((p/'issuer_form_recovery_95.json').read_text())['companies'];financial_checks={}
 for t in ('CNI','EOG'):
  c=src[t];o=c['annual_facts']['operating_cash_flow'][-1];a=c['annual_facts']['capex'][-1]
  assert (o['start'],o['end'],o['accession'],o['unit'])==(a['start'],a['end'],a['accession'],a['unit'])
  if t=='CNI':assert o['value']==7049000000 and a['value']==3658000000 and o['unit']=='CAD'
  else:assert o['value']==10044000000 and a['value']==6115000000+479000000 and sum(a['component_values'].values())==a['value']
  financial_checks[t]={'operating_cash_flow':o['value'],'capital_spending':a['value'],'currency':o['unit']}
 pdf=json.loads((p/'issuer_primary_records_95.json').read_text())['companies']
 expected={'WOW.AX':(4948000000,3733000000,1219200000),'COL.AX':(3344000000,2431000000,1338600000),'TLS.AX':(7554000000,5442000000,11128345952)}
 for t,(ocf,spending,shares) in expected.items():
  c=pdf[t];a=c['annual_facts']['capex'][-1];o=c['annual_facts']['operating_cash_flow'][-1]
  assert o['value']==ocf and a['value']==spending==sum(x['value'] for x in a['components']) and c['latest_share_count']['value']==shares
  assert rows[t]['assumptions']['issued_share_count_primary']==shares
  financial_checks[t]={'owner_cash_flow_conservative':ocf-spending,'shares_net_of_trust':shares,'currency':'AUD'}
 fixed={r['ticker']:r for r in dynamic['companies'] if r['universe']=='ORIGINAL_200'}
 evaluation_time=datetime.fromisoformat(dynamic['published_at_utc'])
 forward_checks,guidance_states=validate_forward(root,dynamic,evaluation_time)
 financial_checks.update(forward_checks)
 for record in sessions['companies'].values():
  observed=datetime.fromisoformat(record['retrieved_at_utc']) if record.get('retrieved_at_utc') else None
  for label,sample in record['sessions'].items():
   if not sample:continue
   stamp=datetime.fromisoformat(sample['as_of_utc']);assert observed and stamp<=observed
   assert datetime.fromisoformat(sample['session_start_utc'])<=stamp<datetime.fromisoformat(sample['session_end_utc'])
   assert sample['session']==label.upper() and sample['price']>0 and math.isfinite(sample['price'])
 for obj in (historical,dynamic,sessions):assert obj['orders_enabled'] is False and obj['orders_generated']==0
 result={'baseline_historical_supported':98,'historical_supported_after':len(supported),'new_historical_supported':sorted(supported-set(baseline['supported_tickers'])),'lost_historical_supported':[],'still_unsupported':200-len(supported),'baseline_forward_supported':1,'forward_supported_after':sum(bool(r['forward']) for r in fixed.values()),'guidance_status':guidance_states,'expired_guidance':sorted(t for t,g in guidance_states.items() if g['status']=='EXPIRED'),'forward_coverage_policy':'Eligible active primary guidance only; no fixed count floor','session_sample_counts':sessions['sample_counts'],'financial_checks':financial_checks,'remaining_work':dict(Counter(b for t,r in rows.items() if t not in supported for b in r['missing_inputs'])),'scope':'All 200 assessed. Source collection and workflow success are not financial validation. Remaining engineering work is not described as an external blocker.','orders_enabled':False,'orders_generated':0}
 write(p/f'recovery_95_{suffix}.json',result);print(json.dumps(result,indent=2));return result
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--root',type=Path,default=Path(__file__).resolve().parent);a.add_argument('--mode',choices=['scan','weekly'],default='scan');opts=a.parse_args();check(opts.root,opts.mode)
