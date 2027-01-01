"""Data quality checks shared by screening and alert generation."""
import math
import re
from datetime import datetime


def finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def checked_move(value):
    # Route potential splits, scale errors and genuine outliers to manual review.
    return value if finite(value) and -95 < value < 1000 else None


def range_fields(price, previous):
    if previous is None:
        return {}
    if not finite(previous) or previous <= 0 or not finite(price) or price <= 0:
        return dict(move_review='INVALID_RANGE_INPUT')
    raw = (price / previous - 1) * 100
    if checked_move(raw) is None:
        return dict(move_review='VERIFY_PRICE_SCALE_OR_CORPORATE_ACTION',
                    range_reference=previous, raw_move_pct=raw if finite(raw) else None)
    return dict(change_from_range_start_pct=raw)


def improves(old, new):
    if not new.get('price'):
        return False
    if old.get('currency') and old['currency'] != new.get('currency'):
        return False
    before, after = old.get('as_of_utc'), new.get('as_of_utc')
    if not old.get('price') or (after and (not before or after > before)):
        return True
    return bool(after and after == before and new['price'] == old['price']
                and new.get('currency') and not old.get('currency'))


def earnings_lead(text, now):
    symbols = set(re.findall(r'\b(?:NYSE|NASDAQ(?: Capital Market)?|ASX)\s*:\s*([A-Z]{1,5})\b', text))
    dates = set(re.findall(
        r'\bwill (?:release|report|announce|publish)\b[^.!?]{0,110}?\b(?:results|earnings)\b'
        r'[^.!?]{0,65}?\bon\s+(?:[a-z]+day,\s+)?([a-z]+ \d{1,2}, \d{4})\b', text, re.I))
    if len(symbols) != 1 or len(dates) != 1:
        return None
    try:
        day = datetime.strptime(dates.pop(), '%B %d, %Y').date()
    except ValueError:
        return None
    if 0 <= (day - now.date()).days <= 90:
        return dict(ticker_pointer=symbols.pop(), event_date=day.isoformat(),
                    validation_status='ISSUER_CONFIRMATION_REQUIRED', buy_signal=False)
