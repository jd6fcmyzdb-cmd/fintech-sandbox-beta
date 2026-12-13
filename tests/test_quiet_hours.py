import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app.push import quiet_release

KST = ZoneInfo('Asia/Seoul')


def ts(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=KST).timestamp()


NIGHT = {'enabled': True, 'start_min': 23 * 60, 'end_min': 7 * 60, 'weekends': False}


class QuietReleaseTests(unittest.TestCase):
    def test_disabled_or_missing_passes_through(self):
        t = ts(2026, 1, 7, 23, 30)
        self.assertEqual(quiet_release(None, t), t)
        self.assertEqual(quiet_release(dict(NIGHT, enabled=False), t), t)

    def test_outside_window_unchanged(self):
        t = ts(2026, 1, 7, 12)
        self.assertEqual(quiet_release(NIGHT, t), t)

    def test_wraparound_before_and_after_midnight(self):
        self.assertEqual(quiet_release(NIGHT, ts(2026, 1, 7, 23, 30)), ts(2026, 1, 8, 7))
        self.assertEqual(quiet_release(NIGHT, ts(2026, 1, 8, 3)), ts(2026, 1, 8, 7))

    def test_same_day_window(self):
        s = {'enabled': True, 'start_min': 13 * 60, 'end_min': 15 * 60, 'weekends': False}
        self.assertEqual(quiet_release(s, ts(2026, 1, 7, 14)), ts(2026, 1, 7, 15))

    def test_weekend_skips_to_monday_then_applies_window(self):
        s = dict(NIGHT, weekends=True)
        # 2026-01-10 is Saturday; Monday 00:00 is inside the night window -> 07:00
        self.assertEqual(quiet_release(s, ts(2026, 1, 10, 12)), ts(2026, 1, 12, 7))
        self.assertEqual(quiet_release(s, ts(2026, 1, 9, 23, 30)), ts(2026, 1, 12, 7))


if __name__ == '__main__':
    unittest.main()
