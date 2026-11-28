from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from indicators import calculate_series, validate_config, matches
from server import App


def config(*rows, join='all'):
    return validate_config(dict(join=join, conditions=[dict(metric=metric, op=op, value=value) for metric, op, value in rows]))


def bars(prices):
    start = date(2024, 1, 1)
    return [dict(day=(start + timedelta(days=i)).isoformat(), price=str(price), high=str(price + 1), volume='100')
            for i, price in enumerate(prices)]


class IndicatorMathTests(unittest.TestCase):
    def test_wilders_reference_values_and_flat_up_down(self):
        prices = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
        result = calculate_series(bars(prices))
        self.assertIsNone(result[13]['rsi'])
        self.assertAlmostEqual(result[14]['rsi'], 70.464135, places=5)
        self.assertEqual(calculate_series(bars([100] * 30))[-1]['rsi'], 50)
        self.assertEqual(calculate_series(bars(list(range(1, 31))))[-1]['rsi'], 100)
        self.assertEqual(calculate_series(bars(list(range(30, 0, -1))))[-1]['rsi'], 0)

    def test_volume_excludes_current_bar_and_ma_includes_it(self):
        rows = bars([100] * 20 + [80])
        rows[-1]['volume'] = '300'
        point = calculate_series(rows)[-1]
        self.assertEqual(point['volume'], 3)
        self.assertEqual(point['ma20'], 99)
        self.assertAlmostEqual(point['ma_distance'], (1 - 80 / 99) * 100)
        self.assertIsNone(point['drawdown'])

    def test_52_week_high_is_high_not_close_and_no_future_leak(self):
        rows = bars([100] * 500)
        rows[200]['high'] = '200'
        rows[10]['high'] = '500'  # Outside the final 365-day window.
        before = calculate_series(rows)
        self.assertEqual(before[-1]['high_52w'], 200)
        self.assertEqual(before[-1]['drawdown'], 50)
        future = dict(day='2026-01-01', price='9999', high='9999', volume='100')
        self.assertEqual(calculate_series(rows + [future])[:-1], before)
        rows[300]['high'] = None
        self.assertIsNone(calculate_series(rows)[-1]['drawdown'])

    def test_and_or_missing_data_and_strict_validation(self):
        all_terms = config(('rsi', 'le', 30), ('volume', 'ge', 3))
        any_term = config(('rsi', 'le', 30), ('volume', 'ge', 3), join='any')
        self.assertFalse(matches(all_terms, dict(rsi=28, volume=2)))
        self.assertTrue(matches(any_term, dict(rsi=28, volume=2)))
        self.assertIsNone(matches(any_term, dict(rsi=28, volume=None)))
        for row in [('rsi','le',float('nan')), ('volume','le',2), ('rsi','le',True), ('drawdown','ge',90)]:
            with self.assertRaises(ValueError):
                config(row)
        with self.assertRaises(ValueError):
            config(('rsi','le',30), ('rsi','ge',70))


class IndicatorAlertTests(unittest.TestCase):
    def test_four_single_condition_rules_emit_independently_and_never_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            market = type('Cache', (), {'source':'yahoo', 'indicator_snapshot':lambda self, symbol: {}})()
            app = App(Path(directory) / 'portfolio.sqlite3', market=market)
            app.save_holdings([dict(symbol='005930')])
            now = time.time()
            with patch('server.time.time', return_value=now-3600):
                for metric,op,value in [('rsi','le',70),('volume','ge',1),('drawdown','ge',1),('ma_distance','ge',1)]:
                    app.save_rule(dict(symbol='005930',kind='indicators',config=config((metric,op,value))))
            first = dict(price='100',rsi=60,volume=.8,drawdown=0,ma_distance=0,
                         as_of=now-120,received_at=now,source='yahoo',day='fixture')
            app.evaluate_indicators('005930',first)
            self.assertEqual(len(app.state()['alerts']),1)
            self.assertEqual(app.state()['alerts'][0]['details']['config']['conditions'][0]['metric'],'rsi')
            self.assertEqual(sum(row['enabled'] for row in app.state()['rules']),3)
            second = dict(first,volume=1.2,drawdown=2,ma_distance=2,as_of=now-60)
            app.evaluate_indicators('005930',second)
            app.evaluate_indicators('005930',second)
            alerts = app.state()['alerts']
            self.assertEqual(len(alerts),4)
            self.assertEqual(len({row['rule_id'] for row in alerts}),4)
            self.assertEqual({row['details']['config']['conditions'][0]['metric'] for row in alerts},
                             {'rsi','volume','drawdown','ma_distance'})
            self.assertFalse(any(row['enabled'] for row in app.state()['rules']))

    def test_daily_only_once_and_never_before_registration_or_with_missing_data(self):
        with tempfile.TemporaryDirectory() as directory:
            market = type('Cache', (), {'source':'yahoo', 'indicator_snapshot':lambda self, symbol: {}})()
            app = App(Path(directory) / 'portfolio.sqlite3', market=market)
            app.save_holdings([dict(symbol='005930')])
            now = time.time()
            rule = dict(symbol='005930', kind='indicators', config=config(('rsi','le',30), ('volume','ge',3)))
            with patch('server.time.time', return_value=now - 3 * 86400):
                app.save_rule(rule)
            point = dict(price='100', rsi=28, volume=3, as_of=now - 60, received_at=now, source='yahoo', day='fixture')
            app.evaluate('005930', dict(price='100', timestamp=now, received_at=now, eligible=True))
            self.assertEqual(len(app.state()['alerts']), 0)
            app.evaluate_indicators('005930', dict(point, as_of=now-86400))
            self.assertEqual(len(app.state()['alerts']), 0)
            app.evaluate_indicators('005930', dict(point, volume=None))
            self.assertEqual(app.state()['rules'][0]['last_quote'], 0)
            app.evaluate_indicators('005930', point)
            app.evaluate_indicators('005930', point)
            self.assertEqual(len(app.state()['alerts']), 1)
            self.assertEqual(app.state()['alerts'][0]['details']['snapshot']['rsi'], 28)
            app.save_rule(rule)
            app.evaluate_indicators('005930', point)
            self.assertEqual(len(app.state()['alerts']), 1)
            self.assertEqual(app.state()['rules'][-1]['enabled'], 1)
            # Completed daily snapshot cannot retrigger after a restart.
            restarted = App(Path(directory) / 'portfolio.sqlite3', market=market)
            restarted.evaluate_indicators('005930', point)
            self.assertEqual(len(restarted.state()['alerts']), 1)


if __name__ == '__main__':
    unittest.main()
