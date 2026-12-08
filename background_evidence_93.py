"""Read-only merge boundary for the scheduled research worker's reviewed inputs."""
import copy,hashlib,json
from datetime import datetime,timezone
from urllib.parse import urlparse

def merge_evidence(companies,delta):
 if not delta:return companies
 if delta.get('orders_enabled') is not False or delta.get('orders_generated')!=0:raise ValueError('Unsafe background evidence')
 if delta.get('schema_version')!='9.3-background-primary-evidence-1':raise ValueError('Unknown background evidence schema')
 out=copy.deepcopy(companies)
 for ticker,record in delta.get('companies',{}).items():
  if record.get('ticker')!=ticker or record.get('orders_enabled') is not False:continue
  facts=record.get('annual_facts');url=urlparse(record.get('source_url',''))
  if record.get('status')!='OFFICIAL_SEC_COMPANYFACTS_RETRIEVED' or url.scheme!='https' or url.hostname!='data.sec.gov':continue
  if not facts or record.get('evidence_hash_sha256')!=hashlib.sha256(json.dumps(facts,sort_keys=True).encode()).hexdigest():continue
  old=out.get(ticker,{})
  try:
   date=datetime.fromisoformat(record['observed_utc']);prior=datetime.fromisoformat(old.get('observed_utc','1970-01-01T00:00:00+00:00'))
   if date.tzinfo is None or prior.tzinfo is None or date>datetime.now(timezone.utc):continue
  except (KeyError,TypeError,ValueError):continue
  if date>=prior:out[ticker]=copy.deepcopy(record)
 return out

def merge_adapters(adapters,delta):
 out=copy.deepcopy(adapters)
 if not delta:return out
 if delta.get('orders_enabled') is not False or delta.get('orders_generated')!=0:raise ValueError('Unsafe background adapters')
 for ticker,record in delta.get('adapters',{}).items():
  fx=record.get('fx')
  if fx and fx.get('as_of','')>=out.get(ticker,{}).get('fx',{}).get('as_of',''):
   out.setdefault(ticker,{})['fx']=copy.deepcopy(fx)
  basis=record.get('share_basis')
  if basis:
   old=out.get(ticker,{}).get('share_basis') or {}
   if basis.get('as_of','')>=old.get('as_of',''):out.setdefault(ticker,{})['share_basis']=copy.deepcopy(basis)
 return out


def apply_dated_fx(adapters, fx_report, now):
 """Apply the already collected directional rates to every existing issuer adapter.
 Also return a currency-pair map for statement sources outside the SEC delta."""
 import math
 from datetime import date
 result=copy.deepcopy(adapters);pairs={}
 if not isinstance(fx_report,dict) or fx_report.get('orders_enabled') is not False:return result,pairs
 for fx in fx_report.get('rates',[]):
  try:
   day=date.fromisoformat(fx['as_of']);value=fx['rate']
   url=urlparse(fx['source_url'])
   if not 0<=(now.date()-day).days<=7 or not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value) or value<=0:continue
   if url.scheme!='https' or url.hostname not in ('finance.yahoo.com','www.rba.gov.au','data.ecb.europa.eu','www.ecb.europa.eu'):continue
   if fx.get('orders_enabled') is not False or not all(isinstance(fx.get(k),str) and len(fx[k])==3 and fx[k].isupper() for k in ('from','to')):continue
   observed=datetime.fromisoformat(fx['observed_utc'])
   if observed.tzinfo is None or observed>now:continue
   key=(fx['from'],fx['to'])
   if key not in pairs or (fx['as_of'],fx['observed_utc'])>(pairs[key]['as_of'],pairs[key]['observed_utc']):pairs[key]=copy.deepcopy(fx)
  except (KeyError,ValueError,TypeError):continue
 for ticker,adapter in result.items():
  old=adapter.get('fx') or {};new=pairs.get((old.get('from'),old.get('to')))
  if new and new['as_of']>=old.get('as_of',''):adapter['fx']=copy.deepcopy(new)
 return result,pairs

def directional_adapter(adapter,primary,quote_currency,pairs):
 """Exact observed pair only; never infer share ratio or invert an unknown rate."""
 out=copy.deepcopy(adapter)
 units={r.get('unit') for k,rows in primary.get('annual_facts',{}).items() if k!='shares' for r in rows}
 if len(units)!=1:return out
 currency=next(iter(units));fx=pairs.get((currency,quote_currency));old=out.get('fx') or {}
 if fx and (old.get('from')!=currency or old.get('to')!=quote_currency or fx['as_of']>=old.get('as_of','')):
  out['fx']=copy.deepcopy(fx)
 return out
