"""Replay captured real daily/5-minute bars in a disposable local account.

This verifies the production paper ledger, not live execution or strategy alpha.
No production connection, orders, workers, or push subscriptions are used.
Input: JSON with symbol, source, fetched_at, bars['1d'] and bars['5m']; each bar
contains day, timestamp (bar start), price (close), high and volume.
"""
import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from indicators import calculate_series
from paper import Paper, session_bounds
from server import App


def verify(source):
    raw = Path(source).read_bytes()
    feed = json.loads(raw)
    symbol = feed['symbol']
    daily = sorted(feed['bars']['1d'], key=lambda row: row['day'])
    quotes = sorted(feed['bars']['5m'], key=lambda row: row['timestamp'])
    if not daily or not quotes:
        raise ValueError('Real daily and intraday bars are both required')
    timeline = []
    snapshots = calculate_series(daily)
    for index, bar in enumerate(daily):
        close, _ = session_bounds(symbol, bar['day'])
        if close + 1800 >= quotes[0]['timestamp'] and close + 1800 <= feed['fetched_at']:
            timeline.append((close + 1800, 'daily', index))
    for bar in quotes:
        # Yahoo timestamps identify the start of a five-minute bar. Its close
        # cannot be known before the end; model one additional collection delay.
        observed = bar['timestamp'] + 300
        received = observed + 600
        if received <= feed['fetched_at']:
            timeline.append((received, 'quote', bar))
    timeline.sort(key=lambda row: row[0])
    results = []
    with tempfile.TemporaryDirectory(prefix='fintech-real-replay-') as directory:
        for model, params in [('rsi', dict(buy=45, sell=55)),
                              ('ma_cross', dict(fast=3, slow=5)),
                              ('price_ma', dict(period=2))]:
            app = App(Path(directory) / (model + '.sqlite3'))
            app.save_holdings([dict(symbol=symbol)])
            with patch('paper.time.time', return_value=timeline[0][0] - 1):
                strategy = app.paper.start(dict(symbols=[symbol], model=model, params=params,
                    usd_budget='1000', krw_budget='1000000', fee_bps='10', slippage_bps='5'))
            for now, kind, payload in timeline:
                if kind == 'daily':
                    close, _ = session_bounds(symbol, daily[payload]['day'])
                    snapshot = dict(snapshots[payload], source=feed['source'],
                                    as_of=close, received_at=now)
                    app.paper.daily(symbol, snapshot, daily[:payload + 1], now=now)
                else:
                    quote = dict(price=str(payload['price']), timestamp=payload['timestamp'] + 300,
                                 received_at=now, eligible=True, source=feed['source'])
                    app.paper.quote(symbol, quote, now=now)
            state = app.paper.state(strategy['id'])
            app.paper.quote(symbol, quote, now=quote['received_at'])
            assert app.paper.state(strategy['id'])['event_total'] == state['event_total']
            events, page = [], state
            while True:
                events += page['events']
                if not page['next_before']:
                    break
                page = app.paper.state(strategy['id'], before=page['next_before'])
            events.sort(key=lambda event: event['id'])
            cash, quantity, cost = Decimal('1000'), Decimal(0), Decimal(0)
            signal = None
            cycles = []
            for event in events:
                details = event['details']
                if event['kind'].startswith('signal_'):
                    signal = event
                if not event['kind'].startswith('fill_'):
                    continue
                assert signal and details['signal_id'] == signal['id']
                assert details['quote_as_of'] > signal['observed']
                assert details['quote_as_of'] <= details['received_at'] <= event['created']
                price = Decimal(details['quote_price'])
                fee, slip = Decimal(details['fee_bps']) / 10000, Decimal(details['slippage_bps']) / 10000
                if event['kind'] == 'fill_buy':
                    assert quantity == 0
                    cost = cash
                    execution = price * (1 + slip)
                    assert execution == Decimal(details['execution_price'])
                    quantity = cash / (execution * (1 + fee))
                    cash = Decimal(0)
                else:
                    assert quantity > 0
                    execution = price * (1 - slip)
                    assert execution == Decimal(details['execution_price'])
                    proceeds = quantity * execution * (1 - fee)
                    assert Decimal(details['realized_pnl']) == proceeds - cost
                    assert Decimal(details['trade_return_pct']) == (proceeds / cost - 1) * 100
                    cash += proceeds
                    quantity = cost = Decimal(0)
                    cycles.append(dict(signal_day=details['signal_as_of'], quote_as_of=details['quote_as_of'],
                                       recorded_at=event['created'], realized_pnl=details['realized_pnl']))
            position = state['positions'][0]
            assert Decimal(position['cash']) == cash and Decimal(position['quantity']) == quantity
            equity = cash + quantity * Decimal(position['last_price'])
            assert Decimal(state['currencies']['USD']['equity']) == equity
            restored = Paper(app.database).state(strategy['id'])
            assert restored['events'] == state['events'] and restored['currencies'] == state['currencies']
            results.append(dict(model=model, params=params, counts=dict(Counter(e['kind'] for e in events)),
                                completed_round_trips=len(cycles), cycles=cycles,
                                ledger_math_verified=True, duplicate_quote_verified=True, restart_verified=True))
    assert any(row['completed_round_trips'] for row in results), 'No completed real-data replay cycle'
    return dict(kind='historical_real_5minute_replay_NOT_live_forward_execution',
                source=feed['source'], source_sha256=hashlib.sha256(raw).hexdigest(),
                fetched_at=feed['fetched_at'], symbol=symbol, daily_bars=len(daily), intraday_bars=len(quotes),
                interval_seconds=300, assumed_collection_delay_seconds=600, models=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = verify(args.capture)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({row['model']: row['completed_round_trips'] for row in result['models']}))
