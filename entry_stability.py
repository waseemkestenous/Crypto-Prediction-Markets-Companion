"""Observed same-side BTC persistence; gaps never count as confirmed stability."""
import math
from datetime import datetime

MAX_GAP_SECONDS = 10
DIRECTIONS = ('UP / ABOVE', 'DOWN / BELOW')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def measure(samples, start, end, now, target):
    result = {'direction': None, 'seconds': 0.0, 'observed_at': None, 'target': target}
    if not start or not end or not start <= now < end or not finite(target):
        return result
    first = last = None
    side = 0
    for point in samples:
        try:
            stamp = datetime.fromisoformat(point['observed_at'])
            price = point['price']
            if not start <= stamp <= now or stamp >= end or not finite(price) or price <= 0:
                continue
            if last is not None and stamp <= last:
                continue
            current_side = (price > target) - (price < target)
            if (first is None or current_side != side or not current_side
                    or (last is not None and (stamp-last).total_seconds() > MAX_GAP_SECONDS)):
                first = stamp
            side, last = current_side, stamp
        except (KeyError, ValueError, TypeError):
            continue
    if last is None or (now-last).total_seconds() > MAX_GAP_SECONDS or not side:
        return result
    return dict(result, direction=DIRECTIONS[0] if side > 0 else DIRECTIONS[1],
                seconds=(last-first).total_seconds(), observed_at=last.isoformat())


def blocking_reason(prediction, direction, now):
    """Return the exact failing check, or None when entry is allowed."""
    config = (prediction.get('order_settings') or {}).get('entry_stability') or {}
    if not config.get('enabled'):
        return None
    value = prediction.get('entry_stability') or {}
    if direction not in DIRECTIONS:
        return 'buy direction is unavailable.'
    if not finite(prediction.get('target')) or value.get('target') != prediction['target']:
        return 'stability target does not match the current round target.'
    if not finite(prediction.get('brti_price')):
        return 'fresh BRTI price is unavailable.'
    try:
        age = (now-datetime.fromisoformat(value['observed_at'])).total_seconds()
    except (KeyError, ValueError, TypeError):
        return 'no fresh uninterrupted BTC stability observations are available.'
    if not 0 <= age <= MAX_GAP_SECONDS:
        return f'BTC stability quote age is {age:.1f}s; maximum is {MAX_GAP_SECONDS}s.'
    gap = prediction['brti_price']-prediction['target']
    if gap*(1 if direction == DIRECTIONS[0] else -1) <= 0:
        return f'current BRTI price is not on the {direction} side of the target.'
    if value.get('direction') != direction:
        return f"observed stability is {value.get('direction') or 'unavailable'}; buy requires {direction}."
    seconds = value.get('seconds')
    required = config.get('seconds', 60)
    if not finite(seconds) or seconds < required:
        observed = f'{seconds:.1f}s' if finite(seconds) else 'unavailable'
        return f'BTC stability on {direction} is {observed}; requires {required:g}s.'
    return None


def allows(prediction, direction, now):
    return blocking_reason(prediction, direction, now) is None
