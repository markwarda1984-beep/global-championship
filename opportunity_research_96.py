"""Independent, bounded global leads and forward calendars. Never places orders.

Clinical trial completion estimates are research milestones, not readout dates or
FDA decisions. Unconfirmed headline dates remain leads outside the calendar.
"""
import argparse
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

import requests
from research_integrity import earnings_lead
from bs4 import BeautifulSoup
from championship_90 import read, write, number, evidence_record
from research_priority_96 import ticker_pointers, upcoming_candidates, prioritize_queue
from catalyst_pipeline_100 import load_rows, primary_pointers, enrich_queue, scenario_preview

ROOT = Path(__file__).resolve().parent
REGIONS = {
    'Americas': '(biotech OR semiconductor OR mining) (contract OR earnings OR FDA) (US OR Canada)',
    'Europe': '(biotech OR semiconductor OR industrial) (contract OR earnings OR results) (Europe OR London)',
    'Asia_Pacific': '(ASX OR Japan OR India OR Singapore) (contract OR earnings OR clinical results)',
}
FDA = 'https://www.fda.gov/advisory-committees/advisory-committee-calendar'
TRIALS = 'https://clinicaltrials.gov/api/v2/studies'


def timestamp(value):
    try:
        d = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def trial_events(payload, now):
    events = []
    for study in payload.get('studies', []):
        p = study.get('protocolSection', {})
        identity = p.get('identificationModule', {})
        status = p.get('statusModule', {})
        completion = status.get('primaryCompletionDateStruct', {})
        value = completion.get('date', '')
        # Month-only dates cannot be assigned an invented day.
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            continue
        try:
            day = date.fromisoformat(value)
        except ValueError:
            continue
        if not now.date() <= day <= now.date() + timedelta(days=90):
            continue
        nct = identity.get('nctId', '')
        if not re.fullmatch(r'NCT\d{8}', nct):
            continue
        events.append({'event_id': nct, 'event_date': value,
            'event_type': 'TRIAL_PRIMARY_COMPLETION_ESTIMATE',
            'title': identity.get('briefTitle'), 'ticker': None,
            'issuer': p.get('sponsorCollaboratorsModule', {}).get('leadSponsor', {}).get('name'),
            'source_url': 'https://clinicaltrials.gov/study/' + nct,
            'source_updated_at': status.get('lastUpdatePostDateStruct', {}).get('date'),
            'date_status': completion.get('type'),
            'date_is_readout_or_fda_decision': False,
            'validation_status': 'REGISTRY_DATE_ONLY_NOT_CONFIRMED_READOUT',
            'binary_event_risk': True})
    return events


def fda_events(html, now):
    """Only explicit day dates in FDA calendar rows; no guessed PDUFA dates."""
    soup = BeautifulSoup(html, 'html.parser')
    events = []
    for row in soup.select('tr, .views-row'):
        text = ' '.join(row.stripped_strings)
        # Numeric calendar dates and explicit month/day/year are accepted.
        candidates = re.findall(r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2},? 20\d{2}\b|\b\d{1,2}/\d{1,2}/20\d{2}\b', text)
        days = []
        for value in candidates:
            for fmt in ('%B %d, %Y', '%B %d %Y', '%m/%d/%Y'):
                try:
                    days.append(datetime.strptime(value, fmt).date())
                    break
                except ValueError:
                    pass
        for day in sorted(set(days)):
            if now.date() <= day <= now.date() + timedelta(days=90):
                events.append({'event_id': hashlib.sha256((text + str(day)).encode()).hexdigest()[:20],
                    'event_date': day.isoformat(), 'event_type': 'FDA_ADVISORY_COMMITTEE_CALENDAR',
                    'title': text[:1200], 'ticker': None, 'issuer': None,
                    'source_url': FDA, 'date_status': 'OFFICIAL_CALENDAR_LISTING',
                    'validation_status': 'MEETING_DATE_NOT_APPROVAL_OR_PDUFA',
                    'binary_event_risk': True})
    return events


def rss_leads(xml, region, provider, now):
    tree = ET.fromstring(xml)
    leads = []
    for item in tree.findall('.//item')[:30]:
        title = item.findtext('title', '')
        url = item.findtext('link', '')
        try:
            published = parsedate_to_datetime(item.findtext('pubDate', '')).astimezone(timezone.utc)
        except (ValueError, TypeError, AttributeError):
            continue
        if not now - timedelta(days=7) <= published <= now:
            continue
        if urlparse(url).scheme != 'https':
            continue
        # Explicit ticker strings are pointers only; entity identity still needs review.
        matches = ticker_pointers(title)
        summary = re.sub(r'<[^>]*>', ' ', item.findtext('description', '')[:3000])
        lead = earnings_lead(' '.join((title+' '+summary).split()), now)
        leads.append({'lead_id': hashlib.sha256(url.encode()).hexdigest()[:20],
            'title': title, 'source_url': url, 'published_at_utc': published.isoformat(),
            'first_observed_at_utc': now.isoformat(), 'region': region,
            'provider': provider, 'ticker_pointers': matches, 'earnings_lead': lead,
            'validation_status': 'SECONDARY_LEAD_PRIMARY_ISSUER_CONFIRMATION_REQUIRED',
            'valuation_required_for_discovery': False, 'buy_signal': False})
    return leads


def collect(now, fetch=None):
    def default_fetch(url, params=None):
        r = requests.get(url, params=params, timeout=18,
            headers={'User-Agent': 'ChampionshipResearch/9.6', 'Accept': '*/*'})
        r.raise_for_status()
        return r.text
    fetch = fetch or default_fetch
    health = {}; events = []; leads = []
    jobs = []
    for region, query in REGIONS.items():
        jobs.append((region, query))
    jobs.append(('EARNINGS_DATES', '"will release" OR "will report" "financial results" earnings'))
    jobs.extend([('BIOTECH_READOUTS', 'biotech phase 3 topline results upcoming clinical data readout'), ('BIOTECH_FDA', 'biotech upcoming FDA PDUFA decision advisory committee'), ('ISSUER_EVENTS', 'company announces upcoming investor update clinical results conference call'), ('EARNINGS_CATALYSTS', 'stocks upcoming earnings guidance surprise contract award'), ('SMMT_WATCH', 'Summit Therapeutics ivonescimab clinical trial corporate update'), ('NVDA_WATCH', 'Nvidia earnings guidance product announcement')])

    def region_job(item):
        region, query = item
        results = []; statuses = {}
        # Independent provider fallback; a failure is never interpreted as no news.
        for provider, url, params in (
            ('google', 'https://news.google.com/rss/search', {'q': query + ' when:7d', 'hl':'en-AU', 'gl':'AU', 'ceid':'AU:en'}),
            ('bing', 'https://www.bing.com/news/search', {'q': query, 'format':'rss'})):
            try:
                found = rss_leads(fetch(url, params), region, provider, now)
                statuses[provider] = {'status':'OK' if found else 'EMPTY_VALID_FEED', 'count':len(found)}
                results.extend(found)
                if found and region in REGIONS:
                    break
            except Exception as exc:
                statuses[provider] = {'status':'UNAVAILABLE', 'error':type(exc).__name__}
        return region, results, statuses

    with ThreadPoolExecutor(max_workers=9) as pool:
        for region, found, statuses in pool.map(region_job, jobs):
            leads.extend(found); health[region] = statuses
    if any(not any(p.get('count',0)>0 for p in health.get(region,{}).values()) for region in REGIONS):
        endpoints=[
            'https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20About%20Public%20Companies',
            'https://www.globenewswire.com/RssFeed/subjectcode/17-Press%20Releases',
            'https://www.globenewswire.com/rssfeed']
        attempts=[]; unique={}
        for url in endpoints:
            try:
                body=fetch(url,None)
                found=rss_leads(body,'GLOBAL_ISSUER_DISTRIBUTION','globenewswire',now)
                attempts.append({'status':'OK' if found else 'EMPTY_VALID_FEED','count':len(found),'source_url':url})
                for lead in found:unique[lead['lead_id']]=lead
                if found:break
            except Exception as exc:
                attempts.append({'status':'UNAVAILABLE','error':type(exc).__name__,'source_url':url,
                    'http_status':getattr(getattr(exc,'response',None),'status_code',None)})
        leads.extend(unique.values())
        health['global_newswire_fallback']={'status':'OK' if unique else 'COVERAGE_UNVERIFIED','count':len(unique),
            'source_url':attempts[-1]['source_url'],'attempts':attempts,
            'coverage':'Direct issuer distribution leads; identity and statement contents require primary reconciliation'}
    if health.get('global_newswire_fallback',{}).get('status')!='OK' and any(not any(p.get('count',0)>0 for p in health.get(region,{}).values()) for region in REGIONS):
        url='https://www.prnewswire.com/rss/news-releases-list.rss'
        try:
            found=rss_leads(fetch(url,None),'GLOBAL_ISSUER_DISTRIBUTION','prnewswire',now)
            leads.extend(found)
            health['independent_newswire_fallback']={'status':'OK' if found else 'EMPTY_VALID_FEED','count':len(found),'source_url':url,
                'coverage':'Bounded general issuer distribution leads; ticker and materiality unverified'}
        except Exception as exc:
            health['independent_newswire_fallback']={'status':'UNAVAILABLE','source_url':url,'error':type(exc).__name__,
                'http_status':getattr(getattr(exc,'response',None),'status_code',None)}
    for name, url, params, parser in (
        ('fda_calendar', FDA, None, fda_events),
        ('clinicaltrials_phase3', TRIALS, {'format':'json', 'pageSize':100,
            'query.term':'AREA[Phase]PHASE3 AND AREA[PrimaryCompletionDate]RANGE[' + now.date().isoformat() + ',' + (now.date()+timedelta(days=90)).isoformat() + ']'},
            lambda body, clock: trial_events(json.loads(body), clock))):
        try:
            body = fetch(url, params)
            found = parser(body, now)
            events.extend(found)
            health[name] = {'status':'OK' if found else 'NO_PARSED_EVENTS_REVIEW_COVERAGE',
                'count':len(found), 'source_url':url,
                'response_sha256':hashlib.sha256(body.encode()).hexdigest(),
                'coverage':'Bounded first page; not exhaustive; zero parsed events does not establish no events'}
        except Exception as exc:
            health[name] = {'status':'UNAVAILABLE', 'source_url':url, 'error':type(exc).__name__}
    # Federal Register notices are primary discovery evidence, not PDUFA dates.
    # An advisory meeting notice's publication date must never become its event date.
    if health.get('fda_calendar',{}).get('status')!='OK':
        url='https://www.federalregister.gov/api/v1/documents.json'
        try:
            body=fetch(url,{'conditions[agencies][]':'food-and-drug-administration',
                'conditions[term]':'advisory committee meeting',
                'conditions[publication_date][gte]':(now.date()-timedelta(days=120)).isoformat(),
                'per_page':50,'order':'newest'})
            payload=json.loads(body);found=[]
            for doc in payload.get('results',[]):
                title=doc.get('title') or '';source=doc.get('html_url') or ''
                try:day=date.fromisoformat(doc['publication_date'])
                except (ValueError,KeyError,TypeError):continue
                if not now.date()-timedelta(days=120)<=day<=now.date() or urlparse(source).hostname not in ('www.federalregister.gov','federalregister.gov') or urlparse(source).scheme!='https':continue
                if not re.search(r'advisory committee|advisory panel',title,re.I):continue
                found.append({'lead_id':hashlib.sha256(source.encode()).hexdigest()[:20],
                    'title':title,'source_url':source,'publication_date':day.isoformat(),
                    'published_at_utc':None,'first_observed_at_utc':now.isoformat(),'region':'BIOTECH_FDA',
                    'provider':'federal_register','ticker_pointers':[],
                    'validation_status':'OFFICIAL_NOTICE_MEETING_DATE_REVIEW_REQUIRED',
                    'valuation_required_for_discovery':False,'buy_signal':False})
            leads.extend(found)
            health['fda_notice_fallback']={'status':'OK' if found else 'NO_PARSED_NOTICES_COVERAGE_UNVERIFIED',
                'count':len(found),'source_url':url,'coverage':'Official notice pointers only; no inferred meeting or approval date'}
        except Exception as exc:
            health['fda_notice_fallback']={'status':'UNAVAILABLE','source_url':url,'error':type(exc).__name__,
                'http_status':getattr(getattr(exc,'response',None),'status_code',None)}
    from operational_health_105 import supplemental_sources
    extra, extra_health, social, social_health = supplemental_sources(now,fetch,rss_leads,ticker_pointers,health)
    leads.extend(extra)
    health["supplemental_sources"] = extra_health
    health["social_search_index"] = social_health
    # Keep social results out of the financial candidate pipeline.
    health["social_lead_count"] = len(social)
    if social:
        health["social_lead_sample"] = [{k:r.get(k) for k in ("title","source_url","published_at_utc","provider","validation_status")} for r in social[:6]]
    return events, leads, health


def calendar(events, days, now):
    return sorted([dict(e, days_ahead=(date.fromisoformat(e['event_date'])-now.date()).days)
        for e in events if now.date() <= date.fromisoformat(e['event_date']) <= now.date()+timedelta(days=days)],
        key=lambda e:(e['event_date'],e['event_id']))


def fast_entry(candidate, packet, now):
    """A separate research gate. No complete 200-stock valuation dependency."""
    missing = []
    facts = packet.get('facts', {}) if packet else {}
    if not evidence_record(packet, now, 30):
        missing.append('RECENT_RECONCILED_PRIMARY_RESEARCH_PACKET')
    if facts.get('ticker') != candidate.get('ticker'):
        missing.append('LISTED_ISSUER_IDENTITY')
    for key in ('cash_runway_months', 'dilution_reviewed', 'catalyst_confirmed', 'downside_reviewed'):
        value = facts.get(key)
        if key == 'cash_runway_months':
            if number(value) is None or value < 12:
                missing.append('CASH_RUNWAY_OR_FINANCING_PLAN')
        elif value is not True:
            missing.append(key.upper())
    quote = candidate.get('quote', {}) or {}
    stamp = timestamp(quote.get('as_of_utc'))
    if not stamp or not timedelta(0) <= now-stamp <= timedelta(minutes=15):
        missing.append('FRESH_TIMESTAMPED_QUOTE')
    for key in ('price', 'median_daily_dollar_volume'):
        if number(quote.get(key)) is None or quote[key] <= 0:
            missing.append(key.upper())
    if number(quote.get('median_daily_dollar_volume')) is not None and quote['median_daily_dollar_volume'] < 150000:
        missing.append('INSUFFICIENT_DAILY_DOLLAR_LIQUIDITY')
    spread = number(quote.get('spread_pct'))
    if spread is None or not 0 <= spread <= 1:
        missing.append('EXECUTABLE_SPREAD_REVIEW')
    return {'ticker':candidate.get('ticker'), 'status':'READY_FOR_HUMAN_RESEARCH_REVIEW' if not missing else 'RESEARCH_REQUIRED',
        'missing_inputs':missing, 'comprehensive_valuation_dependency':False,
        'quote':quote, 'valuation':scenario_preview(packet, quote, now), 'entry_limit':None, 'buy_signal':False, 'orders_enabled':False}


def point_in_time(ticker, snapshots, cutoff):
    eligible = [s for s in snapshots if s.get('ticker') == ticker and timestamp(s.get('observed_at_utc'))
        and timestamp(s['observed_at_utc']) <= cutoff
        and (timestamp(s.get('archived_at_utc')) or timestamp(s['observed_at_utc'])) <= cutoff]
    eligible.sort(key=lambda s:s['observed_at_utc'])
    return {'ticker':ticker, 'cutoff_utc':cutoff.isoformat(),
        'snapshot_count_before_cutoff':len(eligible), 'latest_pre_cutoff_snapshot':eligible[-1] if eligible else None,
        'status':'PRE_MOVE_RECORDS_RECOVERED_REVIEW_REQUIRED' if eligible else 'POINT_IN_TIME_EVIDENCE_GAP',
        'missed_executable_buy_verified':False,
        'missing_evidence':['Contemporaneous issuer catalyst publication and first detection',
            'Pre-move bid/ask spread, liquidity and order feasibility',
            'Contemporaneous entry decision and downside assessment'],
        'hindsight_prices_used_as_entry':False}


def archived_snapshots(root, ticker):
    """Read actual Git blobs, retaining commit + report timestamps and hashes."""
    command = ['git', 'log', '-80', '--format=%H', '--', 'reports/dynamic_earnings_92_latest.json']
    r = subprocess.run(command, cwd=root, capture_output=True, text=True)
    snapshots = []
    for commit in r.stdout.splitlines():
        path = 'reports/dynamic_earnings_92_latest.json'
        blob = subprocess.run(['git','show',commit+':'+path], cwd=root, capture_output=True, text=True)
        try:
            obj = json.loads(blob.stdout)
        except ValueError:
            continue
        row = next((x for x in obj.get('companies',[]) if x.get('ticker')==ticker), None)
        if row:
            snapshots.append({'ticker':ticker, 'observed_at_utc':obj.get('published_at_utc'),
                'archived_at_utc':subprocess.run(['git','show','-s','--format=%cI',commit],cwd=root,capture_output=True,text=True).stdout.strip(),
                'commit':commit, 'path':path, 'sha256':hashlib.sha256(blob.stdout.encode()).hexdigest(),
                'price':row.get('price'), 'quote_date':row.get('quote_date'),
                'forward':row.get('forward'), 'forward_missing_inputs':row.get('forward_missing_inputs'),
                'credible_forward_candidate':row.get('credible_forward_candidate')})
    return snapshots


def run(root=ROOT, now=None, offline=False):
    now = now or datetime.now(timezone.utc)
    events, leads, health = ([],[],{'all':{'status':'OFFLINE'}}) if offline else collect(now)
    base = {'schema_version':'9.6-independent-research-1', 'published_at_utc':now.isoformat(),
        'orders_enabled':False,'orders_generated':0,'source_health':health,
        'valuation_completion_required':False}
    out = root/'reports'/'opportunities'
    out.mkdir(parents=True,exist_ok=True)
    previous_queue = load_rows(out/'persistent_research_queue_100.json')
    # Read chunked prior reports before replacing old part files.
    from decision_learning_103 import append_journal, learning_metrics, archive_nonmaterial
    prior_journal = load_rows(out/'decision_journal_103.json')
    prior_archive = load_rows(out/'archived_research_103.json')
    for days in (7,14,30,90):
        write(out/f'catalysts_{days}d.json', dict(base, horizon_days=days, events=calendar(events,days,now),
            coverage='Official FDA meetings and registered phase 3 completion estimates; issuer dates only when reviewed. Not all PDUFA or readout dates are publicly announced.'))
    # Reviewed issuer events can supply PDUFA, earnings, investor days and trial
    # readouts with primary provenance. No dates are inferred from price moves.
    reviewed = read(root/'settings/catalyst_events_96.json',{}).get('events',[])
    valid = []
    for record in reviewed:
        if not evidence_record(record,now,180) or record.get('reviewed_on','') > now.date().isoformat():
            continue
        e = record['facts']
        try:
            date.fromisoformat(e['event_date'])
        except (KeyError,ValueError,TypeError):
            continue
        if e.get('event_id') and e.get('event_type') and e.get('title'):
            valid.append(dict(e,source_url=record['source_url'],validation_status='REVIEWED_PRIMARY_EVENT'))
    for days in (7,14,30,90):
        path=out/f'catalysts_{days}d.json';obj=read(path,{})
        obj['events']=calendar(events+valid,days,now)
        obj['reviewed_issuer_count']=len(calendar(valid,days,now))
        obj['review_status']='REVIEWED_EVENTS_PRESENT' if obj['reviewed_issuer_count'] else 'NO_REVIEWED_EVENTS_CHECK_SOURCES'
        write(path,obj)
    unique = {x['lead_id']:x for x in leads}
    pending=[dict(x['earnings_lead'],source_url=x['source_url'],published_at_utc=x['published_at_utc'])
             for x in leads if x.get('earnings_lead')]
    write(out/'earnings_review.json',dict(base,leads=list({x['source_url']:x for x in pending}.values())))
    write(out/'global_discovery.json',dict(base,leads=list(unique.values()),
        scope='Global regional queries independent of the fixed 200; ticker pointers require issuer identity review'))
    registry = read(root/'reports/discovery_watchlist.json',{}).get('candidates',{})
    packets = read(root/'settings/fast_entry_packets_96.json',{}).get('companies',{})
    candidates = upcoming_candidates(list(registry.values()), valid, now)
    # Prioritize time-sensitive research independently of valuation completion.
    # Headline pointers remain unverified and do not change any buy/entry gate.
    queue = prioritize_queue([dict(fast_entry(c,packets.get(c.get('ticker')),now),
        catalyst=c.get('catalyst')) for c in candidates], list(unique.values()), now)
    write(out/'fast_entry_research.json',dict(base,candidates=queue))
    directory, filings, primary_health = primary_pointers(now, offline=offline)
    persistent = enrich_queue(queue, previous_queue, directory, filings, packets, now)
    persistent, archived = archive_nonmaterial(prior_archive,persistent,now)
    write(out/'archived_research_103.json',dict(base,candidates=archived,coverage={'archived':len(archived)}))
    write(out/'persistent_research_queue_100.json',dict(base,candidates=persistent, primary_source_health=primary_health,
        coverage={'tracked':len(persistent),'identified':sum(bool(r.get('ticker')) for r in persistent),
                  'provisional_limits':sum((r.get('valuation_preview') or {}).get('provisional_entry_limit') is not None for r in persistent),
                  'carried_forward':sum(bool(r.get('carried_forward')) for r in persistent)},
        limitations='Primary filing references require content review; scenarios require reviewed packets; no automatic orders.'))
    from decision_intelligence_101 import enrich
    enriched, comparisons, asx_leads, decision_health, primary_screens = enrich(root,persistent,directory,now,offline=offline)
    journal_now = datetime.now(timezone.utc) if not offline else now
    journal = append_journal(prior_journal,enriched,journal_now)
    learning, post_detection = learning_metrics(journal,journal_now)
    write(out/'decision_journal_103.json',dict(base,candidates=journal,coverage={'rolling_days':90,'rows':len(journal)}))
    write(out/'learning_103.json',dict(base,candidates=post_detection,coverage=learning))
    write(out/'primary_catalyst_screens_103.json',dict(base,candidates=primary_screens,
        coverage={'screens':len(primary_screens),'issuer_window_leads':sum(len(r.get('issuer_windows',[])) for r in primary_screens)},
        limitations='Issuer wording only; quarter/month windows are not invented exact event dates.'))
    write(out/'decision_intelligence_101.json',dict(base,candidates=enriched,coverage=decision_health,
        limitations='Primary financial observations and historical sensitivities only; no automatic buy signal or verified spread.'))
    write(out/'decision_observations_101.json',dict(base,candidates=comparisons,coverage={'comparisons':len(comparisons)},
        limitations='Successive timestamped observations including losses; not backtested or realised trades.'))
    write(out/'asx_discovery_101.json',dict(base,candidates=asx_leads,coverage=decision_health['asx']))
    from sector_models_96 import assess_registry
    write(out/'sector_research.json',dict(base,companies=assess_registry(root,now)))
    audits=[]
    for ticker in ('SMMT','NVDA'):
        snapshots=archived_snapshots(root,ticker)
        config=read(root/'settings/missed_events_96.json',{}).get('companies',{}).get(ticker,{})
        cutoff=timestamp(config.get('conservative_pre_event_cutoff_utc'))
        audit=point_in_time(ticker,snapshots,cutoff) if cutoff else point_in_time(ticker,snapshots,now-timedelta(days=1))
        audit.update(event_context=config,archived_snapshot_count=len(snapshots),
            primary_evidence_retrieved_after_event=True,
            contemporaneous_detection_proven=False,
            classification='RETROSPECTIVE_PROCESS_AUDIT_WITH_EXPLICIT_EVIDENCE_GAPS',
            original_watchlist_member=any(line.split(',')[0]==ticker for line in (root/'watchlist.csv').read_text().splitlines()),
            current_discovery_registry_member=ticker in registry,
            corrective_action='Independent catalyst/issuer research queue bypasses comprehensive valuation completion; binary event risk and executable quotes still require review')
        audits.append(audit)
    # Persist the verified chronology separately from observed price/decision records.
    write(out/'missed_opportunity_audits.json',dict(base,audits=audits,
        alert_delivery_status='NOT_VERIFIED_BY_REPOSITORY',
        limitation='Recorded repository observation does not establish notification delivery, executable price or missed profit.'))
    # Old chunked files were needed by all prior-state readers; now replace them.
    for obsolete in out.glob('*.part*.json'):
        obsolete.unlink()
    # Migrate only the known legacy execution report's missing independence flag.
    # Preserve its original timestamp, thresholds, evidence, and all safety checks.
    legacy=out/'execution_intelligence_104.json'
    if legacy.exists():
        obj=read(legacy,{})
        if (obj.get('schema_version')=='10.4.1' and
                'valuation_completion_required' not in obj and
                obj.get('orders_enabled') is False and obj.get('orders_generated')==0):
            # Match the producer: this report consumes whatever evidence is available.
            obj['valuation_completion_required']=False
            write(legacy,obj)
    files=[]
    # Bounded indexed chunks keep every discovery lead retrievable via Contents API.
    for path in sorted(out.glob('*.json')):
        if path.name=='manifest.json' or '.part' in path.name:
            continue
        body=path.read_bytes()
        if len(body)>=100000:
            obj=json.loads(body);key=next(k for k in ('events','leads','candidates','companies','audits') if isinstance(obj.get(k),list))
            rows=obj.pop(key);parts=[];batch=[]
            for row in rows:
                trial=dict(obj,**{key:batch+[row]})
                if len((json.dumps(trial, indent=2, allow_nan=False)+'\n').encode())>85000 and batch:
                    part=path.stem+f'.part{len(parts):03}.json';write(out/part,dict(obj,**{key:batch}));parts.append(part);batch=[]
                batch.append(row)
            if batch:
                part=path.stem+f'.part{len(parts):03}.json';write(out/part,dict(obj,**{key:batch}));parts.append(part)
            write(path,dict(obj,parts=parts,record_count=len(rows)))
        files.append(path.name)
    for path in out.glob('*.json'):
        if path.name!='manifest.json':
            assert path.stat().st_size<100000, path
    write(out/'manifest.json',dict(base,files=[{'path':'reports/opportunities/'+p.name,
        'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in sorted(out.glob('*.json')) if p.name!='manifest.json']))
    return {'events':len(events)+len(valid),'global_leads':len(unique),'fast_research_candidates':len(queue),'source_health':health}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--offline',action='store_true');parser.add_argument('--root',type=Path,default=ROOT)
    args=parser.parse_args();print(json.dumps(run(args.root,offline=args.offline),indent=2))
