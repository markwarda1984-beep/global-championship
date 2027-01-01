"""Issuer reviews and coverage accounting. No broker connection or order path."""
from collections import Counter
from datetime import date, datetime
import math
import re

from championship_110 import read, positive, recent


def annual_check(series, stock, now):
    """Cross-check matched annual SEC facts without projecting them into a TTM period."""
    if (not stock.get('cik') or str(series.get('cik')) != str(stock['cik'])
            or series.get('ticker') != stock.get('ticker')
            or not str(series.get('source_url')).startswith('https://data.sec.gov/')
            or not re.fullmatch('[0-9a-f]{64}', series.get('evidence_hash_sha256') or '')):
        return {'gap':'VERIFY_ISSUER_AND_FILING'}
    if not recent(series.get('observed_utc'), now, 7*86400):
        return {'gap':'REFRESH_SEC_SERIES'}
    annual = series.get('annual_facts') or {}
    by_period = {}
    for key in ('operating_cash_flow','capex','net_income'):
        for fact in annual.get(key, []):
            value = fact.get('value')
            if (fact.get('unit') != 'USD' or fact.get('form') not in ('10-K','10-K/A')
                    or not fact.get('accession') or type(value) not in (float,int) or not math.isfinite(value)):
                continue
            try:
                start, end, filed = (date.fromisoformat(fact[k]) for k in ('start','end','filed'))
            except (TypeError,KeyError,ValueError):
                continue
            if not (330 <= (end-start).days <= 400 and end <= filed <= now.date()
                    and (now.date()-end).days <= 550):
                continue
            group = by_period.setdefault((end,filed,start,fact['accession']), {})
            group.setdefault(key,set()).add(value)
    if not by_period:
        return {'gap':'CURRENT_ANNUAL_USD_FILING_REQUIRED'}
    period = max(by_period)
    group = by_period[period]
    if len(group)!=3 or any(len(v)!=1 for v in group.values()):
        return {'gap':'RECONCILE_LATEST_PERIOD_AND_ACCESSION'}
    op, capex, profit = (next(iter(group[k])) for k in ('operating_cash_flow','capex','net_income'))
    if capex < 0:
        return {'gap':'CHECK_CAPEX_SIGN'}
    return dict(year_end=period[0].isoformat(), accession=period[3], fcf_usd=op-capex,
                profit_usd=profit, source=series['source_url'])


def sector_registry(folder, now):
    if not (folder.parent/'settings/sector_packets_96.json').exists():
        return {}
    from sector_models_96 import assess_registry
    return {r['ticker']:r for r in assess_registry(folder.parent,now) if r.get('ticker')}


def route(info):
    name = str(info.get('industry') or '').lower()
    for terms, method in (
        (('biotech','pharmaceut'), 'BIOTECH_RNPV'),
        (('reit','real estate'), 'REIT_AFFO'),
        (('bank',), 'BANK_RESIDUAL_INCOME'),
        (('metal mining','gold','mining','oil & gas production','exploration'), 'RESOURCE_PROJECT_NAV'),
        (('refining','aluminum','steel'), 'CYCLICAL_MID_CYCLE')):
        if any(term in name for term in terms):
            return method
    return None


def evaluate(folder, ranked, checks, sectors, decisions, now, stamp):
    previous = read(folder/'execution_104/decisions_120.json', {})
    last = previous.get('rotation', {})
    # Keep a negative decision during outages, including when a case rotates out.
    for r in ranked:
        t = r['ticker']
        hold = previous.get('holds',{}).get(t)
        if (hold and r['decision'] not in ('WAIT FOR PRICE','REJECT','CONDITIONAL BUY') and hold['key']==identity(r)
                and recent(hold['at'],now,7*86400)):
            r.update(decision='REJECT', reasons=['PRIOR_VETO_RECHECK_REQUIRED',hold['reason']], hold=hold)
        if not r.get('hold') and r['decision'] in ('REJECT','WAIT FOR PRICE') and r['reviewed']:
            r['hold']=dict(key=identity(r),at=now.isoformat(),reason=r['reasons'][0])
        if r['decision']=='WAIT FOR PRICE':
            r['review_limit']=min(d['entry_limit'] for d in decisions[t])
    pool=[r for r in ranked if r['current'] and not r.get('hold')
          and (r['historical'] or r['catalyst'] or r['ticker'] in checks or r['ticker'] in sectors)]
    # Preserve the front of the queue and rotate the rest across companies.
    # Reserve specialist capacity for names that cannot use the generic model.
    specialist=[r for r in pool[30:] if r['ticker'] in sectors or route(r['signals'])]
    extra=sorted(specialist,key=lambda r:last.get(r['ticker'],''))[:15]
    reserved={r['ticker'] for r in extra}
    rest=[r for r in pool[30:] if r['ticker'] not in reserved]
    selected=pool[:30]+extra+sorted(rest,key=lambda r:(last.get(r['ticker'],''), not bool(r['historical'])))[:70-len(extra)]
    # Retain the original rotation and research queue. Also consume every
    # already matched annual filing, without spending additional SEC requests.
    core={r['ticker'] for r in selected}
    selected.extend(r for r in pool if r['ticker'] not in core
                    and 'fcf_usd' in checks.get(r['ticker'],{}))
    for r in selected:
        t=r['ticker']
        check=checks.get(t) or {'gap':r.get('gap') or 'PRIMARY_STATEMENTS_REQUIRED'}
        packet=sectors.get(t) or {}
        method=packet.get('method') or route(r['signals'])
        info=dict(ticker=t, method=method or 'ANNUAL_CASH_CONVERSION', financials=check,
                  price=r['price'], currency=r['currency'], as_of=r['as_of'])
        if method:
            if packet.get('scenarios') and packet.get('currency')==r['currency']:
                info.update(specialist_scenarios=packet['scenarios'],source=packet.get('source_url'))
                action='VERIFY_CURRENT_SPECIALIST_ASSUMPTIONS'
            else:
                action='RECONCILE_'+method+'_PACKET'
        elif check.get('gap'):
            action=check['gap']
        elif check['fcf_usd'] <= 0 or check['profit_usd'] <= 0:
            action='REVIEW_LOSS_OR_NONPOSITIVE_CASH_FLOW'
        else:
            info['annual_cash_conversion']=round(check['fcf_usd']/check['profit_usd'],4)
            action='VERIFY_TTM_FINANCING_AND_DILUTION'
        m=r['historical']
        if m:
            info['historical_base_gap_pct']=round(100*(m['base']/r['price']-1),2)
        info['next_check']=action
        r['review120' if t in core else 'additional_review120']=info
        if r['decision']=='UNSCREENED FOR DECISION':
            r.update(decision='FURTHER RESEARCH',reasons=[action])


def identity(r):
    return [r['currency'], r['signals']['cik'], r['signals']['exchange']]


def publish_review(out, report, ranked, execution, now):
    from research_111 import dump
    path=out/'decisions_120.json'
    prior=read(path,{})
    rotation=prior.get('rotation',{})
    reviews=[r['review120'] for r in ranked if 'review120' in r]
    for entry in reviews:
        rotation[entry['ticker']]=now.isoformat()
    rotation=dict(sorted(rotation.items(),key=lambda x:x[1],reverse=True)[:500])
    extra=[r['additional_review120'] for r in ranked if 'additional_review120' in r]
    all_reviews=reviews+extra
    live={r['ticker'] for r in ranked if r['reviewed']}
    checked={i['ticker'] for i in all_reviews}
    gaps=[k for k,v in execution.get('input_vintages',{}).items() if v.get('status')=='STALE_INPUT']
    counts=Counter(report['decisions'])
    follow=observe(out,report,ranked,now)
    for key in ('BUY NOW','CONDITIONAL BUY','WAIT FOR PRICE','FURTHER RESEARCH','REJECT',
                'UNSCREENED FOR DECISION','DATA UNAVAILABLE'):
        counts.setdefault(key,0)
    if sum(counts.values())!=len(ranked) or any(r.get('hold') for r in report['top10']):
        raise ValueError('Decision reconciliation failed')
    holds={r['ticker']:r['hold'] for r in ranked if r.get('hold')}
    # Keep at most the last 250 timed vetoes in the compact summary.
    holds=dict(sorted(holds.items(),key=lambda kv:kv[1]['at'],reverse=True)[:250])
    wait={r['ticker']:[r['price'],r['review_limit'],r['currency']] for r in ranked if r.get('review_limit')}
    summary=dict(version='12.0',orders_enabled=False,orders_generated=0,budget_aud=1000,
                 published_at_utc=report['published_at_utc'],screen_utc=report['screen_utc'],
                 inputs_current=report['inputs_current'],stale_dependencies=gaps,counts=dict(counts),
                 quote_gaps=dict(Counter(r['quote_gap'] for r in ranked if r.get('quote_gap'))),
                 unscreened_gaps=dict(Counter(r.get('gap') or 'PRIMARY_STATEMENTS_REQUIRED'
                    for r in ranked if r['decision']=='UNSCREENED FOR DECISION').most_common(12)),
                 upstream_reviewed=len(live),local_checks=len(checked),distinct_reviewed=len(live|checked),
                 matched_annual_records=sum('fcf_usd' in x['financials'] for x in all_reviews),
                 local_target=100,additional_matched_checks=len(extra),scenario_target=2000,scenarios=report['historical_scenarios'],
                 rotation=rotation,holds=holds,wait_for_price=wait,follow_up=follow)
    dump(path,summary)
    # Preserve the original inline rows for existing consumers and index
    # additional evidence within the same per-file publication size guard.
    for path in out.glob('issuer_checks_120_[0-9]*.json'):
        path.unlink()
    parts=[]
    for start in range(0,len(extra),75):
        name=f'issuer_checks_120_{len(parts):03}.json'
        dump(out/name,dict(screen_utc=report['screen_utc'],orders_enabled=False,
                           rows=extra[start:start+75]))
        parts.append(name)
    dump(out/'issuer_checks_120.json',dict(screen_utc=report['screen_utc'],rows=reviews,
         additional_parts=parts,total_rows=len(all_reviews),orders_enabled=False))
    lines=['## Championship 12.0 decision coverage','',
           f"{len(live)} issuers reviewed by the decision engine and {len(checked)} local evidence checks, covering {len(live|checked)} distinct equities.",
           '',f"{summary['matched_annual_records']} local checks matched annual filing figures. Historical scenarios cover {summary['scenarios']} of the 2,000 target.",
           '', '[Decision counts and holds](decisions_120.json) · [Issuer checks](issuer_checks_120.json)','']
    if not report['inputs_current']:
        lines.extend(['Entry alerts withheld. Check '+(', '.join(gaps) or 'input timestamps')+'.',''])
    lines.extend(f'- {k} — {v:,}' for k,v in sorted(counts.items()))
    if wait:
        lines.extend(['','### Waiting for price',''])
        lines.extend(f'- {t} · {ccy} {px} · reviewed limit {limit}' for t,(px,limit,ccy) in wait.items())
    with (out/'TOP10.md').open('a') as f:
        f.write('\n'+'\n'.join(lines)+'\n')


def observe(out,report,ranked,now):
    """Freeze observations at publication and audit later samples of the same listing."""
    from research_111 import dump
    path=out/'follow_up_120.json'
    history=read(path,{}).get('observations',[])
    by={r['ticker']:r for r in ranked}
    stale=0
    flags=[]
    for item in history:
        r=by.get(item['ticker'])
        if not r or not r['current'] or item['key']!=identity(r):
            stale+=1
            continue
        if datetime.fromisoformat(r['as_of']) <= datetime.fromisoformat(item['last']):
            continue
        if datetime.fromisoformat(r['as_of']) <= datetime.fromisoformat(item['published']):
            continue
        change=100*(r['price']/item['price']-1)
        item.update(last=r['as_of'],change_pct=round(change,2))
        for flag,hit in [('gain',change>=10),('loss',change<=-10)]:
            if hit and flag not in item:
                item[flag]=r['as_of']
                flags.append([item['ticker'],item['initial'],flag,round(change,2)])
    if report['inputs_current']:
        seen={(x['ticker'],x['initial']) for x in history if recent(x['published'],now,30*86400)}
        for r in ranked:
            key=(r['ticker'],r['decision'])
            if (r['reviewed'] and r['current'] and key not in seen and
                    r['decision'] in ('CONDITIONAL BUY','REJECT','WAIT FOR PRICE')):
                history.append(dict(ticker=r['ticker'],initial=r['decision'],price=r['price'],
                                    last=r['as_of'],published=now.isoformat(),key=identity(r)))
    dump(path,dict(observations=history[-200:],new_flags=flags,orders_enabled=False))
    return dict(new_sample_flags=len(flags),missing_or_changed=stale,
                interpretation='Sampled changes only. Check splits, dividends, trading costs and source timing.')
