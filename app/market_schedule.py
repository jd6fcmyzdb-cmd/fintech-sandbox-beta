"""Regular trading sessions from versioned exchange calendars; never assume a weekday is open."""
from datetime import datetime, time as day_time
from functools import lru_cache
from collections import OrderedDict
from zoneinfo import ZoneInfo
import threading

from catalog import BY_SYMBOL


_calendar_lock = threading.Lock()
_ready_calendars = OrderedDict()


@lru_cache(maxsize=8)
def _calendar(region, year):
    import exchange_calendars as xcals
    return xcals.get_calendar('XKRX' if region == 'KR' else 'XNYS',
                              start=f'{year-1}-01-01', end=f'{year+1}-12-31', side='left')


def calendar(region, year):
    # lru_cache alone allows simultaneous cache misses. XKRX initializes a
    # shared mutable pandas holiday cache, which must have a single writer.
    with _calendar_lock:
        result = _calendar(region, year)
        _ready_calendars[region, year] = result
        _ready_calendars.move_to_end((region, year))
        while len(_ready_calendars) > 8:
            _ready_calendars.popitem(last=False)
        return result


def schedule(symbol, now):
    region = BY_SYMBOL[symbol]['region']
    zone = ZoneInfo('Asia/Seoul' if region == 'KR' else 'America/New_York')
    local = datetime.fromtimestamp(now, zone)
    cal = calendar(region, local.year)
    return _schedule(cal, local, now)


def display_schedule(symbol, now):
    """Never build or wait for exchange calendars on a page-read request."""
    region = BY_SYMBOL[symbol]['region']
    zone = ZoneInfo('Asia/Seoul' if region == 'KR' else 'America/New_York')
    local = datetime.fromtimestamp(now, zone)
    cal = None
    if _calendar_lock.acquire(False):
        try:
            cal = _ready_calendars.get((region, local.year))
        finally:
            _calendar_lock.release()
    if cal is None:
        return dict(state='preparing', opens_at=None, closes_at=None, previous_close_at=None,
                    next_open_at=None, weekend=local.weekday()>=5, early_close=False, timezone=str(zone))
    return _schedule(cal, local, now)


def _schedule(cal, local, now):
    import pandas as pd
    day = local.date().isoformat()
    trading = cal.is_session(day)
    opening = cal.session_open(day).timestamp() if trading else None
    closing = cal.session_close(day).timestamp() if trading else None
    stamp = pd.Timestamp(now, unit='s', tz='UTC')
    state = ('open' if opening <= now < closing else 'preopen' if now < opening else 'closed') if trading else 'holiday'
    next_open = cal.next_open(stamp).timestamp()
    previous_close = cal.previous_close(stamp).timestamp()
    usual_close = day_time(15, 30) if str(local.tzinfo) == 'Asia/Seoul' else day_time(16)
    return dict(state=state, opens_at=opening, closes_at=closing, next_open_at=next_open,
                previous_close_at=previous_close, weekend=local.weekday() >= 5,
                early_close=bool(closing and datetime.fromtimestamp(closing, local.tzinfo).time() < usual_close),
                timezone=str(local.tzinfo))


def next_settlement(symbol, now, minutes=45):
    info = schedule(symbol, now)
    delay = minutes * 60
    if info['closes_at'] and now < info['closes_at'] + delay:
        return info['closes_at'] + delay
    next_day = datetime.fromtimestamp(info['next_open_at'], ZoneInfo(info['timezone'])).date().isoformat()
    region = BY_SYMBOL[symbol]['region']
    cal = calendar(region, int(next_day[:4]))
    return cal.session_close(next_day).timestamp() + delay
