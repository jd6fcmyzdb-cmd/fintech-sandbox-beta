"""Prospective event study: freeze observed signals, never backfill predictions."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from math import isfinite
from zoneinfo import ZoneInfo
import inspect
from importlib.metadata import version as package_version
import json
import threading
import time

from catalog import BY_SYMBOL
from market_schedule import calendar, schedule

HORIZONS = (5, 20, 60)
METHOD = 'prospective-next-close-adjusted-v1'


def planned_days(symbol, observed):
    region = BY_SYMBOL[symbol]['region']
    zone = ZoneInfo('Asia/Seoul' if region == 'KR' else 'America/New_York')
    day = datetime.fromtimestamp(observed, zone).date()
    cal = calendar(region, day.year)
    # Deliberately exclude the observation date, including pre-market signals.
    return [d.date().isoformat() for d in cal.sessions_in_range(
        (day + timedelta(days=1)).isoformat(), (day + timedelta(days=200)).isoformat())][:61]


def outcomes(event, bars, completed_day):
    days = planned_days(event['symbol'], event['observed'])
    if len(days) < 61:
        return [], {'status': 'calendar_unavailable'}
    by_day = {}
    invalid = set()
    for bar in bars:
        day = bar.get('day', '')
        if day > completed_day:
            continue
        try:
            if isinstance(bar.get('adjusted_close'), bool):
                raise ValueError
            value = float(bar.get('adjusted_close'))
            if not isfinite(value) or value <= 0:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            invalid.add(day)
            continue
        if day in by_day and value != by_day[day]:
            invalid.add(day)
        by_day[day] = value
    results = []
    progress = {'entry_day': days[0], 'status': 'pending', 'horizons': {}}
    for horizon in HORIZONS:
        target = days[horizon]
        if target > completed_day:
            progress['horizons'][str(horizon)] = 'pending'
            continue
        path_days = days[:horizon + 1]
        if any(d not in by_day or d in invalid for d in path_days):
            progress['horizons'][str(horizon)] = 'missing_adjusted_data'
            continue
        prices = [by_day[d] for d in path_days]
        entry, exit_price = prices[0], prices[-1]
        hold = (exit_price / entry - 1) * 100
        if not isfinite(hold):
            progress['horizons'][str(horizon)] = 'missing_adjusted_data'
            continue
        peak, drawdown = entry, 0.0
        for price in prices:
            peak = max(peak, price)
            drawdown = min(drawdown, (price / peak - 1) * 100)
        invested = event['direction'] == 'rise'
        strategy = hold if invested else 0.0
        flat = abs(hold) < 1e-10
        results.append(dict(horizon=horizon, entry_day=days[0], exit_day=target,
                            entry_adjusted=entry, exit_adjusted=exit_price,
                            hold_pct=hold, action_pct=strategy, excess_pp=strategy-hold,
                            hold_drawdown_pct=drawdown,
                            action_drawdown_pct=drawdown if invested else 0.0,
                            adverse_pct=min(0.0, (min(prices)/entry-1)*100),
                            direction_correct=not flat and (hold > 0 if invested else hold < 0),
                            flat=flat,
                            prices=[dict(day=d, adjusted_close=by_day[d]) for d in path_days]))
        progress['horizons'][str(horizon)] = 'complete'
    if len(results) == 3:
        progress['status'] = 'complete'
    elif 'missing_adjusted_data' in progress['horizons'].values():
        progress['status'] = 'missing_adjusted_data'
    return results, progress


class ResearchForward:
    def __init__(self, research, version, functions):
        self.research, self.database = research, research.database
        code = '\n'.join(inspect.getsource(f) for f in functions)
        self.spec = dict(version=version, calculation_sha256=sha256(code.encode()).hexdigest(),
                         evaluation_sha256=sha256((inspect.getsource(outcomes)+inspect.getsource(planned_days)).encode()).hexdigest(),
                         exchange_calendars=package_version('exchange_calendars'),
                         evaluation=METHOD, horizons=list(HORIZONS),
                         entry='next_exchange_session_close_after_observation_date',
                         prices='Yahoo adjusted close; same-currency ratios',
                         actions='rise: hold; fall: cash at zero interest; no short',
                         costs='no fees, tax or slippage',
                         sampling='direction changes; one per symbol/direction/exchange date',
                         inference='overlapping event study, not independent trials or portfolio returns')
        self.model = version + ':' + sha256(json.dumps(self.spec, sort_keys=True).encode()).hexdigest()[:16]
        self.lock = threading.Lock()
        with closing(self.database.connect()) as db, db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS research_forward_models (
                model TEXT PRIMARY KEY, created REAL NOT NULL, spec TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS research_forward_state (
                model TEXT NOT NULL, symbol TEXT NOT NULL, direction TEXT NOT NULL,
                checked REAL NOT NULL, next_review REAL NOT NULL DEFAULT 0,
                lease_until REAL NOT NULL DEFAULT 0, PRIMARY KEY(model,symbol)
              );
              CREATE TABLE IF NOT EXISTS research_forward_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, symbol TEXT NOT NULL,
                direction TEXT NOT NULL, observed REAL NOT NULL, observed_day TEXT NOT NULL,
                report_id INTEGER NOT NULL, body TEXT NOT NULL, evidence TEXT NOT NULL,
                progress TEXT NOT NULL DEFAULT '{}', reviewed REAL NOT NULL DEFAULT 0,
                UNIQUE(model,symbol,observed_day,direction)
              );
              CREATE TABLE IF NOT EXISTS research_forward_outcomes (
                signal_id INTEGER NOT NULL, horizon INTEGER NOT NULL, evaluated REAL NOT NULL,
                body TEXT NOT NULL, PRIMARY KEY(signal_id,horizon)
              );
            ''')
            db.execute('INSERT INTO research_forward_models(model,created,spec) VALUES(?,?,?) ON CONFLICT(model) DO NOTHING',
                       (self.model, time.time(), json.dumps(self.spec, ensure_ascii=False)))

    def record(self, db, symbol, report_id, result, evidence, now):
        previous = db.execute('SELECT direction,checked FROM research_forward_state WHERE model=? AND symbol=?',
                              (self.model, symbol)).fetchone()
        if previous and previous['checked'] >= now:
            return
        direction = result['state']
        db.execute('INSERT INTO research_forward_state(model,symbol,direction,checked) VALUES(?,?,?,?) '
                   'ON CONFLICT(model,symbol) DO UPDATE SET direction=excluded.direction,checked=excluded.checked',
                   (self.model, symbol, direction, now))
        if direction not in ('rise', 'fall') or (previous and previous['direction'] == direction):
            return
        zone = ZoneInfo('Asia/Seoul' if BY_SYMBOL[symbol]['region'] == 'KR' else 'America/New_York')
        day = datetime.fromtimestamp(now, zone).date().isoformat()
        # Copy the evidence; the rolling report table may prune the source report later.
        db.execute('INSERT INTO research_forward_signals(model,symbol,direction,observed,observed_day,report_id,body,evidence) '
                   'VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(model,symbol,observed_day,direction) DO NOTHING',
                   (self.model, symbol, direction, now, day, report_id,
                    json.dumps(result, ensure_ascii=False), json.dumps(evidence, ensure_ascii=False)))

    def review(self, symbol, bars, completed_day, now):
        with closing(self.database.connect()) as db:
            signals = [dict(r) for r in db.execute('SELECT s.* FROM research_forward_signals s WHERE symbol=? AND NOT EXISTS '
                       '(SELECT 1 FROM research_forward_outcomes o WHERE o.signal_id=s.id AND o.horizon=60)', (symbol,))]
        for signal in signals:
            results, progress = outcomes(signal, bars, completed_day)
            with closing(self.database.connect()) as db, db:
                for result in results:
                    db.execute('INSERT INTO research_forward_outcomes(signal_id,horizon,evaluated,body) VALUES(?,?,?,?) '
                               'ON CONFLICT(signal_id,horizon) DO NOTHING',
                               (signal['id'], result['horizon'], now, json.dumps(result)))
                db.execute('UPDATE research_forward_signals SET progress=?,reviewed=? WHERE id=?',
                           (json.dumps(progress), now, signal['id']))

    def step(self, now=None):
        now = time.time() if now is None else now
        if not self.research.enabled or not self.lock.acquire(False):
            return
        try:
            with closing(self.database.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT c.symbol FROM research_forward_state c WHERE next_review<=? AND lease_until<=? '
                      'AND EXISTS(SELECT 1 FROM research_forward_signals s WHERE s.model=c.model AND s.symbol=c.symbol '
                      'AND NOT EXISTS(SELECT 1 FROM research_forward_outcomes o WHERE o.signal_id=s.id AND o.horizon=60)) '
                      'ORDER BY next_review,c.symbol LIMIT 1', (now, now)).fetchone()
                if not row:
                    return
                symbol = row['symbol']
                db.execute('UPDATE research_forward_state SET lease_until=? WHERE symbol=?', (now+120, symbol))
            try:
                info = schedule(symbol, now-2700)
                completed = datetime.fromtimestamp(info['previous_close_at'], ZoneInfo(info['timezone'])).date().isoformat()
                self.review(symbol, self.research.market.daily_history(symbol), completed, now)
            except Exception:
                with closing(self.database.connect()) as db, db:
                    db.execute('UPDATE research_forward_state SET next_review=?,lease_until=0 WHERE symbol=?', (now+300, symbol))
                raise
            else:
                with closing(self.database.connect()) as db, db:
                    db.execute('UPDATE research_forward_state SET next_review=?,lease_until=0 WHERE symbol=?', (now+21600, symbol))
        finally:
            self.lock.release()

    def snapshot(self, symbol):
        with closing(self.database.connect()) as db:
            model = db.execute('SELECT created FROM research_forward_models WHERE model=?', (self.model,)).fetchone()
            signals = [dict(r) for r in db.execute('SELECT id,direction,observed,progress,reviewed FROM research_forward_signals '
                                                  'WHERE model=? AND symbol=? ORDER BY observed DESC', (self.model, symbol))]
            rows = [dict(r) for r in db.execute('SELECT o.signal_id,o.horizon,o.body FROM research_forward_outcomes o '
                      'JOIN research_forward_signals s ON s.id=o.signal_id WHERE s.model=? AND s.symbol=?', (self.model, symbol))]
        by_id = {}
        for row in rows:
            by_id.setdefault(row['signal_id'], []).append(json.loads(row['body']))
        summaries = []
        for horizon in HORIZONS:
            for direction in ('rise', 'fall'):
                ids = {s['id'] for s in signals if s['direction'] == direction}
                results = [json.loads(r['body']) for r in rows if r['signal_id'] in ids and r['horizon'] == horizon]
                n = len(results)
                def mean(key):
                    return sum(r[key] for r in results)/n if n else None
                summaries.append(dict(horizon=horizon, direction=direction, matured=n, total=len(ids), pending=len(ids)-n,
                       correct=sum(r['direction_correct'] for r in results), flat=sum(r['flat'] for r in results),
                       mean_hold_pct=mean('hold_pct'), mean_action_pct=mean('action_pct'), mean_excess_pp=mean('excess_pp'),
                       mean_drawdown_pct=mean('hold_drawdown_pct')))
        events = [dict(id=s['id'], direction=s['direction'], observed=s['observed'], progress=json.loads(s['progress']),
                       reviewed=s['reviewed'], outcomes=[{k:v for k,v in r.items() if k!='prices'} for r in by_id.get(s['id'], [])])
                  for s in signals[:10]]
        return dict(model=self.model, started_at=model['created'], spec=self.spec, total=len(signals), summaries=summaries, events=events,
                    note='도입 후 실제 관측한 방향 변화만 기록해요. 과거 날짜로 신호를 만들지 않아요.')
