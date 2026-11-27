from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from market_schedule import schedule
from shared_market import next_quote_time, next_history_time, quote_eligible
from server import App


def utc(day, hour, minute=0):
    return datetime.fromisoformat(f'{day}T{hour:02}:{minute:02}:00+00:00').timestamp()


class ScheduleTests(unittest.TestCase):
    def test_holiday_early_close_dst_and_korean_holiday(self):
        self.assertEqual(schedule('AMD', utc('2026-11-26', 16))['state'], 'holiday')
        early = schedule('AMD', utc('2026-11-27', 17))
        self.assertEqual(early['closes_at'], utc('2026-11-27', 18))
        self.assertTrue(early['early_close'])
        self.assertEqual(schedule('AMD', utc('2026-07-06', 14))['opens_at'], utc('2026-07-06', 13, 30))
        self.assertEqual(schedule('005930', utc('2026-01-01', 1))['state'], 'holiday')
        self.assertTrue(schedule('005930', utc('2026-11-28', 1))['weekend'])

    def test_final_refresh_after_close_and_actual_early_close_settlement(self):
        self.assertEqual(next_quote_time('005930', utc('2026-11-27', 6, 25)), utc('2026-11-27', 7, 15))
        self.assertEqual(next_quote_time('005930', utc('2026-11-27', 6, 30)), utc('2026-11-27', 7, 15))
        self.assertEqual(next_quote_time('005930', utc('2026-11-27', 6, 40)), utc('2026-11-27', 7, 15))
        self.assertEqual(next_history_time('AMD', utc('2026-11-27', 17)), utc('2026-11-27', 18, 45))
        self.assertEqual(next_quote_time('005930', utc('2026-11-27', 8)), utc('2026-11-30', 0))

    def test_only_same_session_settled_tail_can_trigger_after_close(self):
        closing = utc('2026-11-27', 6, 30)
        observed, received = closing-300, closing+2700
        self.assertTrue(quote_eligible('005930', observed, received, False, received))
        self.assertFalse(quote_eligible('005930', observed-86400, received, False, received))
        self.assertFalse(quote_eligible('005930', observed, closing-1, True, closing+1))
        self.assertFalse(quote_eligible('005930', observed, received, True, closing+3601))
        self.assertFalse(quote_eligible('005930', observed, float('nan'), True, received))
        self.assertFalse(quote_eligible('005930', observed, received+100, True, received))


class RearmTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)/'portfolio.sqlite3'
        self.app = App(self.path)
        self.app.save_holdings([dict(symbol='005930', average='100')])

    def ended_rule(self, kind='above', value='100'):
        with patch('server.time.time', return_value=1000):
            self.app.save_rule(dict(symbol='005930', kind=kind, value=value))
        rule_id = self.app.state()['rules'][-1]['id']
        self.app.evaluate('005930', dict(price='110' if kind == 'above' else '80', timestamp=1001, received_at=1002))
        return rule_id

    def test_rearm_preserves_history_and_ignores_already_seen_bar(self):
        old = self.ended_rule()
        with patch('server.time.time', return_value=2000):
            new = self.app.rearm_rule(old)
        self.assertNotEqual(old, new)
        self.assertEqual(len(self.app.state()['alerts']), 1)
        self.app.evaluate('005930', dict(price='110', timestamp=1001, received_at=2001))
        self.assertEqual(len(self.app.state()['alerts']), 1)
        self.app.evaluate('005930', dict(price='110', timestamp=2001, received_at=2002))
        self.assertEqual(len(self.app.state()['alerts']), 2)
        self.assertTrue(all(not row['enabled'] for row in self.app.state()['rules']))

    def test_concurrent_retries_create_one_successor_and_cannot_rearm_active(self):
        old = self.ended_rule()
        with ThreadPoolExecutor(4) as pool:
            successors = list(pool.map(lambda _: App(self.path).rearm_rule(old), range(8)))
        self.assertEqual(len(set(successors)), 1)
        self.assertEqual(len(self.app.state()['rules']), 2)
        with self.assertRaises(ValueError):
            self.app.rearm_rule(successors[0])
        for value in [True, '1', -1, 999]:
            with self.assertRaises(ValueError):
                self.app.rearm_rule(value)

    def test_stop_rule_recalculates_threshold_from_current_average(self):
        old = self.ended_rule('stop', '10')
        self.app.save_holdings([dict(symbol='005930', average='200')])
        new = self.app.rearm_rule(old)
        rules = {row['id']: row for row in self.app.state()['rules']}
        self.assertEqual(rules[old]['threshold'], '90.0')
        self.assertEqual(rules[new]['threshold'], '180.0')
