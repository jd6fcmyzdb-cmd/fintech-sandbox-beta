from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from server import SandboxServer
import signals


def _trade_config(buy_rsi=30, sell_rsi=70, profit=10.0, loss=5.0, ref_avg=None):
    return {
        'model': 'trade_rule',
        'name': '테스트 룰',
        'simulate': False,
        'reference_average': ref_avg,
        'params': {
            'buy': {
                'enabled': True, 'direction': 'fall', 'parts': 1,
                'price_ma': {'enabled': True, 'period': 20},
                'rsi': {'enabled': True, 'value': buy_rsi},
                'ma_cross': {'enabled': False, 'fast': 20, 'slow': 60},
                'volume': {'enabled': True, 'ratio': 1.5},
                'adx': {'enabled': False, 'value': 25},
                'returns': {'enabled': False, 'take_profit': 10.0, 'stop_loss': 5.0, 'profit_enabled': True, 'loss_enabled': True},
            },
            'sell': {
                'enabled': True, 'direction': 'rise', 'parts': 1,
                'price_ma': {'enabled': False, 'period': 20},
                'rsi': {'enabled': True, 'value': sell_rsi},
                'ma_cross': {'enabled': True, 'fast': 5, 'slow': 20},
                'volume': {'enabled': False, 'ratio': 1.5},
                'adx': {'enabled': True, 'value': 25},
                'returns': {'enabled': True, 'take_profit': profit, 'stop_loss': loss, 'profit_enabled': True, 'loss_enabled': True},
            },
        },
    }


def _bars(prices, volume='1000', start_day=date(2026, 9, 1), spike_days=1):
    rows = []
    for i, px in enumerate(prices):
        d = (start_day + timedelta(days=i)).isoformat()
        v = float(volume) * 2 if i >= len(prices) - spike_days else float(volume)
        rows.append({
            'day': d,
            'price': str(px),
            'high': str(px * 1.02),
            'low': str(px * 0.98),
            'volume': str(v),
        })
    return rows


class LiveComparisonUnitTests(unittest.TestCase):
    def test_trade_rule_comparison_computes_metrics_prev_match_and_returns(self):
        # Fresh volume spike on last day only -> all_met_now=True, already_met_prev=False
        prices = [100000 - i * 1000 for i in range(35)]
        bars = _bars(prices, spike_days=1)
        config = _trade_config(buy_rsi=35, sell_rsi=70, profit=10.0, loss=5.0, ref_avg='70000')
        quote = {'price': 66000, 'timestamp': 1700000100, 'next_indicator_at': 1700050000, 'next_quote_at': 1700000700}
        snap = {'day': bars[-1]['day'], 'as_of': 1700000000}

        live = signals.live_comparison(config, bars, snapshot=snap, quote=quote, average=Decimal('70000'), currency='KRW')
        self.assertEqual(live['bar_day'], bars[-1]['day'])
        self.assertEqual(live['next_indicator_at'], 1700050000)
        self.assertEqual(len(live['sides']), 2)

        buy_side = live['sides'][0]
        self.assertEqual(buy_side['side'], 'buy')
        self.assertTrue(buy_side['all_met_now'])
        self.assertFalse(buy_side['already_met_prev'])
        metrics = {c['metric']: c for c in buy_side['checks']}
        self.assertTrue(metrics['price_ma']['met'])
        self.assertTrue(metrics['rsi']['met'])
        self.assertTrue(metrics['volume']['met'])
        self.assertIn('66,000원', metrics['price_ma']['current'])
        self.assertIn('2.00배', metrics['volume']['current'])

        sell_side = live['sides'][1]
        sell_metrics = {c['metric']: c for c in sell_side['checks']}
        self.assertFalse(sell_metrics['rsi']['met'])
        # 66000 vs average 70000 = -5.71% <= -5% stop loss -> met!
        self.assertTrue(sell_metrics['returns']['met'])
        self.assertIn('−5.71%', sell_metrics['returns']['current'])
        self.assertTrue(sell_side['all_met_now'])
        self.assertFalse(sell_side['already_met_prev'])

        # Sustained volume spike on both prev and last day (volume >= 1.5x) -> already_met_prev=True
        bars_sustained = _bars(prices, spike_days=2)
        live_sustained = signals.live_comparison(config, bars_sustained, snapshot={'day': bars_sustained[-1]['day']}, quote=quote, average=Decimal('70000'), currency='KRW')
        self.assertTrue(live_sustained['sides'][0]['all_met_now'])
        self.assertTrue(live_sustained['sides'][0]['already_met_prev'])

    def test_pending_bars_and_unfilled_simulation_report_cleanly(self):
        bars = _bars([100, 102, 104])
        config = _trade_config()
        live = signals.live_comparison(config, bars, snapshot=None, quote={'price': 104, 'timestamp': 1700000000}, currency='USD')
        buy_metrics = {c['metric']: c for c in live['sides'][0]['checks']}
        self.assertIsNone(buy_metrics['price_ma']['met'])
        self.assertIsNone(buy_metrics['rsi']['met'])
        self.assertIn('수집 중', buy_metrics['rsi']['current'])
        sell_metrics = {c['metric']: c for c in live['sides'][1]['checks']}
        self.assertIn('평단가 미설정', sell_metrics['returns']['current'])

        sim_cfg = dict(config, simulate=True)
        sim_live = signals.live_comparison(sim_cfg, bars, snapshot=None, quote={'price': 104, 'timestamp': 1700000000}, average=None, currency='USD')
        sim_ret = {c['metric']: c for c in sim_live['sides'][1]['checks']}['returns']
        self.assertIn('가상 보유 없음 (체결 후 계산)', sim_ret['current'])


class HoldingRemovalAndHttpTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            'MARKET_PROVIDER': 'kis',
            'KIS_APP_KEY': 'fake-key', 'KIS_APP_SECRET': 'fake-secret',
            'SANDBOX_PUBLIC_ORIGIN': 'https://classroom.example',
        })
        self.env.start()
        self.directory = tempfile.TemporaryDirectory()
        with patch.object(SandboxServer, 'start_workers', lambda self: None):
            self.server = SandboxServer(0, self.directory.name)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.directory.cleanup()
        self.env.stop()

    def call(self, path, data=None, cookie=''):
        headers = {'Host': 'classroom.example', 'X-Sandbox-Request': '1', 'Origin': 'https://classroom.example', 'Cookie': cookie}
        with closing(HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as conn:
            conn.request('POST' if data is not None else 'GET', path, None if data is None else json.dumps(data), headers)
            res = conn.getresponse()
            return res.status, dict(res.getheaders()), res.read()

    def signup(self, name):
        code, headers, body = self.call('/api/signup', {'username': name, 'password': 'classroom-test-2026'})
        self.assertEqual(code, 200, body)
        return headers['Set-Cookie'].split(';', 1)[0]

    def test_holding_removal_preserves_history_blocks_active_rules_and_enriches_live_state(self):
        alice = self.signup('holding_alice')
        bob = self.signup('holding_bob')

        # Seed synthetic Samsung bars + quote for live comparison verification
        bars = _bars([72000 - i * 300 for i in range(40)], start_day=date(2026, 10, 1))
        now = time.time()
        snap = json.dumps({
            'day': bars[-1]['day'], 'rsi': 29.0, 'volume': 2.0, 'drawdown': 12.0,
            'ma_distance': -4.5, 'price': 60300, 'as_of': now,
        })
        with closing(self.server.accounts.connect()) as db, db:
            db.execute(
                'UPDATE market_symbols SET price=?, timestamp=?, received_at=?, eligible=1, error="", history_error="", indicator_snapshot=?, next_quote=?, next_history=? WHERE symbol=?',
                ('60300', now, now, snap, now + 600, now + 3600, '005930'),
            )
            db.executemany(
                'INSERT OR REPLACE INTO market_bars(symbol,day,price,high,low,volume,adjusted_close) VALUES(?,?,?,?,?,?,?)',
                [('005930', b['day'], b['price'], b['high'], b['low'], b['volume'], b['price']) for b in bars],
            )
        self.server.market._invalidate_cache('005930')

        # Alice adds 005930 and AAPL
        self.assertEqual(self.call('/api/holdings', {'rows': [{'symbol': '005930'}, {'symbol': 'AAPL'}]}, alice)[0], 200)

        # Idle holding (AAPL) can be removed cleanly
        code, _, body = self.call('/api/holdings/remove', {'symbol': 'AAPL'}, alice)
        self.assertEqual(code, 200, body)
        state = json.loads(self.call('/api/state', cookie=alice)[2])
        self.assertEqual([h['symbol'] for h in state['holdings']], ['005930'])
        report = json.loads(self.call('/api/weekly-report', {}, alice)[2])
        self.assertEqual(report['holdings'], 1)

        # Alice creates an active trade_rule for 005930
        cfg = _trade_config(buy_rsi=35, ref_avg='65000')
        cfg['symbols'] = ['005930']
        code, _, body = self.call('/api/paper/start', cfg, alice)
        self.assertEqual(code, 200, body)
        strategy_id = json.loads(body)['id']

        # Check live comparison attached in both /api/state and /api/paper/state
        state = json.loads(self.call('/api/state', cookie=alice)[2])
        live = state['paper']['positions'][0]['live']
        self.assertEqual(live['bar_day'], bars[-1]['day'])
        self.assertTrue(len(live['sides']) >= 1)
        pstate = json.loads(self.call('/api/paper/state', {'id': strategy_id}, alice)[2])
        self.assertEqual(pstate['positions'][0]['live']['sides'][0]['checks'][0]['as_of_day'], bars[-1]['day'])

        # Active rule blocks removing 005930; Bob cannot touch Alice's 005930 either
        code, _, body = self.call('/api/holdings/remove', {'symbol': '005930'}, alice)
        self.assertEqual(code, 400, body)
        self.assertEqual(self.call('/api/holdings/remove', {'symbol': '005930'}, bob)[0], 400)

        # Add historical legacy alert & rule for 005930 (stopped), plus stop the paper strategy
        app = self.server.portfolio(1)
        with closing(app.db()) as db, db:
            row = db.execute("INSERT INTO rules(symbol,kind,value,threshold,created,enabled,mode,config) VALUES('005930','below','65000','65000',?,0,'market','') RETURNING id", (now,)).fetchone()
            db.execute("INSERT INTO alerts(rule_id,symbol,kind,threshold,price,timestamp,created,mode,delivery) VALUES(?,'005930','below','65000','60300',?,?,'market','sent')", (row[0], now, now))
        self.assertEqual(self.call('/api/paper/stop', {'id': strategy_id}, alice)[0], 200)

        # Now 005930 can be removed without losing historical alerts or stopped rules
        self.assertEqual(self.call('/api/holdings/remove', {'symbol': '005930'}, alice)[0], 200)
        state = json.loads(self.call('/api/state', cookie=alice)[2])
        self.assertEqual(state['holdings'], [])
        self.assertEqual(len(state['alerts']), 1)
        self.assertEqual(len(state['rules']), 1)
        self.assertEqual(len(state['paper']['history']), 1)

        # Creating a new rule or draft replay fails while archived
        self.assertEqual(self.call('/api/rules', {'symbol': '005930', 'kind': 'below', 'value': '60000'}, alice)[0], 400)
        self.assertEqual(self.call('/api/paper/draft-replay', {'draft': cfg, 'symbol': '005930'}, alice)[0], 400)

        # Re-adding restores 005930 cleanly
        self.assertEqual(self.call('/api/holdings', {'rows': [{'symbol': '005930'}]}, alice)[0], 200)
        state = json.loads(self.call('/api/state', cookie=alice)[2])
        self.assertEqual([h['symbol'] for h in state['holdings']], ['005930'])
        self.assertEqual(len(state['alerts']), 1)


if __name__ == '__main__':
    unittest.main()
