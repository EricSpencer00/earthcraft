"""Deterministic temporal selection and calibrated surface painting; no inference.

Discovery, pose solving, semantic masks and independent validation are upstream
inputs, not facts this sampler invents. All geometry is in one metre-valued frame.
"""
import calendar
from datetime import date, datetime, timezone
import re



def capture_interval(value):
    """Preserve year/month uncertainty; never substitute retrieval/upload dates."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        start, _ = capture_interval(value[0])
        _, end = capture_interval(value[1])
        if start > end:
            raise ValueError('Reversed acquisition interval')
        return start, end
    if not isinstance(value, str):
        raise ValueError('Explicit acquisition date or interval required')
    if re.fullmatch(r'\d{4}', value):
        return date(int(value), 1, 1), date(int(value), 12, 31)
    if re.fullmatch(r'\d{4}-\d{2}', value):
        year, month = map(int, value.split('-'))
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    try:
        if len(value) == 10:
            day = date.fromisoformat(value)
        else:
            timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if timestamp.tzinfo:
                timestamp = timestamp.astimezone(timezone.utc)
            day = timestamp.date()
    except (ValueError, TypeError) as exc:
        raise ValueError('Unknown/non-ISO acquisition date; normalize from source metadata first') from exc
    return day, day


def temporal_relation(source, target):
    a, b = capture_interval(source)
    c, d = capture_interval(target)
    return {
        'minimum_gap_days': max(0, (a-d).days, (c-b).days),
        'maximum_gap_days': max(abs((a-d).days), abs((b-c).days)),
        'source_uncertainty_days': (b-a).days,
        'target_uncertainty_days': (d-c).days,
        'intervals_overlap': a <= d and c <= b,
        'same_exact_day': a == b == c == d,
    }


def rank_capture(source, target):
    relation = temporal_relation(source, target)
    # A broad, overlapping date interval must not outrank a known near-date image
    # just because it has a possible zero-day gap. Rank worst-case date distance.
    return relation['maximum_gap_days'], relation['source_uncertainty_days']


