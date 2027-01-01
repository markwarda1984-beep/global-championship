"""Global equity research. Never submits orders or infers notification delivery."""
import csv
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone, date
from pathlib import Path


def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def recent(ts, now, seconds):
    try:
        return 0 <= (now - datetime.fromisoformat(ts)).total_seconds() <= seconds
    except (ValueError, TypeError):
        return False


def positive(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def indexed(folder, name, stamp):
    index = read(folder / (name + '.json'))
    if index['published_at_utc'] != stamp:
        raise ValueError('Mixed index ' + name)
    count = 0
    for i, part in enumerate(index['parts']):
        if part != f'{name}.{i:03}.json':
            raise ValueError('Unexpected part ' + part)
        chunk = read(folder / part)
        if chunk['published_at_utc'] != stamp:
            raise ValueError('Mixed chunk ' + part)
        count += len(chunk['rows'])
        yield from chunk['rows']
    if count != index['record_count']:
        raise ValueError('Incomplete ' + name)


def sector_method(row):
    industry = str(row.get('industry') or '').strip().lower()
    sector = row.get('sector')
    if sector in ('Finance', 'Financials') and industry in (
            'major banks', 'commercial banks', 'regional banks', 'life insurance',
            'property-casualty insurers'):
        return 'BANK_INSURER_JUSTIFIED_BOOK'
    if sector in ('Energy', 'Basic Materials', 'Industrials') and industry in (
            'steel/iron ore', 'aluminum', 'metal fabrications', 'oil refining/marketing'):
        return 'FULL_CYCLE_NORMALIZED_EARNINGS'
    return None


def scenario(row, currency, now):
    model = row.get('historical_model') or {}
    existing = row.get('existing_research') or {}
    if model.get('counts_toward_supported_coverage') is True:
        if not (recent(model.get('financial_observed_utc'), now, 604800)
                and re.fullmatch('[0-9a-f]{64}', model.get('evidence_hash_sha256') or '')
                and str(model.get('source_url')).startswith('https://data.sec.gov/')
                and model.get('currency') == currency == 'USD'):
            return
    else:
        model = existing.get('historical') or {}
        if not currency or existing.get('currency') != currency or model.get('status') != 'PRIMARY_INPUTS_RECONCILED_FORECASTS_HYPOTHETICAL':
            return
    values = model.get('scenarios') or {}
    a, b, c = [values.get(k) for k in ('bear', 'base', 'bull')]
    if all(map(positive, (a, b, c))) and a <= b <= c:
        return dict(bear=a, base=b, bull=c, method=model.get('method') or existing.get('sector_method'),
                    source=model.get('source_url') or model.get('report'))


def events(rows, now):
    result = {}
    for row in rows:
        e = row.get('event') or row
        ticker = row.get('ticker') or e.get('ticker')
        if not ticker or e.get('validation_status') != 'REVIEWED_PRIMARY_EVENT' or not str(e.get('source_url')).startswith('https://'):
            continue
        try:
            days = (date.fromisoformat(e['event_date']) - now.date()).days
        except (TypeError, KeyError, ValueError):
            continue
        if 0 <= days <= 90 and days < result.get(ticker, {}).get('days', 91):
            result[ticker] = dict(days=days, date=e['event_date'], source=e['source_url'])
    return result


def classify(decisions, currency, now, ready):
    # A stale dependency can veto an entry but must never erase a veto.
    rejects, gaps, plans = [], [], []
    for d in decisions:
        if 'latest_price' in d:
            d = dict(d, price=d['latest_price'])
        plan = d.get('decision_plan') or d.get('reviewed_decision_plan') or d
        status = str(d.get('disposition') or plan.get('disposition') or d.get('status') or '')
        if status.startswith('NO_BUY'):
            rejects.append(status)
        elif status == 'CONDITIONAL_ENTRY':
            limit, cap = plan.get('entry_limit'), plan.get('max_aud_allocation')
            if (currency and d.get('currency') == currency and positive(limit)
                    and positive(cap) and cap <= 1000 and positive(d.get('price'))
                    and d['price'] <= limit and recent(d.get('quote_at_utc'), now, 86400)
                    and d.get('quote_source') and plan.get('orders_enabled') is False):
                plans.append(dict(limit=limit, cap_aud=cap, price=d['price'], as_of=d['quote_at_utc'],
                                  source=d['quote_source'], checks=plan.get('blockers') or [],
                                  exit=plan.get('exit_plan'), invalidation=plan.get('invalidation')))
            else:
                gaps.append('RECHECK_PRICE_LIMIT_CURRENCY_OR_BUDGET')
        else:
            gaps.extend(d.get('blockers') or plan.get('blockers') or ['REVIEW_INCOMPLETE'])
    if rejects:
        wait = all(s == 'NO_BUY_ABOVE_REVIEWED_LIMIT' for s in rejects)
        if wait and not plans and not gaps and all(
                positive(d.get('entry_limit')) and d.get('currency') == currency
                and positive(d.get('latest_price', d.get('price')))
                and d.get('latest_price', d.get('price')) > d['entry_limit']
                and recent(d.get('quote_at_utc'), now, 86400) for d in decisions):
            return 'WAIT FOR PRICE', rejects, {}
        return 'REJECT', rejects + gaps, {}
    if not decisions:
        return 'UNSCREENED FOR DECISION', ['NO_INDIVIDUAL_REVIEW'], {}
    if plans and not ready:
        return 'FURTHER RESEARCH', ['STALE_OR_UNMATCHED_INPUTS'] + gaps, {}
    if plans and not gaps and len(plans) == 1:
        return 'CONDITIONAL BUY', plans[0]['checks'], plans[0]
    if plans:
        return 'FURTHER RESEARCH', ['CONFLICTING_REVIEWS'] + gaps, {}
    return 'FURTHER RESEARCH', gaps or ['PRIMARY_DECISION_REVIEW_REQUIRED'], {}


def calendar_rows(folder, calendar, now):
    stamp = calendar.get('published_at_utc')
    if not recent(stamp, now, 14400):
        return []
    rows = list(calendar.get('events', []))
    for name in calendar.get('parts', []):
        if not re.fullmatch(r'catalysts_90d\.part[0-9]+\.json', name):
            return []
        part = read(folder / name, {})
        if part.get('published_at_utc') != stamp:
            return []
        rows.extend(part.get('events', []))
    return rows if len(rows) == calendar.get('record_count', len(rows)) else []


def rank(folder, execution, now):
    base = folder / 'global'
    coverage = read(base / 'coverage.json')
    stamp = coverage['published_at_utc']
    inputs = execution.get('input_vintages', {})
    ready = (recent(stamp, now, 5400) and recent(execution.get('published_at_utc'), now, 5400)
             and inputs.get('global', {}).get('published_at_utc') == stamp
             and all(recent(inputs.get(k, {}).get('published_at_utc'), now, 14400)
                     for k in ('bridge', 'opportunities')))
    if not coverage.get('full_universe_screened'):
        raise ValueError('Partial screen')
    stocks = {}
    count = 0
    for row in indexed(base, 'screen', stamp):
        count += 1
        if row['security_type'] == 'EQUITY':
            if row['ticker'] in stocks:
                raise ValueError('Duplicate equity')
            stocks[row['ticker']] = row
    if count != coverage['screened_count'] or len(stocks) != coverage['instrument_classification']['screen_by_security_type']['EQUITY']:
        raise ValueError('Coverage mismatch')
    from research_111 import signals
    from decisions_120 import annual_check, evaluate, sector_registry
    models, evidence, checks = {}, {}, {}
    for name in ('valuation_500', 'valuation_recovery'):
        for row in indexed(base, name, stamp):
            t = row['ticker']
            if t in stocks:
                h = row.get('historical_model') or {}
                series = (row.get('primary_research') or {}).get('series') or {}
                evidence.setdefault(t, dict(gap=(h.get('missing_inputs') or ['PRIMARY_REVIEW_REQUIRED'])[0],
                                            observed=series.get('observed_utc'), attempt=row.get('last_attempt_at_utc')))
                m = scenario(row, (stocks[t].get('quote') or {}).get('currency'), now)
                if series and t not in checks:
                    checks[t] = annual_check(series, stocks[t], now)
                if m:
                    models.setdefault(t, m)
    decisions = {}
    for key in ('priority_decisions', 'intrinsic_priority_decisions', 'forward_priority_decisions',
                'specialist_priority_decisions', 'global_model_priority_decisions', 'primary_forward_case_reviews'):
        for d in execution.get(key, []):
            decisions.setdefault(d.get('ticker'), []).append(d)
    calendar = read(folder / 'opportunities/catalysts_90d.json', {})
    external = calendar_rows(folder / 'opportunities', calendar, now)
    event_inputs = recent(inputs.get('opportunities', {}).get('published_at_utc'), now, 14400)
    catalysts = events(external + (execution.get('catalyst_calendars', {}).get('90', []) if event_inputs else []), now)
    sectors = sector_registry(folder, now)
    ranked = []
    for t, stock in stocks.items():
        q = stock.get('quote') or {}
        currency = q.get('currency')
        status, reasons, plan = classify(decisions.get(t, []), currency, now, ready)
        if plan and (not positive(q.get('price')) or not recent(q.get('as_of_utc'), now, 86400)
                     or q['price'] > plan['limit'] or abs(q['price']/plan['price'] - 1) > .05):
            status, reasons, plan = 'FURTHER RESEARCH', ['RECONCILE_SCREEN_AND_DECISION_QUOTES'], {}
        price = plan.get('price', q.get('price'))
        ts = plan.get('as_of', q.get('as_of_utc'))
        valid = bool(positive(price) and currency and recent(ts, now, 86400))
        m, event = models.get(t), catalysts.get(t)
        margin = round(100 * (min(.85*m['base'], 2*m['bear']) / price - 1), 2) if m and valid else None
        if not valid:
            reasons = ['CURRENT_DATED_PRICE_REQUIRED'] + reasons
            if status != 'REJECT':
                status = 'DATA UNAVAILABLE'
        ranked.append(dict(ticker=t, currency=currency, price=price, as_of=ts, current=valid,
                           decision=status, reasons=reasons, plan=plan, catalyst=event,
                           historical=m, research_headroom_pct=margin,
                           quote_gap=(None if valid else 'missing_price' if not positive(price)
                                      else 'missing_currency' if not currency else 'missing_timestamp' if not ts
                                      else 'latest_close_over_24h' if q.get('session_freshness_status')=='LATEST_COMPLETED_SESSION'
                                      and recent(ts,now,7*86400) else 'expired_or_invalid_timestamp'),
                           signals=signals(stock,q), reviewed=bool(decisions.get(t)),
                           **evidence.get(t,{})))
    def priority(r):
        margin = r['research_headroom_pct']
        return (r['decision'] != 'CONDITIONAL BUY', r['decision'] == 'REJECT', not r['current'],
                not bool(r['catalyst']), (r['catalyst'] or {}).get('days', 91),
                margin is None, -margin if margin is not None else 0, r['ticker'])
    ranked.sort(key=priority)
    evaluate(folder, ranked, checks, sectors, decisions, now, stamp)
    ranked.sort(key=priority)
    return stamp, ready, ranked


def follow_up(previous, ranked, stamp, now, universe=None):
    """Observed changes only. Keep original references across repeated reviews."""
    lookup = {r['ticker']: r for r in (universe or ranked)}
    history = []
    for old in previous:
        if not recent(old['start'], now, 90 * 86400):
            continue
        current = lookup.get(old['ticker'])
        if (current and current['current'] and current['currency'] == old['currency']
                and current['as_of'] > old['last_quote']):
            change = round(100*(current['price']/old['reference']-1), 2)
            old.update(last_quote=current['as_of'], change_pct=change,
                       peak_pct=max(old['peak_pct'], change))
            if change >= 10 and old['initial'] != 'CONDITIONAL BUY':
                old.setdefault('miss_review_at', current['as_of'])
        history.append(old)
    seen = {x['ticker'] for x in history}
    for r in ranked[:10]:
        if r['current'] and r['ticker'] not in seen:
            seen.add(r['ticker'])
            history.append(dict(ticker=r['ticker'], currency=r['currency'], reference=r['price'],
                                initial=r['decision'], start=stamp, last_quote=r['as_of'], peak_pct=0))
    return history


def verify_ranking(out, report):
    """Re-read the serialized ranking. Publish small, lossless fallback parts."""
    from research_111 import dump
    path = out / 'global_rank_110.csv'
    data = path.read_bytes()
    import io
    stream = csv.reader(io.StringIO(data.decode('utf-8'), newline=''), strict=True)
    header = next(stream)
    seen, counts, parts = set(), Counter(), []
    def flush(chunk):
        name = f'rank_120_{len(parts):03}.csv'
        (out / name).write_bytes(chunk)
        parts.append(dict(path=name, bytes=len(chunk), sha256=hashlib.sha256(chunk).hexdigest()))
    for i, row in enumerate(stream, 1):
        if len(row)!=len(header) or row[0]!=str(i) or not row[1] or row[1] in seen:
            raise ValueError('Invalid rank, duplicate or incomplete row')
        seen.add(row[1])
        counts[row[5]] += 1
    if not seen or len(seen)!=report['equity_count'] or counts!=Counter(report['decisions']):
        raise ValueError('Ranking totals disagree')
    for old in out.glob('rank_120_[0-9]*.csv'):
        old.unlink()
    # Concatenate in order before parsing. The header appears only once.
    buf = bytearray()
    for line in data.splitlines(keepends=True):
        if len(line)>90000:
            raise ValueError('Oversize rank record')
        if len(buf)+len(line)>90000:
            flush(buf)
            buf=bytearray()
        buf.extend(line)
    if buf:
        flush(buf)
    dump(out/'rank_index_120.json',dict(
        screen_utc=report['screen_utc'], published_at_utc=report['published_at_utc'],
        inputs_current=report['inputs_current'], orders_enabled=False,
        unique_equities=len(seen), counts=dict(counts), sha256=hashlib.sha256(data).hexdigest(),
        parts=parts))


def publish(folder, execution, now):
    out = folder / 'execution_104'
    out.mkdir(exist_ok=True)
    stamp, ready, ranked = rank(folder, execution, now)
    candidates = [r for r in ranked if r['decision'] not in ('REJECT','WAIT FOR PRICE') and r['current'] and (r['plan'] or r['historical'] or r['catalyst'])]
    top = candidates[:10]
    with (out / 'global_rank_110.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['rank','ticker','currency','reference','as_of','decision','research_headroom_pct','event_date','first_check'])
        for i, r in enumerate(ranked, 1):
            cells = [i, r['ticker'], r['currency'], r['price'], r['as_of'], r['decision'],
                     r['research_headroom_pct'], (r['catalyst'] or {}).get('date'), (r['reasons'] or ['MANUAL REVIEW'])[0]]
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for v in cells])
    previous = read(out / 'championship_110.json', {})
    prior = previous.get('tracking', [])
    history = follow_up(prior, top, stamp, now, ranked)
    receipts = read(folder.parent / 'settings/receipts_110.json', {})
    alerts = []
    for r in candidates:
        if not r['plan']:
            continue
        ident = hashlib.sha256(json.dumps([r['ticker'], r['currency'], r['plan']], sort_keys=True).encode()).hexdigest()[:24]
        receipt = receipts.get(ident) or {}
        acknowledged = (receipt.get('alert_id') == ident and receipt.get('status') == 'DELIVERED'
                        and receipt.get('receipt_id') and recent(receipt.get('at_utc'), now, 86400)
                        and datetime.fromisoformat(receipt['at_utc']) >= datetime.fromisoformat(r['as_of']))
        alerts.append(dict(id=ident, ticker=r['ticker'], delivery='RECEIPT_RECORDED' if acknowledged else 'UNVERIFIED'))
    # Retain the latest 150 observed names, including those that left the Top 10.
    report = dict(version='11.0', published_at_utc=now.isoformat(), screen_utc=stamp,
                  inputs_current=ready, orders_enabled=False, orders_generated=0,
                  equity_count=len(ranked), decisions=dict(Counter(r['decision'] for r in ranked)),
                  current_quotes=sum(r['current'] for r in ranked),
                  historical_scenarios=sum(bool(r['historical']) for r in ranked),
                  top10=top, alerts=alerts, tracking=history[-150:],
                  upcoming=[dict(ticker=r['ticker'], **r['catalyst']) for r in sorted(
                      (r for r in ranked if r['catalyst']), key=lambda r:r['catalyst']['days'])[:30]])
    verify_ranking(out, report)
    raw = json.dumps(report, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) >= 100000:
        raise ValueError('11.0 summary exceeds size limit')
    (out / 'championship_110.json').write_bytes(raw)
    lines = ['# Championship 12.0 · Global equity research', '',
             f"Screen {stamp} · {len(ranked):,} equities · {report['current_quotes']:,} dated prices within 24 hours",
             '', '[Full ranking](global_rank_110.csv) · [Evidence and alert IDs](championship_110.json)', '', 'Manual verification required. No automatic orders. Historical scenarios are hypothetical.', '']
    if not ready:
        lines += ['**Stale or unmatched inputs. All actionable labels withheld.**', '']
    lines += ['## Top 10 research priorities', '', '|Ticker|Reference|Decision|Entry limit|Event (UTC)|First check|',
              '|---|---|---|---|---|---|']
    for r in top:
        lines.append(f"|{r['ticker']}|{r['currency']} {r['price']}|{r['decision']}|{r['plan'].get('limit','—')}|{(r['catalyst'] or {}).get('date','—')}|{(r['reasons'] or ['MANUAL REVIEW'])[0]}|")
    if not top:
        lines.append('No eligible research rows.')
    lines += ['', '## Delivery and follow-up', '', f'{len(alerts)} conditional alerts. Publication alone does not confirm delivery.', '']
    lines += [f"- {a['ticker']} · {a['id']} · {a['delivery']}" for a in alerts]
    lines += [f"- Review {h['ticker']} · observed peak +{h['peak_pct']}% since {h['start']} · check splits and news" for h in history[-150:] if h.get('miss_review_at')]
    (out / 'TOP10.md').write_text('\n'.join(lines)+'\n')
    from research_111 import build
    build(folder, report, ranked, now)
    from decisions_120 import publish_review
    publish_review(out, report, ranked, execution, now)
    return report
