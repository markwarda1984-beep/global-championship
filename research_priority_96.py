"""Prioritize evidence-gated research, not trades; no external dependencies."""
import re
from datetime import date, datetime, timedelta, timezone

# A headline pointer is not a verified listing. Exclude common abbreviations.
_NON_TICKERS = frozenset('FDA PDUFA SEC CEO CFO IPO EPS GDP AI US USA UK EU ETF ETFs ASX NASDAQ NYSE TSX LSE HKEX USD AUD CAD EUR GBP Q1 Q2 Q3 Q4'.upper().split())
_MATERIAL = re.compile(r'\b(?:FDA|PDUFA|phase\s+(?:2|3|II|III)|clinical\s+trial|trial\s+results|topline|earnings|guidance|contract|acquisition|merger|takeover|approval|complete\s+response|regulatory)\b', re.I)


def ticker_pointers(title):
    explicit = re.findall(r'\b(?:NASDAQ|NYSE|ASX|TSX|LSE|HKEX)\s*:\s*([A-Z0-9.\-]{1,12})\b', title)
    provisional = re.findall(r'\(([A-Z][A-Z0-9.\-]{0,5})\)', title)
    return list(dict.fromkeys(explicit + [t for t in provisional if t not in _NON_TICKERS]))


def _stamp(value):
    try:
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return t.astimezone(timezone.utc) if t.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def upcoming_candidates(registry, reviewed_events, now):
    """Keep registry quotes and attach the earliest valid reviewed event."""
    candidates = {c['ticker']: dict(c) for c in registry if c.get('ticker')}
    unkeyed = [dict(c) for c in registry if not c.get('ticker')]
    for event in sorted(reviewed_events, key=lambda e: (e['event_date'], e['event_id'])):
        ticker = event.get('ticker')
        if not ticker or not now.date() <= date.fromisoformat(event['event_date']) <= now.date() + timedelta(days=30):
            continue
        candidate = candidates.setdefault(ticker, {'ticker': ticker, 'quote': {}})
        old = candidate.get('catalyst')
        if not isinstance(old, dict) or old.get('validation_status') != 'REVIEWED_PRIMARY_EVENT' or not old.get('event_date') or old['event_date'] < now.date().isoformat() or event['event_date'] < old['event_date']:
            candidate['catalyst'] = event
    return list(candidates.values()) + unkeyed


def prioritize_queue(rows, leads, now):
    """Keep gate status intact; independently route urgent research first."""
    result = []
    for original in rows:
        row = dict(original)
        catalyst = row.get('catalyst') or {}
        try:
            days = (date.fromisoformat(catalyst.get('event_date', '')) - now.date()).days
        except (TypeError, ValueError):
            days = None
        reviewed = catalyst.get('validation_status') == 'REVIEWED_PRIMARY_EVENT'
        if reviewed and days is not None and 0 <= days <= 14:
            rank, reason = 0, 'REVIEWED_CATALYST_WITHIN_14_DAYS'
        elif row.get('status') == 'READY_FOR_HUMAN_RESEARCH_REVIEW':
            rank, reason = 1, 'EVIDENCE_GATES_PASSED_FOR_RESEARCH_REVIEW'
        elif reviewed and days is not None and 15 <= days <= 30:
            rank, reason = 2, 'REVIEWED_CATALYST_WITHIN_30_DAYS'
        else:
            rank, reason = 3, 'STANDARD_RESEARCH'
        row.update(research_priority='URGENT_RESEARCH' if rank <= 1 else 'SCHEDULED_RESEARCH' if rank == 2 else 'STANDARD_RESEARCH', priority_reason=reason)
        result.append((rank, days if days is not None and days >= 0 else 999, row))
    for lead in leads:
        published = _stamp(lead.get('published_at_utc'))
        pointers = list(lead.get('ticker_pointers') or [])
        fresh = published is not None and timedelta(0) <= now - published <= timedelta(days=7)
        material = bool(pointers and _MATERIAL.search(lead.get('title', '')))
        urgent = fresh and material
        row = {'lead_id': lead['lead_id'], 'ticker': None, 'status': 'ISSUER_IDENTITY_RESEARCH',
               'source_url': lead['source_url'], 'headline': lead.get('title'), 'ticker_pointers': pointers,
               'published_at_utc': lead.get('published_at_utc'), 'region': lead.get('region'),
               'missing_inputs': ['PRIMARY_ISSUER_AND_LISTING_CONFIRMATION'],
               'comprehensive_valuation_dependency': False, 'entry_limit': None,
               'buy_signal': False, 'orders_enabled': False,
               'research_priority': 'URGENT_RESEARCH' if urgent else 'STANDARD_RESEARCH',
               'priority_reason': 'RECENT_MATERIAL_HEADLINE_REQUIRES_PRIMARY_CONFIRMATION' if urgent else 'STANDARD_ISSUER_IDENTITY_RESEARCH'}
        result.append((1 if urgent else 3, 999, row))
    return [row for _, _, row in sorted(result, key=lambda item: (item[0], item[1]))]
