"""Research queues, prospective scorekeeping and feedback. No trading permissions."""
import csv
import json
from datetime import datetime
from pathlib import Path
from collections import Counter

from research_integrity import checked_move, range_fields, finite
from championship_110 import positive, recent, read, indexed


def dump(path, obj):
    raw = json.dumps(obj, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) >= 100000:
        raise ValueError('Oversize ' + path.name)
    path.write_bytes(raw)


def signals(stock, quote):
    move = quote.get('change_from_range_start_pct')
    review = quote.get('move_review')
    if move is not None and checked_move(move) is None:
        review = 'VERIFY_PRICE_SCALE_OR_CORPORATE_ACTION'
    raw = quote.get('raw_move_pct', move) if review else None
    move = None if review else checked_move(move)
    cap = stock.get('market_cap_provider_snapshot')
    return dict(micro=positive(cap) and cap < 300_000_000,
                emerging=stock.get('emerging_industry_pointer') is True,
                move=move, move_review=review, raw_move_pct=raw if finite(raw) else None,
                session=quote.get('session_freshness_status'), sector=stock.get('sector'), industry=stock.get('industry'),
                cik=stock.get('cik'), exchange=stock.get('exchange'))


def queues(ranked):
    pools = {key: [] for key in ('value','cycle','micro','events','emerging')}
    active, urgent, detailed = [], [], []
    for r in ranked:
        if not r['current']:
            continue
        info = r['signals']
        m, e = r['historical'], r['catalyst']
        head = r['research_headroom_pct']
        move = info['move']
        double = bool(m and m['bull'] >= 2*r['price'])
        tags = []
        if r['plan']:
            tags.append('conditional')
        if e and e['days'] <= 7:
            tags.append('reviewed_event')
        if move is not None and move >= 10:
            tags.append('range_gain')
        if tags:
            urgent.append([r['ticker'], tags, move, r['decision']])
        if r['decision'] in ('REJECT', 'WAIT FOR PRICE'):
            continue
        detailed.append(r)
        if m and head > 0:
            pools['value'].append(r)
        if m and m.get('method') == 'FULL_CYCLE_NORMALIZED_EARNINGS' and head > 0:
            pools['cycle'].append(r)
        if info['micro'] and double:
            pools['micro'].append(r)
        if e:
            pools['events'].append(r)
        if info['emerging']:
            pools['emerging'].append(r)
        if r['plan'] or m or e:
            active.append(r)
    # Rank unmodelled emerging leads by available movement evidence, never by ticker alone.
    pools['emerging'].sort(key=lambda r:(not bool(r['plan']), not bool(r['catalyst']),
        not bool(r['historical']), -(r['signals']['move'] or 0)))
    urgent.sort(key=lambda x: ('conditional' not in x[1], 'reviewed_event' not in x[1], -(x[2] or 0)))
    # Preserve the strongest global decisions. Give scarce strategies first choice
    # of remaining places, then refill from the evidence-ranked universe.
    top30 = active[:30]
    chosen = {r['ticker']:r for r in top30}
    for pool in sorted(pools.values(), key=len):
        for r in pool[:20]:
            if len(chosen) < 100:
                chosen.setdefault(r['ticker'], r)
    for r in active:
        if len(chosen) >= 100:
            break
        chosen.setdefault(r['ticker'], r)
    # No alphabetical padding of the research queue. Rotate missing evidence by age.
    by_id = dict(chosen)
    for r in sorted(detailed, key=lambda x: (
            not x.get('review120'),
            x['historical'] is None and not x['catalyst'],
            not x['signals']['emerging'] and not x['signals']['micro'],
            not bool(x['signals']['cik']), x.get('attempt') or '')):
        if len(by_id) >= 500:
            break
        by_id.setdefault(r['ticker'], r)
    return top30, list(chosen.values()), list(by_id.values()), pools, urgent


def refresh_targets(root, eligible, prior, now, count):
    """Spend at most a quarter of each supplemental batch on missing or ageing evidence."""
    path = Path(root)/'reports/execution_104/research_111.json'
    try:
        last = read(path, {})
        if not recent(last.get('screen_utc'), now, 48*3600):
            return []
        targets = []
        for ticker in dict.fromkeys(last.get('refresh', [])):
            row = eligible.get(ticker)
            if not row or not row.get('cik'):
                continue
            record = prior.get(ticker, {})
            if recent(record.get('last_attempt_at_utc'), now, 86400):
                continue
            targets.append(row)
        return sorted(targets, key=lambda r:prior.get(r['ticker'],{}).get('last_attempt_at_utc') or '')[:count]
    except (ValueError, OSError, AttributeError, TypeError):
        return []


def benchmark(out, stamp, ready, top, ranked, spy, now):
    """Freeze one USD shortlist per week. Measure complete cohorts after 30 days."""
    path = out/'benchmark_111.json'
    book = read(path, {'cohorts': [], 'closed': []})
    current = {r['ticker']:r for r in ranked if r['current'] and r['currency']=='USD'}
    valid = (ready and spy.get('currency') == 'USD' and positive(spy.get('price'))
             and spy.get('source_url') and recent(spy.get('as_of_utc'), now, 86400))
    book['status'] = 'OBSERVING' if valid else 'WAITING_FOR_MATCHED_DATA'
    if valid:
        ts = datetime.fromisoformat(spy['as_of_utc'])
        def aligned(r):
            return abs((datetime.fromisoformat(r['as_of'])-ts).total_seconds()) <= 3600
        week = ts.strftime('%G-W%V')
        initial = {r['ticker']:[r['price'], r['signals']['cik'], r['signals']['exchange']]
                   for r in top if r['ticker'] in current and aligned(r)}
        if initial and book.get('last_week') != week:
            book['cohorts'].append(dict(start=ts.isoformat(), prices=initial, spy=spy['price']))
            book['last_week'] = week
        for item in list(book['cohorts']):
            days = (ts-datetime.fromisoformat(item['start'])).days
            if days < 30:
                continue
            returns = []
            for t, (px,cik,venue) in item['prices'].items():
                r = current.get(t)
                if (r and aligned(r) and r['signals']['cik']==cik and r['signals']['exchange']==venue):
                    returns.append(r['price']/px-1)
            if days <= 37 and len(returns) != len(item['prices']):
                continue
            result = dict(start=item['start'], end=ts.isoformat(), names=list(item['prices']), status='INCOMPLETE')
            if days <= 37:
                market = spy['price']/item['spy']-1
                avg = sum(returns)/len(returns)
                result.update(status='COMPLETE', basket_pct=round(100*avg,2),
                              spy_pct=round(100*market,2), excess_pp=round(100*(avg-market),2))
            book['closed'].append(result)
            book['cohorts'].remove(item)
        book['closed'] = book['closed'][-104:]
    dump(path, book)
    return book


def closed_reviews(rows):
    """Prioritise checks for the next session without changing live rankings."""
    reviews=[]
    for row in rows:
        if (row.get('current') or row.get('quote_gap')!='latest_close_over_24h'
                or row.get('hold') or row['decision']!='DATA UNAVAILABLE'
                or row['signals'].get('move_review')):
            continue
        model=row.get('historical')
        event=row.get('catalyst') or {}
        margin=None
        if model and model.get('source') and positive(row.get('price')):
            margin=round(100*(min(.85*model['base'],2*model['bear'])/row['price']-1),2)
        if not event.get('date') and (margin is None or margin<=0):
            continue
        reviews.append(dict(ticker=row['ticker'],price=row['price'],currency=row['currency'],
                            as_of=row['as_of'],event=event.get('date'),research_headroom_pct=margin,
                            source=event.get('source') or (model or {}).get('source'),
                            buy_signal=False,entry_limit=None))
    return sorted(reviews,key=lambda r:(r['event'] or '9999',-(r['research_headroom_pct'] or 0),r['ticker']))[:30]


def build(folder, report, ranked, now):
    out = folder/'execution_104'
    stamp = report['screen_utc']
    path = out/'research_111.json'
    old = read(path, {})
    top30, active, queue, pools, urgent = queues(ranked)
    top = top30[:10]
    def names(group):
        return [r['ticker'] for r in group]
    if names(top) != names(report['top10']):
        raise ValueError('Shortlist mismatch')
    spy = next((r.get('quote') or {} for r in indexed(folder/'global','screen',stamp)
                if r.get('ticker')=='SPY' and r.get('security_type')=='ETF'), {})
    book = benchmark(out, stamp, report['inputs_current'], top, ranked, spy, now)
    issues = []
    if not report['inputs_current']:
        issues.append('INPUTS_NOT_CURRENT')
    for key in ('current_quotes','historical_scenarios'):
        if report[key] < .95*old.get(key, 0):
            issues.append('DROP_OVER_5_PERCENT_'+key.upper())
    if report['current_quotes'] < .99*len(ranked):
        issues.append('QUOTE_COVERAGE_BELOW_99_PERCENT')
    if report['historical_scenarios'] < .1*len(ranked):
        issues.append('SCENARIO_COVERAGE_BELOW_10_PERCENT')
    if old.get('screen_utc') and stamp < old['screen_utc']:
        raise ValueError('Screen moved backwards')
    if book['status'] != 'OBSERVING':
        issues.append('BENCHMARK_WAITING')
    if any(a['delivery']=='UNVERIFIED' for a in report['alerts']):
        issues.append('UNVERIFIED_DELIVERY')
    if book['closed'] and book['closed'][-1].get('excess_pp',0)<0:
        issues.append('LATEST_BASKET_TRAILED_SPY')
    monitor_path = out/'monitor_111.json'
    baseline = read(monitor_path, {}).get('observations', {})
    quarantined = [(r['ticker'],r['signals']['move_review'],r['signals'].get('raw_move_pct'))
                   for r in ranked if r['signals'].get('move_review')]
    observations = {}
    moves = {}
    for r in active:
        t = r['ticker']
        key = [r['currency'], r['signals']['cik'], r['signals']['exchange']]
        prior = baseline.get(t, {})
        if prior.get('key') != key or not recent(prior.get('start'), now, 90*86400):
            prior = dict(key=key, start=r['as_of'], price=r['price'])
        if datetime.fromisoformat(r['as_of']) >= datetime.fromisoformat(prior['start']):
            fields = range_fields(r['price'], prior.get('price'))
            if fields.get('move_review'):
                quarantined.append((t,'MONITOR_'+fields['move_review'],fields.get('raw_move_pct')))
            elif 'change_from_range_start_pct' in fields:
                moves[t] = round(fields['change_from_range_start_pct'],2)
        observations[t] = prior
    dump(monitor_path,dict(screen_utc=stamp, observations=observations, change_pct=moves))
    refresh = [r['ticker'] for r in queue if r['signals']['cik'] and
               (not r['historical'] or not recent(r.get('observed'), now, 5*86400)
                or (r.get('review120') or {}).get('financials',{}).get('gap'))]
    data = dict(version='11.1', published_at_utc=report['published_at_utc'], screen_utc=stamp,
                inputs_current=report['inputs_current'], orders_enabled=False, orders_generated=0,
                top3=names(top[:3]), top10=names(top), top30=names(top30), top100=names(active),
                strategies={k:names(v[:20]) for k,v in pools.items()},
                entered=[t for t in names(top) if t not in old.get('top10',[])],
                exited=[t for t in old.get('top10',[]) if t not in names(top)],
                monitor_gain_reviews=[t for t,v in moves.items() if v>=10],
                monitor_loss_reviews=[t for t,v in moves.items() if v<=-10],
                review_count=len(queue), refresh=refresh, current_quotes=report['current_quotes'],
                historical_scenarios=report['historical_scenarios'], issues=issues,
                gaps=dict(Counter(r.get('gap') or 'NO_MODEL' for r in queue if not r['historical']).most_common(10)),
                urgent_count=len(urgent), urgent_parts=[])
    data['move_review_count'] = len(quarantined)
    data['move_review_sample'] = quarantined[:30]
    data['quote_gaps'] = dict(Counter(r.get('quote_gap') or 'unknown' for r in ranked if not r['current']))
    closed = [r for r in ranked if r.get('quote_gap')=='latest_close_over_24h']
    data['closed_session_research'] = closed_reviews(closed)
    if quarantined:
        issues.append('PRICE_MOVE_VERIFICATION_REQUIRED')
    for f in out.glob('urgent_111_*.json'):
        f.unlink()
    for i in range(0,len(urgent),250):
        filename = f'urgent_111_{i//250:03}.json'
        dump(out/filename,dict(screen_utc=stamp, rows=urgent[i:i+250]))
        data['urgent_parts'].append(filename)
    with (out/'review_500.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['priority','ticker','currency','price','as_of','decision','bear','base','bull','method','evidence_gap','event','source'])
        for i,r in enumerate(queue,1):
            m = r['historical'] or {}
            e = r['catalyst'] or {}
            row = [i,r['ticker'],r['currency'],r['price'],r['as_of'],r['decision'],m.get('bear'),m.get('base'),m.get('bull'),
                   m.get('method'),r.get('gap') if not m else '',e.get('date'),m.get('source') or e.get('source')]
            writer.writerow(["'"+x if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')) else x for x in row])
    dump(path,data)
    lines = ['## 11.1 research priorities','', '[Financial review queue](review_500.csv) · [Monitoring and diagnostics](research_111.json) · [SPY comparison](benchmark_111.json)','',
             'Shortlists prioritise research. Only conditional plans have reviewed entry limits.','']
    lines.extend([f"Equities with quotes under 24 hours old: {report['current_quotes']:,} of {len(ranked):,}. "
                  f"Latest completed session over 24 hours old: {len(closed):,}. "
                  f"Price moves awaiting verification: {len(quarantined):,}.",''])
    if data['closed_session_research']:
        lines.extend(['**Next-session research only · older closing prices**',''])
        lines.append('Issuer events first, then positive historical scenario headroom. Refresh quotes and verify fundamentals before considering entry.')
        for x in data['closed_session_research']:
            why='event '+x['event'] if x['event'] else 'historical model review'
            lines.append(f"- {x['ticker']} · {why} · {x['currency']} {x['price']} as of {x['as_of']}")
        lines.append('')
    for label, tickers in [('First three reviews',data['top3']),('Closest 30',data['top30']),('Active 100',data['top100']),*data['strategies'].items()]:
        lines.extend(['**'+label+'**','',', '.join(tickers) or 'No qualifying names',''])
    lines.extend(['**Urgent review across all equities**','',f'{len(urgent)} flags. All batches are listed in the diagnostics.',''])
    lines.extend(f"- {t} · {', '.join(tags)} · {decision}" for t,tags,move,decision in urgent[:15])
    lines.extend(['','**Checks**','',', '.join(issues) or 'No flags',''])
    with (out/'TOP10.md').open('a') as f:
        f.write('\n'+'\n'.join(lines))
    return data
