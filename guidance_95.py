"""Reviewed issuer-specific annual GAAP EPS rules, including points and floors.
Quarterly guidance and non-GAAP-only outlooks never become annual GAAP inputs.
"""
import hashlib,re
from datetime import date,datetime,timedelta
from bs4 import BeautifulSoup
from evidence_recovery_91 import digest
CIKS={'ADBE':796343,'DELL':1571996,'UNH':731766}
ADBE_CALENDAR={'source_url':'https://www.sec.gov/Archives/edgar/data/796343/000079634326000003/adbe-20251128.htm','accession':'0000796343-26-000003','published_at':'2026-01-15','excerpt':'Our fiscal year is a 52- or 53-week year that ends on the Friday closest to November 30.','reviewed_guidance_year':2026}

def extract(ticker,html,meta,company,now):
 if ticker not in CIKS or company.get('cik')!=CIKS[ticker] or company.get('financial_currency')!='USD':return None
 if not meta.get('url','').startswith(f'https://www.sec.gov/Archives/edgar/data/{CIKS[ticker]}/'):return None
 if hashlib.sha256(html.encode()).hexdigest()!=meta.get('sha256') or meta['filed']>now.date().isoformat():return None
 text=' '.join(BeautifulSoup(html,'html.parser').get_text(' ',strip=True).split());shape='RANGE';calendar=None
 if ticker=='ADBE':
  m=re.search(r'table summarizes Adobe[’\']s updated FY(20\d\d) targets:(.{0,1800})',text)
  if not m or int(m[1])!=ADBE_CALENDAR['reviewed_guidance_year']:return None
  year=int(m[1]);scope=m[2];eps=re.search(r'Earnings per share\s*\d*\s*GAAP:\s*\$(\d+\.\d+) to \$(\d+\.\d+)',scope)
  if not eps or not re.search(r'diluted share count.{0,60}FY'+str(year),scope):return None
  lo,hi=map(float,eps.groups());anchor=date(year,11,30);fridays=[anchor+timedelta(days=i) for i in range(-6,7) if (anchor+timedelta(days=i)).weekday()==4];target=min(fridays,key=lambda d:abs((d-anchor).days));calendar=ADBE_CALENDAR;scope=eps[0]
 elif ticker=='DELL':
  m=re.search(r'Full-Year Guidance FY(\d\d) Previous FY\1 Updated(.{0,700})',text)
  if not m:return None
  eps=re.search(r'(?<!Non-)GAAP diluted EPS\s*\$\s*(\d+\.\d+)\s*\$\s*(\d+\.\d+)',m[2]);end=re.search(r'Fiscal Year Ending\s+([A-Z][a-z]+ \d{1,2}, 20\d\d)',text)
  if not eps or not end:return None
  target=datetime.strptime(end[1],'%B %d, %Y').date()
  if target.year!=2000+int(m[1]):return None
  lo=hi=float(eps[2]);scope=eps[0];shape='POINT'
 else:
  m=re.search(r'Updated Full Year (20\d\d) Earnings Outlook to At Least \$(\d+\.\d+) Per Share; Adjusted Earnings',text)
  if not m:return None
  year=int(m[1]);target=date(year,12,31);lo=hi=float(m[2]);scope=m[0];shape='FLOOR'
  # The forward reconciliation explicitly identifies the GAAP diluted floor.
  if not re.search(r'(?<!Adjusted )Diluted earnings per share\s*\.+.{0,110}At least \$'+re.escape(m[2]),text,re.I):return None
 if target<now.date() or not 0<lo<=hi:return None
 facts={'ticker':ticker,'currency':'USD','target_period_end':target.isoformat(),'metric':'GAAP_DILUTED_EPS','per_share_basis':'LISTED_DILUTED_COMMON_SHARE','low':lo,'high':hi,'guidance_shape':shape,'scenario_eps_note':'A guided floor is held constant in every earnings scenario; no upper earnings estimate is invented.' if shape=='FLOOR' else 'A management point estimate is held constant across earnings scenarios.' if shape=='POINT' else 'Explicit management annual GAAP diluted EPS range.'}
 if shape=='FLOOR':facts['high_is_guided_ceiling']=False
 return {'issuer':company['issuer_name'],'source_url':meta['url'],'source_document_sha256':meta['sha256'],'accession_or_document_id':meta['accession'],'as_of':meta['filed'],'published_at':meta['filed'],'review_status':'PRIMARY_DOCUMENT_FIELDS_RECONCILED','parser':'REVIEWED_'+ticker+'_ANNUAL_GAAP_EPS_95','source_location':'Annual outlook; '+shape,'source_excerpt':scope,'fiscal_calendar_evidence':calendar,'facts':facts,'facts_sha256':digest(facts),'orders_enabled':False}


# Direct annual guidance releases independently reviewed against their SEC exhibits.
# Do not substitute quarterly numbers or extrapolate a fiscal calendar.
PRIMARY_RELEASES={
 'INTU':{'cik':896878,'issuer':'Intuit Inc.','filed':'2026-11-19','accession':'0000896878-26-000043',
         'url':'https://www.sec.gov/Archives/edgar/data/896878/000089687826000043/fy27q1earningspressrelease.htm',
         'target':'2027-07-31'},
 'CRM':{'cik':1108524,'issuer':'Salesforce, Inc.','filed':'2026-12-02','accession':'0001108524-26-000258',
         'url':'https://www.sec.gov/Archives/edgar/data/1108524/000110852426000258/crm-q3fy27xexhibit991.htm',
         'target':'2027-01-31'},
}

def extract_primary_release(ticker,body,now):
 spec=PRIMARY_RELEASES.get(ticker)
 if not spec or not spec['filed']<=now.date().isoformat()<=spec['target']:return None
 text=' '.join(BeautifulSoup(body,'html.parser').get_text(' ',strip=True).split())
 text=text.replace('–','-').replace('−','-').replace('—','-')
 if ticker=='INTU':
  heading=re.search(r'Full Year Fiscal 2027 Guidance\s+GAAP\s+Non-GAAP\s+FY27\s+Change\s+FY27\s+Change',text,re.I)
  if not heading:return None
  scope=text[heading.end():heading.end()+2000].split('Second Quarter Fiscal 2027 Guidance')[0]
  match=re.search(r'Diluted Earnings Per Share\s*\$\s*(\d+\.\d+)\s+to\s+\$\s*(\d+\.\d+)\s+\d+%\s+to\s+\d+%\s+\$\s*(\d+\.\d+)\s+to\s+\$\s*(\d+\.\d+)',scope,re.I)
  if not match or not re.search(r'Twelve Months Ending July\s+31,\s+2027',text,re.I):return None
  lo,hi,nlo,nhi=map(float,match.groups())
 else:
  heading=re.search(r'per share reconciliation of GAAP diluted net income per share to non-GAAP diluted net income per share guidance for the next quarter and the full year:',text,re.I)
  if not heading:return None
  scope=text[heading.end():heading.end()+1900]
  if not re.search(r'Fiscal 2027\s+Q4\s+FY27',scope,re.I) or not re.search(r'year ended January\s+31,\s+2027',scope,re.I):return None
  match=re.search(r'GAAP diluted net income per share range\s*(?:\(\d+\)\s*)*\$\s*\d+\.\d+\s*-\s*\$\s*\d+\.\d+\s*\$\s*(\d+\.\d+)\s*-\s*\$\s*(\d+\.\d+)',scope,re.I)
  adj=re.search(r'Non-GAAP diluted net income per share\s*(?:\(\d+\)\s*)*\$\s*\d+\.\d+\s*-\s*\$\s*\d+\.\d+\s*\$\s*(\d+\.\d+)\s*-\s*\$\s*(\d+\.\d+)',scope,re.I)
  if not match or not adj:return None
  lo,hi=map(float,match.groups());nlo,nhi=map(float,adj.groups())
 if not 0<lo<=hi or not 0<nlo<=nhi:return None
 bridge=round(nlo-lo,2)
 if abs(nhi-hi-bridge)>.011:return None
 facts={'ticker':ticker,'currency':'USD','target_period_end':spec['target'],'metric':'GAAP_DILUTED_EPS',
        'per_share_basis':'LISTED_DILUTED_COMMON_SHARE','low':lo,'high':hi,'non_gaap_eps_low':nlo,
        'non_gaap_eps_high':nhi,'non_gaap_eps_aftertax_exclusions':bridge}
 return {'issuer':spec['issuer'],'source_url':spec['url'],'source_document_sha256':hashlib.sha256(body).hexdigest(),
    'accession_or_document_id':spec['accession'],'as_of':spec['filed'],'published_at':spec['filed'],
    'review_status':'PRIMARY_DOCUMENT_FIELDS_RECONCILED','parser':'REVIEWED_ANNUAL_GAAP_GUIDANCE_105_'+ticker,
    'facts':facts,'facts_sha256':digest(facts),'orders_enabled':False,
    'acquisition_regime_change':True,'source_location':'Explicit annual GAAP and non-GAAP diluted earnings guidance table'}

def refresh_primary_releases(root,mode,now=None,session=None):
 import os,json,requests
 from datetime import timezone
 from evidence_recovery_91 import write
 from discovery_engine import valid_sec_contact
 now=now or datetime.now(timezone.utc);session=session or requests.Session()
 path=root/'reports'/('primary_guidance_105_'+mode+'.json')
 previous=json.loads(path.read_text()) if path.exists() else {}
 result={'companies':dict(previous.get('companies',{})),'source_health':{},'orders_enabled':False,'orders_generated':0,'published_at_utc':now.isoformat()}
 agent=os.getenv('SEC_USER_AGENT','')
 for ticker,spec in PRIMARY_RELEASES.items():
  if not spec['filed']<=now.date().isoformat()<=spec['target']:
   result['source_health'][ticker]={'status':'OUTSIDE_ACTIVE_GUIDANCE_PERIOD'};continue
  if not valid_sec_contact(agent):
   result['source_health'][ticker]={'status':'SEC_CONTACT_REQUIRED'};continue
  try:
   response=session.get(spec['url'],headers={'User-Agent':agent},timeout=(5,20));response.raise_for_status()
   if len(response.content)>3000000:raise ValueError('SOURCE_SIZE_LIMIT')
   record=extract_primary_release(ticker,response.content,now)
   if record is None:raise ValueError('ANNUAL_TABLE_NOT_RECONCILED')
   result['companies'][ticker]=record
   result['source_health'][ticker]={'status':'RECONCILED','source_url':spec['url'],'sha256':record['source_document_sha256']}
  except Exception as exc:
   result['source_health'][ticker]={'status':'CURRENT_FETCH_OR_PARSE_FAILED','error':type(exc).__name__,'reason':str(exc)[:120],'source_url':spec['url']}
 write(path,result);return result

if __name__=='__main__':
 import argparse,json
 from pathlib import Path
 p=argparse.ArgumentParser();p.add_argument('--mode',choices=['scan','weekly'],required=True);args=p.parse_args()
 print(json.dumps(refresh_primary_releases(Path(__file__).resolve().parent,args.mode)['source_health']))
