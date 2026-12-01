"""Count observed midpoint crossings after a specific filled purchase."""
import math
from datetime import datetime


def measure(purchase, btc_samples, contract_samples, start, end, now, config):
    result = {'count': 0, 'armed': False, 'source': config.get('source', 'bitcoin'),
              'required': config.get('crossings', 3), 'purchase_token': None}
    if not config.get('enabled') or purchase.get('close_order') or purchase.get('status') != 'filled' or not start or not end or not start <= now < end:
        return result
    try:
        entry = datetime.fromisoformat(purchase.get('filled_at') or purchase.get('submitted_at') or purchase['attempted_at'])
        if not start <= entry < end or entry > now:
            return result
    except (KeyError, ValueError, TypeError):
        return result
    token = purchase.get('attempted_at') or purchase.get('submitted_at')
    result['purchase_token'] = token
    bitcoin = result['source'] == 'bitcoin'
    midpoint = purchase.get('target') if bitcoin else 50
    if not isinstance(midpoint, (int, float)) or isinstance(midpoint, bool) or not math.isfinite(midpoint):
        return result
    points = {}
    for item in btc_samples if bitcoin else contract_samples:
        try:
            stamp = datetime.fromisoformat(item['observed_at'])
            value = item['price' if bitcoin else 'yes_cents']
            if (not start <= stamp < end or stamp > now
                    or (not bitcoin and item.get('target') != purchase.get('target'))
                    or not isinstance(value, (int, float)) or isinstance(value, bool)
                    or not math.isfinite(value) or not (value > 0 if bitcoin else 0 <= value <= 100)):
                continue
            points[stamp] = value
        except (KeyError, ValueError, TypeError):
            continue
    side = 0
    previous = None
    count = 0
    for stamp, value in sorted(points.items()):
        if previous is not None and (stamp-previous).total_seconds() > 30:
            side = 0  # Never infer a crossing across missing observations.
        current = (value > midpoint) - (value < midpoint)
        if current:
            if stamp >= entry and side and current != side:
                count += 1
            side = current
        previous = stamp
    result.update(count=count, armed=bool(config.get('enabled') and token and count >= result['required']))
    return result
